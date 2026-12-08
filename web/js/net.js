/* WebSocket transport: envelope framing, request correlation and reconnects. */

const PROTOCOL_VERSION = 1;
const RECONNECT_MIN_MS = 500;
const RECONNECT_MAX_MS = 10000;

export function wsUrl() {
  const params = new URLSearchParams(window.location.search);
  const requested = params.get("ws");
  const port = requested && /^\d+$/.test(requested) ? requested : "8765";
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  const host = window.location.hostname || "127.0.0.1";
  return `${scheme}://${host}:${port}`;
}

export class Connection {
  constructor(handlers = {}) {
    this.handlers = handlers;
    this.ws = null;
    this.pending = new Map();
    this.sequence = 0;
    this.retryDelay = RECONNECT_MIN_MS;
    this.reconnectTimer = null;
    this.enabled = false;
    this.status = "offline";
  }

  start() {
    this.enabled = true;
    this._connect();
  }

  stop() {
    this.enabled = false;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      try {
        ws.close();
      } catch (error) {
        console.debug("close failed", error);
      }
    }
    this._rejectPending(new Error("connection stopped"));
    this._setStatus("offline");
  }

  markConnected() {
    this._setStatus("connected");
  }

  /** Drop the socket so the normal backoff path fetches a fresh snapshot. */
  forceReconnect() {
    if (this.ws) {
      try {
        this.ws.close();
      } catch (error) {
        console.debug("close failed", error);
      }
    }
  }

  send(type, payload = {}) {
    const ws = this.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    const id = `c${++this.sequence}`;
    ws.send(
      JSON.stringify({ v: PROTOCOL_VERSION, id, type, payload })
    );
    return id;
  }

  request(type, payload = {}) {
    const ws = this.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error("not connected"));
    }
    const id = `c${++this.sequence}`;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      try {
        ws.send(JSON.stringify({ v: PROTOCOL_VERSION, id, type, payload }));
      } catch (error) {
        this.pending.delete(id);
        reject(error);
      }
    });
  }

  _setStatus(status) {
    if (this.status === status) return;
    this.status = status;
    try {
      this.handlers.onStatus?.(status);
    } catch (error) {
      console.error("status handler failed", error);
    }
  }

  _connect() {
    if (!this.enabled) return;
    this._setStatus("connecting");
    let ws;
    try {
      ws = new WebSocket(wsUrl());
    } catch (error) {
      this._scheduleReconnect();
      return;
    }
    this.ws = ws;

    ws.addEventListener("open", () => {
      if (this.ws !== ws) return;
      this.retryDelay = RECONNECT_MIN_MS;
      try {
        this.handlers.onOpen?.();
      } catch (error) {
        console.error("open handler failed", error);
      }
    });

    ws.addEventListener("message", (event) => {
      if (this.ws !== ws) return;
      this._onMessage(event.data);
    });

    ws.addEventListener("close", (event) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this._rejectPending(new Error("connection lost"));
      this._setStatus("offline");
      try {
        this.handlers.onClose?.(event.code, event.reason);
      } catch (error) {
        console.error("close handler failed", error);
      }
      if (this.enabled) this._scheduleReconnect();
    });

    ws.addEventListener("error", () => {
      /* the close event follows */
    });
  }

  _scheduleReconnect() {
    if (!this.enabled || this.reconnectTimer !== null) return;
    const delay = this.retryDelay;
    this.retryDelay = Math.min(this.retryDelay * 2, RECONNECT_MAX_MS);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.enabled) this._connect();
    }, delay);
  }

  _rejectPending(error) {
    for (const { reject } of this.pending.values()) {
      try {
        reject(error);
      } catch (rejectError) {
        console.error("reject failed", rejectError);
      }
    }
    this.pending.clear();
  }

  _onMessage(raw) {
    let message;
    try {
      message = JSON.parse(raw);
    } catch (error) {
      console.warn("ignoring malformed server message", error);
      return;
    }
    if (!message || typeof message !== "object") return;

    if (typeof message.id === "string" && this.pending.has(message.id)) {
      const pending = this.pending.get(message.id);
      this.pending.delete(message.id);
      if (message.type === "error") {
        const payload = message.payload || {};
        const error = new Error(
          typeof payload.message === "string" ? payload.message : "request failed"
        );
        error.code = payload.code;
        pending.reject(error);
      } else {
        pending.resolve(message.payload);
      }
      return;
    }

    try {
      if (message.type === "state.snapshot") {
        this.handlers.onSnapshot?.(message.payload);
      } else if (message.type === "state.patch") {
        this.handlers.onPatch?.(message.payload);
      } else if (message.type === "widget.state") {
        this.handlers.onWidgetState?.(message.payload);
      } else if (message.type === "error") {
        this.handlers.onError?.(message.payload, message.id);
      }
    } catch (error) {
      console.error("message handler failed", error);
    }
  }
}
