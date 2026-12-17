"""Headless history collection daemon for ShiniAdminTask (S11.3).

Runs the same scanner the UI uses, without PyQt, so the history DB keeps
receiving snapshots while the interface is closed. The scanner records
history internally (throttled), so one scan per interval is enough.

Usage:
    python daemon.py [--interval 5] [--duration SECONDS] [--once]
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Callable

MAX_INTERVAL_S = 3600.0
MIN_INTERVAL_S = 1.0


class DaemonLoop:
    """Collect scanner snapshots on a fixed interval, errors never stop it."""

    def __init__(
        self,
        scanner,
        interval: float = 5.0,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = lambda: time.monotonic(),
    ):
        self.scanner = scanner
        self.interval = max(MIN_INTERVAL_S, min(MAX_INTERVAL_S, float(interval)))
        self._sleeper = sleeper
        self._clock = clock

    def _cycle(self) -> None:
        # ProcessScanner.scan() persists one history snapshot (throttled
        # internally); a failure must not kill the collection loop.
        try:
            self.scanner.scan()
        except Exception as exc:  # noqa: BLE001 - daemon must survive errors
            print(f"[daemon] scan failed: {exc}", file=sys.stderr, flush=True)

    def run(self, once: bool = False, duration: float | None = None, max_cycles: int | None = None) -> None:
        cycles = 0
        while True:
            self._cycle()
            cycles += 1
            if once:
                break
            if max_cycles is not None and cycles >= max_cycles:
                break
            if duration is not None and self._clock() + self.interval > duration:
                break
            self._sleeper(self.interval)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShiniAdminTask history daemon")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between snapshots")
    parser.add_argument("--duration", type=float, default=None, help="stop after this many seconds")
    parser.add_argument("--once", action="store_true", help="collect a single snapshot and exit")
    args = parser.parse_args(argv)

    from core.rust_processes import ProcessScanner

    scanner = ProcessScanner(idle_cpu_threshold=1.0)
    loop = DaemonLoop(scanner=scanner, interval=args.interval)
    print(f"[daemon] collecting history every {loop.interval:.0f}s", flush=True)
    try:
        loop.run(once=args.once, duration=args.duration)
    except KeyboardInterrupt:
        print("[daemon] stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
