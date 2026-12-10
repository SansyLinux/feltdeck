//! Interactive terminal UI (Pair & QR, Devices, Logs).

use std::io;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use crossterm::cursor::{Hide, Show};
use crossterm::event::{self, Event, KeyCode, KeyEventKind, KeyModifiers};
use crossterm::execute;
use crossterm::terminal::{
    disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen,
};
use ratatui::backend::CrosstermBackend;
use ratatui::layout::{Constraint, Direction, Layout};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::Paragraph;
use ratatui::{Frame, Terminal};
use tokio::sync::Notify;

use crate::logging::RingBuffer;
use crate::pairing::{local_ipv4_addresses, preferred_ipv4, qr_halfblock_lines};
use crate::ws_server::Server;

pub struct TuiContext {
    pub server: Arc<Server>,
    pub logs: Arc<RingBuffer>,
    pub stop: Arc<Notify>,
    pub stop_flag: Arc<AtomicBool>,
    pub restart: Arc<AtomicBool>,
}

struct TuiState {
    tab: usize,
    selected_device: usize,
    log_scroll: usize,
    qr_cache_key: String,
    qr_lines: Vec<String>,
}

impl TuiState {
    fn new() -> Self {
        Self {
            tab: 0,
            selected_device: 0,
            log_scroll: 0,
            qr_cache_key: String::new(),
            qr_lines: Vec::new(),
        }
    }

    fn qr_for(&mut self, url: &str) -> &[String] {
        if self.qr_cache_key != url {
            self.qr_cache_key = url.to_string();
            self.qr_lines = qr_halfblock_lines(url, 1);
        }
        &self.qr_lines
    }
}

/// Run the TUI on a blocking thread until stop is notified.
pub fn run_tui(context: TuiContext) {
    if let Err(err) = run_inner(context) {
        log::error!("TUI stopped: {err}");
    }
}

fn run_inner(context: TuiContext) -> io::Result<()> {
    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen, Hide)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;
    let mut state = TuiState::new();

    let result = (|| -> io::Result<()> {
        loop {
            if context.stop_flag.load(Ordering::Relaxed) {
                return Ok(());
            }
            terminal.draw(|frame| draw(frame, &context, &mut state))?;

            if event::poll(Duration::from_millis(100))? {
                if let Event::Key(key) = event::read()? {
                    if key.kind != KeyEventKind::Press {
                        continue;
                    }
                    if key.code == KeyCode::Char('c')
                        && key.modifiers.contains(KeyModifiers::CONTROL)
                    {
                        context.stop_flag.store(true, Ordering::Relaxed);
                        context.stop.notify_one();
                        return Ok(());
                    }
                    if handle_key(&context, &mut state, key.code) {
                        return Ok(());
                    }
                }
            }

            if context.restart.load(Ordering::Relaxed) {
                context.stop_flag.store(true, Ordering::Relaxed);
                context.stop.notify_one();
                return Ok(());
            }
        }
    })();

    let _ = disable_raw_mode();
    let _ = execute!(terminal.backend_mut(), Show, LeaveAlternateScreen);
    let _ = terminal.show_cursor();
    result
}

fn handle_key(context: &TuiContext, state: &mut TuiState, code: KeyCode) -> bool {
    match code {
        KeyCode::Char('q') | KeyCode::Char('Q') => {
            context.stop_flag.store(true, Ordering::Relaxed);
            context.stop.notify_one();
            return true;
        }
        KeyCode::Char('1') => state.tab = 0,
        KeyCode::Char('2') => state.tab = 1,
        KeyCode::Char('3') | KeyCode::Char('s') | KeyCode::Char('S') => {
            state.tab = 2;
            state.log_scroll = 0;
        }
        KeyCode::Esc => state.tab = 0,
        KeyCode::Tab => state.tab = (state.tab + 1) % 3,
        KeyCode::Char('n') | KeyCode::Char('N') => {
            let code = context
                .server
                .pairing
                .lock()
                .expect("pairing poisoned")
                .generate();
            log::info!("generated new pairing code: {code}");
        }
        KeyCode::Char('r') | KeyCode::Char('R') => {
            context.restart.store(true, Ordering::Relaxed);
            context.stop_flag.store(true, Ordering::Relaxed);
            context.stop.notify_one();
            return true;
        }
        KeyCode::Up | KeyCode::Char('k') => {
            if state.tab == 1 {
                state.selected_device = state.selected_device.saturating_sub(1);
            } else if state.tab == 2 {
                state.log_scroll += 1;
            }
        }
        KeyCode::Down | KeyCode::Char('j') => {
            if state.tab == 1 {
                state.selected_device += 1;
            } else if state.tab == 2 {
                state.log_scroll = state.log_scroll.saturating_sub(1);
            }
        }
        KeyCode::Char('x') | KeyCode::Char('X') | KeyCode::Delete if state.tab == 1 => {
            let devices = context.server.devices();
            if let Some(device) = devices.get(state.selected_device) {
                if !device.revoked {
                    context.server.revoke_device(&device.id);
                    log::info!("revoked device {} ({})", device.name, device.id);
                }
            }
        }
        _ => {}
    }
    false
}

