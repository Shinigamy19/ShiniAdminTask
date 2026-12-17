"""Contract tests for the ETW collector adapter (S11.4).

Uses fakes; never starts a real trace session (that needs admin).
"""

from __future__ import annotations

import pytest

from core import etw


class FakeNativeMonitor:
    def __init__(self):
        self.started = False
        self.stopped = False
        self.rows = []
        self.fail = None

    def start(self):
        if self.fail:
            raise OSError(self.fail)
        self.started = True

    def stop(self):
        self.stopped = True

    def drain(self):
        rows, self.rows = self.rows, []
        return rows


def test_start_reports_missing_elevation_cleanly(monkeypatch):
    monkeypatch.setattr(etw, "is_elevated", lambda: False)
    fake = FakeNativeMonitor()
    collector = etw.EtwCollector(native=fake, elevated=lambda: False)
    ok, msg = collector.start()
    assert ok is False
    assert "admin" in msg.lower()
    assert fake.started is False


def test_start_with_elevation_starts_native(monkeypatch):
    fake = FakeNativeMonitor()
    collector = etw.EtwCollector(native=fake, elevated=lambda: True)
    ok, msg = collector.start()
    assert ok is True and msg == "OK"
    assert fake.started is True


def test_drain_returns_and_clears(monkeypatch):
    fake = FakeNativeMonitor()
    fake.rows = [{"kind": "start", "pid": 1}]
    collector = etw.EtwCollector(native=fake, elevated=lambda: True)
    collector.start()
    assert collector.drain() == [{"kind": "start", "pid": 1}]
    assert collector.drain() == []


def test_native_failure_is_reported_not_raised(monkeypatch):
    fake = FakeNativeMonitor()
    fake.fail = "access denied"
    collector = etw.EtwCollector(native=fake, elevated=lambda: True)
    ok, msg = collector.start()
    assert ok is False
    assert "access denied" in msg.lower()
