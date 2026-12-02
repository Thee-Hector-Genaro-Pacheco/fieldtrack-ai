"""Motion alerts behind a provider interface. ntfy is the first provider; an
APNs provider for a future iOS app can implement NotificationProvider and be
added to build_providers().

Alerts are text only ("Motion detected at HH:MM:SS"): no images, no
coordinates. The ntfy topic comes from NTFY_TOPIC in .env and is never
returned by the API or written to the settings file.
"""

import json
import logging
import os
import re
import threading
import time
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from typing import Callable, List, Optional

from models import NotificationSettings, NotificationStatus, NotificationTestResult

logger = logging.getLogger("pi-agent")

DEFAULT_SETTINGS_FILE = Path(__file__).resolve().parent / "data" / "notification_settings.json"
NTFY_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MIN_SAFE_TOPIC_LENGTH = 20


@dataclass
class Notification:
    title: str
    message: str
    tags: List[str] = field(default_factory=list)
    priority: str = "default"  # ntfy: min, low, default, high, urgent


class NotificationError(Exception):
    pass


class NotificationProvider(ABC):
    name = "base"

    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    def send(self, notification: Notification) -> None:
        """Deliver or raise NotificationError."""


def http_post(url: str, body: bytes, headers: dict, timeout: float = 10.0) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


class NtfyProvider(NotificationProvider):
    name = "ntfy"

    def __init__(
        self,
        server: str,
        topic: Optional[str],
        token: Optional[str] = None,
        post: Callable[[str, bytes, dict, float], int] = http_post,
    ):
        self.server = server.rstrip("/")
        self.topic = (topic or "").strip()
        self.token = token
        self._post = post
        if self.topic and not NTFY_TOPIC_RE.match(self.topic):
            logger.warning("[NOTIFY] NTFY_TOPIC has invalid characters; ntfy alerts disabled.")
            self.topic = ""
        elif self.topic and len(self.topic) < MIN_SAFE_TOPIC_LENGTH:
            logger.warning(
                f"[NOTIFY] NTFY_TOPIC is shorter than {MIN_SAFE_TOPIC_LENGTH} characters. Public ntfy "
                "topics are readable by anyone who guesses the name; use a long random topic."
            )

    def is_configured(self) -> bool:
        return bool(self.server and self.topic)

    def send(self, notification: Notification) -> None:
        if not self.is_configured():
            raise NotificationError("ntfy is not configured (set NTFY_TOPIC in .env)")
        headers = {
            "Title": notification.title,
            "Priority": notification.priority,
            "Content-Type": "text/plain; charset=utf-8",
        }
        if notification.tags:
            headers["Tags"] = ",".join(notification.tags)
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            status = self._post(f"{self.server}/{self.topic}", notification.message.encode("utf-8"), headers, 10.0)
        except Exception as e:
            # Don't let the topic leak into logs or API errors via the URL
            raise NotificationError(f"ntfy request failed: {type(e).__name__}: {str(e).replace(self.topic, '<topic>')}") from None
        if not 200 <= status < 300:
            raise NotificationError(f"ntfy returned HTTP {status}")


def build_providers() -> List[NotificationProvider]:
    return [
        NtfyProvider(
            server=os.getenv("NTFY_SERVER", "https://ntfy.sh"),
            topic=os.getenv("NTFY_TOPIC"),
            token=os.getenv("NTFY_TOKEN") or None,
        )
    ]


def parse_hhmm(value: Optional[str]) -> Optional[dtime]:
    if value is None or str(value).strip() == "":
        return None
    try:
        return datetime.strptime(str(value).strip(), "%H:%M").time()
    except ValueError:
        raise ValueError(f"Invalid time '{value}', expected HH:MM")


def in_quiet_hours(now: dtime, start: Optional[dtime], end: Optional[dtime]) -> bool:
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end  # window crosses midnight


def local_hhmmss(ts: datetime) -> str:
    return ts.astimezone().strftime("%H:%M:%S")


