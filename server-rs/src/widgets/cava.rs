//! Audio spectrum visualizer using `cava`, with a `parec` + Goertzel fallback.

use std::fs;
use std::io::{BufRead, BufReader, Read};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use super::util::{number_field, run_command, which};
use super::Widget;

const SAMPLE_RATE: usize = 22050;
const CHUNK_SAMPLES: usize = 1024;
const CHUNK_BYTES: usize = CHUNK_SAMPLES * 2;
const DEFAULT_BARS: usize = 64;
const MIN_BARS: usize = 4;
const MAX_BARS: usize = 128;
const IDLE_TIMEOUT: Duration = Duration::from_secs(3);
static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

fn hann_window() -> &'static [f64] {
    static HANN: OnceLock<Vec<f64>> = OnceLock::new();
    HANN.get_or_init(|| {
        (0..CHUNK_SAMPLES)
            .map(|n| {
                0.5 * (1.0
                    - (2.0 * std::f64::consts::PI * n as f64 / (CHUNK_SAMPLES - 1) as f64).cos())
            })
            .collect()
    })
}

fn band_coeffs(bands: usize) -> Vec<f64> {
    let freqs: Vec<f64> = if bands <= 1 {
        vec![200.0]
    } else {
        (0..bands)
            .map(|index| 50.0 * (9500.0f64 / 50.0).powf(index as f64 / (bands - 1) as f64))
            .collect()
    };
    freqs
        .into_iter()
        .map(|freq| {
            2.0 * (2.0 * std::f64::consts::PI * (freq * CHUNK_SAMPLES as f64 / SAMPLE_RATE as f64)
                / CHUNK_SAMPLES as f64)
                .cos()
        })
        .collect()
}

fn default_monitor_device() -> Option<String> {
    if !which("pactl") {
        return None;
    }
    let output = run_command(&["pactl", "get-default-sink"], Duration::from_millis(1500))?;
    let sink = output.trim();
    if sink.is_empty() {
        return None;
    }
    Some(format!("{sink}.monitor"))
}

fn compute_bands(samples: &[i16], coeffs: &[f64], sens: &mut f64) -> Vec<f64> {
    let hann = hann_window();
    let windowed: Vec<f64> = samples
        .iter()
        .take(CHUNK_SAMPLES)
        .enumerate()
        .map(|(index, sample)| *sample as f64 * hann[index] / 32768.0)
        .collect();
    let bands = coeffs.len();
    let denominator = bands.saturating_sub(1).max(1) as f64;
    let mut raw = Vec::with_capacity(bands);
    for (index, coeff) in coeffs.iter().enumerate() {
        let mut s_prev = 0.0;
        let mut s_prev2 = 0.0;
        for sample in &windowed {
            let s = sample + coeff * s_prev - s_prev2;
            s_prev2 = s_prev;
            s_prev = s;
        }
        let power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2;
        let magnitude = power.max(0.0).sqrt() / (CHUNK_SAMPLES as f64 * 0.25);
        let boost = 1.0 + (index as f64 / denominator) * 2.2;
        let value = (magnitude * *sens * boost).powf(0.72) * 100.0;
        raw.push(value);
    }
    let peak = raw.iter().copied().fold(0.0f64, f64::max);
    if peak > 96.0 {
        *sens = (*sens * 0.90).max(0.5);
    } else if peak > 1.0 && peak < 68.0 {
        *sens = (*sens * 1.04).min(40.0);
    }
    raw.into_iter()
        .map(|value| value.clamp(0.0, 100.0))
        .collect()
}

struct CavaShared {
    bars_count: usize,
    bars: Vec<i32>,
    last_poll: Instant,
    restart_requested: bool,
    process: Option<Child>,
}

pub struct CavaWidget {
    shared: Arc<Mutex<CavaShared>>,
    reader: Option<JoinHandle<()>>,
}

impl CavaWidget {
    pub fn new() -> Self {
        Self {
            shared: Arc::new(Mutex::new(CavaShared {
                bars_count: DEFAULT_BARS,
                bars: vec![0; DEFAULT_BARS],
                last_poll: Instant::now(),
                restart_requested: false,
                process: None,
            })),
            reader: None,
        }
    }

    fn ensure_reader(&mut self) {
        if self
            .reader
            .as_ref()
            .is_some_and(|handle| !handle.is_finished())
        {
            return;
        }
        if !which("cava") && !which("parec") {
            return;
        }
        let shared = Arc::clone(&self.shared);
        self.reader = Some(thread::spawn(move || reader_loop(shared)));
    }
}

