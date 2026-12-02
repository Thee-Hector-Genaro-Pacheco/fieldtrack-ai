import logging
import os
import asyncio
from typing import Any, List
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse

from agent_runtime import InstanceLock, install_shutdown_hook, load_env, shutdown_requested

# Load .env before any service reads its settings (real env vars still win)
load_env()

from auth import COOKIE_NAME, AuthMiddleware, get_auth_manager
from web_static import router as web_router
from gps_reader import get_telemetry, start_gps_reader, stop_gps_reader
from camera_service import (
    get_camera_service,
    start_camera_service,
    stop_camera_service,
)
from lcd_service import get_lcd_service, start_lcd_service, stop_lcd_service
from environment_service import get_environment_service, start_environment_service, stop_environment_service
from weather_service import get_weather_service, start_weather_service, stop_weather_service
from notification_service import NotificationError, get_notification_service
from motion_service import (
    get_motion_service,
    start_motion_service,
    stop_motion_service,
)
from rgb_service import (
    UnknownZoneError,
    get_rgb_service,
    start_rgb_service,
    stop_rgb_service,
)
from models import (
    AuthSession,
    LoginRequest,
    CameraStatus,
    EnvironmentHistory,
    EnvironmentReading,
    LcdMessageRequest,
    LcdStatus,
    MotionEvent,
    MotionStatus,
    NotificationSettings,
    NotificationStatus,
    NotificationTestResult,
    RGBColorRequest,
    RGBEffectRequest,
    RGBStatus,
    SnapshotResponse,
    Telemetry,
    WeatherCurrent,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pi-agent")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Refuse to start a second agent before touching GPIO, camera or serial
    lock = InstanceLock()
    try:
        lock.acquire()
    except RuntimeError as e:
        logger.error(f"[STARTUP] {e}")
        raise
    restore_signals = install_shutdown_hook()

    try:
        logger.info("Initializing GPS telemetry background service...")
        start_gps_reader()
        logger.info("Initializing Live Camera service...")
        start_camera_service()
        logger.info("Initializing environment (DHT11) service...")
        start_environment_service()
        logger.info("Initializing weather service...")
        start_weather_service()
        get_notification_service()
        get_auth_manager()  # logs a warning now if no password is set
        logger.info("Initializing LCD service...")
        start_lcd_service()
        logger.info("Initializing PIR Motion Sensor service...")
        start_motion_service()
        logger.info("Initializing RGB LED service...")
        start_rgb_service()
        yield
    finally:
        # Each stop runs even if an earlier one fails, so GPIO, camera and
        # serial are always released
        shutdown_requested.set()
        for name, stop in (
            ("RGB LED", stop_rgb_service),
            ("PIR Motion Sensor", stop_motion_service),
            ("LCD", stop_lcd_service),
            ("Weather", stop_weather_service),
            ("Environment", stop_environment_service),
            ("Live Camera", stop_camera_service),
            ("GPS telemetry", stop_gps_reader),
        ):
            logger.info(f"Shutting down {name} service...")
            try:
                stop()
            except Exception as e:
                logger.error(f"Error stopping {name} service: {e}")
        restore_signals()
        lock.release()
        logger.info("Agent shutdown complete.")


app = FastAPI(
    title="FieldTrack AI Pi Agent",
    version="0.1.0",
    description="GPS telemetry, live camera, PIR motion, and industrial controls edge service.",
    lifespan=lifespan,
)

# Every request needs a login session except the login endpoints and the
# dashboard's static files (auth.is_public_path)
app.add_middleware(AuthMiddleware)

# The dashboard is served from this same origin (and the Vite dev server
# proxies to it), so CORS is off unless CORS_ALLOWED_ORIGINS is set. Session
# cookies are SameSite=Strict and won't be sent cross-site anyway.
cors_origins = [o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# Auth

def _session_response(expires_at: float | None) -> AuthSession:
    manager = get_auth_manager()
    return AuthSession(
        authenticated=True,
        expires_at=datetime.fromtimestamp(expires_at, timezone.utc) if expires_at and expires_at != float("inf") else None,
        auth_disabled=manager.disabled,
    )


@app.post("/auth/login", response_model=AuthSession)
def auth_login(req: LoginRequest, request: Request, response: Response) -> AuthSession:
    manager = get_auth_manager()
    ip = request.client.host if request.client else "unknown"
    wait = manager.limiter.retry_after(ip)
    if wait:
        logger.warning(f"[AUTH] Login rate-limited for {ip} ({wait}s)")
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Try again in {wait} s.",
            headers={"Retry-After": str(wait)},
        )
    if manager.disabled:
        return _session_response(None)
    if not manager.configured:
        raise HTTPException(
            status_code=503,
            detail="No password is set on the agent. On the Pi run: .venv/bin/python auth.py set-password",
        )
    if not manager.check_password(req.password):
        manager.limiter.record_failure(ip)
        logger.warning(f"[AUTH] Failed login from {ip}")
        raise HTTPException(status_code=401, detail="Wrong password")

    manager.limiter.record_success(ip)
    token, session = manager.sessions.create(manager.session_ttl, manager.fingerprint)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(manager.session_ttl),
        httponly=True,
        samesite="strict",
        secure=manager.secure_cookie(request.url.scheme),
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    logger.info(f"[AUTH] Login from {ip}")
    return _session_response(session.expires_at)


@app.get("/auth/session", response_model=AuthSession)
def auth_session(request: Request, response: Response) -> AuthSession:
    session = get_auth_manager().session_for(request.cookies.get(COOKIE_NAME))
    response.headers["Cache-Control"] = "no-store"
    if session is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return _session_response(session.expires_at)


@app.post("/auth/logout", status_code=204)
def auth_logout(request: Request) -> Response:
    get_auth_manager().sessions.revoke(request.cookies.get(COOKIE_NAME))
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return response


@app.get("/health")
def health() -> dict[str, Any]:
    tel = get_telemetry()
    cam_status = get_camera_service().get_status()
    motion_status = get_motion_service().get_status()
    rgb_status = get_rgb_service().get_status()
    env = get_environment_service().get_reading()
    lcd = get_lcd_service().get_status()
    return {
        "status": tel.device_health.status,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gps_mode": tel.device_health.gps_mode,
        "serial_connected": tel.device_health.serial_connected,
        "camera_online": cam_status.online,
        "motion_online": motion_status.online,
        "motion_state": motion_status.current_state,
        "rgb_online": rgb_status.online,
        "rgb_state": rgb_status.current_state,
        "environment_quality": env.quality,
        "environment_simulated": env.simulated,
        "lcd_online": lcd.hardware_present,
    }


@app.get("/telemetry/current", response_model=Telemetry)
def telemetry_current() -> Telemetry:
    return get_telemetry()


@app.get("/telemetry", response_model=Telemetry)
def telemetry_legacy() -> Telemetry:
    return get_telemetry()


# Camera Routes

@app.get("/camera/status", response_model=CameraStatus)
def camera_status() -> CameraStatus:
    return get_camera_service().get_status()


async def generate_mjpeg_stream():
    camera = get_camera_service()
    # End the response on SIGTERM/SIGINT; otherwise uvicorn waits forever for
    # this connection and never runs lifespan shutdown
    while not shutdown_requested.is_set():
        try:
            frame_bytes = camera.get_current_frame()
            if frame_bytes is not None:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(frame_bytes)).encode("ascii") + b"\r\n\r\n" +
                    frame_bytes +
                    b"\r\n"
                )
            await asyncio.sleep(0.033)  # ~30 FPS stream yield interval
        except (asyncio.CancelledError, GeneratorExit):
            break
        except Exception:
            await asyncio.sleep(0.1)


