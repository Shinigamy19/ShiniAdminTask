//! Process scanning and management

use crate::error::{ShiniError, ShiniResult};
use pyo3::prelude::*;
use pyo3::types::PyDict;
use pyo3::exceptions::PyIOError;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use sysinfo::{Process, ProcessStatus, System, Pid};

/// Count threads per PID with one ToolHelp snapshot over all threads.
/// sysinfo 0.30 does not expose a per-process thread count on Windows.
#[cfg(windows)]
fn thread_counts_by_pid() -> HashMap<u32, u32> {
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Thread32First, Thread32Next, TH32CS_SNAPTHREAD, THREADENTRY32,
    };

    let mut counts: HashMap<u32, u32> = HashMap::new();
    unsafe {
        let snapshot = match CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0) {
            Ok(handle) if !handle.is_invalid() => handle,
            _ => return counts,
        };
        let mut entry = THREADENTRY32 {
            dwSize: std::mem::size_of::<THREADENTRY32>() as u32,
            ..Default::default()
        };
        if Thread32First(snapshot, &mut entry).is_ok() {
            loop {
                *counts.entry(entry.th32OwnerProcessID).or_insert(0) += 1;
                if Thread32Next(snapshot, &mut entry).is_err() {
                    break;
                }
            }
        }
        let _ = CloseHandle(snapshot);
    }
    counts
}

/// Linux: every thread is a directory entry under /proc/<pid>/task.
#[cfg(unix)]
fn thread_counts_by_pid() -> HashMap<u32, u32> {
    let mut counts = HashMap::new();
    if let Ok(entries) = std::fs::read_dir("/proc") {
        for entry in entries.flatten() {
            let name = entry.file_name();
            let Some(pid) = name.to_str().and_then(|s| s.parse::<u32>().ok()) else {
                continue;
            };
            if let Ok(tasks) = std::fs::read_dir(entry.path().join("task")) {
                counts.insert(pid, tasks.count() as u32);
            }
        }
    }
    counts
}

/// Resolve the owning account name for a process via its access token
/// (OpenProcessToken + LookupAccountSidW). Returns an empty string when the
/// token cannot be read (protected processes).
#[cfg(windows)]
fn username_for_pid(pid: u32) -> String {
    use windows::core::PWSTR;
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::Security::{
        GetTokenInformation, LookupAccountSidW, TokenUser, TOKEN_QUERY, TOKEN_USER,
    };
    use windows::Win32::System::Threading::{
        OpenProcess, OpenProcessToken, PROCESS_QUERY_LIMITED_INFORMATION,
    };

    unsafe {
        let handle = match OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
            Ok(handle) => handle,
            Err(_) => return String::new(),
        };
        let mut token = Default::default();
        if OpenProcessToken(handle, TOKEN_QUERY, &mut token).is_err() {
            let _ = CloseHandle(handle);
            return String::new();
        }
        let mut size = 0u32;
        let _ = GetTokenInformation(token, TokenUser, None, 0, &mut size);
        if size == 0 {
            let _ = CloseHandle(token);
            let _ = CloseHandle(handle);
            return String::new();
        }
        let mut buf = vec![0u8; size as usize];
        let result = GetTokenInformation(
            token,
            TokenUser,
            Some(buf.as_mut_ptr() as *mut _),
            size,
            &mut size,
        );
        let _ = CloseHandle(token);
        let _ = CloseHandle(handle);
        if result.is_err() {
            return String::new();
        }
        let user = &*(buf.as_ptr() as *const TOKEN_USER);
        let sid = user.User.Sid;
        let mut name_len = 0u32;
        let mut domain_len = 0u32;
        let mut sid_type = Default::default();
        let _ = LookupAccountSidW(None, sid, PWSTR::null(), &mut name_len, PWSTR::null(), &mut domain_len, &mut sid_type);
        if name_len == 0 {
            return String::new();
        }
        let mut name = vec![0u16; name_len as usize];
        let mut domain = vec![0u16; domain_len.max(1) as usize];
        if LookupAccountSidW(
            None,
            sid,
            PWSTR(name.as_mut_ptr()),
            &mut name_len,
            PWSTR(domain.as_mut_ptr()),
            &mut domain_len,
            &mut sid_type,
        )
        .is_ok()
        {
            return String::from_utf16_lossy(&name[..name_len as usize]);
        }
        String::new()
    }
}

