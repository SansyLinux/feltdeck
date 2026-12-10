//! CPU usage widgets (gauge and scrolling graph).

use std::collections::VecDeque;
use std::sync::Mutex;

use serde_json::{json, Value};

use super::{parse_hz, round1, Widget};

const HISTORY_LEN: usize = 40;
const DEFAULT_INTERVAL: f64 = 1.0 / 30.0;

static CPU_STATE: Mutex<Option<(u64, u64)>> = Mutex::new(None);

fn read_cpu_times() -> Option<(u64, u64)> {
    let text = std::fs::read_to_string("/proc/stat").ok()?;
    let line = text.lines().find(|line| line.starts_with("cpu "))?;
    let values: Vec<u64> = line
        .split_whitespace()
        .skip(1)
        .filter_map(|token| token.parse::<u64>().ok())
        .collect();
    if values.len() < 4 {
        return None;
    }
    // psutil calculates busy as `total - idle - iowait`.
    let idle = values.get(3).copied().unwrap_or(0) + values.get(4).copied().unwrap_or(0);
    let total: u64 = values.iter().take(8).sum();
    Some((idle, total))
}

/// `psutil.cpu_percent(interval=None)` equivalent: usage since the previous call.
pub fn cpu_percent() -> f64 {
    let current = match read_cpu_times() {
        Some(current) => current,
        None => return 0.0,
    };
    let mut state = CPU_STATE.lock().expect("cpu state poisoned");
    let previous = state.replace(current);
    let Some((previous_idle, previous_total)) = previous else {
        return 0.0;
    };
    let total_delta = current.1.saturating_sub(previous_total);
    if total_delta == 0 {
        return 0.0;
    }
    let idle_delta = current.0.saturating_sub(previous_idle);
    let busy_delta = total_delta.saturating_sub(idle_delta);
    (busy_delta as f64 / total_delta as f64) * 100.0
}

pub struct CpuWidget {
    interval: f64,
    smoothed: f64,
}

impl CpuWidget {
    pub fn new() -> Self {
        let initial = cpu_percent();
        Self {
            interval: DEFAULT_INTERVAL,
            smoothed: initial,
        }
    }
}

impl Default for CpuWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for CpuWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let raw = cpu_percent();
        self.smoothed = self.smoothed * 0.78 + raw * 0.22;
        let percent = round1(self.smoothed);
        Ok(json!({
            "view": "gauge",
            "label": "CPU",
            "icon": "cpu",
            "value": percent,
            "display": format!("{}%", percent.round() as i64),
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        if let Some(interval) = parse_hz(data) {
            self.interval = interval;
        }
        Ok(())
    }
}

pub struct CpuGraphWidget {
    interval: f64,
    history: VecDeque<f64>,
}

impl CpuGraphWidget {
    pub fn new() -> Self {
        cpu_percent();
        Self {
            interval: DEFAULT_INTERVAL,
            history: VecDeque::from(vec![0.0; HISTORY_LEN]),
        }
    }
}

impl Default for CpuGraphWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for CpuGraphWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let raw = cpu_percent();
        let previous = self.history.back().copied().unwrap_or(raw);
        let percent = round1(previous * 0.8 + raw * 0.2);
        self.history.push_back(percent);
        while self.history.len() > HISTORY_LEN {
            self.history.pop_front();
        }
        Ok(json!({
            "view": "graph",
            "label": "🖥️ CPU",
            "value": format!("{}%", percent.round() as i64),
            "history": self.history.iter().copied().collect::<Vec<_>>(),
            "min": 0,
            "max": 100,
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        if let Some(interval) = parse_hz(data) {
            self.interval = interval;
        }
        Ok(())
    }
}
