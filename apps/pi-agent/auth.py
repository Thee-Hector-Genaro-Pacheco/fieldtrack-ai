"""Password login, session cookies and login rate limiting for the Pi agent.

The password is stored only as a scrypt hash in AGENT_PASSWORD_HASH (the Pi's
.env). Set it with:

    .venv/bin/python auth.py set-password

Sessions are random 256-bit tokens in an HttpOnly, SameSite=Strict cookie. The
server keeps only a SHA-256 of each token (in data/sessions.json), so a leaked
sessions file can't be replayed. Changing the password logs every session out.

Every HTTP and WebSocket request needs a valid session except the login
endpoints and the static files the login page itself needs (see
is_public_path). New API routes are protected by default.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("pi-agent.auth")

AGENT_DIR = Path(__file__).resolve().parent
DEFAULT_SESSION_FILE = AGENT_DIR / "data" / "sessions.json"
DEFAULT_ENV_FILE = AGENT_DIR / ".env"

COOKIE_NAME = "fieldtrack_session"
MIN_PASSWORD_LENGTH = 10

# scrypt cost: N=2^15, r=8 uses 32 MiB and takes ~0.1 s on a Pi 5
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
HASH_PREFIX = "scrypt"

# Static files served without a session so the login page can load. They
# contain no data; everything else (API, camera, docs, WebSockets) needs login.
PUBLIC_EXACT = {
    "/",
    "/index.html",
    "/manifest.webmanifest",
    "/favicon.svg",
    "/apple-touch-icon.png",
    "/auth/login",
    "/auth/logout",
    "/auth/session",
}
PUBLIC_PREFIXES = ("/assets/", "/icons/")


def is_public_path(path: str) -> bool:
    return path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIXES)


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, *, n: Optional[int] = None, r: Optional[int] = None, p: Optional[int] = None) -> str:
    """Return 'scrypt:N:r:p:salt:hash'. Uses ':' and base64url only, so the
    value needs no quoting in .env (no '$' for dotenv to expand)."""
    n, r, p = n or SCRYPT_N, r or SCRYPT_R, p or SCRYPT_P
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32)
    return f"{HASH_PREFIX}:{n}:{r}:{p}:{_b64(salt)}:{_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        prefix, n, r, p, salt, expected = stored.strip().split(":")
        if prefix != HASH_PREFIX:
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_unb64(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=SCRYPT_MAXMEM,
            dklen=32,
        )
        return hmac.compare_digest(digest, _unb64(expected))
    except (ValueError, TypeError):
        return False


def password_fingerprint(stored_hash: str) -> str:
    # Ties sessions to the current password: change it and they all expire
    return hashlib.sha256(stored_hash.strip().encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Login rate limiting
# ---------------------------------------------------------------------------

class LoginRateLimiter:
    """Sliding-window limit on failed logins, per client IP and overall.

    Successful logins clear that IP's failures. Behind `tailscale serve` every
    client appears as 127.0.0.1, which the global limit already covers."""

    def __init__(
        self,
        max_per_ip: int = 5,
        max_global: int = 20,
        window_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_per_ip = max_per_ip
        self.max_global = max_global
        self.window = window_seconds
        self._clock = clock
        self._by_ip: dict[str, deque[float]] = {}
        self._global: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, q: deque[float], now: float) -> None:
        while q and now - q[0] >= self.window:
            q.popleft()

    def retry_after(self, ip: str) -> int:
        """Seconds until this IP may try again; 0 if it may try now."""
        with self._lock:
            now = self._clock()
            waits = []
            q = self._by_ip.get(ip)
            if q is not None:
                self._prune(q, now)
                if len(q) >= self.max_per_ip:
                    waits.append(q[0] + self.window - now)
            self._prune(self._global, now)
            if len(self._global) >= self.max_global:
                waits.append(self._global[0] + self.window - now)
            return max(1, int(max(waits) + 0.999)) if waits else 0

    def record_failure(self, ip: str) -> None:
        with self._lock:
            now = self._clock()
            self._by_ip.setdefault(ip, deque()).append(now)
            self._global.append(now)

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._by_ip.pop(ip, None)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

@dataclass
class Session:
    created_at: float
    expires_at: float
    password_fp: str


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionStore:
    """Server-side sessions keyed by SHA-256(token), persisted so a service
    restart doesn't log the phone out."""

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self._clock = clock
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text())
            now = self._clock()
            for tid, s in raw.items():
                sess = Session(float(s["created_at"]), float(s["expires_at"]), str(s["password_fp"]))
                if sess.expires_at > now:
                    self._sessions[tid] = sess
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"[AUTH] Ignoring unreadable session file {self.path}: {e}")

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            data = {tid: s.__dict__ for tid, s in self._sessions.items()}
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError as e:
            logger.warning(f"[AUTH] Could not persist sessions: {e}")

    def create(self, ttl_seconds: float, password_fp: str) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        now = self._clock()
        sess = Session(created_at=now, expires_at=now + ttl_seconds, password_fp=password_fp)
        with self._lock:
            # Drop expired sessions while we're here
            self._sessions = {t: s for t, s in self._sessions.items() if s.expires_at > now}
            self._sessions[_token_id(token)] = sess
            self._save()
        return token, sess

    def get(self, token: Optional[str], password_fp: str) -> Optional[Session]:
        if not token:
            return None
        with self._lock:
            sess = self._sessions.get(_token_id(token))
        if sess is None or sess.expires_at <= self._clock():
            return None
        if not hmac.compare_digest(sess.password_fp, password_fp):
            return None
        return sess

    def revoke(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            if self._sessions.pop(_token_id(token), None) is not None:
                self._save()

    def count(self) -> int:
        now = self._clock()
        with self._lock:
            return sum(1 for s in self._sessions.values() if s.expires_at > now)


# ---------------------------------------------------------------------------
# Settings + module singleton
# ---------------------------------------------------------------------------

def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class AuthManager:
    def __init__(
        self,
        password_hash: Optional[str] = None,
        disabled: Optional[bool] = None,
        session_days: Optional[float] = None,
        cookie_secure: Optional[str] = None,
        session_file: Optional[Path] = None,
        limiter: Optional[LoginRateLimiter] = None,
    ):
        self.password_hash = (password_hash if password_hash is not None else os.getenv("AGENT_PASSWORD_HASH", "")).strip()
        self.disabled = disabled if disabled is not None else _env_bool("AUTH_DISABLED")
        try:
            days = session_days if session_days is not None else float(os.getenv("AUTH_SESSION_DAYS", "30"))
        except ValueError:
            days = 30.0
        self.session_ttl = max(days, 0.01) * 86400
        # auto: Secure when the request arrived over HTTPS (e.g. tailscale serve)
        self.cookie_secure = (cookie_secure or os.getenv("AUTH_COOKIE_SECURE", "auto")).strip().lower()
        path = session_file or Path(os.getenv("AUTH_SESSION_FILE", str(DEFAULT_SESSION_FILE)))
        self.sessions = SessionStore(path)
        self.limiter = limiter or LoginRateLimiter()
        self.fingerprint = password_fingerprint(self.password_hash) if self.password_hash else ""

        if self.disabled:
            logger.warning("[AUTH] AUTH_DISABLED=true: the dashboard, API and camera are open to anyone who can reach this port")
        elif not self.password_hash:
            logger.error("[AUTH] AGENT_PASSWORD_HASH is not set; nobody can log in. Run: .venv/bin/python auth.py set-password")
        elif not self.password_hash.startswith(HASH_PREFIX + ":"):
            logger.error("[AUTH] AGENT_PASSWORD_HASH is not a scrypt hash from auth.py; nobody can log in")

    @property
    def configured(self) -> bool:
        return bool(self.password_hash)

    def check_password(self, password: str) -> bool:
        return self.configured and verify_password(password, self.password_hash)

    def session_for(self, token: Optional[str]) -> Optional[Session]:
        if self.disabled:
            return Session(0.0, float("inf"), "")
        return self.sessions.get(token, self.fingerprint)

    def secure_cookie(self, scheme: str) -> bool:
        if self.cookie_secure in ("1", "true", "yes", "on"):
            return True
        if self.cookie_secure in ("0", "false", "no", "off"):
            return False
        return scheme in ("https", "wss")


_manager: Optional[AuthManager] = None
_manager_lock = threading.Lock()


def get_auth_manager() -> AuthManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = AuthManager()
        return _manager


def set_auth_manager(manager: Optional[AuthManager]) -> None:
    """Swap the manager (tests)."""
    global _manager
    with _manager_lock:
        _manager = manager


# ---------------------------------------------------------------------------
# ASGI middleware: one gate for HTTP and WebSocket
# ---------------------------------------------------------------------------

def _cookie_from_scope(scope) -> Optional[str]:
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:
                continue
            if COOKIE_NAME in jar:
                return jar[COOKIE_NAME].value
    return None


class AuthMiddleware:
    """Rejects HTTP requests with 401 JSON and WebSocket handshakes with a
    close (the client sees HTTP 403) unless the request has a valid session."""

    def __init__(self, app, manager_getter: Callable[[], AuthManager] = get_auth_manager):
        self.app = app
        self.manager_getter = manager_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        path = scope.get("path", "")
        if scope["type"] == "http" and is_public_path(path):
            return await self.app(scope, receive, send)

        manager = self.manager_getter()
        session = manager.session_for(_cookie_from_scope(scope))
        if session is not None:
            scope.setdefault("state", {})["session"] = session
            return await self.app(scope, receive, send)

        if scope["type"] == "websocket":
            # Closing before accept makes the server answer the handshake with 403
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})
            return

        body = b'{"detail":"Not authenticated"}'
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# CLI: set the password on the Pi
# ---------------------------------------------------------------------------

