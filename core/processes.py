"""Process scanning and classification helpers for ShiniAdminTask."""

from __future__ import annotations

import os
import time
import sqlite3
import threading
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import json
import subprocess
import json
import struct

# D3DKMT for GPU VRAM pressure (Windows 10+)
try:
    import ctypes
    from ctypes import wintypes
    d3dkmthk = ctypes.windll.d3dkmthk
    HAS_D3DKMT = True
except Exception:
    HAS_D3DKMT = False

# LUID structure (not in wintypes)
class LUID(ctypes.Structure):
    _fields_ = [
        ("LowPart", ctypes.c_ulong),
        ("HighPart", ctypes.c_long),
    ]

# D3DKMT structures for VRAM query
class D3DKMT_QUERYSTATISTICS(ctypes.Structure):
    _fields_ = [
        ("Type", ctypes.c_int),  # D3DKMT_QUERYSTATISTICS_TYPE
        ("AdapterLuid", LUID),
        ("hAdapter", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
        ("Flags", ctypes.c_uint),
        ("QueryResult", ctypes.c_void_p),
    ]

class D3DKMT_QUERYSTATISTICS_PROCESS(ctypes.Structure):
    _fields_ = [
        ("ProcessId", wintypes.DWORD),
        ("MemoryBytes", ctypes.c_ulonglong),
        ("CommitBytes", ctypes.c_ulonglong),
        ("SharedBytes", ctypes.c_ulonglong),
        ("PagedBytes", ctypes.c_ulonglong),
        ("NonPagedBytes", ctypes.c_ulonglong),
        ("WorkingSetBytes", ctypes.c_ulonglong),
    ]

class D3DKMT_QUERYSTATISTICS_ADAPTER(ctypes.Structure):
    _fields_ = [
        ("AdapterLuid", LUID),
        ("TotalVideoMemoryBytes", ctypes.c_ulonglong),
        ("DedicatedVideoMemoryBytes", ctypes.c_ulonglong),
        ("SharedSystemMemoryBytes", ctypes.c_ulonglong),
        ("DedicatedSystemMemoryBytes", ctypes.c_ulonglong),
        ("MaxVideoMemoryBytes", ctypes.c_ulonglong),
        ("CurrentVideoMemoryBytes", ctypes.c_ulonglong),
        ("EvictionCount", ctypes.c_ulonglong),
        ("CurrentVideoMemoryBytes2", ctypes.c_ulonglong),
    ]

D3DKMT_QUERYSTATISTICS_TYPE = ctypes.c_int
D3DKMT_QUERYSTATISTICS_TYPE_PROCESS = 0
D3DKMT_QUERYSTATISTICS_TYPE_ADAPTER = 1
D3DKMT_QUERYSTATISTICS_TYPE_SEGMENT = 2
D3DKMT_QUERYSTATISTICS_TYPE_VIDEOMEMORY = 3

def _get_gpu_vram_pressure_d3dkmt():
    """Get GPU VRAM pressure via D3DKMTQueryStatistics."""
    if not HAS_D3DKMT:
        return None
    try:
        # Get adapters
        import dxgi
        # This is complex - would need dxgi or direct D3DKMT adapter enumeration
        # For now, return placeholder
        return None
    except Exception:
        return None



import psutil

# Known Windows system process names (lowercase, without .exe).
SYSTEM_NAMES = {
    "system", "registry", "smss", "csrss", "wininit", "services", "lsass",
    "svchost", "fontdrvhost", "dwm", "winlogon", "taskhostw", "sihost",
    "ctfmon", "conhost", "dllhost", "runtimebroker", "searchindexer",
    "searchhost", "startmenuexperiencehost", "shellexperiencehost",
    "applicationframehost", "textinputhost", "lockapp", "logonui",
    "userinit", "explorer", "spoolsv", "audiodg", "wudfhost", "dashost",
    "memory compression", "secure system", "system interrupts",
    "idle", "ntoskrnl", "hal", "ntkrnlpa", "msmpeng", "nissrv",
    "securityhealthservice", "securityhealthsystray", "sgrmbroker",
    "smartscreen", "widgets", "widgetservice", "phoneexperiencehost",
    "crossdeviceresume",
}

SYSTEM_USERS = {
    "nt authority\\system",
    "nt authority\\network service",
    "nt authority\\local service",
}

SYSTEM_PATH_MARKERS = ("\\windows\\", "\\system32\\", "\\syswow64\\", "\\winsxs\\")


def _classify(pid, name, exe, username) -> bool:
    if pid in (0, 4):
        return True
    low = (name or "").lower()
    if not low:
        return True
    if low in SYSTEM_NAMES:
        return True
    if low.endswith(".exe") and low[:-4] in SYSTEM_NAMES:
        return True
    u = (username or "").lower()
    if u in SYSTEM_USERS:
        return True
    if exe:
        lowpath = exe.lower()
        if any(m in lowpath for m in SYSTEM_PATH_MARKERS):
            return True
    return False


# Windows constants
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080
REALTIME_PRIORITY_CLASS = 0x00000100

IO_PRIORITY_VERY_LOW = 0
IO_PRIORITY_LOW = 1
IO_PRIORITY_NORMAL = 2
IO_PRIORITY_HIGH = 3
IO_PRIORITY_CRITICAL = 4

# Job object support (memory limits). Handles are kept alive per PID.
_JOB_HANDLES = {}


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]

MEMORY_PRIORITY_VERY_LOW = 1
MEMORY_PRIORITY_LOW = 2
MEMORY_PRIORITY_MEDIUM = 3
MEMORY_PRIORITY_BELOW_NORMAL = 4
MEMORY_PRIORITY_NORMAL = 5

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_DUP_HANDLE = 0x0040
PROCESS_SUSPEND_RESUME = 0x0800
PROCESS_TERMINATE = 0x0001
PROCESS_ALL_ACCESS = 0x1F0FFF

PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1

SystemHandleInformation = 16
SystemExtendedHandleInformation = 64

MAX_PATH = 260

# History database
_HIST_DB = None
_HIST_LOCK = threading.Lock()


def _init_history_db():
    global _HIST_DB
    if _HIST_DB is not None:
        return
    db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shini_history.db")
    _HIST_DB = sqlite3.connect(db_path, check_same_thread=False)
    _HIST_DB.execute("PRAGMA journal_mode=WAL")
    _HIST_DB.execute("PRAGMA synchronous=NORMAL")
    _HIST_DB.execute("PRAGMA cache_size=-32768")
    _HIST_DB.executescript("""
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            cpu_pct REAL,
            mem_used INTEGER,
            mem_total INTEGER,
            disk_read_bps INTEGER,
            disk_write_bps INTEGER,
            net_recv_bps INTEGER,
            net_sent_bps INTEGER,
            gpu_pct REAL,
            gpu_mem_used INTEGER,
            gpu_mem_total INTEGER,
            cpu_temp REAL,
            cpu_power REAL
        );
        CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON snapshots(ts);
        
        CREATE TABLE IF NOT EXISTS process_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_id INTEGER NOT NULL,
            pid INTEGER NOT NULL,
            name TEXT,
            cpu_pct REAL,
            mem_bytes INTEGER,
            io_read_bps INTEGER,
            io_write_bps INTEGER,
            gpu_pct REAL,
            gpu_mem_bytes INTEGER,
            FOREIGN KEY(snapshot_id) REFERENCES snapshots(id)
        );
        CREATE INDEX IF NOT EXISTS idx_ph_snap ON process_history(snapshot_id);
        CREATE INDEX IF NOT EXISTS idx_ph_pid ON process_history(pid);
    """)
    _HIST_DB.commit()


def _cleanup_old_history(days=30):
    try:
        cutoff = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
        _HIST_DB.execute("DELETE FROM snapshots WHERE ts < ?", (cutoff,))
        _HIST_DB.execute("DELETE FROM process_history WHERE snapshot_id NOT IN (SELECT id FROM snapshots)")
        _HIST_DB.commit()
    except Exception:
        pass


@dataclass(slots=True)
class ProcessInfo:
    pid: int
    name: str
    exe: str
    username: str
    status: str
    create_time: float
    cpu_percent: float
    rss_bytes: int
    vms_bytes: int
    num_threads: int
    is_system: bool
    idle: bool = False


