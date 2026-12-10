//! End-to-end protocol tests against the Rust server.

use std::time::Duration;

use feltdeck::config::load_config;
use feltdeck::ws_server::Server;
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use tempfile::TempDir;
use tokio::net::TcpStream;
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{connect_async, MaybeTlsStream, WebSocketStream};

type Ws = WebSocketStream<MaybeTlsStream<TcpStream>>;

const TEST_CONFIG: &str = r#"
[server]
host = "127.0.0.1"
port = 8765
scheme = "ws"

[actions.true]
label = "True"
icon = "material:check"
argv = ["true"]

[actions.kitty]
label = "Kitty"
icon = "material:terminal"
argv = ["kitty"]
"#;

struct Fixture {
    root: TempDir,
    server: std::sync::Arc<Server>,
}

impl Fixture {
    async fn new() -> Self {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        std::fs::create_dir_all(&config_dir).unwrap();
        std::fs::write(config_dir.join("config.toml"), TEST_CONFIG).unwrap();
        let config = load_config(Some(config_dir), Some(data_dir)).unwrap();
        let mut config = config;
        config.port = 0;
        let server = Server::open(config).unwrap();
        server.start(false).await.unwrap();
        Self { root, server }
    }

    async fn restart(self) -> Self {
        let root = self.root;
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        let mut config = load_config(Some(config_dir), Some(data_dir)).unwrap();
        config.port = 0;
        self.server.stop();
        tokio::time::sleep(Duration::from_millis(50)).await;
        let server = Server::open(config).unwrap();
        server.start(false).await.unwrap();
        Self { root, server }
    }

    async fn connect(&self) -> Ws {
        let (socket, _) = connect_async(format!("ws://127.0.0.1:{}", self.server.port()))
            .await
            .unwrap();
        socket
    }

    async fn connect_client(&self) -> (Ws, Value) {
        let mut ws = self.connect().await;
        let code = self.server.pairing.lock().unwrap().generate();
        send(
            &mut ws,
            "pair",
            json!({"code": code, "device_name": "test-phone"}),
            None,
        )
        .await;
        let paired = recv_until(&mut ws, "paired", 5.0).await;
        let token = paired["payload"]["token"].as_str().unwrap().to_string();
        send(
            &mut ws,
            "hello",
            json!({"token": token, "device_name": "test-phone"}),
            None,
        )
        .await;
        recv_until(&mut ws, "welcome", 5.0).await;
        let snapshot = recv_until(&mut ws, "state.snapshot", 5.0).await;
        (ws, snapshot["payload"].clone())
    }
}

async fn send(ws: &mut Ws, message_type: &str, payload: Value, id: Option<&str>) {
    let envelope = json!({"v": 1, "id": id, "type": message_type, "payload": payload});
    ws.send(Message::Text(envelope.to_string())).await.unwrap();
}

async fn recv_until(ws: &mut Ws, message_type: &str, timeout_secs: f64) -> Value {
    let deadline = tokio::time::Instant::now() + Duration::from_secs_f64(timeout_secs);
    loop {
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        let message = tokio::time::timeout(remaining, ws.next())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        let text = match message {
            Message::Text(text) => text.to_string(),
            Message::Close(frame) => panic!("unexpected close: {frame:?}"),
            _ => continue,
        };
        let value: Value = serde_json::from_str(&text).unwrap();
        if value["type"] == message_type {
            return value;
        }
    }
}

#[tokio::test]
async fn unauthorized_before_hello() {
    let fixture = Fixture::new().await;
    let mut ws = fixture.connect().await;
    send(
        &mut ws,
        "action.run",
        json!({"action": "true"}),
        Some("req-1"),
    )
    .await;
    let error = recv_until(&mut ws, "error", 5.0).await;
    assert_eq!(error["id"], "req-1");
    assert_eq!(error["payload"]["code"], "unauthorized");
}

