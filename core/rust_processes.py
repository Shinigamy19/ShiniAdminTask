"""Rust core integration for ShiniAdminTask - provides faster process scanning via Rust."""

from __future__ import annotations

import os
import time
import sqlite3
import threading
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import json
import subprocess

# Try to import the Rust core
try:
    import shini_core
    HAS_RUST_CORE = True
except ImportError:
    HAS_RUST_CORE = False
    shini_core = None

# Fallback to psutil if Rust core not available
try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False
    psutil = None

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

SYSTEM_PATH_MARKERS = [
    "\\windows\\", "\\system32\\", "\\syswow64\\", "\\winsxs\\",
]

# Module-level singletons so repeated calls stay cheap
_SYSTEM_INFO = None
_HIST_MANAGER = None
_HW_TRACKER = None
_LAST_HIST_TS = 0.0
_LAST_PROC_HIST_TS = 0.0
_LAST_IO = None  # (disk_read, disk_write, net_recv, net_sent, t)
_LIVE_IO = None  # same shape, for the ~1s live chart sampling
_LIVE_DISK_IO = {}  # disk name -> (read_bytes, write_bytes, t)
_LAST_CLEANUP = 0.0
_HIST_LOCK = threading.Lock()
_CPU_LOCK = threading.Lock()
_LAST_CPU_TIMES = None
_LAST_RATES = {"cpu_pct": 0.0, "disk_read_bps": 0, "disk_write_bps": 0, "net_recv_bps": 0, "net_sent_bps": 0}
_LAST_HW_TS = 0.0
_LAST_HW = None


def _cpu_percent_delta() -> float:
    """CPU usage % computed from our own baseline of cpu times."""
    global _LAST_CPU_TIMES
    if not HAS_PSUTIL:
        return 0.0
    try:
        with _CPU_LOCK:
            t = psutil.cpu_times()
            busy = t.user + t.system + getattr(t, 'nice', 0) + getattr(t, 'irq', 0) + getattr(t, 'softirq', 0)
            idle = t.idle + getattr(t, 'iowait', 0)
            if _LAST_CPU_TIMES is None:
                _LAST_CPU_TIMES = (busy, idle)
                return 0.0
            dbusy = busy - _LAST_CPU_TIMES[0]
            didle = idle - _LAST_CPU_TIMES[1]
            _LAST_CPU_TIMES = (busy, idle)
            total = dbusy + didle
            return (dbusy / total * 100.0) if total > 0 else 0.0
    except Exception:
        return 0.0


def _get_hist_manager():
    """Lazily open the shared history database."""
    global _HIST_MANAGER
    if _HIST_MANAGER is None:
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shini_history.db")
        _HIST_MANAGER = HistoryManager(os.path.abspath(db_path))
    return _HIST_MANAGER


def _get_hw_tracker():
    """Lazily create the legacy HardwareTracker (WMI/OHM/nvidia-smi)."""
    global _HW_TRACKER
    if _HW_TRACKER is None:
        from core.processes import HardwareTracker
        _HW_TRACKER = HardwareTracker()
    return _HW_TRACKER


@dataclass
class ProcessInfo:
    """Process information data class."""
    pid: int
    name: str
    exe: str
    username: str
    status: str
    create_time: float
    cpu_percent: float
    memory_rss: int
    memory_vms: int
    num_threads: int
    is_system: bool = False
    parent_pid: Optional[int] = None
    command_line: Optional[str] = None
    idle: bool = False

    @property
    def rss_bytes(self) -> int:
        return self.memory_rss

    @property
    def vms_bytes(self) -> int:
        return self.memory_vms


