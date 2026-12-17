"""Entry point for ShiniAdminTask."""

import sys
import os
import traceback
import ctypes

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shini_error.log")


def _log_exc(kind, exc_type, exc_value, tb):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n=== {kind} ===\n")
            traceback.print_exception(exc_type, exc_value, tb, file=f)
    except Exception:
        pass


def _excepthook(exc_type, exc_value, tb):
    _log_exc("UNCAUGHT", exc_type, exc_value, tb)


def _thread_excepthook(args):
    _log_exc("THREAD", args.exc_type, args.exc_value, args.exc_traceback)


sys.excepthook = _excepthook
try:
    import threading
    threading.excepthook = _thread_excepthook
except Exception:
    pass

# Elevate process priority so scanning stays fast even under load
try:
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00000080)  # HIGH_PRIORITY_CLASS
except Exception:
    pass

from PyQt6 import QtWidgets

from ui.main_window import MainWindow


# Mapping for --tab: user-facing tab names as they appear in the tab bar.
TAB_WIDGETS = {
    "procesos": "proc_widget",
    "plugins": "plugins_widget",
}


def main():
    import argparse

    parser = argparse.ArgumentParser(description="ShiniAdminTask")
    parser.add_argument(
        "--tab",
        choices=sorted(TAB_WIDGETS),
        help="tab shown on start",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="start minimized (no focus steal; useful for automated checks)",
    )
    args = parser.parse_args()
    try:
        app = QtWidgets.QApplication(sys.argv)
        app.setApplicationName("ShiniAdminTask")
        app.setStyle("Fusion")
        win = MainWindow(start_tab=TAB_WIDGETS.get(args.tab, ""))
        if args.minimized:
            win.showMinimized()
        else:
            win.show()
        sys.exit(app.exec())
    except Exception:
        _log_exc("MAIN", *sys.exc_info())
        sys.exit(1)


if __name__ == "__main__":
    main()
PY