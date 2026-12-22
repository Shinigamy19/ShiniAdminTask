//! System information

use crate::error::{ShiniError, ShiniResult};
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use sysinfo::{System, Disk, NetworkData};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemInfo {
    pub os_name: String,
    pub os_version: String,
    pub kernel_version: String,
    pub hostname: String,
    pub uptime: u64,
    pub boot_time: u64,
    pub cpu_count: usize,
    pub cpu_brand: String,
    pub cpu_frequency: u64,
    pub total_memory: u64,
    pub used_memory: u64,
    pub total_swap: u64,
    pub used_swap: u64,
    pub load_average: LoadAverage,
    pub processes_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoadAverage {
    pub one: f64,
    pub five: f64,
    pub fifteen: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemorySummary {
    pub total: u64,
    pub used: u64,
    pub available: u64,
    pub free: u64,
    pub swap_total: u64,
    pub swap_used: u64,
    pub swap_free: u64,
}

#[pyclass]
pub struct PySystem {
    system: System,
}

#[pymethods]
impl PySystem {
    #[new]
    fn new() -> Self {
        // CPU + memory only: callers of PySystem never need disks, networks or
        // process enumeration, and new_all()/refresh_all() would pay for them.
        let mut system = System::new();
        system.refresh_cpu();
        system.refresh_memory();
        Self { system }
    }

    fn refresh(&mut self) {
        self.system.refresh_cpu();
        self.system.refresh_memory();
    }

    fn get_info(&self) -> PyResult<PySystemInfo> {
        let total = self.system.total_memory();
        let used = self.system.used_memory();
        let swap_total = self.system.total_swap();
        let swap_used = self.system.used_swap();

        let cpu_brand = if let Some(cpu) = self.system.cpus().first() {
            cpu.brand().to_string()
        } else {
            "Unknown".to_string()
        };

        let cpu_frequency = if let Some(cpu) = self.system.cpus().first() {
            cpu.frequency()
        } else {
            0
        };

        Ok(PySystemInfo {
            os_name: System::name().unwrap_or_else(|| "Windows".to_string()),
            os_version: System::os_version().unwrap_or_else(|| "Unknown".to_string()),
            kernel_version: System::kernel_version().unwrap_or_else(|| "Unknown".to_string()),
            hostname: System::host_name().unwrap_or_else(|| "Unknown".to_string()),
            uptime: System::uptime(),
            boot_time: 0,
            cpu_count: self.system.cpus().len(),
            cpu_brand,
            cpu_frequency,
            total_memory: total,
            used_memory: used,
            total_swap: swap_total,
            used_swap: swap_used,
            load_average: PyLoadAverage { one: 0.0, five: 0.0, fifteen: 0.0 },
            processes_count: self.system.processes().len(),
        })
    }

    fn get_memory_summary(&self) -> PyResult<PyMemorySummary> {
        let total = self.system.total_memory();
        let used = self.system.used_memory();
        let free = self.system.free_memory();
        let available = total.saturating_sub(used);
        let swap_total = self.system.total_swap();
        let swap_used = self.system.used_swap();
        let swap_free = swap_total.saturating_sub(swap_used);

        Ok(PyMemorySummary {
            total,
            used,
            available,
            free,
            swap_total,
            swap_used,
            swap_free,
        })
    }

    fn get_processes_count(&self) -> usize {
        self.system.processes().len()
    }

    fn get_cpu_usage(&self) -> f64 {
        let mut total = 0.0;
        for cpu in self.system.cpus() {
            total += cpu.cpu_usage() as f64;
        }
        if self.system.cpus().is_empty() {
            0.0
        } else {
            total / self.system.cpus().len() as f64
        }
    }
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PySystemInfo {
    #[pyo3(get, set)]
    pub os_name: String,
    #[pyo3(get, set)]
    pub os_version: String,
    #[pyo3(get, set)]
    pub kernel_version: String,
    #[pyo3(get, set)]
    pub hostname: String,
    #[pyo3(get, set)]
    pub uptime: u64,
    #[pyo3(get, set)]
    pub boot_time: u64,
    #[pyo3(get, set)]
    pub cpu_count: usize,
    #[pyo3(get, set)]
    pub cpu_brand: String,
    #[pyo3(get, set)]
    pub cpu_frequency: u64,
    #[pyo3(get, set)]
    pub total_memory: u64,
    #[pyo3(get, set)]
    pub used_memory: u64,
    #[pyo3(get, set)]
    pub total_swap: u64,
    #[pyo3(get, set)]
    pub used_swap: u64,
    #[pyo3(get, set)]
    pub load_average: PyLoadAverage,
    #[pyo3(get, set)]
    pub processes_count: usize,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyLoadAverage {
    #[pyo3(get, set)]
    pub one: f64,
    #[pyo3(get, set)]
    pub five: f64,
    #[pyo3(get, set)]
    pub fifteen: f64,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyMemorySummary {
    #[pyo3(get, set)]
    pub total: u64,
    #[pyo3(get, set)]
    pub used: u64,
    #[pyo3(get, set)]
    pub available: u64,
    #[pyo3(get, set)]
    pub free: u64,
    #[pyo3(get, set)]
    pub swap_total: u64,
    #[pyo3(get, set)]
    pub swap_used: u64,
    #[pyo3(get, set)]
    pub swap_free: u64,
}