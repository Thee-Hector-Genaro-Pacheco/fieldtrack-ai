from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from main import app
from weather_service import WeatherService, describe_weather_code


OPEN_METEO_OK = {
    "current": {
        "time": "2026-12-02T07:45",
        "temperature_2m": 17.3,
        "relative_humidity_2m": 62,
        "apparent_temperature": 16.9,
        "weather_code": 2,
        "wind_speed_10m": 9.4,
        "is_day": 1,
    },
    "daily": {"temperature_2m_max": [21.0], "temperature_2m_min": [12.5]},
}


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def query(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


@pytest.fixture(autouse=True)
def no_env_location(monkeypatch):
    monkeypatch.delenv("WEATHER_LAT", raising=False)
    monkeypatch.delenv("WEATHER_LON", raising=False)
    monkeypatch.setenv("WEATHER_ENABLED", "true")


def test_uses_gps_rounded_to_two_decimals():
    http = FakeHTTP([OPEN_METEO_OK])
    s = WeatherService(fetch_json=http, gps_location=lambda: (33.7712345, -118.2987654), clock=Clock())
    assert s.refresh() is True
    q = query(http.urls[0])
    assert q["latitude"] == "33.77" and q["longitude"] == "-118.30"
    # Raw coordinates never appear in the request
    assert "33.771" not in http.urls[0] and "118.298" not in http.urls[0]
    w = s.get_current()
    assert w.status == "ok" and w.stale is False
    assert (w.temperature_c, w.high_c, w.low_c) == (17.3, 21.0, 12.5)
    assert (w.condition, w.icon) == ("Partly cloudy", "partly_cloudy")
    assert w.location_source == "gps"


def test_falls_back_to_last_gps_then_config(monkeypatch):
    gps = [(33.77, -118.3)]
    http = FakeHTTP([OPEN_METEO_OK, OPEN_METEO_OK, OPEN_METEO_OK])
    s = WeatherService(fetch_json=http, gps_location=lambda: gps[0], clock=Clock())
    s.refresh()
    gps[0] = None
    s.refresh()
    assert s.get_current().location_source == "last_gps"
    assert query(http.urls[1])["latitude"] == "33.77"

    monkeypatch.setenv("WEATHER_LAT", "40.712776")
    monkeypatch.setenv("WEATHER_LON", "-74.005974")
    s2 = WeatherService(fetch_json=http, gps_location=lambda: None, clock=Clock())
    s2.refresh()
    q = query(http.urls[2])
    assert (q["latitude"], q["longitude"]) == ("40.71", "-74.01")
    assert s2.get_current().location_source == "config"


def test_no_location_does_not_call_api():
    http = FakeHTTP([])
    s = WeatherService(fetch_json=http, gps_location=lambda: None, clock=Clock())
    assert s.refresh() is False
    assert http.urls == []
    w = s.get_current()
    assert w.status == "no_location"
    assert w.temperature_c is None


def test_network_failure_keeps_last_value_marked_stale():
    clock = Clock()
    http = FakeHTTP([OPEN_METEO_OK, OSError("timed out")])
    s = WeatherService(fetch_json=http, gps_location=lambda: (33.77, -118.3), clock=clock)
    s.refresh()
    clock.t += 900
    assert s.refresh() is False
    w = s.get_current()
    assert w.status == "stale" and w.stale is True
    assert w.temperature_c == 17.3
    assert "timed out" in w.last_error
    # Retry sooner than the 15-minute interval
    assert (w.next_fetch_at.timestamp() - clock.t) <= 60


def test_old_data_is_stale_even_without_a_failed_attempt():
    clock = Clock()
    s = WeatherService(fetch_json=FakeHTTP([OPEN_METEO_OK]), gps_location=lambda: (1.0, 2.0), clock=clock)
    s.refresh()
    clock.t += 2 * 900 + 1
    assert s.get_current().stale is True


def test_failure_with_no_previous_data_is_unavailable():
    s = WeatherService(fetch_json=FakeHTTP([OSError("no route")]), gps_location=lambda: (1.0, 2.0), clock=Clock())
    s.refresh()
    w = s.get_current()
    assert w.status == "unavailable" and w.stale is False


def test_refresh_interval_default_is_15_minutes():
    clock = Clock()
    s = WeatherService(fetch_json=FakeHTTP([OPEN_METEO_OK]), gps_location=lambda: (1.0, 2.0), clock=clock)
    s.refresh()
    assert s.get_current().next_fetch_at.timestamp() - clock.t == 900


def test_weather_codes():
    assert describe_weather_code(0) == ("Clear", "clear")
    assert describe_weather_code(95)[1] == "thunderstorm"
    assert describe_weather_code(1234) == ("Unknown", "unknown")
    assert describe_weather_code(None) == ("Unknown", "unknown")


def test_live_gps_location_ignores_simulated_source(monkeypatch):
    from types import SimpleNamespace

    import weather_service

    fake = SimpleNamespace(source="mock", fix=True, latitude=33.7, longitude=-118.2)
    monkeypatch.setattr("gps_reader.get_telemetry", lambda: fake)
    assert weather_service._live_gps_location() is None
    fake.source = "live"
    assert weather_service._live_gps_location() == (33.7, -118.2)


def test_weather_endpoint():
    res = TestClient(app).get("/weather/current")
    assert res.status_code == 200
    body = res.json()
    assert "latitude" not in body and "longitude" not in body