class NotificationService:
    def __init__(
        self,
        providers: Optional[List[NotificationProvider]] = None,
        settings_file: Optional[Path] = None,
        clock: Callable[[], float] = time.time,
        local_now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        background: bool = True,
    ):
        self._lock = threading.Lock()
        self.providers = providers if providers is not None else build_providers()
        self.settings_file = Path(settings_file or os.getenv("NOTIFY_SETTINGS_FILE") or DEFAULT_SETTINGS_FILE)
        self._clock = clock
        self._local_now = local_now
        self._background = background

        try:
            self.settings = NotificationSettings(
                armed=os.getenv("NOTIFY_ARMED", "false").lower() in ("true", "1", "yes"),
                cooldown_seconds=int(os.getenv("NOTIFY_COOLDOWN_SECONDS", "300")),
                quiet_start=os.getenv("NOTIFY_QUIET_START") or None,
                quiet_end=os.getenv("NOTIFY_QUIET_END") or None,
            )
        except (ValueError, TypeError) as e:
            logger.warning(f"[NOTIFY] Invalid NOTIFY_* settings in environment, using defaults: {e}")
            self.settings = NotificationSettings()
        self._load_settings()

        self.last_alert_at: Optional[datetime] = None
        self.last_attempt_at: Optional[float] = None
        self.last_result: Optional[str] = None
        self.last_error: Optional[str] = None
        self.last_test_at: Optional[datetime] = None

    # -- settings --------------------------------------------------------
    def _load_settings(self) -> None:
        try:
            saved = json.loads(self.settings_file.read_text())
            self.settings = NotificationSettings(**{**self.settings.model_dump(), **saved})
            logger.info(f"[NOTIFY] Loaded settings from {self.settings_file}.")
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning(f"[NOTIFY] Ignoring unreadable settings file {self.settings_file}: {e}")

    def update_settings(self, new: NotificationSettings) -> NotificationSettings:
        parse_hhmm(new.quiet_start)
        parse_hhmm(new.quiet_end)
        with self._lock:
            self.settings = new
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.settings_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(new.model_dump(), indent=2))
            tmp.replace(self.settings_file)
        except OSError as e:
            logger.warning(f"[NOTIFY] Could not persist settings: {e}")
        logger.info(f"[NOTIFY] Settings updated: {new.model_dump()}")
        return new

    def configured_providers(self) -> List[NotificationProvider]:
        return [p for p in self.providers if p.is_configured()]

    # -- delivery ---------------------------------------------------------
    def _deliver(self, notification: Notification) -> List[str]:
        providers = self.configured_providers()
        if not providers:
            raise NotificationError("No notification provider configured (set NTFY_TOPIC in .env)")
        delivered, errors = [], []
        for p in providers:
            try:
                p.send(notification)
                delivered.append(p.name)
            except NotificationError as e:
                errors.append(f"{p.name}: {e}")
        if not delivered:
            raise NotificationError("; ".join(errors))
        return delivered

    def should_alert(self) -> Optional[str]:
        """None if an alert may be sent now, else the reason it is skipped."""
        with self._lock:
            s = self.settings
            if not s.armed:
                return "disarmed"
            if not self.configured_providers():
                return "no provider configured"
            if in_quiet_hours(self._local_now().time(), parse_hhmm(s.quiet_start), parse_hhmm(s.quiet_end)):
                return "quiet hours"
            if self.last_attempt_at is not None and self._clock() - self.last_attempt_at < s.cooldown_seconds:
                return "cooldown"
            self.last_attempt_at = self._clock()
            return None

    def notify_motion(self, ts: datetime) -> Optional[str]:
        """Called on a real motion_started. Returns the skip reason, or None if sent/queued."""
        reason = self.should_alert()
        if reason is not None:
            if reason not in ("cooldown", "disarmed"):
                logger.info(f"[NOTIFY] Motion alert skipped: {reason}.")
            with self._lock:
                self.last_result = f"skipped: {reason}"
            return reason

        notification = Notification(
            title="FieldTrack",
            message=f"Motion detected at {local_hhmmss(ts)}",
            tags=["rotating_light"],
            priority="high",
        )

        def send():
            try:
                delivered = self._deliver(notification)
                with self._lock:
                    self.last_alert_at = datetime.now(timezone.utc)
                    self.last_result = f"sent via {', '.join(delivered)}"
                    self.last_error = None
                logger.info(f"[NOTIFY] Motion alert sent via {', '.join(delivered)}.")
            except NotificationError as e:
                with self._lock:
                    self.last_result = "failed"
                    self.last_error = str(e)
                logger.warning(f"[NOTIFY] Motion alert failed: {e}")

        if self._background:
            threading.Thread(target=send, daemon=True).start()
        else:
            send()
        return None

    def send_test(self) -> NotificationTestResult:
        """Ignores armed/quiet hours/cooldown so delivery can be checked any time."""
        notification = Notification(
            title="FieldTrack",
            message=f"Test notification at {local_hhmmss(datetime.now(timezone.utc))}",
            tags=["white_check_mark"],
        )
        delivered = self._deliver(notification)
        with self._lock:
            self.last_test_at = datetime.now(timezone.utc)
        return NotificationTestResult(sent=True, providers=delivered, sent_at=self.last_test_at)

    def get_status(self) -> NotificationStatus:
        with self._lock:
            s = self.settings
            quiet = in_quiet_hours(self._local_now().time(), parse_hhmm(s.quiet_start), parse_hhmm(s.quiet_end))
            cooldown_left = 0.0
            if self.last_attempt_at is not None:
                cooldown_left = max(0.0, s.cooldown_seconds - (self._clock() - self.last_attempt_at))
            return NotificationStatus(
                settings=s,
                providers=[p.name for p in self.providers],
                configured_providers=[p.name for p in self.providers if p.is_configured()],
                in_quiet_hours=quiet,
                cooldown_remaining_seconds=round(cooldown_left, 1),
                last_alert_at=self.last_alert_at,
                last_result=self.last_result,
                last_error=self.last_error,
                last_test_at=self.last_test_at,
            )


_service: Optional[NotificationService] = None


def get_notification_service() -> NotificationService:
    global _service
    if _service is None:
        _service = NotificationService()
    return _service
