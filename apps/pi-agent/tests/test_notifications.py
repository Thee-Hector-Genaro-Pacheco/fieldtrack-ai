import json
from datetime import datetime, time as dtime, timezone

import pytest
from fastapi.testclient import TestClient

from main import app
from models import NotificationSettings
from notification_service import (
    Notification,
    NotificationError,
    NotificationProvider,
    NotificationService,
    NtfyProvider,
    in_quiet_hours,
)

TOPIC = "ft-test-" + "x" * 24


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class RecordingPost:
    def __init__(self, status=200, exc=None):
        self.calls = []
        self.status = status
        self.exc = exc

    def __call__(self, url, body, headers, timeout):
        self.calls.append((url, body.decode(), headers))
        if self.exc:
            raise self.exc
        return self.status


class FakeProvider(NotificationProvider):
    name = "fake"

    def __init__(self, configured=True, fail=False):
        self.configured = configured
        self.fail = fail
        self.sent = []

    def is_configured(self):
        return self.configured

    def send(self, notification):
        if self.fail:
            raise NotificationError("boom")
        self.sent.append(notification)


def make(tmp_path, provider=None, clock=None, local=dtime(12, 0), **settings):
    s = NotificationService(
        providers=[provider or FakeProvider()],
        settings_file=tmp_path / "settings.json",
        clock=clock or Clock(),
        local_now=lambda: datetime(2026, 12, 2, local.hour, local.minute).astimezone(),
        background=False,
    )
    if settings:
        s.update_settings(NotificationSettings(**{**s.settings.model_dump(), **settings}))
    return s


TS = datetime(2026, 12, 2, 15, 48, 34, tzinfo=timezone.utc)


def test_quiet_hours_logic():
    assert in_quiet_hours(dtime(23, 0), dtime(22, 0), dtime(7, 0)) is True
    assert in_quiet_hours(dtime(6, 59), dtime(22, 0), dtime(7, 0)) is True
    assert in_quiet_hours(dtime(7, 0), dtime(22, 0), dtime(7, 0)) is False
    assert in_quiet_hours(dtime(13, 0), dtime(12, 0), dtime(14, 0)) is True
    assert in_quiet_hours(dtime(13, 0), None, None) is False
    assert in_quiet_hours(dtime(13, 0), dtime(9, 0), dtime(9, 0)) is False


def test_disarmed_sends_nothing(tmp_path):
    p = FakeProvider()
    s = make(tmp_path, p, armed=False)
    assert s.notify_motion(TS) == "disarmed"
    assert p.sent == []


def test_armed_sends_text_only_alert(tmp_path):
    p = FakeProvider()
    s = make(tmp_path, p, armed=True)
    assert s.notify_motion(TS) is None
    assert len(p.sent) == 1
    msg = p.sent[0].message
    local = TS.astimezone().strftime("%H:%M:%S")
    assert msg == f"Motion detected at {local}"
    assert s.get_status().last_alert_at is not None


def test_cooldown_blocks_repeat_alerts(tmp_path):
    clock = Clock()
    p = FakeProvider()
    s = make(tmp_path, p, clock=clock, armed=True, cooldown_seconds=300)
    s.notify_motion(TS)
    clock.t += 299
    assert s.notify_motion(TS) == "cooldown"
    assert s.get_status().cooldown_remaining_seconds == 1.0
    clock.t += 2
    assert s.notify_motion(TS) is None
    assert len(p.sent) == 2


def test_quiet_hours_suppress(tmp_path):
    p = FakeProvider()
    s = make(tmp_path, p, local=dtime(23, 30), armed=True, quiet_start="22:00", quiet_end="07:00")
    assert s.notify_motion(TS) == "quiet hours"
    assert s.get_status().in_quiet_hours is True
    assert p.sent == []


def test_unconfigured_provider_is_skipped(tmp_path):
    s = make(tmp_path, FakeProvider(configured=False), armed=True)
    assert s.notify_motion(TS) == "no provider configured"


def test_failed_delivery_is_recorded(tmp_path):
    s = make(tmp_path, FakeProvider(fail=True), armed=True)
    s.notify_motion(TS)
    st = s.get_status()
    assert st.last_result == "failed"
    assert "boom" in st.last_error
    assert st.last_alert_at is None


