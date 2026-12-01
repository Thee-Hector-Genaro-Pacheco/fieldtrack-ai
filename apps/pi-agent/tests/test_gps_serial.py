import logging
import sys
import threading
import time
import types

import gps_reader
from gps_reader import GPSState, SerialRateLogger, calculate_nmea_checksum, extract_nmea


def nmea(body: str) -> str:
    return f"${body}*{calculate_nmea_checksum(body)}"


GGA = nmea("GPGGA,172000.00,3343.8000,N,11817.4000,W,1,04,1.8,31.6,M,-34.0,M,,")
RMC = nmea("GPRMC,172000.00,A,3343.8000,N,11817.4000,W,0.1,0.0,011226,,,A")


def test_extract_nmea_plain_and_with_leading_noise():
    assert extract_nmea(f"{GGA}\r\n".encode()) == GGA
    assert extract_nmea(b"\x00\x00\xff" + f"{RMC}\r\n".encode()) == RMC
    assert extract_nmea(b"\x00garbage\r\n") is None
    assert extract_nmea(b"\r\n") is None
    assert extract_nmea(b"$\r\n") is None


def test_rate_logger_reports_bytes_and_flags_silence(caplog):
    now = [0.0]
    rl = SerialRateLogger("/dev/ttyAMA0", 10, clock=lambda: now[0])
    rl.record(70, True)
    rl.record(5, False)
    assert rl.maybe_log() is None  # interval not reached
    now[0] = 10.0
    with caplog.at_level(logging.INFO, logger="pi-agent"):
        msg = rl.maybe_log()
    assert "75 bytes, 2 lines, 1 NMEA sentences" in msg
    # Next interval with nothing read is a warning that names the likely causes
    now[0] = 20.0
    with caplog.at_level(logging.INFO, logger="pi-agent"):
        msg = rl.maybe_log()
    assert "0 bytes" in msg and "check GPS power" in msg
    assert caplog.records[-1].levelno == logging.WARNING


def test_rate_logger_disabled_with_zero_interval():
    rl = SerialRateLogger("/dev/ttyAMA0", 0, clock=lambda: 1e9)
    assert rl.maybe_log() is None


class FakeSerial:
    """Stands in for serial.Serial: yields queued lines, then b'' (timeout)."""

    lines = []

    def __init__(self, port, baud, timeout=1.0):
        self._lines = list(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def readline(self):
        if self._lines:
            return self._lines.pop(0)
        time.sleep(0.01)
        return b""


def run_reader(monkeypatch, lines):
    FakeSerial.lines = lines
    monkeypatch.setitem(sys.modules, "serial", types.SimpleNamespace(Serial=FakeSerial))
    state = GPSState(mode="auto")
    stop = threading.Event()
    t = threading.Thread(target=gps_reader.serial_reader_loop, args=(state, stop), daemon=True)
    t.start()
    deadline = time.time() + 2
    while time.time() < deadline and state.sentences_parsed < 2:
        time.sleep(0.01)
    stop.set()
    t.join(timeout=2)
    return state


def test_serial_loop_parses_noisy_lines_and_goes_live(monkeypatch):
    lines = [
        b"\x00\x00" + f"{GGA}\r\n".encode(),  # noise before '$' used to be dropped
        f"{RMC}\r\n".encode(),
    ]
    state = run_reader(monkeypatch, lines)
    assert state.sentences_parsed == 2
    assert state.bytes_received == sum(len(l) for l in lines)

    tel = state.get_telemetry_snapshot(public_demo_mode=False, stale_after_seconds=5)
    assert tel.source == "live"
    assert tel.fix is True
    assert tel.satellites_used == 4
    assert tel.hdop == 1.8
    assert tel.device_health.bytes_received == state.bytes_received


def test_serial_loop_with_silent_port_stays_mock(monkeypatch):
    state = run_reader(monkeypatch, [])
    tel = state.get_telemetry_snapshot(public_demo_mode=False, stale_after_seconds=5)
    assert state.serial_connected is True
    assert tel.source == "mock"
    assert tel.device_health.bytes_received == 0
