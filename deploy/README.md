# Running the Pi agent as a systemd service

`fieldtrack-agent.service` runs the agent from `apps/pi-agent` as user `hector`, restarts it on failure, and stops it with SIGTERM (graceful shutdown, then SIGKILL after 20s).

## Install

On the Pi, with no agent running in a terminal (the single-instance lock refuses a second agent):

```bash
cd ~/Projects/fieldtrack-ai
git pull
apps/pi-agent/.venv/bin/pip install -r apps/pi-agent/requirements.txt

sudo cp deploy/fieldtrack-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fieldtrack-agent
systemctl status fieldtrack-agent --no-pager
```

## Dashboard and login

The agent serves the web dashboard at `http://pacific-core-01.local:8000/`. The Pi has no Node.js, so build on the Mac and copy the result over:

```bash
# Mac, from the repo root
deploy/build-web.sh pi        # npm build, then rsync to ~/Projects/fieldtrack-ai/apps/pi-agent/web_dist
```

The agent reads `web_dist/` on each request, so a new build needs no restart.

Set the dashboard password on the Pi (it prompts twice and writes only the scrypt hash to `apps/pi-agent/.env`, mode 600):

```bash
cd ~/Projects/fieldtrack-ai/apps/pi-agent
.venv/bin/python auth.py set-password
sudo systemctl restart fieldtrack-agent
```

Run the same command to change it; the restart logs out every existing session.

## iPhone: Add to Home Screen

1. Open the dashboard in **Safari** (the Tailscale address below, so the icon works at home and away).
2. Sign in.
3. Tap **Share → Add to Home Screen → Add**.

The icon opens FieldTrack full screen. Home-screen apps keep their own cookies, separate from Safari, so you sign in once more inside it.

## Access away from home: Tailscale

Tailscale puts the Pi and the iPhone on a private WireGuard network. Nothing on your router changes.

> **Never port-forward 8000 (or any agent port) on your router, and don't use `tailscale funnel`.** Both put the camera, the LEDs and the login page on the public internet, where it'll be scanned and password-guessed around the clock. The login is a second layer, not a reason to expose the agent.

On the Pi:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up            # open the printed URL and sign in
tailscale status             # the Pi should be listed
tailscale ip -4              # its 100.x.y.z address
```

On the iPhone:

1. Install **Tailscale** from the App Store and sign in with the same account.
2. Allow the VPN configuration and switch Tailscale on.
3. In the Tailscale app, find the Pi's full name under **Machines**, e.g. `pacific-core-01.tailXXXX.ts.net` (MagicDNS, on by default for new tailnets; check the DNS page of the admin console).
4. Open `http://pacific-core-01.tailXXXX.ts.net:8000/` in Safari, sign in, then add it to the Home Screen.

With Tailscale on, that address works on home Wi-Fi too (Tailscale connects directly over the LAN), so one icon covers both. Traffic is encrypted by WireGuard even though the URL is `http://`.

Optional HTTPS: enable HTTPS certificates on the admin console's DNS page, then `sudo tailscale serve --bg 8000` serves `https://pacific-core-01.tailXXXX.ts.net/` to your tailnet only. If you switch to that URL for good, set `AUTH_COOKIE_SECURE=true` in `.env` so the session cookie is never sent over plain HTTP (plain `http://…:8000` logins stop working after that).

## Operate

```bash
journalctl -u fieldtrack-agent -f          # live logs
sudo systemctl restart fieldtrack-agent    # after git pull / .env / password changes
sudo systemctl stop fieldtrack-agent       # must end within ~5s and release devices
```

To run the agent by hand for debugging, stop the service first:

```bash
sudo systemctl stop fieldtrack-agent
cd ~/Projects/fieldtrack-ai/apps/pi-agent && .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 5
```

## Uninstall

```bash
sudo systemctl disable --now fieldtrack-agent
sudo rm /etc/systemd/system/fieldtrack-agent.service
sudo systemctl daemon-reload
```
