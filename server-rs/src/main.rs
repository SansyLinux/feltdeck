//! Feltdeck entry point, CLI flags and signal handling.

use std::io::IsTerminal;
use std::os::unix::process::CommandExt;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use feltdeck::config::load_config;
use feltdeck::desktop_apps::merge_desktop_actions;
use feltdeck::http_server::WebServer;
use feltdeck::logging::{self, RingBuffer};
use feltdeck::matugen::find_matugen_files;
use feltdeck::tui::{self, TuiContext};
use feltdeck::ws_server::Server;
use tokio::signal::unix::{signal, SignalKind};
use tokio::sync::Notify;

fn main() {
    let args: Vec<String> = std::env::args().collect();

    if args.iter().any(|arg| arg == "--find-matugen") {
        let files = find_matugen_files(None, 4);
        if files.is_empty() {
            println!("No matugen files found.");
        } else {
            for path in files {
                println!("{}", path.display());
            }
        }
        return;
    }

    let use_tui = !args.iter().any(|arg| arg == "--no-tui")
        && std::io::stdin().is_terminal()
        && std::io::stdout().is_terminal();
    let ring = logging::init(use_tui);

    let runtime = match tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
    {
        Ok(runtime) => runtime,
        Err(err) => {
            eprintln!("feltdeck: failed to start runtime: {err}");
            std::process::exit(1);
        }
    };

    let restart = match runtime.block_on(run(use_tui, ring)) {
        Ok(restart) => restart,
        Err(err) => {
            eprintln!("feltdeck: {err}");
            std::process::exit(1);
        }
    };

    drop(runtime);
    if restart {
        restart_process();
    }
}

async fn run(use_tui: bool, ring: Arc<RingBuffer>) -> Result<bool, String> {
    let mut config = load_config(None, None)?;
    merge_desktop_actions(&mut config.actions);

    let mut web_server: Option<WebServer> = None;
    match WebServer::start(&config.host, config.web_port, &config.web_dir).await {
        Ok(server) => {
            config.web_port = server.port;
            web_server = Some(server);
        }
        Err(err) => {
            log::error!(
                "failed to start the web UI on port {}: {err}",
                config.web_port
            );
        }
    }

    let server = match Server::open(config) {
        Ok(server) => server,
        Err(err) => {
            if let Some(web) = web_server.take() {
                web.stop();
            }
            return Err(format!("failed to open server state: {err}"));
        }
    };
    if let Err(err) = server.start(!use_tui).await {
        if let Some(web) = web_server.take() {
            web.stop();
        }
        return Err(format!("failed to start websocket server: {err}"));
    }

    let stop_flag = Arc::new(AtomicBool::new(false));
    let restart_flag = Arc::new(AtomicBool::new(false));
    let stop = Arc::new(Notify::new());

    let mut sigint =
        signal(SignalKind::interrupt()).map_err(|err| format!("install SIGINT handler: {err}"))?;
    let mut sigterm =
        signal(SignalKind::terminate()).map_err(|err| format!("install SIGTERM handler: {err}"))?;

    if let Ok(mut sigusr1) = signal(SignalKind::user_defined1()) {
        let server = Arc::clone(&server);
        tokio::spawn(async move {
            loop {
                if sigusr1.recv().await.is_none() {
                    return;
                }
                if use_tui {
                    server.pairing.lock().expect("pairing poisoned").generate();
                } else {
                    server.refresh_pairing();
                }
            }
        });
    }

    let tui_task = if use_tui {
        let context = TuiContext {
            server: Arc::clone(&server),
            logs: ring,
            stop: Arc::clone(&stop),
            stop_flag: Arc::clone(&stop_flag),
            restart: Arc::clone(&restart_flag),
        };
        Some(tokio::task::spawn_blocking(move || tui::run_tui(context)))
    } else {
        None
    };

    tokio::select! {
        _ = stop.notified() => {}
        _ = sigint.recv() => {}
        _ = sigterm.recv() => {}
    }

    stop_flag.store(true, Ordering::Relaxed);
    stop.notify_waiters();

    if let Some(task) = tui_task {
        let _ = tokio::time::timeout(Duration::from_secs(2), task).await;
    }

    log::info!("shutting down");
    server.stop();
    if let Some(web) = web_server.take() {
        web.stop();
    }

    Ok(restart_flag.load(Ordering::Relaxed))
}

fn restart_process() {
    let executable = std::env::current_exe().unwrap_or_else(|_| "feltdeck".into());
    let arguments: Vec<_> = std::env::args_os().skip(1).collect();
    let error = Command::new(executable).args(arguments).exec();
    eprintln!("feltdeck: failed to restart: {error}");
}
