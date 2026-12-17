"""Elevated ETW probe: verifies a live kernel process capture.

Run elevated (admin). Starts the kernel trace, spawns a probe child
process, drains events for a few seconds and writes a JSON report to
the output path given as the only argument. Exits 0 on success.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

sys.path.insert(0, r"C:\Users\erosd\OneDrive\Documentos\GitHub\ShiniAdminTask")

from core.etw import EtwCollector, is_elevated


def main() -> int:
    out_path = sys.argv[1]
    report: dict = {"elevated": is_elevated()}

    collector = EtwCollector()
    ok, msg = collector.start()
    report["start_ok"] = ok
    report["start_msg"] = msg[:200]
    if not ok:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f)
        return 1

    try:
        # Generate two probe children so the kernel provider emits start events.
        subprocess.Popen(["cmd.exe", "/c", "ping", "-n", "2", "127.0.0.1"],
                         creationflags=subprocess.CREATE_NO_WINDOW)
        time.sleep(6.0)
        events = collector.drain()
        report["events_captured"] = len(events)
        report["kinds"] = sorted({e.get("kind") for e in events})
        report["sample"] = events[:5]
        # Second drain: buffer must be empty now
        report["second_drain_empty"] = collector.drain() == []
        report["running"] = collector.running
    finally:
        collector.stop()
        time.sleep(1.0)

    report["verdict"] = (
        "PASS"
        if report.get("events_captured", 0) > 0 and "start" in report.get("kinds", [])
        else "FAIL"
    )
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
