"""DHT11 temperature/humidity via the kernel IIO driver, with a mock fallback.

The Pi 5 can't bit-bang the DHT11's microsecond timing reliably from Python,
so the agent reads the kernel's dht11 IIO driver instead
(dtoverlay=dht11,gpiopin=4 in /boot/firmware/config.txt). The driver exposes
milli-degC and milli-%RH under /sys/bus/iio/devices/iio:deviceN.
"""

import glob
import logging
import math
import os
import random
import statistics
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from datetime import datetime, timezone
from typing import Deque, List, Optional, Tuple

from models import EnvironmentHistory, EnvironmentPoint, EnvironmentReading

logger = logging.getLogger("pi-agent")

IIO_GLOB = "/sys/bus/iio/devices/iio:device*"
MIN_READ_INTERVAL = 2.0  # DHT11 needs >= 1-2 s between conversions
RETRY_DELAY = MIN_READ_INTERVAL
HISTORY_HOURS = 24
HISTORY_BUCKET_SECONDS = 60

# DHT11 datasheet range, with a little slack; anything outside is a bad read
TEMP_RANGE = (-10.0, 60.0)
HUMIDITY_RANGE = (0.0, 100.0)


def comfort_label(humidity: Optional[float]) -> Optional[str]:
    if humidity is None:
        return None
    if humidity < 30:
        return "dry"
    if humidity > 60:
        return "humid"
    return "comfortable"


class SensorReadError(Exception):
    pass


class BaseEnvironmentDriver(ABC):
    name = "base"
    simulated = False

    @abstractmethod
    def read(self) -> Tuple[float, float]:
        """Return (temperature_c, humidity_pct) or raise SensorReadError."""


class IIODHT11Driver(BaseEnvironmentDriver):
    name = "iio"

    def __init__(self, device_dir: str):
        self.device_dir = device_dir

    @staticmethod
    def find(pattern: str = IIO_GLOB) -> Optional[str]:
        for d in sorted(glob.glob(pattern)):
            try:
                with open(os.path.join(d, "name")) as f:
                    if "dht11" in f.read().lower():
                        return d
            except OSError:
                continue
        return None

    def _read_milli(self, attr: str) -> float:
        try:
            with open(os.path.join(self.device_dir, attr)) as f:
                return int(f.read().strip()) / 1000.0
        except (OSError, ValueError) as e:
            # The driver returns EIO on a checksum/timing failure and
            # ETIMEDOUT when the sensor doesn't answer
            raise SensorReadError(f"{attr}: {e}") from e

    def read(self) -> Tuple[float, float]:
        return self._read_milli("in_temp_input"), self._read_milli("in_humidityrelative_input")


class MockEnvironmentDriver(BaseEnvironmentDriver):
    """Plausible indoor readings with a slow daily cycle."""

    name = "mock"
    simulated = True

    def read(self) -> Tuple[float, float]:
        phase = (time.time() % 86400) / 86400 * 2 * math.pi
        temp = 22.0 + 1.5 * math.sin(phase) + random.uniform(-0.2, 0.2)
        hum = 45.0 + 5.0 * math.cos(phase) + random.uniform(-1.0, 1.0)
        return round(temp, 1), round(hum, 1)