#[tokio::test]
async fn pair_then_hello_returns_home_snapshot() {
    let fixture = Fixture::new().await;
    let (mut ws, snapshot) = fixture.connect_client().await;
    assert_eq!(snapshot["pages"][0]["name"], "Home");
    assert_eq!(snapshot["pages"][0]["components"], json!([]));
    assert!(snapshot["widgets"]
        .as_array()
        .unwrap()
        .iter()
        .any(|value| value == "clock"));
    let mut action_ids: Vec<&str> = snapshot["actions"]
        .as_array()
        .unwrap()
        .iter()
        .map(|action| action["id"].as_str().unwrap())
        .collect();
    action_ids.sort();
    assert_eq!(action_ids, vec!["kitty", "true"]);
    for action in snapshot["actions"].as_array().unwrap() {
        assert!(action.get("argv").is_none());
    }
    ws.close(None).await.ok();
}

#[tokio::test]
async fn add_component_broadcasts_patch() {
    let fixture = Fixture::new().await;
    let (mut ws_a, snapshot) = fixture.connect_client().await;
    let (mut ws_b, _) = fixture.connect_client().await;

    let page_id = snapshot["pages"][0]["id"].as_str().unwrap();
    let version = snapshot["version"].as_i64().unwrap();
    let component = json!({
        "id": "new-btn",
        "kind": "button",
        "label": "New",
        "icon": "material:star",
        "size": {"w": 1, "h": 1},
        "action": "true"
    });
    send(
        &mut ws_a,
        "edit",
        json!({
            "base_version": version,
            "ops": [{"op": "add_component", "page_id": page_id, "component": component}]
        }),
        Some("edit-1"),
    )
    .await;
    let ok = recv_until(&mut ws_a, "edit.ok", 5.0).await;
    assert_eq!(ok["id"], "edit-1");
    assert_eq!(ok["payload"]["version"], version + 1);

    let patch = recv_until(&mut ws_b, "state.patch", 5.0).await;
    assert_eq!(patch["id"], Value::Null);
    assert_eq!(patch["payload"]["version"], version + 1);
    let op = &patch["payload"]["ops"][0];
    assert_eq!(op["op"], "add_component");
    assert_eq!(op["component"]["id"], "new-btn");
    assert_eq!(op["index"], Value::Null);
    assert_eq!(op["component"]["label"], "New");
}

#[tokio::test]
async fn stale_edit_is_rejected_then_snapshot() {
    let fixture = Fixture::new().await;
    let (mut ws, snapshot) = fixture.connect_client().await;
    let version = snapshot["version"].as_i64().unwrap();
    let page_id = snapshot["pages"][0]["id"].as_str().unwrap();
    send(
        &mut ws,
        "edit",
        json!({
            "base_version": version - 1,
            "ops": [{
                "op": "add_component",
                "page_id": page_id,
                "component": {"id": "stale-btn", "kind": "button", "label": "Stale"}
            }]
        }),
        Some("stale-1"),
    )
    .await;
    let rejected = recv_until(&mut ws, "edit.rejected", 5.0).await;
    assert_eq!(rejected["id"], "stale-1");
    assert_eq!(
        rejected["payload"],
        json!({"reason": "stale", "current_version": version})
    );
    let snapshot = recv_until(&mut ws, "state.snapshot", 5.0).await;
    assert_eq!(snapshot["payload"]["version"], version);
}

#[tokio::test]
async fn invalid_edit_changes_nothing() {
    let fixture = Fixture::new().await;
    let (mut ws, snapshot) = fixture.connect_client().await;
    let version = snapshot["version"].as_i64().unwrap();
    let page_id = snapshot["pages"][0]["id"].as_str().unwrap();
    let expected_count: usize = fixture
        .server
        .pages()
        .iter()
        .map(|page| page.components.len())
        .sum();
    send(
        &mut ws,
        "edit",
        json!({
            "base_version": version,
            "ops": [
                {
                    "op": "add_component",
                    "page_id": page_id,
                    "component": {"id": "other", "kind": "button"}
                },
                {
                    "op": "add_component",
                    "page_id": "does-not-exist",
                    "component": {"id": "bad", "kind": "button"}
                }
            ]
        }),
        Some("bad-1"),
    )
    .await;
    let error = recv_until(&mut ws, "error", 5.0).await;
    assert_eq!(error["id"], "bad-1");
    assert_eq!(error["payload"]["code"], "invalid_edit");
    assert_eq!(fixture.server.version(), version);
    let count: usize = fixture
        .server
        .pages()
        .iter()
        .map(|page| page.components.len())
        .sum();
    assert_eq!(count, expected_count);
}

