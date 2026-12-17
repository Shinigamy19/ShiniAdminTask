"""Measured performance baseline for ShiniAdminTask.

Measures, on this machine, in this order:

1. Cold start: process spawn -> main window visible (FindWindow polling).
2. Import cost: python -X importtime breakdown of ui.main_window.
3. Refresh cycle: full scanner.scan() cost including history recording.
4. Idle cost: CPU% and RSS of the running app over a sampling window.

Run with the project venv: .venv/Scripts/python scripts/profile_perf.py
Starts and closes its own app instance.
"""

from __future__ import annotations

import ctypes
import os
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
WINDOW_TITLE = "ShiniAdminTask - Administrador de Tareas"


def cold_start(iterations: int = 3) -> list[float]:
    """Time from spawn until the main window is findable."""
    user32 = ctypes.windll.user32
    times = []
    for i in range(iterations):
        start = time.perf_counter()
        proc = subprocess.Popen([PY, "main.py"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        found = False
        while time.perf_counter() - start < 30:
            if user32.FindWindowW(None, WINDOW_TITLE):
                found = True
                break
            time.sleep(0.01)
        elapsed = (time.perf_counter() - start) * 1000
        times.append(elapsed)
        if not found:
            print("  window never appeared")
        proc.terminate()
        proc.wait(timeout=15)
        time.sleep(1.0)  # let the single-instance lock release
    return times


def import_breakdown() -> str:
    result = subprocess.run(
        [PY, "-X", "importtime", "-c", "import ui.main_window"],
        cwd=ROOT, capture_output=True, text=True,
    )
    lines = [l for l in result.stderr.splitlines() if l.startswith("import time:")]
    entries = []
    for l in lines[1:]:
        try:
            parts = l.split("|")
            self_us = int(parts[0].split(":")[1].strip())
            name = parts[-1].strip()
            entries.append((self_us, name))
        except (IndexError, ValueError):
            continue
    cumulative = {}
    for l in lines[1:]:
        try:
            parts = l.split("|")
            cum_us = int(parts[1].strip()) if len(parts) > 2 else 0
            name = parts[-1].strip()
            if name.count(".") == 0 or name.startswith(("ui", "core")):
                cumulative[name] = cum_us
        except (IndexError, ValueError):
            continue
    top = sorted(entries, key=lambda e: -e[0])[:12]
    report = ["Top self-time imports (us):"]
    for us, name in top:
        report.append(f"  {us:>8}  {name}")
    return "\n".join(report)


def refresh_cycle(samples: int = 5) -> list[float]:
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    from core.rust_processes import ProcessScanner

    scanner = ProcessScanner(idle_cpu_threshold=1.0)
    scanner.scan()  # warm-up (CPU deltas need two passes)
    times = []
    for _ in range(samples):
        start = time.perf_counter()
        procs = scanner.scan()
        times.append((time.perf_counter() - start) * 1000)
    return times, len(procs)


def idle_cost(window_s: int = 15) -> None:
    """Launch the app, sample its CPU% and RSS while it runs."""
    import psutil

    proc = subprocess.Popen([PY, "main.py"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(4)  # window up, refresh loop running
    p = psutil.Process(proc.pid)
    samples = []
    t0 = time.time()
    while time.time() - t0 < window_s:
        try:
            samples.append(p.cpu_percent(interval=1.0))
        except psutil.NoSuchProcess:
            break
    rss_mb = p.memory_info().rss / 1024 / 1024 if p.is_running() else 0
    proc.terminate()
    print(f"Idle over {window_s}s: CPU avg {statistics.mean(samples):.1f}%  max {max(samples):.1f}%  RSS {rss_mb:.0f} MB")


def main() -> int:
    print("== Refresh cycle (scanner.scan, full table data) ==")
    times, n = refresh_cycle()
    for t in times:
        print(f"  {t:7.1f} ms   ({n} processes)")
    print("\n== Idle cost of the running app ==")
    idle_cost()
    print("\n== Cold start (spawn -> window visible) ==")
    for t in cold_start():
        print(f"  {t:7.0f} ms")
    print("\n== Import breakdown ==")
    print(import_breakdown())
    return 0


if __name__ == "__main__":
    sys.exit(main())
