//! WebSocket server, protocol dispatch and widget subscription tasks.

use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU16, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::State;
use axum::response::Response;
use axum::Router;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use futures_util::{SinkExt, StreamExt};
use rand::RngCore;
use serde::de::DeserializeOwned;
use serde::Serialize;
use serde_json::{json, Map, Value};
use tokio::sync::mpsc;
use tokio::task::JoinHandle;

use crate::actions::launch;
use crate::config::Config;
use crate::layout::{apply_edit, seed_layout};
use crate::models::{
    request_id_from_value, ActionRunPayload, EditOp, EditPayload, Envelope, HelloPayload, Page,
    PairPayload, WidgetInputPayload, WidgetSubscribePayload, WidgetUnsubscribePayload,
    PROTOCOL_VERSION,
};
use crate::pairing::PairingManager;
use crate::store::Store;
use crate::widgets::{self, Widget};

#[derive(Serialize)]
struct OutEnvelope<'a> {
    v: i64,
    id: Option<&'a str>,
    #[serde(rename = "type")]
    message_type: &'a str,
    payload: Value,
}

type WidgetHandle = Arc<Mutex<Box<dyn Widget>>>;

pub struct Client {
    pub id: u64,
    tx: mpsc::UnboundedSender<Message>,
    authenticated: AtomicBool,
    device_id: Mutex<Option<String>>,
    subscriptions: Mutex<HashSet<String>>,
    closed: AtomicBool,
}

impl Client {
    fn is_authenticated(&self) -> bool {
        self.authenticated.load(Ordering::Relaxed)
    }

    fn device_id(&self) -> Option<String> {
        self.device_id.lock().ok().and_then(|value| value.clone())
    }

    fn send_message(&self, id: Option<&str>, message_type: &str, payload: Value) {
        let envelope = OutEnvelope {
            v: PROTOCOL_VERSION,
            id,
            message_type,
            payload,
        };
        let Ok(text) = serde_json::to_string(&envelope) else {
            return;
        };
        let _ = self.tx.send(Message::Text(text.into()));
    }

    fn send_error(&self, id: Option<&str>, code: &str, message: impl Into<String>) {
        self.send_message(
            id,
            "error",
            json!({"code": code, "message": message.into()}),
        );
    }

    fn send_close(&self, code: u16, reason: &str) {
        let _ = self.tx.send(Message::Close(Some(CloseFrame {
            code,
            reason: reason.to_string().into(),
        })));
        self.closed.store(true, Ordering::Relaxed);
    }
}

pub struct Server {
    pub config: Config,
    pub store: Mutex<Store>,
    pub version: AtomicI64,
    pub pages: Mutex<Vec<Page>>,
    pub pairing: Mutex<PairingManager>,
    pub port: AtomicU16,
    clients: Mutex<HashMap<u64, Arc<Client>>>,
    next_client_id: AtomicU64,
    subscribers: Mutex<HashMap<String, HashSet<u64>>>,
    widget_tasks: Mutex<HashMap<String, JoinHandle<()>>>,
    last_states: Mutex<HashMap<String, Value>>,
    widgets: Mutex<HashMap<String, WidgetHandle>>,
    edit_lock: tokio::sync::Mutex<()>,
    task: Mutex<Option<JoinHandle<()>>>,
}

impl Server {
    pub fn open(config: Config) -> Result<Arc<Self>, String> {
        let mut store = Store::open(&config.db_path)?;
        let (mut version, mut pages) = store.load_layout()?;
        if version == 0 && pages.is_empty() {
            pages = seed_layout();
            version = 1;
            store.save_layout(version, &pages)?;
        }
        Ok(Arc::new(Self {
            config,
            store: Mutex::new(store),
            version: AtomicI64::new(version),
            pages: Mutex::new(pages),
            pairing: Mutex::new(PairingManager::default()),
            port: AtomicU16::new(0),
            clients: Mutex::new(HashMap::new()),
            next_client_id: AtomicU64::new(1),
            subscribers: Mutex::new(HashMap::new()),
            widget_tasks: Mutex::new(HashMap::new()),
            last_states: Mutex::new(HashMap::new()),
            widgets: Mutex::new(HashMap::new()),
            edit_lock: tokio::sync::Mutex::new(()),
            task: Mutex::new(None),
        }))
    }

