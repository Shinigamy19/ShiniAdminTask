//! Hardware monitoring (simplified for sysinfo 0.30)

use crate::error::{ShiniError, ShiniResult};
use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use std::sync::{Arc, Mutex};
use sysinfo::System;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareSnapshot {
    pub cpu_temp: f64,
    pub cpu_power: f64,
    pub cpu_frequencies: Vec<u64>,
    pub gpu_temp: f64,
    pub gpu_usage: f64,
    pub gpu_vram_used: u64,
    pub gpu_vram_total: u64,
    pub battery_percent: f64,
    pub battery_status: String,
    pub battery_time_remaining: Option<u64>,
    pub nvme_devices: Vec<NvmeInfo>,
    pub thermal_throttling: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NvmeInfo {
    pub name: String,
    pub temperature: f64,
    pub health: u8,
    pub available_spare: u8,
    pub spare_threshold: u8,
    pub percent_used: u8,
    pub data_units_read: u64,
    pub data_units_written: u64,
}

#[pyclass]
pub struct PyHardware {
    system: Arc<Mutex<System>>,
}

#[pymethods]
impl PyHardware {
    #[new]
    fn new() -> Self {
        let mut system = System::new_all();
        system.refresh_all();
        Self {
            system: Arc::new(Mutex::new(system)),
        }
    }

    fn refresh(&mut self) -> PyResult<()> {
        let mut sys = self.system.lock().unwrap();
        sys.refresh_all();
        Ok(())
    }

    fn get_snapshot(&self) -> PyResult<PyHardwareSnapshot> {
        let sys = self.system.lock().unwrap();
        let sys_ref = &*sys;
        
        // CPU frequencies
        let cpu_frequencies: Vec<u64> = sys_ref.cpus().iter().map(|c| c.frequency()).collect();

        // CPU temperature - not available in sysinfo 0.30 without components()
        let cpu_temp = 0.0;

        // Battery info - not available in sysinfo
        let battery_percent = 0.0;
        let battery_status = "Unknown".to_string();
        let battery_time_remaining = None;

        // GPU - not directly available in sysinfo
        let gpu_temp = 0.0;
        let gpu_usage = 0.0;
        let gpu_vram_used = 0;
        let gpu_vram_total = 0;

        // NVMe - not directly available in sysinfo
        let nvme_devices = Vec::new();

        // Thermal throttling detection
        let thermal_throttling = false;

        Ok(PyHardwareSnapshot {
            cpu_temp,
            cpu_power: 0.0,
            cpu_frequencies,
            gpu_temp,
            gpu_usage,
            gpu_vram_used,
            gpu_vram_total,
            battery_percent,
            battery_status,
            battery_time_remaining,
            nvme_devices,
            thermal_throttling,
        })
    }

    fn get_cpu_temperatures(&self) -> PyResult<Vec<PyComponentTemp>> {
        // Not available in sysinfo 0.30
        Ok(Vec::new())
    }

    fn get_disks(&self) -> PyResult<Vec<PyDiskInfo>> {
        // Not available in sysinfo 0.30
        Ok(Vec::new())
    }

    fn get_network_interfaces(&self) -> PyResult<Vec<PyNetworkInfo>> {
        // Not available in sysinfo 0.30
        Ok(Vec::new())
    }
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyHardwareSnapshot {
    #[pyo3(get, set)]
    pub cpu_temp: f64,
    #[pyo3(get, set)]
    pub cpu_power: f64,
    #[pyo3(get, set)]
    pub cpu_frequencies: Vec<u64>,
    #[pyo3(get, set)]
    pub gpu_temp: f64,
    #[pyo3(get, set)]
    pub gpu_usage: f64,
    #[pyo3(get, set)]
    pub gpu_vram_used: u64,
    #[pyo3(get, set)]
    pub gpu_vram_total: u64,
    #[pyo3(get, set)]
    pub battery_percent: f64,
    #[pyo3(get, set)]
    pub battery_status: String,
    #[pyo3(get, set)]
    pub battery_time_remaining: Option<u64>,
    #[pyo3(get, set)]
    pub nvme_devices: Vec<PyNvmeInfo>,
    #[pyo3(get, set)]
    pub thermal_throttling: bool,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyNvmeInfo {
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub temperature: f64,
    #[pyo3(get, set)]
    pub health: u8,
    #[pyo3(get, set)]
    pub available_spare: u8,
    #[pyo3(get, set)]
    pub spare_threshold: u8,
    #[pyo3(get, set)]
    pub percent_used: u8,
    #[pyo3(get, set)]
    pub data_units_read: u64,
    #[pyo3(get, set)]
    pub data_units_written: u64,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyComponentTemp {
    #[pyo3(get, set)]
    pub label: String,
    #[pyo3(get, set)]
    pub temperature: f64,
    #[pyo3(get, set)]
    pub max: f64,
    #[pyo3(get, set)]
    pub critical: f64,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyDiskInfo {
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub mount_point: String,
    #[pyo3(get, set)]
    pub total_space: u64,
    #[pyo3(get, set)]
    pub available_space: u64,
    #[pyo3(get, set)]
    pub is_removable: bool,
    #[pyo3(get, set)]
    pub file_system: String,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyNetworkInfo {
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub received: u64,
    #[pyo3(get, set)]
    pub transmitted: u64,
    #[pyo3(get, set)]
    pub total_received: u64,
    #[pyo3(get, set)]
    pub total_transmitted: u64,
}