class ProcessScanner:
    """Scans processes, classifies system vs user, tracks idle state."""

    def __init__(self, idle_cpu_threshold: float = 1.0, idle_mem_mb: float = 50.0,
                 idle_min_age_s: float = 60.0, idle_samples_needed: int = 3):
        self.idle_cpu_threshold = idle_cpu_threshold
        self.idle_mem_mb = idle_mem_mb
        self.idle_min_age_s = idle_min_age_s
        self.idle_samples_needed = idle_samples_needed
        self._cpu_history: Dict[int, List[float]] = {}
        self._meta_cache: Dict[int, Tuple[str, str, bool]] = {}

    def scan(self, hide_system: bool = True) -> List[ProcessInfo]:
        now = time.time()
        results: List[ProcessInfo] = []
        current_pids: set = set()

        attrs = ("pid", "name", "memory_info", "cpu_percent", "create_time")

        try:
            it = psutil.process_iter(attrs=attrs, ad_value=None)
        except Exception:
            it = []

        for proc in it:
            try:
                info = getattr(proc, "info", None) or {}
                pid = info.get("pid", getattr(proc, "pid", None))
                if pid is None:
                    continue
                current_pids.add(pid)

                name = info.get("name") or ""
                create_time = info.get("create_time") or 0.0

                cached = self._meta_cache.get(pid)
                if cached is not None:
                    exe, username, is_system = cached
                else:
                    exe = ""
                    username = ""
                    is_system = _classify(pid, name, exe, username)
                    self._meta_cache[pid] = (exe, username, is_system)

                if hide_system and is_system:
                    continue

                mem = info.get("memory_info")
                rss = (mem.rss if mem is not None else 0) or 0
                vms = 0
                cpu = info.get("cpu_percent")
                if cpu is None:
                    cpu = 0.0

                age = now - create_time if create_time else 0.0

                hist = self._cpu_history.get(pid)
                if hist is None:
                    hist = []
                    self._cpu_history[pid] = hist
                hist.append(cpu)
                if len(hist) > self.idle_samples_needed + 2:
                    del hist[:len(hist) - (self.idle_samples_needed + 2)]

                idle = False
                if (not is_system) and age >= self.idle_min_age_s and rss >= self.idle_mem_mb * 1024 * 1024:
                    recent = hist[-self.idle_samples_needed:]
                    if len(recent) >= self.idle_samples_needed and all(c < self.idle_cpu_threshold for c in recent):
                        idle = True

                results.append(ProcessInfo(
                    pid=pid,
                    name=name or f"<pid {pid}>",
                    exe=exe,
                    username=username,
                    status="",
                    create_time=create_time,
                    cpu_percent=cpu,
                    rss_bytes=rss,
                    vms_bytes=vms,
                    num_threads=0,
                    is_system=is_system,
                    idle=idle,
                ))
            except Exception:
                continue

        # prune caches
        for pid in list(self._cpu_history.keys()):
            if pid not in current_pids:
                del self._cpu_history[pid]
        for pid in list(self._meta_cache.keys()):
            if pid not in current_pids:
                del self._meta_cache[pid]

        try:
            results.sort(key=lambda x: x.rss_bytes, reverse=True)
        except Exception:
            pass
        return results

    @staticmethod
    def memory_summary() -> dict:
        try:
            vm = psutil.virtual_memory()
            return {"total": vm.total, "used": vm.used, "available": vm.available, "percent": vm.percent}
        except Exception:
            return {"total": 0, "used": 0, "available": 0, "percent": 0.0}

    def _record_history_snapshot(self, procs, system_stats, hardware_stats):
        try:
            _init_history_db()
            with _HIST_LOCK:
                ts = int(time.time() * 1000)
                cpu_pct = system_stats.get("percent", 0)
                mem_used = system_stats.get("used", 0)
                mem_total = system_stats.get("total", 0)

                disk_read = 0
                disk_write = 0
                net_recv = 0
                net_sent = 0
                gpu_pct = 0
                gpu_mem_used = 0
                gpu_mem_total = 0
                cpu_temp = None
                cpu_power = None

                if hardware_stats:
                    for disk in hardware_stats.get("disks", []):
                        disk_read += disk.get("read_bps", 0)
                        disk_write += disk.get("write_bps", 0)
                    for net in hardware_stats.get("network", []):
                        net_recv += net.get("recv_bps", 0)
                        net_sent += net.get("sent_bps", 0)
                    for gpu in hardware_stats.get("gpus", []):
                        gpu_pct = max(gpu_pct, gpu.get("utilization", 0))
                        gpu_mem_used += gpu.get("mem_used", 0)
                        gpu_mem_total += gpu.get("mem_total", 0)
                    for cpu in hardware_stats.get("cpus", []):
                        if cpu_temp is None and cpu.get("temperature") is not None:
                            cpu_temp = cpu["temperature"]
                        if cpu_power is None and cpu.get("power") is not None:
                            cpu_power = cpu["power"]

                cur = _HIST_DB.execute(
                    """INSERT INTO snapshots (ts, cpu_pct, mem_used, mem_total,
                       disk_read_bps, disk_write_bps, net_recv_bps, net_sent_bps,
                       gpu_pct, gpu_mem_used, gpu_mem_total, cpu_temp, cpu_power)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (ts, cpu_pct, mem_used, mem_total, disk_read, disk_write,
                     net_recv, net_sent, gpu_pct, gpu_mem_used, gpu_mem_total,
                     cpu_temp, cpu_power)
                )
                snap_id = cur.lastrowid

                top_procs = sorted(procs, key=lambda p: p.cpu_percent + (p.rss_bytes/1024/1024)*0.1, reverse=True)[:50]
                for p in top_procs:
                    _HIST_DB.execute(
                        """INSERT INTO process_history (snapshot_id, pid, name, cpu_pct, mem_bytes,
                           io_read_bps, io_write_bps, gpu_pct, gpu_mem_bytes)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        (snap_id, p.pid, p.name, p.cpu_percent, p.rss_bytes, 0, 0, 0, 0)
                    )
                _HIST_DB.commit()

                if not hasattr(self, '_last_cleanup') or (time.time() - self._last_cleanup) > 86400:
                    _cleanup_old_history(30)
                    self._last_cleanup = time.time()
        except Exception:
            pass

    @staticmethod
    def get_history_range(start_ms, end_ms, limit=1000):
        try:
            _init_history_db()
            with _HIST_LOCK:
                rows = _HIST_DB.execute(
                    """SELECT ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps,
                       net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total,
                       cpu_temp, cpu_power
                       FROM snapshots WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT ?""",
                    (start_ms, end_ms, limit)
                ).fetchall()
                return [{
                    "ts": r[0], "cpu_pct": r[1], "mem_used": r[2], "mem_total": r[3],
                    "disk_read_bps": r[4], "disk_write_bps": r[5],
                    "net_recv_bps": r[5], "net_sent_bps": r[6],
                    "gpu_pct": r[7], "gpu_mem_used": r[8], "gpu_mem_total": r[9],
                    "cpu_temp": r[10], "cpu_power": r[11]
                } for r in rows]
        except Exception:
            return []

    @staticmethod
    def get_process_history(pid, start_ms, end_ms, limit=200):
        try:
            _init_history_db()
            with _HIST_LOCK:
                rows = _HIST_DB.execute(
                    """SELECT ph.ts, ph.cpu_pct, ph.mem_bytes, ph.io_read_bps, ph.io_write_bps,
                       ph.gpu_pct, ph.gpu_mem_bytes
                       FROM process_history ph
                       JOIN snapshots s ON ph.snapshot_id = s.id
                       WHERE ph.pid = ? AND s.ts BETWEEN ? AND ?
                       ORDER BY ph.ts LIMIT ?""",
                    (pid, start_ms, end_ms, limit)
                ).fetchall()
                return [{
                    "ts": r[0], "cpu_pct": r[1], "mem_bytes": r[2],
                    "io_read_bps": r[3], "io_write_bps": r[4],
                    "gpu_pct": r[5], "gpu_mem_bytes": r[6]
                } for r in rows]
        except Exception:
            return []

    @staticmethod
    def get_busiest_processes_at(ts_ms, window_ms=60000, limit=10):
        try:
            _init_history_db()
            with _HIST_LOCK:
                snap = _HIST_DB.execute(
                    "SELECT id FROM snapshots WHERE ts <= ? ORDER BY ts DESC LIMIT 1", (ts_ms,)
                ).fetchone()
                if not snap:
                    return []
                snap_id = snap[0]
                rows = _HIST_DB.execute(
                    """SELECT pid, name, cpu_pct, mem_bytes, io_read_bps, io_write_bps, gpu_pct, gpu_mem_bytes
                       FROM process_history WHERE snapshot_id = ?
                       ORDER BY (cpu_pct + mem_bytes/1024/1024*0.1) DESC LIMIT ?""",
                    (snap_id, limit)
                ).fetchall()
                return [{
                    "pid": r[0], "name": r[1], "cpu_pct": r[2], "mem_bytes": r[3],
                    "io_read_bps": r[4], "io_write_bps": r[5],
                    "gpu_pct": r[6], "gpu_mem_bytes": r[7]
                } for r in rows]
        except Exception:
            return []

    @staticmethod
    def get_hardware():
        return HardwareTracker().sample()

    # Process control methods
    @staticmethod
    def set_priority(pid: int, priority_class: int) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            ok = kernel32.SetPriorityClass(handle, priority_class)
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "SetPriorityClass fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def get_priority(pid: int) -> Tuple[bool, int]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, 0
            cls = kernel32.GetPriorityClass(handle)
            kernel32.CloseHandle(handle)
            return True, cls
        except Exception as e:
            return False, 0

    @staticmethod
    def set_io_priority(pid: int, io_priority: int) -> Tuple[bool, str]:
        try:
            ntdll = ctypes.windll.ntdll
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            if io_priority > 2:
                kernel32.CloseHandle(handle)
                return False, "Solo VeryLow/Low/Normal permitidos"
            status = ntdll.NtSetInformationProcess(handle, 33, ctypes.byref(ctypes.c_ulong(io_priority)), ctypes.sizeof(ctypes.c_ulong))
            kernel32.CloseHandle(handle)
            if status == 0:
                return True, "OK"
            return False, f"NtSetInformationProcess status {status}"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def get_io_priority(pid: int) -> Tuple[bool, int]:
        try:
            ntdll = ctypes.windll.ntdll
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, 0
            hint = ctypes.c_ulong(0)
            status = ntdll.NtQueryInformationProcess(handle, 33, ctypes.byref(hint), ctypes.sizeof(ctypes.c_ulong), None)
            kernel32.CloseHandle(handle)
            if status == 0:
                return True, hint.value
            return False, 0
        except Exception as e:
            return False, 0

    @staticmethod
    def set_memory_priority(pid: int, memory_priority: int) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            if not (1 <= memory_priority <= 5):
                kernel32.CloseHandle(handle)
                return False, "Valor 1-5"
            class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
                _fields_ = [("MemoryPriority", ctypes.c_ulong)]
            info = MEMORY_PRIORITY_INFORMATION(memory_priority)
            ok = kernel32.SetProcessInformation(handle, 39, ctypes.byref(info), ctypes.sizeof(info))
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "SetProcessInformation fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def get_memory_priority(pid: int) -> Tuple[bool, int]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, 0
            class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
                _fields_ = [("MemoryPriority", ctypes.c_ulong)]
            info = MEMORY_PRIORITY_INFORMATION()
            ok = kernel32.GetProcessInformation(handle, 39, ctypes.byref(info), ctypes.sizeof(info))
            kernel32.CloseHandle(handle)
            if ok:
                return True, info.MemoryPriority
            return False, 0
        except Exception as e:
            return False, 0

    @staticmethod
    def set_efficiency_mode(pid: int, on: bool) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
                _fields_ = [
                    ("Version", ctypes.c_ulong),
                    ("ControlMask", ctypes.c_ulong),
                    ("StateMask", ctypes.c_ulong),
                ]
            state = PROCESS_POWER_THROTTLING_STATE(
                PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                PROCESS_POWER_THROTTLING_EXECUTION_SPEED if on else 0,
                PROCESS_POWER_THROTTLING_EXECUTION_SPEED if on else 0,
            )
            ok = kernel32.SetProcessInformation(handle, 61, ctypes.byref(state), ctypes.sizeof(state))
            if ok:
                if on:
                    kernel32.SetPriorityClass(handle, IDLE_PRIORITY_CLASS)
                else:
                    cls = kernel32.GetPriorityClass(handle)
                    if cls == IDLE_PRIORITY_CLASS:
                        kernel32.SetPriorityClass(handle, NORMAL_PRIORITY_CLASS)
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "SetProcessInformation fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def suspend_process(pid: int) -> Tuple[bool, str]:
        try:
            ntdll = ctypes.windll.ntdll
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            status = ntdll.NtSuspendProcess(handle)
            kernel32.CloseHandle(handle)
            if status == 0:
                return True, "OK"
            return False, f"NtSuspendProcess status {status}"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def resume_process(pid: int) -> Tuple[bool, str]:
        try:
            ntdll = ctypes.windll.ntdll
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
            if not handle:
                return False, "Acceso denegado"
            status = ntdll.NtResumeProcess(handle)
            kernel32.CloseHandle(handle)
            if status == 0:
                return True, "OK"
            return False, f"NtResumeProcess status {status}"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def get_affinity(pid: int) -> Tuple[bool, int]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False, 0
            process_mask = ctypes.c_size_t(0)
            system_mask = ctypes.c_size_t(0)
            ok = kernel32.GetProcessAffinityMask(
                handle, ctypes.byref(process_mask), ctypes.byref(system_mask)
            )
            kernel32.CloseHandle(handle)
            if ok:
                return True, process_mask.value
            return False, 0
        except Exception:
            return False, 0

    @staticmethod
    def set_affinity(pid: int, affinity_mask: int) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if not handle:
                return False, "Acceso denegado"
            ok = kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(affinity_mask))
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "SetProcessAffinityMask fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def terminate(pid: int, force: bool = True) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if not handle:
                return False, "Acceso denegado"
            ok = kernel32.TerminateProcess(handle, 1)
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "TerminateProcess fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def kill_process_tree(pid: int) -> Tuple[bool, str]:
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.kill()
                except Exception:
                    pass
            parent.kill()
            return True, f"Matados {len(children)+1} procesos"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def trim_working_set(pid: int) -> Tuple[bool, str]:
        try:
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            PROCESS_SET_QUOTA = 0x0100
            PROCESS_QUERY_INFORMATION = 0x0400
            handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
            if not handle:
                return False, "Acceso denegado"
            ok = psapi.EmptyWorkingSet(handle)
            kernel32.CloseHandle(handle)
            if ok:
                return True, "OK"
            return False, "EmptyWorkingSet fallo"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def limit_memory(pid: int, max_mb: int) -> Tuple[bool, str]:
        """Cap a process' committed memory with a job object."""
        try:
            if os.name != 'nt':
                return False, "Los job objects son exclusivos de Windows"
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                return False, "CreateJobObject fallo"
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x00000100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
            info.ProcessMemoryLimit = ctypes.c_size_t(max_mb * 1024 * 1024)
            if not kernel32.SetInformationJobObject(
                    job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # ExtendedLimitInformation
                kernel32.CloseHandle(job)
                return False, "SetInformationJobObject fallo"
            PROCESS_SET_QUOTA = 0x0100
            PROCESS_TERMINATE = 0x0001
            handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
            if not handle:
                kernel32.CloseHandle(job)
                return False, "Acceso denegado al proceso"
            ok = kernel32.AssignProcessToJobObject(job, handle)
            kernel32.CloseHandle(handle)
            if not ok:
                kernel32.CloseHandle(job)
                return False, "AssignProcessToJobObject fallo (el proceso ya pertenece a otro job)"
            _JOB_HANDLES[pid] = job  # keep the job alive while the process runs
            return True, "OK"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def find_file_locks(filepath: str) -> List[Tuple[int, str, str, str, str]]:
        try:
            import psutil
            results = []
            abs_path = os.path.abspath(filepath)
            for proc in psutil.process_iter(['pid', 'name', 'exe']):
                try:
                    for f in proc.open_files():
                        if os.path.abspath(f.path) == abs_path:
                            results.append((proc.pid, proc.name(), proc.exe() or '', 'File', f.mode))
                except Exception:
                    pass
            return results
        except Exception as e:
            return []

    @staticmethod
    def find_folder_locks(folderpath: str) -> List[Tuple[int, str, str, str, str]]:
        try:
            import psutil
            results = []
            abs_folder = os.path.abspath(folderpath)
            for proc in psutil.process_iter(['pid', 'name', 'exe']):
                try:
                    for f in proc.open_files():
                        if os.path.abspath(f.path).startswith(abs_folder + os.sep):
                            results.append((proc.pid, proc.name(), proc.exe() or '', 'File', f.mode))
                except Exception:
                    pass
            return results
        except Exception as e:
            return []


# Hardware sensors
def _get_wmi_hardware():
    try:
        import wmi
        c = wmi.WMI()
        cpu_temps = []
        try:
            for sensor in c.MSAcpi_ThermalZoneTemperature():
                temp_k = sensor.CurrentTemperature / 10.0
                temp_c = temp_k - 273.15
                if 0 < temp_c < 150:
                    cpu_temps.append(temp_c)
        except Exception:
            pass
        disks = []
        for disk in c.Win32_DiskDrive():
            smart = {}
            try:
                for attr in c.ExecQuery(f"SELECT * FROM MSStorageDriver_FailurePredictData WHERE InstanceName='{disk.DeviceID}'"):
                    smart["predict_failure"] = attr.PredictFailure
                    smart["reason"] = attr.Reason
            except Exception:
                pass
            disks.append({
                "device_id": disk.DeviceID,
                "model": disk.Model,
                "size": int(disk.Size) if disk.Size else 0,
                "smart": smart,
                "interface": disk.InterfaceType,
            })
        gpus = []
        for gpu in c.Win32_VideoController():
            gpus.append({
                "name": gpu.Name,
                "adapter_ram": int(gpu.AdapterRAM) if gpu.AdapterRAM else 0,
                "driver_version": gpu.DriverVersion,
                "status": gpu.Status,
            })
        return {"cpu_temps": cpu_temps, "disks": disks, "gpus": gpus}
    except Exception:
        return None


def _get_ohm_hardware():
    try:
        import wmi
        c = wmi.WMI(namespace="root/OpenHardwareMonitor")
        sensors = []
        for s in c.Sensor():
            sensors.append({
                "name": s.Name,
                "type": s.SensorType,
                "value": s.Value,
                "min": s.Min,
                "max": s.Max,
                "parent": s.Parent,
            })
        cpus = []
        gpus = []
        motherboard = []
        disks = []
        for s in sensors:
            if s["type"] == "Temperature":
                if "cpu" in s["parent"].lower() or "core" in s["name"].lower():
                    cpus.append({"name": s["name"], "temp": s["value"], "max": s["max"]})
                elif "gpu" in s["parent"].lower():
                    gpus.append({"name": s["name"], "temp": s["value"], "max": s["max"]})
                else:
                    motherboard.append({"name": s["name"], "temp": s["value"], "max": s["max"]})
            elif s["type"] == "Power":
                if "cpu" in s["parent"].lower():
                    if cpus:
                        cpus[-1]["power"] = s["value"]
                elif "gpu" in s["parent"].lower():
                    if gpus:
                        gpus[-1]["power"] = s["value"]
            elif s["type"] == "Load":
                if "cpu" in s["parent"].lower():
                    if cpus:
                        cpus[-1]["load"] = s["value"]
                elif "gpu" in s["parent"].lower():
                    if gpus:
                        gpus[-1]["load"] = s["value"]
            elif s["type"] == "Clock":
                if "cpu" in s["parent"].lower():
                    if cpus:
                        cpus[-1]["clock"] = s["value"]
                elif "gpu" in s["parent"].lower():
                    if gpus:
                        gpus[-1]["clock"] = s["value"]
            elif s["type"] == "Fan":
                motherboard.append({"name": s["name"], "rpm": s["value"]})
        return {"cpus": cpus, "gpus": gpus, "motherboard": motherboard, "disks": disks}
    except Exception:
        return None


def _get_nvidia_smi():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,temperature.gpu,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,power.limit,clocks.gr,clocks.mem",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3
        )
        if result.returncode == 0:
            gpus = []
            for line in result.stdout.strip().split(b"\n"):
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 10:
                    gpus.append({
                        "index": int(parts[0]),
                        "name": parts[1],
                        "temp": float(parts[2]) if parts[2] else None,
                        "load": float(parts[3]) if parts[3] else None,
                        "mem_load": float(parts[4]) if parts[4] else None,
                        "mem_used_mb": float(parts[5]) if parts[5] else None,
                        "mem_total_mb": float(parts[6]) if parts[6] else None,
                        "power_w": float(parts[7]) if parts[7] else None,
                        "power_limit_w": float(parts[8]) if parts[8] else None,
                        "clock_gr": float(parts[9]) if parts[9] else None,
                        "clock_mem": float(parts[10]) if parts[10] else None,
                    })
            return gpus
    except Exception:
        return None
    return None