    pub async fn start(self: &Arc<Self>, announce: bool) -> std::io::Result<()> {
        self.pairing.lock().expect("pairing poisoned").generate();
        let listener =
            tokio::net::TcpListener::bind((self.config.host.as_str(), self.config.port)).await?;
        let port = listener.local_addr()?.port();
        self.port.store(port, Ordering::Relaxed);

        let app = Router::new()
            .fallback(ws_upgrade)
            .with_state(Arc::clone(self));
        let task = tokio::spawn(async move {
            if let Err(err) = axum::serve(listener, app).await {
                log::error!("websocket server stopped: {err}");
            }
        });
        *self.task.lock().expect("server task poisoned") = Some(task);

        if announce {
            self.pairing
                .lock()
                .expect("pairing poisoned")
                .print_qr_and_code(port, &self.config.scheme, self.config.web_port);
        }
        log::info!("listening on {}:{}", self.config.host, port);
        Ok(())
    }

    pub fn stop(&self) {
        if let Some(task) = self.task.lock().expect("server task poisoned").take() {
            task.abort();
        }
        let tasks: Vec<JoinHandle<()>> = self
            .widget_tasks
            .lock()
            .expect("widget tasks poisoned")
            .drain()
            .map(|(_, task)| task)
            .collect();
        for task in tasks {
            task.abort();
        }
        let clients: Vec<Arc<Client>> = self
            .clients
            .lock()
            .expect("clients poisoned")
            .drain()
            .map(|(_, client)| client)
            .collect();
        for client in clients {
            client.send_close(1001, "shutting down");
        }
        self.subscribers
            .lock()
            .expect("subscribers poisoned")
            .clear();
        self.last_states
            .lock()
            .expect("last states poisoned")
            .clear();
    }

    pub fn refresh_pairing(&self) {
        let code = self.pairing.lock().expect("pairing poisoned").generate();
        println!("Feltdeck pairing code: {code}");
    }

    pub fn revoke_device(&self, device_id: &str) {
        if let Ok(store) = self.store.lock() {
            if let Err(err) = store.revoke_device(device_id) {
                log::error!("failed to revoke device {device_id}: {err}");
            }
        }
        let clients: Vec<Arc<Client>> = self
            .clients
            .lock()
            .expect("clients poisoned")
            .values()
            .cloned()
            .collect();
        for client in clients {
            if client.device_id().as_deref() == Some(device_id) {
                client.send_close(4001, "device revoked");
            }
        }
    }

    pub fn version(&self) -> i64 {
        self.version.load(Ordering::Relaxed)
    }

    pub fn pages(&self) -> Vec<Page> {
        self.pages.lock().expect("pages poisoned").clone()
    }

    pub fn port(&self) -> u16 {
        self.port.load(Ordering::Relaxed)
    }

    pub fn authenticated_client_count(&self) -> usize {
        self.clients
            .lock()
            .expect("clients poisoned")
            .values()
            .filter(|client| client.is_authenticated())
            .count()
    }

    pub fn online_device_ids(&self) -> HashSet<String> {
        self.clients
            .lock()
            .expect("clients poisoned")
            .values()
            .filter(|client| client.is_authenticated())
            .filter_map(|client| client.device_id())
            .collect()
    }

    pub fn devices(&self) -> Vec<crate::store::Device> {
        self.store
            .lock()
            .map(|store| store.devices().unwrap_or_default())
            .unwrap_or_default()
    }

    pub fn snapshot_payload(&self) -> Value {
        let pages = self.pages();
        let actions: Vec<Value> = self
            .config
            .actions
            .values()
            .map(|action| {
                json!({
                    "id": action.id,
                    "label": action.label,
                    "icon": action.icon,
                })
            })
            .collect();
        json!({
            "version": self.version(),
            "pages": pages,
            "actions": actions,
            "widgets": widgets::ids(),
        })
    }

