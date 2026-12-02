import os

import pytest
from fastapi.testclient import TestClient

from environment_service import (
    BaseEnvironmentDriver,
    EnvironmentService,
    IIODHT11Driver,
    MockEnvironmentDriver,
    SensorReadError,
    comfort_label,
)
from main import app


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class ScriptedDriver(BaseEnvironmentDriver):
    """Returns queued readings; an Exception instance in the queue is raised."""

    name = "scripted"

    def __init__(self, script):
        self.script = list(script)

    def read(self):
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    # Retry spacing is the sensor's 2 s minimum; don't actually wait in tests
    monkeypatch.setattr("environment_service.RETRY_DELAY", 0.0)


def make(script, clock=None, **env):
    for k, v in env.items():
        os.environ[k] = v
    try:
        return EnvironmentService(driver=ScriptedDriver(script), clock=clock or Clock())
    finally:
        for k in env:
            del os.environ[k]


def test_comfort_labels():
    assert comfort_label(None) is None
    assert comfort_label(25) == "dry"
    assert comfort_label(45) == "comfortable"
    assert comfort_label(61) == "humid"


def test_good_reading():
    s = make([(22.0, 45.0)])
    assert s.read_once() is True
    r = s.get_reading()
    assert (r.temperature_c, r.humidity_pct, r.comfort, r.quality) == (22.0, 45.0, "comfortable", "good")
    assert r.simulated is False
    assert r.last_read_at is not None


def test_retries_then_succeeds():
    s = make([SensorReadError("EIO"), SensorReadError("EIO"), (21.0, 40.0)], ENV_READ_RETRIES="2")
    assert s.read_once() is True
    r = s.get_reading()
    assert r.temperature_c == 21.0
    assert r.failed_reads == 2
    assert r.consecutive_failures == 0


def test_all_retries_fail_reports_error_with_no_data():
    s = make([SensorReadError("EIO")] * 3, ENV_READ_RETRIES="2")
    assert s.read_once() is False
    r = s.get_reading()
    assert r.quality == "error"
    assert r.temperature_c is None
    assert "EIO" in r.last_error
    assert r.consecutive_failures == 1


def test_median_filters_outlier():
    s = make([(22.0, 45.0), (22.2, 46.0), (35.0, 90.0)], ENV_MEDIAN_WINDOW="5")
    for _ in range(3):
        s.read_once()
    r = s.get_reading()
    assert r.temperature_c == 22.2
    assert r.humidity_pct == 46.0


def test_implausible_reading_is_rejected():
    s = make([(150.0, 45.0), (22.0, 45.0)], ENV_READ_RETRIES="1")
    assert s.read_once() is True
    assert s.get_reading().temperature_c == 22.0
    assert s.get_reading().failed_reads == 1


def test_quality_goes_stale():
    clock = Clock()
    s = make([(22.0, 45.0)], clock=clock, ENV_STALE_AFTER_SECONDS="60")
    s.read_once()
    clock.t += 61
    r = s.get_reading()
    assert r.quality == "stale"
    assert r.temperature_c == 22.0
    assert r.age_seconds == 61.0


def test_history_buckets_per_minute_and_rolls_off_after_24h():
    clock = Clock(1_000_020.0)
    s = make([(20.0, 40.0)] * 3 + [(24.0, 50.0)], clock=clock, ENV_MEDIAN_WINDOW="1")
    s.read_once()
    clock.t += 5
    s.read_once()  # same minute -> same bucket
    clock.t += 60
    s.read_once()
    h = s.get_history()
    assert len(h.points) == 2
    assert h.bucket_seconds == 60
    clock.t += 25 * 3600
    s.read_once()
    h = s.get_history()
    assert len(h.points) == 1
    assert h.points[0].temperature_c == 24.0


def test_poll_interval_never_below_two_seconds():
    s = make([], ENV_POLL_SECONDS="0.5")
    assert s.poll_seconds >= 2.0


def test_iio_driver_reads_milli_units(tmp_path):
    dev = tmp_path / "iio:device0"
    dev.mkdir()
    (dev / "name").write_text("dht11@4\n")
    (dev / "in_temp_input").write_text("22500\n")
    (dev / "in_humidityrelative_input").write_text("41000\n")
    found = IIODHT11Driver.find(str(tmp_path / "iio:device*"))
    assert found == str(dev)
    assert IIODHT11Driver(found).read() == (22.5, 41.0)


def test_iio_driver_raises_on_missing_attr(tmp_path):
    with pytest.raises(SensorReadError):
        IIODHT11Driver(str(tmp_path)).read()


def test_auto_mode_without_iio_falls_back_to_simulated(monkeypatch):
    monkeypatch.setenv("ENV_SENSOR", "auto")
    monkeypatch.setattr(IIODHT11Driver, "find", staticmethod(lambda pattern=None: None))
    s = EnvironmentService()
    assert isinstance(s.driver, MockEnvironmentDriver)
    s.read_once()
    r = s.get_reading()
    assert r.simulated is True
    assert r.quality == "good"


def test_environment_endpoints_and_health():
    with TestClient(app) as client:
        from environment_service import get_environment_service

        get_environment_service().read_once()
        cur = client.get("/environment/current").json()
        assert cur["simulated"] is True
        assert cur["quality"] in ("good", "stale")
        hist = client.get("/environment/history?hours=1").json()
        assert hist["simulated"] is True and len(hist["points"]) >= 1
        health = client.get("/health").json()
        assert health["environment_simulated"] is True
        assert "environment_quality" in health
        assert client.get("/environment/history?hours=48").status_code == 422
