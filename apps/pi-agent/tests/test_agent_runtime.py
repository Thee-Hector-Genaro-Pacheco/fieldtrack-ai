import asyncio
import os

import pytest
from fastapi.testclient import TestClient

import agent_runtime
from agent_runtime import AgentAlreadyRunningError, InstanceLock, load_env, shutdown_requested
from main import app, generate_mjpeg_stream


def test_second_instance_is_refused_with_clear_error(tmp_path):
    path = str(tmp_path / "agent.lock")
    first = InstanceLock(path)
    first.acquire()
    try:
        with pytest.raises(AgentAlreadyRunningError) as excinfo:
            InstanceLock(path).acquire()
        msg = str(excinfo.value)
        assert "already running" in msg
        assert f"PID {os.getpid()}" in msg
        assert path in msg
    finally:
        first.release()

    # Released lock can be taken again
    again = InstanceLock(path)
    again.acquire()
    again.release()


def test_app_startup_fails_while_another_agent_holds_lock():
    holder = InstanceLock()
    holder.acquire()
    try:
        with pytest.raises(AgentAlreadyRunningError):
            with TestClient(app):
                pass
    finally:
        holder.release()
    # And starts normally once the other agent is gone
    with TestClient(app) as client:
        assert client.get("/").status_code == 200


def test_env_file_loads_but_real_env_wins(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("FT_TEST_FROM_FILE=file\nFT_TEST_OVERRIDE=file\n")
    monkeypatch.delenv("FT_TEST_FROM_FILE", raising=False)
    monkeypatch.setenv("FT_TEST_OVERRIDE", "real")
    assert load_env(env_file) is True
    assert os.environ["FT_TEST_FROM_FILE"] == "file"
    assert os.environ["FT_TEST_OVERRIDE"] == "real"
    monkeypatch.delenv("FT_TEST_FROM_FILE")


def test_mjpeg_stream_ends_when_shutdown_requested():
    async def consume():
        gen = generate_mjpeg_stream()
        task = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.1)
        shutdown_requested.set()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(task, timeout=1.0)

    shutdown_requested.clear()
    try:
        asyncio.run(consume())
    finally:
        shutdown_requested.clear()


def test_shutdown_hook_sets_flag_and_chains_previous_handler():
    import signal

    calls = []
    original = signal.signal(signal.SIGTERM, lambda s, f: calls.append(s))
    try:
        restore = agent_runtime.install_shutdown_hook()
        assert not shutdown_requested.is_set()
        signal.raise_signal(signal.SIGTERM)
        assert shutdown_requested.is_set()
        assert calls == [signal.SIGTERM]
        restore()
    finally:
        signal.signal(signal.SIGTERM, original)
        shutdown_requested.clear()
