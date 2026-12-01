import os
import tempfile

# Keep the test run's single-instance lock away from a real agent's lock
os.environ.setdefault("AGENT_LOCK_FILE", os.path.join(tempfile.gettempdir(), f"fieldtrack-agent-test-{os.getpid()}.lock"))