    async fn handle_socket(self: Arc<Self>, socket: WebSocket) {
        let id = self.next_client_id.fetch_add(1, Ordering::Relaxed);
        let (mut sink, mut stream) = socket.split();
        let (tx, mut rx) = mpsc::unbounded_channel();
        let writer = tokio::spawn(async move {
            while let Some(message) = rx.recv().await {
                let is_close = matches!(message, Message::Close(_));
                if sink.send(message).await.is_err() {
                    break;
                }
                if is_close {
                    break;
                }
            }
            let _ = sink.close().await;
        });

        let client = Arc::new(Client {
            id,
            tx,
            authenticated: AtomicBool::new(false),
            device_id: Mutex::new(None),
            subscriptions: Mutex::new(HashSet::new()),
            closed: AtomicBool::new(false),
        });
        self.clients
            .lock()
            .expect("clients poisoned")
            .insert(id, Arc::clone(&client));
        log::info!("client connected");

        while let Some(message) = stream.next().await {
            match message {
                Ok(Message::Text(text)) => {
                    self.on_text(&client, text.as_str()).await;
                    if client.closed.load(Ordering::Relaxed) {
                        break;
                    }
                }
                Ok(Message::Binary(_)) => {
                    client.send_error(None, "bad_message", "binary messages unsupported");
                }
                Ok(Message::Close(_)) => break,
                Ok(_) => {}
                Err(_) => break,
            }
        }

        self.drop_client(&client);
        drop(client);
        let _ = tokio::time::timeout(Duration::from_secs(1), writer).await;
        log::info!("client disconnected");
    }

    fn drop_client(&self, client: &Arc<Client>) {
        self.clients
            .lock()
            .expect("clients poisoned")
            .remove(&client.id);
        let widgets: Vec<String> = client
            .subscriptions
            .lock()
            .map(|subscriptions| subscriptions.iter().cloned().collect())
            .unwrap_or_default();
        for widget in widgets {
            self.unsubscribe(client.id, &widget);
        }
    }

