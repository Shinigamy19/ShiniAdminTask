"""ETW process-event collector adapter (S11.4).

Wraps the Rust ETW monitor behind a clean, non-raising interface and
reports missing elevation instead of failing deep in the trace API.

A real kernel trace session requires an elevated process; the UI or
daemon should run the elevated collector out of process (the daemon
started via the elevated launcher) and drain it on demand.
"""

from __future__ import annotations

import ctypes
from typing import Callable, Optional


def is_elevated() -> bool:
    """True when the current process token has elevation."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class EtwCollector:
    """Facade over shini_core.PyEtwMonitor; never raises from start/drain."""

    def __init__(
        self,
        native: Optional[object] = None,
        elevated: Optional[Callable[[], bool]] = None,
    ):
        if native is None:
            import shini_core

            native = shini_core.PyEtwMonitor()
        self._native = native
        self._elevated = elevated or is_elevated

    def start(self) -> tuple[bool, str]:
        """Start the kernel trace. Requires an elevated process."""
        if not self._elevated():
            return False, "ETW kernel trace requires an elevated (admin) process"
        try:
            self._native.start()
            return True, "OK"
        except Exception as exc:  # trace API errors (access denied, busy)
            return False, str(exc)

    def stop(self) -> None:
        try:
            self._native.stop()
        except Exception:
            pass

    def drain(self) -> list[dict]:
        try:
            return self._native.drain() or []
        except Exception:
            return []

    @property
    def running(self) -> bool:
        try:
            return bool(self._native.running)
        except Exception:
            return False
