import os
import math
import colorsys
import time
import threading
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional, Tuple, List

from models import RGBEffectStatus, RGBStatus, RGBZoneStatus

logger = logging.getLogger("pi-agent")

# Priorities for animation overrides
PRIORITY_SNAPSHOT = 100
PRIORITY_BOOT = 90
PRIORITY_MOTION = 80
PRIORITY_BASELINE = 0

VALID_STATES = {
    "boot",
    "healthy",
    "gps_searching",
    "motion_detected",
    "snapshot",
    "error",
    "off",
}

# Custom solid colour set via POST /rgb/color. Not in VALID_STATES because it
# needs an RGB payload, so /rgb/state/color is rejected.
COLOR_STATE = "color"

# Lighting zones are named groups of pixel indices. "fieldtrack" covers the whole
# Freenove 8-LED module; more zones can be added with RGBService.register_zone().
DEFAULT_ZONE = "fieldtrack"

# Animated effect set via POST /rgb/effect. Like COLOR_STATE it is a baseline
# state, so motion/snapshot/boot overrides still play over it and hand back.
EFFECT_STATE = "effect"
VALID_EFFECTS = ("blink", "breathe", "color_cycle", "rainbow")
MAX_EFFECT_COLORS = 6
MIN_EFFECT_SPEED = 0.1
MAX_EFFECT_SPEED = 5.0
DEFAULT_EFFECT_COLORS: Dict[str, List[Tuple[int, int, int]]] = {
    "blink": [(255, 255, 255)],
    "breathe": [(255, 255, 255)],
    "color_cycle": [(255, 0, 0), (0, 255, 0), (0, 0, 255)],
    "rainbow": [],
}

Color = Tuple[int, int, int]

MAX_BRIGHTNESS = 0.2

VALID_COLOR_ORDERS = {"RGB", "RBG", "GRB", "GBR", "BRG", "BGR"}


class UnknownZoneError(LookupError):
    pass


def _read_board_model() -> str:
    try:
        with open("/proc/device-tree/model", "r") as f:
            return f.read().strip("\x00\n ")
    except OSError:
        return ""


def is_raspberry_pi_5() -> bool:
    return "Raspberry Pi 5" in _read_board_model()


class BaseRGBDriver(ABC):
    """Abstract base class for RGB LED hardware and mock drivers."""

    @abstractmethod
    def set_pixel(self, index: int, r: int, g: int, b: int) -> None:
        """Set the RGB color of a specific pixel (0-indexed)."""
        pass

    @abstractmethod
    def show(self) -> None:
        """Update hardware or mock state with set pixel values."""
        pass

    @abstractmethod
    def clear(self) -> None:
        """Turn off all pixels."""
        pass

    @abstractmethod
    def close(self) -> None:
        """Clean up driver resources."""
        pass


