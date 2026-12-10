//! Server-side widgets and the generic state view contract.

pub mod cava;
pub mod clock;
pub mod cpu;
pub mod ram;
pub mod temp;
pub mod util;
pub mod volume;

use serde_json::Value;

/// Base interface for server-side widgets.
pub trait Widget: Send {
    fn interval(&self) -> f64;
    fn state(&mut self) -> Result<Value, String>;
    fn handle_input(&mut self, _data: &Value) -> Result<(), String> {
        Ok(())
    }
}

pub fn ids() -> Vec<&'static str> {
    let mut ids = vec![
        "cava",
        "clock",
        "cpu",
        "cpu_graph",
        "ram",
        "ram_graph",
        "temp",
        "temp_graph",
        "volume",
    ];
    ids.sort_unstable();
    ids
}

pub fn create(id: &str) -> Option<Box<dyn Widget>> {
    match id {
        "cava" => Some(Box::new(cava::CavaWidget::new())),
        "clock" => Some(Box::new(clock::ClockWidget)),
        "cpu" => Some(Box::new(cpu::CpuWidget::new())),
        "cpu_graph" => Some(Box::new(cpu::CpuGraphWidget::new())),
        "ram" => Some(Box::new(ram::RamWidget::new())),
        "ram_graph" => Some(Box::new(ram::RamGraphWidget::new())),
        "temp" => Some(Box::new(temp::TempWidget::new())),
        "temp_graph" => Some(Box::new(temp::TempGraphWidget::new())),
        "volume" => Some(Box::new(volume::VolumeWidget::new())),
        _ => None,
    }
}

/// Parse the optional `hz` input field and return the polling interval.
pub fn parse_hz(data: &Value) -> Option<f64> {
    let raw = data.as_object()?.get("hz")?;
    let hz = match raw {
        Value::Number(number) => number.as_f64()?,
        Value::String(text) => text.parse::<f64>().ok()?,
        _ => return None,
    };
    if !hz.is_finite() {
        return None;
    }
    let rounded = hz.round().clamp(1.0, 60.0) as u32;
    Some(1.0 / rounded as f64)
}

pub fn round1(value: f64) -> f64 {
    (value * 10.0).round() / 10.0
}