_DISK_NAMES_CACHE = None


def get_physical_disk_names() -> Dict[str, str]:
    """Map psutil per-disk identifiers to human names, cached.

    Windows: Win32_DiskDrive model by index (PhysicalDriveN).
    Linux: /sys/block/<dev>/device/model for whole block devices.
    May be slow on first call (WMI); call from a worker thread.
    """
    global _DISK_NAMES_CACHE
    if _DISK_NAMES_CACHE is not None:
        return _DISK_NAMES_CACHE
    names: Dict[str, str] = {}
    if os.name == 'nt':
        try:
            import wmi
            for disk in wmi.WMI().Win32_DiskDrive():
                index = getattr(disk, 'Index', None)
                model = (getattr(disk, 'Model', '') or '').strip()
                if index is not None and model:
                    names[f'PhysicalDrive{int(index)}'] = model
        except Exception:
            pass
    else:
        try:
            for entry in os.listdir('/sys/block'):
                if entry.startswith(('loop', 'ram', 'zram')):
                    continue
                model = ''
                for candidate in (f'/sys/block/{entry}/device/model',
                                  f'/sys/block/{entry}/device/name'):
                    try:
                        with open(candidate, 'r', encoding='utf-8', errors='replace') as f:
                            model = f.read().strip()
                        if model:
                            break
                    except OSError:
                        continue
                names[entry] = model or entry
        except Exception:
            pass
    _DISK_NAMES_CACHE = names
    return names


