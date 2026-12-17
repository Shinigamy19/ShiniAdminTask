"""Contract tests for the headless history daemon (S11.3).

The daemon collects history snapshots when the UI is closed. Tests use a
fake scanner so nothing touches the real system or the real history DB.
"""

from __future__ import annotations

from daemon import DaemonLoop


class FakeScanner:
    def __init__(self):
        self.calls = 0

    def scan(self):
        self.calls += 1
        return []


def test_once_runs_a_single_cycle():
    scanner = FakeScanner()
    loop = DaemonLoop(scanner=scanner, interval=5.0, sleeper=lambda s: None)
    loop.run(once=True)
    assert scanner.calls == 1


def test_runs_until_deadline():
    scanner = FakeScanner()
    slept = []
    loop = DaemonLoop(
        scanner=scanner,
        interval=2.0,
        sleeper=slept.append,
        clock=lambda: 0.0 if not slept else sum(slept),
    )
    loop.run(duration=5.9)
    # cycles at t=0, 2, 4 -> 3 scans, sleeping between them
    assert scanner.calls == 3
    assert slept == [2.0, 2.0]


def test_interval_respected():
    scanner = FakeScanner()
    slept = []
    loop = DaemonLoop(scanner=scanner, interval=7.0, sleeper=slept.append, clock=lambda: 0.0)
    loop.run(max_cycles=3)
    assert scanner.calls == 3
    assert slept == [7.0, 7.0]


def test_scan_error_does_not_stop_the_loop():
    class Flaky:
        def __init__(self):
            self.calls = 0

        def scan(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("boom")
            return []

    scanner = Flaky()
    loop = DaemonLoop(scanner=scanner, interval=1.0, sleeper=lambda s: None)
    loop.run(max_cycles=2)
    assert scanner.calls == 2
