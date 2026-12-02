import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="fieldtrack-tests-")

# Set before main.py loads .env (real env wins over .env), so a developer's or
# the Pi's .env can't make tests hit the network or a real ntfy topic
os.environ.setdefault("AGENT_LOCK_FILE", os.path.join(_tmp, "agent.lock"))
os.environ["WEATHER_ENABLED"] = "false"
os.environ["NTFY_TOPIC"] = ""
os.environ["NOTIFY_SETTINGS_FILE"] = os.path.join(_tmp, "notification_settings.json")
os.environ["ENV_SENSOR"] = "mock"
os.environ["LCD_ENABLED"] = "false"
