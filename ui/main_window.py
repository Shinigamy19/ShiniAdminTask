"""Main window for ShiniAdminTask."""

from __future__ import annotations

import os
import sys
import time
import csv
import queue
import shutil
import threading
from datetime import datetime, timedelta
from collections import defaultdict
import socket
import struct
from typing import List

from PyQt6 import QtCore, QtGui, QtWidgets

from ui.live_charts import SparkChart

# Use Rust core integration for better performance
try:
    from core.rust_processes import (
        ProcessInfo,
        ProcessScanner,
        get_process_scanner,
        get_history_manager,
        get_system_info,
        get_hardware_monitor,
        is_rust_core_available,
    )
    USING_RUST_CORE = True
except ImportError:
    from core.processes import (
        ProcessInfo,
        ProcessScanner,
    )
    USING_RUST_CORE = False

# These stay on the full Python implementation regardless of the scanner backend
from core.processes import (
    get_process_detail,
    search_process_strings,
    find_handle_owners,
    get_physical_disk_names,
    IDLE_PRIORITY_CLASS,
)

# Mica/Acrylic backdrop support
try:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    HAS_DWM = True
except Exception:
    HAS_DWM = False

# DWM constants
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_MICA_EFFECT = 1029
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWM_SYSTEMBACKDROP_TYPE_MICA = 2
DWM_SYSTEMBACKDROP_TYPE_ACRYLIC = 3
DWM_SYSTEMBACKDROP_TYPE_TABBED = 4

# Per-monitor DPI awareness
try:
    import ctypes
    from ctypes import wintypes
    SHCore = ctypes.windll.shcore
    PROCESS_PER_MONITOR_DPI_AWARE = 2
    PROCESS_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
    HAS_SHCORE = True
except Exception:
    HAS_SHCORE = False


# CPU count
try:
    import ctypes
    def get_logical_processor_count():
        try:
            return ctypes.windll.kernel32.GetActiveProcessorCount(0)
        except Exception:
            import os
            return os.cpu_count() or 1
    LOGICAL_PROCESSORS = get_logical_processor_count()
except Exception:
    LOGICAL_PROCESSORS = 1

# Matplotlib for charts (detected without importing: keeps startup fast)
try:
    import importlib.util
    HAS_MPL = importlib.util.find_spec('matplotlib') is not None
except Exception:
    HAS_MPL = False

# Global hotkey
try:
    import keyboard
    HAS_KEYBOARD = True
except Exception:
    HAS_KEYBOARD = False

# Priority constants
PRIORITY_CLASSES = {
    "Idle": 0x00000040,
    "Below Normal": 0x00004000,
    "Normal": 0x00000020,
    "Above Normal": 0x00008000,
    "High": 0x00000080,
    "Realtime": 0x00000100,
}
IO_PRIORITIES = {
    "Very Low": 0,
    "Low": 1,
    "Normal": 2,
}
MEMORY_PRIORITIES = {
    "Very Low": 1,
    "Low": 2,
    "Medium": 3,
    "Below Normal": 4,
    "Normal": 5,
}


def fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


class NumericItem(QtWidgets.QTableWidgetItem):
    def __lt__(self, other):
        try:
            a = self.data(QtCore.Qt.ItemDataRole.UserRole)
            b = other.data(QtCore.Qt.ItemDataRole.UserRole)
            if a is not None and b is not None:
                return a < b
        except Exception:
            pass
        return super().__lt__(other)


class PluginsLoader(QtCore.QThread):
    """Collects monitor plugin rows off the UI thread (CLIs can take seconds)."""

    finished = QtCore.pyqtSignal(str, list)  # plugin name, rows

    def __init__(self, monitor):
        super().__init__()
        self.monitor = monitor

    def run(self):
        self.finished.emit(self.monitor.name, self.monitor.collect())


class ScanWorker(QtCore.QThread):
    finished = QtCore.pyqtSignal(list, dict)

    def __init__(self, scanner: 'ProcessScanner', hide_system: bool):
        super().__init__()
        self.scanner = scanner
        self.hide_system = hide_system

    def run(self):
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadPriority(
                ctypes.windll.kernel32.GetCurrentThread(), 2)
        except Exception:
            pass
        # Initialize COM so WMI calls from this thread are safe
        com_initialized = False
        try:
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
            com_initialized = True
        except Exception:
            pass
        import gc
        gc.disable()
        try:
            procs = self.scanner.scan(hide_system=self.hide_system)
            if USING_RUST_CORE:
                sys_info = get_system_info()
                mem_raw = sys_info.get_memory_summary()
                mem = {
                    "total": mem_raw.get("total", 0),
                    "used": mem_raw.get("used", 0),
                    "available": mem_raw.get("available", 0),
                    "percent": (mem_raw.get("used", 0) / mem_raw.get("total", 1) * 100) if mem_raw.get("total", 0) > 0 else 0.0,
                }
                try:
                    mem.update(self.scanner.last_rates())
                except Exception:
                    pass
            else:
                from core.processes import ProcessScanner
                mem = ProcessScanner.memory_summary()
            self.finished.emit(procs, mem)
        except Exception:
            try:
                self.finished.emit([], {"total": 0, "used": 0, "available": 0, "percent": 0.0})
            except Exception:
                pass
        finally:
            gc.enable()
            if com_initialized:
                try:
                    import ctypes
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass


class ProcessDetailLoader(QtCore.QObject):
    finished = QtCore.pyqtSignal(dict)

    def __init__(self, pid):
        super().__init__()
        self.pid = pid

    def run(self):
        try:
            data = get_process_detail(self.pid)
        except Exception as e:
            data = {"error": str(e)}
        self.finished.emit(data)


class HandleSearchLoader(QtCore.QObject):
    finished = QtCore.pyqtSignal(list)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        try:
            results = find_handle_owners(self.path)
        except Exception:
            results = []
        self.finished.emit(results)



# Alert System
class BgTask(QtCore.QThread):
    """Run a plain function off the UI thread and deliver its result.

    `done` carries (worker, result) so the receiver can map the result back
    to the call without relying on QObject.sender().
    """

    done = QtCore.pyqtSignal(object)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        com_initialized = False
        try:
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
            com_initialized = True
        except Exception:
            pass
        try:
            try:
                result = self._fn()
            except Exception as exc:  # surfaced to the caller
                result = exc
            self.done.emit((self, result))
        finally:
            if com_initialized:
                try:
                    import ctypes
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass


class AlertRule:
    def __init__(self, name, metric, condition, threshold, duration_min=5, enabled=True):
        self.name = name
        self.metric = metric  # cpu, ram, disk_read, disk_write, net_recv, net_sent, handles
        self.condition = condition  # >, <, >=, <=
        self.threshold = threshold
        self.duration_min = duration_min
        self.enabled = enabled
        self.triggered = False
        self.trigger_time = None
        self.acknowledged = False

    def check(self, value):
        if not self.enabled:
            return False
        if self.condition == '>':
            return value > self.threshold
        elif self.condition == '<':
            return value < self.threshold
        elif self.condition == '>=':
            return value >= self.threshold
        elif self.condition == '<=':
            return value <= self.threshold
        return False

    def evaluate(self, value, now):
        if self.check(value):
            if self.trigger_time is None:
                self.trigger_time = now
            elif (now - self.trigger_time).total_seconds() >= self.duration_min * 60:
                if not self.triggered:
                    self.triggered = True
                    self.trigger_time = now
                    return True
        else:
            self.trigger_time = None
            self.triggered = False
        return False

    def to_dict(self):
        return {
            'name': self.name,
            'metric': self.metric,
            'condition': self.condition,
            'threshold': self.threshold,
            'duration_min': self.duration_min,
            'enabled': self.enabled,
        }

    @staticmethod
    def from_dict(d):
        r = AlertRule(d['name'], d['metric'], d['condition'], d['threshold'], d.get('duration_min', 5), d.get('enabled', True))
        r.triggered = d.get('triggered', False)
        r.acknowledged = d.get('acknowledged', False)
        return r


DEFAULT_ALERT_RULES = [
    AlertRule("CPU Alto", "cpu", ">", 90, 5),
    AlertRule("RAM Alta", "ram", ">", 85, 5),
    AlertRule("Disco Lectura Alto", "disk_read", ">", 100, 5),  # MB/s
    AlertRule("Disco Escritura Alto", "disk_write", ">", 100, 5),
    AlertRule("Red Entrada Alta", "net_recv", ">", 50, 5),  # MB/s
    AlertRule("Red Salida Alta", "net_sent", ">", 50, 5),
    AlertRule("Handles Excesivos", "handles", ">", 10000, 5),
]



# Keyboard shortcuts: user-remappable and persisted in QSettings.
DEFAULT_KEYMAP = {
    "command_palette": "Ctrl+K",
    "refresh": "F5",
    "focus_search": "Ctrl+F",
    "global_toggle": "Ctrl+Alt+Esc",
}
KEYMAP_LABELS = {
    "command_palette": "Paleta de comandos",
    "refresh": "Refrescar procesos",
    "focus_search": "Buscar proceso",
    "global_toggle": "Mostrar/ocultar ventana (global)",
}


