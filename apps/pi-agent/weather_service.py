"""Outdoor weather from Open-Meteo (no API key).

Privacy: the request only ever carries coordinates rounded to 2 decimal
places (~1 km). The position comes from a live GPS fix, else the last live
fix seen this session, else WEATHER_LAT/WEATHER_LON. Simulated GPS
positions are never used.
"""

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Callable, Optional, Tuple

from models import WeatherCurrent

logger = logging.getLogger("pi-agent")

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
COORD_DECIMALS = 2
RETRY_AFTER_FAILURE = 60.0

# WMO weather interpretation codes -> (condition, icon key)
WMO_CODES = {
    0: ("Clear", "clear"),
    1: ("Mainly clear", "clear"),
    2: ("Partly cloudy", "partly_cloudy"),
    3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"),
    48: ("Rime fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Drizzle", "drizzle"),
    55: ("Heavy drizzle", "drizzle"),
    56: ("Freezing drizzle", "drizzle"),
    57: ("Freezing drizzle", "drizzle"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "rain"),
    67: ("Freezing rain", "rain"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Rain showers", "rain"),
    81: ("Rain showers", "rain"),
    82: ("Violent showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "thunderstorm"),
    96: ("Thunderstorm, hail", "thunderstorm"),
    99: ("Thunderstorm, hail", "thunderstorm"),
}


def describe_weather_code(code: Optional[int]) -> Tuple[str, str]:
    if code is None:
        return ("Unknown", "unknown")
    return WMO_CODES.get(int(code), ("Unknown", "unknown"))


def round_coord(value: float) -> float:
    return round(float(value), COORD_DECIMALS)


def http_get_json(url: str, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "FieldTrack-Agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _env_location() -> Optional[Tuple[float, float]]:
    lat, lon = os.getenv("WEATHER_LAT", "").strip(), os.getenv("WEATHER_LON", "").strip()
    if not lat or not lon:
        return None
    try:
        return round_coord(float(lat)), round_coord(float(lon))
    except ValueError:
        logger.warning("[WEATHER] WEATHER_LAT/WEATHER_LON are not numbers; ignoring.")
        return None


def _live_gps_location() -> Optional[Tuple[float, float]]:
    try:
        from gps_reader import get_telemetry

        tel = get_telemetry()
    except Exception:
        return None
    if tel.source != "live" or not tel.fix or tel.latitude is None or tel.longitude is None:
        return None
    return round_coord(tel.latitude), round_coord(tel.longitude)


class WeatherService:
    def __init__(
        self,
        fetch_json: Callable[[str, float], dict] = http_get_json,
        gps_location: Callable[[], Optional[Tuple[float, float]]] = _live_gps_location,
        clock: Callable[[], float] = time.time,
    ):
        self._lock = threading.Lock()
        self._fetch_json = fetch_json
        self._gps_location = gps_location
        self._clock = clock
        self.refresh_seconds = max(60.0, float(os.getenv("WEATHER_REFRESH_SECONDS", "900")))
        self.enabled = os.getenv("WEATHER_ENABLED", "true").lower() in ("true", "1", "yes")

        self._last_gps: Optional[Tuple[float, float]] = None
        self._data: Optional[dict] = None
        self._fetched_at: Optional[float] = None
        self._location_source: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_attempt_ok = False
        self._next_fetch_at = 0.0

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def resolve_location(self) -> Tuple[Optional[Tuple[float, float]], Optional[str]]:
        gps = self._gps_location()
        if gps is not None:
            self._last_gps = gps
            return gps, "gps"
        if self._last_gps is not None:
            return self._last_gps, "last_gps"
        env = _env_location()
        if env is not None:
            return env, "config"
        return None, None

    def build_url(self, lat: float, lon: float) -> str:
        params = {
            "latitude": f"{round_coord(lat):.2f}",
            "longitude": f"{round_coord(lon):.2f}",
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
            "daily": "temperature_2m_max,temperature_2m_min",
            "timezone": "auto",
            "forecast_days": "1",
        }
        return f"{OPEN_METEO_URL}?{urllib.parse.urlencode(params)}"

    def refresh(self) -> bool:
        location, source = self.resolve_location()
        now = self._clock()
        if location is None:
            with self._lock:
                self._last_error = "No location: no live GPS fix yet and WEATHER_LAT/WEATHER_LON unset"
                self._last_attempt_ok = False
                self._next_fetch_at = now + RETRY_AFTER_FAILURE
            return False
        try:
            data = self._fetch_json(self.build_url(*location), 10.0)
            current = data["current"]
            daily = data.get("daily", {})
            parsed = {
                "temperature_c": current.get("temperature_2m"),
                "apparent_temperature_c": current.get("apparent_temperature"),
                "humidity_pct": current.get("relative_humidity_2m"),
                "wind_speed_kmh": current.get("wind_speed_10m"),
                "weather_code": current.get("weather_code"),
                "is_day": bool(current.get("is_day", 1)),
                "observed_at": current.get("time"),
                "high_c": (daily.get("temperature_2m_max") or [None])[0],
                "low_c": (daily.get("temperature_2m_min") or [None])[0],
            }
        except Exception as e:
            with self._lock:
                self._last_error = f"Open-Meteo request failed: {e}"
                self._last_attempt_ok = False
                # Retry sooner than the normal interval, but keep the old data
                self._next_fetch_at = now + min(self.refresh_seconds, RETRY_AFTER_FAILURE)
            logger.warning(f"[WEATHER] {self._last_error}")
            return False

        with self._lock:
            self._data = parsed
            self._fetched_at = now
            self._location_source = source
            self._last_error = None
            self._last_attempt_ok = True
            self._next_fetch_at = now + self.refresh_seconds
        logger.info(
            f"[WEATHER] Updated: {parsed['temperature_c']} C, code {parsed['weather_code']} (location from {source})."
        )
        return True

    def get_current(self) -> WeatherCurrent:
        with self._lock:
            now = self._clock()
            d = self._data or {}
            age = now - self._fetched_at if self._fetched_at is not None else None
            stale = self._data is not None and (not self._last_attempt_ok or (age or 0) > 2 * self.refresh_seconds)
            if not self.enabled:
                status = "disabled"
            elif self._data is None:
                status = "no_location" if self._last_error and "No location" in self._last_error else "unavailable"
            else:
                status = "stale" if stale else "ok"
            condition, icon = describe_weather_code(d.get("weather_code"))
            return WeatherCurrent(
                status=status,
                stale=stale,
                temperature_c=d.get("temperature_c"),
                apparent_temperature_c=d.get("apparent_temperature_c"),
                humidity_pct=d.get("humidity_pct"),
                wind_speed_kmh=d.get("wind_speed_kmh"),
                weather_code=d.get("weather_code"),
                condition=condition if self._data else None,
                icon=icon if self._data else None,
                is_day=d.get("is_day"),
                high_c=d.get("high_c"),
                low_c=d.get("low_c"),
                observed_at=d.get("observed_at"),
                fetched_at=datetime.fromtimestamp(self._fetched_at, tz=timezone.utc) if self._fetched_at else None,
                age_seconds=round(age, 1) if age is not None else None,
                location_source=self._location_source,
                last_error=self._last_error,
                next_fetch_at=datetime.fromtimestamp(self._next_fetch_at, tz=timezone.utc) if self._next_fetch_at else None,
                provider="open-meteo",
            )

    def _loop(self):
        while not self._stop_event.is_set():
            if self._clock() >= self._next_fetch_at:
                try:
                    self.refresh()
                except Exception as e:
                    logger.error(f"[WEATHER] Unexpected error: {e}")
            self._stop_event.wait(5.0)

    def start(self):
        if not self.enabled:
            logger.info("[WEATHER] Disabled (WEATHER_ENABLED=false).")
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info(f"[WEATHER] Worker started (every {self.refresh_seconds:.0f}s).")

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None


_service: Optional[WeatherService] = None


def get_weather_service() -> WeatherService:
    global _service
    if _service is None:
        _service = WeatherService()
    return _service


def start_weather_service():
    get_weather_service().start()


def stop_weather_service():
    get_weather_service().stop()