def test_settings_persist_and_reload(tmp_path):
    s = make(tmp_path, armed=True, cooldown_seconds=120, quiet_start="22:00", quiet_end="06:30")
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved == {"armed": True, "cooldown_seconds": 120, "quiet_start": "22:00", "quiet_end": "06:30"}
    reloaded = make(tmp_path)
    assert reloaded.settings.armed is True
    assert reloaded.settings.quiet_end == "06:30"


def test_send_test_ignores_armed_and_quiet_hours(tmp_path):
    p = FakeProvider()
    s = make(tmp_path, p, local=dtime(23, 30), armed=False, quiet_start="22:00", quiet_end="07:00")
    result = s.send_test()
    assert result.sent is True and result.providers == ["fake"]
    assert p.sent[0].message.startswith("Test notification at ")


def test_send_test_without_provider_raises(tmp_path):
    with pytest.raises(NotificationError):
        make(tmp_path, FakeProvider(configured=False)).send_test()


# --- ntfy provider ---------------------------------------------------------------

def test_ntfy_posts_plain_text_to_topic():
    post = RecordingPost()
    p = NtfyProvider("https://ntfy.sh/", TOPIC, post=post)
    p.send(Notification(title="FieldTrack", message="Motion detected at 07:48:34", tags=["rotating_light"], priority="high"))
    url, body, headers = post.calls[0]
    assert url == f"https://ntfy.sh/{TOPIC}"
    assert body == "Motion detected at 07:48:34"
    assert headers["Title"] == "FieldTrack"
    assert headers["Priority"] == "high"
    assert headers["Tags"] == "rotating_light"
    assert "Authorization" not in headers


def test_ntfy_optional_token():
    post = RecordingPost()
    NtfyProvider("https://ntfy.example", TOPIC, token="tk_abc", post=post).send(Notification("t", "m"))
    assert post.calls[0][2]["Authorization"] == "Bearer tk_abc"


def test_ntfy_http_error_and_topic_not_leaked():
    p = NtfyProvider("https://ntfy.sh", TOPIC, post=RecordingPost(exc=OSError(f"failed for /{TOPIC}")))
    with pytest.raises(NotificationError) as e:
        p.send(Notification("t", "m"))
    assert TOPIC not in str(e.value)
    with pytest.raises(NotificationError):
        NtfyProvider("https://ntfy.sh", TOPIC, post=RecordingPost(status=429)).send(Notification("t", "m"))


def test_ntfy_rejects_invalid_topic_and_unset_topic():
    assert NtfyProvider("https://ntfy.sh", "bad topic/../x").is_configured() is False
    assert NtfyProvider("https://ntfy.sh", "").is_configured() is False
    assert NtfyProvider("https://ntfy.sh", None).is_configured() is False


# --- HTTP ------------------------------------------------------------------------------

def test_settings_endpoints_never_expose_topic():
    client = TestClient(app)
    body = client.get("/notifications/settings").json()
    assert set(body["settings"]) == {"armed", "cooldown_seconds", "quiet_start", "quiet_end"}
    assert "topic" not in json.dumps(body).lower()
    res = client.post(
        "/notifications/settings",
        json={"armed": True, "cooldown_seconds": 60, "quiet_start": "22:00", "quiet_end": "07:00"},
    )
    assert res.status_code == 200
    assert res.json()["settings"]["armed"] is True
    client.post("/notifications/settings", json={"armed": False, "cooldown_seconds": 300})


@pytest.mark.parametrize(
    "payload",
    [
        {"armed": True, "cooldown_seconds": -1},
        {"armed": True, "quiet_start": "25:00"},
        {"armed": True, "quiet_start": "7:00"},
    ],
)
def test_settings_validation(payload):
    assert TestClient(app).post("/notifications/settings", json=payload).status_code == 422


def test_test_endpoint_without_topic_is_503():
    res = TestClient(app).post("/notifications/test")
    assert res.status_code == 503
    assert "NTFY_TOPIC" in res.json()["detail"]


def test_real_motion_triggers_notification_but_simulated_does_not(monkeypatch):
    import notification_service
    from motion_service import get_motion_service

    calls = []

    class Spy:
        def notify_motion(self, ts):
            calls.append(ts)

    monkeypatch.setattr(notification_service, "_service", Spy())
    motion = get_motion_service()
    motion._process_single_event("motion_started", TS, False)
    motion._process_single_event("simulated_motion", TS, True)
    motion._process_single_event("motion_cleared", TS, False)
    assert calls == [TS]