def _get_disk_smart():
    try:
        result = subprocess.run(
            ["smartctl", "--scan-open"],
            capture_output=True, text=True, timeout=5
        )
        disks = []
        for line in result.stdout.strip().split(b"\n"):
            if line and not line.startswith('#'):
                parts = line.split()
                if len(parts) >= 3:
                    device = parts[0]
                    try:
                        smart = subprocess.run(
                            ["smartctl", "-A", device],
                            capture_output=True, text=True, timeout=5
                        )
                        attrs = {}
                        for l in smart.stdout.split(b"\n"):
                            if l.strip() and not l.startswith('ID#') and not l.startswith('==='):
                                p = l.split()
                                if len(p) >= 10:
                                    attrs[p[1]] = {"raw": p[9], "value": p[3], "worst": p[4], "thresh": p[5]}
                        disks.append({"device": device, "type": parts[2], "attrs": attrs})
                    except Exception:
                        pass
        return disks
    except Exception:
        return None


class HardwareTracker:
    def __init__(self):
        self._last_update = 0
        self._cache = None
        self._ohm_available = None
        self._nvme_cache = {}
        self._battery_cache = {}
        self._thermal_throttle_cache = {}

    def sample(self):
        now = time.time()
        if now - self._last_update < 2.0 and self._cache:
            return self._cache
        self._last_update = now
        ohm = _get_ohm_hardware()
        if ohm:
            self._ohm_available = True
            self._cache = self._format_ohm(ohm)
            # Enhance with additional sensors
            self._cache = self._enhance_with_advanced_sensors(self._cache)
            return self._cache
        elif self._ohm_available is None:
            self._ohm_available = False
        wmi_data = _get_wmi_hardware()
        nvidia = _get_nvidia_smi()
        self._cache = self._format_wmi_nvidia(wmi_data, nvidia)
        # Enhance with additional sensors
        self._cache = self._enhance_with_advanced_sensors(self._cache)
        return self._cache

    def _enhance_with_advanced_sensors(self, hw):
        """Add NVMe SMART, battery, thermal throttling, fan curves to hardware data."""
        try:
            # NVMe SMART
            nvme_data = self._get_nvme_smart()
            if nvme_data:
                for disk in hw.get("disks", []):
                    for nvme in nvme_data:
                        if nvme.get("model", "").lower() in disk.get("name", "").lower() or                            nvme.get("device", "").lower() in disk.get("device_id", "").lower():
                            disk.update(nvme)
                            break
                # Add any NVMe not matched
                for nvme in nvme_data:
                    if not any(nvme.get("model", "").lower() in d.get("name", "").lower() for d in hw.get("disks", [])):
                        hw.setdefault("disks", []).append(nvme)

            # Battery info
            battery = self._get_battery_info()
            if battery:
                hw["battery"] = battery

            # Thermal throttling detection
            thermal = self._check_thermal_throttling()
            if thermal:
                hw["thermal_throttling"] = thermal

            # Fan curves (if OHM available)
            if self._ohm_available:
                fans = self._get_fan_curves()
                if fans:
                    hw.setdefault("fans", []).extend(fans)

        except Exception:
            pass
        return hw

    def _get_nvme_smart(self):
        """Get NVMe SMART data via WMI and nvme-cli."""
        disks = []
        try:
            import wmi
            c = wmi.WMI()
            for disk in c.Win32_DiskDrive():
                if "NVMe" in disk.InterfaceType or "NVMe" in disk.Model:
                    smart = {}
                    try:
                        for attr in c.ExecQuery(f"SELECT * FROM MSStorageDriver_FailurePredictData WHERE InstanceName='{disk.DeviceID}'"):
                            smart["predict_failure"] = attr.PredictFailure
                            smart["reason"] = attr.Reason
                    except Exception:
                        pass
                    # Try nvme-cli for detailed SMART
                    try:
                        result = subprocess.run(
                            ["nvme", "smart-log", disk.DeviceID.replace("\\.\\", "\\\\.\\\\")],
                            capture_output=True, text=True, timeout=5
                        )
                        if result.returncode == 0:
                            for line in result.stdout.split(b"\r\n"):

                                if ':' in line:
                                    k, v = line.split(':', 1)
                                    smart[k.strip().lower().replace(' ', '_')] = v.strip()
                    except Exception:
                        pass
                    disks.append({
                        "name": disk.Model,
                        "device": disk.DeviceID,
                        "size": int(disk.Size) if disk.Size else 0,
                        "interface": disk.InterfaceType,
                        "smart": smart,
                        "nvme": True,
                    })
        except Exception:
            pass
        return disks

    def _get_battery_info(self):
        """Get battery wear, cycles, voltage via WMI."""
        try:
            import wmi
            c = wmi.WMI()
            for bat in c.Win32_Battery():
                return {
                    "design_capacity": getattr(bat, 'DesignCapacity', None),
                    "full_charge_capacity": getattr(bat, 'FullChargeCapacity', None),
                    "cycle_count": getattr(bat, 'CycleCount', None),
                    "voltage": getattr(bat, 'DesignVoltage', None),
                    "chemistry": getattr(bat, 'Chemistry', None),
                    "wear_percent": None,
                    "estimated_runtime": getattr(bat, 'EstimatedRunTime', None),
                }
        except Exception:
            pass
        return None

    def _check_thermal_throttling(self):
        """Detect CPU/GPU thermal throttling."""
        throttling = {"cpu": False, "gpu": False, "details": []}
        try:
            import wmi
            c = wmi.WMI()
            # Check CPU thermal throttling via MSAcpi_ThermalZoneTemperature
            for sensor in c.MSAcpi_ThermalZoneTemperature():
                temp_k = sensor.CurrentTemperature / 10.0
                temp_c = temp_k - 273.15
                if temp_c > 95:  # Throttling typically starts around 95-100C
                    throttling["cpu"] = True
                    throttling["details"].append(f"CPU thermal zone: {temp_c:.1f}C")
            # GPU throttling via OHM or nvidia-smi
            # This would be checked in the OHM/nvidia-smi parsing
        except Exception:
            pass
        return throttling if (throttling["cpu"] or throttling["gpu"]) else None

    def _get_fan_curves(self):
        """Get fan curve info from OHM."""
        # This would be extracted from OHM sensors of type "Fan"
        return None

    @staticmethod

    def _format_ohm(self, ohm):
        cpus = []
        for cpu in ohm.get("cpus", []):
            cpus.append({
                "name": cpu.get("name", "Core"),
                "temperature": cpu.get("temp"),
                "load": cpu.get("load"),
                "clock": cpu.get("clock"),
                "power": cpu.get("power"),
                "max_temp": cpu.get("max"),
            })
        gpus = []
        for gpu in ohm.get("gpus", []):
            gpus.append({
                "name": gpu.get("name", "GPU"),
                "temperature": gpu.get("temp"),
                "load": gpu.get("load"),
                "clock": gpu.get("clock"),
                "power": gpu.get("power"),
                "max_temp": gpu.get("max"),
            })
        disks = []
        for disk in ohm.get("disks", []):
            disks.append({
                "name": disk.get("name", "Disk"),
                "temperature": disk.get("temp"),
            })
        return {
            "cpus": cpus,
            "gpus": gpus,
            "disks": disks,
            "motherboard": ohm.get("motherboard", []),
            "source": "OpenHardwareMonitor"
        }

    def _get_gpu_vram_pressure(self):
        """Get GPU VRAM pressure via multiple sources."""
        # Try D3DKMT first (most accurate for dedicated GPU memory)
        d3dkmt = _get_gpu_vram_pressure_d3dkmt()
        if d3dkmt:
            return d3dkmt
        # Fallback to nvidia-smi
        nvidia = _get_nvidia_smi()
        if nvidia:
            gpus = []
            for gpu in nvidia:
                gpus.append({
                    "name": gpu.get("name", "NVIDIA GPU"),
                    "vram_used_mb": gpu.get("mem_used_mb", 0),
                    "vram_total_mb": gpu.get("mem_total_mb", 0),
                    "vram_pressure_pct": (gpu.get("mem_used_mb", 0) / gpu.get("mem_total_mb", 1)) * 100 if gpu.get("mem_total_mb", 0) else 0,
                    "load": gpu.get("load"),
                    "mem_load": gpu.get("mem_load"),
                })
            return {"gpus": gpus}
        # Fallback to WMI
        return None

    def _get_gpu_vram_pressure(self):
        """Get GPU VRAM pressure via multiple sources."""
        # Try D3DKMT first (most accurate for dedicated GPU memory)
        d3dkmt = _get_gpu_vram_pressure_d3dkmt()
        if d3dkmt:
            return d3dkmt
        # Fallback to nvidia-smi
        nvidia = _get_nvidia_smi()
        if nvidia:
            gpus = []
            for gpu in nvidia:
                gpus.append({
                    "name": gpu.get("name", "NVIDIA GPU"),
                    "vram_used_mb": gpu.get("mem_used_mb", 0),
                    "vram_total_mb": gpu.get("mem_total_mb", 0),
                    "vram_pressure_pct": (gpu.get("mem_used_mb", 0) / gpu.get("mem_total_mb", 1)) * 100 if gpu.get("mem_total_mb", 0) else 0,
                    "load": gpu.get("load"),
                    "mem_load": gpu.get("mem_load"),
                })
            return {"gpus": gpus}
        # Fallback to WMI
        return None

    def _format_wmi_nvidia(self, wmi_data, nvidia):
        cpus = []
        if wmi_data and wmi_data.get("cpu_temps"):
            for i, temp in enumerate(wmi_data["cpu_temps"]):
                cpus.append({"name": f"CPU Core {i}", "temperature": temp})
        gpus = []
        if nvidia:
            for gpu in nvidia:
                gpus.append({
                    "name": gpu.get("name", "NVIDIA GPU"),
                    "temperature": gpu.get("temp"),
                    "load": gpu.get("load"),
                    "mem_load": gpu.get("mem_load"),
                    "mem_used": gpu.get("mem_used_mb", 0) * 1024 * 1024,
                    "mem_total": gpu.get("mem_total_mb", 0) * 1024 * 1024,
                    "power": gpu.get("power_w"),
                    "power_limit": gpu.get("power_limit_w"),
                    "clock_gr": gpu.get("clock_gr"),
                    "clock_mem": gpu.get("clock_mem"),
                })
        elif wmi_data and wmi_data.get("gpus"):
            for gpu in wmi_data["gpus"]:
                gpus.append({
                    "name": gpu.get("name", "GPU"),
                    "mem_total": gpu.get("adapter_ram", 0),
                })
        disks = []
        if wmi_data and wmi_data.get("disks"):
            for disk in wmi_data["disks"]:
                disks.append({
                    "name": disk.get("model", "Disk"),
                    "size": disk.get("size", 0),
                    "smart": disk.get("smart", {}),
                })
        return {
            "cpus": cpus,
            "gpus": gpus,
            "disks": disks,
            "source": "WMI+nvidia-smi"
        }


