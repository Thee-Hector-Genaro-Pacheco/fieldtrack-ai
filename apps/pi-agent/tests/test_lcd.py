from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import lcd_service
from lcd_service import (
    CANDIDATE_ADDRESSES,
    DEGREE,
    LCDService,
    PAGES,
    get_lcd_service,
    lcd_text,
    start_lcd_service,
    stop_lcd_service,
    to_lcd_codes,
)
from main import app


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def weather(**kw):
    base = dict(temperature_c=18.4, condition="Partly cloudy", stale=False)
    return SimpleNamespace(**{**base, **kw})


def env(**kw):
    base = dict(temperature_c=22.1, humidity_pct=45.0, comfort="comfortable", quality="good", simulated=False)
    return SimpleNamespace(**{**base, **kw})


def telemetry(**kw):
    health = SimpleNamespace(status="healthy", cpu_temperature_c=47.4)
    base = dict(source="live", fix=True, satellites_used=6, hdop=1.2, device_health=health)
    return SimpleNamespace(**{**base, **kw})


def make_service(clock=None, **sources):
    defaults = {
        "weather": lambda: weather(),
        "environment": lambda: env(),
        "telemetry": lambda: telemetry(),
        "camera_online": lambda: True,
    }
    defaults.update(sources)
    return LCDService(
        sources=defaults,
        clock=clock or Clock(),
        local_now=lambda: datetime(2026, 12, 2, 7, 48, 34),
        probe_hardware=False,
    )


def page(service, name):
    return service._page_lines(name)


# --- text helpers ------------------------------------------------------------

def test_lcd_text_pads_and_truncates():
    assert lcd_text("HI") == "HI" + " " * 14
    assert lcd_text("X" * 20) == "X" * 16


def test_degree_sign_maps_to_hd44780_rom_code():
    assert to_lcd_codes(f"20{DEGREE}C") == [ord("2"), ord("0"), 0xDF, ord("C")]
    assert to_lcd_codes("é") == [ord("?")]


def test_address_scan_covers_pcf8574_and_pcf8574a():
    assert CANDIDATE_ADDRESSES[:2] == [0x27, 0x3F]
    assert set(CANDIDATE_ADDRESSES) == set(range(0x20, 0x28)) | set(range(0x38, 0x40))
    assert len(CANDIDATE_ADDRESSES) == 16


# --- pages ---------------------------------------------------------------------

def test_time_page():
    assert page(make_service(), "time") == ("Wed 02 Dec 2026", "07:48:34")


def test_outdoor_page_and_stale_marker():
    s = make_service()
    assert page(s, "outdoor") == (f"OUT 18.4{DEGREE}C", "PARTLY CLOUDY")
    s = make_service(weather=lambda: weather(stale=True))
    l1, _ = page(s, "outdoor")
    assert lcd_text(l1).endswith("OLD")
    s = make_service(weather=lambda: weather(temperature_c=None))
    assert page(s, "outdoor") == ("OUTDOOR", "NO WEATHER DATA")


def test_indoor_page_shows_temp_humidity_and_simulated_flag():
    s = make_service()
    assert page(s, "indoor") == (f"IN 22.1{DEGREE}C 45%", "COMFORTABLE")
    s = make_service(environment=lambda: env(simulated=True))
    assert lcd_text(page(s, "indoor")[1]).endswith("SIM")
    s = make_service(environment=lambda: env(temperature_c=None, humidity_pct=None, quality="error"))
    assert page(s, "indoor") == ("INDOOR", "SENSOR ERROR")


def test_fahrenheit_units(monkeypatch):
    monkeypatch.setenv("LCD_TEMP_UNIT", "F")
    s = make_service()
    assert page(s, "indoor")[0] == f"IN 71.8{DEGREE}F 45%"


def test_gps_page():
    assert page(make_service(), "gps") == ("GPS FIX", "SATS 6 HDOP 1.2")
    s = make_service(telemetry=lambda: telemetry(source="mock", satellites_used=8))
    assert page(s, "gps") == ("GPS SIMULATED", "SATS 8")


def test_system_page():
    assert page(make_service(), "system") == ("SYS HEALTHY", f"CPU 47{DEGREE}C CAM ON")


def test_every_page_fits_16_chars():
    s = make_service()
    for name in PAGES:
        l1, l2 = page(s, name)
        assert len(l1) <= 16 and len(l2) <= 16, (name, l1, l2)


def test_failing_source_does_not_break_page():
    def boom():
        raise RuntimeError("down")

    s = make_service(weather=boom)
    assert page(s, "outdoor") == ("OUTDOOR", "UNAVAILABLE")


# --- rotation and overrides ------------------------------------------------------

def test_rotation_cycles_pages_by_page_seconds(monkeypatch):
    monkeypatch.setenv("LCD_PAGE_SECONDS", "4")
    clock = Clock()
    s = make_service(clock=clock)
    s._rotation_started = clock.t
    seen = []
    for i in range(len(PAGES) + 1):
        clock.t = 1000.0 + i * 4 + 0.1
        s.compose()
        seen.append(s.page)
    assert seen == list(PAGES) + [PAGES[0]]
    assert s.mode == "rotation"