def write_env_value(env_file: Path, key: str, value: str) -> None:
    """Replace or append KEY=value in a .env file, keeping other lines, and
    leave the file readable only by its owner."""
    lines = env_file.read_text().splitlines() if env_file.exists() else []
    out, replaced = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(env_file, 0o600)


def _prompt_password() -> str:
    while True:
        pw = getpass.getpass("New dashboard password: ")
        if len(pw) < MIN_PASSWORD_LENGTH:
            print(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
            continue
        if getpass.getpass("Repeat password: ") != pw:
            print("Passwords didn't match, try again.")
            continue
        return pw


def main(argv: list[str]) -> int:
    usage = (
        "usage:\n"
        "  python auth.py set-password [--env-file PATH]   prompt, hash, write AGENT_PASSWORD_HASH to .env\n"
        "  python auth.py hash-password                    prompt and print the hash only\n"
    )
    if not argv or argv[0] not in ("set-password", "hash-password"):
        print(usage, file=sys.stderr)
        return 2
    pw_hash = hash_password(_prompt_password())
    if argv[0] == "hash-password":
        print(f"AGENT_PASSWORD_HASH={pw_hash}")
        return 0
    env_file = DEFAULT_ENV_FILE
    if "--env-file" in argv:
        env_file = Path(argv[argv.index("--env-file") + 1])
    write_env_value(env_file, "AGENT_PASSWORD_HASH", pw_hash)
    print(f"Saved AGENT_PASSWORD_HASH to {env_file} (mode 600).")
    print("Restart the agent to apply it: sudo systemctl restart fieldtrack-agent")
    print("Existing sessions are logged out once it restarts.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
