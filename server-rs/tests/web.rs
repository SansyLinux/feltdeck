//! Static web server behaviour: no-store, traversal protection and methods.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::Path;

use feltdeck::http_server::WebServer;

fn request(port: u16, method: &str, path: &str) -> (u16, String, Vec<u8>) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(std::time::Duration::from_secs(5)))
        .unwrap();
    let request =
        format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n");
    stream.write_all(request.as_bytes()).unwrap();
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).unwrap();
    let split = raw
        .windows(4)
        .position(|window| window == b"\r\n\r\n")
        .expect("response headers");
    let headers = String::from_utf8_lossy(&raw[..split]).to_string();
    let body = raw[split + 4..].to_vec();
    let status = headers
        .lines()
        .next()
        .unwrap()
        .split_whitespace()
        .nth(1)
        .unwrap()
        .parse()
        .unwrap();
    (status, headers, body)
}

struct Served {
    server: WebServer,
    _runtime: tokio::runtime::Runtime,
}

fn serve(web_dir: &Path) -> Served {
    let runtime = tokio::runtime::Runtime::new().unwrap();
    let server = runtime
        .block_on(WebServer::start("127.0.0.1", 0, web_dir))
        .unwrap();
    Served {
        server,
        _runtime: runtime,
    }
}

#[test]
fn serves_index_with_no_store() {
    let root = tempfile::tempdir().unwrap();
    let web = root.path().join("web");
    std::fs::create_dir_all(&web).unwrap();
    std::fs::write(
        web.join("index.html"),
        "<!doctype html><title>feltdeck</title>",
    )
    .unwrap();
    let served = serve(&web);
    let (status, headers, body) = request(served.server.port, "GET", "/");
    assert_eq!(status, 200);
    assert!(String::from_utf8_lossy(&body).contains("feltdeck"));
    assert!(headers.to_lowercase().contains("cache-control: no-store"));
}

#[test]
fn serves_real_web_client_modules() {
    let web = feltdeck::config::default_web_dir();
    let served = serve(&web);
    for path in [
        "/",
        "/index.html",
        "/theme.css",
        "/manifest.webmanifest",
        "/js/grid.js",
        "/js/settings.js",
        "/js/state.js",
        "/js/icons.js",
        "/js/editor.js",
        "/js/app.js",
        "/icons/feltdeck.svg",
    ] {
        let (status, headers, body) = request(served.server.port, "GET", path);
        assert_eq!(status, 200, "{path}");
        assert!(
            headers.to_lowercase().contains("cache-control: no-store"),
            "{path}"
        );
        assert!(!body.is_empty(), "{path}");
    }
}

#[test]
fn traversal_does_not_leak_files() {
    let root = tempfile::tempdir().unwrap();
    let web = root.path().join("web");
    std::fs::create_dir_all(&web).unwrap();
    std::fs::write(web.join("index.html"), "ok").unwrap();
    std::fs::write(root.path().join("secret.txt"), "TOP-SECRET").unwrap();
    let served = serve(&web);
    for path in ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt"] {
        let (status, _, body) = request(served.server.port, "GET", path);
        assert_eq!(status, 404, "{path}");
        assert!(!String::from_utf8_lossy(&body).contains("TOP-SECRET"));
    }
}

#[test]
fn non_get_is_405_and_missing_is_404() {
    let root = tempfile::tempdir().unwrap();
    let web = root.path().join("web");
    std::fs::create_dir_all(&web).unwrap();
    std::fs::write(web.join("index.html"), "ok").unwrap();
    let served = serve(&web);
    let (status, _, _) = request(served.server.port, "POST", "/");
    assert_eq!(status, 405);
    let (status, _, _) = request(served.server.port, "HEAD", "/");
    assert_eq!(status, 405);
    let (status, _, _) = request(served.server.port, "GET", "/missing.js");
    assert_eq!(status, 404);
    let (status, _, _) = request(served.server.port, "GET", "/js");
    assert_eq!(status, 404);
}

#[test]
fn matugen_endpoint_returns_json() {
    let root = tempfile::tempdir().unwrap();
    let web = root.path().join("web");
    std::fs::create_dir_all(&web).unwrap();
    std::fs::write(web.join("index.html"), "ok").unwrap();
    let served = serve(&web);
    let (status, headers, body) = request(served.server.port, "GET", "/matugen.json");
    assert_eq!(status, 200);
    assert!(headers
        .to_lowercase()
        .contains("content-type: application/json"));
    assert!(headers.to_lowercase().contains("cache-control: no-store"));
    let value: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert!(value.is_object());
}
