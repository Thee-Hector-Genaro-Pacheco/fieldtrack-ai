"""16x2 HD44780 LCD on a PCF8574 I2C backpack.

Display priority: motion/snapshot alert > custom message > page rotation.
Rotation pages: time/date, outdoor weather, indoor environment, GPS, system.
Falls back to mock (state only, no I2C) when no backpack answers, and
re-probes the bus periodically so a fixed wire comes online without a restart.
"""

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from models import LcdStatus

logger = logging.getLogger("pi-agent")

# PCF8574 I2C backpack HD44780 constants
LCD_BACKLIGHT = 0x08
ENABLE = 0x04
COMMAND = 0
DATA = 1
LCD_LINE_1 = 0x80
LCD_LINE_2 = 0xC0
LCD_WIDTH = 16

# PCF8574 answers on 0x20-0x27, PCF8574A on 0x38-0x3F; 0x27 and 0x3F are the
# usual factory settings so they are tried first
CANDIDATE_ADDRESSES = [0x27, 0x3F] + [a for a in list(range(0x20, 0x27)) + list(range(0x38, 0x3F))]
REPROBE_SECONDS = 30.0
TICK = 0.2

DEGREE = "°"
# HD44780 A00 ROM: 0xDF is the degree sign
CHAR_MAP = {DEGREE: 0xDF}

PAGES = ("time", "outdoor", "indoor", "gps", "system")


def lcd_text(text: str) -> str:
    """Pad/truncate to the 16-character LCD width."""
    return text.ljust(LCD_WIDTH)[:LCD_WIDTH]


def to_lcd_codes(text: str) -> List[int]:
    codes = []
    for ch in text:
        if ch in CHAR_MAP:
            codes.append(CHAR_MAP[ch])
        elif 0x20 <= ord(ch) <= 0x7E:
            codes.append(ord(ch))
        else:
            codes.append(ord("?"))
    return codes


def _fmt_temp(c: Optional[float], unit: str) -> str:
    if c is None:
        return "--"
    value = c * 9 / 5 + 32 if unit == "F" else c
    return f"{value:.1f}{DEGREE}{unit}"


# -- page sources (module-level so tests can swap them) ---------------------

def _source_weather():
    from weather_service import get_weather_service
    return get_weather_service().get_current()


def _source_environment():
    from environment_service import get_environment_service
    return get_environment_service().get_reading()


def _source_telemetry():
    from gps_reader import get_telemetry
    return get_telemetry()


def _source_camera_online() -> bool:
    from camera_service import get_camera_service
    return get_camera_service().get_status().online


DEFAULT_SOURCES: Dict[str, Callable] = {
    "weather": _source_weather,
    "environment": _source_environment,
    "telemetry": _source_telemetry,
    "camera_online": _source_camera_online,
}


