import os
import stat

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

import auth
from auth import (
    COOKIE_NAME,
    AuthManager,
    AuthMiddleware,
    LoginRateLimiter,
    SessionStore,
    hash_password,
    is_public_path,
    set_auth_manager,
    verify_password,
    write_env_value,
)
from main import app

PASSWORD = "correct horse battery"
FAST = {"n": 2**10}  # cheap scrypt for tests; production uses 2**15


class FakeClock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def manager(tmp_path, clock):
    m = AuthManager(
        password_hash=hash_password(PASSWORD, **FAST),
        disabled=False,
        session_file=tmp_path / "sessions.json",
        limiter=LoginRateLimiter(max_per_ip=5, max_global=20, window_seconds=300, clock=clock),
    )
    m.sessions._clock = clock
    set_auth_manager(m)
    yield m
    set_auth_manager(None)


@pytest.fixture
def client(manager):
    with TestClient(app) as c:
        yield c


def login(client, password=PASSWORD):
    return client.post("/auth/login", json={"password": password})


# ---------------------------------------------------------------- hashing


def test_hash_roundtrip_and_format():
    h = hash_password(PASSWORD, **FAST)
    assert h.startswith("scrypt:1024:8:1:")
    assert "$" not in h  # safe in .env without quoting
    assert verify_password(PASSWORD, h)
    assert not verify_password("wrong password", h)
    assert hash_password(PASSWORD, **FAST) != h  # random salt


@pytest.mark.parametrize("bad", ["", "plaintext", "bcrypt:1:2:3:4:5", "scrypt:x:8:1:aa:bb"])
def test_verify_rejects_malformed_hashes(bad):
    assert verify_password(PASSWORD, bad) is False


# ------------------------------------------------- unauthenticated access


def _protected_requests():
    for route in app.routes:
        if not isinstance(route, APIRoute) or is_public_path(route.path):
            continue
        path = route.path.replace("{state}", "healthy").replace("{filename}", "x.jpg")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            yield method, path


PROTECTED = sorted(set(_protected_requests()))


def test_every_api_route_is_covered():
    paths = {p for _, p in PROTECTED}
    # Spot-check that the sweep includes the sensitive endpoints
    for p in ("/camera/stream", "/camera/snapshot", "/camera/snapshots/x.jpg", "/health", "/telemetry/current", "/rgb/color", "/lcd/message", "/notifications/test"):
        assert p in paths


@pytest.fixture
def anon_client(tmp_path):
    # No lifespan (no `with`): rejected requests never reach a handler, and
    # it's cheap enough to build per test
    m = AuthManager(
        password_hash=hash_password(PASSWORD, **FAST),
        disabled=False,
        session_file=tmp_path / "sessions.json",
    )
    set_auth_manager(m)
    yield TestClient(app)
    set_auth_manager(None)


@pytest.mark.parametrize("method,path", PROTECTED)
def test_unauthenticated_api_requests_are_rejected(anon_client, method, path):
    r = anon_client.request(method, path, json={})
    assert r.status_code == 401, f"{method} {path} -> {r.status_code}"
    assert r.json() == {"detail": "Not authenticated"}


def test_camera_stream_requires_session(client):
    r = client.get("/camera/stream")
    assert r.status_code == 401
    assert not r.headers["content-type"].startswith("multipart/")


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc", "/does-not-exist", "/assetsX/a.js"])
def test_docs_and_unknown_paths_require_session(client, path):
    assert client.get(path).status_code == 401


def test_forged_or_stale_cookie_is_rejected(client):
    client.cookies.set(COOKIE_NAME, "forged-token-value")
    assert client.get("/health").status_code == 401


def test_websocket_rejected_without_session(client):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/anything"):
            pass
    assert exc.value.code == 1008


def _ws_app(manager):
    async def echo(ws: WebSocket):
        await ws.accept()
        await ws.send_text("hello")
        await ws.close()

    inner = Starlette(routes=[WebSocketRoute("/ws", echo)])
    return AuthMiddleware(inner, manager_getter=lambda: manager)


def test_websocket_middleware_rejects_then_accepts_with_session(manager):
    ws_client = TestClient(_ws_app(manager))
    with pytest.raises(WebSocketDisconnect) as exc:
        with ws_client.websocket_connect("/ws"):
            pass
    assert exc.value.code == 1008

    token, _ = manager.sessions.create(3600, manager.fingerprint)
    with ws_client.websocket_connect("/ws", headers={"cookie": f"{COOKIE_NAME}={token}"}) as ws:
        assert ws.receive_text() == "hello"


# ---------------------------------------------------------------- login


def test_login_sets_strict_httponly_cookie_and_unlocks_api(client):
    r = login(client)
    assert r.status_code == 200
    assert r.json()["authenticated"] is True
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/" in cookie
    assert "Secure" not in cookie  # plain http on the LAN/tailnet

    assert client.get("/auth/session").status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/camera/status").status_code == 200
    assert client.get("/lcd/status").status_code == 200


def test_cookie_is_secure_over_https(manager):
    with TestClient(app, base_url="https://testserver") as c:
        r = login(c)
    assert "Secure" in r.headers["set-cookie"]


def test_wrong_password_rejected(client):
    r = login(client, "not the password")
    assert r.status_code == 401
    assert "set-cookie" not in r.headers
    assert client.get("/health").status_code == 401