class ProcessScanner:
    """Process scanner using Rust core for high performance."""
    
    def __init__(self, hide_system: bool = False, idle_cpu_threshold: float = 1.0, idle_mem_mb: float = 50.0,
                 idle_min_age_s: float = 60.0, idle_samples_needed: int = 3, **kwargs):
        self.hide_system = hide_system
        self.idle_cpu_threshold = idle_cpu_threshold
        self.idle_mem_mb = idle_mem_mb
        self.idle_min_age_s = idle_min_age_s
        self.idle_samples_needed = idle_samples_needed
        
        if HAS_RUST_CORE:
            self._rust_scanner = shini_core.PyProcessScanner()
        else:
            self._rust_scanner = None
    
    def scan(self, hide_system: bool = None) -> List[ProcessInfo]:
        """Scan all processes and return list of ProcessInfo."""
        # Use instance default if not provided
        if hide_system is None:
            hide_system = self.hide_system
        if self._rust_scanner:
            results = self._scan_rust(hide_system)
        elif HAS_PSUTIL:
            results = self._scan_psutil(hide_system)
        else:
            results = []
        try:
            self._record_history(results)
        except Exception:
            pass
        return results

    def _record_history(self, procs: List[ProcessInfo]) -> None:
        """Persist one snapshot into the history DB (throttled) so charts/heatmap/alerts have data."""
        global _LAST_HIST_TS, _LAST_PROC_HIST_TS, _LAST_IO, _LAST_CLEANUP
        now = time.time()
        with _HIST_LOCK:
            if now - _LAST_HIST_TS < 4.0:
                return
            _LAST_HIST_TS = now

        disk_read = disk_write = net_recv = net_sent = 0
        if HAS_PSUTIL:
            try:
                dio = psutil.disk_io_counters()
                nio = psutil.net_io_counters()
                if _LAST_IO and dio and nio:
                    dt = now - _LAST_IO[4]
                    if dt > 0:
                        disk_read = int(max(0, dio.read_bytes - _LAST_IO[0]) / dt)
                        disk_write = int(max(0, dio.write_bytes - _LAST_IO[1]) / dt)
                        net_recv = int(max(0, nio.bytes_recv - _LAST_IO[2]) / dt)
                        net_sent = int(max(0, nio.bytes_sent - _LAST_IO[3]) / dt)
                if dio and nio:
                    _LAST_IO = (dio.read_bytes, dio.write_bytes, nio.bytes_recv, nio.bytes_sent, now)
            except Exception:
                pass

        mem: Dict[str, int] = {}
        cpu_pct = 0.0
        try:
            sys_info = get_system_info()
            mem = sys_info.get_memory_summary()
            cpu_pct = sys_info.get_cpu_usage()
        except Exception:
            pass

        _LAST_RATES.update({
            "cpu_pct": cpu_pct,
            "disk_read_bps": disk_read,
            "disk_write_bps": disk_write,
            "net_recv_bps": net_recv,
            "net_sent_bps": net_sent,
        })

        cpu_temp = 0.0
        cpu_power = 0.0
        gpu_pct = 0.0
        gpu_mem_used = 0
        gpu_mem_total = 0
        try:
            # Cached only: WMI sampling costs ~1s and must stay off the scan path
            hw = self.get_hardware_cached() or {}
            for cpu in hw.get("cpus", []):
                if not cpu_temp and cpu.get("temperature") is not None:
                    cpu_temp = float(cpu["temperature"] or 0)
                if not cpu_power and cpu.get("power") is not None:
                    cpu_power = float(cpu["power"] or 0)
            for gpu in hw.get("gpus", []):
                gpu_pct = max(gpu_pct, float(gpu.get("utilization") or 0))
                gpu_mem_used += int(gpu.get("mem_used") or 0)
                gpu_mem_total += int(gpu.get("mem_total") or 0)
        except Exception:
            pass

        ts = int(now * 1000)
        hist = _get_hist_manager()
        hist.record_snapshot({
            "ts": ts,
            "cpu_pct": cpu_pct,
            "mem_used": mem.get("used", 0),
            "mem_total": mem.get("total", 0),
            "disk_read_bps": disk_read,
            "disk_write_bps": disk_write,
            "net_recv_bps": net_recv,
            "net_sent_bps": net_sent,
            "gpu_pct": gpu_pct,
            "gpu_mem_used": gpu_mem_used,
            "gpu_mem_total": gpu_mem_total,
            "cpu_temp": cpu_temp,
            "cpu_power": cpu_power,
        })

        # Per-process history is chart/detail material: 15s samples are plenty
        # and cut the SQLite write cost of every scan.
        if now - _LAST_PROC_HIST_TS >= 15.0:
            _LAST_PROC_HIST_TS = now
            top = sorted(procs, key=lambda p: p.cpu_percent + (p.memory_rss / 1024 / 1024) * 0.1, reverse=True)[:50]
            hist.record_process_snapshot([
                {"ts": ts, "pid": p.pid, "name": p.name[:120], "cpu_pct": p.cpu_percent, "mem_mb": p.memory_rss // (1024 * 1024)}
                for p in top
            ])

        # Daily retention cleanup
        if now - _LAST_CLEANUP > 86400:
            _LAST_CLEANUP = now
            try:
                hist.cleanup_old(30)
            except Exception:
                pass

    
    def _scan_rust(self, hide_system: bool) -> List[ProcessInfo]:
        """Scan using Rust core."""
        try:
            rust_procs = self._rust_scanner.scan(hide_system)
            results = []
            for rp in rust_procs:
                # Compute idle status: user process with CPU below threshold
                idle = (not rp.is_system) and rp.cpu_percent < self.idle_cpu_threshold
                proc = ProcessInfo(
                    pid=rp.pid,
                    name=rp.name,
                    exe=rp.exe,
                    username=rp.username,
                    status=rp.status,
                    create_time=rp.create_time,
                    cpu_percent=rp.cpu_percent,
                    memory_rss=rp.memory_rss,
                    memory_vms=rp.memory_vms,
                    num_threads=rp.num_threads,
                    is_system=rp.is_system,
                    parent_pid=rp.parent_pid,
                    command_line=rp.command_line,
                    idle=idle,
                )
                results.append(proc)
            return results
        except Exception as e:
            print(f"Rust scanner error: {e}, falling back to psutil")
            return self._scan_psutil(hide_system) if HAS_PSUTIL else []
    
    def _scan_psutil(self, hide_system: bool) -> List[ProcessInfo]:
        """Scan using psutil (fallback)."""
        results = []
        try:
            for proc in psutil.process_iter(['pid', 'name', 'exe', 'username', 'status', 'create_time', 
                                              'cpu_percent', 'memory_info', 'memory_full_info', 'num_threads',
                                              'ppid', 'cmdline']):
                try:
                    info = proc.info
                    pid = info.get('pid', 0)
                    name = info.get('name', '') or ''
                    exe = info.get('exe', '') or ''
                    username = info.get('username', '') or ''
                    status = str(info.get('status', '')) if info.get('status') else ''
                    create_time = info.get('create_time', 0.0) or 0.0
                    cpu_percent = info.get('cpu_percent', 0.0) or 0.0
                    memory_info = info.get('memory_info')
                    memory_rss = memory_info.rss if memory_info else 0
                    memory_vms = info.get('memory_full_info', None)
                    memory_vms = memory_vms.vms if memory_vms else 0
                    num_threads = info.get('num_threads', 0) or 0
                    parent_pid = info.get('ppid')
                    cmdline = info.get('cmdline', [])
                    command_line = ' '.join(cmdline) if cmdline else ''
                    
                    is_system = self._is_system_process(name, exe, username)
                    
                    if hide_system and is_system:
                        continue
                    
                    results.append(ProcessInfo(
                        pid=pid,
                        name=name,
                        exe=exe,
                        username=username,
                        status=status,
                        create_time=create_time,
                        cpu_percent=cpu_percent,
                        memory_rss=memory_rss,
                        memory_vms=memory_vms,
                        num_threads=num_threads,
                        is_system=is_system,
                        parent_pid=parent_pid,
                        command_line=command_line,
                    ))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
        except Exception:
            pass
        return results
    
    def _is_system_process(self, name: str, exe: str, username: str = "") -> bool:
        """Check if process is a system process."""
        name_lower = name.lower()
        if name_lower in SYSTEM_NAMES:
            return True
        
        if username.lower() in SYSTEM_USERS:
            return True
        
        exe_lower = exe.lower()
        for marker in SYSTEM_PATH_MARKERS:
            if marker in exe_lower:
                return True
        
        return False
    
    def get_process_tree(self) -> List[ProcessInfo]:
        """Get process tree (flat list with parent info)."""
        if self._rust_scanner:
            try:
                rust_nodes = self._rust_scanner.get_process_tree()
                results = []
                for rn in rust_nodes:
                    proc = ProcessInfo(
                        pid=rn.pid,
                        name=rn.name,
                        exe="",
                        username="",
                        status="",
                        create_time=0.0,
                        cpu_percent=rn.cpu_percent,
                        memory_rss=rn.memory_mb * 1024 * 1024,
                        memory_vms=0,
                        num_threads=0,
                        is_system=self._is_system_process(rn.name, ""),
                        parent_pid=rn.parent_pid,
                        command_line=None,
                    )
                    results.append(proc)
                return results
            except Exception:
                pass
        return self.scan()
    
    # ------------------------------------------------------------------
    # Management operations.
    #
    # The UI contract is a (success, value-or-message) tuple with Windows
    # priority classes passed as ints. The Rust core only covers some of
    # these, so everything else delegates to the ctypes implementations
    # in core.processes. Rust fast paths are kept where the operation
    # matches (suspend/resume/affinity/IO priority/efficiency mode).
    # ------------------------------------------------------------------

    @staticmethod
    def _ctypes_ops():
        from core.processes import ProcessScanner as CtypesScanner
        return CtypesScanner

    def set_priority(self, pid: int, priority_class: int) -> Tuple[bool, str]:
        """Set process priority from a Windows priority class value."""
        return self._ctypes_ops().set_priority(pid, priority_class)

    def get_priority(self, pid: int) -> Tuple[bool, int]:
        """Get the Windows priority class of a process."""
        return self._ctypes_ops().get_priority(pid)

    def set_affinity(self, pid: int, cpu_mask: int) -> Tuple[bool, str]:
        """Set process CPU affinity mask."""
        if self._rust_scanner:
            try:
                if self._rust_scanner.set_affinity(pid, cpu_mask):
                    return True, "OK"
            except Exception:
                pass
        return self._ctypes_ops().set_affinity(pid, cpu_mask)

    def get_affinity(self, pid: int) -> Tuple[bool, int]:
        """Get the CPU affinity mask of a process."""
        return self._ctypes_ops().get_affinity(pid)

    def suspend_process(self, pid: int) -> Tuple[bool, str]:
        """Suspend every thread of a process."""
        if self._rust_scanner:
            try:
                if self._rust_scanner.suspend(pid):
                    return True, "OK"
            except Exception:
                pass
        return self._ctypes_ops().suspend_process(pid)

    def resume_process(self, pid: int) -> Tuple[bool, str]:
        """Resume every thread of a suspended process."""
        if self._rust_scanner:
            try:
                if self._rust_scanner.resume(pid):
                    return True, "OK"
            except Exception:
                pass
        return self._ctypes_ops().resume_process(pid)

    def terminate(self, pid: int, force: bool = True) -> Tuple[bool, str]:
        """Terminate a process."""
        return self._ctypes_ops().terminate(pid, force)

    def kill_process_tree(self, pid: int) -> Tuple[bool, str]:
        """Terminate a process and all of its children."""
        return self._ctypes_ops().kill_process_tree(pid)

    def trim_working_set(self, pid: int) -> Tuple[bool, str]:
        """Empty the working set of a process."""
        return self._ctypes_ops().trim_working_set(pid)

    def set_io_priority(self, pid: int, priority: int) -> Tuple[bool, str]:
        """Set IO priority (0=VeryLow, 1=Low, 2=Normal)."""
        if self._rust_scanner:
            try:
                if self._rust_scanner.set_io_priority(pid, priority):
                    return True, "OK"
            except Exception:
                pass
        return self._ctypes_ops().set_io_priority(pid, priority)

    def get_io_priority(self, pid: int) -> Tuple[bool, int]:
        """Get IO priority of a process."""
        return self._ctypes_ops().get_io_priority(pid)

    def set_memory_priority(self, pid: int, memory_priority: int) -> Tuple[bool, str]:
        """Set memory priority of a process."""
        return self._ctypes_ops().set_memory_priority(pid, memory_priority)

    def get_memory_priority(self, pid: int) -> Tuple[bool, int]:
        """Get memory priority of a process."""
        return self._ctypes_ops().get_memory_priority(pid)

    def set_efficiency_mode(self, pid: int, on: bool) -> Tuple[bool, str]:
        """Set efficiency mode (EcoQoS)."""
        if self._rust_scanner:
            try:
                if self._rust_scanner.set_efficiency_mode(pid, on):
                    return True, "OK"
            except Exception:
                pass
        return self._ctypes_ops().set_efficiency_mode(pid, on)

    def limit_memory(self, pid: int, max_mb: int) -> bool:
        """Limit process memory via job object."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.limit_memory(pid, max_mb)
            except Exception:
                pass
        return False

    def kill(self, pid: int) -> bool:
        """Kill process."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.kill(pid)
            except Exception:
                pass
        return False
    
    def suspend(self, pid: int) -> bool:
        """Suspend process."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.suspend(pid)
            except Exception:
                pass
        return False
    
    def resume(self, pid: int) -> bool:
        """Resume process."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.resume(pid)
            except Exception:
                pass
        return False
    
    def set_io_priority(self, pid: int, priority: int) -> bool:
        """Set IO priority."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.set_io_priority(pid, priority)
            except Exception:
                pass
        return False
    
    def set_efficiency_mode(self, pid: int, on: bool) -> bool:
        """Set efficiency mode (EcoQoS)."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.set_efficiency_mode(pid, on)
            except Exception:
                pass
        return False
    
    def limit_memory(self, pid: int, max_mb: int) -> bool:
        """Limit process memory via job object."""
        if self._rust_scanner:
            try:
                return self._rust_scanner.limit_memory(pid, max_mb)
            except Exception:
                pass
        return False

    @staticmethod
    def get_history_range(start_ms: int, end_ms: int, limit: int = 1000):
        """Get history entries in time range."""
        try:
            return _get_hist_manager().get_range(start_ms, end_ms, limit)
        except Exception:
            return []

    @staticmethod
    def last_rates() -> dict:
        """Latest disk/network rates captured by history recording."""
        return dict(_LAST_RATES)

    @staticmethod
    def live_sample() -> dict:
        """Cheap sample for the live charts (CPU/RAM + disk/network deltas).

        Diffs cumulative counters against the previous call; never scans
        processes, writes history, or samples WMI hardware.
        """
        global _LIVE_IO
        out = {
            "cpu_pct": 0.0, "ram_pct": 0.0, "ram_used": 0, "ram_total": 0,
            "disk_read_bps": 0, "disk_write_bps": 0,
            "net_recv_bps": 0, "net_sent_bps": 0, "disks": {},
        }
        try:
            info = get_system_info()
            out["cpu_pct"] = float(info.get_cpu_usage() or 0.0)
            mem = info.get_memory_summary()
            total = mem.get("total", 0)
            used = mem.get("used", 0)
            out["ram_used"] = used
            out["ram_total"] = total
            out["ram_pct"] = (used / total * 100.0) if total else 0.0
        except Exception:
            pass
        if HAS_PSUTIL:
            try:
                now = time.time()
                dio = psutil.disk_io_counters()
                nio = psutil.net_io_counters()
                if _LIVE_IO and dio and nio:
                    dt = now - _LIVE_IO[4]
                    if dt > 0:
                        out["disk_read_bps"] = int(max(0, dio.read_bytes - _LIVE_IO[0]) / dt)
                        out["disk_write_bps"] = int(max(0, dio.write_bytes - _LIVE_IO[1]) / dt)
                        out["net_recv_bps"] = int(max(0, nio.bytes_recv - _LIVE_IO[2]) / dt)
                        out["net_sent_bps"] = int(max(0, nio.bytes_sent - _LIVE_IO[3]) / dt)
                if dio and nio:
                    _LIVE_IO = (dio.read_bytes, dio.write_bytes,
                                nio.bytes_recv, nio.bytes_sent, now)
                # Per-disk rates for the individual disk charts
                try:
                    for name, d in (psutil.disk_io_counters(perdisk=True) or {}).items():
                        prev = _LIVE_DISK_IO.get(name)
                        read_bps = write_bps = 0
                        if prev:
                            dt = now - prev[2]
                            if dt > 0:
                                read_bps = int(max(0, d.read_bytes - prev[0]) / dt)
                                write_bps = int(max(0, d.write_bytes - prev[1]) / dt)
                        _LIVE_DISK_IO[name] = (d.read_bytes, d.write_bytes, now)
                        out["disks"][name] = {"read_bps": read_bps, "write_bps": write_bps}
                except Exception:
                    pass
            except Exception:
                pass
        return out

    @staticmethod
    def memory_summary():
        """Get memory summary for alerts and tray."""
        try:
            sys_info = get_system_info()
            mem = sys_info.get_memory_summary()
            return {
                "total": mem.get("total", 0),
                "used": mem.get("used", 0),
                "available": mem.get("available", 0),
                "percent": (mem.get("used", 0) / mem.get("total", 1) * 100) if mem.get("total", 0) > 0 else 0.0,
            }
        except Exception:
            return {"total": 0, "used": 0, "available": 0, "percent": 0.0}

    @staticmethod
    def get_hardware():
        """Get hardware info for alerts (throttled: WMI sampling is expensive)."""
        global _LAST_HW_TS, _LAST_HW
        now = time.time()
        if _LAST_HW is not None and now - _LAST_HW_TS < 15.0:
            return _LAST_HW
        try:
            _LAST_HW = get_hardware_monitor().get_snapshot()
            _LAST_HW_TS = now
            return _LAST_HW
        except Exception:
            return _LAST_HW or {}

    @staticmethod
    def get_hardware_cached():
        """Return the last hardware sample without ever sampling (never blocks)."""
        return _LAST_HW or {}


# History integration
class HistoryManager:
    """History management using Rust core SQLite WAL storage."""
    
    def __init__(self, db_path: str):
        self.db_path = db_path
        if HAS_RUST_CORE:
            self._rust_history = shini_core.PyHistory(db_path)
        else:
            self._rust_history = None
            self._init_sqlite_fallback()
    
    def _init_sqlite_fallback(self):
        """Initialize fallback SQLite database."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS snapshots (
                ts INTEGER PRIMARY KEY,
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
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON snapshots(ts)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS process_history (
                ts INTEGER,
                pid INTEGER,
                name TEXT,
                cpu_pct REAL,
                mem_mb INTEGER,
                PRIMARY KEY (ts, pid)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_process_history_ts ON process_history(ts)")
        conn.commit()
        conn.close()
    
    def record_snapshot(self, entry: dict):
        """Record a system snapshot."""
        if self._rust_history:
            try:
                he = shini_core.PyHistoryEntry()
                he.ts = entry.get('ts', 0)
                he.cpu_pct = entry.get('cpu_pct', 0.0)
                he.mem_used = entry.get('mem_used', 0)
                he.mem_total = entry.get('mem_total', 0)
                he.disk_read_bps = entry.get('disk_read_bps', 0)
                he.disk_write_bps = entry.get('disk_write_bps', 0)
                he.net_recv_bps = entry.get('net_recv_bps', 0)
                he.net_sent_bps = entry.get('net_sent_bps', 0)
                he.gpu_pct = entry.get('gpu_pct', 0.0)
                he.gpu_mem_used = entry.get('gpu_mem_used', 0)
                he.gpu_mem_total = entry.get('gpu_mem_total', 0)
                he.cpu_temp = entry.get('cpu_temp', 0.0)
                he.cpu_power = entry.get('cpu_power', 0.0)
                self._rust_history.record_snapshot(he)
                return
            except Exception:
                pass
        
        # Fallback
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            entry.get('ts', 0),
            entry.get('cpu_pct', 0.0),
            entry.get('mem_used', 0),
            entry.get('mem_total', 0),
            entry.get('disk_read_bps', 0),
            entry.get('disk_write_bps', 0),
            entry.get('net_recv_bps', 0),
            entry.get('net_sent_bps', 0),
            entry.get('gpu_pct', 0.0),
            entry.get('gpu_mem_used', 0),
            entry.get('gpu_mem_total', 0),
            entry.get('cpu_temp', 0.0),
            entry.get('cpu_power', 0.0),
        ))
        conn.commit()
        conn.close()
    
    def record_process_snapshot(self, entries: List[dict]):
        """Record process snapshots."""
        if self._rust_history:
            try:
                rust_entries = []
                for e in entries:
                    pe = shini_core.PyProcessHistoryEntry()
                    pe.ts = e.get('ts', 0)
                    pe.pid = e.get('pid', 0)
                    pe.name = e.get('name', '')
                    pe.cpu_pct = e.get('cpu_pct', 0.0)
                    pe.mem_mb = e.get('mem_mb', 0)
                    rust_entries.append(pe)
                self._rust_history.record_process_snapshot(rust_entries)
                return
            except Exception:
                pass
        
        # Fallback
        conn = sqlite3.connect(self.db_path)
        for e in entries:
            conn.execute("""
                INSERT OR REPLACE INTO process_history VALUES (?, ?, ?, ?, ?)
            """, (e.get('ts', 0), e.get('pid', 0), e.get('name', ''), e.get('cpu_pct', 0.0), e.get('mem_mb', 0)))
        conn.commit()
        conn.close()
    
    def get_range(self, start_ms: int, end_ms: int, limit: int) -> List[dict]:
        """Get history entries in range."""
        if self._rust_history:
            try:
                results = self._rust_history.get_range(start_ms, end_ms, limit)
                return [{
                    'ts': r.ts,
                    'cpu_pct': r.cpu_pct,
                    'mem_used': r.mem_used,
                    'mem_total': r.mem_total,
                    'disk_read_bps': r.disk_read_bps,
                    'disk_write_bps': r.disk_write_bps,
                    'net_recv_bps': r.net_recv_bps,
                    'net_sent_bps': r.net_sent_bps,
                    'gpu_pct': r.gpu_pct,
                    'gpu_mem_used': r.gpu_mem_used,
                    'gpu_mem_total': r.gpu_mem_total,
                    'cpu_temp': r.cpu_temp,
                    'cpu_power': r.cpu_power,
                } for r in results]
            except Exception:
                pass
        
        # Fallback
        conn = sqlite3.connect(self.db_path)
        cursor = conn.execute("""
            SELECT ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps,
                   net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total,
                   cpu_temp, cpu_power
            FROM snapshots WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT ?
        """, (start_ms, end_ms, limit))
        results = []
        for row in cursor:
            results.append({
                'ts': row[0], 'cpu_pct': row[1], 'mem_used': row[2], 'mem_total': row[3],
                'disk_read_bps': row[4], 'disk_write_bps': row[5],
                'net_recv_bps': row[6], 'net_sent_bps': row[7],
                'gpu_pct': row[8], 'gpu_mem_used': row[9], 'gpu_mem_total': row[10],
                'cpu_temp': row[11], 'cpu_power': row[12],
            })
        conn.close()
        return results
    
    def cleanup_old(self, max_age_days: int):
        """Clean up old history entries."""
        if self._rust_history:
            try:
                self._rust_history.cleanup_old(max_age_days)
                return
            except Exception:
                pass
        
        # Fallback
        cutoff = int(time.time() * 1000) - (max_age_days * 24 * 60 * 60 * 1000)
        conn = sqlite3.connect(self.db_path)
        conn.execute("DELETE FROM snapshots WHERE ts < ?", (cutoff,))
        conn.execute("DELETE FROM process_history WHERE ts < ?", (cutoff,))
        conn.commit()
        conn.close()


# System info integration
class SystemInfo:
    """System information using Rust core."""
    
    def __init__(self):
        # PySystem is created on first use: constructing it costs ~0.4s even
        # for CPU+memory only, and psutil already serves the common paths.
        self._rust_system_obj = None
        self._rust_system_tried = False

    @property
    def _rust_system(self):
        if not self._rust_system_tried:
            self._rust_system_tried = True
            if HAS_RUST_CORE:
                try:
                    self._rust_system_obj = shini_core.PySystem()
                except Exception:
                    self._rust_system_obj = None
        return self._rust_system_obj
    
    def get_info(self) -> dict:
        """Get system information."""
        if self._rust_system:
            try:
                info = self._rust_system.get_info()
                return {
                    'os_name': info.os_name,
                    'os_version': info.os_version,
                    'kernel_version': info.kernel_version,
                    'hostname': info.hostname,
                    'uptime': info.uptime,
                    'boot_time': info.boot_time,
                    'cpu_count': info.cpu_count,
                    'cpu_brand': info.cpu_brand,
                    'cpu_frequency': info.cpu_frequency,
                    'total_memory': info.total_memory,
                    'used_memory': info.used_memory,
                    'total_swap': info.total_swap,
                    'used_swap': info.used_swap,
                    'load_average': {'one': info.load_average.one, 'five': info.load_average.five, 'fifteen': info.load_average.fifteen},
                    'processes_count': info.processes_count,
                }
            except Exception:
                pass
        return {}
    
    def get_memory_summary(self) -> dict:
        """Get memory summary (live values)."""
        if HAS_PSUTIL:
            try:
                vm = psutil.virtual_memory()
                sm = psutil.swap_memory()
                return {
                    'total': vm.total,
                    'used': vm.total - vm.available,
                    'available': vm.available,
                    'free': vm.free,
                    'swap_total': sm.total,
                    'swap_used': sm.used,
                    'swap_free': sm.free,
                }
            except Exception:
                pass
        if self._rust_system:
            try:
                self._rust_system.refresh()
                mem = self._rust_system.get_memory_summary()
                return {
                    'total': mem.total,
                    'used': mem.used,
                    'available': mem.available,
                    'free': mem.free,
                    'swap_total': mem.swap_total,
                    'swap_used': mem.swap_used,
                    'swap_free': mem.swap_free,
                }
            except Exception:
                pass
        return {}
    
    def get_cpu_usage(self) -> float:
        """Get CPU usage percentage (live)."""
        if HAS_PSUTIL:
            return _cpu_percent_delta()
        if self._rust_system:
            try:
                self._rust_system.refresh()
                return self._rust_system.get_cpu_usage()
            except Exception:
                pass
        return 0.0


# Hardware integration
class HardwareMonitor:
    """Hardware monitoring using Rust core."""
    
    def __init__(self):
        if HAS_RUST_CORE:
            self._rust_hw = shini_core.PyHardware()
        else:
            self._rust_hw = None
    
    def get_snapshot(self) -> dict:
        """Get hardware snapshot. Prefers the legacy WMI/OHM tracker for rich sensors."""
        try:
            hw = _get_hw_tracker().sample()
            if hw:
                return hw
        except Exception:
            pass
        if self._rust_hw:
            try:
                snap = self._rust_hw.get_snapshot()
                return {
                    'cpu_temp': snap.cpu_temp,
                    'cpu_power': snap.cpu_power,
                    'cpu_frequencies': snap.cpu_frequencies,
                    'gpu_temp': snap.gpu_temp,
                    'gpu_usage': snap.gpu_usage,
                    'gpu_vram_used': snap.gpu_vram_used,
                    'gpu_vram_total': snap.gpu_vram_total,
                    'battery_percent': snap.battery_percent,
                    'battery_status': snap.battery_status,
                    'battery_time_remaining': snap.battery_time_remaining,
                    'nvme_devices': [{'name': n.name, 'temperature': n.temperature, 'health': n.health,
                                     'available_spare': n.available_spare, 'spare_threshold': n.spare_threshold,
                                     'percent_used': n.percent_used, 'data_units_read': n.data_units_read,
                                     'data_units_written': n.data_units_written} for n in snap.nvme_devices],
                    'thermal_throttling': snap.thermal_throttling,
                }
            except Exception:
                pass
        return {}
    
    def get_cpu_temperatures(self) -> List[dict]:
        """Get CPU temperatures."""
        try:
            hw = _get_hw_tracker().sample()
            cpus = hw.get("cpus", []) if hw else []
            if cpus:
                return [{'label': c.get('name', 'CPU'), 'temperature': c.get('temperature') or 0.0,
                         'max': c.get('max') or 0.0, 'critical': c.get('critical') or 0.0} for c in cpus]
        except Exception:
            pass
        if self._rust_hw:
            try:
                temps = self._rust_hw.get_cpu_temperatures()
                return [{'label': t.label, 'temperature': t.temperature, 'max': t.max, 'critical': t.critical} for t in temps]
            except Exception:
                pass
        return []
    
    def get_disks(self) -> List[dict]:
        """Get disk info."""
        try:
            hw = _get_hw_tracker().sample()
            disks = hw.get("disks", []) if hw else []
            if disks:
                return disks
        except Exception:
            pass
        if self._rust_hw:
            try:
                disks = self._rust_hw.get_disks()
                return [{'name': d.name, 'mount_point': d.mount_point, 'total_space': d.total_space,
                        'available_space': d.available_space, 'is_removable': d.is_removable,
                        'file_system': d.file_system} for d in disks]
            except Exception:
                pass
        return []
    
    def get_network_interfaces(self) -> List[dict]:
        """Get network interfaces."""
        try:
            hw = _get_hw_tracker().sample()
            nets = hw.get("network", []) if hw else []
            if nets:
                return nets
        except Exception:
            pass
        if self._rust_hw:
            try:
                nets = self._rust_hw.get_network_interfaces()
                return [{'name': n.name, 'received': n.received, 'transmitted': n.transmitted,
                        'total_received': n.total_received, 'total_transmitted': n.total_transmitted} for n in nets]
            except Exception:
                pass
        return []


# Convenience function to get the best available scanner
def get_process_scanner(hide_system: bool = False, **kwargs) -> ProcessScanner:
    """Get a process scanner instance (Rust core preferred)."""
    return ProcessScanner(hide_system=hide_system, **kwargs)


def get_history_manager(db_path: str) -> HistoryManager:
    """Get a history manager instance (Rust core preferred)."""
    return HistoryManager(db_path)


def get_system_info() -> SystemInfo:
    """Get a system info instance (cached singleton)."""
    global _SYSTEM_INFO
    if _SYSTEM_INFO is None:
        _SYSTEM_INFO = SystemInfo()
    return _SYSTEM_INFO


def get_hardware_monitor() -> HardwareMonitor:
    """Get a hardware monitor instance (Rust core preferred)."""
    return HardwareMonitor()


# Check if Rust core is available
def is_rust_core_available() -> bool:
    """Check if Rust core is available."""
    return HAS_RUST_CORE