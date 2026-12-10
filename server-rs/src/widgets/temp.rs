//! CPU temperature widgets (gauge and scrolling graph).

use std::collections::VecDeque;

use serde_json::{json, Value};

use super::{parse_hz, round1, Widget};

const HISTORY_LEN: usize = 40;
const DEFAULT_INTERVAL: f64 = 1.0 / 30.0;
const PREFERRED_CHIPS: &[&str] = &["coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"];

fn hwmon_entries() -> Vec<(String, Vec<f64>)> {
    let mut groups = Vec::new();
    let Ok(directories) = std::fs::read_dir("/sys/class/hwmon") else {
        return groups;
    };
    let mut directories: Vec<_> = directories
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .collect();
    directories.sort();
    for directory in directories {
        let Ok(name) = std::fs::read_to_string(directory.join("name")) else {
            continue;
        };
        let name = name.trim().to_string();
        let Ok(files) = std::fs::read_dir(&directory) else {
            continue;
        };
        let mut inputs: Vec<_> = files
            .filter_map(Result::ok)
            .map(|entry| entry.file_name().to_string_lossy().to_string())
            .filter(|file| {
                file.starts_with("temp")
                    && file.ends_with("_input")
                    && file[4..file.len() - 6].chars().all(|c| c.is_ascii_digit())
            })
            .collect();
        inputs.sort();
        let mut values = Vec::new();
        for input in inputs {
            if let Ok(text) = std::fs::read_to_string(directory.join(input)) {
                if let Ok(raw) = text.trim().parse::<f64>() {
                    values.push(raw / 1000.0);
                }
            }
        }
        if !values.is_empty() {
            groups.push((name, values));
        }
    }
    groups
}

fn thermal_zone_temp() -> Option<f64> {
    let directories = std::fs::read_dir("/sys/class/thermal").ok()?;
    let mut paths: Vec<_> = directories
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| {
            path.file_name()
                .map(|name| name.to_string_lossy().starts_with("thermal_zone"))
                .unwrap_or(false)
        })
        .collect();
    paths.sort();
    for path in paths {
        let temp_path = path.join("temp");
        let Ok(text) = std::fs::read_to_string(temp_path) else {
            continue;
        };
        let Ok(raw) = text.trim().parse::<f64>() else {
            continue;
        };
        if raw > 0.0 {
            return Some(if raw > 1000.0 { raw / 1000.0 } else { raw });
        }
    }
    None
}

pub fn read_cpu_temp() -> f64 {
    let groups = hwmon_entries();
    for chip in PREFERRED_CHIPS {
        if let Some((_, values)) = groups.iter().find(|(name, _)| name == chip) {
            if let Some(value) = values.first() {
                return *value;
            }
        }
    }
    for (_, values) in &groups {
        if let Some(value) = values.first() {
            return *value;
        }
    }
    thermal_zone_temp().unwrap_or(0.0)
}

pub struct TempWidget {
    interval: f64,
    smoothed: f64,
}

impl TempWidget {
    pub fn new() -> Self {
        Self {
            interval: DEFAULT_INTERVAL,
            smoothed: read_cpu_temp(),
        }
    }
}

impl Default for TempWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for TempWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let raw = read_cpu_temp();
        self.smoothed = self.smoothed * 0.78 + raw * 0.22;
        let temp = round1(self.smoothed);
        Ok(json!({
            "view": "gauge",
            "label": "Temp",
            "icon": "temp",
            "value": temp.clamp(0.0, 100.0),
            "display": format!("{}°", temp.round() as i64),
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        if let Some(interval) = parse_hz(data) {
            self.interval = interval;
        }
        Ok(())
    }
}

pub struct TempGraphWidget {
    interval: f64,
    history: VecDeque<f64>,
}

impl TempGraphWidget {
    pub fn new() -> Self {
        let initial = round1(read_cpu_temp());
        Self {
            interval: DEFAULT_INTERVAL,
            history: VecDeque::from(vec![initial; HISTORY_LEN]),
        }
    }
}

impl Default for TempGraphWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for TempGraphWidget {
    fn interval(&self) -> f64 {
        self.interval
    }

    fn state(&mut self) -> Result<Value, String> {
        let raw = read_cpu_temp();
        let previous = self.history.back().copied().unwrap_or(raw);
        let temp = round1(previous * 0.8 + raw * 0.2);
        self.history.push_back(temp);
        while self.history.len() > HISTORY_LEN {
            self.history.pop_front();
        }
        Ok(json!({
            "view": "graph",
            "label": "🌡️ Temp",
            "value": format!("{}°C", temp.round() as i64),
            "history": self.history.iter().copied().collect::<Vec<_>>(),
            "min": 20,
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