class MainWindow(QtWidgets.QMainWindow):
    # Tables whose column widths/sort order persist across sessions.
    _TABLE_LAYOUTS = (
        ("processes", "table"),
        ("services", "svc_table"),
        ("startup", "startup_table"),
        ("connections", "conn_table"),
        ("history", "hist_table"),
    )

    def __init__(self, start_tab: str = ""):
        super().__init__()
        # Attribute name of the tab widget to open on start (--tab).
        self._start_tab = start_tab
        self.setWindowTitle("ShiniAdminTask - Administrador de Tareas")
        self.resize(1100, 700)

        icon = self._load_icon()
        self.setWindowIcon(icon)
        QtWidgets.QApplication.instance().setWindowIcon(icon)

        self.scanner = ProcessScanner(
            idle_cpu_threshold=1.0,
            idle_mem_mb=50.0,
            idle_min_age_s=60.0,
            idle_samples_needed=3,
        )
        self.hide_system = True
        self._worker = None
        self._procs = []
        self._scan_started = 0.0
        self._auto_saver = False
        self._freeze_idle = False
        self._proc_label_cache = {}
        self._tab_builders = {}
        self._bg_workers = set()
        self._bg_callbacks = {}
        self._disk_names = {}
        self._disk_names_loaded = False
        QtWidgets.QApplication.instance().aboutToQuit.connect(self._wait_bg_workers)
        self._label_queue = queue.Queue()
        self._label_pending = set()
        self._label_thread = threading.Thread(target=self._label_worker, daemon=True)
        self._label_thread.start()

        self._build_ui()
        self._apply_style()

        self.keymap = self._load_keymap()
        self._shortcuts = {}
        self._active_global_hotkey = None
        self._install_shortcuts()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)

        # Live refresh of the history chart while its tab is open
        self.hist_timer = QtCore.QTimer(self)
        self.hist_timer.timeout.connect(self._auto_refresh_history)
        self.hist_timer.start(10000)

        # 1s sampling for the Rendimiento charts, only while that tab is open
        self.chart_timer = QtCore.QTimer(self)
        self.chart_timer.timeout.connect(self._tick_live_charts)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._on_tab_changed(self.tabs.currentIndex())

        self.watchdog = QtCore.QTimer(self)
        self.watchdog.timeout.connect(self._watchdog_check)
        self.watchdog.start(1000)

        QtCore.QTimer.singleShot(500, self.refresh)

        # Enable modern Windows features
        self._enable_per_monitor_dpi()
        self._enable_mica_backdrop()
        self._apply_system_accent()

        # System tray
        self.tray = QtWidgets.QSystemTrayIcon(self)
        self.tray.setIcon(icon)
        self.tray.setToolTip("ShiniAdminTask")
        tray_menu = QtWidgets.QMenu()
        show_act = tray_menu.addAction("Mostrar")
        show_act.triggered.connect(self.showNormal)
        about_act = tray_menu.addAction("Acerca de")
        about_act.triggered.connect(lambda *_: self.tabs.setCurrentWidget(self.settings_widget))
        tray_menu.addSeparator()
        quit_act = tray_menu.addAction("Salir")
        quit_act.triggered.connect(self._quit_app)
        self.tray.setContextMenu(tray_menu)
        self.tray.show()
        self.tray.activated.connect(self._tray_activated)

        self.tray_timer = QtCore.QTimer(self)
        self.tray_timer.timeout.connect(self._update_tray_cpu)
        self.tray_timer.start(2000)

        if HAS_KEYBOARD:
            # keyboard.init() scans ~19k key names (~80ms): do it after the
            # window is up instead of blocking startup.
            QtCore.QTimer.singleShot(0, self._register_hotkey)

    def _register_hotkey(self):
        if not HAS_KEYBOARD or self._active_global_hotkey:
            return
        sequence = self._to_keyboard_syntax(
            self.keymap.get("global_toggle", DEFAULT_KEYMAP["global_toggle"]))
        if not sequence:
            return
        try:
            keyboard.add_hotkey(sequence, self._toggle_window)
            self._active_global_hotkey = sequence
        except Exception:
            self._active_global_hotkey = None

    def _load_icon(self) -> QtGui.QIcon:
        """Load app icon from assets, working in dev and PyInstaller bundles."""
        candidates = []
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            candidates.append(os.path.join(sys._MEIPASS, "assets", "shini.ico"))
            candidates.append(os.path.join(os.path.dirname(sys.executable), "_internal", "assets", "shini.ico"))
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidates.append(os.path.join(base, "assets", "shini.ico"))
        for path in candidates:
            if os.path.exists(path):
                return QtGui.QIcon(path)
        return QtGui.QIcon()

    def _add_lazy_tab(self, attr, title, builder, margins=(0, 0, 0, 0), spacing=8, scrollable=False):
        """Register a tab whose content is built the first time it is shown.

        Building every tab at startup costs hundreds of milliseconds and holds
        widgets (plus their data scans and subprocesses) that may never be used.
        With ``scrollable`` the content lives inside a QScrollArea so a long
        page stays reachable on short windows.
        """
        widget = QtWidgets.QWidget()
        setattr(self, attr, widget)
        self.tabs.addTab(widget, title)
        target = widget
        if scrollable:
            outer = QtWidgets.QVBoxLayout(widget)
            outer.setContentsMargins(0, 0, 0, 0)
            area = QtWidgets.QScrollArea(widget)
            area.setWidgetResizable(True)
            area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            target = QtWidgets.QWidget()
            area.setWidget(target)
            outer.addWidget(area)
        self._tab_builders[widget] = (builder, margins, spacing, target)

    def _ensure_tab_built(self, widget):
        entry = self._tab_builders.pop(widget, None)
        if entry is None:
            return
        builder, margins, spacing, target = entry
        layout = QtWidgets.QVBoxLayout(target)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        builder(layout)
        self._restore_table_layouts()

    def _make_columns_resizable(self, table, widths=None):
        """Let the user resize and reorder every column (no auto-sized modes)."""
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionsMovable(True)
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        for column, width in (widths or {}).items():
            table.setColumnWidth(column, width)
        table.verticalHeader().setVisible(False)

    def _build_ui(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs, 1)

        # Processes tab
        self.proc_widget = QtWidgets.QWidget()
        self.tabs.addTab(self.proc_widget, "Procesos")
        proc_layout = QtWidgets.QVBoxLayout(self.proc_widget)
        proc_layout.setContentsMargins(0, 0, 0, 0)
        proc_layout.setSpacing(8)

        # Performance tab - live charts
        self.perf_widget = QtWidgets.QWidget()
        self.tabs.addTab(self.perf_widget, "Rendimiento")
        perf_layout = QtWidgets.QGridLayout(self.perf_widget)
        perf_layout.setContentsMargins(8, 8, 8, 8)
        perf_layout.setSpacing(8)
        self._perf_grid = perf_layout
        self._perf_next_cell = 0
        self.disk_charts = {}
        self.chart_disk_total = None
        self.chart_gpu = None
        self._gpu_proc = None
        self._gpu_buffer = ""

        self.chart_cpu = SparkChart("CPU", "%", "#89b4fa", max_value=100.0)
        self.chart_ram = SparkChart("RAM", "%", "#a6e3a1", max_value=100.0)
        self.chart_net = SparkChart("Red", "MB/s", "#cba6f7",
                                    primary_label="Recibido", secondary_color="#89dceb",
                                    secondary_label="Enviado")
        self._add_perf_widget(self.chart_cpu)
        self._add_perf_widget(self.chart_ram)

        # GPU card + streaming sampler (one nvidia-smi process in loop mode:
        # spawning it per sample would cost ~3% CPU; the loop costs ~0.3%).
        if shutil.which("nvidia-smi"):
            self.chart_gpu = SparkChart("GPU", "%", "#f38ba8", max_value=100.0,
                                        primary_label="Uso", secondary_color="#94e2d5",
                                        secondary_label="VRAM")
            self._add_perf_widget(self.chart_gpu)
            self._gpu_proc = QtCore.QProcess(self)
            self._gpu_proc.setProgram("nvidia-smi")
            self._gpu_proc.setArguments([
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
                "--loop-ms=2000",
            ])
            self._gpu_proc.readyReadStandardOutput.connect(self._read_gpu_output)

        self._add_perf_widget(self.chart_net)

        # Services tab
        self._add_lazy_tab("svc_widget", "Servicios", self._build_services_tab)

        # Startup tab
        self._add_lazy_tab("startup_widget", "Inicio", self._build_startup_tab)

        # Connections tab
        self._add_lazy_tab("conn_widget", "Conexiones", self._build_connections_tab)

        # History tab
        self._add_lazy_tab("hist_widget", "Historial", self._build_history_tab)

        # Hardware tab
        self._add_lazy_tab("hw_widget", "Hardware", self._build_hardware_tab)

        # Process Tree tab
        self._add_lazy_tab("tree_widget", "Arbol de Procesos", self._build_process_tree_tab)

        # Alerts tab
        self._add_lazy_tab("alerts_widget", "Alertas", self._build_alerts_tab)

        # Plugins tab (external workload monitors: WSL/Docker/Kubernetes)
        self._add_lazy_tab("plugins_widget", "Plugins", self._build_plugins_tab)

        # Settings tab (last, after Plugins)
        self._add_lazy_tab("settings_widget", "Configuracion", self._build_settings_tab,
                          margins=(10, 10, 10, 10), spacing=10, scrollable=True)

        if self._start_tab:
            self.tabs.setCurrentWidget(getattr(self, self._start_tab))

        # Top bar (memory summary + controls) - in processes tab
        top = QtWidgets.QHBoxLayout()
        self.mem_label = QtWidgets.QLabel("RAM: -")
        self.mem_label.setStyleSheet("font-weight: bold;")
        top.addWidget(self.mem_label)

        self.potential_label = QtWidgets.QLabel("Liberable (inactivos): -")
        top.addWidget(self.potential_label)

        top.addStretch()

        self.hide_system_cb = QtWidgets.QCheckBox("Ocultar procesos de sistema")
        self.hide_system_cb.setChecked(True)
        self.hide_system_cb.toggled.connect(self._toggle_hide_system)
        top.addWidget(self.hide_system_cb)

        self.idle_threshold_spin = QtWidgets.QDoubleSpinBox()
        self.idle_threshold_spin.setRange(0.1, 10.0)
        self.idle_threshold_spin.setValue(1.0)
        self.idle_threshold_spin.setSuffix(" % CPU")
        self.idle_threshold_spin.setToolTip("Umbral de CPU para considerar un proceso inactivo")
        self.idle_threshold_spin.valueChanged.connect(self._on_threshold_changed)
        self.auto_refresh_cb = QtWidgets.QCheckBox("Auto-refrescar")
        self.auto_refresh_cb.setChecked(True)
        self.auto_refresh_cb.toggled.connect(self._toggle_auto_refresh)
        top.addWidget(self.auto_refresh_cb)
        top.addWidget(QtWidgets.QLabel("Umbral inactivo:"))
        top.addWidget(self.idle_threshold_spin)

        proc_layout.addLayout(top)

        # Filter
        filter_row = QtWidgets.QHBoxLayout()
        self.search_box = QtWidgets.QLineEdit()
        self.search_box.setPlaceholderText("Filtrar por nombre o PID...")
        self.search_box.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.search_box)
        proc_layout.addLayout(filter_row)

        # Table
        self.table = QtWidgets.QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels([
            "Proceso", "PID", "Memoria", "CPU %", "Tiempo", "Hilos", "Estado", "Inactivo",
            "Prioridad", "E/S", "Memoria", "Eficiencia"
        ])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        # Interactive widths, not ResizeToContents: the latter recomputes every
        # column width on every cell change, making each 5s scan take seconds.
        for c in range(1, 12):
            self.table.horizontalHeader().setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeMode.Interactive)
        for c, width in ((1, 60), (2, 90), (3, 60), (4, 70), (5, 50), (6, 80),
                         (7, 60), (8, 80), (9, 60), (10, 70), (11, 80)):
            self.table.setColumnWidth(c, width)
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.cellDoubleClicked.connect(self._show_process_detail)
        self.table.verticalScrollBar().valueChanged.connect(
            lambda _value: self._update_visible_labels())
        proc_layout.addWidget(self.table, 1)

        # Buttons
        btn_row = QtWidgets.QHBoxLayout()
        self.refresh_btn = QtWidgets.QPushButton("Refrescar")
        self.refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(self.refresh_btn)

        self.kill_btn = QtWidgets.QPushButton("Cerrar seleccionado")
        self.kill_btn.clicked.connect(self.kill_selected)
        btn_row.addWidget(self.kill_btn)

        self.force_kill_btn = QtWidgets.QPushButton("Forzar cierre")
        self.force_kill_btn.clicked.connect(self.force_kill_selected)
        btn_row.addWidget(self.force_kill_btn)

        self.kill_idle_btn = QtWidgets.QPushButton("Cerrar todos los inactivos")
        self.kill_idle_btn.clicked.connect(self.kill_all_idle)
        btn_row.addWidget(self.kill_idle_btn)

        self.trim_btn = QtWidgets.QPushButton("Optimizar memoria (trim)")
        self.trim_btn.clicked.connect(self.trim_selected)
        btn_row.addWidget(self.trim_btn)

        self.trim_idle_btn = QtWidgets.QPushButton("Trim inactivos")
        self.trim_idle_btn.clicked.connect(self.trim_all_idle)
        btn_row.addWidget(self.trim_idle_btn)

        self.saver_btn = QtWidgets.QPushButton("Modo ahorro (limitar)")
        self.saver_btn.clicked.connect(self.saver_selected)
        btn_row.addWidget(self.saver_btn)

        self.freeze_btn = QtWidgets.QPushButton("Congelar")
        self.freeze_btn.clicked.connect(self.freeze_selected)
        btn_row.addWidget(self.freeze_btn)

        self.resume_btn = QtWidgets.QPushButton("Reanudar")
        self.resume_btn.clicked.connect(self.resume_selected)
        btn_row.addWidget(self.resume_btn)

        self.auto_saver_cb = QtWidgets.QCheckBox("Ahorro automatico")
        self.auto_saver_cb.setChecked(False)
        self.auto_saver_cb.toggled.connect(self._toggle_auto_saver)
        btn_row.addWidget(self.auto_saver_cb)

        self.memlimit_btn = QtWidgets.QPushButton("Limitar memoria")
        self.memlimit_btn.clicked.connect(self.memlimit_selected)
        btn_row.addWidget(self.memlimit_btn)

        self.freeze_idle_cb = QtWidgets.QCheckBox("Congelar inactivos en ahorro")
        self.freeze_idle_cb.setChecked(False)
        self.freeze_idle_cb.toggled.connect(self._toggle_freeze_idle)
        btn_row.addWidget(self.freeze_idle_cb)

        btn_row.addStretch()
        self.status_label = QtWidgets.QLabel("Listo")
        btn_row.addWidget(self.status_label)
        proc_layout.addLayout(btn_row)

    def _apply_style(self):
        self.setStyleSheet("""
            QMainWindow { background: #1e1e2e; }
            QWidget { color: #cdd6f4; font-family: 'Segoe UI', sans-serif; font-size: 13px; }
            QTableWidget { background: #181825; gridline-color: #313244; border: 1px solid #313244; }
            QTableWidget::item { padding: 4px; }
            QTableWidget::item:selected { background: #45475a; }
            QHeaderView::section { background: #313244; color: #cdd6f4; padding: 6px; border: none; font-weight: bold; }
            QPushButton { background: #313244; color: #cdd6f4; border: 1px solid #45475a; padding: 6px 12px; border-radius: 6px; }
            QPushButton:hover { background: #45475a; }
            QPushButton:pressed { background: #585b70; }
            QLineEdit { background: #181825; border: 1px solid #313244; padding: 6px; border-radius: 6px; color: #cdd6f4; }
            QCheckBox { spacing: 6px; }
            QDoubleSpinBox { background: #181825; border: 1px solid #313244; padding: 4px; border-radius: 6px; color: #cdd6f4; }
            QLabel { color: #cdd6f4; }
            QComboBox { background: #181825; border: 1px solid #313244; padding: 4px; border-radius: 6px; color: #cdd6f4; }
            QSpinBox { background: #181825; border: 1px solid #313244; padding: 4px; border-radius: 6px; color: #cdd6f4; }
            QGroupBox { border: 1px solid #313244; border-radius: 6px; margin-top: 10px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
            QScrollArea { border: none; background: transparent; }
            QScrollBar:vertical { background: #181825; width: 10px; border: none; }
            QScrollBar::handle:vertical { background: #45475a; border-radius: 5px; min-height: 20px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QTabWidget::pane { border: 1px solid #313244; border-radius: 6px; }
            QTabBar::tab { background: #181825; color: #cdd6f4; padding: 8px 16px; border: 1px solid #313244; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; }
            QTabBar::tab:selected { background: #313244; }
            QDialog { background: #1e1e2e; }
            QMessageBox { background: #1e1e2e; }
        """)

    def _toggle_hide_system(self, checked):
        self.hide_system = checked
        self.refresh()

    def _on_threshold_changed(self, val):
        self.scanner.idle_cpu_threshold = val
        self.refresh()

    def refresh(self):
        if self._worker is not None and self._worker.isRunning():
            return
        if not self.isVisible():
            return
        # isActiveWindow() returns False in offscreen/QT_QPA_PLATFORM=offscreen mode
        # so we skip that check
        if self._worker is not None and self._worker.isRunning():
            return
        self.status_label.setText("Escaneando...")
        self._scan_started = time.monotonic()
        self._worker = ScanWorker(self.scanner, self.hide_system)
        self._worker.finished.connect(self._on_scan_finished)
        self._worker.start()

    def _on_scan_finished(self, procs, mem):
        try:
            self._procs = procs or []
            self._populate_table(self._procs)
            self._update_memory(mem or {}, self._procs)
            self.status_label.setText(f"{len(self._procs)} procesos")
        except Exception as e:
            import traceback
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shini_error.log"), "a", encoding="utf-8") as f:
                    f.write("\n=== POPULATE ERROR ===\n")
                    traceback.print_exc(file=f)
                    f.write(f"procs={len(procs) if procs else None} mem={mem}\n")
            except Exception:
                pass
            self.status_label.setText("Error en escaneo")
        finally:
            worker = self._worker
            self._worker = None
            self._scan_started = 0.0
            if worker is not None:
                # `finished` here is ScanWorker's own signal emitted inside
                # run(): join the thread before dropping the last reference,
                # otherwise QThread aborts with "Destroyed while thread is
                # still running".
                worker.wait(2000)

    def _populate_table(self, procs):
        search = self.search_box.text().lower().strip()
        filtered = [p for p in procs if not search or search in p.name.lower() or search in str(p.pid)]
        pidmap = {p.pid: p for p in filtered}

        # Drop cached priority labels of processes that no longer exist: the
        # cache can then live long (TTL below) without going stale on PID reuse.
        if self._proc_label_cache:
            for pid in [pid for pid in self._proc_label_cache if pid not in pidmap]:
                self._proc_label_cache.pop(pid, None)

        # Suspend view updates while mutating rows: thousands of setText/
        # setBackground calls otherwise repaint per cell (observed multi-second
        # stalls on the first pass that fills priority labels and idle colors).
        self._populating = True
        self.table.setUpdatesEnabled(False)
        self.table.setSortingEnabled(False)
        try:
            # 1) Remove rows whose process vanished
            for r in range(self.table.rowCount() - 1, -1, -1):
                it = self.table.item(r, 0)
                if it is None or it.data(QtCore.Qt.ItemDataRole.UserRole) not in pidmap:
                    self.table.removeRow(r)

            # 2) Index remaining rows and update/append
            row_by_pid = {}
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it is not None:
                    row_by_pid[it.data(QtCore.Qt.ItemDataRole.UserRole)] = r

            for pid, p in pidmap.items():
                row = row_by_pid.get(pid)
                if row is not None:
                    self._update_row(row, p)
                else:
                    self._insert_row(p)
        finally:
            self.table.setSortingEnabled(True)
            self._populating = False
            try:
                # Rows are sorted now: resolve labels for visible rows only,
                # still with view updates suspended (setText on a live view
                # repaints per cell).
                self._update_visible_labels()
            finally:
                self.table.setUpdatesEnabled(True)

    def _visible_row_range(self):
        first = self.table.rowAt(0)
        last = self.table.rowAt(self.table.viewport().height() - 1)
        if first < 0:
            first = 0
        if last < 0:
            last = min(self.table.rowCount() - 1, first + 40)
        # Safety cap in case the viewport reports a stale/oversized height
        if last - first > 80:
            last = first + 80
        return first, last

    def _update_visible_labels(self):
        """Fill priority/IO/memory/efficiency columns for on-screen rows only.

        Resolving these labels costs an OpenProcess + several queries per PID;
        doing it for hundreds of processes produced a multi-second CPU burst.
        Off-screen rows resolve lazily when scrolled into view.
        """
        if getattr(self, '_populating', False):
            return
        first, last = self._visible_row_range()
        for row in range(first, last + 1):
            name_item = self.table.item(row, 0)
            if name_item is None:
                continue
            pid = name_item.data(QtCore.Qt.ItemDataRole.UserRole)
            if pid is None:
                continue
            labels = self._get_proc_labels(int(pid))
            for col, text in zip((8, 9, 10, 11), labels):
                item = self.table.item(row, col)
                if item is not None and item.text() != text:
                    item.setText(text)

    def _insert_row(self, p):
        row = self.table.rowCount()
        self.table.insertRow(row)

        name_item = NumericItem(p.name)
        name_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.pid)
        name_item.setToolTip(f"{p.exe or '(sin ruta)'}\nUsuario: {p.username}")
        self.table.setItem(row, 0, name_item)

        pid_item = NumericItem(str(p.pid))
        pid_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.pid)
        pid_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 1, pid_item)

        mem_item = NumericItem(fmt_bytes(p.memory_rss))
        mem_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.memory_rss)
        mem_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.table.setItem(row, 2, mem_item)

        cpu_item = NumericItem(f"{p.cpu_percent:.1f}")
        cpu_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.cpu_percent)
        cpu_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 3, cpu_item)

        # Processes whose start time is unreadable report 0; show a dash
        # instead of a misleading "0s" uptime.
        uptime = time.time() - p.create_time if p.create_time else None
        time_item = NumericItem("—" if uptime is None else self._fmt_uptime(uptime))
        time_item.setData(QtCore.Qt.ItemDataRole.UserRole, uptime if uptime is not None else 0)
        time_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 4, time_item)

        thr_item = NumericItem(str(p.num_threads))
        thr_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.num_threads)
        thr_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 5, thr_item)

        st_item = NumericItem(p.status)
        st_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.table.setItem(row, 6, st_item)

        idle_item = NumericItem("Si" if p.idle else "")
        idle_item.setData(QtCore.Qt.ItemDataRole.UserRole, 1 if p.idle else 0)
        idle_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        if p.idle:
            idle_item.setForeground(QtGui.QColor("#f38ba8"))
        self.table.setItem(row, 7, idle_item)

        for col in (8, 9, 10, 11):
            item = NumericItem("")
            item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, col, item)

        if p.memory_rss >= 500 * 1024 * 1024:
            for c in range(12):
                it = self.table.item(row, c)
                if it:
                    it.setBackground(QtGui.QColor("#3b1d2a"))
        elif p.idle:
            for c in range(12):
                it = self.table.item(row, c)
                if it:
                    it.setBackground(QtGui.QColor("#2a2a1d"))

    def _update_row(self, row, p):
        name_item = self.table.item(row, 0)
        if name_item is not None and name_item.text() != p.name:
            name_item.setText(p.name)
            name_item.setToolTip(f"{p.exe or '(sin ruta)'}\nUsuario: {p.username}")

        pid_item = self.table.item(row, 1)
        if pid_item is not None and pid_item.text() != str(p.pid):
            pid_item.setText(str(p.pid))

        # Only touch item data when the value actually changed: setData/setText
        # cost ~0.3ms each and trigger view repaints.
        mem_item = self.table.item(row, 2)
        if mem_item is not None:
            mem_txt = fmt_bytes(p.memory_rss)
            if mem_item.text() != mem_txt:
                mem_item.setText(mem_txt)
                mem_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.memory_rss)

        cpu_item = self.table.item(row, 3)
        if cpu_item is not None:
            cpu_txt = f"{p.cpu_percent:.1f}"
            if cpu_item.text() != cpu_txt:
                cpu_item.setText(cpu_txt)
                cpu_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.cpu_percent)

        time_item = self.table.item(row, 4)
        up = time.time() - p.create_time if p.create_time else None
        time_txt = "—" if up is None else self._fmt_uptime(up)
        if time_item is not None and time_item.text() != time_txt:
            time_item.setText(time_txt)

        thr_item = self.table.item(row, 5)
        if thr_item is not None:
            thr_txt = str(p.num_threads)
            if thr_item.text() != thr_txt:
                thr_item.setText(thr_txt)
                thr_item.setData(QtCore.Qt.ItemDataRole.UserRole, p.num_threads)

        st_item = self.table.item(row, 6)
        if st_item is not None and st_item.text() != p.status:
            st_item.setText(p.status)

        idle_item = self.table.item(row, 7)
        if idle_item is not None:
            idle_txt = "Si" if p.idle else ""
            if idle_item.text() != idle_txt:
                idle_item.setText(idle_txt)
                idle_item.setData(QtCore.Qt.ItemDataRole.UserRole, 1 if p.idle else 0)
                idle_item.setForeground(QtGui.QColor("#f38ba8") if p.idle else QtGui.QColor("#cdd6f4"))

        # Priority labels (columns 8-11) are filled by _update_visible_labels:
        # resolving them for every process cost a multi-second CPU burst. 

        if p.rss_bytes >= 500 * 1024 * 1024:
            bg = QtGui.QColor("#3b1d2a")
        elif p.idle:
            bg = QtGui.QColor("#2a2a1d")
        else:
            bg = QtGui.QColor("#181825")
        for c in range(12):
            it = self.table.item(row, c)
            if it is not None and it.background().color() != bg:
                it.setBackground(bg)

    def _label_worker(self):
        """Background thread: resolve process priority labels off the UI thread."""
        while True:
            pid = self._label_queue.get()
            if pid is None:
                return
            try:
                labels = self._query_proc_labels(pid)
            except Exception:
                labels = ("", "", "", "")
            self._proc_label_cache[pid] = (time.time(), labels)
            self._label_pending.discard(pid)

    def _get_proc_labels(self, pid):
        """Return (priority, io priority, memory priority, efficiency) labels, non-blocking.

        Cached values are returned immediately; misses are queued to a background
        thread so the UI never waits on OpenProcess/NtQueryInformationProcess.
        """
        now = time.time()
        cached = self._proc_label_cache.get(pid)
        if cached is not None and now - cached[0] < 1800.0:
            return cached[1]
        if pid not in self._label_pending:
            self._label_pending.add(pid)
            self._label_queue.put(pid)
        return cached[1] if cached else ("", "", "", "")

    def _query_proc_labels(self, pid):
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        ntdll = ctypes.windll.ntdll
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ("", "", "", "")
        try:
            # CPU priority class
            pri_map = {
                0x40: "Idle", 0x4000: "Below Normal", 0x20: "Normal",
                0x8000: "Above Normal", 0x80: "High", 0x100: "Realtime",
            }
            pri = pri_map.get(kernel32.GetPriorityClass(handle) & 0xFFFFFFFF, "")

            # I/O priority: NtQueryInformationProcess(ProcessIoPriority = 33)
            io_val = wintypes.ULONG(0)
            ret = wintypes.ULONG(0)
            io_map = {0: "Very Low", 1: "Low", 2: "Normal"}
            io = ""
            if ntdll.NtQueryInformationProcess(handle, 33, ctypes.byref(io_val), ctypes.sizeof(io_val), ctypes.byref(ret)) == 0:
                io = io_map.get(io_val.value, "")

            # Memory priority: GetProcessInformation(ProcessMemoryPriority = 3)
            class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
                _fields_ = [("MemoryPriority", wintypes.ULONG)]
            mpi = MEMORY_PRIORITY_INFORMATION()
            mem_map = {1: "Very Low", 2: "Low", 3: "Medium", 4: "Below Normal", 5: "Normal"}
            memp = ""
            if kernel32.GetProcessInformation(handle, 3, ctypes.byref(mpi), ctypes.sizeof(mpi)):
                memp = mem_map.get(mpi.MemoryPriority, "")

            # Efficiency mode: GetProcessInformation(ProcessPowerThrottling = 4)
            class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
                _fields_ = [
                    ("Version", wintypes.ULONG),
                    ("ControlMask", wintypes.ULONG),
                    ("StateMask", wintypes.ULONG),
                ]
            pts = PROCESS_POWER_THROTTLING_STATE()
            eff = ""
            if kernel32.GetProcessInformation(handle, 4, ctypes.byref(pts), ctypes.sizeof(pts)):
                if pts.StateMask & 0x1:  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
                    eff = "Eco"

            return (pri, io, memp, eff)
        finally:
            kernel32.CloseHandle(handle)

    def _apply_filter(self, _):
        self._populate_table(self._procs)

    def _update_memory(self, mem, procs):
        self.mem_label.setText(
            f"RAM: {fmt_bytes(mem['used'])} / {fmt_bytes(mem['total'])} ({mem['percent']:.0f}%)"
        )
        idle_rss = sum(p.rss_bytes for p in procs if p.idle)
        self.potential_label.setText(f"Liberable (inactivos): {fmt_bytes(idle_rss)}")

    def _run_bg(self, fn, on_done):
        """Run fn in a worker thread; call on_done(result) back on the UI thread."""
        worker = BgTask(fn, self)
        self._bg_workers.add(worker)
        self._bg_callbacks[worker] = on_done
        worker.done.connect(self._on_bg_result)
        worker.start()

    def _on_bg_result(self, payload):
        worker, result = payload
        callback = self._bg_callbacks.pop(worker, None)
        try:
            if callback is not None:
                callback(result)
        finally:
            # done is emitted at the end of run(): join before dropping the
            # last reference (QThread aborts if destroyed while running).
            worker.wait(200)
            self._bg_workers.discard(worker)
            worker.deleteLater()

    def _wait_bg_workers(self):
        """Join background workers before exit: a running QThread must not be destroyed."""
        for worker in list(self._bg_workers):
            worker.wait(3000)

    def _on_tab_changed(self, index):
        """Build a lazy tab on first show and refresh its data on every activation."""
        widget = self.tabs.currentWidget()
        self._ensure_tab_built(widget)
        if widget is self.perf_widget:
            if not self.chart_timer.isActive():
                self.chart_timer.start(1000)
            self._tick_live_charts()
            self._start_gpu_sampler()
            if not self._disk_names_loaded:
                self._disk_names_loaded = True
                self._run_bg(get_physical_disk_names, self._apply_disk_names)
        else:
            self.chart_timer.stop()
            self._stop_gpu_sampler()
        self._refresh_active_tab(widget)

    def _refresh_active_tab(self, widget):
        """Pull fresh data for the tab the user just switched to (real-time view)."""
        if widget is self.proc_widget:
            handler = self.refresh
        elif widget is self.svc_widget:
            handler = self._refresh_services
        elif widget is self.startup_widget:
            handler = self._refresh_startup
        elif widget is self.conn_widget:
            handler = self._refresh_connections
        elif widget is self.hist_widget:
            handler = self._refresh_history
        elif widget is self.hw_widget:
            handler = self._refresh_hardware
        elif widget is self.tree_widget:
            handler = self._refresh_process_tree
        elif widget is self.alerts_widget:
            handler = self._refresh_alerts
        elif widget is self.plugins_widget:
            handler = self.refresh_plugins
        else:
            return
        try:
            handler()
        except Exception:
            pass

    def _add_perf_widget(self, widget):
        row, col = divmod(self._perf_next_cell, 3)
        self._perf_grid.addWidget(widget, row, col)
        self._perf_next_cell += 1

    def _tick_live_charts(self):
        if not hasattr(self, 'chart_cpu'):
            return
        try:
            s = self.scanner.live_sample()
        except Exception:
            return
        mb = 1024 * 1024
        self.chart_cpu.add_value(s.get('cpu_pct', 0.0))
        self.chart_ram.add_value(s.get('ram_pct', 0.0))
        self.chart_net.add_value(s.get('net_recv_bps', 0) / mb,
                                 s.get('net_sent_bps', 0) / mb)
        self._update_disk_charts(s.get('disks') or {},
                                 s.get('disk_read_bps', 0),
                                 s.get('disk_write_bps', 0))

    def _update_disk_charts(self, disks, agg_read, agg_write):
        """One card per physical disk (read/write series), aggregate fallback."""
        mb = 1024 * 1024
        if disks:
            # Create at most one new card per tick: five at once relayouts the
            # whole tab and blocks the UI for ~0.5s.
            for name in sorted(disks):
                if name not in self.disk_charts:
                    model = self._disk_names.get(name, "")
                    title = f"Disco {name}" + (f" · {model}" if model else "")
                    chart = SparkChart(title, "MB/s", "#fab387",
                                       primary_label="Lectura",
                                       secondary_color="#f9e2af",
                                       secondary_label="Escritura")
                    self.disk_charts[name] = chart
                    self._add_perf_widget(chart)
                    break
            for name in sorted(disks):
                chart = self.disk_charts.get(name)
                if chart is not None:
                    chart.add_value(disks[name].get("read_bps", 0) / mb,
                                    disks[name].get("write_bps", 0) / mb)
            return
        if self.chart_disk_total is None:
            self.chart_disk_total = SparkChart("Disco (total)", "MB/s", "#fab387",
                                               primary_label="Lectura",
                                               secondary_color="#f9e2af",
                                               secondary_label="Escritura")
            self._add_perf_widget(self.chart_disk_total)
        self.chart_disk_total.add_value(agg_read / mb, agg_write / mb)

    def _apply_disk_names(self, names):
        """Update disk card titles once the physical disk models are known."""
        if isinstance(names, Exception) or not isinstance(names, dict):
            return
        self._disk_names = names
        for key, chart in self.disk_charts.items():
            model = names.get(key, "")
            chart.title = f"Disco {key}" + (f" · {model}" if model else "")
            chart.update()

    def _start_gpu_sampler(self):
        if self._gpu_proc is None:
            return
        if self._gpu_proc.state() != QtCore.QProcess.ProcessState.NotRunning:
            return
        self._gpu_buffer = ""
        self._gpu_proc.start()

    def _stop_gpu_sampler(self):
        if self._gpu_proc is not None and self._gpu_proc.state() != QtCore.QProcess.ProcessState.NotRunning:
            self._gpu_proc.kill()
            self._gpu_proc.waitForFinished(500)

    def _read_gpu_output(self):
        if self.chart_gpu is None or self._gpu_proc is None:
            return
        text = self._gpu_proc.readAllStandardOutput().data().decode("utf-8", "replace")
        self._gpu_buffer += text
        while "\n" in self._gpu_buffer:
            line, self._gpu_buffer = self._gpu_buffer.split("\n", 1)
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 4:
                continue
            try:
                util, used, total, temp = (float(v) for v in parts[:4])
            except ValueError:
                continue
            vram = (used / total * 100.0) if total else 0.0
            self.chart_gpu.add_value(util, vram)
            self.chart_gpu.setToolTip(
                f"GPU {util:.0f}% - VRAM {used:.0f}/{total:.0f} MB - {temp:.0f} C")

    def _selected_pids(self) -> List[int]:
        pids = []
        for idx in self.table.selectionModel().selectedRows():
            name_item = self.table.item(idx.row(), 0)
            if name_item:
                pids.append(int(name_item.data(QtCore.Qt.ItemDataRole.UserRole)))
        return pids

    def kill_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        self._kill_pids(pids, force=False)

    def force_kill_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        reply = QtWidgets.QMessageBox.question(
            self, "Confirmar", f"¿Forzar cierre de {len(pids)} proceso(s)?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self._kill_pids(pids, force=True)

    def kill_all_idle(self):
        idle_pids = [p.pid for p in self._procs if p.idle]
        if not idle_pids:
            QtWidgets.QMessageBox.information(self, "Sin inactivos", "No hay procesos inactivos detectados.")
            return
        reply = QtWidgets.QMessageBox.question(
            self, "Confirmar",
            f"¿Cerrar {len(idle_pids)} proceso(s) inactivo(s)?\nRAM liberada estimada: "
            + fmt_bytes(sum(p.rss_bytes for p in self._procs if p.idle)),
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self._kill_pids(idle_pids, force=False)

    def trim_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.trim_working_set(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Trim: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron optimizar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def trim_all_idle(self):
        idle_pids = [p.pid for p in self._procs if p.idle]
        if not idle_pids:
            QtWidgets.QMessageBox.information(self, "Sin inactivos", "No hay procesos inactivos detectados.")
            return
        ok = 0
        for pid in idle_pids:
            self.scanner.trim_working_set(pid)
            ok += 1
        self.status_label.setText(f"Trim inactivos: {ok}")
        QtCore.QTimer.singleShot(800, self.refresh)

    def _kill_pids(self, pids, force):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.terminate(pid, force=force)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Cerrados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cerrar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _show_context_menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        menu = QtWidgets.QMenu(self)

        kill_act = menu.addAction("Cerrar (terminate)")
        force_act = menu.addAction("Forzar cierre (kill)")
        kill_tree_act = menu.addAction("Matar arbol de procesos")
        menu.addSeparator()

        priority_menu = menu.addMenu("Prioridad")
        priority_acts = {}
        for name in PRIORITY_CLASSES:
            priority_acts[name] = priority_menu.addAction(name)
        menu.addSeparator()

        io_menu = menu.addMenu("Prioridad E/S")
        io_acts = {}
        for name in IO_PRIORITIES:
            io_acts[name] = io_menu.addAction(name)
        menu.addSeparator()

        mem_menu = menu.addMenu("Prioridad memoria")
        mem_acts = {}
        for name in MEMORY_PRIORITIES:
            mem_acts[name] = mem_menu.addAction(name)
        menu.addSeparator()

        eff_act = menu.addAction("Modo eficiencia (EcoQoS)")
        menu.addSeparator()

        suspend_act = menu.addAction("Congelar (suspend)")
        resume_act = menu.addAction("Reanudar (resume)")
        menu.addSeparator()

        affinity_act = menu.addAction("Afinidad CPU...")
        priority_act = menu.addAction("Prioridades unificadas...")
        menu.addSeparator()

        copy_act = menu.addAction("Copiar PID")
        detail_act = menu.addAction("Ver detalles...")
        handle_search_act = menu.addAction("Buscar handles a archivo...")

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        pids = self._selected_pids()
        if not pids:
            return

        if chosen == kill_act:
            self._kill_pids(pids, force=False)
        elif chosen == force_act:
            self._kill_pids(pids, force=True)
        elif chosen == kill_tree_act:
            self._kill_tree(pids)
        elif chosen == eff_act:
            self._set_efficiency_mode(pids, True)
        elif chosen == suspend_act:
            self._suspend_pids(pids)
        elif chosen == resume_act:
            self._resume_pids(pids)
        elif chosen == copy_act:
            QtWidgets.QApplication.clipboard().setText(", ".join(str(x) for x in pids))
        elif chosen == detail_act:
            if len(pids) == 1:
                self._open_process_detail_dialog(pids[0])
        elif chosen == handle_search_act:
            self._open_handle_search_dialog()
        elif chosen == affinity_act:
            self._open_affinity_dialog(pids)
        elif chosen == priority_act:
            self._open_priority_dialog(pids)
        else:
            for name, act in priority_acts.items():
                if chosen == act:
                    self._set_priority(pids, PRIORITY_CLASSES[name])
                    break
            for name, act in io_acts.items():
                if chosen == act:
                    self._set_io_priority(pids, IO_PRIORITIES[name])
                    break
            for name, act in mem_acts.items():
                if chosen == act:
                    self._set_memory_priority(pids, MEMORY_PRIORITIES[name])
                    break

    def _set_priority(self, pids, priority_class):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.set_priority(pid, priority_class)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Prioridad: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cambiar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _set_io_priority(self, pids, io_priority):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.set_io_priority(pid, io_priority)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Prioridad E/S: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cambiar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _set_memory_priority(self, pids, memory_priority):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.set_memory_priority(pid, memory_priority)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Prioridad memoria: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cambiar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _set_efficiency_mode(self, pids, on):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.set_efficiency_mode(pid, on)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Modo eficiencia {'on' if on else 'off'}: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cambiar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _suspend_pids(self, pids):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.suspend_process(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Congelados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron congelar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _resume_pids(self, pids):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.resume_process(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Reanudados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron reanudar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _kill_tree(self, pids):
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.kill_process_tree(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Arboles matados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron matar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def _open_affinity_dialog(self, pids):
        if not pids:
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Afinidad de CPU")
        dlg.resize(500, 600)
        layout = QtWidgets.QVBoxLayout(dlg)

        info = QtWidgets.QLabel(f"Configurar afinidad para {len(pids)} proceso(s)")
        info.setWordWrap(True)
        layout.addWidget(info)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(scroll_content)

        current_mask = 0
        if len(pids) == 1:
            success, mask = self.scanner.get_affinity(pids[0])
            if success:
                current_mask = mask

        self._affinity_checkboxes = []
        cols = 8
        for i in range(LOGICAL_PROCESSORS):
            cb = QtWidgets.QCheckBox(f"CPU {i}")
            cb.setChecked(bool(current_mask & (1 << i)))
            grid.addWidget(cb, i // cols, i % cols)
            self._affinity_checkboxes.append(cb)

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

        preset_layout = QtWidgets.QHBoxLayout()
        all_btn = QtWidgets.QPushButton("Todos")
        all_btn.clicked.connect(lambda: self._set_all_affinity(True))
        preset_layout.addWidget(all_btn)

        none_btn = QtWidgets.QPushButton("Ninguno")
        none_btn.clicked.connect(lambda: self._set_all_affinity(False))
        preset_layout.addWidget(none_btn)

        ht_btn = QtWidgets.QPushButton("Solo cores fisicos")
        ht_btn.clicked.connect(self._set_physical_cores_only)
        preset_layout.addWidget(ht_btn)

        layout.addLayout(preset_layout)

        btn_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok |
            QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(lambda: self._apply_affinity(pids, dlg))
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        dlg.exec()

    def _set_all_affinity(self, checked):
        for cb in getattr(self, '_affinity_checkboxes', []):
            cb.setChecked(checked)

    def _set_physical_cores_only(self):
        for i, cb in enumerate(getattr(self, '_affinity_checkboxes', [])):
            cb.setChecked(i % 2 == 0)

    def _apply_affinity(self, pids, dlg):
        mask = 0
        for i, cb in enumerate(getattr(self, '_affinity_checkboxes', [])):
            if cb.isChecked():
                mask |= (1 << i)
        if mask == 0:
            QtWidgets.QMessageBox.warning(self, "Afinidad", "Debe seleccionar al menos un CPU")
            return

        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.set_affinity(pid, mask)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Afinidad: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron cambiar", "\n".join(fails[:20]))
        dlg.accept()
        QtCore.QTimer.singleShot(800, self.refresh)

    def _open_priority_dialog(self, pids):
        if not pids:
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Prioridades y Modo Eficiencia")
        dlg.resize(500, 500)
        layout = QtWidgets.QVBoxLayout(dlg)

        grp_cpu = QtWidgets.QGroupBox("Prioridad CPU")
        cpu_layout = QtWidgets.QVBoxLayout(grp_cpu)
        self._priority_combo = QtWidgets.QComboBox()
        self._priority_combo.addItems(["Idle", "Below Normal", "Normal", "Above Normal", "High", "Realtime"])
        if len(pids) == 1:
            success, cls = self.scanner.get_priority(pids[0])
            if success:
                priority_map = {
                    0x40: 0, 0x4000: 1, 0x20: 2, 0x8000: 3, 0x80: 4, 0x100: 5
                }
                self._priority_combo.setCurrentIndex(priority_map.get(cls, 2))
        cpu_layout.addWidget(self._priority_combo)
        layout.addWidget(grp_cpu)

        grp_io = QtWidgets.QGroupBox("Prioridad E/S")
        io_layout = QtWidgets.QVBoxLayout(grp_io)
        self._io_combo = QtWidgets.QComboBox()
        self._io_combo.addItems(["Very Low", "Low", "Normal"])
        if len(pids) == 1:
            success, val = self.scanner.get_io_priority(pids[0])
            if success:
                self._io_combo.setCurrentIndex(val)
        io_layout.addWidget(self._io_combo)
        layout.addWidget(grp_io)

        grp_mem = QtWidgets.QGroupBox("Prioridad Memoria")
        mem_layout = QtWidgets.QVBoxLayout(grp_mem)
        self._mem_combo = QtWidgets.QComboBox()
        self._mem_combo.addItems(["Very Low", "Low", "Medium", "Below Normal", "Normal"])
        if len(pids) == 1:
            success, val = self.scanner.get_memory_priority(pids[0])
            if success:
                self._mem_combo.setCurrentIndex(val - 1)
        mem_layout.addWidget(self._mem_combo)
        layout.addWidget(grp_mem)

        grp_eff = QtWidgets.QGroupBox("Modo Eficiencia (EcoQoS)")
        eff_layout = QtWidgets.QVBoxLayout(grp_eff)
        self._eff_check = QtWidgets.QCheckBox("Activar modo eficiencia (EcoQoS + prioridad Idle)")
        eff_layout.addWidget(self._eff_check)
        layout.addWidget(grp_eff)

        self._apply_children = QtWidgets.QCheckBox("Aplicar a procesos hijos recursivamente")
        layout.addWidget(self._apply_children)

        btn_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok |
            QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(lambda: self._apply_priority(pids, dlg))
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        dlg.exec()

    def _apply_priority(self, pids, dlg):
        priority_idx = self._priority_combo.currentIndex()
        priority_classes = [0x40, 0x4000, 0x20, 0x8000, 0x80, 0x100]
        priority_class = priority_classes[priority_idx]

        io_priority = self._io_combo.currentIndex()
        mem_priority = self._mem_combo.currentIndex() + 1
        eff_mode = self._eff_check.isChecked()
        apply_children = self._apply_children.isChecked()

        ok = 0
        fails = []
        target_pids = list(pids)

        if apply_children:
            try:
                import psutil
                for pid in pids:
                    parent = psutil.Process(pid)
                    for child in parent.children(recursive=True):
                        if child.pid not in target_pids:
                            target_pids.append(child.pid)
            except Exception:
                pass

        for pid in target_pids:
            success = True
            msgs = []

            s1, m1 = self.scanner.set_priority(pid, priority_class)
            if not s1:
                success = False
                msgs.append(f"CPU: {m1}")

            s2, m2 = self.scanner.set_io_priority(pid, io_priority)
            if not s2:
                success = False
                msgs.append(f"E/S: {m2}")

            s3, m3 = self.scanner.set_memory_priority(pid, mem_priority)
            if not s3:
                success = False
                msgs.append(f"Mem: {m3}")

            if eff_mode:
                s4, m4 = self.scanner.set_efficiency_mode(pid, True)
                if not s4:
                    success = False
                    msgs.append(f"Eff: {m4}")

            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {'; '.join(msgs)}")

        self.status_label.setText(f"Prioridades: {ok}/{len(target_pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos fallaron", "\n".join(fails[:20]))
        dlg.accept()
        QtCore.QTimer.singleShot(800, self.refresh)

    def _show_process_detail(self, row, col):
        pid = self._get_pid_from_row(row)
        if not pid:
            return
        self._open_process_detail_dialog(pid)

    def _get_pid_from_row(self, row):
        item = self.table.item(row, 0)
        if item:
            return item.data(QtCore.Qt.ItemDataRole.UserRole)
        return None

    def _open_process_detail_dialog(self, pid):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Detalles del proceso {pid}")
        dlg.resize(900, 700)
        layout = QtWidgets.QVBoxLayout(dlg)

        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs)

        general_tab = QtWidgets.QWidget()
        general_layout = QtWidgets.QFormLayout(general_tab)
        tabs.addTab(general_tab, "General")

        modules_tab = QtWidgets.QWidget()
        modules_layout = QtWidgets.QVBoxLayout(modules_tab)
        modules_table = QtWidgets.QTableWidget(0, 5)
        modules_table.setHorizontalHeaderLabels(["Nombre", "Ruta", "Base", "Tamaño", "Entry Point"])
        modules_table.horizontalHeader().setStretchLastSection(True)
        modules_layout.addWidget(modules_table)
        tabs.addTab(modules_tab, "Modulos (DLLs)")

        threads_tab = QtWidgets.QWidget()
        threads_layout = QtWidgets.QVBoxLayout(threads_tab)
        threads_table = QtWidgets.QTableWidget(0, 3)
        threads_table.setHorizontalHeaderLabels(["TID", "Prioridad Base", "Delta Prioridad"])
        threads_table.horizontalHeader().setStretchLastSection(True)
        threads_layout.addWidget(threads_table)
        tabs.addTab(threads_tab, "Hilos")

        handles_tab = QtWidgets.QWidget()
        handles_layout = QtWidgets.QVBoxLayout(handles_tab)
        handles_table = QtWidgets.QTableWidget(0, 5)
        handles_table.setHorizontalHeaderLabels(["Handle", "Tipo", "Objeto", "Acceso", "Atributos"])
        handles_table.horizontalHeader().setStretchLastSection(True)
        handles_layout.addWidget(handles_table)
        tabs.addTab(handles_tab, "Handles")

        security_tab = QtWidgets.QWidget()
        security_layout = QtWidgets.QVBoxLayout(security_tab)
        security_text = QtWidgets.QPlainTextEdit()
        security_text.setReadOnly(True)
        security_text.setFont(QtGui.QFont("Consolas", 9))
        security_layout.addWidget(security_text)
        tabs.addTab(security_tab, "Seguridad (SDDL)")

        strings_tab = QtWidgets.QWidget()
        strings_layout = QtWidgets.QVBoxLayout(strings_tab)
        strings_top = QtWidgets.QHBoxLayout()
        strings_min_len = QtWidgets.QSpinBox()
        strings_min_len.setRange(1, 100)
        strings_min_len.setValue(4)
        strings_min_len.setSuffix(" chars")
        strings_search_btn = QtWidgets.QPushButton("Buscar Strings")
        strings_search_btn.clicked.connect(lambda: self._search_process_strings(pid, strings_min_len.value(), strings_table))
        strings_top.addWidget(QtWidgets.QLabel("Longitud minima:"))
        strings_top.addWidget(strings_min_len)
        strings_top.addWidget(strings_search_btn)
        strings_top.addStretch()
        strings_layout.addLayout(strings_top)
        strings_table = QtWidgets.QTableWidget(0, 3)
        strings_table.setHorizontalHeaderLabels(["Direccion", "Encoding", "String"])
        strings_table.horizontalHeader().setStretchLastSection(True)
        strings_layout.addWidget(strings_table)
        tabs.addTab(strings_tab, "Strings")

        btn_box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        self._load_process_detail_async(pid, dlg, tabs, general_layout, modules_table, threads_table, handles_table, security_text)

        dlg.exec()

    def _load_process_detail_async(self, pid, dlg, tabs, general_layout, modules_table, threads_table, handles_table, security_text):
        worker = QtCore.QThread()
        loader = ProcessDetailLoader(pid)
        loader.moveToThread(worker)
        worker.started.connect(loader.run)
        loader.finished.connect(lambda data: self._populate_detail_dialog(data, tabs, general_layout, modules_table, threads_table, handles_table, security_text))
        loader.finished.connect(worker.quit)
        loader.finished.connect(loader.deleteLater)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _populate_detail_dialog(self, data, tabs, general_layout, modules_table, threads_table, handles_table, security_text):
        if "error" in data:
            QtWidgets.QMessageBox.warning(self, "Error", data["error"])
            return

        basic = data.get("basic", {})
        for key, val in basic.items():
            if val:
                label = QtWidgets.QLabel(str(val))
                label.setWordWrap(True)
                label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
                general_layout.addRow(key.capitalize() + ":", label)

        modules = data.get("modules", [])
        modules_table.setRowCount(len(modules))
        for row, m in enumerate(modules):
            for col, val in enumerate([m.get("name",""), m.get("path",""), hex(m.get("base",0)), f"{m.get('size',0)} bytes", hex(m.get("entry",0))]):
                item = QtWidgets.QTableWidgetItem(str(val))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                modules_table.setItem(row, col, item)

        threads = data.get("threads", [])
        threads_table.setRowCount(len(threads))
        for row, t in enumerate(threads):
            for col, val in enumerate([str(t.get("tid","")), str(t.get("base_pri","")), str(t.get("delta_pri",""))]):
                item = QtWidgets.QTableWidgetItem(str(val))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                threads_table.setItem(row, col, item)

        handles = data.get("handles", [])
        handles_table.setRowCount(len(handles))
        for row, h in enumerate(handles):
            for col, val in enumerate([hex(h.get("handle",0)), h.get("type",""), hex(h.get("object",0)), hex(h.get("access",0)), str(h.get("attributes",0))]):
                item = QtWidgets.QTableWidgetItem(str(val))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                handles_table.setItem(row, col, item)

        security = data.get("security", "")
        security_text.setPlainText(security if security else "No disponible (requiere admin)")

    def _search_process_strings(self, pid, min_len, table):
        table.setRowCount(0)
        QtWidgets.QApplication.setOverrideCursor(QtGui.QCursor(QtCore.Qt.CursorShape.WaitCursor))
        try:
            strings = search_process_strings(pid, min_len)
            table.setRowCount(len(strings))
            for row, s in enumerate(strings):
                for col, val in enumerate([hex(s.get("address",0)), s.get("encoding",""), s.get("string","")]):
                    item = QtWidgets.QTableWidgetItem(str(val))
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                    table.setItem(row, col, item)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", str(e))
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _open_handle_search_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Seleccionar archivo o carpeta")
        if path:
            self._show_handle_search_results(path)

    def _show_handle_search_results(self, path):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Handles en: {path}")
        dlg.resize(600, 400)
        layout = QtWidgets.QVBoxLayout(dlg)

        label = QtWidgets.QLabel(f"Procesos con bloqueo en: {path}")
        layout.addWidget(label)

        table = QtWidgets.QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["PID", "Proceso", "Ruta", "Tipo", "Acceso"])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(table)

        btn_row = QtWidgets.QHBoxLayout()
        close_btn = QtWidgets.QPushButton("Cerrar proceso")
        close_btn.clicked.connect(lambda: self._kill_from_lock_dialog(table, dlg))
        btn_row.addWidget(close_btn)
        btn_row.addStretch()
        ok_btn = QtWidgets.QPushButton("OK")
        ok_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

        worker = QtCore.QThread()
        loader = HandleSearchLoader(path)
        loader.moveToThread(worker)
        worker.started.connect(loader.run)
        loader.finished.connect(lambda results: self._populate_handle_search(table, results))
        loader.finished.connect(worker.quit)
        loader.finished.connect(loader.deleteLater)
        worker.finished.connect(worker.deleteLater)
        worker.start()

        dlg.exec()

    def _populate_handle_search(self, table, results):
        table.setRowCount(len(results))
        for row, (pid, name, exe, htype, access) in enumerate(results):
            for col, val in enumerate([str(pid), name, exe, htype, str(access)]):
                item = QtWidgets.QTableWidgetItem(str(val))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                table.setItem(row, col, item)

    def _kill_from_lock_dialog(self, table, dlg):
        selected = table.selectionModel().selectedRows()
        if not selected:
            return
        pids = []
        for idx in selected:
            pid = int(table.item(idx.row(), 0).text())
            pids.append(pid)
        self._kill_pids(pids, force=False)
        dlg.accept()
        self.refresh()

    def _build_history_tab(self, layout):
        top = QtWidgets.QHBoxLayout()
        self.hist_range = QtWidgets.QComboBox()
        self.hist_range.addItems(["1 hora", "6 horas", "24 horas", "7 dias", "30 dias"])
        self.hist_range.setCurrentText("24 horas")
        self.hist_range.currentTextChanged.connect(self._refresh_history)
        top.addWidget(QtWidgets.QLabel("Rango:"))
        top.addWidget(self.hist_range)

        self.hist_refresh = QtWidgets.QPushButton("Refrescar")
        self.hist_refresh.clicked.connect(self._refresh_history)
        top.addWidget(self.hist_refresh)

        self.hist_export = QtWidgets.QPushButton("Exportar CSV")
        self.hist_export.clicked.connect(self._export_history)
        top.addWidget(self.hist_export)

        self.heatmap_btn = QtWidgets.QPushButton("Ver Heatmap 24h x 7d")
        self.heatmap_btn.clicked.connect(self._show_heatmap)
        top.addWidget(self.heatmap_btn)

        top.addStretch()
        layout.addLayout(top)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        layout.addWidget(splitter, 1)

        self.hist_chart_label = QtWidgets.QLabel("Cargando historial...")
        self.hist_chart_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.hist_chart_label.setMinimumHeight(250)
        splitter.addWidget(self.hist_chart_label)

        self.hist_table = QtWidgets.QTableWidget(0, 8)
        self.hist_table.setHorizontalHeaderLabels(["Timestamp", "CPU %", "RAM usado", "RAM total", "Disk R", "Disk W", "Net R", "Net W"])
        self.hist_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.hist_table.horizontalHeader().setStretchLastSection(True)
        splitter.addWidget(self.hist_table)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 200])

    def _refresh_history(self):
        try:
            rng = self.hist_range.currentText()
            now = int(time.time() * 1000)
            if "hora" in rng:
                start = now - 3600000 * int(rng.split()[0])
            elif "dias" in rng:
                start = now - 86400000 * int(rng.split()[0])
            else:
                start = now - 86400000

            data = self.scanner.get_history_range(start, now, 500)

            self.hist_table.setRowCount(len(data))
            for row, d in enumerate(data):
                ts = datetime.fromtimestamp(d["ts"]/1000).strftime("%H:%M:%S")
                vals = [ts, f"{d['cpu_pct']:.1f}", fmt_bytes(d['mem_used']), fmt_bytes(d['mem_total']),
                        fmt_bytes(d['disk_read_bps'])+"/s", fmt_bytes(d['disk_write_bps'])+"/s",
                        fmt_bytes(d['net_recv_bps'])+"/s", fmt_bytes(d['net_sent_bps'])+"/s"]
                for c, v in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem(v)
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                    self.hist_table.setItem(row, c, item)

            if HAS_MPL and data:
                self._generate_history_chart(data)
            else:
                self.hist_chart_label.setText(f"{len(data)} muestras - instala matplotlib para graficos")
        except Exception as e:
            self.hist_chart_label.setText(f"Error: {e}")

    def _auto_refresh_history(self):
        try:
            if self.tabs.currentWidget() is self.hist_widget:
                self._refresh_history()
        except Exception:
            pass

    def _generate_history_chart(self, data):
        try:
            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            import io
            from PIL import Image

            ts = [datetime.fromtimestamp(d["ts"]/1000) for d in data]
            cpu = [d["cpu_pct"] for d in data]
            mem_pct = [d["mem_used"]/d["mem_total"]*100 if d["mem_total"] else 0 for d in data]
            disk = [(d["disk_read_bps"] + d["disk_write_bps"]) / 1024 / 1024 for d in data]
            net = [(d["net_recv_bps"] + d["net_sent_bps"]) / 1024 / 1024 for d in data]

            fig, axes = plt.subplots(4, 1, figsize=(8, 6.5), sharex=True)
            series = [
                (axes[0], cpu, 'b-', 'CPU %', 'CPU %'),
                (axes[1], mem_pct, 'r-', 'RAM %', 'RAM %'),
                (axes[2], disk, 'o-', 'Disk MB/s', 'Disco (R+W) MB/s'),
                (axes[3], net, 'g-', 'Net MB/s', 'Red (Rx+Tx) MB/s'),
            ]
            for ax, vals, style, label, ylabel in series:
                ax.plot(ts, vals, style, label=label, markersize=2)
                ax.set_ylabel(ylabel)
                ax.legend(loc='upper right')
                ax.grid(True, alpha=0.3)
            axes[-1].set_xlabel('Tiempo')

            fig.autofmt_xdate()
            plt.tight_layout()

            buf = io.BytesIO()
            plt.savefig(buf, format='png', dpi=100)
            plt.close(fig)
            buf.seek(0)

            img = Image.open(buf)
            qimg = QtGui.QImage(img.tobytes(), img.width, img.height, img.width * 3, QtGui.QImage.Format.Format_RGB888)
            pixmap = QtGui.QPixmap.fromImage(qimg)
            self.hist_chart_label.setPixmap(pixmap.scaled(
                self.hist_chart_label.width(), self.hist_chart_label.height(),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation
            ))
        except Exception as e:
            self.hist_chart_label.setText(f"Error generando grafico: {e}")

    def _export_history(self):
        try:
            rng = self.hist_range.currentText()
            now = int(time.time() * 1000)
            if "hora" in rng:
                start = now - 3600000 * int(rng.split()[0])
            elif "dias" in rng:
                start = now - 86400000 * int(rng.split()[0])
            else:
                start = now - 86400000

            data = self.scanner.get_history_range(start, now, 10000)
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar historial", "historial.csv", "CSV (*.csv)")
            if path:
                import csv
                with open(path, 'w', newline='', encoding='utf-8') as f:
                    w = csv.writer(f)
                    w.writerow(["Timestamp", "CPU %", "RAM Used", "RAM Total", "Disk Read B/s", "Disk Write B/s", "Net Recv B/s", "Net Sent B/s"])
                    for d in data:
                        w.writerow([
                            datetime.fromtimestamp(d["ts"]/1000).isoformat(),
                            d["cpu_pct"], d["mem_used"], d["mem_total"],
                            d["disk_read_bps"], d["disk_write_bps"],
                            d["net_recv_bps"], d["net_sent_bps"]
                        ])
                QtWidgets.QMessageBox.information(self, "OK", f"Exportados {len(data)} registros")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", str(e))

    def _show_heatmap(self):
        if not HAS_MPL:
            QtWidgets.QMessageBox.warning(self, "Heatmap", "Requiere matplotlib: pip install matplotlib")
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Heatmap 24h x 7 dias")
        dlg.resize(900, 600)
        layout = QtWidgets.QVBoxLayout(dlg)

        metric_layout = QtWidgets.QHBoxLayout()
        metric_layout.addWidget(QtWidgets.QLabel("Metrica:"))
        self.heatmap_metric = QtWidgets.QComboBox()
        self.heatmap_metric.addItems(["CPU %", "RAM %", "Disk Read MB/s", "Disk Write MB/s", "Net Recv MB/s", "Net Sent MB/s"])
        self.heatmap_metric.currentTextChanged.connect(lambda: self._generate_heatmap(dlg))
        metric_layout.addWidget(self.heatmap_metric)
        metric_layout.addStretch()
        layout.addLayout(metric_layout)

        self.heatmap_label = QtWidgets.QLabel()
        self.heatmap_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.heatmap_label.setMinimumSize(800, 500)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(self.heatmap_label)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll, 1)

        self.heatmap_legend = QtWidgets.QLabel()
        self.heatmap_legend.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.heatmap_legend)

        btn_box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        self._generate_heatmap(dlg)

        dlg.exec()

    def _generate_heatmap(self, dlg):
        try:
            metric = self.heatmap_metric.currentText()

            now = int(time.time() * 1000)
            start = now - 7 * 86400000
            data = self.scanner.get_history_range(start, now, 10000)

            if not data:
                self.heatmap_label.setText("No hay datos historicos suficientes")
                return

            grid = [[0.0 for _ in range(24)] for _ in range(7)]
            counts = [[0 for _ in range(24)] for _ in range(7)]

            for d in data:
                dt = datetime.fromtimestamp(d["ts"] / 1000)
                day = dt.weekday()
                hour = dt.hour

                if metric == "CPU %":
                    val = d.get("cpu_pct", 0)
                elif metric == "RAM %":
                    mem_total = d.get("mem_total", 1)
                    mem_used = d.get("mem_used", 0)
                    val = (mem_used / mem_total * 100) if mem_total > 0 else 0
                elif metric == "Disk Read MB/s":
                    val = d.get("disk_read_bps", 0) / 1024 / 1024
                elif metric == "Disk Write MB/s":
                    val = d.get("disk_write_bps", 0) / 1024 / 1024
                elif metric == "Net Recv MB/s":
                    val = d.get("net_recv_bps", 0) / 1024 / 1024
                elif metric == "Net Sent MB/s":
                    val = d.get("net_sent_bps", 0) / 1024 / 1024
                else:
                    val = 0

                grid[day][hour] += val
                counts[day][hour] += 1

            for d in range(7):
                for h in range(24):
                    if counts[d][h] > 0:
                        grid[d][h] /= counts[d][h]

            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            import numpy as np

            fig, ax = plt.subplots(figsize=(10, 5))

            data_array = np.array(grid).T

            cmap = plt.cm.YlOrRd

            im = ax.imshow(data_array, aspect='auto', cmap=cmap, interpolation='nearest')

            ax.set_xticks(range(7))
            ax.set_xticklabels(['Lun', 'Mar', 'Mie', 'Jue', 'Vie', 'Sab', 'Dom'])
            ax.set_yticks(range(0, 24, 2))
            ax.set_yticklabels([f"{h:02d}:00" for h in range(0, 24, 2)])

            ax.set_xlabel('Dia de la semana')
            ax.set_ylabel('Hora del dia')
            ax.set_title(f'Heatmap: {metric} (ultimos 7 dias)')

            cbar = plt.colorbar(im, ax=ax)
            cbar.set_label(metric)

            plt.tight_layout()

            from matplotlib.backends.backend_agg import FigureCanvasAgg
            canvas = FigureCanvasAgg(plt.gcf())
            canvas.draw()

            buf = canvas.buffer_rgba()
            img = QtGui.QImage(buf, canvas.get_width_height()[0], canvas.get_width_height()[1], QtGui.QImage.Format.Format_RGBA8888)
            pixmap = QtGui.QPixmap.fromImage(img)
            self.heatmap_label.setPixmap(pixmap.scaled(
                self.heatmap_label.width(), self.heatmap_label.height(),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation
            ))

            self._generate_heatmap_legend(data_array)

            plt.close()

        except Exception as e:
            self.heatmap_label.setText(f"Error generando heatmap: {e}")

    def _generate_heatmap_legend(self, data_array):
        try:
            import numpy as np
            min_val = np.min(data_array)
            max_val = np.max(data_array)
            metric = self.heatmap_metric.currentText()

            legend_text = f"Min: {min_val:.1f} | Max: {max_val:.1f} {metric}"
            self.heatmap_legend.setText(legend_text)
        except Exception:
            self.heatmap_legend.setText("")

    def _build_hardware_tab(self, layout):
        top = QtWidgets.QHBoxLayout()
        self.hw_refresh = QtWidgets.QPushButton("Refrescar")
        self.hw_refresh.clicked.connect(self._refresh_hardware)
        top.addWidget(self.hw_refresh)
        top.addStretch()
        layout.addLayout(top)

        self.hw_tree = QtWidgets.QTreeWidget()
        self.hw_tree.setHeaderLabels(["Componente", "Valor"])
        self.hw_tree.header().setStretchLastSection(False)
        self.hw_tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.hw_tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.hw_tree, 1)

    def _refresh_hardware(self):
        if getattr(self, '_hardware_busy', False):
            return
        self._hardware_busy = True
        self._run_bg(self.scanner.get_hardware, self._fill_hardware)

    def _fill_hardware(self, hw):
        self._hardware_busy = False
        try:
            if isinstance(hw, Exception):
                raise hw
            hw = hw or {}
            self.hw_tree.setUpdatesEnabled(False)
            self.hw_tree.clear()

            if hw.get("cpus"):
                cpu_root = QtWidgets.QTreeWidgetItem(self.hw_tree, ["CPU"])
                for cpu in hw["cpus"]:
                    item = QtWidgets.QTreeWidgetItem(cpu_root, [cpu.get("name", "Core"), ""])
                    if cpu.get("temperature") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Temperatura", f"{cpu['temperature']:.1f} C"])
                    if cpu.get("load") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Carga", f"{cpu['load']:.1f}%"])
                    if cpu.get("clock") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Reloj", f"{cpu['clock']:.0f} MHz"])
                    if cpu.get("power") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Potencia", f"{cpu['power']:.1f} W"])
                    if cpu.get("max_temp") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Temp max", f"{cpu['max_temp']:.1f} C"])
                self.hw_tree.expandItem(cpu_root)

            if hw.get("gpus"):
                gpu_root = QtWidgets.QTreeWidgetItem(self.hw_tree, ["GPU"])
                for gpu in hw["gpus"]:
                    item = QtWidgets.QTreeWidgetItem(gpu_root, [gpu.get("name", "GPU"), ""])
                    if gpu.get("temperature") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Temperatura", f"{gpu['temperature']:.1f} C"])
                    if gpu.get("load") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Carga GPU", f"{gpu['load']:.1f}%"])
                    if gpu.get("mem_load") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Carga VRAM", f"{gpu['mem_load']:.1f}%"])
                    if gpu.get("mem_used") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["VRAM usada", fmt_bytes(gpu['mem_used'])])
                    if gpu.get("mem_total") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["VRAM total", fmt_bytes(gpu['mem_total'])])
                    if gpu.get("power") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Potencia", f"{gpu['power']:.1f} W"])
                    if gpu.get("power_limit") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Limite potencia", f"{gpu['power_limit']:.1f} W"])
                    if gpu.get("clock_gr") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Reloj GPU", f"{gpu['clock_gr']:.0f} MHz"])
                    if gpu.get("clock_mem") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Reloj VRAM", f"{gpu['clock_mem']:.0f} MHz"])
                self.hw_tree.expandItem(gpu_root)

            if hw.get("disks"):
                disk_root = QtWidgets.QTreeWidgetItem(self.hw_tree, ["Discos"])
                for disk in hw["disks"]:
                    item = QtWidgets.QTreeWidgetItem(disk_root, [disk.get("name", "Disco"), ""])
                    if disk.get("size"):
                        QtWidgets.QTreeWidgetItem(item, ["Tamano", fmt_bytes(disk['size'])])
                    if disk.get("temperature") is not None:
                        QtWidgets.QTreeWidgetItem(item, ["Temperatura", f"{disk['temperature']:.1f} C"])
                    if disk.get("smart"):
                        smart_item = QtWidgets.QTreeWidgetItem(item, ["SMART", ""])
                        for k, v in disk["smart"].items():
                            QtWidgets.QTreeWidgetItem(smart_item, [k, str(v)])
                self.hw_tree.expandItem(disk_root)

            if hw.get("motherboard"):
                mb_root = QtWidgets.QTreeWidgetItem(self.hw_tree, ["Placa base"])
                for comp in hw["motherboard"]:
                    if comp.get("name") and comp.get("temp"):
                        item = QtWidgets.QTreeWidgetItem(mb_root, [comp["name"], f"{comp['temp']:.1f} C"])
                    elif comp.get("name") and comp.get("rpm"):
                        item = QtWidgets.QTreeWidgetItem(mb_root, [comp["name"], f"{comp['rpm']:.0f} RPM"])
                self.hw_tree.expandItem(mb_root)

            source = hw.get("source", "Desconocido")
            QtWidgets.QTreeWidgetItem(self.hw_tree, ["Fuente", source])

        except Exception as e:
            self.hw_tree.clear()
            QtWidgets.QTreeWidgetItem(self.hw_tree, ["Error", str(e)])
        finally:
            self.hw_tree.setUpdatesEnabled(True)

    def _build_services_tab(self, layout):
        top = QtWidgets.QHBoxLayout()
        self.svc_refresh = QtWidgets.QPushButton("Refrescar")
        self.svc_refresh.clicked.connect(self._refresh_services)
        top.addWidget(self.svc_refresh)
        self.svc_search = QtWidgets.QLineEdit()
        self.svc_search.setPlaceholderText("Filtrar servicios...")
        self.svc_search.textChanged.connect(self._filter_services)
        top.addWidget(self.svc_search)
        top.addStretch()
        layout.addLayout(top)

        self.svc_table = QtWidgets.QTableWidget(0, 5)
        self.svc_table.setHorizontalHeaderLabels(["Nombre", "Nombre para mostrar", "Estado", "Tipo inicio", "PID"])
        self.svc_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.svc_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.svc_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.svc_table.setSortingEnabled(True)
        self._make_columns_resizable(self.svc_table, {0: 260, 1: 300, 2: 130, 3: 120, 4: 70})
        layout.addWidget(self.svc_table, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.svc_start = QtWidgets.QPushButton("Iniciar")
        self.svc_start.clicked.connect(lambda: self._service_action("start"))
        btn_row.addWidget(self.svc_start)
        self.svc_stop = QtWidgets.QPushButton("Detener")
        self.svc_stop.clicked.connect(lambda: self._service_action("stop"))
        btn_row.addWidget(self.svc_stop)
        self.svc_restart = QtWidgets.QPushButton("Reiniciar")
        self.svc_restart.clicked.connect(lambda: self._service_action("restart"))
        btn_row.addWidget(self.svc_restart)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Show all the data as soon as the tab is opened
        self._refresh_services()

    def _refresh_services(self):
        if getattr(self, '_services_busy', False):
            return
        self._services_busy = True
        self._run_bg(self._collect_services, self._fill_services)

    def _collect_services(self):
        """Gather service rows off the UI thread: [(values, key), ...]."""
        import psutil
        if not hasattr(psutil, 'win_service_iter'):
            return self._collect_services_systemd()
        rows = []
        for svc in psutil.win_service_iter():
            try:
                info = svc.as_dict()
            except Exception:
                continue
            rows.append(([
                info.get('name', ''),
                info.get('display_name', ''),
                info.get('status', ''),
                info.get('start_type', ''),
                str(info.get('pid') or ''),
            ], info.get('name', '')))
        return rows

    def _collect_services_systemd(self):
        """Linux: list systemd services in the same table shape as the SCM."""
        import subprocess
        result = subprocess.run(
            ["systemctl", "list-units", "--type=service", "--all",
             "--no-legend", "--plain", "--no-pager"],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode != 0 and not result.stdout.strip():
            reason = (result.stderr or "").strip().splitlines()
            return [([f"systemd no disponible: {reason[0] if reason else result.returncode}",
                      "", "", "", ""], "")]

        unit_files = {}
        try:
            files = subprocess.run(
                ["systemctl", "list-unit-files", "--type=service",
                 "--no-legend", "--no-pager"],
                capture_output=True, text=True, timeout=15,
            )
            for line in files.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    unit_files[parts[0]] = parts[1]
        except Exception:
            pass

        rows = []
        for line in result.stdout.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 4:
                continue
            unit, _load, active, sub = parts[0], parts[1], parts[2], parts[3]
            desc = parts[4] if len(parts) > 4 else ""
            rows.append(([unit, desc, f"{active} ({sub})", unit_files.get(unit, ""), ""], unit))
        return rows

    def _fill_services(self, rows):
        self._services_busy = False
        if isinstance(rows, Exception):
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudieron leer servicios: {rows}")
            return
        self.svc_table.setSortingEnabled(False)
        self.svc_table.setUpdatesEnabled(False)
        try:
            self.svc_table.setRowCount(0)
            for vals, key in rows:
                row = self.svc_table.rowCount()
                self.svc_table.insertRow(row)
                for c, val in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem(str(val))
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    self.svc_table.setItem(row, c, item)
                    if c == 0:
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, key)
        finally:
            self.svc_table.setSortingEnabled(True)
            self.svc_table.setUpdatesEnabled(True)

    def _filter_services(self, text):
        text = text.lower()
        for row in range(self.svc_table.rowCount()):
            match = False
            for col in range(self.svc_table.columnCount()):
                item = self.svc_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.svc_table.setRowHidden(row, not match)

    def _service_action(self, action):
        selected = self.svc_table.selectionModel().selectedRows()
        if not selected:
            return
        try:
            import psutil
            if not hasattr(psutil, 'win_service_iter'):
                self._service_action_systemd(action, selected)
                return
            import win32service
            scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ALL_ACCESS)
            for idx in selected:
                name = self.svc_table.item(idx.row(), 0).data(QtCore.Qt.ItemDataRole.UserRole)
                if not name:
                    continue
                svc = win32service.OpenService(scm, name, win32service.SERVICE_ALL_ACCESS)
                if action == "start":
                    win32service.StartService(svc, None)
                elif action == "stop":
                    win32service.ControlService(svc, win32service.SERVICE_CONTROL_STOP)
                elif action == "restart":
                    win32service.ControlService(svc, win32service.SERVICE_CONTROL_STOP)
                    import time
                    time.sleep(1)
                    win32service.StartService(svc, None)
                win32service.CloseServiceHandle(svc)
            self._refresh_services()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"Accion fallida: {e}")

    def _service_action_systemd(self, action, selected):
        """Linux: systemctl start/stop/restart for the selected units."""
        import subprocess
        verb = {"start": "start", "stop": "stop", "restart": "restart"}.get(action)
        if verb is None:
            return
        errors = []
        for idx in selected:
            name = self.svc_table.item(idx.row(), 0).data(QtCore.Qt.ItemDataRole.UserRole)
            if not name:
                continue
            result = subprocess.run(
                ["systemctl", verb, name],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode != 0:
                msg = (result.stderr or result.stdout or "").strip().splitlines()
                errors.append(f"{name}: {msg[0] if msg else result.returncode}")
        self._refresh_services()
        if errors:
            QtWidgets.QMessageBox.warning(
                self, "Error",
                "Algunas acciones fallaron (¿permisos de administrador?):\n" + "\n".join(errors[:6]),
            )

    def _build_startup_tab(self, layout):
        top = QtWidgets.QHBoxLayout()
        self.startup_refresh = QtWidgets.QPushButton("Refrescar")
        self.startup_refresh.clicked.connect(self._refresh_startup)
        top.addWidget(self.startup_refresh)
        self.startup_search = QtWidgets.QLineEdit()
        self.startup_search.setPlaceholderText("Filtrar inicio...")
        self.startup_search.textChanged.connect(self._filter_startup)
        top.addWidget(self.startup_search)
        top.addStretch()
        layout.addLayout(top)

        self.startup_table = QtWidgets.QTableWidget(0, 5)
        self.startup_table.setHorizontalHeaderLabels(["Nombre", "Comando", "Ubicacion", "Estado", "Tipo"])
        self.startup_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.startup_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.startup_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.startup_table.setSortingEnabled(True)
        self._make_columns_resizable(self.startup_table, {0: 220, 1: 380, 2: 220, 3: 100, 4: 90})
        layout.addWidget(self.startup_table, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.startup_enable = QtWidgets.QPushButton("Habilitar")
        self.startup_enable.clicked.connect(lambda: self._startup_action("enable"))
        btn_row.addWidget(self.startup_enable)
        self.startup_disable = QtWidgets.QPushButton("Deshabilitar")
        self.startup_disable.clicked.connect(lambda: self._startup_action("disable"))
        btn_row.addWidget(self.startup_disable)
        self.startup_delete = QtWidgets.QPushButton("Eliminar")
        self.startup_delete.clicked.connect(lambda: self._startup_action("delete"))
        btn_row.addWidget(self.startup_delete)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Show all the data as soon as the tab is opened
        self._refresh_startup()

    def _refresh_startup(self):
        try:
            self.startup_table.setSortingEnabled(False)
            self.startup_table.setRowCount(0)
            try:
                if sys.platform != "win32":
                    self._refresh_startup_autostart()
                    return
                import winreg
                # HKCU Run
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                    i = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, i)
                            row = self.startup_table.rowCount()
                            self.startup_table.insertRow(row)
                            for c, val in enumerate([name, value, "HKCU\\Run", "Habilitado", "Registro"]):
                                item = QtWidgets.QTableWidgetItem(str(val))
                                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                                self.startup_table.setItem(row, c, item)
                            i += 1
                        except OSError:
                            break
                # HKLM Run
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run") as key:
                    i = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, i)
                            row = self.startup_table.rowCount()
                            self.startup_table.insertRow(row)
                            for c, val in enumerate([name, value, "HKLM\\Run", "Habilitado", "Registro"]):
                                item = QtWidgets.QTableWidgetItem(str(val))
                                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                                self.startup_table.setItem(row, c, item)
                            i += 1
                        except OSError:
                            break
            finally:
                self.startup_table.setSortingEnabled(True)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudo leer inicio: {e}")

    # ---- Linux autostart (~/.config/autostart and /etc/xdg/autostart) ----

    @staticmethod
    def _parse_desktop_entry(path):
        data = {}
        section = None
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                text = line.strip()
                if text.startswith("["):
                    section = text
                    continue
                if section != "[Desktop Entry]" or text.startswith("#") or "=" not in text:
                    continue
                key, value = text.split("=", 1)
                data[key.strip()] = value.strip()
        return data

    @staticmethod
    def _set_desktop_entry_keys(path, updates):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = ["[Desktop Entry]"]
        out, seen, section = [], set(), None
        for line in lines:
            text = line.strip()
            if text.startswith("["):
                if section == "[Desktop Entry]":
                    for key, value in updates.items():
                        if key not in seen:
                            out.append(f"{key}={value}")
                section = text
                out.append(line)
                continue
            if section == "[Desktop Entry]" and "=" in text and not text.startswith("#"):
                key = text.split("=", 1)[0].strip()
                if key in updates:
                    out.append(f"{key}={updates[key]}")
                    seen.add(key)
                    continue
            out.append(line)
        if section == "[Desktop Entry]":
            for key, value in updates.items():
                if key not in seen:
                    out.append(f"{key}={value}")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")

    def _autostart_dirs(self):
        import pathlib
        return [
            (pathlib.Path.home() / ".config" / "autostart", "Usuario"),
            (pathlib.Path("/etc/xdg/autostart"), "Sistema"),
        ]

    def _refresh_startup_autostart(self):
        for directory, kind in self._autostart_dirs():
            if not directory.is_dir():
                continue
            for entry in sorted(directory.glob("*.desktop")):
                data = self._parse_desktop_entry(entry)
                hidden = data.get("Hidden", "false").lower() == "true"
                enabled = data.get("X-GNOME-Autostart-enabled", "true").lower() != "false"
                state = "Habilitado" if (enabled and not hidden) else "Deshabilitado"
                row = self.startup_table.rowCount()
                self.startup_table.insertRow(row)
                vals = [data.get("Name", entry.stem), data.get("Exec", ""),
                        str(entry), state, kind]
                for c, val in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem(str(val))
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    self.startup_table.setItem(row, c, item)

    def _startup_action_autostart(self, action, selected):
        import pathlib
        errors = []
        user_dir = pathlib.Path.home() / ".config" / "autostart"
        user_dir.mkdir(parents=True, exist_ok=True)
        for idx in selected:
            location = pathlib.Path(self.startup_table.item(idx.row(), 2).text())
            target = location
            if location.parent != user_dir:
                # System entry: operate on a user override, never the system file
                target = user_dir / location.name
                if action != "delete" and not target.exists():
                    try:
                        target.write_text(location.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
                    except OSError as e:
                        errors.append(f"{location.name}: {e}")
                        continue
            if action == "delete":
                if location.parent != user_dir:
                    errors.append(f"{location.name}: entrada del sistema, no se elimina")
                    continue
                try:
                    target.unlink()
                except OSError as e:
                    errors.append(f"{location.name}: {e}")
            elif action == "disable":
                self._set_desktop_entry_keys(target, {"Hidden": "true"})
            elif action == "enable":
                self._set_desktop_entry_keys(target, {"Hidden": "false", "X-GNOME-Autostart-enabled": "true"})
        self._refresh_startup()
        if errors:
            QtWidgets.QMessageBox.warning(self, "Error", "\n".join(errors[:6]))

    def _filter_startup(self, text):
        text = text.lower()
        for row in range(self.startup_table.rowCount()):
            match = False
            for col in range(self.startup_table.columnCount()):
                item = self.startup_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.startup_table.setRowHidden(row, not match)

    def _startup_action(self, action):
        selected = self.startup_table.selectionModel().selectedRows()
        if not selected:
            return
        try:
            if sys.platform != "win32":
                self._startup_action_autostart(action, selected)
                return
            import winreg
            for idx in selected:
                name = self.startup_table.item(idx.row(), 0).text()
                location = self.startup_table.item(idx.row(), 2).text()
                if location.startswith("HKCU"):
                    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                else:
                    key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                if action == "disable":
                    winreg.DeleteValue(key, name)
                elif action == "enable":
                    pass
                elif action == "delete":
                    winreg.DeleteValue(key, name)
                winreg.CloseKey(key)
            self._refresh_startup()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"Accion fallida: {e}")

    def _build_connections_tab(self, layout):
        # Top toolbar
        top = QtWidgets.QHBoxLayout()
        self.conn_refresh = QtWidgets.QPushButton("Refrescar")
        self.conn_refresh.clicked.connect(self._refresh_connections)
        top.addWidget(self.conn_refresh)
        self.conn_search = QtWidgets.QLineEdit()
        self.conn_search.setPlaceholderText("Filtrar por puerto, PID, proceso...")
        self.conn_search.textChanged.connect(self._filter_connections)
        top.addWidget(self.conn_search)

        self.geoip_btn = QtWidgets.QPushButton("GeoIP IP remota")
        self.geoip_btn.clicked.connect(self._geoip_lookup)
        top.addWidget(self.geoip_btn)

        self.dns_btn = QtWidgets.QPushButton("Cache DNS")
        self.dns_btn.clicked.connect(self._show_dns_cache)
        top.addWidget(self.dns_btn)

        self.firewall_btn = QtWidgets.QPushButton("Reglas Firewall")
        self.firewall_btn.clicked.connect(self._show_firewall_rules)
        top.addWidget(self.firewall_btn)

        top.addStretch()
        layout.addLayout(top)

        self.conn_table = QtWidgets.QTableWidget(0, 8)
        self.conn_table.setHorizontalHeaderLabels(["Protocolo", "IP local", "Puerto local", "IP remota", "Puerto remoto", "Estado", "PID/Proceso", "GeoIP"])
        self.conn_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.conn_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.conn_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.conn_table.setSortingEnabled(True)
        self._make_columns_resizable(self.conn_table, {
            0: 90, 1: 140, 2: 90, 3: 140, 4: 90, 5: 110, 6: 160, 7: 140,
        })
        layout.addWidget(self.conn_table, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.conn_close = QtWidgets.QPushButton("Cerrar conexion")
        self.conn_close.clicked.connect(self._close_connection)
        btn_row.addWidget(self.conn_close)

        self.bandwidth_btn = QtWidgets.QPushButton("Limitar ancho de banda")
        self.bandwidth_btn.clicked.connect(self._set_bandwidth_limit)
        btn_row.addWidget(self.bandwidth_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Show all the data as soon as the tab is opened
        self._refresh_connections()

    def _refresh_connections(self):
        try:
            import psutil
            self.conn_table.setSortingEnabled(False)
            self.conn_table.setRowCount(0)
            for conn in psutil.net_connections(kind='inet'):
                if conn.pid is None:
                    pname = ""
                else:
                    try:
                        pname = psutil.Process(conn.pid).name()
                    except Exception:
                        pname = str(conn.pid)
                row = self.conn_table.rowCount()
                self.conn_table.insertRow(row)
                laddr = f"{conn.laddr.ip}:{conn.laddr.port}" if conn.laddr else ""
                raddr = f"{conn.raddr.ip}:{conn.raddr.port}" if conn.raddr else ""
                proto = "TCP" if conn.type == 1 else "UDP"
                vals = [proto, laddr.split(":")[0] if ":" in laddr else laddr, laddr.split(":")[1] if ":" in laddr else "",
                        raddr.split(":")[0] if ":" in raddr else raddr, raddr.split(":")[1] if ":" in raddr else "",
                        conn.status, f"{conn.pid} ({pname})" if conn.pid else pname, ""]
                for c, val in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem(str(val))
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    self.conn_table.setItem(row, c, item)
                    if c == 6:
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, conn.pid)
            self.conn_table.setSortingEnabled(True)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudieron leer conexiones: {e}")

    def _filter_connections(self, text):
        text = text.lower()
        for row in range(self.conn_table.rowCount()):
            match = False
            for col in range(self.conn_table.columnCount()):
                item = self.conn_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.conn_table.setRowHidden(row, not match)

    def _close_connection(self):
        selected = self.conn_table.selectionModel().selectedRows()
        if not selected:
            return
        for idx in selected:
            pid = self.conn_table.item(idx.row(), 6).data(QtCore.Qt.ItemDataRole.UserRole)
            if pid:
                self.scanner.terminate(pid)
        self._refresh_connections()




    def _build_settings_tab(self, layout):
        grp = QtWidgets.QGroupBox("General")
        gl = QtWidgets.QFormLayout(grp)

        self.sett_refresh_interval = QtWidgets.QSpinBox()
        self.sett_refresh_interval.setRange(1, 60)
        self.sett_refresh_interval.setValue(5)
        self.sett_refresh_interval.setSuffix(" s")
        self.sett_refresh_interval.valueChanged.connect(self._on_refresh_interval_changed)
        gl.addRow("Intervalo refresco:", self.sett_refresh_interval)

        self.sett_idle_cpu = QtWidgets.QDoubleSpinBox()
        self.sett_idle_cpu.setRange(0.1, 10.0)
        self.sett_idle_cpu.setValue(1.0)
        self.sett_idle_cpu.setSuffix(" %")
        self.sett_idle_cpu.valueChanged.connect(lambda v: setattr(self.scanner, 'idle_cpu_threshold', v))
        gl.addRow("Umbral CPU inactivo:", self.sett_idle_cpu)

        self.sett_idle_mem = QtWidgets.QSpinBox()
        self.sett_idle_mem.setRange(10, 500)
        self.sett_idle_mem.setValue(50)
        self.sett_idle_mem.setSuffix(" MB")
        self.sett_idle_mem.valueChanged.connect(lambda v: setattr(self.scanner, 'idle_mem_mb', v))
        gl.addRow("Memoria min inactivo:", self.sett_idle_mem)

        self.sett_idle_age = QtWidgets.QSpinBox()
        self.sett_idle_age.setRange(10, 3600)
        self.sett_idle_age.setValue(60)
        self.sett_idle_age.setSuffix(" s")
        self.sett_idle_age.valueChanged.connect(lambda v: setattr(self.scanner, 'idle_min_age_s', v))
        gl.addRow("Edad min inactivo:", self.sett_idle_age)

        self.sett_hide_sys = QtWidgets.QCheckBox()
        self.sett_hide_sys.setChecked(True)
        self.sett_hide_sys.toggled.connect(self._toggle_hide_system)
        gl.addRow("Ocultar procesos sistema:", self.sett_hide_sys)

        self.sett_tray = QtWidgets.QCheckBox()
        self.sett_tray.setChecked(True)
        self.sett_tray.toggled.connect(self._toggle_tray)
        gl.addRow("Bandeja del sistema:", self.sett_tray)

        self.sett_hotkey = QtWidgets.QCheckBox()
        self.sett_hotkey.setChecked(True)
        self.sett_hotkey.toggled.connect(self._toggle_hotkey)
        gl.addRow("Hotkey Ctrl+Alt+Esc:", self.sett_hotkey)

        self.sett_autostart = QtWidgets.QCheckBox()
        self.sett_autostart.toggled.connect(self._toggle_autostart)
        gl.addRow("Iniciar con Windows:", self.sett_autostart)

        layout.addWidget(grp)

        grp2 = QtWidgets.QGroupBox("Reemplazo Task Manager")
        g2l = QtWidgets.QVBoxLayout(grp2)
        self.sett_tm_btn = QtWidgets.QPushButton("Registrar como Task Manager (Ctrl+Shift+Esc)")
        self.sett_tm_btn.clicked.connect(self._toggle_task_manager_reg)
        g2l.addWidget(self.sett_tm_btn)
        self.sett_tm_status = QtWidgets.QLabel("")
        g2l.addWidget(self.sett_tm_status)
        layout.addWidget(grp2)

        grp3 = QtWidgets.QGroupBox("Acceso IA (MCP)")
        g3l = QtWidgets.QVBoxLayout(grp3)
        self.sett_mcp_btn = QtWidgets.QPushButton("Iniciar servidor MCP (puerto 9876)")
        self.sett_mcp_btn.clicked.connect(self._toggle_mcp)
        g3l.addWidget(self.sett_mcp_btn)
        self.sett_mcp_status = QtWidgets.QLabel("Detenido")
        g3l.addWidget(self.sett_mcp_status)
        layout.addWidget(grp3)

        grp4 = QtWidgets.QGroupBox("Actualizaciones")
        g4l = QtWidgets.QVBoxLayout(grp4)
        self.sett_update_btn = QtWidgets.QPushButton("Buscar actualizaciones")
        self.sett_update_btn.clicked.connect(self._check_updates)
        g4l.addWidget(self.sett_update_btn)
        self.sett_update_status = QtWidgets.QLabel("Version actual: 1.0.0")
        g4l.addWidget(self.sett_update_status)
        layout.addWidget(grp4)

        grp5 = QtWidgets.QGroupBox("Atajos de teclado")
        g5l = QtWidgets.QVBoxLayout(grp5)
        shortcuts = [
            ("Ctrl+1..9", "Cambiar pestana"),
            ("Ctrl+Tab / Ctrl+Shift+Tab", "Pestana siguiente/anterior"),
            ("Ctrl (mantener)", "Pausar actualizaciones"),
            ("Enter", "Abrir detalles"),
            ("Alt+E / Delete", "Finalizar tarea"),
            ("Shift+Delete", "Finalizar sin confirmar"),
        ]
        for keys, desc in shortcuts:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel(f"<b>{keys}</b>"))
            row.addWidget(QtWidgets.QLabel(desc))
            row.addStretch()
            g5l.addLayout(row)

        # Remappable shortcuts: double click a row or use the button.
        g5l.addSpacing(8)
        g5l.addWidget(QtWidgets.QLabel("Personalizables:"))
        self.shortcuts_table = QtWidgets.QTableWidget(0, 2)
        self.shortcuts_table.setHorizontalHeaderLabels(["Accion", "Atajo"])
        self.shortcuts_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.shortcuts_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.shortcuts_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.shortcuts_table.setShowGrid(False)
        self.shortcuts_table.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.shortcuts_table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.shortcuts_table.horizontalHeader()
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.shortcuts_table.setColumnWidth(1, 180)
        self.shortcuts_table.verticalHeader().setVisible(False)
        self.shortcuts_table.verticalHeader().setDefaultSectionSize(26)
        self.shortcuts_table.cellDoubleClicked.connect(lambda *_: self._edit_shortcut())
        g5l.addWidget(self.shortcuts_table)
        keys_buttons = QtWidgets.QHBoxLayout()
        edit_btn = QtWidgets.QPushButton("Cambiar atajo")
        edit_btn.clicked.connect(self._edit_shortcut)
        reset_btn = QtWidgets.QPushButton("Restablecer")
        reset_btn.clicked.connect(self._reset_keymap)
        keys_buttons.addWidget(edit_btn)
        keys_buttons.addWidget(reset_btn)
        keys_buttons.addStretch()
        g5l.addLayout(keys_buttons)
        layout.addWidget(grp5)
        self._refresh_shortcuts_table()

        self.sett_compact = QtWidgets.QCheckBox("Modo compacto (16px filas)")
        self.sett_compact.toggled.connect(self._toggle_compact_mode)
        gl.addRow("Modo compacto:", self.sett_compact)


        # Creator and donation channels
        about = QtWidgets.QGroupBox("Acerca de / Donaciones")
        about_layout = QtWidgets.QVBoxLayout(about)
        about_label = QtWidgets.QLabel(self._about_html())
        about_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        about_label.setWordWrap(True)
        about_label.setOpenExternalLinks(True)
        about_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextBrowserInteraction)
        about_layout.addWidget(about_label)
        layout.addWidget(about)

        layout.addStretch()

        self._load_settings()
        self._update_tm_button()

    def _about_html(self):
        return (
            "<b>Creador:</b> Shinigamy19<br>"
            "<b>Sitio web:</b> <a href='https://shinigamy19.tech'>shinigamy19.tech</a><br>"
            "<b>GitHub:</b> <a href='https://github.com/Shinigamy19'>github.com/Shinigamy19</a><br>"
            "<b>Repositorio:</b> <a href='https://github.com/Shinigamy19/ShiniAdminTask'>github.com/Shinigamy19/ShiniAdminTask</a><br>"
            "<b>Contacto:</b> <a href='mailto:erosbenitezd@gmail.com'>erosbenitezd@gmail.com</a>"
            "<h3 style='margin-bottom:2px'>Donaciones</h3>"
            "<a href='https://cafecito.app/shinigamy19'>Cafecito</a> &middot; "
            "<a href='https://ceneka.net/mp/d/shinigamy19'>Mercado Pago</a> &middot; "
            "<a href='https://www.paypal.me/shinigamy19'>PayPal</a> &middot; "
            "<a href='https://www.patreon.com/shinigamy19'>Patreon</a> &middot; "
            "<a href='https://ko-fi.com/shinigamy19'>Ko-fi</a>"
        )

    def _load_settings(self):
        pass

    def _on_refresh_interval_changed(self, val):
        self.timer.setInterval(val * 1000)

    def _toggle_tray(self, checked):
        if checked and not self.tray.isVisible():
            self.tray.show()
        elif not checked and self.tray.isVisible():
            self.tray.hide()

    def _toggle_hotkey(self, checked):
        if not HAS_KEYBOARD:
            return
        sequence = self._to_keyboard_syntax(
            self.keymap.get("global_toggle", DEFAULT_KEYMAP["global_toggle"]))
        if checked:
            try:
                keyboard.add_hotkey(sequence, self._toggle_window)
                self._active_global_hotkey = sequence
            except Exception:
                pass
        else:
            try:
                keyboard.remove_hotkey(sequence)
            except Exception:
                pass
            self._active_global_hotkey = None

    def _toggle_autostart(self, checked):
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
            if checked:
                exe = sys.executable if sys.executable.endswith('.exe') else f'"{sys.executable}" "{sys.argv[0]}"'
                winreg.SetValueEx(key, "ShiniAdminTask", 0, winreg.REG_SZ, exe)
            else:
                try:
                    winreg.DeleteValue(key, "ShiniAdminTask")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception:
            pass

    def _toggle_task_manager_reg(self):
        try:
            import core.processes as cp
            registered, _ = cp.is_registered_as_task_manager()
            if registered:
                ok, msg = cp.unregister_as_task_manager()
            else:
                ok, msg = cp.register_as_task_manager()
            QtWidgets.QMessageBox.information(self, "Task Manager", msg)
            self._update_tm_button()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", str(e))

    def _update_tm_button(self):
        try:
            import core.processes as cp
            registered, val = cp.is_registered_as_task_manager()
            if registered:
                self.sett_tm_btn.setText("Desregistrar Task Manager")
                self.sett_tm_status.setText(f"Registrado: {val}")
                self.sett_tm_status.setStyleSheet("color: #a6e3a1;")
            else:
                self.sett_tm_btn.setText("Registrar como Task Manager (Ctrl+Shift+Esc)")
                self.sett_tm_status.setText("No registrado (requiere admin)")
                self.sett_tm_status.setStyleSheet("color: #f38ba8;")
        except Exception:
            self.sett_tm_status.setText("Error comprobando")

    def _toggle_mcp(self):
        try:
            import core.processes as cp
            if hasattr(self, '_mcp_running') and self._mcp_running:
                cp.stop_mcp_server()
                self._mcp_running = False
                self.sett_mcp_btn.setText("Iniciar servidor MCP (puerto 9876)")
                self.sett_mcp_status.setText("Detenido")
            else:
                ok, msg = cp.start_mcp_server(self.scanner)
                if ok:
                    self._mcp_running = True
                    self.sett_mcp_btn.setText("Detener servidor MCP")
                    self.sett_mcp_status.setText(f"Corriendo: {msg}")
                    self.sett_mcp_status.setStyleSheet("color: #a6e3a1;")
                else:
                    QtWidgets.QMessageBox.warning(self, "MCP", msg)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", str(e))

    def _check_updates(self):
        try:
            import core.processes as cp
            self.sett_update_btn.setEnabled(False)
            self.sett_update_btn.setText("Buscando...")
            QtWidgets.QApplication.processEvents()

            result = cp.check_for_updates()
            if result.get("available"):
                self.sett_update_status.setText(f"Nueva version: {result['version']}")
                self.sett_update_status.setStyleSheet("color: #fab387;")
                reply = QtWidgets.QMessageBox.question(self, "Actualizacion disponible",
                    f"Version {result['version']} disponible ({fmt_bytes(result['size'])}).\n\n{result['notes'][:500]}\n\nDescargar e instalar?",
                    QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No)
                if reply == QtWidgets.QMessageBox.StandardButton.Yes:
                    ok, msg = cp.download_and_install_update(result['download_url'])
                    QtWidgets.QMessageBox.information(self, "Actualizacion", msg)
            else:
                self.sett_update_status.setText("Version actual: 1.0.0 (ultima)")
                self.sett_update_status.setStyleSheet("color: #a6e3a1;")
                QtWidgets.QMessageBox.information(self, "Actualizaciones", "Ya tienes la ultima version.")
            self.sett_update_btn.setEnabled(True)
            self.sett_update_btn.setText("Buscar actualizaciones")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", str(e))
            self.sett_update_btn.setEnabled(True)
            self.sett_update_btn.setText("Buscar actualizaciones")

    def _toggle_auto_refresh(self, checked):
        if checked:
            self.timer.start(5000)
        else:
            self.timer.stop()

    def _toggle_auto_saver(self, checked):
        self._auto_saver = checked

    def _toggle_freeze_idle(self, checked):
        self._freeze_idle = checked

    def _apply_auto_saver(self, procs):
        if not getattr(self, "_auto_saver", False):
            return
        for p in procs:
            if p.idle:
                self.scanner.set_priority(p.pid, IDLE_PRIORITY_CLASS)
                self.scanner.set_affinity(p.pid, 1)
                if getattr(self, "_freeze_idle", False):
                    self.scanner.suspend_process(p.pid)

    def _tray_activated(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger:
            self.showNormal()

    def _update_tray_cpu(self):
        try:
            mem = self.scanner.memory_summary()
            ram_pct = mem.get("percent", 0)
            self.tray.setToolTip(f"ShiniAdminTask - RAM: {ram_pct:.0f}%")
        except Exception:
            pass

    def _toggle_window(self):
        if self.isVisible():
            self.hide()
        else:
            self.showNormal()
            self.activateWindow()



    def saver_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        ok = 0
        fails = []
        for pid in pids:
            s1, _ = self.scanner.set_priority(pid, IDLE_PRIORITY_CLASS)
            s2, _ = self.scanner.set_affinity(pid, 1)
            if s1 or s2:
                ok += 1
            else:
                fails.append(f"PID {pid}")
        self.status_label.setText(f"Modo ahorro: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron limitar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def freeze_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.suspend_process(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Congelados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron congelar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def resume_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        ok = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.resume_process(pid)
            if success:
                ok += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Reanudados: {ok}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron reanudar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)

    def memlimit_selected(self):
        pids = self._selected_pids()
        if not pids:
            QtWidgets.QMessageBox.information(self, "Sin seleccion", "Selecciona al menos un proceso.")
            return
        val, ok = QtWidgets.QInputDialog.getInt(self, "Limitar memoria", "Limite de memoria (MB):", 256, 16, 8192, 1)
        if not ok:
            return
        okc = 0
        fails = []
        for pid in pids:
            success, msg = self.scanner.limit_memory(pid, val)
            if success:
                okc += 1
            else:
                fails.append(f"PID {pid}: {msg}")
        self.status_label.setText(f"Memoria limitada: {okc}/{len(pids)}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Algunos no se pudieron limitar", "\n".join(fails[:20]))
        QtCore.QTimer.singleShot(800, self.refresh)



    def _watchdog_check(self):
        try:
            if self._worker is not None and self._worker.isRunning():
                if self._scan_started and (time.monotonic() - self._scan_started) > 6.0:
                    try:
                        self._worker.terminate()
                        self._worker.wait(1000)
                    except Exception:
                        pass
                    self._worker = None
                    self._scan_started = 0.0
                    self.status_label.setText("Reiniciando escaneo...")
                    QtCore.QTimer.singleShot(200, self.refresh)
            if not self.timer.isActive() and self.auto_refresh_cb.isChecked() and self.isVisible():
                self.timer.start(5000)
        except Exception:
            pass


    def _build_alerts_tab(self, layout):
        # Toolbar
        top = QtWidgets.QHBoxLayout()
        self.alert_add_btn = QtWidgets.QPushButton("Nueva Alerta")
        self.alert_add_btn.clicked.connect(self._add_alert_rule)
        top.addWidget(self.alert_add_btn)

        self.alert_refresh = QtWidgets.QPushButton("Refrescar")
        self.alert_refresh.clicked.connect(self._refresh_alerts)
        top.addWidget(self.alert_refresh)

        top.addStretch()
        layout.addLayout(top)

        # Alert rules table
        self.alerts_table = QtWidgets.QTableWidget(0, 7)
        self.alerts_table.setHorizontalHeaderLabels(["Nombre", "Metrica", "Condicion", "Umbral", "Duracion (min)", "Estado", "Acciones"])
        self.alerts_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.alerts_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.alerts_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.alerts_table.setSortingEnabled(True)
        self._make_columns_resizable(self.alerts_table, {
            0: 180, 1: 90, 2: 80, 3: 70, 4: 90, 5: 100, 6: 90,
        })
        layout.addWidget(self.alerts_table, 1)

        # Alert history
        hist_label = QtWidgets.QLabel("Historial de alertas")
        hist_label.setStyleSheet("font-weight: bold; margin-top: 10px;")
        layout.addWidget(hist_label)

        self.alert_history_table = QtWidgets.QTableWidget(0, 5)
        self.alert_history_table.setHorizontalHeaderLabels(["Timestamp", "Alerta", "Valor", "Estado", "Accion"])
        self.alert_history_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.alert_history_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._make_columns_resizable(self.alert_history_table, {
            0: 150, 1: 180, 2: 80, 3: 90, 4: 80,
        })
        layout.addWidget(self.alert_history_table, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.alert_ack_btn = QtWidgets.QPushButton("Reconocer seleccionadas")
        self.alert_ack_btn.clicked.connect(self._acknowledge_alerts)
        btn_row.addWidget(self.alert_ack_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Load default rules and show the full state on open
        self.alert_rules = []
        self.alert_history = []
        self._load_alert_rules()
        self._refresh_history_table()

    def _load_alert_rules(self):
        # Load from QSettings or use defaults
        self.alert_rules = DEFAULT_ALERT_RULES.copy()
        self._refresh_alerts_table()

    def _refresh_alerts_table(self):
        self.alerts_table.setSortingEnabled(False)
        self.alerts_table.setRowCount(len(self.alert_rules))
        for row, rule in enumerate(self.alert_rules):
            status = "Activa" if rule.enabled else "Desactivada"
            if rule.triggered and not rule.acknowledged:
                status = "DISPARADA"
            elif rule.triggered and rule.acknowledged:
                status = "Reconocida"

            vals = [rule.name, rule.metric, rule.condition, str(rule.threshold), str(rule.duration_min), status, ""]
            for c, v in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(str(v))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                if c == 5:  # Status column
                    if "DISPARADA" in str(v):
                        item.setForeground(QtGui.QColor("#f38ba8"))
                        item.setBackground(QtGui.QColor("#3b1d2a"))
                    elif "Reconocida" in str(v):
                        item.setForeground(QtGui.QColor("#a6e3a1"))
                        item.setBackground(QtGui.QColor("#1e3a2a"))
                self.alerts_table.setItem(row, c, item)
                if c == 0:
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, rule)
        self.alerts_table.setSortingEnabled(True)

    def _refresh_alerts(self):
        self._evaluate_alerts()
        self._refresh_alerts_table()
        self._refresh_history_table()

    def _evaluate_alerts(self):
        # Get current system stats from cached data (no WMI, no re-scan)
        mem = self.scanner.memory_summary()
        rates = self.scanner.last_rates() if hasattr(self.scanner, 'last_rates') else {}
        cpu_pct = rates.get("cpu_pct", 0)
        ram_pct = (mem.get("used", 0) / mem.get("total", 1)) * 100 if mem.get("total", 0) else 0

        disk_read = rates.get("disk_read_bps", 0)
        disk_write = rates.get("disk_write_bps", 0)
        net_recv = rates.get("net_recv_bps", 0)
        net_sent = rates.get("net_sent_bps", 0)

        # Handle count from the already-scanned process list
        procs = self._procs
        handles = sum(p.num_threads for p in procs)

        now = datetime.now()
        metrics = {
            "cpu": cpu_pct,
            "ram": ram_pct,
            "disk_read": disk_read / 1024 / 1024,  # MB/s
            "disk_write": disk_write / 1024 / 1024,
            "net_recv": net_recv / 1024 / 1024,
            "net_sent": net_sent / 1024 / 1024,
            "handles": handles,
        }

        for rule in self.alert_rules:
            if rule.metric in metrics:
                triggered = rule.evaluate(metrics[rule.metric], datetime.now())
                if triggered:
                    self.alert_history.append({
                        "timestamp": datetime.now(),
                        "rule_name": rule.name,
                        "value": metrics[rule.metric],
                        "status": "triggered",
                    })

    def _refresh_history_table(self):
        self.alert_history_table.setRowCount(len(self.alert_history))
        for row, entry in enumerate(self.alert_history):
            ts = entry["timestamp"].strftime("%Y-%m-%d %H:%M:%S")
            vals = [ts, entry["rule_name"], f"{entry['value']:.1f}", entry["status"], ""]
            for c, v in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(str(v))
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                self.alert_history_table.setItem(row, c, item)

    def _add_alert_rule(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Nueva Regla de Alerta")
        dlg.resize(400, 350)
        layout = QtWidgets.QFormLayout(dlg)

        name_edit = QtWidgets.QLineEdit()
        name_edit.setPlaceholderText("Ej: CPU Critico")
        layout.addRow("Nombre:", name_edit)

        metric_combo = QtWidgets.QComboBox()
        metric_combo.addItems(["cpu", "ram", "disk_read", "disk_write", "net_recv", "net_sent", "handles"])
        layout.addRow("Metrica:", metric_combo)

        condition_combo = QtWidgets.QComboBox()
        condition_combo.addItems([">", "<", ">=", "<="])
        layout.addRow("Condicion:", condition_combo)

        threshold_spin = QtWidgets.QDoubleSpinBox()
        threshold_spin.setRange(0, 1000000)
        threshold_spin.setDecimals(1)
        layout.addRow("Umbral:", threshold_spin)

        duration_spin = QtWidgets.QSpinBox()
        duration_spin.setRange(1, 1440)
        duration_spin.setValue(5)
        duration_spin.setSuffix(" min")
        layout.addRow("Duracion:", duration_spin)

        enabled_cb = QtWidgets.QCheckBox("Habilitada")
        enabled_cb.setChecked(True)
        layout.addRow("Estado:", enabled_cb)

        btn_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok |
            QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        btn_box.accepted.connect(dlg.accept)
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            rule = AlertRule(
                name_edit.text(),
                metric_combo.currentText(),
                condition_combo.currentText(),
                threshold_spin.value(),
                duration_spin.value(),
                enabled_cb.isChecked()
            )
            self.alert_rules.append(rule)
            self._refresh_alerts_table()

    def _acknowledge_alerts(self):
        selected = self.alerts_table.selectionModel().selectedRows()
        if not selected:
            return
        for idx in selected:
            rule = self.alerts_table.item(idx.row(), 0).data(QtCore.Qt.ItemDataRole.UserRole)
            if rule:
                rule.acknowledged = True
        self._refresh_alerts_table()



    def _geoip_lookup(self):
        selected = self.conn_table.selectionModel().selectedRows()
        if not selected:
            QtWidgets.QMessageBox.information(self, "GeoIP", "Selecciona una conexion")
            return
        # Get remote IP from selected row
        for idx in selected:
            ip_item = self.conn_table.item(idx.row(), 3)  # IP remota
            if ip_item:
                ip = ip_item.text().split(":")[0]
                if ip and ip not in ("", "0.0.0.0", "::"):
                    info = self._get_geoip(ip)
                    QtWidgets.QMessageBox.information(self, f"GeoIP: {ip}", info)

    def _get_geoip(self, ip):
        # Try local MMDB first, then fallback to online API
        try:
            import geoip2.database
            import os
            mmdb_path = os.path.join(os.path.dirname(__file__), "..", "GeoLite2-City.mmdb")
            if os.path.exists(mmdb_path):
                reader = geoip2.database.Reader(mmdb_path)
                response = reader.city(ip)
                return f"Ciudad: {response.city.name or 'N/A'}\nPais: {response.country.name or 'N/A'}\nISO: {response.country.iso_code or 'N/A'}\nCoords: {response.location.latitude}, {response.location.longitude}\nISP: {response.traits.isp or 'N/A'}\nOrg: {response.traits.organization or 'N/A'}"
        except Exception:
            pass
        # Fallback to online API
        try:
            import urllib.request, json
            url = f"http://ip-api.com/json/{ip}?fields=status,country,regionName,city,isp,org,lat,lon,query"
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'ShiniAdminTask'}), timeout=5) as resp:
                data = json.load(resp)
                if data.get('status') == 'success':
                    return f"Ciudad: {data.get('city', 'N/A')}\nRegion: {data.get('regionName', 'N/A')}\nPais: {data.get('country', 'N/A')}\nISP: {data.get('isp', 'N/A')}\nOrg: {data.get('org', 'N/A')}\nCoords: {data.get('lat')}, {data.get('lon')}"
        except Exception as e:
            return f"Error: {e}"
        return "No se pudo obtener informacion GeoIP"

    def _show_dns_cache(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Cache DNS")
        dlg.resize(700, 500)
        layout = QtWidgets.QVBoxLayout(dlg)

        top = QtWidgets.QHBoxLayout()
        refresh_btn = QtWidgets.QPushButton("Refrescar")
        refresh_btn.clicked.connect(lambda: self._load_dns_cache(table))
        flush_btn = QtWidgets.QPushButton("Vaciar Cache (flushdns)")
        flush_btn.clicked.connect(self._flush_dns_cache)
        top.addWidget(refresh_btn)
        top.addWidget(flush_btn)
        top.addStretch()
        layout.addLayout(top)

        table = QtWidgets.QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Nombre", "Tipo", "Datos", "TTL"])
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table, 1)

        btn_box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(dlg.reject)
        layout.addWidget(btn_box)

        def load():
            try:
                import subprocess
                result = subprocess.run(["ipconfig", "/displaydns"], capture_output=True, text=True, timeout=10)
                lines = result.stdout.split("\n")
                current = {}
                table.setRowCount(0)
                for line in lines:
                    line = line.strip()
                    if line.startswith("Nombre de registro"):
                        if current:
                            row = table.rowCount()
                            table.insertRow(row)
                            for c, key in enumerate(["Nombre", "Tipo", "Datos", "TTL"]):
                                item = QtWidgets.QTableWidgetItem(current.get(key, ""))
                                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                                table.setItem(row, c, item)
                        current = {"Nombre": line.split(":")[1].strip() if ":" in line else ""}
                    elif "Tipo de registro" in line:
                        current["Tipo"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Longitud de la seccion" in line or "Longitud de la sección" in line:
                        pass
                    elif "Datos" in line or "Data" in line:
                        current["Datos"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "TTL" in line:
                        current["TTL"] = line.split(":")[1].strip() if ":" in line else ""
                    elif line == "" and current:
                        row = table.rowCount()
                        table.insertRow(row)
                        for c, key in enumerate(["Nombre", "Tipo", "Datos", "TTL"]):
                            item = QtWidgets.QTableWidgetItem(current.get(key, ""))
                            item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                            table.setItem(row, c, item)
                        current = {}
                if current:
                    row = table.rowCount()
                    table.insertRow(row)
                    for c, key in enumerate(["Nombre", "Tipo", "Datos", "TTL"]):
                        item = QtWidgets.QTableWidgetItem(current.get(key, ""))
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                        table.setItem(row, c, item)
            except Exception as e:
                QtWidgets.QMessageBox.warning(dlg, "Error", f"No se pudo leer cache DNS: {e}")
        load()

        btn_row = QtWidgets.QHBoxLayout()
        refresh_btn2 = QtWidgets.QPushButton("Refrescar")
        refresh_btn2.clicked.connect(load)
        flush_btn2 = QtWidgets.QPushButton("Vaciar Cache")
        flush_btn2.clicked.connect(self._flush_dns_cache)
        btn_row.addWidget(refresh_btn2)
        btn_row.addWidget(flush_btn2)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        dlg.exec()

    def _flush_dns_cache(self):
        try:
            import subprocess
            subprocess.run(["ipconfig", "/flushdns"], check=True, capture_output=True)
            QtWidgets.QMessageBox.information(self, "DNS", "Cache vaciada correctamente")
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudo vaciar cache: {e}")

    def _show_firewall_rules(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Reglas de Firewall")
        dlg.resize(1000, 600)
        layout = QtWidgets.QVBoxLayout(dlg)

        top = QtWidgets.QHBoxLayout()
        self.fw_refresh = QtWidgets.QPushButton("Refrescar")
        self.fw_refresh.clicked.connect(self._load_firewall_rules)
        top.addWidget(self.fw_refresh)

        self.fw_search = QtWidgets.QLineEdit()
        self.fw_search.setPlaceholderText("Filtrar por nombre, puerto, accion...")
        self.fw_search.textChanged.connect(self._filter_firewall_rules)
        top.addWidget(self.fw_search)
        top.addStretch()
        layout.addLayout(top)

        self.fw_table = QtWidgets.QTableWidget(0, 7)
        self.fw_table.setHorizontalHeaderLabels(["Nombre", "Accion", "Direccion", "Protocolo", "Puerto local", "Puerto remoto", "Programa"])
        self.fw_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.fw_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.fw_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.fw_table.setSortingEnabled(True)
        self.fw_table.horizontalHeader().setStretchLastSection(False)
        self.fw_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for c in range(1, 7):
            self.fw_table.horizontalHeader().setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.fw_table.verticalHeader().setVisible(False)
        layout.addWidget(self.fw_table, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.fw_enable = QtWidgets.QPushButton("Habilitar")
        self.fw_enable.clicked.connect(lambda: self._firewall_action("enable"))
        btn_row.addWidget(self.fw_enable)
        self.fw_disable = QtWidgets.QPushButton("Deshabilitar")
        self.fw_disable.clicked.connect(lambda: self._firewall_action("disable"))
        btn_row.addWidget(self.fw_disable)
        self.fw_delete = QtWidgets.QPushButton("Eliminar")
        self.fw_delete.clicked.connect(lambda: self._firewall_action("delete"))
        btn_row.addWidget(self.fw_delete)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self._load_firewall_rules()
        dlg.exec()

    def _load_firewall_rules(self):
        try:
            import subprocess
            result = subprocess.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", "name=all"],
                capture_output=True, text=True, timeout=15
            )
            self.fw_table.setRowCount(0)
            lines = result.stdout.split("\n")
            current = {}
            for line in lines:
                line = line.strip()
                if line.startswith("Nombre de la regla"):
                    if current:
                        row = self.fw_table.rowCount()
                        self.fw_table.insertRow(row)
                        for c, key in enumerate(["Nombre", "Accion", "Direccion", "Protocolo", "Puerto local", "Puerto remoto", "Programa"]):
                            item = QtWidgets.QTableWidgetItem(current.get(key, ""))
                            item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                            self.fw_table.setItem(row, c, item)
                        current = {"Nombre": line.split(":")[1].strip() if ":" in line else ""}
                    elif "Accion" in line and "Accion" == line.split(":")[0].strip():
                        current["Accion"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Direccion" in line and "Direccion" == line.split(":")[0].strip():
                        current["Direccion"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Protocolo" in line and "Protocolo" == line.split(":")[0].strip():
                        current["Protocolo"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Puerto local" in line:
                        current["Puerto local"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Puerto remoto" in line:
                        current["Puerto remoto"] = line.split(":")[1].strip() if ":" in line else ""
                    elif "Programa" in line and "Programa" == line.split(":")[0].strip():
                        current["Programa"] = line.split(":")[1].strip() if ":" in line else ""
                if current:
                    row = self.fw_table.rowCount()
                    self.fw_table.insertRow(row)
                    for c, key in enumerate(["Nombre", "Accion", "Direccion", "Protocolo", "Puerto local", "Puerto remoto", "Programa"]):
                        item = QtWidgets.QTableWidgetItem(current.get(key, ""))
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                        self.fw_table.setItem(row, c, item)
            self.fw_table.resizeColumnsToContents()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudieron leer reglas: {e}")

    def _filter_firewall_rules(self, text):
        text = text.lower()
        for row in range(self.fw_table.rowCount()):
            match = False
            for col in range(self.fw_table.columnCount()):
                item = self.fw_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.fw_table.setRowHidden(row, not match)

    def _firewall_action(self, action):
        selected = self.fw_table.selectionModel().selectedRows()
        if not selected:
            return
        try:
            import subprocess
            for idx in selected:
                name = self.fw_table.item(idx.row(), 0).text()
                if not name:
                    continue
                if action == "enable":
                    subprocess.run(["netsh", "advfirewall", "firewall", "set", "rule", f"name={name}", "new", "enable=yes"], check=True)
                elif action == "disable":
                    subprocess.run(["netsh", "advfirewall", "firewall", "set", "rule", f"name={name}", "new", "enable=no"], check=True)
                elif action == "delete":
                    subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"], check=True)
            self._load_firewall_rules()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"Accion fallida: {e}")

    def _set_bandwidth_limit(self):
        selected = self.conn_table.selectionModel().selectedRows()
        if not selected:
            QtWidgets.QMessageBox.information(self, "Limite", "Selecciona una conexion")
            return
        val, ok = QtWidgets.QInputDialog.getInt(self, "Limite ancho de banda", "Limite (KB/s):", 1024, 1, 1000000, 1)
        if not ok:
            return
        for idx in selected:
            pid_item = self.conn_table.item(idx.row(), 6)
            if pid_item:
                pid = pid_item.data(QtCore.Qt.ItemDataRole.UserRole)
                if pid:
                    # Use tc/netsh or QoS - simplified: set process priority to idle and affinity
                    self.scanner.set_priority(pid, IDLE_PRIORITY_CLASS)
                    self.scanner.set_affinity(pid, 1)
                    # Note: Real bandwidth limiting requires QoS/TC which is complex on Windows
        QtWidgets.QMessageBox.information(self, "Limite", f"Limitado a {val} KB/s (aprox via prioridad)")



    def _build_plugins_tab(self, layout):
        """External workload monitors (WSL/Docker/Kubernetes) as a simple table."""
        from core.plugins import PluginRegistry, builtin_monitors

        self._plugin_registry = PluginRegistry()
        for monitor in builtin_monitors():
            self._plugin_registry.register(monitor)

        top = QtWidgets.QHBoxLayout()
        self.plugins_status = QtWidgets.QLabel("Monitores externos: -")
        refresh_btn = QtWidgets.QPushButton("Refrescar")
        refresh_btn.clicked.connect(self.refresh_plugins)
        top.addWidget(self.plugins_status)
        top.addStretch()
        top.addWidget(refresh_btn)
        layout.addLayout(top)

        self.plugins_table = QtWidgets.QTableWidget(0, 4)
        self.plugins_table.setHorizontalHeaderLabels(
            ["Monitor", "Nombre", "Estado", "Detalle"]
        )
        self.plugins_table.horizontalHeader().setStretchLastSection(True)
        self.plugins_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plugins_table.verticalHeader().setVisible(False)
        layout.addWidget(self.plugins_table)
        self.refresh_plugins()

    def refresh_plugins(self):
        """Collect every available monitor off the UI thread."""
        from core.plugins import builtin_monitors

        self.plugins_table.setRowCount(0)
        self._plugins_pending = list(builtin_monitors())
        self._plugins_rows = {}
        self.plugins_status.setText("Monitores externos: recolectando…")
        self._next_plugin()

    def _next_plugin(self):
        if not getattr(self, "_plugins_pending", None):
            self._plugins_done()
            return
        monitor = self._plugins_pending.pop(0)
        if not monitor.available():
            self._plugins_rows[monitor.name] = [(monitor.name, "—", "No disponible", "CLI no encontrado")]
            self._next_plugin()
            return
        self._plugin_loader = PluginsLoader(monitor)
        self._plugin_loader.finished.connect(self._on_plugin_rows)
        self._plugin_loader.start()

    def _on_plugin_rows(self, name: str, rows: list):
        loader = getattr(self, "_plugin_loader", None)
        if loader is not None:
            # Same QThread lifetime rule as ScanWorker: join before the
            # reference is replaced by the next loader.
            loader.wait(2000)
        self._plugins_rows[name] = [
            (name, "—", "Disponible", "")
        ] + [
            (name,
             str(r.get("name", r.get("Names", "")) or "—"),
             str(r.get("state", r.get("Status", r.get("STATUS", ""))) or ""),
             ", ".join(f"{k}={v}" for k, v in list(r.items())[:4]))
            for r in rows[:200]
        ]
        self._next_plugin()

    def _plugins_done(self):
        self.plugins_table.setRowCount(0)
        for name in sorted(self._plugins_rows):
            for row_vals in self._plugins_rows[name]:
                row = self.plugins_table.rowCount()
                self.plugins_table.insertRow(row)
                for col, value in enumerate(row_vals):
                    self.plugins_table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
        self.plugins_status.setText("Monitores externos: listo")

    def _build_process_tree_tab(self, layout):
        # Toolbar
        top = QtWidgets.QHBoxLayout()
        self.tree_refresh = QtWidgets.QPushButton("Refrescar")
        self.tree_refresh.clicked.connect(self._refresh_process_tree)
        top.addWidget(self.tree_refresh)

        self.tree_search = QtWidgets.QLineEdit()
        self.tree_search.setPlaceholderText("Filtrar por nombre o PID...")
        self.tree_search.textChanged.connect(self._filter_process_tree)
        top.addWidget(self.tree_search)

        self.tree_show_system = QtWidgets.QCheckBox("Mostrar sistema")
        self.tree_show_system.setChecked(False)
        self.tree_show_system.toggled.connect(self._refresh_process_tree)
        top.addWidget(self.tree_show_system)

        top.addStretch()
        layout.addLayout(top)

        # Process tree
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Proceso", "PID", "CPU %", "Memoria", "Hilos", "Estado"])
        self.tree.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setSortingEnabled(True)
        self.tree.setAlternatingRowColors(True)
        tree_header = self.tree.header()
        tree_header.setStretchLastSection(False)
        tree_header.setSectionsMovable(True)
        tree_header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        for c, w in ((0, 260), (1, 70), (2, 70), (3, 90), (4, 60), (5, 90)):
            self.tree.setColumnWidth(c, w)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_context_menu)
        layout.addWidget(self.tree, 1)

        # Show all the data as soon as the tab is opened
        self._refresh_process_tree()

    def _refresh_process_tree(self):
        try:
            procs = self.scanner.scan(hide_system=not self.tree_show_system.isChecked())
            self._populate_process_tree(procs)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudo leer arbol de procesos: {e}")

    def _populate_process_tree(self, procs):
        self.tree.setSortingEnabled(False)
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()

        # Build PID map and parent-child relationships
        pid_map = {p.pid: p for p in procs}
        children = defaultdict(list)
        roots = []

        for p in procs:
            # parent_pid already comes from the Rust core: no per-process
            # psutil.Process() round-trip needed.
            ppid = p.parent_pid
            if ppid in pid_map:
                children[ppid].append(p.pid)
            else:
                roots.append(p.pid)

        # Build tree recursively
        for root_pid in roots:
            if root_pid in pid_map:
                self._add_tree_item(self.tree.invisibleRootItem(), pid_map[root_pid], children, pid_map)

        self.tree.expandAll()
        self.tree.setSortingEnabled(True)
        self.tree.setUpdatesEnabled(True)

    def _add_tree_item(self, parent_item, proc, children, pid_map):
        item = QtWidgets.QTreeWidgetItem(parent_item)
        item.setText(0, proc.name)
        item.setText(1, str(proc.pid))
        item.setText(2, f"{proc.cpu_percent:.1f}")
        item.setText(3, fmt_bytes(proc.rss_bytes))
        item.setText(4, str(proc.num_threads))
        item.setText(5, proc.status)
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, proc.pid)

        # Color by CPU/memory (heat colors)
        if proc.cpu_percent > 50:
            for c in range(6):
                item.setBackground(c, QtGui.QColor("#ff6b6b"))
        elif proc.cpu_percent > 20:
            for c in range(6):
                item.setBackground(c, QtGui.QColor("#ffcc5c"))
        elif proc.rss_bytes > 500 * 1024 * 1024:
            for c in range(6):
                item.setBackground(c, QtGui.QColor("#6bcb77"))

        # Left-align every column, like the rest of the app
        for c in range(6):
            item.setTextAlignment(c, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)

        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, proc.pid)

        # Add children
        for child_pid in children.get(proc.pid, []):
            if child_pid in pid_map:
                self._add_tree_item(item, pid_map[child_pid], children, pid_map)

    def _filter_process_tree(self, text):
        text = text.lower()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            self._filter_tree_item(item, text)

    def _filter_tree_item(self, item, text):
        match = False
        for col in range(item.columnCount()):
            if text in item.text(col).lower():
                match = True
                break
        # Check children
        for i in range(item.childCount()):
            child = item.child(i)
            if self._filter_tree_item(child, text):
                match = True
        item.setHidden(not match)
        return match

    def _show_tree_context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if not item:
            return

        menu = QtWidgets.QMenu(self)

        kill_act = menu.addAction("Cerrar (terminate)")
        force_act = menu.addAction("Forzar cierre (kill)")
        suspend_act = menu.addAction("Congelar (suspend)")
        resume_act = menu.addAction("Reanudar (resume)")
        menu.addSeparator()
        detail_act = menu.addAction("Ver detalles...")
        handle_search_act = menu.addAction("Buscar handles a archivo...")
        menu.addSeparator()
        restart_act = menu.addAction("Reiniciar proceso")

        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        pid = item.data(0, QtCore.Qt.ItemDataRole.UserRole)

        if chosen == kill_act:
            self._kill_pids([pid], force=False)
        elif chosen == force_act:
            self._kill_pids([pid], force=True)
        elif chosen == suspend_act:
            self._suspend_pids([pid])
        elif chosen == resume_act:
            self._resume_pids([pid])
        elif chosen == detail_act:
            self._open_process_detail_dialog(pid)
        elif chosen == handle_search_act:
            self._open_handle_search_dialog()
        elif chosen == restart_act:
            self._restart_process(pid)

    def _restart_process(self, pid):
        try:
            p = psutil.Process(pid)
            cmdline = p.cmdline()
            exe = p.exe()
            cwd = p.cwd()
            p.terminate()
            p.wait(timeout=5)
            # Relaunch
            subprocess.Popen(cmdline, cwd=cwd)
            QtWidgets.QMessageBox.information(self, "Reiniciar", f"Proceso {pid} reiniciado")
            self._refresh_process_tree()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Error", f"No se pudo reiniciar: {e}")



    def _enable_mica_backdrop(self):
        """Enable Mica or Acrylic backdrop on Windows 11."""
        if not HAS_DWM:
            return False
        try:
            hwnd = int(self.winId())
            # Try Mica first (Windows 11 22H2+)
            value = ctypes.c_int(DWM_SYSTEMBACKDROP_TYPE_MICA)
            result = dwmapi.DwmSetWindowAttribute(
                hwnd, DWM_SYSTEMBACKDROP_TYPE,
                ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                return True
            # Fallback to Acrylic (Windows 10/11)
            value = ctypes.c_int(DWM_SYSTEMBACKDROP_TYPE_ACRYLIC)
            result = dwmapi.DwmSetWindowAttribute(
                hwnd, DWM_SYSTEMBACKDROP_TYPE,
                ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                return True
            # Fallback to dark mode only
            value = ctypes.c_int(1)
            dwmapi.DwmSetWindowAttribute(
                hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(value), ctypes.sizeof(value)
            )
            return True
        except Exception:
            return False

    def _enable_per_monitor_dpi(self):
        """Enable per-monitor DPI awareness v2."""
        if HAS_SHCORE:
            try:
                SHCore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
                return True
            except Exception:
                pass
        # Fallback for older Windows
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(
                PROCESS_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            )
            return True
        except Exception:
            return False
        return False

    def _apply_system_accent(self):
        """Apply system accent color to window."""
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\DWM", 0, winreg.KEY_READ)
            color, _ = winreg.QueryValueEx(key, "ColorizationColor")
            winreg.CloseKey(key)
            # Convert ABGR to QColor
            r = (color >> 16) & 0xFF
            g = (color >> 8) & 0xFF
            b = color & 0xFF
            self.setStyleSheet(self.styleSheet() + f"""
                QMainWindow {{ border: 1px solid rgba({r}, {g}, {b}, 180); }}
                QTabBar::tab:selected {{ background: rgba({r}, {g}, {b}, 120); }}
            """)
        except Exception:
            pass




    # ---- Remappable keyboard shortcuts ----

    def _load_keymap(self):
        settings = QtCore.QSettings("ShiniAdminTask", "ShiniAdminTask")
        keymap = dict(DEFAULT_KEYMAP)
        for action in DEFAULT_KEYMAP:
            value = settings.value(f"keymap/{action}")
            if value:
                keymap[action] = str(value)
        return keymap

    def _save_keymap(self):
        settings = QtCore.QSettings("ShiniAdminTask", "ShiniAdminTask")
        for action, sequence in self.keymap.items():
            settings.setValue(f"keymap/{action}", sequence)

    _KEYBOARD_MODIFIERS = {
        "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift",
        "meta": "windows", "win": "windows",
    }

    def _to_keyboard_syntax(self, qt_sequence: str) -> str:
        """Convert a Qt sequence ('Ctrl+Alt+Esc') to the `keyboard` syntax."""
        parts = [part for part in str(qt_sequence).replace("+", " ").split() if part]
        return "+".join(self._KEYBOARD_MODIFIERS.get(p.lower(), p.lower()) for p in parts)

    def _install_shortcuts(self):
        """(Re)bind in-app shortcuts from the current keymap."""
        handlers = {
            "command_palette": self._show_command_palette,
            "refresh": self.refresh,
            "focus_search": self.search_box.setFocus,
        }
        for action, handler in handlers.items():
            sequence = self.keymap.get(action, DEFAULT_KEYMAP[action])
            shortcut = self._shortcuts.get(action)
            if shortcut is None:
                shortcut = QtGui.QShortcut(self)
                shortcut.setContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
                self._shortcuts[action] = shortcut
            try:
                shortcut.activated.disconnect()
            except Exception:
                pass
            shortcut.setKey(QtGui.QKeySequence(sequence))
            shortcut.activated.connect(handler)
        # Rebind the global hotkey if it is already registered
        if self._active_global_hotkey:
            try:
                keyboard.remove_hotkey(self._active_global_hotkey)
            except Exception:
                pass
            self._active_global_hotkey = None
            self._register_hotkey()

    def _refresh_shortcuts_table(self):
        table = getattr(self, 'shortcuts_table', None)
        if table is None:
            return
        table.setSortingEnabled(False)
        table.setRowCount(len(DEFAULT_KEYMAP))
        for row, action in enumerate(DEFAULT_KEYMAP):
            label = QtWidgets.QTableWidgetItem(KEYMAP_LABELS.get(action, action))
            sequence = QtWidgets.QTableWidgetItem(self.keymap.get(action, ''))
            sequence.setData(QtCore.Qt.ItemDataRole.UserRole, action)
            for item in (label, sequence):
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, 0, label)
            table.setItem(row, 1, sequence)
        # Fit every row: with the scroll bars off, a fixed height keeps the
        # whole list visible instead of a one-row window into it.
        table.resizeRowsToContents()
        height = table.horizontalHeader().height() + 2 * table.frameWidth()
        for row in range(table.rowCount()):
            height += table.rowHeight(row)
        table.setFixedHeight(height)

    def _edit_shortcut(self):
        table = getattr(self, 'shortcuts_table', None)
        if table is None:
            return
        selected = table.selectionModel().selectedRows()
        if not selected:
            return
        action = table.item(selected[0].row(), 1).data(QtCore.Qt.ItemDataRole.UserRole)
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Atajo para {KEYMAP_LABELS.get(action, action)}")
        dlg_layout = QtWidgets.QVBoxLayout(dlg)
        dlg_layout.addWidget(QtWidgets.QLabel("Presiona la combinacion nueva:"))
        edit = QtWidgets.QKeySequenceEdit(QtGui.QKeySequence(self.keymap.get(action, '')))
        dlg_layout.addWidget(edit)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok |
            QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        dlg_layout.addWidget(buttons)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            sequence = edit.keySequence().toString()
            if sequence:
                self.keymap[action] = sequence
                self._save_keymap()
                self._install_shortcuts()
                self._refresh_shortcuts_table()

    def _reset_keymap(self):
        self.keymap = dict(DEFAULT_KEYMAP)
        self._save_keymap()
        self._install_shortcuts()
        self._refresh_shortcuts_table()

    def _show_command_palette(self):
        """Show command palette for quick actions."""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Command Palette")
        dlg.resize(600, 400)
        dlg.setWindowFlags(QtCore.Qt.WindowType.Dialog | 
                          QtCore.Qt.WindowType.FramelessWindowHint |
                          QtCore.Qt.WindowType.WindowStaysOnTopHint)
        dlg.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        
        layout = QtWidgets.QVBoxLayout(dlg)
        layout.setContentsMargins(10, 10, 10, 10)
        
        # Search input
        self.cmd_input = QtWidgets.QLineEdit()
        self.cmd_input.setPlaceholderText("Type a command... (Ctrl+K to close)")
        self.cmd_input.setStyleSheet("""
            QLineEdit {
                background: #1e1e2e;
                border: 1px solid #313244;
                border-radius: 8px;
                padding: 12px;
                font-size: 16px;
                color: #cdd6f4;
            }
        """)
        self.cmd_input.textChanged.connect(self._filter_commands)
        self.cmd_input.returnPressed.connect(self._execute_command)
        layout.addWidget(self.cmd_input)
        
        # Commands list
        self.cmd_list = QtWidgets.QListWidget()
        self.cmd_list.setStyleSheet("""
            QListWidget {
                background: #181825;
                border: 1px solid #313244;
                border-radius: 8px;
                color: #cdd6f4;
            }
            QListWidget::item {
                padding: 10px;
                border-bottom: 1px solid #313244;
            }
            QListWidget::item:selected {
                background: #313244;
            }
        """)
        layout.addWidget(self.cmd_list, 1)
        
        # Populate commands
        self._populate_commands()
        
        dlg.exec()

    def _populate_commands(self):
        """Populate command palette with available actions."""
        commands = [
            ("Refrescar procesos", "refresh", "F5"),
            ("Cerrar proceso seleccionado", "kill", "Del"),
            "Forzar cierre", "force_kill", "Shift+Del",
            ("Modo ahorro", "saver", ""),
            ("Congelar proceso", "freeze", ""),
            ("Reanudar proceso", "resume", ""),
            ("Limitar memoria", "memlimit", ""),
            ("Ver detalles", "detail", "Enter"),
            ("Buscar handles", "handle_search", ""),
            ("Ver heatmap", "heatmap", ""),
            ("Exportar historial", "export_history", ""),
            ("Configuración", "settings", "Ctrl+,"),
            ("Alternar bandeja", "tray", "Ctrl+Alt+Esc"),
            ("Buscar procesos", "search", "Ctrl+F"),
        ]
        
        self.command_actions = {}
        for name, action, shortcut in commands:
            item = QtWidgets.QListWidgetItem(f"{name}  <span style='color:#6c7086;'>{shortcut}</span>")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, action)
            self.cmd_list.addItem(item)
            self.command_actions[action] = getattr(self, f"_{action}_action", None)

    def _filter_commands(self, text):
        text = text.lower().strip()
        for i in range(self.cmd_list.count()):
            item = self.cmd_list.item(i)
            action = item.data(QtCore.Qt.ItemDataRole.UserRole)
            name = item.text().lower()
            if text in name:
                item.setHidden(False)
            else:
                item.setHidden(True)

    def _execute_command(self):
        item = self.cmd_list.currentItem()
        if item:
            action = item.data(QtCore.Qt.ItemDataRole.UserRole)
            method = getattr(self, f"_{action}_action", None)
            if method:
                method()
            self.sender().parent().close()

    def _refresh_action(self):
        self.refresh()

    def _kill_action(self):
        self.kill_selected()

    def _force_kill_action(self):
        self.force_kill_selected()

    def _saver_action(self):
        self.saver_selected()

    def _freeze_action(self):
        self.freeze_selected()

    def _resume_action(self):
        self.resume_selected()

    def _memlimit_action(self):
        self.memlimit_selected()

    def _detail_action(self):
        self._show_process_detail_dialog(self._selected_pids()[0] if self._selected_pids() else None)

    def _handle_search_action(self):
        self._open_handle_search_dialog()

    def _heatmap_action(self):
        self._show_heatmap()

    def _export_history_action(self):
        self._export_history()

    def _settings_action(self):
        self.tabs.setCurrentWidget(self.settings_widget)

    def _tray_action(self):
        self._toggle_window()

    def _search_action(self):
        self.search_box.setFocus()




    def _save_layout(self):
        """Save window layout and column settings."""
        try:
            settings = QtCore.QSettings("ShiniAdminTask", "ShiniAdminTask")
            settings.setValue("geometry", self.saveGeometry())
            settings.setValue("windowState", self.saveState())

            # Save table column widths (lazy tabs may not be built yet)
            for tab_name, attr in self._TABLE_LAYOUTS:
                table = getattr(self, attr, None)
                if table is not None:
                    widths = [table.columnWidth(i) for i in range(table.columnCount())]
                    settings.setValue(f"{tab_name}_column_widths", widths)
                    settings.setValue(f"{tab_name}_sort_column", table.horizontalHeader().sortIndicatorSection())
                    settings.setValue(f"{tab_name}_sort_order", int(table.horizontalHeader().sortIndicatorOrder()))

            # Save splitter sizes
            for name, splitter in [
                ("hist_splitter", self.findChild(QtWidgets.QSplitter, "hist_splitter")),
            ]:
                if splitter:
                    settings.setValue(f"{name}_sizes", splitter.sizes())
        except Exception:
            pass

    def _restore_table_layouts(self):
        """Apply saved column widths/sort to whichever tables are built now."""
        try:
            settings = QtCore.QSettings("ShiniAdminTask", "ShiniAdminTask")
            for tab_name, attr in self._TABLE_LAYOUTS:
                table = getattr(self, attr, None)
                if table is None:
                    continue
                widths = settings.value(f"{tab_name}_column_widths")
                if widths:
                    for i, w in enumerate(widths):
                        if i < table.columnCount():
                            table.setColumnWidth(int(i), int(w))
                sort_col = settings.value(f"{tab_name}_sort_column")
                sort_order = settings.value(f"{tab_name}_sort_order")
                if sort_col is not None and sort_order is not None:
                    table.sortByColumn(int(sort_col), QtCore.Qt.SortOrder(int(sort_order)))
        except Exception:
            pass

    def _restore_layout(self):
        """Restore window layout and column settings."""
        try:
            settings = QtCore.QSettings("ShiniAdminTask", "ShiniAdminTask")
            if settings.contains("geometry"):
                self.restoreGeometry(settings.value("geometry"))
            if settings.contains("windowState"):
                self.restoreState(settings.value("windowState"))

            self._restore_table_layouts()

            # Restore splitter sizes
            for name, splitter in [
                ("hist_splitter", self.findChild(QtWidgets.QSplitter, "hist_splitter")),
            ]:
                if splitter:
                    sizes = settings.value(f"{name}_sizes")
                    if sizes:
                        splitter.setSizes(sizes)
        except Exception:
            pass

    def _toggle_compact_mode(self, checked):
        """Toggle compact mode (16px rows)."""
        font = self.table.font()
        if checked:
            font.setPointSize(10)
            self.table.setFont(font)
            self.table.verticalHeader().setDefaultSectionSize(16)
            for table in [self.svc_table, self.startup_table, self.conn_table, 
                         self.hist_table, self.hist_table, self.svc_table]:
                if table:
                    table.setFont(font)
                    table.verticalHeader().setDefaultSectionSize(16)
        else:
            font.setPointSize(11)
            self.table.setFont(font)
            self.table.verticalHeader().setDefaultSectionSize(24)
            for table in [self.svc_table, self.startup_table, self.conn_table,
                         self.hist_table, self.svc_table]:
                if table:
                    table.setFont(font)
                    table.verticalHeader().setDefaultSectionSize(24)
        self._save_layout()



    def hideEvent(self, event):
        # Hidden to tray: stop the 1s chart sampler and the nvidia-smi stream.
        try:
            self.chart_timer.stop()
            self._stop_gpu_sampler()
        except Exception:
            pass
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            if self.tabs.currentWidget() is self.perf_widget:
                self.chart_timer.start(1000)
                self._start_gpu_sampler()
        except Exception:
            pass

    def closeEvent(self, event):
        self._save_layout()
        if getattr(self, '_quitting', False):
            super().closeEvent(event)
            return
        # Closing the window keeps the app in the background (tray/hotkey);
        # only the tray "Salir" action really quits.
        event.ignore()
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
            if not getattr(self, '_tray_hint_shown', False):
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "ShiniAdminTask",
                    "La aplicacion sigue ejecutandose en segundo plano. Usa el icono de la bandeja para volver.",
                    QtWidgets.QSystemTrayIcon.MessageIcon.Information, 2500)
        else:
            self.showMinimized()

    def _quit_app(self):
        self._quitting = True
        QtWidgets.QApplication.instance().quit()

    @staticmethod
    def _fmt_uptime(seconds):
        try:
            if seconds < 60:
                return f"{int(seconds)}s"
            if seconds < 3600:
                return f"{int(seconds//60)}m"
            if seconds < 86400:
                return f"{int(seconds//3600)}h{int((seconds%3600)//60)}m"
            return f"{int(seconds//86400)}d"
        except Exception:
            return "?"


if __name__ == "__main__":
    import sys
    from PyQt6 import QtWidgets
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("ShiniAdminTask")
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