    async fn on_text(self: &Arc<Self>, client: &Arc<Client>, raw: &str) {
        let value: Value = match serde_json::from_str(raw) {
            Ok(value) => value,
            Err(_) => {
                client.send_error(None, "bad_message", "invalid JSON");
                return;
            }
        };
        let request_id = request_id_from_value(&value);
        let envelope: Envelope = match serde_json::from_value(value) {
            Ok(envelope) => envelope,
            Err(_) => {
                client.send_error(request_id.as_deref(), "bad_message", "invalid envelope");
                return;
            }
        };

        if envelope.v != PROTOCOL_VERSION {
            client.send_error(
                envelope.id.as_deref(),
                "unsupported_version",
                format!("supported protocol version is {PROTOCOL_VERSION}"),
            );
            return;
        }

        if envelope.message_type != "pair"
            && envelope.message_type != "hello"
            && !client.is_authenticated()
        {
            client.send_error(
                envelope.id.as_deref(),
                "unauthorized",
                "send pair or hello first",
            );
            return;
        }

        match envelope.message_type.as_str() {
            "pair" => self.handle_pair(client, &envelope),
            "hello" => self.handle_hello(client, &envelope),
            "edit" => self.handle_edit(client, &envelope).await,
            "action.run" => self.handle_action(client, &envelope),
            "widget.subscribe" => self.handle_subscribe(client, &envelope).await,
            "widget.unsubscribe" => self.handle_unsubscribe(client, &envelope),
            "widget.input" => self.handle_widget_input(client, &envelope).await,
            other => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    format!("unknown message type: {other}"),
                );
            }
        }
    }

    fn parse_payload<T: DeserializeOwned>(payload: &Map<String, Value>) -> Result<T, String> {
        serde_json::from_value(Value::Object(payload.clone())).map_err(|err| err.to_string())
    }

    fn handle_pair(&self, client: &Arc<Client>, envelope: &Envelope) {
        let payload: PairPayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        if !self
            .pairing
            .lock()
            .expect("pairing poisoned")
            .consume(&payload.code)
        {
            client.send_error(
                envelope.id.as_deref(),
                "unauthorized",
                "invalid or expired pairing code",
            );
            return;
        }
        let token = new_token();
        let device = match self
            .store
            .lock()
            .expect("store poisoned")
            .create_device(&payload.device_name, &token)
        {
            Ok(device) => device,
            Err(err) => {
                log::error!("failed to create device: {err}");
                client.send_error(envelope.id.as_deref(), "bad_message", "internal error");
                return;
            }
        };
        client.authenticated.store(true, Ordering::Relaxed);
        *client.device_id.lock().expect("device id poisoned") = Some(device.id.clone());
        client.send_message(
            envelope.id.as_deref(),
            "paired",
            json!({"token": token, "device_id": device.id}),
        );
    }

    fn handle_hello(&self, client: &Arc<Client>, envelope: &Envelope) {
        let payload: HelloPayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        let device = match self
            .store
            .lock()
            .expect("store poisoned")
            .find_device_by_token(&payload.token)
        {
            Ok(Some(device)) => device,
            Ok(None) => {
                client.send_error(envelope.id.as_deref(), "unauthorized", "invalid token");
                client.send_close(4001, "unauthorized");
                return;
            }
            Err(err) => {
                log::error!("failed to check token: {err}");
                client.send_error(envelope.id.as_deref(), "bad_message", "internal error");
                return;
            }
        };
        client.authenticated.store(true, Ordering::Relaxed);
        *client.device_id.lock().expect("device id poisoned") = Some(device.id.clone());
        if let Err(err) = self
            .store
            .lock()
            .expect("store poisoned")
            .touch_device(&device.id)
        {
            log::error!("failed to touch device: {err}");
        }
        client.send_message(
            envelope.id.as_deref(),
            "welcome",
            json!({"version": self.version(), "device_id": device.id}),
        );
        self.send_snapshot(client);
    }

    async fn handle_edit(self: &Arc<Self>, client: &Arc<Client>, envelope: &Envelope) {
        let payload = match EditPayload::from_value(&Value::Object(envelope.payload.clone())) {
            Ok(payload) => payload,
            Err(err) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "invalid_edit",
                    format!("invalid edit: {err}"),
                );
                return;
            }
        };

        let _guard = self.edit_lock.lock().await;
        let current_version = self.version();
        if payload.base_version != current_version {
            client.send_message(
                envelope.id.as_deref(),
                "edit.rejected",
                json!({"reason": "stale", "current_version": current_version}),
            );
            self.send_snapshot(client);
            return;
        }

        let current_pages = self.pages();
        let new_pages = match apply_edit(&current_pages, &payload.ops) {
            Ok(pages) => pages,
            Err(err) => {
                client.send_error(envelope.id.as_deref(), "invalid_edit", err.to_string());
                return;
            }
        };
        let new_version = current_version + 1;
        if let Err(err) = self
            .store
            .lock()
            .expect("store poisoned")
            .save_layout(new_version, &new_pages)
        {
            log::error!("failed to save layout: {err}");
            client.send_error(envelope.id.as_deref(), "bad_message", "internal error");
            return;
        }
        self.version.store(new_version, Ordering::Relaxed);
        *self.pages.lock().expect("pages poisoned") = new_pages;

        client.send_message(
            envelope.id.as_deref(),
            "edit.ok",
            json!({"version": new_version}),
        );
        let ops: Vec<Value> = payload.ops.iter().map(EditOp::to_value).collect();
        self.broadcast(
            "state.patch",
            json!({"version": new_version, "ops": ops}),
            Some(client),
        );
    }

    fn handle_action(&self, client: &Arc<Client>, envelope: &Envelope) {
        let payload: ActionRunPayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        let Some(action) = self.config.actions.get(&payload.action) else {
            client.send_error(
                envelope.id.as_deref(),
                "unknown_action",
                format!("unknown action: {}", payload.action),
            );
            return;
        };
        let (ok, error) = launch(action);
        client.send_message(
            envelope.id.as_deref(),
            "action.result",
            json!({"action": payload.action, "ok": ok, "error": error}),
        );
    }

    fn widget_handle(&self, widget_id: &str) -> Option<WidgetHandle> {
        let mut widgets = self.widgets.lock().expect("widgets poisoned");
        if let Some(widget) = widgets.get(widget_id) {
            return Some(Arc::clone(widget));
        }
        let widget = widgets::create(widget_id)?;
        let handle = Arc::new(Mutex::new(widget));
        widgets.insert(widget_id.to_string(), Arc::clone(&handle));
        Some(handle)
    }

    async fn widget_state(widget: WidgetHandle) -> Value {
        let result = tokio::task::spawn_blocking(move || {
            let mut widget = widget
                .lock()
                .map_err(|_| "widget state poisoned".to_string())?;
            widget.state()
        })
        .await;
        match result {
            Ok(Ok(state)) => state,
            Ok(Err(err)) => json!({"view": "error", "message": err}),
            Err(err) => json!({"view": "error", "message": err.to_string()}),
        }
    }

    async fn handle_subscribe(self: &Arc<Self>, client: &Arc<Client>, envelope: &Envelope) {
        let payload: WidgetSubscribePayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        let Some(widget) = self.widget_handle(&payload.widget) else {
            client.send_error(
                envelope.id.as_deref(),
                "bad_message",
                format!("unknown widget: {}", payload.widget),
            );
            return;
        };

        client
            .subscriptions
            .lock()
            .expect("subscriptions poisoned")
            .insert(payload.widget.clone());
        self.subscribers
            .lock()
            .expect("subscribers poisoned")
            .entry(payload.widget.clone())
            .or_default()
            .insert(client.id);

        let start_task = {
            let mut tasks = self.widget_tasks.lock().expect("widget tasks poisoned");
            match tasks.get(&payload.widget) {
                Some(task) if !task.is_finished() => false,
                _ => {
                    let server = Arc::clone(self);
                    let widget_id = payload.widget.clone();
                    let widget_handle = Arc::clone(&widget);
                    let task = tokio::spawn(async move {
                        server.widget_loop(widget_id, widget_handle).await;
                    });
                    tasks.insert(payload.widget.clone(), task);
                    true
                }
            }
        };
        let _ = start_task;

        let state = Self::widget_state(Arc::clone(&widget)).await;
        self.last_states
            .lock()
            .expect("last states poisoned")
            .insert(payload.widget.clone(), state.clone());
        client.send_message(
            envelope.id.as_deref(),
            "widget.state",
            json!({"widget": payload.widget, "state": state}),
        );
    }

    fn handle_unsubscribe(&self, client: &Arc<Client>, envelope: &Envelope) {
        let payload: WidgetUnsubscribePayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        self.unsubscribe(client.id, &payload.widget);
    }

    async fn handle_widget_input(self: &Arc<Self>, client: &Arc<Client>, envelope: &Envelope) {
        let payload: WidgetInputPayload = match Self::parse_payload(&envelope.payload) {
            Ok(payload) => payload,
            Err(_) => {
                client.send_error(
                    envelope.id.as_deref(),
                    "bad_message",
                    "invalid payload: 1 error(s)",
                );
                return;
            }
        };
        let Some(widget) = self.widget_handle(&payload.widget) else {
            client.send_error(
                envelope.id.as_deref(),
                "bad_message",
                format!("unknown widget: {}", payload.widget),
            );
            return;
        };
        let data = Value::Object(payload.data);
        let result = tokio::task::spawn_blocking(move || {
            let mut widget = widget
                .lock()
                .map_err(|_| "widget state poisoned".to_string())?;
            widget.handle_input(&data)
        })
        .await;
        if let Ok(Err(err)) = result {
            client.send_error(envelope.id.as_deref(), "bad_message", err);
        }
    }

    fn unsubscribe(&self, client_id: u64, widget_id: &str) {
        if let Some(client) = self
            .clients
            .lock()
            .expect("clients poisoned")
            .get(&client_id)
        {
            client
                .subscriptions
                .lock()
                .expect("subscriptions poisoned")
                .remove(widget_id);
        }
        let should_stop = {
            let mut subscribers = self.subscribers.lock().expect("subscribers poisoned");
            match subscribers.get_mut(widget_id) {
                Some(clients) => {
                    clients.remove(&client_id);
                    if clients.is_empty() {
                        subscribers.remove(widget_id);
                        true
                    } else {
                        false
                    }
                }
                None => false,
            }
        };
        if should_stop {
            if let Some(task) = self
                .widget_tasks
                .lock()
                .expect("widget tasks poisoned")
                .remove(widget_id)
            {
                task.abort();
            }
            self.last_states
                .lock()
                .expect("last states poisoned")
                .remove(widget_id);
        }
    }

    async fn widget_loop(self: Arc<Self>, widget_id: String, widget: WidgetHandle) {
        loop {
            let interval = widget
                .lock()
                .map(|widget| widget.interval())
                .unwrap_or(1.0)
                .max(0.015);
            tokio::time::sleep(Duration::from_secs_f64(interval)).await;
            if !self.has_subscribers(&widget_id) {
                return;
            }
            let state = Self::widget_state(Arc::clone(&widget)).await;
            let changed = {
                let mut last = self.last_states.lock().expect("last states poisoned");
                if last.get(&widget_id) == Some(&state) {
                    false
                } else {
                    last.insert(widget_id.clone(), state.clone());
                    true
                }
            };
            if !changed {
                continue;
            }
            let subscribers: HashSet<u64> = self
                .subscribers
                .lock()
                .expect("subscribers poisoned")
                .get(&widget_id)
                .cloned()
                .unwrap_or_default();
            for client_id in subscribers {
                let client = self
                    .clients
                    .lock()
                    .expect("clients poisoned")
                    .get(&client_id)
                    .cloned();
                let Some(client) = client else {
                    continue;
                };
                let subscribed = client
                    .subscriptions
                    .lock()
                    .expect("subscriptions poisoned")
                    .contains(&widget_id);
                if subscribed {
                    client.send_message(
                        None,
                        "widget.state",
                        json!({"widget": widget_id, "state": state}),
                    );
                }
            }
        }
    }

    fn has_subscribers(&self, widget_id: &str) -> bool {
        self.subscribers
            .lock()
            .expect("subscribers poisoned")
            .get(widget_id)
            .map(|subscribers| !subscribers.is_empty())
            .unwrap_or(false)
    }

    fn send_snapshot(&self, client: &Arc<Client>) {
        client.send_message(None, "state.snapshot", self.snapshot_payload());
    }

    fn broadcast(&self, message_type: &str, payload: Value, exclude: Option<&Arc<Client>>) {
        let clients: Vec<Arc<Client>> = self
            .clients
            .lock()
            .expect("clients poisoned")
            .values()
            .cloned()
            .collect();
        for client in clients {
            if exclude.is_some_and(|excluded| excluded.id == client.id) {
                continue;
            }
            if !client.is_authenticated() {
                continue;
            }
            client.send_message(None, message_type, payload.clone());
        }
    }
}