# Leak detection
import collections
_LEAK_TRACKER = {"handles": collections.defaultdict(list), "processes": collections.defaultdict(list)}
_LEAK_WINDOW = 300

def check_leaks(procs):
    now = time.time()
    results = {"handle_leaks": [], "process_leaks": []}
    for p in procs:
        _LEAK_TRACKER["handles"][p.pid].append((now, p.num_threads))
        if len(_LEAK_TRACKER["handles"][p.pid]) > 10:
            _LEAK_TRACKER["handles"][p.pid] = _LEAK_TRACKER["handles"][p.pid][-10:]
        handles = _LEAK_TRACKER["handles"][p.pid]
        if len(handles) >= 5:
            first_t, first_h = handles[0]
            last_t, last_h = handles[-1]
            if last_h > first_h * 1.5 and (last_t - first_t) > 60:
                results["handle_leaks"].append({
                    "pid": p.pid, "name": p.name,
                    "handles_start": first_h, "handles_now": last_h,
                    "duration_s": last_t - first_t
                })
    return results


# Task Manager replacement
TM_REG_KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\taskmgr.exe"

def register_as_task_manager():
    try:
        exe_path = os.path.abspath(sys.argv[0])
        if exe_path.endswith('.py'):
            exe_path = f'"{sys.executable}" "{exe_path}"'
        else:
            exe_path = f'"{exe_path}"'
        import winreg
        key = winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, TM_REG_KEY)
        winreg.SetValueEx(key, "Debugger", 0, winreg.REG_SZ, exe_path)
        winreg.CloseKey(key)
        return True, "Registrado como Task Manager. Ctrl+Shift+Esc abrira ShiniAdminTask."
    except Exception as e:
        return False, f"Error (requiere admin): {e}"

def unregister_as_task_manager():
    try:
        import winreg
        winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, TM_REG_KEY)
        return True, "Desregistrado."
    except FileNotFoundError:
        return True, "Ya no estaba registrado."
    except Exception as e:
        return False, f"Error: {e}"

def is_registered_as_task_manager():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TM_REG_KEY, 0, winreg.KEY_READ)
        val, _ = winreg.QueryValueEx(key, "Debugger")
        winreg.CloseKey(key)
        return True, val
    except FileNotFoundError:
        return False, ""
    except Exception:
        return False, ""

# Auto-updater
import urllib.request
import hashlib

UPDATE_URL = "https://api.github.com/repos/USER/ShiniAdminTask/releases/latest"
CURRENT_VERSION = "1.0.0"

def check_for_updates():
    try:
        req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": "ShiniAdminTask"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        latest = data.get("tag_name", "").lstrip("v")
        if _version_gt(latest, CURRENT_VERSION):
            assets = data.get("assets", [])
            exe_asset = next((a for a in assets if a["name"].endswith(".exe")), None)
            if exe_asset:
                return {
                    "available": True,
                    "version": latest,
                    "notes": data.get("body", ""),
                    "download_url": exe_asset["browser_download_url"],
                    "size": exe_asset["size"]
                }
    except Exception:
        pass
    return {"available": False}

def _version_gt(v1, v2):
    def parse(v):
        return tuple(map(int, v.split('.')[:3]))
    return parse(v1) > parse(v2)

def download_and_install_update(url, expected_sha256=None):
    try:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.exe', delete=False) as f:
            path = f.name
        urllib.request.urlretrieve(url, path)
        if expected_sha256:
            with open(path, 'rb') as f:
                actual = hashlib.sha256(f.read()).hexdigest()
            if actual != expected_sha256:
                os.unlink(path)
                return False, "Checksum mismatch"
        subprocess.Popen([path, "/SILENT", "/NORESTART"], shell=True)
        return True, "Actualizacion descargada e iniciada"
    except Exception as e:
        return False, str(e)


# MCP Server
import asyncio

_mcp_server = None
_mcp_thread = None
_mcp_loop = None

