"""Contract tests for the Rust core scanner (shini_core.PyProcessScanner).

These tests pin observable behavior of the scan() contract:
- create_time is a Unix epoch in seconds (psutil-compatible semantics),
- num_threads reflects the real thread count,
- username resolves to an account name.

They only exercise the public scanner interface.
"""

import os
import time

import pytest

shini_core = pytest.importorskip("shini_core", reason="shini_core.pyd not built")

_EPOCH_FLOOR = 1_500_000_000  # September 2017: every live process started after this


def _scanner():
    return shini_core.PyProcessScanner()


def _own_process(sc):
    own = os.getpid()
    for p in sc.scan(hide_system=False):
        if p.pid == own:
            return p
    pytest.fail("scanner did not return the test process itself")


def test_create_time_is_epoch_seconds():
    """create_time must be seconds since the Unix epoch, not a scaled value."""
    sc = _scanner()
    p = _own_process(sc)
    now = time.time()
    # Broken builds return a near-zero value (epoch / 1e9) which yields
    # uptime of ~20k days in the UI.
    assert _EPOCH_FLOOR < p.create_time <= now, (
        f"create_time {p.create_time!r} is not a plausible epoch timestamp"
    )


def test_num_threads_matches_process():
    """num_threads must be read from the OS, not hardcoded to 0."""
    sc = _scanner()
    p = _own_process(sc)
    assert p.num_threads >= 1, "num_threads is 0 for a live multi-threaded process"


def test_username_resolved():
    """username must resolve to an account name, never the 'Unknown' placeholder."""
    sc = _scanner()
    p = _own_process(sc)
    assert p.username and p.username.lower() != "unknown"


def test_create_time_not_scaled_for_other_processes():
    """Every returned create_time must be either a plausible epoch or 0 (unreadable)."""
    sc = _scanner()
    now = time.time()
    scaled = [
        p.pid
        for p in sc.scan(hide_system=False)
        if 0 < p.create_time < _EPOCH_FLOOR
    ]
    assert not scaled, f"create_time looks scaled (not epoch seconds) for pids {scaled[:10]}"