async fn ws_upgrade(ws: WebSocketUpgrade, State(server): State<Arc<Server>>) -> Response {
    // Match the Python websockets default message cap.
    ws.max_message_size(1024 * 1024)
        .max_frame_size(1024 * 1024)
        .on_upgrade(move |socket| server.handle_socket(socket))
}

fn new_token() -> String {
    let mut bytes = [0u8; 32];
    rand::thread_rng().fill_bytes(&mut bytes);
    URL_SAFE_NO_PAD.encode(bytes)
}

/// Convenience used by tests and the TUI summary.
pub fn widget_ids() -> Vec<&'static str> {
    widgets::ids()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::Component;

    #[test]
    fn snapshot_shape_matches_python() {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        let config = crate::config::load_config(Some(config_dir), Some(data_dir)).unwrap();
        let server = Server::open(config).unwrap();
        let snapshot = server.snapshot_payload();
        assert_eq!(snapshot["version"], 1);
        assert_eq!(snapshot["pages"][0]["id"], "home");
        assert_eq!(snapshot["pages"][0]["name"], "Home");
        assert_eq!(snapshot["pages"][0]["components"], json!([]));
        assert!(!snapshot["actions"].as_array().unwrap().is_empty());
        assert!(snapshot["widgets"]
            .as_array()
            .unwrap()
            .iter()
            .any(|value| value == "clock"));
        assert!(snapshot["actions"][0].get("argv").is_none());
    }

    #[test]
    fn component_round_trip_in_snapshot() {
        let component = Component::new("x", crate::models::ComponentKind::Button);
        let serialized = serde_json::to_value(component).unwrap();
        assert_eq!(serialized["size"], json!({"w": 1, "h": 1}));
        assert_eq!(serialized["widget"], Value::Null);
        assert_eq!(serialized["icon"], Value::Null);
        assert!(serialized["config"].as_object().unwrap().is_empty());
    }
}