class MCPServer:
    def __init__(self, scanner):
        self.scanner = scanner
        self.tools = {
            "list_processes": self._list_processes,
            "get_process": self._get_process,
            "get_system_stats": self._get_system_stats,
            "get_hardware": self._get_hardware,
            "get_history": self._get_history,
            "get_busiest_at": self._get_busiest_at,
            "find_file_locks": self._find_file_locks,
            "get_connections": self._get_connections,
            "natural_language_query": self._natural_language_query,
            "get_anomalies": self._get_anomalies,
            "get_process_tree": self._get_process_tree,
            "compare_snapshots": self._compare_snapshots,
        }
        # Anomaly detection state
        self._anomaly_history = []
        self._anomaly_model = None

    async def _natural_language_query(self, params):
        """Process natural language query about system state."""
        query = params.get("query", "").lower()
        if not query:
            return {"error": "Query required"}

        # Simple intent classification
        if any(w in query for w in ["slow", "lento", "ralentiza"]):
            return await self._analyze_slowness()
        elif any(w in query for w in ["memoria", "ram", "memory"]):
            return await self._analyze_memory()
        elif any(w in query for w in ["cpu", "procesador", "processor"]):
            return await self._analyze_cpu()
        elif any(w in query for w in ["disco", "disk", "almacenamiento"]):
            return await self._analyze_disk()
        elif any(w in query for w in ["red", "network", "internet"]):
            return await self._analyze_network()
        elif any(w in query for w in ["calor", "temperatura", "temperature", "caliente", "hot"]):
            return await self._analyze_temperature()
        else:
            # General status
            return await self._get_general_status()

    async def _analyze_slowness(self):
        """Analyze why system might be slow."""
        procs = self.scanner.scan(hide_system=True)
        mem = self.scanner.memory_summary()
        hw = self.scanner.get_hardware()

        # Find top CPU consumers
        top_cpu = sorted(procs, key=lambda p: p.cpu_percent, reverse=True)[:5]
        # Find top memory consumers
        top_mem = sorted(procs, key=lambda p: p.rss_bytes, reverse=True)[:5]

        # Check for thermal throttling
        thermal = None
        hw = self.scanner.get_hardware()
        if hw.get("thermal_throttling"):
            thermal = hw["thermal_throttling"]

        return {
            "analysis": "system_slowness",
            "memory_usage_pct": mem.get("percent", 0),
            "top_cpu_processes": [{"pid": p.pid, "name": p.name, "cpu_pct": p.cpu_percent} for p in top_cpu],
            "top_memory_processes": [{"pid": p.pid, "name": p.name, "mem_mb": p.rss_bytes/1024/1024} for p in top_mem],
            "thermal_throttling": thermal,
            "recommendations": self._generate_slowness_recommendations(mem, top_cpu, top_mem, thermal),
        }

    def _generate_slowness_recommendations(self, mem, top_cpu, top_mem, thermal):
        recs = []
        if mem.get("percent", 0) > 85:
            recs.append("Memoria alta (>85%): considerar cerrar aplicaciones o agregar RAM")
        if top_cpu and top_cpu[0].cpu_percent > 80:
            recs.append(f"Proceso {top_cpu[0].name} (PID {top_cpu[0].pid}) usa {top_cpu[0].cpu_percent:.1f}% CPU")
        if thermal and thermal.get("cpu"):
            recs.append("Throttling térmico detectado: limpiar ventiladores o mejorar refrigeración")
        if not recs:
            recs.append("Sistema dentro de parámetros normales")
        return recs

    async def _analyze_memory(self):
        mem = self.scanner.memory_summary()
        procs = self.scanner.scan(hide_system=True)
        top_mem = sorted(procs, key=lambda p: p.rss_bytes, reverse=True)[:10]
        return {
            "analysis": "memory_usage",
            "total_mb": mem.get("total", 0) / 1024 / 1024,
            "used_mb": mem.get("used", 0) / 1024 / 1024,
            "available_mb": mem.get("available", 0) / 1024 / 1024,
            "percent": mem.get("percent", 0),
            "top_processes": [{"pid": p.pid, "name": p.name, "mem_mb": p.rss_bytes/1024/1024} for p in top_mem],
        }

    async def _analyze_cpu(self):
        procs = self.scanner.scan(hide_system=True)
        top_cpu = sorted(procs, key=lambda p: p.cpu_percent, reverse=True)[:10]
        hw = self.scanner.get_hardware()
        return {
            "analysis": "cpu_usage",
            "top_processes": [{"pid": p.pid, "name": p.name, "cpu_pct": p.cpu_percent} for p in top_cpu],
            "cpu_temp": hw.get("cpus", [{}])[0].get("temperature") if hw.get("cpus") else None,
            "cpu_power": hw.get("cpus", [{}])[0].get("power") if hw.get("cpus") else None,
        }

    async def _analyze_disk(self):
        hw = self.scanner.get_hardware()
        disks = hw.get("disks", [])
        return {
            "analysis": "disk_usage",
            "disks": [{
                "name": d.get("name"),
                "size_gb": d.get("size", 0) / 1024 / 1024 / 1024,
                "temperature": d.get("temperature"),
                "smart": d.get("smart"),
            } for d in disks],
        }

    async def _analyze_network(self):
        import psutil
        conns = []
        for c in psutil.net_connections(kind='inet'):
            if c.pid:
                try:
                    p = psutil.Process(c.pid)
                    pname = p.name()
                except:
                    pname = str(c.pid)
                conns.append({
                    "proto": "TCP" if c.type == 1 else "UDP",
                    "laddr": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "",
                    "raddr": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "",
                    "status": c.status,
                    "pid": c.pid,
                    "process": pname,
                })
        return {"analysis": "network_connections", "connections": conns[:20]}

    async def _analyze_temperature(self):
        hw = self.scanner.get_hardware()
        return {
            "analysis": "temperature",
            "cpus": hw.get("cpus", []),
            "gpus": hw.get("gpus", []),
            "disks": hw.get("disks", []),
            "thermal_throttling": hw.get("thermal_throttling"),
        }

    async def _get_general_status(self):
        mem = self.scanner.memory_summary()
        procs = self.scanner.scan(hide_system=True)
        return {
            "analysis": "general_status",
            "process_count": len(procs),
            "cpu_pct": sum(p.cpu_percent for p in procs),
            "mem_pct": mem.get("percent", 0),
            "uptime_hours": (time.time() - psutil.boot_time()) / 3600,
        }

    async def _get_anomalies(self, params):
        """Detect anomalies in system behavior using simple statistical analysis."""
        lookback_hours = params.get("hours", 24)
        end = int(time.time() * 1000)
        start = end - lookback_hours * 3600000

        history = self.scanner.get_history_range(start, end, 1000)
        if len(history) < 10:
            return {"anomalies": [], "message": "Insufficient history data"}

        import statistics
        cpu_values = [d["cpu_pct"] for d in history if "cpu_pct" in d]
        mem_values = [d["mem_used"]/d["mem_total"]*100 for d in history if d.get("mem_total", 0) > 0]

        anomalies = []
        if len(cpu_values) > 5:
            mean_cpu = statistics.mean(cpu_values)
            stdev_cpu = statistics.stdev(cpu_values) if len(cpu_values) > 1 else 0
            for i, val in enumerate(cpu_values):
                if stdev_cpu > 0 and abs(val - mean_cpu) > 2 * stdev_cpu:
                    anomalies.append({
                        "type": "cpu_spike",
                        "timestamp": history[i]["ts"],
                        "value": cpu_values[i],
                        "mean": mean_cpu,
                        "stddev": stdev_cpu,
                        "severity": "high" if abs(cpu_values[i] - mean_cpu) > 3 * stdev_cpu else "medium",
                    })

        if len(mem_values) > 5:
            mean_mem = statistics.mean(mem_values)
            stdev_mem = statistics.stdev(mem_values) if len(mem_values) > 1 else 0
            for i, val in enumerate(mem_values):
                if stdev_mem > 0 and abs(val - mean_mem) > 2 * stdev_mem:
                    anomalies.append({
                        "type": "memory_spike",
                        "timestamp": history[i]["ts"],
                        "value": mem_values[i],
                        "mean": mean_mem,
                        "stddev": stdev_mem,
                        "severity": "high" if abs(mem_values[i] - mean_mem) > 3 * stdev_mem else "medium",
                    })

        return {
            "anomalies": anomalies,
            "period_hours": lookback_hours,
            "data_points": len(history),
        }

    async def _get_process_tree(self, params):
        """Get process tree with hierarchy."""
        procs = self.scanner.scan(hide_system=False)
        # Build tree
        pid_map = {p.pid: p for p in procs}
        children = defaultdict(list)
        roots = []

        for p in procs:
            try:
                parent = psutil.Process(p.pid)
                ppid = parent.ppid()
                if ppid in pid_map:
                    children[ppid].append(p.pid)
                else:
                    roots.append(p.pid)
            except:
                roots.append(p.pid)

        def build_tree(pid):
            p = pid_map.get(pid)
            if not p:
                return None
            node = {
                "pid": p.pid,
                "name": p.name,
                "cpu_pct": p.cpu_percent,
                "mem_mb": p.rss_bytes / 1024 / 1024,
                "children": [build_tree(c) for c in children.get(pid, [])],
            }
            return node

        return {"trees": [build_tree(r) for r in roots]}

    async def _compare_snapshots(self, params):
        """Compare two history snapshots."""
        ts1 = params.get("ts1")
        ts2 = params.get("ts2")
        if not ts1 or not ts2:
            return {"error": "Both ts1 and ts2 required"}

        snap1 = self.scanner.get_busiest_processes_at(ts1, 60000, 20)
        snap2 = self.scanner.get_busiest_processes_at(ts2, 60000, 20)

        # Create maps for comparison
        map1 = {p["pid"]: p for p in snap1}
        map2 = {p["pid"]: p for p in snap2}

        all_pids = set(map1.keys()) | set(map2.keys())
        diff = []

        for pid in all_pids:
            p1 = map1.get(pid)
            p2 = map2.get(pid)
            if p1 and not p2:
                diff.append({"pid": pid, "name": p1["name"], "change": "terminated", "cpu_pct": p1.get("cpu_pct", 0), "mem_mb": p1.get("mem_bytes", 0)/1024/1024})
            elif not p1 and p2:
                diff.append({"pid": pid, "name": p2["name"], "change": "started", "cpu_pct": p2.get("cpu_pct", 0), "mem_mb": p2.get("mem_bytes", 0)/1024/1024})
            elif p1 and p2:
                cpu_diff = p2.get("cpu_pct", 0) - p1.get("cpu_pct", 0)
                mem_diff = p2.get("mem_bytes", 0) - p1.get("mem_bytes", 0)
                if abs(cpu_diff) > 1 or abs(mem_diff) > 10*1024*1024:
                    diff.append({
                        "pid": pid, "name": p2["name"],
                        "cpu_diff": cpu_diff,
                        "mem_diff_mb": mem_diff / 1024 / 1024,
                        "change": "modified",
                    })

        return {
            "ts1": ts1, "ts2": ts2,
            "differences": diff,
            "summary": {
                "new_processes": len([d for d in diff if d["change"] == "started"]),
                "terminated_processes": len([d for d in diff if d["change"] == "terminated"]),
                "modified_processes": len([d for d in diff if d["change"] == "modified"]),
            }
        }



    async def handle_request(self, method, params):
        if method in self.tools:
            return await self.tools[method](params)
        raise ValueError(f"Unknown method: {method}")

    async def _list_processes(self, params):
        hide_system = params.get("hide_system", True)
        procs = self.scanner.scan(hide_system=hide_system)
        return [{"pid": p.pid, "name": p.name, "cpu_pct": p.cpu_percent,
                 "mem_mb": p.rss_bytes/1024/1024, "idle": p.idle} for p in procs]

    async def _get_process(self, params):
        pid = params.get("pid")
        procs = self.scanner.scan(hide_system=False)
        for p in procs:
            if p.pid == pid:
                return {"pid": p.pid, "name": p.name, "exe": p.exe, "username": p.username,
                        "cpu_pct": p.cpu_percent, "mem_mb": p.rss_bytes/1024/1024,
                        "threads": p.num_threads, "status": p.status, "idle": p.idle}
        return {"error": "Not found"}

    async def _get_system_stats(self, params):
        return self.scanner.memory_summary()

    async def _get_hardware(self, params):
        return HardwareTracker().sample()

    async def _get_history(self, params):
        start = params.get("start_ms", int((time.time()-3600)*1000))
        end = params.get("end_ms", int(time.time()*1000))
        return ProcessScanner.get_history_range(start, end, params.get("limit", 100))

    async def _get_busiest_at(self, params):
        ts = params.get("ts_ms", int(time.time()*1000))
        return ProcessScanner.get_busiest_processes_at(ts, params.get("window_ms", 60000))

    async def _find_file_locks(self, params):
        path = params.get("path")
        if not path:
            return {"error": "path required"}
        return {"locks": self.scanner.find_file_locks(path)}

    async def _get_connections(self, params):
        import psutil
        conns = []
        for c in psutil.net_connections(kind='inet'):
            if c.pid:
                try:
                    p = psutil.Process(c.pid)
                    pname = p.name()
                except:
                    pname = str(c.pid)
                conns.append({
                    "proto": "TCP" if c.type == 1 else "UDP",
                    "laddr": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "",
                    "raddr": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "",
                    "status": c.status,
                    "pid": c.pid,
                    "process": pname
                })
        return {"connections": conns}


