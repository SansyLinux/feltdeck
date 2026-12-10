//! Clock widget.

use chrono::{Datelike, Local};
use serde_json::{json, Value};

use super::Widget;

pub struct ClockWidget;

impl Widget for ClockWidget {
    fn interval(&self) -> f64 {
        1.0
    }

    fn state(&mut self) -> Result<Value, String> {
        let now = Local::now();
        Ok(json!({
            "view": "text",
            "label": "Clock",
            "value": now.format("%H:%M").to_string(),
            "sub": format!("{} {} {}", now.format("%a"), now.day(), now.format("%b")),
        }))
    }
}
