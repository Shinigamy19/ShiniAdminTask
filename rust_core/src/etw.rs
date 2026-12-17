//! ETW kernel process event collection (S11.4).
//!
//! Consumes the kernel process provider (start/stop) in a background
//! trace session and keeps a bounded ring buffer of events that Python
//! can drain. Starting a kernel trace requires an elevated process;
//! the error is surfaced as-is so adapters can report it cleanly.

use ferrisetw::parser::Parser;
use ferrisetw::provider::kernel_providers::PROCESS_PROVIDER;
use ferrisetw::provider::Provider;
use ferrisetw::schema_locator::SchemaLocator;
use ferrisetw::trace::{KernelTrace, TraceTrait};
use ferrisetw::EventRecord;
use pyo3::prelude::*;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

const DEFAULT_BUFFER_CAP: usize = 10_000;

#[derive(Debug, Clone)]
pub struct ProcessEvent {
    pub kind: String, // "start" | "stop"
    pub pid: u32,
    pub parent_pid: u32,
    pub image_name: String,
    pub command_line: String,
    pub timestamp_unix_us: u64,
}

/// Bounded event buffer shared between the ETW callback thread and Python.
pub struct EventBuffer {
    events: VecDeque<ProcessEvent>,
    cap: usize,
    dropped: u64,
}

impl EventBuffer {
    pub fn new(cap: usize) -> Self {
        Self {
            events: VecDeque::new(),
            cap,
            dropped: 0,
        }
    }

    pub fn push(&mut self, event: ProcessEvent) {
        while self.events.len() >= self.cap {
            self.events.pop_front();
            self.dropped += 1;
        }
        self.events.push_back(event);
    }

    pub fn drain(&mut self) -> Vec<ProcessEvent> {
        self.events.drain(..).collect()
    }

    pub fn len(&self) -> usize {
        self.events.len()
    }

    pub fn dropped(&self) -> u64 {
        self.dropped
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(pid: u32) -> ProcessEvent {
        ProcessEvent {
            kind: "start".into(),
            pid,
            parent_pid: 0,
            image_name: String::new(),
            command_line: String::new(),
            timestamp_unix_us: 0,
        }
    }

    #[test]
    fn buffer_drops_oldest_beyond_cap() {
        let mut buf = EventBuffer::new(3);
        for pid in 1..=5u32 {
            buf.push(event(pid));
        }
        assert_eq!(buf.len(), 3);
        assert_eq!(buf.dropped(), 2);
        let drained = buf.drain();
        assert_eq!(drained[0].pid, 3);
        assert_eq!(drained.last().unwrap().pid, 5);
        assert_eq!(buf.len(), 0);
    }

    #[test]
    fn drain_is_empty_after_drain() {
        let mut buf = EventBuffer::new(2);
        buf.push(event(1));
        buf.drain();
        assert_eq!(buf.drain().len(), 0);
    }
}

#[pyclass]
pub struct PyEtwMonitor {
    buffer: Arc<Mutex<EventBuffer>>,
    trace: Arc<Mutex<Option<KernelTrace>>>,
    running: Arc<AtomicBool>,
}

fn event_to_pydict(py: Python<'_>, e: ProcessEvent) -> PyObject {
    use pyo3::types::PyDict;
    let dict = PyDict::new(py);
    let _ = dict.set_item("kind", e.kind);
    let _ = dict.set_item("pid", e.pid);
    let _ = dict.set_item("parent_pid", e.parent_pid);
    let _ = dict.set_item("image_name", e.image_name);
    let _ = dict.set_item("command_line", e.command_line);
    let _ = dict.set_item("timestamp_unix_us", e.timestamp_unix_us);
    dict.into()
}

fn parse_process_event(record: &EventRecord, locator: &SchemaLocator) -> Result<ProcessEvent, String> {
    let schema = locator
        .event_schema(record)
        .map_err(|e| format!("schema: {e:?}"))?;
    let opcode = record.opcode();
    let kind = match opcode {
        1 => "start",
        2 => "stop",
        _ => return Err(format!("ignoring opcode {opcode}")),
    };

    let parser = Parser::create(record, &schema);
    // Kernel Process Start carries NewProcessId/ParentProcessId/ImageName;
    // Stop carries ProcessId. Parse defensively: unknown layouts stay useful.
    let pid = parser
        .try_parse::<u32>("NewProcessId")
        .or_else(|_| parser.try_parse::<u32>("ProcessId"))
        .unwrap_or(0);
    let parent_pid = parser.try_parse::<u32>("ParentProcessId").unwrap_or(0);
    let image_name = parser
        .try_parse::<String>("ImageName")
        .or_else(|_| parser.try_parse::<String>("FileName"))
        .unwrap_or_default();
    let command_line = parser.try_parse::<String>("CommandLine").unwrap_or_default();

    // Timestamp: raw filetime from the event header -> unix microseconds.
    let filetime = record.raw_timestamp().max(0) as u64;
    let timestamp_unix_us = filetime.saturating_sub(116_444_736_000_000_000) / 10;

    Ok(ProcessEvent {
        kind: kind.to_string(),
        pid,
        parent_pid,
        image_name,
        command_line,
        timestamp_unix_us,
    })
}

#[pymethods]
impl PyEtwMonitor {
    #[new]
    fn new() -> Self {
        Self {
            buffer: Arc::new(Mutex::new(EventBuffer::new(DEFAULT_BUFFER_CAP))),
            trace: Arc::new(Mutex::new(None)),
            running: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Start a kernel trace session. Requires an elevated process.
    fn start(&self) -> PyResult<()> {
        if self.running.load(Ordering::SeqCst) {
            return Ok(());
        }
        self.buffer.lock().unwrap().drain();

        let buffer = self.buffer.clone();

        let provider = Provider::kernel(&PROCESS_PROVIDER)
            .add_callback(move |record: &EventRecord, locator: &SchemaLocator| {
                if let Ok(event) = parse_process_event(record, locator) {
                    buffer.lock().unwrap().push(event);
                }
            })
            .build();

        let (trace, handle) = ferrisetw::trace::KernelTrace::new()
            .enable(provider)
            .start()
            .map_err(|e| pyo3::exceptions::PyOSError::new_err(format!("ETW start failed (needs admin): {e:?}")))?;

        std::thread::spawn(move || {
            let _ = KernelTrace::process_from_handle(handle);
        });

        *self.trace.lock().unwrap() = Some(trace);
        self.running.store(true, Ordering::SeqCst);
        Ok(())
    }

    /// Stop the trace session.
    fn stop(&self) {
        if let Some(trace) = self.trace.lock().unwrap().take() {
            trace.stop();
        }
        self.running.store(false, Ordering::SeqCst);
    }

    fn drain(&self, py: Python<'_>) -> Vec<PyObject> {
        self.buffer
            .lock()
            .unwrap()
            .drain()
            .into_iter()
            .map(|e| event_to_pydict(py, e))
            .collect()
    }

    #[getter]
    fn running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }

    #[getter]
    fn pending(&self) -> usize {
        self.buffer.lock().unwrap().len()
    }

    #[getter]
    fn dropped(&self) -> u64 {
        self.buffer.lock().unwrap().dropped()
    }
}
