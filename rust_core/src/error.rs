//! Error types for ShiniAdminTask

use thiserror::Error;
use pyo3::prelude::*;

#[derive(Error, Debug)]
pub enum ShiniError {
    #[error("IO error: {0}")]
    Io(#[from] std::io::Error),
    
    #[error("System error: {0}")]
    Sysinfo(String),
    
    #[error("Database error: {0}")]
    Database(#[from] rusqlite::Error),
    
    #[cfg(windows)]
    #[error("Windows API error: {0}")]
    Windows(#[from] windows::core::Error),
    
    #[error("JSON error: {0}")]
    Json(#[from] serde_json::Error),
    
    #[error("Anyhow error: {0}")]
    Anyhow(#[from] anyhow::Error),
    
    #[error("Process not found: {0}")]
    ProcessNotFound(u32),
    
    #[error("Permission denied: {0}")]
    PermissionDenied(String),
    
    #[error("Invalid argument: {0}")]
    InvalidArgument(String),
    
    #[error("Hardware monitoring error: {0}")]
    Hardware(String),
    
    #[error("Not implemented: {0}")]
    NotImplemented(String),
}

pub type ShiniResult<T> = Result<T, ShiniError>;

#[pyclass]
#[derive(Debug, Clone)]
pub struct PyShiniError {
    pub message: String,
    pub kind: String,
}

#[pymethods]
impl PyShiniError {
    #[new]
    fn new(message: String, kind: String) -> Self {
        Self { message, kind }
    }
    
    #[getter]
    fn message(&self) -> &str {
        &self.message
    }
    
    #[getter]
    fn kind(&self) -> &str {
        &self.kind
    }
    
    fn __repr__(&self) -> String {
        format!("PyShiniError(kind={}, message={})", self.kind, self.message)
    }
}

impl From<ShiniError> for PyShiniError {
    fn from(err: ShiniError) -> Self {
        let kind = match &err {
            ShiniError::Io(_) => "Io",
            ShiniError::Sysinfo(_) => "Sysinfo",
            ShiniError::Database(_) => "Database",
            #[cfg(windows)]
            ShiniError::Windows(_) => "Windows",
            ShiniError::Json(_) => "Json",
            ShiniError::Anyhow(_) => "Anyhow",
            ShiniError::ProcessNotFound(_) => "ProcessNotFound",
            ShiniError::PermissionDenied(_) => "PermissionDenied",
            ShiniError::InvalidArgument(_) => "InvalidArgument",
            ShiniError::Hardware(_) => "Hardware",
            ShiniError::NotImplemented(_) => "NotImplemented",
        };
        Self {
            message: err.to_string(),
            kind: kind.to_string(),
        }
    }
}