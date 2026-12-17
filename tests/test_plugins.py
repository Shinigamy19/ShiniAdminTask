"""Contract tests for the monitor plugin system (S11.2).

Monitors wrap external CLIs (wsl, docker, kubectl) behind a common
interface: availability detection, timeout-protected collection, and a
registry the UI can enumerate. Tests inject fakes; no real CLI runs.
"""

from __future__ import annotations

import pytest

from core.plugins import MonitorPlugin, PluginRegistry


class FakeGood(MonitorPlugin):
    name = "fake_good"

    def available(self) -> bool:
        return True

    def collect(self) -> list[dict]:
        return [{"id": "x"}]


class FakeUnavailable(MonitorPlugin):
    name = "fake_unavailable"

    def available(self) -> bool:
        return False

    def collect(self) -> list[dict]:
        raise AssertionError("collect() must not run when unavailable")


def test_registry_lists_available_plugins_only():
    reg = PluginRegistry()
    reg.register(FakeGood())
    reg.register(FakeUnavailable())
    names = [p.name for p in reg.available()]
    assert names == ["fake_good"]


def test_registry_collect_returns_rows():
    reg = PluginRegistry()
    reg.register(FakeGood())
    rows = reg.collect("fake_good")
    assert rows == [{"id": "x"}]


def test_registry_collect_unknown_returns_empty():
    reg = PluginRegistry()
    assert reg.collect("nope") == []


def test_collect_never_raises():
    class Boom(MonitorPlugin):
        name = "boom"

        def available(self) -> bool:
            return True

        def collect(self) -> list[dict]:
            raise RuntimeError("cli exploded")

    reg = PluginRegistry()
    reg.register(Boom())
    assert reg.collect("boom") == []


def test_builtin_monitors_exist():
    from core.plugins import builtin_monitors

    monitors = builtin_monitors()
    names = {p.name for p in monitors}
    assert {"wsl", "docker", "kubernetes"} <= names


def test_monitor_collect_uses_timeout(monkeypatch):
    """The CLI wrapper must pass a timeout to subprocess so the UI never hangs."""
    from core.plugins import CliMonitor

    seen = {}

    def fake_run(args, timeout=None, **kwargs):
        seen["timeout"] = timeout
        seen["args"] = args
        return subprocess_completed(stdout="[]")

    def subprocess_completed(stdout: str):
        from types import SimpleNamespace

        return SimpleNamespace(stdout=stdout, returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    m = CliMonitor(
        name="docker",
        command=["docker", "ps", "--format", "{{json .}}"],
        parser=lambda out: [],
    )
    m.available()
    assert seen["timeout"] is not None and 0 < seen["timeout"] <= 10