def test_custom_message_then_back_to_rotation():
    clock = Clock()
    s = make_service(clock=clock)
    s.show_message("HELLO", "WORLD", 30)
    assert s.compose() == ("HELLO", "WORLD")
    assert s.mode == "message"
    clock.t += 31
    s.compose()
    assert s.mode == "rotation"


def test_clear_message_returns_to_rotation():
    s = make_service()
    s.show_message("HELLO", "WORLD", 300)
    s.clear_message()
    s.compose()
    assert s.mode == "rotation"


def test_message_rejects_long_lines():
    with pytest.raises(ValueError):
        make_service().show_message("X" * 17, "", 10)


def test_motion_alert_beats_message_and_lasts_cooldown():
    clock = Clock()
    s = make_service(clock=clock)
    s.show_message("HELLO", "WORLD", 300)
    s.notify_motion(ts=datetime(2026, 12, 2, 15, 48, 34, tzinfo=timezone.utc), duration=10)
    l1, l2 = s.compose()
    assert l1 == "MOTION DETECTED"
    assert len(l2) == 8 and l2.count(":") == 2  # local HH:MM:SS
    assert s.mode == "alert"
    clock.t += 9
    assert s.compose()[0] == "MOTION DETECTED"
    clock.t += 2
    # Alert over: the still-valid message comes back
    assert s.compose() == ("HELLO", "WORLD")


def test_snapshot_does_not_cut_motion_alert_short():
    s = make_service()
    s.notify_motion("12:34:56", duration=10)
    s.notify_snapshot("12:34:57")
    assert s.compose() == ("MOTION DETECTED", "12:34:56")


def test_status_reports_preview_lines():
    s = make_service()
    s.show_message("HELLO", "WORLD", 30)
    s._render(*s.compose())
    st = s.get_status()
    assert st.line1 == lcd_text("HELLO")
    assert st.line2 == lcd_text("WORLD")
    assert st.mode == "message"
    assert st.mock_mode is True
    assert st.message_expires_at is not None


# --- hardware plumbing (mocked bus) ------------------------------------------------

def test_double_buffering_cache():
    s = make_service()
    s._render("FIELDTRACK AI", "EDGE TELEMETRY")
    with patch.object(s, "_write_string_to_lcd") as mock_write:
        s.hardware_present = True
        s._render("FIELDTRACK AI", "EDGE TELEMETRY")
        mock_write.assert_not_called()


def test_write_nibble_and_lcd_byte():
    s = make_service()
    s.hardware_present = True
    s.i2c_addr = 0x27
    s._bus = MagicMock()
    s._write_nibble(0x30, 0)
    assert s._bus.write_byte.call_count == 3
    s._bus.reset_mock()
    s._lcd_byte(0x28, 0)
    assert s._bus.write_byte.call_count == 6


def test_i2c_error_drops_to_mock():
    s = make_service()
    s.hardware_present = True
    s.i2c_addr = 0x27
    s._bus = MagicMock()
    s._bus.write_byte.side_effect = OSError("I2C bus error")
    s._lcd_byte(0x01, 0)
    assert s.hardware_present is False
    assert "I2C bus error" in s.last_error


def test_probe_finds_backpack_at_non_default_address(monkeypatch):
    bus = MagicMock()

    def write_byte(addr, value):
        if addr != 0x23:
            raise OSError("nack")

    bus.write_byte.side_effect = write_byte
    fake_smbus2 = SimpleNamespace(SMBus=lambda n: bus)
    monkeypatch.setitem(__import__("sys").modules, "smbus2", fake_smbus2)
    monkeypatch.setenv("LCD_ENABLED", "true")
    with patch.object(LCDService, "_init_hd44780_display"):
        s = LCDService(probe_hardware=True)
    assert s.hardware_present is True
    assert s.i2c_addr == 0x23


def test_probe_with_nothing_on_bus_reports_mock(monkeypatch):
    bus = MagicMock()
    bus.write_byte.side_effect = OSError("nack")
    monkeypatch.setitem(__import__("sys").modules, "smbus2", SimpleNamespace(SMBus=lambda n: bus))
    monkeypatch.setenv("LCD_ENABLED", "true")
    s = LCDService(probe_hardware=True)
    assert s.hardware_present is False
    assert "No PCF8574 backpack answered" in s.last_error


def test_start_and_stop_lcd_service():
    service = get_lcd_service()
    start_lcd_service()
    assert service._worker_thread is not None and service._worker_thread.is_alive()
    stop_lcd_service()
    assert service._stop_event.is_set()


# --- HTTP ------------------------------------------------------------------------------

def test_lcd_endpoints():
    client = TestClient(app)
    res = client.post("/lcd/message", json={"line1": "HELLO", "line2": "20" + DEGREE + "C", "duration_seconds": 5})
    assert res.status_code == 200
    assert res.json()["message_expires_at"] is not None
    assert client.get("/lcd/status").status_code == 200
    res = client.delete("/lcd/message")
    assert res.status_code == 200
    assert res.json()["message_expires_at"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"line1": "X" * 17},
        {"line2": "Y" * 17},
        {"line1": "tab\there"},
        {"line1": "ok", "duration_seconds": 0},
        {"line1": "ok", "duration_seconds": 3601},
    ],
)
def test_lcd_message_validation(payload):
    assert TestClient(app).post("/lcd/message", json=payload).status_code == 422
