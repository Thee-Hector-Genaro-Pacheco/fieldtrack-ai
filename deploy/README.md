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

## Operate

```bash
journalctl -u fieldtrack-agent -f          # live logs
sudo systemctl restart fieldtrack-agent    # after git pull / .env changes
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