/// Linux: effective UID from /proc/<pid>/status mapped through /etc/passwd
/// (parsed once and cached).
#[cfg(unix)]
fn username_for_pid(pid: u32) -> String {
    use std::collections::HashMap;
    use std::sync::OnceLock;

    static PASSWD: OnceLock<HashMap<u32, String>> = OnceLock::new();
    let users = PASSWD.get_or_init(|| {
        let mut map = HashMap::new();
        if let Ok(content) = std::fs::read_to_string("/etc/passwd") {
            for line in content.lines() {
                let mut parts = line.split(':');
                let name = parts.next().unwrap_or("");
                let _password = parts.next();
                if let Some(uid) = parts.next().and_then(|v| v.parse::<u32>().ok()) {
                    map.insert(uid, name.to_string());
                }
            }
        }
        map
    });

    let uid = std::fs::read_to_string(format!("/proc/{pid}/status"))
        .ok()
        .and_then(|status| {
            status
                .lines()
                .find(|line| line.starts_with("Uid:"))
                .and_then(|line| line.split_whitespace().nth(2).and_then(|v| v.parse::<u32>().ok()))
        })
        .unwrap_or(0);
    users.get(&uid).cloned().unwrap_or_else(|| uid.to_string())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessInfo {
    pub pid: u32,
    pub name: String,
    pub exe: String,
    pub username: String,
    pub status: String,
    pub create_time: f64,
    pub cpu_percent: f64,
    pub memory_rss: u64,
    pub memory_vms: u64,
    pub num_threads: u32,
    pub is_system: bool,
    pub parent_pid: Option<u32>,
    pub command_line: Option<String>,
}

#[pyclass]
#[derive(Debug, Clone)]
pub struct PyProcessInfo {
    #[pyo3(get, set)]
    pub pid: u32,
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub exe: String,
    #[pyo3(get, set)]
    pub username: String,
    #[pyo3(get, set)]
    pub status: String,
    #[pyo3(get, set)]
    pub create_time: f64,
    #[pyo3(get, set)]
    pub cpu_percent: f64,
    #[pyo3(get, set)]
    pub memory_rss: u64,
    #[pyo3(get, set)]
    pub memory_vms: u64,
    #[pyo3(get, set)]
    pub num_threads: u32,
    #[pyo3(get, set)]
    pub is_system: bool,
    #[pyo3(get, set)]
    pub parent_pid: Option<u32>,
    #[pyo3(get, set)]
    pub command_line: Option<String>,
}

impl From<ProcessInfo> for PyProcessInfo {
    fn from(p: ProcessInfo) -> Self {
        Self {
            pid: p.pid,
            name: p.name,
            exe: p.exe,
            username: p.username,
            status: p.status,
            create_time: p.create_time,
            cpu_percent: p.cpu_percent,
            memory_rss: p.memory_rss,
            memory_vms: p.memory_vms,
            num_threads: p.num_threads,
            is_system: p.is_system,
            parent_pid: p.parent_pid,
            command_line: p.command_line,
        }
    }
}

#[pyclass]
pub struct PyProcessScanner {
    system: Arc<Mutex<System>>,
    idle_cpu_threshold: f64,
    idle_mem_mb: u64,
    idle_min_age_s: u64,
    idle_samples_needed: usize,
    cpu_history: Arc<Mutex<HashMap<u32, Vec<f64>>>>,
    meta_cache: Arc<Mutex<HashMap<u32, (String, String, bool)>>>,
}

#[pymethods]
impl PyProcessScanner {
    #[new]
    fn new() -> Self {
        // Only the process table and CPU-time baseline are needed here:
        // new_all()/refresh_all() also enumerate disks, networks, components
        // and users, costing ~0.4s on the UI thread at startup.
        let mut system = System::new();
        system.refresh_processes();
        Self {
            system: Arc::new(Mutex::new(system)),
            idle_cpu_threshold: 1.0,
            idle_mem_mb: 50,
            idle_min_age_s: 60,
            idle_samples_needed: 3,
            cpu_history: Arc::new(Mutex::new(HashMap::new())),
            meta_cache: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    fn scan(&mut self, hide_system: bool) -> PyResult<Vec<PyProcessInfo>> {
        let mut sys = self.system.lock().unwrap();
        sys.refresh_processes();
        let thread_counts = thread_counts_by_pid();
        sys.refresh_memory();

        let mut results = Vec::new();
        let mut current_pids = std::collections::HashSet::new();

        for (pid, proc) in sys.processes() {
            let pid_u32 = pid.as_u32();
            current_pids.insert(pid_u32);

            let name = proc.name().to_string();
            let exe = proc.exe().map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
            let username = username_for_pid(pid_u32);
            let status = format!("{:?}", proc.status());
            // sysinfo start_time() is already seconds since the Unix epoch.
            let create_time = proc.start_time() as f64;
            let cpu_percent = proc.cpu_usage() as f64;
            let rss_bytes = proc.memory();
            let vms_bytes = proc.virtual_memory();
            // sysinfo exposes per-process tasks on Linux; ToolHelp covers Windows.
            let num_threads = proc
                .tasks()
                .map(|t| t.len() as u32)
                .filter(|n| *n > 0)
                .unwrap_or_else(|| thread_counts.get(&pid_u32).copied().unwrap_or(0));
            let parent_pid = proc.parent().map(|p| p.as_u32());
            let command_line = proc.cmd().join(" ");

            let is_system = self.is_system_process(&name, &exe);

            if hide_system && is_system {
                continue;
            }

            results.push(PyProcessInfo {
                pid: pid_u32,
                name,
                exe,
                username,
                status,
                create_time,
                cpu_percent,
                memory_rss: rss_bytes,
                memory_vms: vms_bytes,
                num_threads,
                is_system,
                parent_pid,
                command_line: Some(command_line),
            });
        }

        Ok(results)
    }

    fn is_system_process(&self, name: &str, exe: &str) -> bool {
        const SYSTEM_NAMES: &[&str] = &[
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
        ];

        const SYSTEM_PATH_MARKERS: &[&str] = &[
            "\\windows\\", "\\system32\\", "\\syswow64\\", "\\winsxs\\",
        ];

        let name_lower = name.to_lowercase();
        if SYSTEM_NAMES.iter().any(|&n| n == name_lower) {
            return true;
        }

        let exe_lower = exe.to_lowercase();
        if SYSTEM_PATH_MARKERS.iter().any(|&m| exe_lower.contains(m)) {
            return true;
        }

        false
    }

    fn get_process_details(&self, pid: u32) -> PyResult<Option<PyProcessInfo>> {
        let sys = self.system.lock().unwrap();
        if let Some(proc) = sys.process((pid as usize).into()) {
            let name = proc.name().to_string();
            let exe = proc.exe().map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
            let username = username_for_pid(pid);
            let status = format!("{:?}", proc.status());
            // sysinfo start_time() is already seconds since the Unix epoch.
            let create_time = proc.start_time() as f64;
            let cpu_percent = proc.cpu_usage() as f64;
            let rss_bytes = proc.memory();
            let vms_bytes = proc.virtual_memory();
            let num_threads = proc
                .tasks()
                .map(|t| t.len() as u32)
                .filter(|n| *n > 0)
                .unwrap_or_else(|| thread_counts_by_pid().get(&pid).copied().unwrap_or(0));
            let parent_pid = proc.parent().map(|p| p.as_u32());
            let command_line = proc.cmd().join(" ");
            let is_system = self.is_system_process(&name, &exe);

            Ok(Some(PyProcessInfo {
                pid,
                name,
                exe,
                username,
                status,
                create_time,
                cpu_percent,
                memory_rss: rss_bytes,
                memory_vms: vms_bytes,
                num_threads,
                is_system,
                parent_pid,
                command_line: Some(command_line),
            }))
        } else {
            Ok(None)
        }
    }

    #[cfg(windows)]
    fn set_priority(&self, pid: u32, priority: &str) -> PyResult<bool> {
        use windows::Win32::Foundation::HANDLE;
        use windows::Win32::System::Threading::{OpenProcess, SetPriorityClass, PROCESS_SET_INFORMATION};
        
        let priority_class = match priority.to_lowercase().as_str() {
            "idle" => windows::Win32::System::Threading::IDLE_PRIORITY_CLASS,
            "below_normal" => windows::Win32::System::Threading::BELOW_NORMAL_PRIORITY_CLASS,
            "normal" => windows::Win32::System::Threading::NORMAL_PRIORITY_CLASS,
            "above_normal" => windows::Win32::System::Threading::ABOVE_NORMAL_PRIORITY_CLASS,
            "high" => windows::Win32::System::Threading::HIGH_PRIORITY_CLASS,
            "realtime" => windows::Win32::System::Threading::REALTIME_PRIORITY_CLASS,
            _ => return Err(pyo3::exceptions::PyValueError::new_err("Invalid priority")),
        };

        unsafe {
            let handle = OpenProcess(PROCESS_SET_INFORMATION, false, pid).map_err(|e| PyIOError::new_err(e.to_string()))?;
            let result = SetPriorityClass(handle, priority_class);
            let _ = windows::Win32::Foundation::CloseHandle(handle);
            Ok(result.is_ok())
        }
    }

    /// Linux: map the Windows priority names onto nice values.
    #[cfg(unix)]
    fn set_priority(&self, pid: u32, priority: &str) -> PyResult<bool> {
        let nice = match priority.to_lowercase().as_str() {
            "idle" => 19,
            "below_normal" => 10,
            "normal" => 0,
            "above_normal" => -5,
            "high" => -10,
            "realtime" => -20,
            _ => return Err(pyo3::exceptions::PyValueError::new_err("Invalid priority")),
        };
        let rc = unsafe { libc::setpriority(libc::PRIO_PROCESS, pid as libc::id_t, nice) };
        if rc == 0 {
            Ok(true)
        } else {
            Err(PyIOError::new_err(std::io::Error::last_os_error().to_string()))
        }
    }

    #[cfg(windows)]
    fn set_affinity(&self, pid: u32, cpu_mask: u64) -> PyResult<bool> {
        use windows::Win32::Foundation::HANDLE;
        use windows::Win32::System::Threading::{OpenProcess, SetProcessAffinityMask, PROCESS_SET_INFORMATION};

        unsafe {
            let handle = OpenProcess(PROCESS_SET_INFORMATION, false, pid).map_err(|e| PyIOError::new_err(e.to_string()))?;
            let result = SetProcessAffinityMask(handle, cpu_mask as usize);
            let _ = windows::Win32::Foundation::CloseHandle(handle);
            Ok(result.is_ok())
        }
    }

    /// Linux: sched_setaffinity over a cpu_set_t-compatible bitmap
    /// (16 x u64 on 64-bit; the struct fields are private in libc).
    #[cfg(unix)]
    fn set_affinity(&self, pid: u32, cpu_mask: u64) -> PyResult<bool> {
        let mut bits = [0u64; 16];
        for cpu in 0..64 {
            if cpu_mask & (1u64 << cpu) != 0 {
                bits[cpu / 64] |= 1u64 << (cpu % 64);
            }
        }
        let rc = unsafe {
            libc::sched_setaffinity(
                pid as libc::pid_t,
                std::mem::size_of::<[u64; 16]>(),
                bits.as_ptr() as *const libc::cpu_set_t,
            )
        };
        if rc == 0 {
            Ok(true)
        } else {
            Err(PyIOError::new_err(std::io::Error::last_os_error().to_string()))
        }
    }

    #[cfg(windows)]
    fn kill(&self, pid: u32) -> PyResult<bool> {
        use windows::Win32::Foundation::HANDLE;
        use windows::Win32::System::Threading::{OpenProcess, TerminateProcess, PROCESS_TERMINATE};

        unsafe {
            let handle = OpenProcess(PROCESS_TERMINATE, false, pid).map_err(|e| PyIOError::new_err(e.to_string()))?;
            let result = TerminateProcess(handle, 1);
            let _ = windows::Win32::Foundation::CloseHandle(handle);
            Ok(result.is_ok())
        }
    }

    #[cfg(unix)]
    fn kill(&self, pid: u32) -> PyResult<bool> {
        let rc = unsafe { libc::kill(pid as libc::pid_t, libc::SIGKILL) };
        if rc == 0 {
            Ok(true)
        } else {
            Err(PyIOError::new_err(std::io::Error::last_os_error().to_string()))
        }
    }

    fn suspend(&self, pid: u32) -> PyResult<bool> {
        // Suspend not available in current API
        Ok(false)
    }

    fn resume(&self, pid: u32) -> PyResult<bool> {
        // Resume not available in current API
        Ok(false)
    }

    fn set_io_priority(&self, _pid: u32, _priority: u32) -> PyResult<bool> {
        // Not implemented in the Rust core: report failure so the Python
        // wrapper falls back to the Win32 implementation instead of believing
        // the change was applied.
        Ok(false)
    }

    #[cfg(windows)]
    fn set_efficiency_mode(&self, pid: u32, on: bool) -> PyResult<bool> {
        use windows::Win32::Foundation::HANDLE;
        use windows::Win32::System::Threading::{OpenProcess, SetProcessInformation, SetPriorityClass, GetPriorityClass, PROCESS_SET_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_POWER_THROTTLING_STATE, PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED, ProcessPowerThrottling, IDLE_PRIORITY_CLASS, NORMAL_PRIORITY_CLASS};

        unsafe {
            let handle = OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, false, pid).map_err(|e| PyIOError::new_err(e.to_string()))?;
            let mask = if on { PROCESS_POWER_THROTTLING_EXECUTION_SPEED } else { 0 };
            let state = PROCESS_POWER_THROTTLING_STATE {
                Version: PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                ControlMask: mask,
                StateMask: mask,
            };
            let result = SetProcessInformation(handle, ProcessPowerThrottling, &state as *const _ as *const _, std::mem::size_of::<PROCESS_POWER_THROTTLING_STATE>() as u32);
            if result.is_ok() {
                if on {
                    SetPriorityClass(handle, IDLE_PRIORITY_CLASS);
                } else {
                    let cls = GetPriorityClass(handle);
                    if cls == IDLE_PRIORITY_CLASS.0 {
                        SetPriorityClass(handle, NORMAL_PRIORITY_CLASS);
                    }
                }
                let _ = windows::Win32::Foundation::CloseHandle(handle);
                Ok(true)
            } else {
                let _ = windows::Win32::Foundation::CloseHandle(handle);
                Ok(false)
            }
        }
    }

    /// Linux analogue of Efficiency Mode: SCHED_IDLE while on, SCHED_OTHER off.
    #[cfg(unix)]
    fn set_efficiency_mode(&self, pid: u32, on: bool) -> PyResult<bool> {
        let mut param: libc::sched_param = unsafe { std::mem::zeroed() };
        param.sched_priority = 0;
        let policy = if on { libc::SCHED_IDLE } else { libc::SCHED_OTHER };
        let rc = unsafe { libc::sched_setscheduler(pid as libc::pid_t, policy, &param) };
        if rc == 0 {
            Ok(true)
        } else {
            Err(PyIOError::new_err(std::io::Error::last_os_error().to_string()))
        }
    }

    fn limit_memory(&self, _pid: u32, _max_mb: u64) -> PyResult<bool> {
        // Job objects API not available in current windows crate version
        Ok(false)
    }

    fn search_handles(&self, _pid: u32, _pattern: &str) -> PyResult<Vec<String>> {
        Ok(vec![])
    }

    fn extract_strings(&self, _pid: u32, _min_len: usize) -> PyResult<Vec<String>> {
        Ok(vec![])
    }

    fn get_process_tree(&self) -> PyResult<Vec<PyProcessTreeNode>> {
        let mut sys = self.system.lock().unwrap();
        sys.refresh_processes();

        let mut nodes = Vec::new();
        for (pid, proc) in sys.processes() {
            let pid_u32 = pid.as_u32();
            let name = proc.name().to_string();
            let parent_pid = proc.parent().map(|p| p.as_u32());
            let cpu_percent = proc.cpu_usage() as f64;
            let memory = proc.memory();

            nodes.push(PyProcessTreeNode {
                pid: pid_u32,
                name,
                parent_pid,
                cpu_percent,
                memory_mb: memory / 1024 / 1024,
                children: Vec::new(),
            });
        }

        Ok(nodes)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[pyclass]
pub struct PyProcessTreeNode {
    #[pyo3(get, set)]
    pub pid: u32,
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub parent_pid: Option<u32>,
    #[pyo3(get, set)]
    pub cpu_percent: f64,
    #[pyo3(get, set)]
    pub memory_mb: u64,
    #[pyo3(get, set)]
    pub children: Vec<PyProcessTreeNode>,
}