def test_session_endpoint_without_cookie_is_401(client):
    assert client.get("/auth/session").status_code == 401


def test_logout_revokes_session(client, manager):
    login(client)
    token = client.cookies.get(COOKIE_NAME)
    assert client.post("/auth/logout").status_code == 204
    assert manager.sessions.get(token, manager.fingerprint) is None
    # Even replaying the old token fails
    client.cookies.set(COOKIE_NAME, token)
    assert client.get("/health").status_code == 401


def test_session_expires(client, manager, clock):
    login(client)
    assert client.get("/health").status_code == 200
    clock.t += manager.session_ttl + 1
    assert client.get("/health").status_code == 401


def test_password_change_logs_everyone_out(client, manager, tmp_path):
    login(client)
    assert client.get("/health").status_code == 200
    replacement = AuthManager(
        password_hash=hash_password("a brand new password", **FAST),
        disabled=False,
        session_file=tmp_path / "sessions.json",
    )
    set_auth_manager(replacement)
    assert client.get("/health").status_code == 401


def test_no_password_configured_returns_503(tmp_path):
    set_auth_manager(AuthManager(password_hash="", disabled=False, session_file=tmp_path / "s.json"))
    try:
        with TestClient(app) as c:
            r = login(c)
            assert r.status_code == 503
            assert "set-password" in r.json()["detail"]
            assert c.get("/health").status_code == 401
    finally:
        set_auth_manager(None)


def test_auth_disabled_lets_requests_through(tmp_path):
    set_auth_manager(AuthManager(password_hash="", disabled=True, session_file=tmp_path / "s.json"))
    try:
        with TestClient(app) as c:
            assert c.get("/health").status_code == 200
            assert c.get("/auth/session").json()["auth_disabled"] is True
    finally:
        set_auth_manager(None)


# ---------------------------------------------------------- rate limiting


def test_login_rate_limited_after_five_failures(client, clock):
    for _ in range(5):
        assert login(client, "nope nope nope").status_code == 401
    r = login(client)  # even the right password is refused while locked out
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert "set-cookie" not in r.headers

    clock.t += 301
    assert login(client).status_code == 200


def test_successful_login_clears_ip_failures(client):
    for _ in range(4):
        login(client, "nope nope nope")
    assert login(client).status_code == 200
    for _ in range(4):
        assert login(client, "nope nope nope").status_code == 401
    assert login(client).status_code == 200


def test_global_limit_applies_across_ips(clock):
    limiter = LoginRateLimiter(max_per_ip=5, max_global=6, window_seconds=60, clock=clock)
    for i in range(6):
        limiter.record_failure(f"10.0.0.{i}")
    assert limiter.retry_after("10.0.0.99") > 0
    clock.t += 61
    assert limiter.retry_after("10.0.0.99") == 0


# ------------------------------------------------------------- sessions


def test_sessions_persist_hashed_tokens(tmp_path):
    path = tmp_path / "sessions.json"
    store = SessionStore(path)
    token, _ = store.create(3600, "fp")
    raw = path.read_text()
    assert token not in raw
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert SessionStore(path).get(token, "fp") is not None  # survives restart
    assert SessionStore(path).get(token, "other-fp") is None


# ------------------------------------------------------------- dashboard


@pytest.fixture
def web_dist(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "icons").mkdir()
    (dist / "index.html").write_text("<!doctype html><title>FieldTrack</title>")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)")
    (dist / "icons" / "icon-192.png").write_bytes(b"\x89PNG")
    (dist / "manifest.webmanifest").write_text('{"name":"FieldTrack"}')
    (tmp_path / "secret.txt").write_text("outside")
    monkeypatch.setenv("WEB_DIST_DIR", str(dist))
    return dist


def test_dashboard_shell_is_public(client, web_dist):
    r = client.get("/")
    assert r.status_code == 200
    assert "FieldTrack" in r.text
    assert r.headers["cache-control"] == "no-cache"

    js = client.get("/assets/app-abc123.js")
    assert js.status_code == 200
    assert "immutable" in js.headers["cache-control"]
    assert client.get("/icons/icon-192.png").status_code == 200
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200
    assert m.headers["content-type"].startswith("application/manifest+json")


def test_static_paths_cannot_escape_dist(client, web_dist):
    for path in ("/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/icons/..%2f..%2fsecret.txt"):
        r = client.get(path)
        assert r.status_code in (401, 404), path
        assert "outside" not in r.text


def test_root_without_build_returns_status_json(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["status"] == "online"


# ------------------------------------------------------------------ CLI


def test_write_env_value_replaces_and_keeps_other_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("NTFY_TOPIC=abc\n# AGENT_PASSWORD_HASH=commented\nAGENT_PASSWORD_HASH=old\n")
    write_env_value(env, "AGENT_PASSWORD_HASH", "scrypt:new")
    lines = env.read_text().splitlines()
    assert lines == ["NTFY_TOPIC=abc", "# AGENT_PASSWORD_HASH=commented", "AGENT_PASSWORD_HASH=scrypt:new"]
    assert stat.S_IMODE(os.stat(env).st_mode) == 0o600


def test_cli_set_password_writes_hash(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    answers = iter(["short", "long enough password", "long enough password"])
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(auth, "SCRYPT_N", 2**10)
    assert auth.main(["set-password", "--env-file", str(env)]) == 0
    stored = env.read_text().strip().split("=", 1)[1]
    assert verify_password("long enough password", stored)
