"""Contract tests for the process management API consumed by the UI.

The UI unpacks (success, value) from every scanner management call.
These tests pin that contract using the test process itself, changing
nothing (every set operation writes back the value just read).
"""

import os

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows-only API")


@pytest.fixture(scope="module")
def scanner():
    from core.rust_processes import ProcessScanner

    return ProcessScanner(idle_cpu_threshold=1.0)


def _own_pid():
    return os.getpid()


def test_get_affinity_returns_mask(scanner):
    ok, mask = scanner.get_affinity(_own_pid())
    assert ok is True
    assert mask > 0


def test_set_affinity_writeback(scanner):
    ok, mask = scanner.get_affinity(_own_pid())
    assert ok
    ok2, msg = scanner.set_affinity(_own_pid(), mask)
    assert ok2 is True and msg == "OK"


def test_get_priority_returns_class(scanner):
    ok, cls = scanner.get_priority(_own_pid())
    assert ok is True
    assert cls in (0x20, 0x40, 0x80, 0x4000, 0x8000, 0x100)


def test_set_priority_writeback(scanner):
    ok, cls = scanner.get_priority(_own_pid())
    assert ok
    ok2, msg = scanner.set_priority(_own_pid(), cls)
    assert ok2 is True and msg == "OK"


def test_get_io_priority_contract(scanner):
    ok, value = scanner.get_io_priority(_own_pid())
    assert ok is True or (ok is False and value == 0)


def test_get_memory_priority_contract(scanner):
    ok, value = scanner.get_memory_priority(_own_pid())
    assert ok is True or (ok is False and value == 0)


def test_trim_working_set_own_process(scanner):
    ok, msg = scanner.trim_working_set(_own_pid())
    assert ok is True and msg == "OK"