@app.get("/camera/stream")
def camera_stream():
    return StreamingResponse(
        generate_mjpeg_stream(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate, pre-check=0, post-check=0, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.post("/camera/snapshot", response_model=SnapshotResponse)
def camera_snapshot() -> SnapshotResponse:
    try:
        return get_camera_service().capture_snapshot()
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/camera/snapshots/{filename}")
def get_camera_snapshot_file(filename: str):
    clean_filename = os.path.basename(filename)
    if clean_filename != filename or ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid snapshot filename")

    camera = get_camera_service()
    filepath = os.path.abspath(os.path.join(camera.snapshots_dir, clean_filename))
    snapshots_dir_abs = os.path.abspath(camera.snapshots_dir)

    if not filepath.startswith(snapshots_dir_abs):
        raise HTTPException(status_code=403, detail="Access denied")

    if not os.path.isfile(filepath):
        raise HTTPException(status_code=404, detail="Snapshot not found")

    return FileResponse(filepath, media_type="image/jpeg")


# Motion Routes

@app.get("/motion/status", response_model=MotionStatus)
def motion_status() -> MotionStatus:
    return get_motion_service().get_status()


@app.get("/motion/events", response_model=List[MotionEvent])
def motion_events(
    limit: int = Query(20, ge=1, le=100, description="Maximum number of recent motion events to return")
) -> List[MotionEvent]:
    return get_motion_service().get_events(limit=limit)


@app.post("/motion/test", response_model=MotionEvent)
def motion_test() -> MotionEvent:
    try:
        return get_motion_service().simulate_motion_event()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to trigger test motion event: {e}")


# Environment (DHT11)

@app.get("/environment/current", response_model=EnvironmentReading)
def environment_current() -> EnvironmentReading:
    return get_environment_service().get_reading()


@app.get("/environment/history", response_model=EnvironmentHistory)
def environment_history(hours: float = Query(24.0, gt=0, le=24)) -> EnvironmentHistory:
    return get_environment_service().get_history(hours)


# Weather

@app.get("/weather/current", response_model=WeatherCurrent)
def weather_current() -> WeatherCurrent:
    return get_weather_service().get_current()


# LCD

@app.get("/lcd/status", response_model=LcdStatus)
def lcd_status() -> LcdStatus:
    return get_lcd_service().get_status()


@app.post("/lcd/message", response_model=LcdStatus)
def lcd_message(req: LcdMessageRequest) -> LcdStatus:
    try:
        return get_lcd_service().show_message(req.line1, req.line2, req.duration_seconds)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/lcd/message", response_model=LcdStatus)
def lcd_message_clear() -> LcdStatus:
    return get_lcd_service().clear_message()


# Notifications

@app.get("/notifications/settings", response_model=NotificationStatus)
def notifications_settings() -> NotificationStatus:
    return get_notification_service().get_status()


@app.post("/notifications/settings", response_model=NotificationStatus)
def notifications_settings_update(settings: NotificationSettings) -> NotificationStatus:
    service = get_notification_service()
    service.update_settings(settings)
    return service.get_status()


@app.post("/notifications/test", response_model=NotificationTestResult)
def notifications_test() -> NotificationTestResult:
    try:
        return get_notification_service().send_test()
    except NotificationError as e:
        raise HTTPException(status_code=503, detail=str(e))


# RGB Routes

@app.get("/rgb/status", response_model=RGBStatus)
def rgb_status() -> RGBStatus:
    return get_rgb_service().get_status()


@app.post("/rgb/state/{state}", response_model=RGBStatus)
def set_rgb_state(state: str) -> RGBStatus:
    try:
        get_rgb_service().set_state(state)
        return get_rgb_service().get_status()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to set RGB state: {e}")


@app.post("/rgb/color", response_model=RGBStatus)
def set_rgb_color(req: RGBColorRequest) -> RGBStatus:
    try:
        rgb = get_rgb_service()
        rgb.set_color(req.r, req.g, req.b, req.brightness, zone=req.zone)
        return rgb.get_status()
    except UnknownZoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to set RGB color: {e}")


@app.post("/rgb/effect", response_model=RGBStatus)
def set_rgb_effect(req: RGBEffectRequest) -> RGBStatus:
    try:
        rgb = get_rgb_service()
        colors = [tuple(c) for c in req.colors] if req.colors else None
        rgb.set_effect(req.effect, colors, req.speed, req.brightness, zone=req.zone)
        return rgb.get_status()
    except UnknownZoneError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to set RGB effect: {e}")


@app.post("/rgb/test", response_model=RGBStatus)
def rgb_test() -> RGBStatus:
    try:
        rgb = get_rgb_service()
        rgb.trigger_motion_detected()
        return rgb.get_status()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to run RGB test: {e}")


@app.post("/rgb/off", response_model=RGBStatus)
def rgb_off() -> RGBStatus:
    rgb = get_rgb_service()
    rgb.turn_off()
    return rgb.get_status()


# Dashboard (built web app). Registered last so API routes win.
app.include_router(web_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.getenv("AGENT_HOST", "0.0.0.0"),
        port=int(os.getenv("AGENT_PORT", "8000")),
        timeout_graceful_shutdown=5,
    )