#[tokio::test]
async fn action_run_success_and_unknown() {
    let fixture = Fixture::new().await;
    let (mut ws, _) = fixture.connect_client().await;
    send(
        &mut ws,
        "action.run",
        json!({"action": "true"}),
        Some("run-1"),
    )
    .await;
    let result = recv_until(&mut ws, "action.result", 5.0).await;
    assert_eq!(result["id"], "run-1");
    assert_eq!(result["payload"]["action"], "true");
    assert_eq!(result["payload"]["ok"], true);
    assert_eq!(result["payload"]["error"], Value::Null);

    send(
        &mut ws,
        "action.run",
        json!({"action": "missing"}),
        Some("run-2"),
    )
    .await;
    let error = recv_until(&mut ws, "error", 5.0).await;
    assert_eq!(error["id"], "run-2");
    assert_eq!(error["payload"]["code"], "unknown_action");
}

#[tokio::test]
async fn clock_subscribe_returns_state() {
    let fixture = Fixture::new().await;
    let (mut ws, _) = fixture.connect_client().await;
    send(
        &mut ws,
        "widget.subscribe",
        json!({"widget": "clock"}),
        Some("sub-1"),
    )
    .await;
    let message = recv_until(&mut ws, "widget.state", 5.0).await;
    assert_eq!(message["id"], "sub-1");
    assert_eq!(message["payload"]["widget"], "clock");
    let state = &message["payload"]["state"];
    assert_eq!(state["view"], "text");
    assert_eq!(state["label"], "Clock");
    let value = state["value"].as_str().unwrap();
    assert_eq!(value.len(), 5);
    assert_eq!(&value[2..3], ":");
}

#[tokio::test]
async fn layout_persists_across_restart() {
    let fixture = Fixture::new().await;
    let (mut ws, snapshot) = fixture.connect_client().await;
    let page_id = snapshot["pages"][0]["id"].as_str().unwrap();
    let version = snapshot["version"].as_i64().unwrap();
    send(
        &mut ws,
        "edit",
        json!({
            "base_version": version,
            "ops": [{
                "op": "add_component",
                "page_id": page_id,
                "component": {"id": "persisted", "kind": "button", "label": "Persisted"}
            }]
        }),
        Some("persist-1"),
    )
    .await;
    recv_until(&mut ws, "edit.ok", 5.0).await;
    ws.close(None).await.ok();

    let fixture = fixture.restart().await;
    let (_ws, snapshot) = fixture.connect_client().await;
    let ids: Vec<&str> = snapshot["pages"]
        .as_array()
        .unwrap()
        .iter()
        .flat_map(|page| page["components"].as_array().unwrap())
        .map(|component| component["id"].as_str().unwrap())
        .collect();
    assert!(ids.contains(&"persisted"));
    assert_eq!(snapshot["version"], version + 1);
}

#[tokio::test]
async fn binary_frames_get_bad_message() {
    let fixture = Fixture::new().await;
    let mut ws = fixture.connect().await;
    ws.send(Message::Binary(vec![1, 2, 3])).await.unwrap();
    let error = recv_until(&mut ws, "error", 5.0).await;
    assert_eq!(error["payload"]["code"], "bad_message");
}

#[tokio::test]
async fn invalid_token_closes_with_4001() {
    let fixture = Fixture::new().await;
    let mut ws = fixture.connect().await;
    send(
        &mut ws,
        "hello",
        json!({"token": "nope", "device_name": "bad"}),
        Some("hello-1"),
    )
    .await;
    let error = recv_until(&mut ws, "error", 5.0).await;
    assert_eq!(error["payload"]["code"], "unauthorized");
    let deadline = tokio::time::Instant::now() + Duration::from_secs(5);
    loop {
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        let message = tokio::time::timeout(remaining, ws.next())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        match message {
            Message::Close(Some(frame)) => {
                assert_eq!(u16::from(frame.code), 4001);
                break;
            }
            Message::Close(None) => panic!("close without code"),
            _ => continue,
        }
    }
}
