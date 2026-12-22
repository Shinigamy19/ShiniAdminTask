"""Monitor plugin system (S11.2): WSL, Docker and Kubernetes behind one
interface, so the UI can enumerate external workloads without importing
their toolchains.

Every monitor detects its own availability and collects rows under a
timeout; missing CLIs degrade to "unavailable", never to exceptions.
"""

from __future__ import annotations

import json
import subprocess
from typing import Callable

CLI_TIMEOUT_S = 5.0


class MonitorPlugin:
    """Base class for external-workload monitors."""

    name: str = ""

    def available(self) -> bool:
        raise NotImplementedError

    def collect(self) -> list[dict]:
        raise NotImplementedError


class CliMonitor(MonitorPlugin):
    """Runs a CLI command and parses its stdout into rows.

    `runner` is injectable for tests; defaults to subprocess.run.
    """

    def __init__(
        self,
        name: str,
        command: list[str],
        parser: Callable[[str], list[dict]],
        runner=None,
        timeout: float = CLI_TIMEOUT_S,
    ):
        self.name = name
        self._command = command
        self._parser = parser
        self._runner = runner or _subprocess_run
        self._timeout = timeout

    def available(self) -> bool:
        try:
            result = self._runner(self._command[:1] + ["--version"], timeout=self._timeout)
            return result.returncode == 0
        except Exception:
            return False

    def collect(self) -> list[dict]:
        try:
            result = self._runner(self._command, timeout=self._timeout)
            if result.returncode != 0:
                return []
            return self._parser(result.stdout or "")
        except Exception:
            return []


def _subprocess_run(command: list[str], timeout: float):
    return subprocess.run(
        command, capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace",
    )


def _parse_jsonl(out: str) -> list[dict]:
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
        except json.JSONDecodeError:
            continue
    return rows


def _parse_wsl(out: str) -> list[dict]:
    rows = []
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if line.strip().upper().startswith("NAME"):
            # `wsl --list --running --verbose` prints columns: NAME STATE VERSION
            for data in lines[i + 1 :]:
                parts = data.split()
                if len(parts) >= 2:
                    rows.append({"name": parts[0], "state": parts[1]})
            break
    return rows


class PluginRegistry:
    """Keeps monitor instances and shields the UI from their failures."""

    def __init__(self):
        self._monitors: dict[str, MonitorPlugin] = {}

    def register(self, monitor: MonitorPlugin) -> None:
        self._monitors[monitor.name] = monitor

    def names(self) -> list[str]:
        return sorted(self._monitors)

    def available(self) -> list[MonitorPlugin]:
        found = []
        for name in self.names():
            try:
                if self._monitors[name].available():
                    found.append(self._monitors[name])
            except Exception:
                continue
        return found

    def collect(self, name: str) -> list[dict]:
        monitor = self._monitors.get(name)
        if monitor is None:
            return []
        try:
            return monitor.collect()
        except Exception:
            return []


def builtin_monitors() -> list[MonitorPlugin]:
    """The monitors shipped with the app; CLI absence is fine."""
    return [
        CliMonitor(
            name="wsl",
            command=["wsl", "--list", "--running", "--verbose"],
            parser=_parse_wsl,
        ),
        CliMonitor(
            name="docker",
            command=["docker", "ps", "--format", "{{json .}}"],
            parser=_parse_jsonl,
        ),
        CliMonitor(
            name="kubernetes",
            command=["kubectl", "get", "pods", "--all-namespaces", "--format", "{{json .}}"],
            parser=_parse_jsonl,
        ),
    ]
