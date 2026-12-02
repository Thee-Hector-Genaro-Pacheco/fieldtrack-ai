# FieldTrack AI Pi Agent

Edge-service application for Raspberry Pi GPS telemetry parsing and health status reporting.

## Features

- **Freenove 8 RGB LED Module Service**: Thread-safe background animation service supporting state transitions (`boot`, `healthy`, `gps_searching`, `motion_detected`, `snapshot`, `error`, `off`), priority overrides, and safe mock fallback on development hardware.

---

## Installation & Setup

1. Navigate to the `apps/pi-agent` directory.
2. Initialize and activate the virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Copy the environment template:
   ```bash
   cp .env.example .env
   ```

---

## Freenove 8 RGB LED Module Wiring & Hardware

### Physical Wiring
- **IN-S (Signal)** -> Raspberry Pi physical pin 12 / BCM GPIO18
- **IN-V (Power)** -> 5V Power (Physical pin 2 or 4)
- **IN-G (Ground)** -> Common Ground GND (Physical pin 6, 9, 14, 20, or 34)
- **OUT (Cascading)** -> Unused (remains open unless chaining another downstream RGB ring/strip)

### Signal Flow & Cascading
- The **IN** connector receives addressable pixel data directly from the Raspberry Pi GPIO18 pin.
- The **OUT** connector forwards downstream data to subsequent modules if multiple NeoPixel rings are daisy-chained.

### Electrical Warning & Logic Levels
> **[WARNING]** Raspberry Pi GPIO pins output 3.3V logic levels, while the Freenove RGB LED module is powered by 5V. While 3.3V signals are usually sufficient to trigger WS2812B data inputs, long wires or noisy environments may cause flickering. A 3.3V-to-5V logic level shifter (e.g. 74AHCT125) is recommended for production hardware setups.

### Brightness Limiting & Power Consumption
- Each RGB pixel at 100% white can draw up to 60mA (8 pixels = ~480mA max total).
- Default brightness is **capped at 20% (`0.2`)** to protect the Raspberry Pi 5V power supply rail and minimize current draw (~100mA total max).

### Raspberry Pi 5 Driver Limitation
- Raspberry Pi 5 replaces the legacy BCM2835 peripheral interface with the custom **RP1 I/O controller**.
- Traditional `rpi_ws281x` drivers relying on direct `/dev/mem` DMA access are incompatible on RPi 5 / Debian Trixie unless configured via SPI `/dev/spidev0.0` or dedicated kernel overlays.
- The `RGBService` automatically detects hardware driver availability and safely falls back to `MockRGBDriver` on non-supported platforms or macOS development environments.

---

## Configuration

Settings are controlled via environment variables or `apps/pi-agent/.env`, which the agent loads on its own at startup (no `source .env` needed). Variables already set in the environment take precedence over `.env`.

| Variable | Description | Default |
|---|---|---|
| `GPS_MODE` | Operation mode (`mock` or `hardware`) | `mock` |
| `GPS_SERIAL_PORT` | Raspberry Pi UART serial port path | `/dev/ttyAMA0` |
| `GPS_BAUD_RATE` | Serial port speed (baud rate) | `9600` |
| `GPS_STALE_AFTER_SECONDS` | Timeout to declare GPS data stale/degraded | `5` |
| `PUBLIC_DEMO_MODE` | Mask precise location with stable session offset | `false` |
| `RGB_GPIO_PIN` | BCM GPIO pin for RGB LED IN-S signal | `18` |
| `RGB_PIXEL_COUNT` | Number of addressable RGB pixels | `8` |
| `RGB_BRIGHTNESS` | Maximum default brightness factor (0.0 to 1.0) | `0.2` |
| `CAMERA_DEVICE` | Camera path: `/dev/videoN` or a stable `/dev/v4l/by-id/...-video-index0` link. Leave unset to auto-detect by `CAMERA_NAME`; if set but it fails to open, auto-detection is tried next | unset |
| `CAMERA_NAME` | Camera name matched under `/dev/v4l/by-id` (then `/sys/class/video4linux`) | `Logitech Webcam C930e` |
| `ENV_SENSOR` | DHT11 source: `auto` (kernel IIO if present, else simulated), `iio`, `mock` | `auto` |
| `ENV_POLL_SECONDS` | DHT11 read interval (never below 2 s) | `5` |
| `ENV_STALE_AFTER_SECONDS` | Age after which the reading is reported `stale` | `60` |
| `LCD_I2C_ADDRESS` | PCF8574 address (hex); unset scans `0x20-0x27` and `0x38-0x3F` | unset |
| `LCD_PAGE_SECONDS` / `LCD_TEMP_UNIT` | Rotation page time / `C` or `F` on the LCD | `4` / `C` |
| `WEATHER_LAT` / `WEATHER_LON` | Weather location fallback when there's no live GPS fix (rounded to 2 decimals before use) | unset |
| `WEATHER_REFRESH_SECONDS` | Open-Meteo refresh interval | `900` |
| `NTFY_SERVER` / `NTFY_TOPIC` / `NTFY_TOKEN` | ntfy delivery for motion alerts (see warning below) | `https://ntfy.sh` / unset / unset |
| `NOTIFY_ARMED` / `NOTIFY_COOLDOWN_SECONDS` | Initial armed state / minimum time between alerts | `false` / `300` |
| `NOTIFY_QUIET_START` / `NOTIFY_QUIET_END` | Local `HH:MM` window with no alerts (may cross midnight) | unset |
| `AGENT_PASSWORD_HASH` | scrypt hash of the dashboard password; set it with `.venv/bin/python auth.py set-password`. Unset means nobody can log in | unset |
| `AUTH_SESSION_DAYS` | Login lifetime | `30` |
| `AUTH_COOKIE_SECURE` | `auto` marks the cookie Secure when the request came over HTTPS; `true`/`false` force it | `auto` |
| `AUTH_DISABLED` | `true` turns login off entirely. Local development only | `false` |
| `WEB_DIST_DIR` | Built dashboard served at `/` | `web_dist` |
| `CORS_ALLOWED_ORIGINS` | Off by default (the dashboard is same-origin) | unset |
| `AGENT_LOCK_FILE` | Single-instance lock; a second agent exits with an error naming the running PID | `/tmp/fieldtrack-agent.lock` |

