//! Volume widget backed by PipeWire (`wpctl`) or PulseAudio (`pactl`).

use std::time::{Duration, Instant};

use serde_json::{json, Value};

use super::util::{number_field, run_command};
use super::Widget;

const TIMEOUT: Duration = Duration::from_millis(1500);

fn parse_wpctl(output: &str) -> Option<i64> {
    let index = output.find("Volume:")?;
    let rest = &output[index + "Volume:".len()..];
    let token = rest
        .split_whitespace()
        .next()?
        .trim_matches(|c: char| !c.is_ascii_digit() && c != '.');
    let value = token.parse::<f64>().ok()?;
    Some((value * 100.0).round().clamp(0.0, 100.0) as i64)
}

fn parse_pactl(output: &str) -> Option<i64> {
    let percent_index = output.find('%')?;
    let before = &output[..percent_index];
    let digits: String = before
        .chars()
        .rev()
        .take_while(|c| c.is_ascii_digit())
        .collect::<String>()
        .chars()
        .rev()
        .collect();
    if digits.is_empty() {
        return None;
    }
    let value = digits.parse::<i64>().ok()?;
    Some(value.clamp(0, 100))
}

fn read_system_volume() -> Option<i64> {
    if let Some(output) = run_command(&["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], TIMEOUT) {
        if let Some(level) = parse_wpctl(&output) {
            return Some(level);
        }
    }
    if let Some(output) = run_command(&["pactl", "get-sink-volume", "@DEFAULT_SINK@"], TIMEOUT) {
        if let Some(level) = parse_pactl(&output) {
            return Some(level);
        }
    }
    None
}

fn write_system_volume(level: i64) {
    let clamped = level.clamp(0, 100);
    let percent = format!("{clamped}%");
    if run_command(
        &[
            "wpctl",
            "set-volume",
            "@DEFAULT_AUDIO_SINK@",
            percent.as_str(),
        ],
        TIMEOUT,
    )
    .is_some()
    {
        return;
    }
    let _ = run_command(
        &[
            "pactl",
            "set-sink-volume",
            "@DEFAULT_SINK@",
            percent.as_str(),
        ],
        TIMEOUT,
    );
}

pub struct VolumeWidget {
    last_level: i64,
    hold_until: Option<Instant>,
}

impl VolumeWidget {
    pub fn new() -> Self {
        Self {
            last_level: 50,
            hold_until: None,
        }
    }
}

impl Default for VolumeWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Widget for VolumeWidget {
    fn interval(&self) -> f64 {
        1.0
    }

    fn state(&mut self) -> Result<Value, String> {
        let now = Instant::now();
        if self.hold_until.is_none_or(|hold| now >= hold) {
            if let Some(level) = read_system_volume() {
                self.last_level = level;
            }
        }
        Ok(json!({
            "view": "slider",
            "label": "Volume",
            "value": self.last_level,
            "min": 0,
            "max": 100,
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        let Some(value) = number_field(data, "value") else {
            return Ok(());
        };
        if !value.is_finite() {
            return Ok(());
        }
        let level = value.round().clamp(0.0, 100.0) as i64;
        self.last_level = level;
        self.hold_until = Some(Instant::now() + Duration::from_secs(1));
        write_system_volume(level);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_volume_outputs() {
        assert_eq!(parse_wpctl("Volume: 0.65\n"), Some(65));
        assert_eq!(
            parse_pactl("Volume: front-left: 65536 /  72% / -8.53 dB"),
            Some(72)
        );
    }
}