def start_mcp_server(scanner, port=9876):
    global _mcp_server, _mcp_thread, _mcp_loop
    if _mcp_server is not None:
        return False, "Already running"
    _mcp_server = MCPServer(scanner)
    def run_server():
        global _mcp_loop
        _mcp_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_mcp_loop)
        from aiohttp import web
        async def handle_mcp(request):
            data = await request.json()
            method = data.get("method")
            params = data.get("params", {})
            req_id = data.get("id")
            try:
                result = await _mcp_server.handle_request(method, params)
                return web.json_response({"jsonrpc": "2.0", "result": result, "id": req_id})
            except Exception as e:
                return web.json_response({"jsonrpc": "2.0", "error": {"message": str(e)}, "id": req_id})
        app = web.Application()
        app.router.add_post('/mcp', handle_mcp)
        app.router.add_get('/health', lambda r: web.json_response({"status": "ok"}))
        runner = web.AppRunner(app)
        _mcp_loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, '127.0.0.1', port)
        _mcp_loop.run_until_complete(site.start())
        _mcp_loop.run_forever()
    _mcp_thread = threading.Thread(target=run_server, daemon=True)
    _mcp_thread.start()
    time.sleep(0.5)
    return True, f"MCP server started on http://127.0.0.1:{port}/mcp"

def stop_mcp_server():
    global _mcp_server, _mcp_thread, _mcp_loop
    if _mcp_loop:
        _mcp_loop.call_soon_threadsafe(_mcp_loop.stop)
    _mcp_server = None
    _mcp_thread = None
    _mcp_loop = None

# Strings search
def search_process_strings(pid, min_length=4):
    pd = ProcessDetail(pid)
    if not pd._open():
        return []
    try:
        return pd.search_strings(min_length)
    finally:
        pd.close()

# Handle search
def find_handle_owners(target_path):
    # Simplified - would need proper implementation
    return []


