# FieldTrack AI Live Telemetry Dashboard

A polished, responsive, dark industrial dashboard built with React, TypeScript, Vite, and Lucide React. It provides real-time monitoring of GPS coordinates and Raspberry Pi hardware diagnostic metrics.

## Features

- **Real-Time Polling**: Regularly queries `/telemetry/current` every 2 seconds.
- **Position Visualization**: Monospace coordinates (Latitude & Longitude), Ground Speed, Altitude, Satellites (Used/In View), and HDOP (Horizontal Dilution of Precision).
- **Pi Edge Diagnostics**: Tracks CPU temperature, uptime, serial link status, sentence parsing count, parse errors, reconnect attempts, and telemetry data latency.
- **Robust Alert Banners**: Warns users immediately of:
  - API connection loss
  - UART serial link faults
  - Stale telemetry data
  - Checksum/parse errors
- **Privacy Notice**: Explains coordinate alteration/rounding in public demo mode.
- **Dark Industrial Styling**: Sleek CSS variables, tech grids, LED pulses, custom scrollbars, and micro-animations.

## File Structure

- `src/types/telemetry.ts`: TypeScript data models matching the Pi agent API.
- `src/lib/api.ts`: API client. Calls the agent on the page's own origin; a 401 sends the app back to the login screen.
- `src/hooks/useTelemetry.ts`: React hook managing the 2-second interval polling.
- `src/components/StatusBadge.tsx`: Reusable status indicator badge with glowing LED behavior.
- `src/components/MetricCard.tsx`: Reusable grid card for single telemetry data points.
- `src/components/PositionPanel.tsx`: Displays GPS location and metrics.
- `src/components/DeviceHealthPanel.tsx`: Displays diagnostic details.
- `src/components/Header.tsx`: Title console, clock, and connection badges.
- `src/components/TelemetryDashboard.tsx`: Central dashboard container.

## Local Configuration

In production the Pi agent serves this app (`deploy/build-web.sh pi`), so the API is same-origin.

For `npm run dev`, Vite proxies the agent's API paths to the Pi so the login cookie (SameSite=Strict) works on `localhost:5173`. The target defaults to `http://pacific-core-01.local:8000`; override it in `apps/web/.env.local`:

```env
VITE_PI_AGENT_API_URL=http://192.168.50.2:8000
```

Sign in with the same password as on the Pi.

## Running the Web App

Inside `apps/web/`:

1. Install dependencies:
   ```bash
   npm install
   ```
2. Start the development server:
   ```bash
   npm run dev
   ```
3. Build for production:
   ```bash
   npm run build
   ```
4. Run the linter:
   ```bash
   npm run lint
   ```