class LCDService:
    def __init__(
        self,
        sources: Optional[Dict[str, Callable]] = None,
        clock: Callable[[], float] = time.time,
        local_now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        probe_hardware: bool = True,
    ):
        self._lock = threading.Lock()
        self._sources = {**DEFAULT_SOURCES, **(sources or {})}
        self._clock = clock
        self._local_now = local_now

        self.enabled = os.getenv("LCD_ENABLED", "true").lower() in ("true", "1", "yes")
        self.i2c_bus = int(os.getenv("LCD_I2C_BUS", "1"))
        addr = os.getenv("LCD_I2C_ADDRESS", "").strip()
        self.configured_addr: Optional[int] = int(addr, 16) if addr else None
        self.i2c_addr: Optional[int] = None
        self.page_seconds = max(2.0, float(os.getenv("LCD_PAGE_SECONDS", "4")))
        self.units = "F" if os.getenv("LCD_TEMP_UNIT", "C").upper().startswith("F") else "C"

        self.hardware_present = False
        self.last_error: Optional[str] = None
        self._bus = None
        self._last_probe = 0.0

        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        # What is on the glass right now (also the dashboard preview)
        self._last_rendered_line1 = ""
        self._last_rendered_line2 = ""
        self.mode = "rotation"
        self.page = PAGES[0]

        self._rotation_started = clock()

        # Alert (motion/snapshot) and custom message overrides
        self._alert: Optional[Tuple[str, str, float]] = None
        self._message: Optional[Tuple[str, str, float]] = None

        if self.enabled and probe_hardware:
            self._init_hardware()

    # -- hardware ---------------------------------------------------------
    def _init_hardware(self):
        self._last_probe = self._clock()
        try:
            import smbus2  # type: ignore
        except ImportError as e:
            self.last_error = f"smbus2 not installed: {e}"
            logger.info(f"[LCD SERVICE] {self.last_error}. Operating in mock mode.")
            return
        try:
            if self._bus is not None:
                try:
                    self._bus.close()
                except Exception:
                    pass
            self._bus = smbus2.SMBus(self.i2c_bus)
        except Exception as e:
            self.last_error = f"I2C bus {self.i2c_bus} unavailable: {e}"
            logger.info(f"[LCD SERVICE] {self.last_error}. Operating in mock mode.")
            return

        candidates = [self.configured_addr] if self.configured_addr is not None else CANDIDATE_ADDRESSES
        for addr in candidates:
            try:
                self._bus.write_byte(addr, LCD_BACKLIGHT)
                self.i2c_addr = addr
                break
            except Exception:
                continue
        else:
            self.hardware_present = False
            tried = ", ".join(hex(a) for a in candidates)
            self.last_error = f"No PCF8574 backpack answered on bus {self.i2c_bus} ({tried})"
            logger.info(f"[LCD SERVICE] {self.last_error}. Mock mode; re-probing every {REPROBE_SECONDS:.0f}s.")
            return

        self.hardware_present = True
        self.last_error = None
        logger.info(f"[LCD SERVICE] LCD found on bus {self.i2c_bus} at {hex(self.i2c_addr)}.")
        self._init_hd44780_display()
        # Force the next frame to be written to the freshly initialised display
        self._last_rendered_line1 = self._last_rendered_line2 = ""

    def _hw_fail(self, what: str, e: Exception):
        self.last_error = f"{what} at {hex(self.i2c_addr or 0)}: {e}"
        logger.error(f"[LCD SERVICE] {self.last_error}")
        self.hardware_present = False

    def _write_nibble(self, nibble: int, mode: int):
        if not self.hardware_present or self._bus is None:
            return
        try:
            byte_val = (nibble & 0xF0) | mode | LCD_BACKLIGHT
            self._bus.write_byte(self.i2c_addr, byte_val)
            self._bus.write_byte(self.i2c_addr, byte_val | ENABLE)
            time.sleep(0.0005)
            self._bus.write_byte(self.i2c_addr, byte_val & ~ENABLE)
            time.sleep(0.0005)
        except Exception as e:
            self._hw_fail("Nibble write error", e)

    def _lcd_byte(self, bits: int, mode: int):
        self._write_nibble(bits & 0xF0, mode)
        self._write_nibble((bits << 4) & 0xF0, mode)

    def _init_hd44780_display(self):
        time.sleep(0.05)
        for delay in (0.0045, 0.0045, 0.0002):
            self._write_nibble(0x30, COMMAND)
            time.sleep(delay)
        self._write_nibble(0x20, COMMAND)  # 4-bit mode
        time.sleep(0.0002)
        self._lcd_byte(0x28, COMMAND)  # 2 lines, 5x8 font
        self._lcd_byte(0x0C, COMMAND)  # display on, cursor off
        self._lcd_byte(0x01, COMMAND)  # clear
        time.sleep(0.002)
        self._lcd_byte(0x06, COMMAND)  # entry mode: increment

    def _write_string_to_lcd(self, line1: str, line2: str):
        self._lcd_byte(LCD_LINE_1, COMMAND)
        for code in to_lcd_codes(line1):
            self._lcd_byte(code, DATA)
        self._lcd_byte(LCD_LINE_2, COMMAND)
        for code in to_lcd_codes(line2):
            self._lcd_byte(code, DATA)

    def _render(self, line1: str, line2: str):
        l1, l2 = lcd_text(line1), lcd_text(line2)
        with self._lock:
            if l1 == self._last_rendered_line1 and l2 == self._last_rendered_line2:
                return
            self._last_rendered_line1, self._last_rendered_line2 = l1, l2
        if self.hardware_present:
            self._write_string_to_lcd(l1, l2)

    # -- overrides ----------------------------------------------------------
    def notify_motion(self, time_str: Optional[str] = None, duration: Optional[float] = None, ts: Optional[datetime] = None):
        when = time_str or (ts or datetime.now(timezone.utc)).astimezone().strftime("%H:%M:%S")
        hold = duration if duration is not None else float(os.getenv("MOTION_COOLDOWN_SECONDS", "10"))
        with self._lock:
            self._alert = ("MOTION DETECTED", when, self._clock() + max(1.0, hold))
        logger.info(f"[LCD NOTIFY] MOTION DETECTED | {when}")

    def notify_snapshot(self, time_str: Optional[str] = None):
        when = time_str or datetime.now().astimezone().strftime("%H:%M:%S")
        with self._lock:
            # Don't cut a motion alert short
            if self._alert is None or self._alert[0] != "MOTION DETECTED" or self._clock() >= self._alert[2]:
                self._alert = ("SNAPSHOT SAVED", when, self._clock() + 2.0)
        logger.info(f"[LCD NOTIFY] SNAPSHOT SAVED | {when}")

    def show_message(self, line1: str, line2: str, duration_seconds: float) -> LcdStatus:
        for line in (line1, line2):
            if len(line) > LCD_WIDTH:
                raise ValueError(f"Each line must be at most {LCD_WIDTH} characters")
        with self._lock:
            self._message = (line1, line2, self._clock() + duration_seconds)
        logger.info(f"[LCD SERVICE] Custom message for {duration_seconds:.0f}s: '{line1}' / '{line2}'")
        return self.get_status()

    def clear_message(self) -> LcdStatus:
        with self._lock:
            self._message = None
            self._rotation_started = self._clock()
        logger.info("[LCD SERVICE] Custom message cleared; back to rotation.")
        return self.get_status()

    # -- pages --------------------------------------------------------------
    def _page_lines(self, page: str) -> Tuple[str, str]:
        try:
            if page == "time":
                now = self._local_now()
                return now.strftime("%a %d %b %Y"), now.strftime("%H:%M:%S")
            if page == "outdoor":
                w = self._sources["weather"]()
                if w.temperature_c is None:
                    return "OUTDOOR", "NO WEATHER DATA"
                l1 = f"OUT {_fmt_temp(w.temperature_c, self.units)}"
                if w.stale:
                    l1 = l1.ljust(13) + "OLD"
                return l1, (w.condition or "").upper()
            if page == "indoor":
                e = self._sources["environment"]()
                if e.temperature_c is None:
                    return "INDOOR", "SENSOR ERROR" if e.quality == "error" else "NO READING YET"
                l1 = f"IN {_fmt_temp(e.temperature_c, self.units)} {e.humidity_pct:.0f}%"
                l2 = (e.comfort or "").upper()
                if e.simulated:
                    l2 = l2.ljust(13) + "SIM"
                elif e.quality != "good":
                    l2 = l2.ljust(11) + e.quality.upper()
                return l1, l2
            if page == "gps":
                t = self._sources["telemetry"]()
                if t.source != "live":
                    l1 = "GPS SIMULATED"
                elif t.fix:
                    l1 = "GPS FIX"
                else:
                    l1 = "GPS NO FIX"
                sats = t.satellites_used if t.satellites_used is not None else 0
                hdop = f" HDOP {t.hdop:.1f}" if t.hdop is not None and t.source == "live" else ""
                return l1, f"SATS {sats}{hdop}"
            if page == "system":
                t = self._sources["telemetry"]()
                cam = self._sources["camera_online"]()
                cpu = t.device_health.cpu_temperature_c
                cpu_s = f"CPU {cpu:.0f}{DEGREE}C" if cpu is not None else "CPU --"
                return f"SYS {t.device_health.status.upper()}", f"{cpu_s} CAM {'ON' if cam else 'OFF'}"
        except Exception as e:
            logger.debug(f"[LCD SERVICE] Page '{page}' unavailable: {e}")
            return page.upper(), "UNAVAILABLE"
        return "FIELDTRACK AI", ""

    def compose(self) -> Tuple[str, str]:
        """Decide what the display shows right now and update mode/page."""
        now = self._clock()
        with self._lock:
            if self._alert is not None and now >= self._alert[2]:
                self._alert = None
            if self._message is not None and now >= self._message[2]:
                self._message = None
                self._rotation_started = now
            alert, message = self._alert, self._message

        if alert is not None:
            self.mode = "alert"
            return alert[0], alert[1]
        if message is not None:
            self.mode = "message"
            return message[0], message[1]

        self.mode = "rotation"
        index = int((now - self._rotation_started) // self.page_seconds) % len(PAGES)
        self.page = PAGES[index]
        return self._page_lines(self.page)

    def get_status(self) -> LcdStatus:
        with self._lock:
            message_expires = None
            if self._message is not None:
                message_expires = datetime.fromtimestamp(self._message[2], tz=timezone.utc)
            alert_expires = None
            if self._alert is not None:
                alert_expires = datetime.fromtimestamp(self._alert[2], tz=timezone.utc)
            return LcdStatus(
                enabled=self.enabled,
                hardware_present=self.hardware_present,
                mock_mode=not self.hardware_present,
                i2c_bus=self.i2c_bus,
                i2c_address=hex(self.i2c_addr) if self.i2c_addr is not None else None,
                line1=self._last_rendered_line1 or lcd_text(""),
                line2=self._last_rendered_line2 or lcd_text(""),
                mode=self.mode,
                page=self.page if self.mode == "rotation" else None,
                pages=list(PAGES),
                page_seconds=self.page_seconds,
                message_expires_at=message_expires,
                alert_expires_at=alert_expires,
                last_error=self.last_error,
            )

    # -- worker -------------------------------------------------------------
    def _display_loop(self):
        while not self._stop_event.is_set():
            if self.enabled and not self.hardware_present and self._clock() - self._last_probe >= REPROBE_SECONDS:
                self._init_hardware()
            try:
                self._render(*self.compose())
            except Exception as e:
                logger.error(f"[LCD SERVICE] Render error: {e}")
            self._stop_event.wait(TICK)

    def start(self):
        self._stop_event.clear()
        self._rotation_started = self._clock()
        self._worker_thread = threading.Thread(target=self._display_loop, daemon=True)
        self._worker_thread.start()
        logger.info("[LCD SERVICE] LCD worker thread started")

    def stop(self):
        self._stop_event.set()
        if self._worker_thread:
            self._worker_thread.join(timeout=2.0)
        if self.hardware_present and self._bus is not None:
            try:
                self._lcd_byte(0x01, COMMAND)
                self._bus.write_byte(self.i2c_addr, 0x00)  # backlight off
            except Exception:
                pass
        if self._bus is not None:
            try:
                self._bus.close()
            except Exception:
                pass
        logger.info("[LCD SERVICE] LCD service stopped cleanly.")


_lcd_service: Optional[LCDService] = None


def get_lcd_service() -> LCDService:
    global _lcd_service
    if _lcd_service is None:
        _lcd_service = LCDService()
    return _lcd_service


def start_lcd_service():
    get_lcd_service().start()


def stop_lcd_service():
    get_lcd_service().stop()
