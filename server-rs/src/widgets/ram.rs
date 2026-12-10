//! RAM usage widgets (gauge and scrolling graph).

use std::collections::{HashMap, VecDeque};

use serde_json::{json, Value};

use super::{parse_hz, round1, Widget};

const HISTORY_LEN: usize = 40;
const DEFAULT_INTERVAL: f64 = 1.0 / 30.0;

struct MemoryInfo {
    total: f64,
    used: f64,
    percent: f64,
}

fn read_meminfo() -> Option<HashMap<String, u64>> {
    let text = std::fs::read_to_string("/proc/meminfo").ok()?;
    let mut values = HashMap::new();
    for line in text.lines() {
        let Some((key, rest)) = line.split_once(':') else {
            continue;
        };
        let Some(value) = rest.split_whitespace().next() else {
            continue;
        };
        if let Ok(parsed) = value.parse::<u64>() {
            values.insert(key.trim().to_string(), parsed);
        }
    }
    Some(values)
}

fn memory_info() -> MemoryInfo {
    let Some(values) = read_meminfo() else {
        return MemoryInfo {
            total: 1.0,
            used: 0.0,
            percent: 0.0,
        };
    };
    let total_kb = *values.get("MemTotal").unwrap_or(&1);
    let free_kb = *values.get("MemFree").unwrap_or(&0);
    let available_kb = values
        .get("MemAvailable")
        .copied()
        .unwrap_or_else(|| free_kb + values.get("Buffers").copied().unwrap_or(0));
    let total = (total_kb * 1024) as f64;
    let used = ((total_kb.saturating_sub(available_kb)) * 1024) as f64;
    let percent = if total > 0.0 {
        (used / total) * 100.0
    } else {
        0.0
    };
    MemoryInfo {
        total,
        used,
        percent,
    }
}

pub struct RamWidget {
    interval: f64,
    smoothed: f64,
}

impl RamWidget {
    pub fn new() -> Self {
        Self {
            interval: DEFAULT_INTERVAL,
            smoothed: memory_info().percent,
        }
    }
}

impl Default for RamWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for RamWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let info = memory_info();
        self.smoothed = self.smoothed * 0.78 + info.percent * 0.22;
        let used_gb = if info.total > 0.0 {
            info.used / (1024.0 * 1024.0 * 1024.0)
        } else {
            0.0
        };
        Ok(json!({
            "view": "gauge",
            "label": "RAM",
            "icon": "ram",
            "value": round1(self.smoothed),
            "display": format!("{used_gb:.1}G"),
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        if let Some(interval) = parse_hz(data) {
            self.interval = interval;
        }
        Ok(())
    }
}

pub struct RamGraphWidget {
    interval: f64,
    history: VecDeque<f64>,
}

impl RamGraphWidget {
    pub fn new() -> Self {
        Self {
            interval: DEFAULT_INTERVAL,
            history: VecDeque::from(vec![0.0; HISTORY_LEN]),
        }
    }
}

impl Default for RamGraphWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for RamGraphWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let raw = memory_info().percent;
        let previous = self.history.back().copied().unwrap_or(raw);
        let percent = round1(previous * 0.8 + raw * 0.2);
        self.history.push_back(percent);
        while self.history.len() > HISTORY_LEN {
            self.history.pop_front();
        }
        Ok(json!({
            "view": "graph",
            "label": "💾 RAM",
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