impl Default for CavaWidget {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for CavaWidget {
    fn drop(&mut self) {
        if let Ok(mut state) = self.shared.lock() {
            if let Some(mut child) = state.process.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

impl Widget for CavaWidget {
    fn interval(&self) -> f64 {
        0.035
    }

    fn state(&mut self) -> Result<Value, String> {
        {
            let mut state = self.shared.lock().map_err(|_| "cava state poisoned")?;
            state.last_poll = Instant::now();
        }
        self.ensure_reader();
        let bars = {
            let state = self.shared.lock().map_err(|_| "cava state poisoned")?;
            state.bars.clone()
        };
        Ok(json!({
            "view": "bars",
            "label": "Audio",
            "bars": bars,
        }))
    }

    fn handle_input(&mut self, data: &Value) -> Result<(), String> {
        let Some(value) = number_field(data, "bars") else {
            return Ok(());
        };
        if !value.is_finite() {
            return Ok(());
        }
        let count = (value.round() as i64).clamp(MIN_BARS as i64, MAX_BARS as i64) as usize;
        let mut state = self.shared.lock().map_err(|_| "cava state poisoned")?;
        if count == state.bars_count {
            return Ok(());
        }
        state.bars_count = count;
        state.bars = vec![0; count];
        state.restart_requested = true;
        if let Some(process) = state.process.as_mut() {
            let _ = process.kill();
        }
        Ok(())
    }
}

fn reader_loop(shared: Arc<Mutex<CavaShared>>) {
    loop {
        let (bars_count, cava_available) = {
            let mut state = match shared.lock() {
                Ok(state) => state,
                Err(_) => return,
            };
            state.restart_requested = false;
            (state.bars_count, which("cava"))
        };
        if cava_available {
            run_cava(&shared, bars_count);
        } else if which("parec") {
            run_parec(&shared, bars_count);
        } else {
            return;
        }

        let (restart, idle) = match shared.lock() {
            Ok(state) => (
                state.restart_requested,
                state.last_poll.elapsed() > IDLE_TIMEOUT,
            ),
            Err(_) => return,
        };
        if !restart || idle {
            break;
        }
    }
}

fn cleanup_process(shared: &Arc<Mutex<CavaShared>>, bars_count: usize) {
    let process = match shared.lock() {
        Ok(mut state) => state.process.take(),
        Err(_) => None,
    };
    if let Some(mut child) = process {
        let _ = child.kill();
        let _ = child.wait();
    }
    if let Ok(mut state) = shared.lock() {
        let restart = state.restart_requested;
        if !restart {
            state.bars = vec![0; bars_count];
        }
    }
}

fn cava_config(bars: usize) -> String {
    format!(
        "[general]\nbars = {bars}\nframerate = 30\nautosens = 1\n\n\
         [output]\nmethod = raw\nraw_target = /dev/stdout\ndata_format = ascii\n\
         ascii_max_range = 100\nbar_delimiter = 59\nframe_delimiter = 10\n\n\
         [smoothing]\nnoise_reduction = 77\n"
    )
}

fn run_cava(shared: &Arc<Mutex<CavaShared>>, bars_count: usize) {
    let path = std::env::temp_dir().join(format!(
        "feltdeck-cava-{}-{}.conf",
        std::process::id(),
        TEMP_COUNTER.fetch_add(1, Ordering::Relaxed)
    ));
    if fs::write(&path, cava_config(bars_count)).is_err() {
        return;
    }
    let spawned = Command::new("cava")
        .arg("-p")
        .arg(&path)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn();
    let mut child = match spawned {
        Ok(child) => child,
        Err(_) => {
            let _ = fs::remove_file(&path);
            return;
        }
    };
    let Some(stdout) = child.stdout.take() else {
        let _ = child.kill();
        let _ = fs::remove_file(&path);
        return;
    };
    if let Ok(mut state) = shared.lock() {
        state.process = Some(child);
    }

    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    loop {
        let idle = match shared.lock() {
            Ok(state) => state.last_poll.elapsed() > IDLE_TIMEOUT,
            Err(_) => true,
        };
        if idle {
            break;
        }
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) | Err(_) => break,
            Ok(_) => {}
        }
        let trimmed = line.trim().trim_end_matches(';');
        let parts: Vec<&str> = trimmed.split(';').collect();
        if parts.len() != bars_count {
            continue;
        }
        let mut bars = Vec::with_capacity(parts.len());
        for part in parts {
            bars.push(part.trim().parse::<i32>().unwrap_or(0).clamp(0, 100));
        }
        let mut state = match shared.lock() {
            Ok(state) => state,
            Err(_) => break,
        };
        if state.bars_count != bars_count {
            break;
        }
        state.bars = bars;
    }

    cleanup_process(shared, bars_count);
    let _ = fs::remove_file(&path);
}

fn run_parec(shared: &Arc<Mutex<CavaShared>>, bars_count: usize) {
    let coeffs = band_coeffs(bars_count);
    let device = default_monitor_device();
    let mut command = Command::new("parec");
    command
        .args([
            "--raw",
            "--format=s16le",
            "--channels=1",
            "--latency-msec=40",
        ])
        .arg(format!("--rate={SAMPLE_RATE}"))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    if let Some(device) = device {
        command.args(["--device", &device]);
    }
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(_) => return,
    };
    let Some(mut stdout) = child.stdout.take() else {
        let _ = child.kill();
        return;
    };
    if let Ok(mut state) = shared.lock() {
        state.process = Some(child);
    }

    let mut smoothed = vec![0.0f64; bars_count];
    let mut sensitivity = 4.0f64;
    let mut buffer = vec![0u8; CHUNK_BYTES];
    loop {
        let idle = match shared.lock() {
            Ok(state) => state.last_poll.elapsed() > IDLE_TIMEOUT,
            Err(_) => true,
        };
        if idle {
            break;
        }
        if stdout.read_exact(&mut buffer).is_err() {
            break;
        }
        let samples: Vec<i16> = buffer
            .as_chunks::<2>()
            .0
            .iter()
            .map(|pair| i16::from_le_bytes(*pair))
            .collect();
        let bands = compute_bands(&samples, &coeffs, &mut sensitivity);
        for index in 0..bars_count {
            let target = bands[index];
            if target >= smoothed[index] {
                smoothed[index] = smoothed[index] * 0.35 + target * 0.65;
            } else {
                smoothed[index] = target.max(smoothed[index] * 0.84 - 0.8);
            }
        }
        let bars: Vec<i32> = smoothed
            .iter()
            .map(|value| (value.round() as i32).clamp(0, 100))
            .collect();
        let mut state = match shared.lock() {
            Ok(state) => state,
            Err(_) => break,
        };
        if state.bars_count != bars_count {
            break;
        }
        state.bars = bars;
    }

    cleanup_process(shared, bars_count);
}
