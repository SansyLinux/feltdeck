//! Logging that never corrupts the terminal UI.
//!
//! In TUI mode every record is written to an in-memory ring buffer. In plain
//! console mode records go to stderr, never stdout (stdout is reserved for the
//! pairing banner and `--find-matugen` output).

use std::collections::VecDeque;
use std::io::Write;
use std::sync::{Arc, Mutex};

use chrono::Local;
use log::{Level, LevelFilter, Log, Metadata, Record};

pub struct RingBuffer {
    lines: Mutex<VecDeque<String>>,
    max_len: usize,
}

impl RingBuffer {
    pub fn new(max_len: usize) -> Self {
        Self {
            lines: Mutex::new(VecDeque::with_capacity(max_len)),
            max_len,
        }
    }

    fn push(&self, line: String) {
        let Ok(mut lines) = self.lines.lock() else {
            return;
        };
        if lines.len() == self.max_len {
            lines.pop_front();
        }
        lines.push_back(line);
    }

    pub fn snapshot(&self) -> Vec<String> {
        self.lines
            .lock()
            .map(|lines| lines.iter().cloned().collect())
            .unwrap_or_default()
    }

    pub fn recent(&self, count: usize) -> Vec<String> {
        let lines = self.snapshot();
        let start = lines.len().saturating_sub(count);
        lines[start..].to_vec()
    }
}

struct FeltdeckLogger {
    ring: Option<Arc<RingBuffer>>,
    console: bool,
}

impl Log for FeltdeckLogger {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        metadata.level() <= Level::Info
    }

    fn log(&self, record: &Record<'_>) {
        if !self.enabled(record.metadata()) {
            return;
        }
        let level = match record.level() {
            Level::Error => "ERROR",
            Level::Warn => "WARN",
            Level::Info => "INFO",
            Level::Debug => "DEBUG",
            Level::Trace => "TRACE",
        };
        let message = format!("{}", record.args());
        if let Some(ring) = &self.ring {
            let line = format!(
                "{} {:<5} {}",
                Local::now().format("%H:%M:%S"),
                level,
                message
            );
            ring.push(line);
        }
        if self.console {
            let target = record.target();
            let line = format!(
                "{} {} {}: {}",
                Local::now().format("%Y-%m-%d %H:%M:%S%.3f"),
                level,
                target,
                message
            );
            let _ = writeln!(std::io::stderr(), "{line}");
        }
    }

    fn flush(&self) {
        let _ = std::io::stderr().flush();
    }
}

/// Install the global logger. Returns the ring buffer in TUI mode.
pub fn init(use_tui: bool) -> Arc<RingBuffer> {
    let ring = Arc::new(RingBuffer::new(200));
    let logger = FeltdeckLogger {
        ring: if use_tui {
            Some(Arc::clone(&ring))
        } else {
            None
        },
        console: !use_tui,
    };
    let _ = log::set_boxed_logger(Box::new(logger));
    log::set_max_level(LevelFilter::Info);
    ring
}
