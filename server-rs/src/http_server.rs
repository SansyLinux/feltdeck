//! Static web client hosting plus `/matugen.json` and `/desktop-icon`.

use std::path::{Path, PathBuf};
use std::sync::Arc;

use axum::body::Body;
use axum::extract::State;
use axum::http::{header, Method, StatusCode, Uri};
use axum::response::Response;
use axum::Router;
use percent_encoding::percent_decode_str;
use tokio::task::JoinHandle;

use crate::desktop_apps::find_desktop_icon;
use crate::matugen::{load_matugen_palette, palette_to_json};

#[derive(Clone)]
struct WebState {
    root: PathBuf,
}

pub struct WebServer {
    pub port: u16,
    task: JoinHandle<()>,
}

impl WebServer {
    pub async fn start(host: &str, port: u16, web_dir: impl AsRef<Path>) -> std::io::Result<Self> {
        let listener = tokio::net::TcpListener::bind((host, port)).await?;
        let bound = listener.local_addr()?.port();
        let web_dir = web_dir.as_ref();
        if !web_dir.is_dir() {
            log::warn!("web directory does not exist: {}", web_dir.display());
        }
        let root = std::fs::canonicalize(web_dir).unwrap_or_else(|_| web_dir.to_path_buf());
        log::info!(
            "web UI on http://{}:{} serving {}",
            host,
            bound,
            web_dir.display()
        );
        let app = Router::new()
            .fallback(handle_request)
            .with_state(Arc::new(WebState { root }));
        let task = tokio::spawn(async move {
            if let Err(err) = axum::serve(listener, app).await {
                log::error!("web server stopped: {err}");
            }
        });
        Ok(Self { port: bound, task })
    }

    pub fn stop(self) {
        self.task.abort();
    }
}

async fn handle_request(State(state): State<Arc<WebState>>, method: Method, uri: Uri) -> Response {
    if method != Method::GET {
        log::info!("web {} -> 405", uri.path());
        return plain(
            StatusCode::METHOD_NOT_ALLOWED,
            "text/plain; charset=utf-8",
            b"Only GET is supported".to_vec(),
        );
    }

    let decoded = percent_decode_str(uri.path())
        .decode_utf8_lossy()
        .to_string();

    if decoded == "/matugen.json" {
        let palette = load_matugen_palette(None);
        let body =
            serde_json::to_vec(&palette_to_json(&palette)).unwrap_or_else(|_| b"{}".to_vec());
        log::info!("web {} -> 200", decoded);
        return plain(StatusCode::OK, "application/json; charset=utf-8", body);
    }

    if decoded == "/desktop-icon" {
        let icon_name = query_value(uri.query().unwrap_or(""), "name").unwrap_or_default();
        let Some(path) = find_desktop_icon(&icon_name) else {
            log::info!("web {} -> 404", decoded);
            return not_found();
        };
        let Ok(body) = std::fs::read(&path) else {
            return not_found();
        };
        log::info!("web {} -> 200", decoded);
        return plain(StatusCode::OK, &mime_for_path(&path), body);
    }

    let path = if decoded == "/" {
        "/index.html".to_string()
    } else {
        decoded
    };
    if path.ends_with('/')
        || path.contains('\0')
        || path.contains('\\')
        || path.split('/').any(|segment| segment == "..")
    {
        log::info!("web {path} -> 404");
        return not_found();
    }

    let Some(relative) = path.strip_prefix('/') else {
        return not_found();
    };
    if relative.is_empty() {
        return not_found();
    }
    let candidate = state.root.join(relative);
    let Ok(target) = std::fs::canonicalize(&candidate) else {
        log::info!("web {path} -> 404");
        return not_found();
    };
    if !target.starts_with(&state.root) || !target.is_file() {
        log::info!("web {path} -> 404");
        return not_found();
    }
    let Ok(body) = std::fs::read(&target) else {
        return not_found();
    };
    log::info!("web {path} -> 200");
    plain(StatusCode::OK, &mime_for_path(&target), body)
}

fn query_value(query: &str, key: &str) -> Option<String> {
    url::form_urlencoded::parse(query.as_bytes())
        .find(|(name, _)| name == key)
        .map(|(_, value)| value.into_owned())
}

fn plain(status: StatusCode, content_type: &str, body: Vec<u8>) -> Response {
    Response::builder()
        .status(status)
        .header(header::CACHE_CONTROL, "no-store")
        .header(header::CONTENT_TYPE, content_type)
        .body(Body::from(body))
        .expect("valid response")
}

fn not_found() -> Response {
    plain(
        StatusCode::NOT_FOUND,
        "text/plain; charset=utf-8",
        b"Not Found".to_vec(),
    )
}

pub fn mime_for_path(path: &Path) -> String {
    let extension = path
        .extension()
        .map(|extension| extension.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    let mime = match extension.as_str() {
        "html" | "htm" => "text/html",
        "css" => "text/css",
        "js" | "mjs" => "text/javascript",
        "json" => "application/json",
        "webmanifest" => "application/manifest+json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "webp" => "image/webp",
        "jpg" | "jpeg" => "image/jpeg",
        "ico" => "image/x-icon",
        "wasm" => "application/wasm",
        "txt" => "text/plain",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        _ => "application/octet-stream",
    };
    mime.to_string()
}