---

### DHT11 (temperature/humidity)

Python can't meet the DHT11's microsecond timing reliably on a Pi 5, so the agent reads the kernel's `dht11` IIO driver. Add this line to `/boot/firmware/config.txt` and reboot:

```
dtoverlay=dht11,gpiopin=4
```

Readings then appear under `/sys/bus/iio/devices/iio:deviceN/` (`in_temp_input`, `in_humidityrelative_input`, in thousandths). A bare 4-pin DHT11 needs a 4.7–10 kΩ pull-up from DATA to 3.3 V; 3-pin breakout boards usually have one. Without the overlay the agent serves simulated readings, clearly flagged `simulated: true`.

### Notifications (ntfy)

> **Warning:** topics on the public `ntfy.sh` server have no password. Anyone who knows or guesses the topic name can read every alert and post fake ones. Use a long random topic, keep it only in `.env`, and never commit it.

Alerts are text only (`Motion detected at HH:MM:SS`), with no snapshots or coordinates. Providers implement `NotificationProvider` in `notification_service.py`, so an Apple push (APNs) provider for an iOS app can be added alongside ntfy.

### Login and the dashboard

The agent serves the built dashboard at `/` and the API on the same origin, so phones need no CORS setup. Build and copy it with `deploy/build-web.sh pi` from the Mac (the Pi has no Node.js).

Every API route, the camera stream, snapshots, `/docs` and any WebSocket need a login session. Only `/auth/*` and the static files the login page needs (`/`, `/assets/*`, `/icons/*`, the manifest and icons) are public, and new routes are protected by default (`auth.py`, `AuthMiddleware`).

- Password: stored only as a scrypt hash in `.env` (`AGENT_PASSWORD_HASH`), set with `.venv/bin/python auth.py set-password`.
- Session: random token in an `HttpOnly`, `SameSite=Strict` cookie (`Secure` over HTTPS). The agent keeps only a SHA-256 of each token, in `data/sessions.json`, so logins survive restarts. Changing the password logs everyone out.
- Rate limit: 5 failed logins per IP per 5 minutes (20 overall), then `429` with `Retry-After`.

Unauthenticated HTTP requests get `401 {"detail":"Not authenticated"}`; WebSocket handshakes are refused with close code 1008 (HTTP 403).

## Running the Service

Start the FastAPI application with Uvicorn:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 5
```

`python main.py` does the same (host/port from `AGENT_HOST`/`AGENT_PORT`). On SIGTERM or Ctrl+C the agent ends open camera streams, stops its workers and releases GPIO, the camera, serial and the LEDs. Only one agent can run at a time. To run it as a service, see [`deploy/README.md`](../../deploy/README.md).

### Main API Endpoints

All need a login session (cookie), except the three `/auth` routes.

- **POST `/auth/login`** (`{"password"}`), **GET `/auth/session`**, **POST `/auth/logout`**: sign in, check the session, sign out.

- **GET `/health`**: Returns system state, telemetry health details, and RGB LED service status.
- **GET `/telemetry/current`**: Returns structured GPS and device metrics.
- **GET `/telemetry`**: Alias of `/telemetry/current` for backward compatibility.
- **GET `/rgb/status`**: Returns RGB LED service online status, mock mode, pin configuration, brightness, active state, and last updated timestamp.
- **POST `/rgb/state/{state}`**: Sets the active RGB LED state (`boot`, `healthy`, `gps_searching`, `motion_detected`, `snapshot`, `error`, `off`).
- **POST `/rgb/test`**: Triggers a test animation pattern.
- **POST `/rgb/off`**: Turns off all RGB pixels.
- **GET `/environment/current`**, **GET `/environment/history?hours=24`**: DHT11 reading (median-filtered, with `quality` good/stale/error and `simulated`) and a per-minute 24-hour history.
- **GET `/weather/current`**: Outdoor weather from Open-Meteo; `stale: true` when the last fetch failed or is old.
- **GET `/lcd/status`**, **POST `/lcd/message`** (`{"line1", "line2", "duration_seconds"}`, max 16 chars per line), **DELETE `/lcd/message`**: LCD preview, custom message, back to rotation.
- **GET/POST `/notifications/settings`**, **POST `/notifications/test`**: Armed state, cooldown, quiet hours; send a test alert.


---

## Running Unit Tests

Run unit tests via `pytest`:

```bash
pytest -v
```

---

## Coordinate Privacy (Public Demo Mode)

When `PUBLIC_DEMO_MODE=true` is active:
- Coordinates are altered using a **stable, session-level offset** generated at startup.
- The relative motion of the device remains consistent and smooth (avoiding random jumps on every request).
- The returned coordinates are rounded to **4 decimal places**.
- The coordinates returned by the API are intentionally altered to preserve location privacy.
