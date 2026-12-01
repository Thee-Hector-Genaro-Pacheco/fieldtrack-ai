import time
import pytest
from fastapi.testclient import TestClient

from main import app
from rgb_service import (
    RGBService,
    MockRGBDriver,
    get_rgb_service,
    start_rgb_service,
    stop_rgb_service,
    VALID_STATES,
    DEFAULT_ZONE,
    UnknownZoneError,
)
from motion_service import get_motion_service
from camera_service import get_camera_service


@pytest.fixture(autouse=True)
def cleanup_rgb():
    """Ensure RGB service is clean before and after each test."""
    service = get_rgb_service()
    service.turn_off()
    yield
    service.turn_off()


def test_rgb_service_mock_mode_initialization():
    service = RGBService()
    assert service.online is True
    assert service.mock_mode is True
    assert service.gpio_pin == 18
    assert service.pixel_count == 8
    assert service.brightness <= 0.2
    assert isinstance(service._driver, MockRGBDriver)


def test_rgb_state_transitions():
    service = RGBService()

    service.set_state("healthy")
    assert service.get_current_state() == "healthy"

    service.set_state("gps_searching")
    assert service.get_current_state() == "gps_searching"

    service.set_state("error")
    assert service.get_current_state() == "error"

    service.set_state("off")
    assert service.get_current_state() == "off"


def test_rgb_invalid_state_handling():
    service = RGBService()
    with pytest.raises(ValueError) as excinfo:
        service.set_state("super_rainbow")
    assert "Invalid state 'super_rainbow'" in str(excinfo.value)


def test_snapshot_override_restores_previous_state():
    service = RGBService()
    service.set_state("gps_searching")
    assert service.get_current_state() == "gps_searching"

    # Trigger snapshot white flash override
    service.trigger_snapshot_flash()
    assert service.get_current_state() == "snapshot"

    # Wait for snapshot override (0.2s) to expire
    time.sleep(0.25)
    assert service.get_current_state() == "gps_searching"


def test_animation_priority_overrides():
    service = RGBService()
    service.set_state("healthy")
    assert service.get_current_state() == "healthy"

    # Motion detected (Priority 80) overrides healthy (Priority 0)
    service.trigger_motion_detected()
    assert service.get_current_state() == "motion_detected"

    # Snapshot (Priority 100) overrides motion_detected (Priority 80)
    service.trigger_snapshot_flash()
    assert service.get_current_state() == "snapshot"

    # After snapshot expires, it returns to active motion_detected
    time.sleep(0.25)
    assert service.get_current_state() == "motion_detected"


def test_start_stop_lifecycle():
    service = get_rgb_service()
    start_rgb_service()
    assert service._worker_thread is not None
    assert service._worker_thread.is_alive()

    stop_rgb_service()
    assert service._worker_thread is None
    assert service.get_current_state() == "off"


def test_motion_event_integration_without_hardware():
    rgb = get_rgb_service()
    rgb.set_state("healthy")
    assert rgb.get_current_state() == "healthy"

    motion = get_motion_service()
    motion.simulate_motion_event()

    # Triggering motion event must set RGB to motion_detected
    assert rgb.get_current_state() == "motion_detected"


def test_fastapi_rgb_endpoints():
    client = TestClient(app)

    # 1. GET /rgb/status
    res = client.get("/rgb/status")
    assert res.status_code == 200
    data = res.json()
    assert data["online"] is True
    assert data["mock_mode"] is True
    assert data["gpio_pin"] == 18
    assert data["pixel_count"] == 8
    assert "current_state" in data
    assert "brightness" in data

    # 2. POST /rgb/state/{state}
    res = client.post("/rgb/state/gps_searching")
    assert res.status_code == 200
    assert res.json()["current_state"] == "gps_searching"

    # 3. POST /rgb/state/invalid_state
    res = client.post("/rgb/state/invalid_state")
    assert res.status_code == 400
    assert "Invalid state" in res.json()["detail"]

    # 4. POST /rgb/test
    res = client.post("/rgb/test")
    assert res.status_code == 200
    assert res.json()["current_state"] == "motion_detected"

    # 5. POST /rgb/off
    res = client.post("/rgb/off")
    assert res.status_code == 200
    assert res.json()["current_state"] == "off"


def test_fastapi_health_endpoint_includes_rgb():
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert "rgb_online" in data
    assert "rgb_state" in data


def _render_color_frame(service):
    driver = service._driver
    assert isinstance(driver, MockRGBDriver)
    zone_frame = [
        (pixels, *service._zone_colors[z])
        for z, pixels in service._zones.items()
        if z in service._zone_colors
    ]
    service._render_frame(driver, "color", 0, service.brightness, zone_frame)
    return driver.pixels


def test_hardware_defaults_match_freenove_module(monkeypatch):
    for var in ("RGB_GPIO_PIN", "RGB_PIXEL_COUNT", "RGB_BRIGHTNESS", "RGB_COLOR_ORDER"):
        monkeypatch.delenv(var, raising=False)
    service = RGBService()
    assert service.gpio_pin == 18
    assert service.pixel_count == 8
    assert service.brightness == 0.2
    assert service.color_order == "GRB"


def test_brightness_env_is_capped(monkeypatch):
    monkeypatch.setenv("RGB_BRIGHTNESS", "0.9")
    assert RGBService().brightness == 0.2


def test_mock_driver_renders_custom_color_scaled_by_brightness():
    service = RGBService()
    service.set_color(200, 100, 50, 0.1)
    assert service.get_current_state() == "color"
    assert _render_color_frame(service) == [(20, 10, 5)] * service.pixel_count