class EnvironmentService:
    def __init__(self, driver: Optional[BaseEnvironmentDriver] = None, clock=time.time):
        self._lock = threading.Lock()
        self._clock = clock
        self.poll_seconds = max(MIN_READ_INTERVAL, float(os.getenv("ENV_POLL_SECONDS", "5")))
        self.retries = max(0, int(os.getenv("ENV_READ_RETRIES", "2")))
        self.stale_after = float(os.getenv("ENV_STALE_AFTER_SECONDS", "60"))
        self.median_window = max(1, int(os.getenv("ENV_MEDIAN_WINDOW", "5")))
        self.gpio_pin = int(os.getenv("ENV_DHT11_GPIO", "4"))

        self.driver = driver or self._select_driver()

        self._recent: Deque[Tuple[float, float]] = deque(maxlen=self.median_window)
        self.temperature_c: Optional[float] = None
        self.humidity_pct: Optional[float] = None
        self.last_read_at: Optional[datetime] = None
        self.last_error: Optional[str] = None
        self.consecutive_failures = 0
        self.total_reads = 0
        self.failed_reads = 0

        # (bucket_start_epoch, [temps], [hums]) aggregated per minute
        self._history: Deque[Tuple[int, List[float], List[float]]] = deque(
            maxlen=HISTORY_HOURS * 3600 // HISTORY_BUCKET_SECONDS
        )

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _select_driver(self) -> BaseEnvironmentDriver:
        mode = os.getenv("ENV_SENSOR", "auto").lower()
        if mode == "mock":
            logger.info("[ENV] ENV_SENSOR=mock: using simulated DHT11 readings.")
            return MockEnvironmentDriver()
        device = IIODHT11Driver.find()
        if device:
            logger.info(f"[ENV] DHT11 IIO device found at {device}.")
            return IIODHT11Driver(device)
        if mode == "iio":
            logger.warning("[ENV] ENV_SENSOR=iio but no dht11 IIO device; readings will report error.")
            return IIODHT11Driver("/nonexistent-dht11")
        logger.info(
            "[ENV] No dht11 IIO device (add dtoverlay=dht11,gpiopin=4 to config.txt). "
            "Using simulated readings."
        )
        return MockEnvironmentDriver()

    @staticmethod
    def _plausible(temp: float, hum: float) -> bool:
        return TEMP_RANGE[0] <= temp <= TEMP_RANGE[1] and HUMIDITY_RANGE[0] <= hum <= HUMIDITY_RANGE[1]

    def read_once(self) -> bool:
        """One poll: up to 1 + retries attempts, spaced by the sensor's minimum interval."""
        attempts = self.retries + 1
        for attempt in range(attempts):
            try:
                temp, hum = self.driver.read()
                if not self._plausible(temp, hum):
                    raise SensorReadError(f"implausible reading {temp} C / {hum} %")
                self._record(temp, hum)
                return True
            except SensorReadError as e:
                with self._lock:
                    self.failed_reads += 1
                    self.last_error = str(e)
                if attempt + 1 < attempts and self._stop_event.wait(RETRY_DELAY):
                    break
        with self._lock:
            self.consecutive_failures += 1
        return False

    def _record(self, temp: float, hum: float) -> None:
        now = self._clock()
        with self._lock:
            self._recent.append((temp, hum))
            # Median of the recent window filters single-read spikes
            self.temperature_c = round(statistics.median(t for t, _ in self._recent), 1)
            self.humidity_pct = round(statistics.median(h for _, h in self._recent), 1)
            self.last_read_at = datetime.fromtimestamp(now, tz=timezone.utc)
            self.consecutive_failures = 0
            self.total_reads += 1
            self.last_error = None

            bucket = int(now // HISTORY_BUCKET_SECONDS * HISTORY_BUCKET_SECONDS)
            if self._history and self._history[-1][0] == bucket:
                self._history[-1][1].append(self.temperature_c)
                self._history[-1][2].append(self.humidity_pct)
            else:
                self._history.append((bucket, [self.temperature_c], [self.humidity_pct]))
            cutoff = now - HISTORY_HOURS * 3600
            while self._history and self._history[0][0] < cutoff:
                self._history.popleft()

    def _quality_unlocked(self) -> str:
        if self.last_read_at is None:
            return "error" if self.failed_reads else "stale"
        age = self._clock() - self.last_read_at.timestamp()
        return "good" if age <= self.stale_after else "stale"

    def get_reading(self) -> EnvironmentReading:
        with self._lock:
            age = None
            if self.last_read_at is not None:
                age = round(self._clock() - self.last_read_at.timestamp(), 1)
            return EnvironmentReading(
                temperature_c=self.temperature_c,
                humidity_pct=self.humidity_pct,
                comfort=comfort_label(self.humidity_pct),
                quality=self._quality_unlocked(),
                simulated=self.driver.simulated,
                sensor="DHT11",
                driver=self.driver.name,
                gpio_pin=self.gpio_pin,
                last_read_at=self.last_read_at,
                age_seconds=age,
                consecutive_failures=self.consecutive_failures,
                total_reads=self.total_reads,
                failed_reads=self.failed_reads,
                last_error=self.last_error,
            )

    def get_history(self, hours: float = HISTORY_HOURS) -> EnvironmentHistory:
        hours = max(0.0, min(float(HISTORY_HOURS), hours))
        cutoff = self._clock() - hours * 3600
        with self._lock:
            points = [
                EnvironmentPoint(
                    timestamp=datetime.fromtimestamp(b, tz=timezone.utc),
                    temperature_c=round(statistics.mean(ts), 1),
                    humidity_pct=round(statistics.mean(hs), 1),
                )
                for b, ts, hs in self._history
                if b >= cutoff
            ]
        return EnvironmentHistory(
            hours=hours,
            bucket_seconds=HISTORY_BUCKET_SECONDS,
            simulated=self.driver.simulated,
            points=points,
        )

    def _loop(self):
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                self.read_once()
            except Exception as e:  # never let the worker die
                logger.error(f"[ENV] Unexpected read error: {e}")
            remaining = self.poll_seconds - (time.monotonic() - started)
            self._stop_event.wait(max(MIN_READ_INTERVAL, remaining))

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info(f"[ENV] Environment worker started (driver={self.driver.name}, every {self.poll_seconds}s).")

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


_service: Optional[EnvironmentService] = None


def get_environment_service() -> EnvironmentService:
    global _service
    if _service is None:
        _service = EnvironmentService()
    return _service


def start_environment_service():
    get_environment_service().start()


def stop_environment_service():
    get_environment_service().stop()