class Pi5RGBDriver(BaseRGBDriver):
    """
    Raspberry Pi 5 WS2812 driver using the RP1 PIO via
    Adafruit-Blinka-Raspberry-Pi5-Neopixel, following Adafruit's Pi5Pixelbuf example.
    Brightness is applied by RGBService before set_pixel, so the pixelbuf runs at 1.0.
    """

    def __init__(self, gpio_pin: int = 18, pixel_count: int = 8, color_order: str = "GRB"):
        self.gpio_pin = gpio_pin
        self.pixel_count = pixel_count
        self.color_order = color_order
        self._pixels = None

        if not is_raspberry_pi_5():
            raise RuntimeError("Pi 5 RGB driver requires a Raspberry Pi 5")

        try:
            import adafruit_pixelbuf  # type: ignore
            import board  # type: ignore
            from adafruit_raspberry_pi5_neopixel_write import neopixel_write  # type: ignore

            pin = getattr(board, f"D{gpio_pin}")

            class Pi5Pixelbuf(adafruit_pixelbuf.PixelBuf):
                def __init__(self, pin, size, **kwargs):
                    self._pin = pin
                    super().__init__(size=size, **kwargs)

                def _transmit(self, buf):
                    neopixel_write(self._pin, buf)

            self._pixels = Pi5Pixelbuf(
                pin,
                pixel_count,
                auto_write=False,
                byteorder=color_order,
                brightness=1.0,
            )
            self._pixels.fill((0, 0, 0))
            self._pixels.show()
            logger.info(
                f"[RGB SERVICE] Pi 5 WS2812 driver initialized on BCM GPIO{gpio_pin} "
                f"with {pixel_count} pixels ({color_order})."
            )
        except Exception as e:
            raise RuntimeError(f"Failed to initialize Pi 5 WS2812 strip on BCM GPIO{gpio_pin}: {e}")

    def set_pixel(self, index: int, r: int, g: int, b: int) -> None:
        if self._pixels is not None and 0 <= index < self.pixel_count:
            self._pixels[index] = (r, g, b)

    def show(self) -> None:
        if self._pixels is not None:
            self._pixels.show()

    def clear(self) -> None:
        if self._pixels is not None:
            self._pixels.fill((0, 0, 0))
            self._pixels.show()

    def close(self) -> None:
        if self._pixels is not None:
            try:
                self.clear()
            except Exception:
                pass
            self._pixels = None


class HardwareRGBDriver(BaseRGBDriver):
    """
    Physical hardware driver for NeoPixel/WS2812B RGB module using rpi_ws281x.
    Note: On Raspberry Pi 5 (RP1 controller), direct DMA /dev/mem access used by
    rpi_ws281x is unsupported. If initialization fails, fallback to MockRGBDriver.
    """

    def __init__(self, gpio_pin: int = 18, pixel_count: int = 8):
        self.gpio_pin = gpio_pin
        self.pixel_count = pixel_count
        self._strip = None

        if os.name == "nt" or not os.path.exists("/proc/device-tree/model"):
            raise RuntimeError("Hardware RGB driver requires Linux Raspberry Pi environment")

        try:
            import rpi_ws281x  # type: ignore
            self._strip = rpi_ws281x.PixelStrip(
                pixel_count,
                gpio_pin,
                800000,
                10,
                False,
                255,
                0,
            )
            self._strip.begin()
            logger.info(f"[RGB SERVICE] Hardware WS2812 driver initialized on BCM GPIO{gpio_pin} with {pixel_count} pixels.")
        except Exception as e:
            raise RuntimeError(f"Failed to initialize hardware WS2812 strip on BCM GPIO{gpio_pin}: {e}")

    def set_pixel(self, index: int, r: int, g: int, b: int) -> None:
        if self._strip is not None and 0 <= index < self.pixel_count:
            import rpi_ws281x  # type: ignore
            color = rpi_ws281x.Color(r, g, b)
            self._strip.setPixelColor(index, color)

    def show(self) -> None:
        if self._strip is not None:
            self._strip.show()

    def clear(self) -> None:
        if self._strip is not None:
            import rpi_ws281x  # type: ignore
            for i in range(self.pixel_count):
                self._strip.setPixelColor(i, rpi_ws281x.Color(0, 0, 0))
            self._strip.show()

    def close(self) -> None:
        if self._strip is not None:
            try:
                self.clear()
            except Exception:
                pass
            self._strip = None


class MockRGBDriver(BaseRGBDriver):
    """Software mock driver for development and non-hardware environments."""

    def __init__(self, pixel_count: int = 8):
        self.pixel_count = pixel_count
        self.pixels: List[Tuple[int, int, int]] = [(0, 0, 0)] * pixel_count

    def set_pixel(self, index: int, r: int, g: int, b: int) -> None:
        if 0 <= index < self.pixel_count:
            self.pixels[index] = (r, g, b)

    def show(self) -> None:
        pass

    def clear(self) -> None:
        self.pixels = [(0, 0, 0)] * self.pixel_count

    def close(self) -> None:
        self.clear()


