//! History storage and management

use crate::error::{ShiniError, ShiniResult};
use pyo3::prelude::*;
use pyo3::exceptions::PyIOError;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use chrono::{DateTime, Utc};
use rusqlite::{params, Connection, Error as RusqliteError};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HistoryEntry {
    pub ts: u64,
    pub cpu_pct: f64,
    pub mem_used: u64,
    pub mem_total: u64,
    pub disk_read_bps: u64,
    pub disk_write_bps: u64,
    pub net_recv_bps: u64,
    pub net_sent_bps: u64,
    pub gpu_pct: f64,
    pub gpu_mem_used: u64,
    pub gpu_mem_total: u64,
    pub cpu_temp: f64,
    pub cpu_power: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessHistoryEntry {
    pub ts: u64,
    pub pid: u32,
    pub name: String,
    pub cpu_pct: f64,
    pub mem_mb: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SnapshotDiff {
    pub ts1: u64,
    pub ts2: u64,
    pub differences: Vec<DiffEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiffEntry {
    pub metric: String,
    pub old_value: f64,
    pub new_value: f64,
    pub change_pct: f64,
}

#[pyclass]
pub struct PyHistory {
    conn: Arc<Mutex<Connection>>,
    db_path: String,
}

fn to_pyioerr(e: impl std::fmt::Display) -> PyErr {
    PyIOError::new_err(e.to_string())
}

#[pymethods]
impl PyHistory {
    #[new]
    fn new(db_path: String) -> PyResult<Self> {
        let conn = Connection::open(&db_path).map_err(to_pyioerr)?;
        
        // Enable WAL mode for better concurrency - use execute_batch for PRAGMAs that return results
        conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-32768;").map_err(to_pyioerr)?;
        
        // Create tables
        conn.execute(
            "CREATE TABLE IF NOT EXISTS snapshots (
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
            )",
            [],
        ).map_err(to_pyioerr)?;

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON snapshots(ts)",
            [],
        ).map_err(to_pyioerr)?;

        conn.execute(
            "CREATE TABLE IF NOT EXISTS process_history (
                ts INTEGER,
                pid INTEGER,
                name TEXT,
                cpu_pct REAL,
                mem_mb INTEGER,
                PRIMARY KEY (ts, pid)
            )",
            [],
        ).map_err(to_pyioerr)?;

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_process_history_ts ON process_history(ts)",
            [],
        ).map_err(to_pyioerr)?;

        Ok(Self {
            conn: Arc::new(Mutex::new(conn)),
            db_path,
        })
    }

    fn record_snapshot(&self, entry: PyHistoryEntry) -> PyResult<()> {
        let conn = self.conn.lock().unwrap();
        conn.execute(
            "INSERT OR REPLACE INTO snapshots (ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps, net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total, cpu_temp, cpu_power)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)",
            params![
                entry.ts,
                entry.cpu_pct,
                entry.mem_used,
                entry.mem_total,
                entry.disk_read_bps,
                entry.disk_write_bps,
                entry.net_recv_bps,
                entry.net_sent_bps,
                entry.gpu_pct,
                entry.gpu_mem_used,
                entry.gpu_mem_total,
                entry.cpu_temp,
                entry.cpu_power,
            ],
        ).map_err(to_pyioerr)?;
        Ok(())
    }

    fn record_process_snapshot(&self, entries: Vec<PyProcessHistoryEntry>) -> PyResult<()> {
        let conn = self.conn.lock().unwrap();
        let tx = conn.unchecked_transaction().map_err(to_pyioerr)?;
        
        for entry in entries {
            tx.execute(
                "INSERT OR REPLACE INTO process_history (ts, pid, name, cpu_pct, mem_mb)
                 VALUES (?1, ?2, ?3, ?4, ?5)",
                params![entry.ts, entry.pid, entry.name, entry.cpu_pct, entry.mem_mb],
            ).map_err(to_pyioerr)?;
        }
        
        tx.commit().map_err(to_pyioerr)?;
        Ok(())
    }

    fn get_range(&self, start_ms: u64, end_ms: u64, limit: usize) -> PyResult<Vec<PyHistoryEntry>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare(
            "SELECT ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps, net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total, cpu_temp, cpu_power
             FROM snapshots WHERE ts BETWEEN ?1 AND ?2 ORDER BY ts LIMIT ?3"
        ).map_err(to_pyioerr)?;
        
        let rows = stmt.query_map(params![start_ms as i64, end_ms as i64, limit as i64], |row| {
            Ok(PyHistoryEntry {
                ts: row.get(0)?,
                cpu_pct: row.get(1)?,
                mem_used: row.get(2)?,
                mem_total: row.get(3)?,
                disk_read_bps: row.get(4)?,
                disk_write_bps: row.get(5)?,
                net_recv_bps: row.get(6)?,
                net_sent_bps: row.get(7)?,
                gpu_pct: row.get(8)?,
                gpu_mem_used: row.get(9)?,
                gpu_mem_total: row.get(10)?,
                cpu_temp: row.get(11)?,
                cpu_power: row.get(12)?,
            })
        }).map_err(to_pyioerr)?;
        
        let mut results = Vec::new();
        for row in rows {
            results.push(row.map_err(to_pyioerr)?);
        }
        Ok(results)
    }

    fn get_busiest_processes(&self, ts_ms: u64, limit: usize) -> PyResult<Vec<PyProcessHistoryEntry>> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare(
            "SELECT ts, pid, name, cpu_pct, mem_mb FROM process_history WHERE ts = ?1 ORDER BY cpu_pct DESC LIMIT ?2"
        ).map_err(to_pyioerr)?;
        
        let rows = stmt.query_map(params![ts_ms as i64, limit as i64], |row| {
            Ok(PyProcessHistoryEntry {
                ts: row.get(0)?,
                pid: row.get(1)?,
                name: row.get(2)?,
                cpu_pct: row.get(3)?,
                mem_mb: row.get(4)?,
            })
        }).map_err(to_pyioerr)?;
        
        let mut results = Vec::new();
        for row in rows {
            results.push(row.map_err(to_pyioerr)?);
        }
        Ok(results)
    }

    fn cleanup_old(&self, max_age_days: u32) -> PyResult<u64> {
        let conn = self.conn.lock().unwrap();
        let cutoff = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_millis() as u64
            - (max_age_days as u64 * 24 * 60 * 60 * 1000);
        
        let deleted_snapshots = conn.execute("DELETE FROM snapshots WHERE ts < ?1", params![cutoff as i64]).map_err(to_pyioerr)?;
        let deleted_processes = conn.execute("DELETE FROM process_history WHERE ts < ?1", params![cutoff as i64]).map_err(to_pyioerr)?;
        
        Ok((deleted_snapshots + deleted_processes) as u64)
    }

    fn export_csv(&self, start_ms: u64, end_ms: u64, path: String) -> PyResult<()> {
        let conn = self.conn.lock().unwrap();
        let mut stmt = conn.prepare(
            "SELECT ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps, net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total, cpu_temp, cpu_power
             FROM snapshots WHERE ts BETWEEN ?1 AND ?2 ORDER BY ts"
        ).map_err(to_pyioerr)?;
        
        let rows = stmt.query_map(params![start_ms as i64, end_ms as i64], |row| {
            Ok((
                row.get::<_, u64>(0)?,
                row.get::<_, f64>(1)?,
                row.get::<_, u64>(2)?,
                row.get::<_, u64>(3)?,
                row.get::<_, u64>(4)?,
                row.get::<_, u64>(5)?,
                row.get::<_, u64>(6)?,
                row.get::<_, u64>(7)?,
                row.get::<_, f64>(8)?,
                row.get::<_, u64>(9)?,
                row.get::<_, u64>(10)?,
                row.get::<_, f64>(11)?,
                row.get::<_, f64>(12)?,
            ))
        }).map_err(to_pyioerr)?;

        let mut wtr = csv::Writer::from_path(path).map_err(to_pyioerr)?;
        wtr.write_record(&["timestamp", "cpu_pct", "mem_used", "mem_total", "disk_read_bps", "disk_write_bps", "net_recv_bps", "net_sent_bps", "gpu_pct", "gpu_mem_used", "gpu_mem_total", "cpu_temp", "cpu_power"]).map_err(to_pyioerr)?;
        
        for row in rows {
            let (ts, cpu_pct, mem_used, mem_total, disk_read_bps, disk_write_bps, net_recv_bps, net_sent_bps, gpu_pct, gpu_mem_used, gpu_mem_total, cpu_temp, cpu_power) = row.map_err(to_pyioerr)?;
            wtr.write_record(&[
                &ts.to_string(),
                &cpu_pct.to_string(),
                &mem_used.to_string(),
                &mem_total.to_string(),
                &disk_read_bps.to_string(),
                &disk_write_bps.to_string(),
                &net_recv_bps.to_string(),
                &net_sent_bps.to_string(),
                &gpu_pct.to_string(),
                &gpu_mem_used.to_string(),
                &gpu_mem_total.to_string(),
                &cpu_temp.to_string(),
                &cpu_power.to_string(),
            ]).map_err(to_pyioerr)?;
        }
        
        wtr.flush().map_err(to_pyioerr)?;
        Ok(())
    }
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyHistoryEntry {
    #[pyo3(get, set)]
    pub ts: u64,
    #[pyo3(get, set)]
    pub cpu_pct: f64,
    #[pyo3(get, set)]
    pub mem_used: u64,
    #[pyo3(get, set)]
    pub mem_total: u64,
    #[pyo3(get, set)]
    pub disk_read_bps: u64,
    #[pyo3(get, set)]
    pub disk_write_bps: u64,
    #[pyo3(get, set)]
    pub net_recv_bps: u64,
    #[pyo3(get, set)]
    pub net_sent_bps: u64,
    #[pyo3(get, set)]
    pub gpu_pct: f64,
    #[pyo3(get, set)]
    pub gpu_mem_used: u64,
    #[pyo3(get, set)]
    pub gpu_mem_total: u64,
    #[pyo3(get, set)]
    pub cpu_temp: f64,
    #[pyo3(get, set)]
    pub cpu_power: f64,
}

#[pymethods]
impl PyHistoryEntry {
    #[new]
    fn new() -> Self {
        Self {
            ts: 0,
            cpu_pct: 0.0,
            mem_used: 0,
            mem_total: 0,
            disk_read_bps: 0,
            disk_write_bps: 0,
            net_recv_bps: 0,
            net_sent_bps: 0,
            gpu_pct: 0.0,
            gpu_mem_used: 0,
            gpu_mem_total: 0,
            cpu_temp: 0.0,
            cpu_power: 0.0,
        }
    }
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyProcessHistoryEntry {
    #[pyo3(get, set)]
    pub ts: u64,
    #[pyo3(get, set)]
    pub pid: u32,
    #[pyo3(get, set)]
    pub name: String,
    #[pyo3(get, set)]
    pub cpu_pct: f64,
    #[pyo3(get, set)]
    pub mem_mb: u64,
}

#[pymethods]
impl PyProcessHistoryEntry {
    #[new]
    fn new() -> Self {
        Self {
            ts: 0,
            pid: 0,
            name: String::new(),
            cpu_pct: 0.0,
            mem_mb: 0,
        }
    }
}