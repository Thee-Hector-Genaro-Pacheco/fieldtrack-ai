import colorsys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from main import app
from rgb_service import (
    DEFAULT_ZONE,
    EFFECT_STATE,
    MAX_BRIGHTNESS,
    MockRGBDriver,
    RGBService,
    UnknownZoneError,
    effect_colors,
    get_rgb_service,
)

RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
OFF = (0, 0, 0)


@pytest.fixture(autouse=True)
def cleanup_rgb():
    service = get_rgb_service()
    service.turn_off()
    yield
    service.turn_off()


def make_effect(name, colors, speed=1.0, brightness=0.2):
    return {"effect": name, "colors": colors, "speed": speed, "brightness": brightness}


def render(service, elapsed):
    """Render the service's current effect at `elapsed` seconds into a fresh mock driver."""
    driver = MockRGBDriver(pixel_count=service.pixel_count)
    effect = service._effect
    pixels = service._zones[effect["zone"]]
    service._render_frame(driver, EFFECT_STATE, 0, service.brightness, None, (effect, pixels, elapsed))
    return driver.pixels


# --- effect maths -----------------------------------------------------------

def test_blink_alternates_colors_and_off():
    fx = make_effect("blink", [RED, BLUE], speed=0.5)
    assert effect_colors(fx, 8, 0.0) == [RED] * 8
    assert effect_colors(fx, 8, 0.6) == [OFF] * 8
    assert effect_colors(fx, 8, 1.1) == [BLUE] * 8
    assert effect_colors(fx, 8, 1.6) == [OFF] * 8
    assert effect_colors(fx, 8, 2.1) == [RED] * 8


def test_breathe_fades_up_then_down():
    fx = make_effect("breathe", [GREEN], speed=1.0)
    assert effect_colors(fx, 8, 0.0)[0] == OFF
    assert effect_colors(fx, 8, 1.0)[0] == GREEN
    assert effect_colors(fx, 8, 2.0)[0] == OFF
    rising = [effect_colors(fx, 1, t / 10)[0][1] for t in range(11)]
    falling = [effect_colors(fx, 1, 1 + t / 10)[0][1] for t in range(11)]
    assert rising == sorted(rising)
    assert falling == sorted(falling, reverse=True)
    # Smooth: no jump bigger than ~a quarter of full scale between 0.1s samples
    assert max(abs(a - b) for a, b in zip(rising, rising[1:])) < 64


def test_color_cycle_cross_fades_between_colors():
    fx = make_effect("color_cycle", [RED, GREEN, BLUE], speed=1.0)
    assert effect_colors(fx, 8, 0.0) == [RED] * 8
    mid = effect_colors(fx, 8, 0.5)[0]
    assert mid[0] in range(120, 136) and mid[1] in range(120, 136) and mid[2] == 0
    assert effect_colors(fx, 8, 1.0) == [GREEN] * 8
    assert effect_colors(fx, 8, 2.0) == [BLUE] * 8
    # Wraps back to the first colour
    assert effect_colors(fx, 8, 3.0) == [RED] * 8


def test_rainbow_spreads_hue_across_all_pixels_and_moves():
    fx = make_effect("rainbow", [], speed=0.5)
    frame = effect_colors(fx, 8, 0.0)
    assert len(frame) == 8
    assert len(set(frame)) == 8
    hues = [colorsys.rgb_to_hsv(*(c / 255 for c in px))[0] for px in frame]
    for i, h in enumerate(hues):
        assert h == pytest.approx(i / 8, abs=0.01)
    # After one step every pixel shows its neighbour's previous colour
    assert effect_colors(fx, 8, 0.5) == frame[1:] + frame[:1]


# --- service behaviour --------------------------------------------------------

def test_set_effect_becomes_baseline_and_reports_status():
    service = RGBService()
    service.set_effect("color_cycle", [RED, BLUE], speed=0.3, brightness=0.1)
    assert service.get_current_state() == EFFECT_STATE
    status = service.get_status()
    assert status.current_state == "effect"
    assert status.effect.effect == "color_cycle"
    assert status.effect.colors == [list(RED), list(BLUE)]
    assert status.effect.speed == 0.3
    assert status.effect.zone == DEFAULT_ZONE
    assert status.brightness == 0.1
    assert status.color_order == "GRB"


def test_effect_defaults_colors_when_none_given():
    service = RGBService()
    service.set_effect("color_cycle")
    assert len(service._effect["colors"]) >= 2
    service.set_effect("breathe")
    assert len(service._effect["colors"]) == 1


def test_effect_output_respects_brightness_cap():
    service = RGBService()
    service.set_effect("blink", [(255, 255, 255)], brightness=MAX_BRIGHTNESS)
    pixels = render(service, 0.0)
    assert pixels == [(51, 51, 51)] * 8
    service.set_effect("rainbow", brightness=MAX_BRIGHTNESS)
    for px in render(service, 0.37):
        assert max(px) <= int(255 * MAX_BRIGHTNESS)