class RGBService:
    def __init__(self):
        self._lock = threading.Lock()

        # Configurable settings
        self.gpio_pin = int(os.getenv("RGB_GPIO_PIN", "18"))
        self.pixel_count = int(os.getenv("RGB_PIXEL_COUNT", "8"))
        # Default brightness strictly limited to 20% to prevent excessive current draw
        self.brightness = min(MAX_BRIGHTNESS, float(os.getenv("RGB_BRIGHTNESS", "0.2")))
        color_order = os.getenv("RGB_COLOR_ORDER", "GRB").strip().upper()
        if color_order not in VALID_COLOR_ORDERS:
            logger.warning(f"[RGB SERVICE] Invalid RGB_COLOR_ORDER '{color_order}', using GRB.")
            color_order = "GRB"
        self.color_order = color_order
        self.driver_name = "none"

        # Zone layout and per-zone colours used when the baseline state is COLOR_STATE.
        # Zones render in registration order, so a later zone paints over overlapping pixels.
        self._zones: Dict[str, Tuple[int, ...]] = {DEFAULT_ZONE: tuple(range(self.pixel_count))}
        self._zone_colors: Dict[str, Tuple[Tuple[int, int, int], float]] = {}

        # Active effect (only rendered while the baseline state is EFFECT_STATE)
        self._effect: Optional[Dict] = None

        # State management
        self.online = False
        self.mock_mode = False
        self.last_error: Optional[str] = None
        self.last_updated_at = datetime.now(timezone.utc)

        # Baseline state vs Active Override state
        self._baseline_state: str = "off"
        self._override_state: Optional[str] = None
        self._override_expires_at: float = 0.0
        self._override_priority: int = PRIORITY_BASELINE

        # Saved state stack for restoring pre-snapshot override state
        self._saved_override_state: Optional[str] = None
        self._saved_override_expires_at: float = 0.0
        self._saved_override_priority: int = PRIORITY_BASELINE

        # Worker thread
        self._driver: Optional[BaseRGBDriver] = None
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self._init_driver()

    def _init_driver(self):
        try:
            if is_raspberry_pi_5():
                self._driver = Pi5RGBDriver(
                    gpio_pin=self.gpio_pin,
                    pixel_count=self.pixel_count,
                    color_order=self.color_order,
                )
                self.driver_name = "pi5"
            else:
                self._driver = HardwareRGBDriver(gpio_pin=self.gpio_pin, pixel_count=self.pixel_count)
                self.driver_name = "rpi_ws281x"
            self.online = True
            self.mock_mode = False
            logger.info(f"[RGB SERVICE] Active driver: {self.driver_name} on GPIO{self.gpio_pin}.")
        except Exception as e:
            self.online = True
            self.mock_mode = True
            self.last_error = f"Hardware unavailable, using mock mode: {e}"
            self._driver = MockRGBDriver(pixel_count=self.pixel_count)
            self.driver_name = "mock"
            logger.info(f"[RGB SERVICE] Hardware driver unavailable ({e}). Active driver: mock.")

    def start(self):
        with self._lock:
            self._stop_event.clear()
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(target=self._animation_loop, daemon=True)
                self._worker_thread.start()
                logger.info("[RGB SERVICE] Background worker thread started.")
        # Trigger boot animation on startup
        self.trigger_boot_animation()

    def stop(self):
        self._stop_event.set()
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=2.0)
            self._worker_thread = None

        with self._lock:
            self._baseline_state = "off"
            self._override_state = None
            self._override_expires_at = 0.0
            self._override_priority = PRIORITY_BASELINE
            self._saved_override_state = None
            if self._driver:
                try:
                    self._driver.close()
                except Exception as e:
                    logger.error(f"[RGB SERVICE] Error closing driver: {e}")
            logger.info("[RGB SERVICE] Service stopped cleanly and pixels turned off.")

    def get_current_state(self) -> str:
        with self._lock:
            return self._get_active_state_unlocked()

    def set_state(self, state: str) -> None:
        if state not in VALID_STATES:
            raise ValueError(f"Invalid state '{state}'. Valid states: {sorted(list(VALID_STATES))}")

        with self._lock:
            self.last_updated_at = datetime.now(timezone.utc)
            if state == "snapshot":
                self._apply_override("snapshot", duration=0.2, priority=PRIORITY_SNAPSHOT)
            elif state == "boot":
                self._apply_override("boot", duration=2.0, priority=PRIORITY_BOOT)
            elif state == "motion_detected":
                self._apply_override("motion_detected", duration=3.0, priority=PRIORITY_MOTION)
            else:
                # Explicit baseline state change clears active transient overrides
                self._baseline_state = state
                self._override_state = None
                self._override_expires_at = 0.0
                self._override_priority = PRIORITY_BASELINE
                self._saved_override_state = None
                logger.info(f"[RGB SERVICE] Baseline state set to '{state}'. Active overrides cleared.")

    def register_zone(self, name: str, pixels: Iterable[int]) -> None:
        """Register (or redefine) a named lighting zone covering the given pixel indices."""
        indices = tuple(pixels)
        if not name:
            raise ValueError("Zone name must not be empty")
        if not indices:
            raise ValueError(f"Zone '{name}' must contain at least one pixel")
        for i in indices:
            if not 0 <= i < self.pixel_count:
                raise ValueError(f"Pixel {i} is outside 0..{self.pixel_count - 1}")
        with self._lock:
            self._zones[name] = indices
            logger.info(f"[RGB SERVICE] Zone '{name}' registered with pixels {list(indices)}.")

    def get_zones(self) -> Dict[str, Tuple[int, ...]]:
        with self._lock:
            return dict(self._zones)

    def set_color(
        self,
        r: int,
        g: int,
        b: int,
        brightness: Optional[float] = None,
        zone: str = DEFAULT_ZONE,
    ) -> None:
        """Hold a solid colour on a zone's pixels as the baseline state."""
        for v in (r, g, b):
            if not 0 <= v <= 255:
                raise ValueError("RGB values must be between 0 and 255")
        if brightness is None:
            brightness = self.brightness
        if not 0.0 <= brightness <= MAX_BRIGHTNESS:
            raise ValueError(f"Brightness must be between 0.0 and {MAX_BRIGHTNESS}")

        with self._lock:
            if zone not in self._zones:
                raise UnknownZoneError(f"Unknown zone '{zone}'. Registered zones: {sorted(self._zones)}")
            # Coming from a named state: start from a dark strip, not stale zone colours
            if self._baseline_state != COLOR_STATE:
                self._zone_colors.clear()
            self.last_updated_at = datetime.now(timezone.utc)
            self._zone_colors[zone] = ((r, g, b), brightness)
            self._baseline_state = COLOR_STATE
            self._override_state = None
            self._override_expires_at = 0.0
            self._override_priority = PRIORITY_BASELINE
            self._saved_override_state = None
            logger.info(f"[RGB SERVICE] Zone '{zone}' colour set to ({r}, {g}, {b}) at brightness {brightness}.")

    def set_effect(
        self,
        effect: str,
        colors: Optional[List[Color]] = None,
        speed: float = 1.0,
        brightness: Optional[float] = None,
        zone: str = DEFAULT_ZONE,
    ) -> None:
        """Run an animated effect on a zone's pixels as the baseline state.

        speed is seconds per step: one blink phase, one fade direction of breathe,
        one cross-fade of color_cycle, or one pixel of hue shift for rainbow.
        """
        if effect not in VALID_EFFECTS:
            raise ValueError(f"Invalid effect '{effect}'. Valid effects: {list(VALID_EFFECTS)}")
        if not MIN_EFFECT_SPEED <= speed <= MAX_EFFECT_SPEED:
            raise ValueError(f"Speed must be between {MIN_EFFECT_SPEED} and {MAX_EFFECT_SPEED} seconds")
        if brightness is None:
            brightness = self.brightness
        if not 0.0 <= brightness <= MAX_BRIGHTNESS:
            raise ValueError(f"Brightness must be between 0.0 and {MAX_BRIGHTNESS}")
        palette = [tuple(c) for c in colors] if colors else list(DEFAULT_EFFECT_COLORS[effect])
        if len(palette) > MAX_EFFECT_COLORS:
            raise ValueError(f"At most {MAX_EFFECT_COLORS} colors are allowed")
        for c in palette:
            if len(c) != 3 or not all(0 <= v <= 255 for v in c):
                raise ValueError("Each color must be [r, g, b] with values between 0 and 255")

        with self._lock:
            if zone not in self._zones:
                raise UnknownZoneError(f"Unknown zone '{zone}'. Registered zones: {sorted(self._zones)}")
            self.last_updated_at = datetime.now(timezone.utc)
            self._effect = {
                "effect": effect,
                "colors": palette,
                "speed": float(speed),
                "brightness": brightness,
                "zone": zone,
                "started_at": time.monotonic(),
            }
            self._zone_colors.clear()
            self._baseline_state = EFFECT_STATE
            self._override_state = None
            self._override_expires_at = 0.0
            self._override_priority = PRIORITY_BASELINE
            self._saved_override_state = None
            logger.info(
                f"[RGB SERVICE] Effect '{effect}' started on zone '{zone}' "
                f"({len(palette)} colors, {speed}s/step, brightness {brightness})."
            )

    def _apply_override(self, state: str, duration: float, priority: int):
        now = time.time()

        if state == "snapshot":
            # Save active override if valid and unexpired before snapshot
            if self._override_state is not None and self._override_state != "snapshot" and now < self._override_expires_at:
                self._saved_override_state = self._override_state
                self._saved_override_expires_at = self._override_expires_at
                self._saved_override_priority = self._override_priority
            else:
                self._saved_override_state = None

            self._override_state = "snapshot"
            self._override_expires_at = now + duration
            self._override_priority = priority
            logger.info(f"[RGB SERVICE] Triggered temporary snapshot white flash ({duration}s).")
            return

        if self._override_state is None or now >= self._override_expires_at or priority >= self._override_priority:
            self._override_state = state
            self._override_expires_at = now + duration
            self._override_priority = priority
            logger.info(f"[RGB SERVICE] Triggered temporary override '{state}' for {duration}s (priority {priority}).")

    def trigger_boot_animation(self):
        with self._lock:
            self._baseline_state = "healthy"
            self._apply_override("boot", duration=2.0, priority=PRIORITY_BOOT)

    def trigger_motion_detected(self, duration: float = 3.0):
        with self._lock:
            self._apply_override("motion_detected", duration=max(0.5, duration), priority=PRIORITY_MOTION)

    def trigger_snapshot_flash(self):
        with self._lock:
            self._apply_override("snapshot", duration=0.2, priority=PRIORITY_SNAPSHOT)

    def set_error_state(self, error_msg: Optional[str] = None):
        with self._lock:
            if error_msg:
                self.last_error = error_msg
            self.last_updated_at = datetime.now(timezone.utc)
            self._baseline_state = "error"
            self._override_state = None
            self._override_expires_at = 0.0
            self._override_priority = PRIORITY_BASELINE
            self._saved_override_state = None
            logger.info(f"[RGB SERVICE] Error state activated: {error_msg or 'Hardware error'}")

    def turn_off(self):
        self.set_state("off")

    def get_status(self) -> RGBStatus:
        with self._lock:
            current_st = self._get_active_state_unlocked()
            is_color = current_st == COLOR_STATE
            zones = {}
            for name, pixels in self._zones.items():
                entry = self._zone_colors.get(name) if is_color else None
                zones[name] = RGBZoneStatus(
                    pixels=list(pixels),
                    color=list(entry[0]) if entry else None,
                    brightness=entry[1] if entry else None,
                )
            default = zones[DEFAULT_ZONE]
            effect_status = None
            effect_brightness = None
            if current_st == EFFECT_STATE and self._effect is not None:
                effect_status = RGBEffectStatus(
                    effect=self._effect["effect"],
                    colors=[list(c) for c in self._effect["colors"]],
                    speed=self._effect["speed"],
                    brightness=self._effect["brightness"],
                    zone=self._effect["zone"],
                )
                effect_brightness = self._effect["brightness"]
            if default.brightness is not None:
                status_brightness = default.brightness
            elif effect_brightness is not None:
                status_brightness = effect_brightness
            else:
                status_brightness = self.brightness
            return RGBStatus(
                online=self.online,
                mock_mode=self.mock_mode,
                gpio_pin=self.gpio_pin,
                pixel_count=self.pixel_count,
                current_state=current_st,
                brightness=status_brightness,
                last_error=self.last_error,
                last_updated_at=self.last_updated_at,
                driver=self.driver_name,
                color_order=self.color_order,
                color=default.color,
                zones=zones,
                effect=effect_status,
            )

    def _get_active_state_unlocked(self) -> str:
        now = time.time()
        if self._override_state is not None:
            if now < self._override_expires_at:
                return self._override_state
            else:
                expired_state = self._override_state
                self._override_state = None
                self._override_expires_at = 0.0
                self._override_priority = PRIORITY_BASELINE

                # Restore saved override if it was snapshot and saved override hasn't expired
                if expired_state == "snapshot" and self._saved_override_state is not None:
                    if now < self._saved_override_expires_at:
                        self._override_state = self._saved_override_state
                        self._override_expires_at = self._saved_override_expires_at
                        self._override_priority = self._saved_override_priority
                        self._saved_override_state = None
                        logger.info(f"[RGB SERVICE] Snapshot override ended, restored prior override '{self._override_state}'.")
                        return self._override_state
                    self._saved_override_state = None

                if expired_state == "boot":
                    self._baseline_state = "healthy"
                    logger.info("[RGB SERVICE] Boot animation complete, transitioning baseline to healthy.")
                else:
                    logger.info(f"[RGB SERVICE] Override '{expired_state}' ended, restored baseline '{self._baseline_state}'.")

        return self._baseline_state

    def _animation_loop(self):
        frame_idx = 0
        fps = 20
        frame_time = 1.0 / fps

        while not self._stop_event.is_set():
            start_t = time.time()

            with self._lock:
                state = self._get_active_state_unlocked()
                b_factor = self.brightness
                driver = self._driver
                zone_frame = (
                    [(pixels, *self._zone_colors[z]) for z, pixels in self._zones.items() if z in self._zone_colors]
                    if state == COLOR_STATE
                    else []
                )
                effect_frame = None
                if state == EFFECT_STATE and self._effect is not None:
                    effect_frame = (
                        self._effect,
                        self._zones.get(self._effect["zone"], ()),
                        time.monotonic() - self._effect["started_at"],
                    )

            if driver is not None:
                try:
                    self._render_frame(driver, state, frame_idx, b_factor, zone_frame, effect_frame)
                except Exception as e:
                    logger.error(f"[RGB SERVICE] Rendering error: {e}")

            frame_idx += 1
            elapsed = time.time() - start_t
            sleep_t = max(0.005, frame_time - elapsed)
            time.sleep(sleep_t)

    def _render_frame(
        self,
        driver: BaseRGBDriver,
        state: str,
        frame_idx: int,
        brightness: float,
        zone_frame: Optional[List[Tuple[Tuple[int, ...], Tuple[int, int, int], float]]] = None,
        effect_frame: Optional[Tuple[Dict, Tuple[int, ...], float]] = None,
    ):
        n = self.pixel_count

        def scale(r: int, g: int, b: int, factor: float = brightness) -> Tuple[int, int, int]:
            return (
                max(0, min(255, int(r * factor))),
                max(0, min(255, int(g * factor))),
                max(0, min(255, int(b * factor))),
            )

        if state == "boot":
            driver.clear()
            head = frame_idx % n
            trail = (head - 1) % n
            head_rgb = scale(0, 100, 255)
            trail_rgb = scale(0, 20, 100)
            driver.set_pixel(head, *head_rgb)
            driver.set_pixel(trail, *trail_rgb)
            driver.show()

        elif state == "healthy":
            rgb = scale(0, 255, 0)
            for i in range(n):
                driver.set_pixel(i, *rgb)
            driver.show()

        elif state == "gps_searching":
            pulse = (math.sin(frame_idx * 0.15) + 1.0) / 2.0
            blue_val = int(40 + pulse * 215)
            rgb = scale(0, 0, blue_val)
            for i in range(n):
                driver.set_pixel(i, *rgb)
            driver.show()

        elif state == "motion_detected":
            pulse = (math.sin(frame_idx * 0.4) + 1.0) / 2.0
            red_val = int(50 + pulse * 205)
            rgb = scale(red_val, 0, 0)
            for i in range(n):
                driver.set_pixel(i, *rgb)
            driver.show()

        elif state == "snapshot":
            rgb = scale(255, 255, 255)
            for i in range(n):
                driver.set_pixel(i, *rgb)
            driver.show()

        elif state == "error":
            rgb = scale(255, 0, 0)
            for i in range(n):
                driver.set_pixel(i, *rgb)
            driver.show()

        elif state == COLOR_STATE:
            # Pixels outside every coloured zone stay dark
            for i in range(n):
                driver.set_pixel(i, 0, 0, 0)
            for pixels, color, zone_brightness in zone_frame or []:
                rgb = scale(*color, factor=zone_brightness)
                for i in pixels:
                    driver.set_pixel(i, *rgb)
            driver.show()

        elif state == EFFECT_STATE:
            for i in range(n):
                driver.set_pixel(i, 0, 0, 0)
            if effect_frame is not None:
                effect, pixels, elapsed = effect_frame
                for i, color in zip(pixels, effect_colors(effect, len(pixels), elapsed)):
                    driver.set_pixel(i, *scale(*color, factor=effect["brightness"]))
            driver.show()

        elif state == "off":
            driver.clear()