def test_default_zone_covers_whole_module():
    service = RGBService()
    assert service.get_zones() == {DEFAULT_ZONE: tuple(range(8))}
    assert DEFAULT_ZONE == "fieldtrack"


def test_registered_zones_render_independently():
    service = RGBService()
    service.register_zone("front", [0, 1, 2, 3])
    service.register_zone("rear", range(4, 8))

    service.set_color(255, 0, 0, 0.2, zone="front")
    service.set_color(0, 0, 255, 0.1, zone="rear")
    assert _render_color_frame(service) == [(51, 0, 0)] * 4 + [(0, 0, 25)] * 4

    status = service.get_status()
    assert status.zones["front"].color == [255, 0, 0]
    assert status.zones["rear"].brightness == 0.1
    assert status.zones[DEFAULT_ZONE].color is None
    assert status.color is None


def test_switching_from_named_state_clears_stale_zone_colors():
    service = RGBService()
    service.register_zone("front", [0, 1])
    service.register_zone("rear", [6, 7])
    service.set_color(255, 0, 0, 0.2, zone="front")
    service.set_state("healthy")

    service.set_color(0, 255, 0, 0.2, zone="rear")
    pixels = _render_color_frame(service)
    assert pixels[0] == (0, 0, 0)
    assert pixels[7] == (0, 51, 0)


def test_unknown_zone_and_bad_zone_definitions():
    service = RGBService()
    with pytest.raises(UnknownZoneError):
        service.set_color(1, 2, 3, 0.1, zone="garage")
    with pytest.raises(ValueError):
        service.register_zone("bad", [8])
    with pytest.raises(ValueError):
        service.register_zone("empty", [])


def test_custom_color_survives_overrides_until_new_state():
    service = RGBService()
    service.set_color(0, 0, 255, 0.2)

    service.trigger_snapshot_flash()
    assert service.get_current_state() == "snapshot"
    time.sleep(0.25)
    assert service.get_current_state() == "color"

    service.set_state("healthy")
    assert service.get_current_state() == "healthy"
    assert service.get_status().color is None


def test_rgb_color_order_env(monkeypatch):
    monkeypatch.setenv("RGB_COLOR_ORDER", "rgb")
    assert RGBService().color_order == "RGB"

    monkeypatch.setenv("RGB_COLOR_ORDER", "XYZ")
    assert RGBService().color_order == "GRB"

    monkeypatch.delenv("RGB_COLOR_ORDER")
    assert RGBService().color_order == "GRB"


def test_fastapi_rgb_color_endpoint():
    client = TestClient(app)

    res = client.post("/rgb/color", json={"r": 255, "g": 128, "b": 0, "brightness": 0.15})
    assert res.status_code == 200
    data = res.json()
    assert data["current_state"] == "color"
    assert data["color"] == [255, 128, 0]
    assert data["brightness"] == 0.15
    assert data["driver"] == "mock"
    assert data["zones"]["fieldtrack"]["color"] == [255, 128, 0]
    assert data["zones"]["fieldtrack"]["pixels"] == list(range(8))

    # Explicit default zone behaves the same as omitting it
    res = client.post("/rgb/color", json={"r": 1, "g": 2, "b": 3, "brightness": 0.1, "zone": "fieldtrack"})
    assert res.status_code == 200
    assert res.json()["color"] == [1, 2, 3]

    # Unregistered zone
    res = client.post("/rgb/color", json={"r": 1, "g": 2, "b": 3, "zone": "garage"})
    assert res.status_code == 404
    assert "Unknown zone" in res.json()["detail"]

    res = client.post("/rgb/color", json={"r": 255, "g": 128, "b": 0, "brightness": 0.15})

    # Colour is held as the baseline
    res = client.get("/rgb/status")
    assert res.json()["current_state"] == "color"
    assert res.json()["color"] == [255, 128, 0]

    # /rgb/state/{state} still works and replaces the colour
    res = client.post("/rgb/state/healthy")
    assert res.status_code == 200
    assert res.json()["current_state"] == "healthy"
    assert res.json()["color"] is None

    # "color" isn't a valid named state on its own
    res = client.post("/rgb/state/color")
    assert res.status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        {"r": 256, "g": 0, "b": 0, "brightness": 0.1},
        {"r": -1, "g": 0, "b": 0, "brightness": 0.1},
        {"r": 0, "g": 300, "b": 0, "brightness": 0.1},
        {"r": 0, "g": 0, "b": -5, "brightness": 0.1},
        {"r": 0, "g": 0, "b": 0, "brightness": 0.21},
        {"r": 0, "g": 0, "b": 0, "brightness": 1.0},
        {"r": 0, "g": 0, "b": 0, "brightness": -0.1},
        {"g": 0, "b": 0, "brightness": 0.1},
        {"r": "red", "g": 0, "b": 0, "brightness": 0.1},
        {"r": 0, "g": 0, "b": 0, "zone": ""},
        {"r": 0, "g": 0, "b": 0, "zone": "Bad Zone!"},
    ],
)
def test_fastapi_rgb_color_rejects_invalid_values(payload):
    client = TestClient(app)
    client.post("/rgb/state/healthy")

    res = client.post("/rgb/color", json=payload)
    assert res.status_code == 422
    assert client.get("/rgb/status").json()["current_state"] == "healthy"


def test_set_color_rejects_out_of_range_directly():
    service = RGBService()
    with pytest.raises(ValueError):
        service.set_color(0, 0, 0, 0.5)
    with pytest.raises(ValueError):
        service.set_color(0, 999, 0, 0.1)
