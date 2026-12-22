//! ShiniAdminTask Rust Core - High-performance process scanning, history storage, and hardware monitoring

pub mod error;
pub mod process;
pub mod history;
pub mod hardware;
pub mod system;
#[cfg(windows)]
pub mod etw;

use pyo3::prelude::*;
use pyo3::types::PyDict;

#[pymodule]
fn shini_core(_py: Python, m: &PyModule) -> PyResult<()> {
    m.add_class::<error::PyShiniError>()?;
    m.add_class::<process::PyProcessScanner>()?;
    m.add_class::<process::PyProcessInfo>()?;
    m.add_class::<process::PyProcessTreeNode>()?;
    m.add_class::<history::PyHistory>()?;
    m.add_class::<history::PyHistoryEntry>()?;
    m.add_class::<history::PyProcessHistoryEntry>()?;
    m.add_class::<hardware::PyHardware>()?;
    m.add_class::<hardware::PyHardwareSnapshot>()?;
    m.add_class::<hardware::PyNvmeInfo>()?;
    m.add_class::<hardware::PyComponentTemp>()?;
    m.add_class::<hardware::PyDiskInfo>()?;
    m.add_class::<hardware::PyNetworkInfo>()?;
    m.add_class::<system::PySystem>()?;
    m.add_class::<system::PySystemInfo>()?;
    m.add_class::<system::PyLoadAverage>()?;
    m.add_class::<system::PyMemorySummary>()?;
    #[cfg(windows)]
    m.add_class::<etw::PyEtwMonitor>()?;
    Ok(())
}

#[pymodule]
fn _shini_core(py: Python, m: &PyModule) -> PyResult<()> {
    shini_core(py, m)
}