def _blend(a: Color, b: Color, t: float) -> Color:
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def effect_colors(effect: Dict, pixel_count: int, elapsed: float) -> List[Color]:
    """Full-intensity colour for each pixel of an effect `elapsed` seconds after it started.

    Brightness is applied afterwards by the renderer, so this stays a pure function
    of time and is easy to test.
    """
    name = effect["effect"]
    colors: List[Color] = effect["colors"]
    speed: float = effect["speed"]
    steps = elapsed / speed
    step = int(steps)
    frac = steps - step

    if name == "blink":
        # colour 0, off, colour 1, off, ...
        if step % 2 == 1:
            color: Color = (0, 0, 0)
        else:
            color = colors[(step // 2) % len(colors)]
        return [color] * pixel_count

    if name == "breathe":
        # Raised cosine: 0 -> full over one step, full -> 0 over the next
        level = (1.0 - math.cos(math.pi * steps)) / 2.0
        return [_blend((0, 0, 0), colors[0], level)] * pixel_count

    if name == "color_cycle":
        start = colors[step % len(colors)]
        end = colors[(step + 1) % len(colors)]
        eased = frac * frac * (3.0 - 2.0 * frac)  # smoothstep
        return [_blend(start, end, eased)] * pixel_count

    if name == "rainbow":
        # One full hue wheel spread over the pixels, shifted one pixel per step
        out: List[Color] = []
        for i in range(pixel_count):
            hue = ((i + steps) / pixel_count) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
            out.append((int(round(r * 255)), int(round(g * 255)), int(round(b * 255))))
        return out

    return [(0, 0, 0)] * pixel_count


_rgb_service: Optional[RGBService] = None


def get_rgb_service() -> RGBService:
    global _rgb_service
    if _rgb_service is None:
        _rgb_service = RGBService()
    return _rgb_service


def start_rgb_service():
    service = get_rgb_service()
    service.start()


def stop_rgb_service():
    service = get_rgb_service()
    service.stop()