# ProcessDetail class for detailed inspection
class ProcessDetail:
    def __init__(self, pid):
        self.pid = pid
        self._handle = None

    def _open(self, access=PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ | PROCESS_DUP_HANDLE):
        kernel32 = ctypes.windll.kernel32
        self._handle = kernel32.OpenProcess(access, False, self.pid)
        return self._handle != 0

    def close(self):
        if self._handle:
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None

    def get_basic_info(self):
        if not self._handle and not self._open():
            return {}
        try:
            kernel32 = ctypes.windll.kernel32
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(self._handle, 0, buf, ctypes.byref(size)):
                exe = buf.value
            else:
                exe = ''
            return {"pid": self.pid, "exe": exe}
        except Exception as e:
            return {"error": str(e)}

    def get_modules(self):
        if not self._handle and not self._open():
            return []
        try:
            psapi = ctypes.windll.psapi
            # Pointer-sized argtypes so 64-bit module handles convert correctly
            psapi.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
            psapi.GetModuleBaseNameW.restype = wintypes.DWORD
            psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
            psapi.GetModuleFileNameExW.restype = wintypes.DWORD
            psapi.GetModuleInformation.argtypes = [wintypes.HANDLE, wintypes.HMODULE, ctypes.c_void_p, wintypes.DWORD]
            h_mods = (ctypes.c_void_p * 1024)()
            cb_needed = ctypes.c_ulong()
            if not psapi.EnumProcessModulesEx(self._handle, ctypes.byref(h_mods), ctypes.sizeof(h_mods), ctypes.byref(cb_needed), 0x03):
                return []
            count = cb_needed.value // ctypes.sizeof(ctypes.c_void_p)
            modules = []
            for i in range(count):
                h_mod = h_mods[i]
                name_buf = ctypes.create_unicode_buffer(MAX_PATH)
                path_buf = ctypes.create_unicode_buffer(MAX_PATH * 4)
                psapi.GetModuleBaseNameW(self._handle, h_mod, name_buf, MAX_PATH)
                psapi.GetModuleFileNameExW(self._handle, h_mod, path_buf, MAX_PATH * 4)
                class MODULEINFO(ctypes.Structure):
                    _fields_ = [("lpBaseOfDll", ctypes.c_void_p), ("SizeOfImage", ctypes.c_ulong), ("EntryPoint", ctypes.c_void_p)]
                mi = MODULEINFO()
                psapi.GetModuleInformation(self._handle, h_mod, ctypes.byref(mi), ctypes.sizeof(mi))
                modules.append({
                    "name": name_buf.value,
                    "path": path_buf.value,
                    "base": mi.lpBaseOfDll,
                    "size": mi.SizeOfImage,
                    "entry": mi.EntryPoint,
                })
            return modules
        except Exception:
            return []

    def get_threads(self):
        try:
            kernel32 = ctypes.windll.kernel32
            snap = kernel32.CreateToolhelp32Snapshot(0x00000004, self.pid)
            if snap == -1:
                return []
            class THREADENTRY32(ctypes.Structure):
                _fields_ = [
                    ("dwSize", ctypes.c_ulong),
                    ("cntUsage", ctypes.c_ulong),
                    ("th32ThreadID", ctypes.c_ulong),
                    ("th32OwnerProcessID", ctypes.c_ulong),
                    ("tpBasePri", ctypes.c_long),
                    ("tpDeltaPri", ctypes.c_long),
                    ("dwFlags", ctypes.c_ulong),
                ]
            te = THREADENTRY32()
            te.dwSize = ctypes.sizeof(THREADENTRY32)
            threads = []
            if kernel32.Thread32First(snap, ctypes.byref(te)):
                while True:
                    if te.th32OwnerProcessID == self.pid:
                        threads.append({
                            "tid": te.th32ThreadID,
                            "base_pri": te.tpBasePri,
                            "delta_pri": te.tpDeltaPri,
                        })
                    if not kernel32.Thread32Next(snap, ctypes.byref(te)):
                        break
            kernel32.CloseHandle(snap)
            return threads
        except Exception:
            return []

    def get_handles(self):
        try:
            ntdll = ctypes.windll.ntdll
            buf_size = 1024 * 1024
            buf = ctypes.create_string_buffer(buf_size)
            ret_len = ctypes.c_ulong()
            status = ntdll.NtQuerySystemInformation(
                SystemExtendedHandleInformation, buf, buf_size, ctypes.byref(ret_len)
            )
            # STATUS_INFO_LENGTH_MISMATCH = 0xC0000004; status is signed, so mask it
            for _ in range(3):
                if (status & 0xFFFFFFFF) != 0xC0000004:
                    break
                buf_size = ret_len.value + 65536
                buf = ctypes.create_string_buffer(buf_size)
                status = ntdll.NtQuerySystemInformation(
                    SystemExtendedHandleInformation, buf, buf_size, ctypes.byref(ret_len)
                )
            if (status & 0xFFFFFFFF) != 0:
                return []
            class SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX(ctypes.Structure):
                _fields_ = [
                    ("Object", ctypes.c_void_p),
                    ("UniqueProcessId", ctypes.c_ulonglong),
                    ("HandleValue", ctypes.c_ulonglong),
                    ("GrantedAccess", ctypes.c_ulong),
                    ("CreatorBackTraceIndex", ctypes.c_ushort),
                    ("ObjectTypeIndex", ctypes.c_ushort),
                    ("HandleAttributes", ctypes.c_ulong),
                    ("Reserved", ctypes.c_ulong),
                ]
            class SYSTEM_HANDLE_INFORMATION_EX(ctypes.Structure):
                _fields_ = [
                    ("NumberOfHandles", ctypes.c_ulonglong),
                    ("Reserved", ctypes.c_ulonglong),
                    ("Handles", ctypes.POINTER(SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX)),
                ]
            info = ctypes.cast(buf, ctypes.POINTER(SYSTEM_HANDLE_INFORMATION_EX)).contents
            count = info.NumberOfHandles
            # Handles is an inline array after the 16-byte header, not a pointer
            entries = ctypes.cast(ctypes.addressof(buf) + 16, ctypes.POINTER(SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX))
            handles = []
            for i in range(count):
                h = entries[i]
                if h.UniqueProcessId == self.pid:
                    handles.append({
                        "handle": h.HandleValue,
                        "type": h.ObjectTypeIndex,
                        "object": h.Object,
                        "access": h.GrantedAccess,
                        "attributes": h.HandleAttributes,
                    })
            return handles
        except Exception:
            return []

    def get_security_descriptor(self):
        try:
            import win32security
            sd = win32security.GetKernelObjectSecurity(self._handle, win32security.DACL_SECURITY_INFORMATION | win32security.OWNER_SECURITY_INFORMATION | win32security.GROUP_SECURITY_INFORMATION)
            return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(sd, win32security.SDDL_REVISION_1, win32security.DACL_SECURITY_INFORMATION | win32security.OWNER_SECURITY_INFORMATION | win32security.GROUP_SECURITY_INFORMATION)
        except Exception:
            return ""

    def search_strings(self, min_length=4, encodings=("ascii", "utf-16-le", "utf-8"), yara_rules=None):
        if not self._handle and not self._open(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION):
            return []
        try:
            kernel32 = ctypes.windll.kernel32
            strings = []
            class MEMORY_BASIC_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BaseAddress", ctypes.c_void_p),
                    ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", ctypes.c_ulong),
                    ("RegionSize", ctypes.c_size_t),
                    ("State", ctypes.c_ulong),
                    ("Protect", ctypes.c_ulong),
                    ("Type", ctypes.c_ulong),
                ]
            addr = 0
            # YARA matches
            yara_matches = []
            if yara_rules:
                try:
                    import yara
                    # Compile rules if string provided
                    if isinstance(yara_rules, str):
                        yara_rules = yara.compile(source=yara_rules)
                    elif isinstance(yara_rules, (list, tuple)):
                        # Assume list of rule strings
                        yara_rules = yara.compile(source="".join(yara_rules))
                except Exception:
                    yara_rules = None

            addr = 0
            while True:
                mbi = MEMORY_BASIC_INFORMATION()
                res = kernel32.VirtualQueryEx(self._handle, addr, ctypes.byref(mbi), ctypes.sizeof(mbi))
                if res == 0:
                    break
                if mbi.State == 0x1000 and mbi.Protect & 0xCC:
                    try:
                        data = ctypes.string_at(mbi.BaseAddress, min(mbi.RegionSize, 65536))
                        # YARA scan
                        if yara_rules:
                            try:
                                matches = yara_rules.match(data=data)
                                for match in matches:
                                    yara_matches.append({
                                        "rule": match.rule,
                                        "tags": match.tags,
                                        "meta": match.meta,
                                        "strings": [(s[0], s[1], s[2].decode('utf-8', errors='ignore') if isinstance(s[2], bytes) else s[2]) for s in match.strings],
                                    })
                            except Exception:
                                pass
                        for enc in encodings:
                            try:
                                decoded = data.decode(enc, errors='ignore')
                                import re
                                for match in re.finditer(r'[ -~]{%d,}' % min_length, decoded):
                                    s = match.group(0)
                                    if len(s) >= min_length and any(c.isalnum() for c in s):
                                        strings.append({
                                            "address": mbi.BaseAddress + match.start(),
                                            "encoding": enc,
                                            "string": s[:200],
                                            "yara_matches": [m["rule"] for m in yara_matches] if yara_matches else [],
                                        })
                            except Exception:
                                pass
                    except Exception:
                        pass
                addr = mbi.BaseAddress + mbi.RegionSize
                if addr >= 0x7FFFFFFF0000:
                    break
            return {"strings": strings, "yara_matches": yara_matches}
        except Exception:
            return {"strings": [], "yara_matches": []}

    def detect_suspicious_patterns(self, strings=None):
        """Detect suspicious patterns in extracted strings."""
        if strings is None:
            result = self.search_strings(min_length=4)
            strings = result.get("strings", [])

        import re
        import base64

        patterns = {
            "base64": re.compile(r'[A-Za-z0-9+/]{20,}={0,2}'),
            "hex": re.compile(r'[0-9a-fA-F]{40,}'),
            "url": re.compile(r'https?://[^\s/$.?#].[^\s]*'),
            "ipv4": re.compile(r'(?:\d{1,3}\.){3}\d{1,3}'),
            "ipv6": re.compile(r'(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}'),
            "email": re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}'),
            "powershell_encoded": re.compile(r'powershell\s+-e\s+[A-Za-z0-9+/=]+', re.IGNORECASE),
            "powershell_iex": re.compile(r"iex\\s*\\(?\\s*[\'\"`]", re.IGNORECASE),
            "cmd_obfuscated": re.compile(r'cmd\s+/[cv]\s+.*[%^&|]', re.IGNORECASE),
            "registry_path": re.compile(r'HKEY_(?:LOCAL_MACHINE|CURRENT_USER|CLASSES_ROOT|USERS|CURRENT_CONFIG)\[^\s]*', re.IGNORECASE),
            "file_path": re.compile(r'[A-Za-z]:\[^\s]*'),
            "unicode_obfuscated": re.compile(r'\u[0-9a-fA-F]{4}'),
            "certificate": re.compile(r'-----BEGIN CERTIFICATE-----'),
            "private_key": re.compile(r'-----BEGIN (?:RSA |EC )?PRIVATE KEY-----'),
        }

        findings = []
        for s in strings:
            text = s.get("string", "")
            addr = s.get("address", 0)
            found = {}
            for name, pattern in patterns.items():
                matches = pattern.findall(text)
                if matches:
                    found[name] = matches[:10]  # Limit matches per pattern
            if found:
                findings.append({
                    "address": s.get("address", 0),
                    "encoding": s.get("encoding", ""),
                    "string": text[:200],
                    "patterns": found,
                })
        return findings

    def scan_yara(self, yara_source):
        """Scan process memory with YARA rules."""
        if not self._handle and not self._open(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION):
            return []
        try:
            import yara
            rules = yara.compile(source=yara_source)
            return self.search_strings(yara_rules=rules).get("yara_matches", [])
        except Exception:
            return []



def get_process_detail(pid):
    pd = ProcessDetail(pid)
    if not pd._open():
        return {"error": "Access denied"}
    try:
        return {
            "basic": pd.get_basic_info(),
            "modules": pd.get_modules(),
            "threads": pd.get_threads(),
            "handles": pd.get_handles(),
            "security": pd.get_security_descriptor(),
        }
    finally:
        pd.close()


import sys
