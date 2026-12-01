"""Process-level plumbing for the Pi agent: .env loading, single-instance lock,
and a shutdown signal that long-lived responses (the MJPEG stream) can watch."""

import fcntl
import logging
import os
import signal
import threading
from pathlib import Path
from typing import Callable, Optional

from dotenv import load_dotenv

logger = logging.getLogger("pi-agent")

AGENT_DIR = Path(__file__).resolve().parent
DEFAULT_LOCK_FILE = "/tmp/fieldtrack-agent.lock"

# Set when SIGTERM/SIGINT arrives. uvicorn waits for open connections to close
# before running lifespan shutdown, so endless responses must stop on this.
shutdown_requested = threading.Event()


def load_env(env_file: Optional[Path] = None) -> bool:
    """Load apps/pi-agent/.env. Variables already set in the environment win."""
    path = env_file or AGENT_DIR / ".env"
    loaded = load_dotenv(path, override=False)
    if loaded:
        logger.info(f"Loaded settings from {path} (existing environment variables take precedence).")
    return loaded


class AgentAlreadyRunningError(RuntimeError):
    pass


class InstanceLock:
    """Exclusive flock on a lock file. The kernel drops it when the process dies,
    so a crashed agent never leaves a stale lock behind."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or os.getenv("AGENT_LOCK_FILE", DEFAULT_LOCK_FILE)
        self._fd: Optional[int] = None

    def acquire(self) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = ""
            try:
                holder = os.pread(fd, 32, 0).decode().strip()
            except OSError:
                pass
            os.close(fd)
            raise AgentAlreadyRunningError(
                f"Another FieldTrack agent is already running"
                f"{f' (PID {holder})' if holder else ''}; lock held on {self.path}. "
                f"Stop it first (e.g. `systemctl stop fieldtrack-agent` or Ctrl+C in its terminal)."
            ) from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
        self._fd = fd
        logger.info(f"Acquired single-instance lock {self.path} (PID {os.getpid()}).")

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            os.ftruncate(self._fd, 0)
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None


def install_shutdown_hook() -> Callable[[], None]:
    """Chain onto the current SIGTERM/SIGINT handlers (uvicorn's) so
    shutdown_requested is set as soon as a stop signal arrives.

    Returns a function that restores the previous handlers. A no-op off the
    main thread (e.g. under TestClient), where signals can't be handled.
    """
    shutdown_requested.clear()
    if threading.current_thread() is not threading.main_thread():
        return lambda: None

    previous = {}

    def handler(sig, frame):
        shutdown_requested.set()
        prev = previous.get(sig)
        if callable(prev):
            prev(sig, frame)
        elif prev == signal.SIG_DFL:
            signal.signal(sig, signal.SIG_DFL)
            signal.raise_signal(sig)

    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.signal(sig, handler)

    def restore():
        for sig, prev in previous.items():
            try:
                signal.signal(sig, prev)
            except (TypeError, ValueError):
                pass

    return restore