fn draw(frame: &mut Frame<'_>, context: &TuiContext, state: &mut TuiState) {
    let area = frame.area();
    let width = area.width as usize;
    let height = area.height as usize;
    if height < 8 || width < 30 {
        let line = Line::from("Feltdeck TUI (resize terminal)");
        frame.render_widget(Paragraph::new(line), area);
        return;
    }

    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Length(1),
            Constraint::Length(1),
            Constraint::Length(1),
            Constraint::Min(1),
            Constraint::Length(2),
            Constraint::Length(1),
        ])
        .split(area);

    let header_style = Style::default()
        .fg(Color::Black)
        .bg(Color::Cyan)
        .add_modifier(Modifier::BOLD);
    let primary = preferred_ipv4(&local_ipv4_addresses());
    let config = &context.server.config;
    let header = format!(
        " FELTDECK  |  WS {}://{}:{}  |  Web http://{}:{}  |  Clients: {}  |  Actions: {}",
        config.scheme,
        primary,
        context.server.port(),
        primary,
        config.web_port,
        context.server.authenticated_client_count(),
        config.actions.len()
    );
    frame.render_widget(
        Paragraph::new(Line::from(Span::styled(header, header_style))),
        chunks[0],
    );

    let tabs = [(0usize, "1: Pair & QR"), (1, "2: Devices"), (2, "3: Logs")];
    let mut tab_spans = Vec::new();
    for (index, title) in tabs {
        let style = if index == state.tab {
            Style::default()
                .fg(Color::Black)
                .bg(Color::Cyan)
                .add_modifier(Modifier::BOLD)
        } else {
            Style::default().fg(Color::DarkGray)
        };
        tab_spans.push(Span::styled(
            if index == state.tab {
                format!(" [{title}] ")
            } else {
                format!("  {title}  ")
            },
            style,
        ));
    }
    frame.render_widget(Paragraph::new(Line::from(tab_spans)), chunks[1]);
    frame.render_widget(
        Paragraph::new(Line::from(Span::styled(
            "─".repeat(width),
            Style::default().fg(Color::DarkGray),
        ))),
        chunks[2],
    );

    let body_height = chunks[3].height as usize;
    let body = match state.tab {
        1 => draw_devices(context, state, width, body_height),
        2 => draw_logs(context, state, width, body_height),
        _ => draw_pair(context, state, width, body_height),
    };
    frame.render_widget(Paragraph::new(body), chunks[3]);

    let recent = context.logs.recent(2);
    let mut recent_lines = Vec::new();
    for index in 0..2 {
        let text = recent.get(index).cloned().unwrap_or_else(|| {
            if index == 0 && recent.is_empty() {
                "Server ready.".to_string()
            } else {
                String::new()
            }
        });
        recent_lines.push(Line::from(Span::styled(
            format!(" {text}"),
            Style::default().fg(Color::DarkGray),
        )));
    }
    frame.render_widget(Paragraph::new(recent_lines), chunks[4]);

    let footer = " [1-3/Tab] Switch  [s] Output  [Esc] Main  [n] New Code  [r] Restart  [x] Revoke  [q] Quit";
    frame.render_widget(
        Paragraph::new(Line::from(Span::styled(
            format!("{footer:<width$}"),
            header_style,
        ))),
        chunks[5],
    );
}