def test_effect_only_lights_its_zone():
    service = RGBService()
    service.register_zone("front", [0, 1])
    service.set_effect("blink", [RED], brightness=0.2, zone="front")
    pixels = render(service, 0.0)
    assert pixels[:2] == [(51, 0, 0)] * 2
    assert pixels[2:] == [OFF] * 6


def test_effect_validation():
    service = RGBService()
    with pytest.raises(ValueError):
        service.set_effect("strobe")
    with pytest.raises(ValueError):
        service.set_effect("blink", speed=0.05)
    with pytest.raises(ValueError):
        service.set_effect("blink", speed=5.5)
    with pytest.raises(ValueError):
        service.set_effect("blink", brightness=0.3)
    with pytest.raises(ValueError):
        service.set_effect("color_cycle", [RED] * 7)
    with pytest.raises(ValueError):
        service.set_effect("blink", [(256, 0, 0)])
    with pytest.raises(UnknownZoneError):
        service.set_effect("blink", zone="nope")


@pytest.mark.parametrize(
    "replace",
    [
        lambda s: s.set_color(0, 0, 255),
        lambda s: s.set_state("healthy"),
        lambda s: s.set_effect("rainbow"),
        lambda s: s.turn_off(),
    ],
    ids=["color", "state", "effect", "off"],
)
def test_effect_runs_until_replaced(replace):
    service = RGBService()
    service.set_effect("breathe", [GREEN])
    time.sleep(0.05)
    assert service.get_current_state() == EFFECT_STATE
    replace(service)
    status = service.get_status()
    if status.current_state != EFFECT_STATE:
        assert status.effect is None
    else:
        assert status.effect.effect == "rainbow"


def test_motion_and_snapshot_override_effect_then_return():
    service = RGBService()
    service.set_effect("color_cycle", [RED, BLUE])

    service.trigger_motion_detected()
    assert service.get_current_state() == "motion_detected"
    service._override_expires_at = time.time() - 0.01
    assert service.get_current_state() == EFFECT_STATE

    service.trigger_snapshot_flash()
    assert service.get_current_state() == "snapshot"
    time.sleep(0.25)
    assert service.get_current_state() == EFFECT_STATE
    assert service.get_status().effect.effect == "color_cycle"


def test_worker_animates_effect_on_mock_driver():
    service = RGBService()
    driver = service._driver
    assert isinstance(driver, MockRGBDriver)
    service.set_effect("blink", [RED], speed=0.1, brightness=0.2)
    service._stop_event.clear()
    worker = threading.Thread(target=service._animation_loop, daemon=True)
    worker.start()
    seen = set()
    deadline = time.time() + 1.0
    while time.time() < deadline and len(seen) < 2:
        seen.add(driver.pixels[0])
        time.sleep(0.01)
    service._stop_event.set()
    worker.join(timeout=1.0)
    assert seen == {(51, 0, 0), OFF}


# --- HTTP endpoint ------------------------------------------------------------

def test_effect_endpoint_starts_effect():
    client = TestClient(app)
    res = client.post(
        "/rgb/effect",
        json={"effect": "color_cycle", "colors": [[255, 0, 0], [0, 0, 255]], "speed": 0.5, "brightness": 0.15},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["current_state"] == "effect"
    assert body["effect"] == {
        "effect": "color_cycle",
        "colors": [[255, 0, 0], [0, 0, 255]],
        "speed": 0.5,
        "brightness": 0.15,
        "zone": "fieldtrack",
    }

    res = client.post("/rgb/off")
    assert res.json()["current_state"] == "off"
    assert res.json()["effect"] is None


def test_effect_endpoint_defaults():
    client = TestClient(app)
    res = client.post("/rgb/effect", json={"effect": "rainbow"})
    assert res.status_code == 200
    body = res.json()["effect"]
    assert body["speed"] == 1.0
    assert body["brightness"] == 0.2
    assert body["zone"] == "fieldtrack"


@pytest.mark.parametrize(
    "payload",
    [
        {"effect": "strobe"},
        {"effect": "blink", "speed": 0.05},
        {"effect": "blink", "speed": 5.1},
        {"effect": "blink", "brightness": 0.21},
        {"effect": "blink", "colors": [[255, 0]]},
        {"effect": "blink", "colors": [[255, 0, 300]]},
        {"effect": "blink", "colors": [[1, 2, 3]] * 7},
        {"effect": "blink", "colors": []},
        {"effect": "blink", "zone": "Bad Zone"},
        {},
    ],
)
def test_effect_endpoint_rejects_invalid_payloads(payload):
    client = TestClient(app)
    res = client.post("/rgb/effect", json=payload)
    assert res.status_code == 422


def test_effect_endpoint_unknown_zone_is_404():
    client = TestClient(app)
    res = client.post("/rgb/effect", json={"effect": "blink", "zone": "nope"})
    assert res.status_code == 404