fn draw_pair(
    context: &TuiContext,
    state: &mut TuiState,
    width: usize,
    height: usize,
) -> Vec<Line<'static>> {
    let config = &context.server.config;
    let (code, remaining) = {
        let pairing = context.server.pairing.lock().expect("pairing poisoned");
        (pairing.code.clone(), pairing.remaining_seconds())
    };
    let primary = preferred_ipv4(&local_ipv4_addresses());
    let hosts = local_ipv4_addresses();
    let ws_port = context.server.port();

    let web_url = if code.is_empty() {
        format!("http://{primary}:{}?ws={ws_port}", config.web_port)
    } else {
        format!(
            "http://{primary}:{}?code={code}&ws={ws_port}",
            config.web_port
        )
    };
    let qr_lines = state.qr_for(&web_url).to_vec();
    let qr_width = qr_lines
        .iter()
        .map(|line| line.chars().count())
        .max()
        .unwrap_or(0);
    let side_by_side = width >= qr_width + 46 && height >= qr_lines.len();

    let mut text_lines: Vec<String> = Vec::new();
    if code.is_empty() || remaining == 0 {
        text_lines.push("Pairing Code:  <none / expired> — press [n] for a new code".to_string());
    } else {
        let minutes = remaining / 60;
        let seconds = remaining % 60;
        text_lines.push(format!(
            "Pairing Code:  {code}   (expires in {minutes}m {seconds:02}s)"
        ));
    }
    text_lines.push(String::new());
    text_lines.push("Web UI URL:".to_string());
    text_lines.push(format!("  {web_url}"));
    for host in &hosts {
        if host != &primary {
            let alternate = if code.is_empty() {
                format!("http://{host}:{}?ws={ws_port}", config.web_port)
            } else {
                format!("http://{host}:{}?code={code}&ws={ws_port}", config.web_port)
            };
            text_lines.push(format!("  {alternate}"));
        }
    }
    text_lines.push(String::new());
    let pages = context.server.pages();
    text_lines.push(format!(
        "Layout v{}  |  Pages: {}",
        context.server.version(),
        pages
            .iter()
            .map(|page| page.name.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    ));
    text_lines.push(format!("Config: {}", config.config_path.display()));

    let mut lines: Vec<Line<'static>> = Vec::new();
    let text_width = if side_by_side {
        width.saturating_sub(qr_width + 4)
    } else {
        width.saturating_sub(2)
    };
    let rows = if side_by_side {
        text_lines.len().max(qr_lines.len())
    } else {
        text_lines.len()
    };
    for index in 0..rows {
        let text = text_lines.get(index).map(String::as_str).unwrap_or("");
        let display: String = text.chars().take(text_width).collect();
        let style = if index == 0 {
            if code.is_empty() || remaining == 0 {
                Style::default().fg(Color::Red)
            } else {
                Style::default().fg(Color::Yellow)
            }
        } else if text.contains("http://") {
            Style::default().fg(Color::Green)
        } else if text.starts_with("Web UI URL") || text.starts_with("Layout ") {
            Style::default().fg(Color::Cyan)
        } else {
            Style::default()
        };
        let mut composed = format!("{display:<text_width$}");
        if side_by_side {
            let qr = qr_lines.get(index).map(String::as_str).unwrap_or("");
            composed.push_str("  ");
            composed.push_str(qr);
        }
        lines.push(Line::from(Span::styled(composed, style)));
    }
    lines
}

fn draw_devices(
    context: &TuiContext,
    state: &mut TuiState,
    _width: usize,
    height: usize,
) -> Vec<Line<'static>> {
    let devices = context.server.devices();
    if devices.is_empty() {
        return vec![Line::from(Span::styled(
            "No paired devices yet. Scan the QR code on tab [1] to pair.",
            Style::default(),
        ))];
    }
    state.selected_device = state.selected_device.min(devices.len() - 1);
    let online = context.server.online_device_ids();
    let mut lines = vec![Line::from(Span::styled(
        "Paired Devices (↑/↓ select, [x] revoke):",
        Style::default().fg(Color::Cyan),
    ))];
    for (index, device) in devices.iter().enumerate() {
        if lines.len() >= height {
            break;
        }
        let (status, mut style) = if device.revoked {
            (
                "REVOKED",
                Style::default().fg(Color::Red).add_modifier(Modifier::BOLD),
            )
        } else if online.contains(&device.id) {
            (
                "ONLINE ",
                Style::default()
                    .fg(Color::Green)
                    .add_modifier(Modifier::BOLD),
            )
        } else {
            ("paired ", Style::default())
        };
        if index == state.selected_device {
            style = style.add_modifier(Modifier::REVERSED);
        }
        let prefix = if index == state.selected_device {
            "▶ "
        } else {
            "  "
        };
        lines.push(Line::from(Span::styled(
            format!(
                "{prefix}[{status}] {:<16} {}   last seen: {}",
                device.name,
                device.id,
                device.last_seen.as_deref().unwrap_or("never")
            ),
            style,
        )));
    }
    lines
}

fn draw_logs(
    context: &TuiContext,
    state: &mut TuiState,
    _width: usize,
    height: usize,
) -> Vec<Line<'static>> {
    let all = context.logs.snapshot();
    let capacity = height.max(1);
    let max_scroll = all.len().saturating_sub(capacity);
    state.log_scroll = state.log_scroll.min(max_scroll);
    let start = all.len().saturating_sub(capacity + state.log_scroll);
    let visible = &all[start..(start + capacity).min(all.len())];
    visible
        .iter()
        .map(|line| {
            let style = if line.contains("ERROR") || line.contains("CRITICAL") {
                Style::default().fg(Color::Red)
            } else if line.contains("WARN") {
                Style::default().fg(Color::Yellow)
            } else {
                Style::default()
            };
            Line::from(Span::styled(format!(" {line}"), style))
        })
        .collect()
}
