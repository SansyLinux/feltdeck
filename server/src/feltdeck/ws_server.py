"""WebSocket server, protocol dispatch and widget subscription tasks."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from . import auth
from .actions import launch
from .config import Config
from .layout import InvalidEdit, apply_edit, seed_layout
from .models import (
    PROTOCOL_VERSION,
    ActionRunPayload,
    EditPayload,
    Envelope,
    HelloPayload,
    PairPayload,
    WidgetInputPayload,
    WidgetSubscribePayload,
    WidgetUnsubscribePayload,
)
from .pairing import PairingManager
from .store import Store
from .widgets import registry
from .widgets.base import Widget

log = logging.getLogger(__name__)


@dataclass(eq=False)
class Client:
    websocket: ServerConnection
    device_id: str | None = None
    authenticated: bool = False
    subscriptions: set[str] = field(default_factory=set)


class FeltdeckServer:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.store: Store | None = None
        self.version = 0
        self.pages = []
        self.port = config.port
        self.pairing = PairingManager()

        self._server: Server | None = None
        self._clients: set[Client] = set()
        self._edit_lock = asyncio.Lock()
        self._subscribers: dict[str, set[Client]] = {}
        self._widget_tasks: dict[str, asyncio.Task[None]] = {}
        self._last_states: dict[str, dict[str, Any]] = {}
        self._widgets: dict[str, Widget] = {}

    # --- lifecycle -------------------------------------------------------------------

    async def start(self, announce: bool = True) -> None:
        self.store = Store(self.config.db_path)
        self.version, self.pages = self.store.load_layout()
        if self.version == 0 and not self.pages:
            self.pages = seed_layout(self.config.actions)
            self.version = 1
            self.store.save_layout(self.version, self.pages)

        registry.discover()
        self.pairing.generate()
        self._server = await serve(self._handle, self.config.host, self.config.port)
        self.port = self._server.sockets[0].getsockname()[1]
        if announce:
            self.pairing.print_qr_and_code(
                self.port, self.config.scheme, self.config.web_port
            )
        log.info("listening on %s:%s", self.config.host, self.port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        tasks = list(self._widget_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._widget_tasks.clear()
        for client in list(self._clients):
            try:
                await client.websocket.close()
            except Exception:  # pragma: no cover - best effort on shutdown
                pass
        self._clients.clear()
        self._subscribers.clear()
        self._last_states.clear()
        if self.store is not None:
            self.store.close()
            self.store = None

    def refresh_pairing(self) -> None:
        self.pairing.generate()
        self.pairing.print_fresh_code()

    async def revoke_device(self, device_id: str) -> None:
        if self.store is not None:
            self.store.revoke_device(device_id)
        for client in list(self._clients):
            if client.device_id == device_id:
                try:
                    await client.websocket.close(4001, "device revoked")
                except Exception:  # pragma: no cover - best effort
                    pass

    # --- connection handling ---------------------------------------------------------

    async def _handle(self, websocket: ServerConnection) -> None:
        client = Client(websocket=websocket)
        self._clients.add(client)
        log.info("client connected")
        try:
            async for raw in websocket:
                if isinstance(raw, bytes):
                    await self._send_error(client, None, "bad_message", "binary messages unsupported")
                    continue
                await self._on_text(client, raw)
        except ConnectionClosed:
            pass
        finally:
            await self._drop_client(client)
            log.info("client disconnected")

    async def _drop_client(self, client: Client) -> None:
        self._clients.discard(client)
        for widget_id in list(client.subscriptions):
            await self._unsubscribe(client, widget_id)
        client.subscriptions.clear()

    async def _on_text(self, client: Client, raw: str) -> None:
        request_id: str | None = None
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            await self._send_error(client, None, "bad_message", "invalid JSON")
            return

        if isinstance(data, dict) and isinstance(data.get("id"), str):
            request_id = data["id"]

        try:
            envelope = Envelope.model_validate(data)
        except ValidationError:
            await self._send_error(client, request_id, "bad_message", "invalid envelope")
            return

        if envelope.v != PROTOCOL_VERSION:
            await self._send_error(
                client,
                envelope.id,
                "unsupported_version",
                f"supported protocol version is {PROTOCOL_VERSION}",
            )
            return

        if envelope.type not in ("pair", "hello") and not client.authenticated:
            await self._send_error(
                client, envelope.id, "unauthorized", "send pair or hello first"
            )
            return

        try:
            await self._dispatch(client, envelope)
        except ValidationError as exc:
            await self._send_error(
                client, envelope.id, "bad_message", f"invalid payload: {exc.error_count()} error(s)"
            )
        except ConnectionClosed:
            raise
        except Exception:
            log.exception("unhandled error while processing %s", envelope.type)
            await self._send_error(client, envelope.id, "bad_message", "internal error")

    async def _dispatch(self, client: Client, envelope: Envelope) -> None:
        if envelope.type == "pair":
            await self._handle_pair(client, envelope)
        elif envelope.type == "hello":
            await self._handle_hello(client, envelope)
        elif envelope.type == "edit":
            await self._handle_edit(client, envelope)
        elif envelope.type == "action.run":
            await self._handle_action(client, envelope)
        elif envelope.type == "widget.subscribe":
            await self._handle_subscribe(client, envelope)
        elif envelope.type == "widget.unsubscribe":
            await self._handle_unsubscribe(client, envelope)
        elif envelope.type == "widget.input":
            await self._handle_widget_input(client, envelope)
        else:
            await self._send_error(
                client, envelope.id, "bad_message", f"unknown message type: {envelope.type}"
            )

    # --- handshake -------------------------------------------------------------------

    async def _handle_pair(self, client: Client, envelope: Envelope) -> None:
        payload = PairPayload.model_validate(envelope.payload)
        if not self.pairing.consume(payload.code):
            await self._send_error(
                client, envelope.id, "unauthorized", "invalid or expired pairing code"
            )
            return
        assert self.store is not None
        token = secrets.token_urlsafe(32)
        device = self.store.create_device(payload.device_name, token)
        client.device_id = device.id
        client.authenticated = True
        await self._send(
            client,
            envelope.id,
            "paired",
            {"token": token, "device_id": device.id},
        )

    async def _handle_hello(self, client: Client, envelope: Envelope) -> None:
        payload = HelloPayload.model_validate(envelope.payload)
        assert self.store is not None
        device = auth.check_token(self.store, payload.token)
        if device is None:
            await self._send_error(client, envelope.id, "unauthorized", "invalid token")
            await client.websocket.close(code=4001, reason="unauthorized")
            return
        client.device_id = device.id
        client.authenticated = True
        self.store.touch_device(device.id)
        await self._send(
            client,
            envelope.id,
            "welcome",
            {"version": self.version, "device_id": device.id},
        )
        await self._send_snapshot(client)

    # --- edits -----------------------------------------------------------------------

    async def _handle_edit(self, client: Client, envelope: Envelope) -> None:
        try:
            payload = EditPayload.model_validate(envelope.payload)
        except ValidationError as exc:
            await self._send_error(
                client, envelope.id, "invalid_edit", f"invalid edit: {exc.error_count()} error(s)"
            )
            return
        async with self._edit_lock:
            if payload.base_version != self.version:
                await self._send(
                    client,
                    envelope.id,
                    "edit.rejected",
                    {"reason": "stale", "current_version": self.version},
                )
                await self._send_snapshot(client)
                return
            try:
                new_pages = apply_edit(self.pages, payload.ops)
            except InvalidEdit as exc:
                await self._send_error(client, envelope.id, "invalid_edit", str(exc))
                return

            assert self.store is not None
            new_version = self.version + 1
            self.store.save_layout(new_version, new_pages)
            self.version = new_version
            self.pages = new_pages

            await self._send(client, envelope.id, "edit.ok", {"version": self.version})
            ops = [op.model_dump(mode="json") for op in payload.ops]
            await self._broadcast(
                "state.patch",
                {"version": self.version, "ops": ops},
                exclude=client,
            )

    # --- actions ---------------------------------------------------------------------

    async def _handle_action(self, client: Client, envelope: Envelope) -> None:
        payload = ActionRunPayload.model_validate(envelope.payload)
        action = self.config.actions.get(payload.action)
        if action is None:
            await self._send_error(
                client, envelope.id, "unknown_action", f"unknown action: {payload.action}"
            )
            return
        ok, error = await asyncio.to_thread(launch, action)
        await self._send(
            client,
            envelope.id,
            "action.result",
            {"action": payload.action, "ok": ok, "error": error},
        )

    # --- widgets ---------------------------------------------------------------------

    def _widget(self, widget_id: str) -> Widget | None:
        if widget_id in self._widgets:
            return self._widgets[widget_id]
        widget = registry.create(widget_id)
        if widget is not None:
            self._widgets[widget_id] = widget
        return widget

    async def _handle_subscribe(self, client: Client, envelope: Envelope) -> None:
        payload = WidgetSubscribePayload.model_validate(envelope.payload)
        widget = self._widget(payload.widget)
        if widget is None:
            await self._send_error(
                client, envelope.id, "bad_message", f"unknown widget: {payload.widget}"
            )
            return

        client.subscriptions.add(payload.widget)
        self._subscribers.setdefault(payload.widget, set()).add(client)
        if payload.widget not in self._widget_tasks:
            self._widget_tasks[payload.widget] = asyncio.create_task(
                self._widget_loop(payload.widget, widget)
            )

        try:
            state = await asyncio.to_thread(widget.state)
        except Exception as exc:
            log.exception("widget %s failed on subscribe", payload.widget)
            state = {"view": "error", "message": str(exc)}
        self._last_states[payload.widget] = state
        await self._send(
            client,
            envelope.id,
            "widget.state",
            {"widget": payload.widget, "state": state},
        )

    async def _handle_unsubscribe(self, client: Client, envelope: Envelope) -> None:
        payload = WidgetUnsubscribePayload.model_validate(envelope.payload)
        client.subscriptions.discard(payload.widget)
        await self._unsubscribe(client, payload.widget)

    async def _unsubscribe(self, client: Client, widget_id: str) -> None:
        subscribers = self._subscribers.get(widget_id)
        if subscribers is not None:
            subscribers.discard(client)
            if not subscribers:
                self._subscribers.pop(widget_id, None)
                task = self._widget_tasks.pop(widget_id, None)
                if task is not None:
                    task.cancel()
                self._last_states.pop(widget_id, None)

    async def _handle_widget_input(self, client: Client, envelope: Envelope) -> None:
        payload = WidgetInputPayload.model_validate(envelope.payload)
        widget = self._widget(payload.widget)
        if widget is None:
            await self._send_error(
                client, envelope.id, "bad_message", f"unknown widget: {payload.widget}"
            )
            return
        try:
            await asyncio.to_thread(widget.handle_input, payload.data)
        except Exception as exc:
            log.exception("widget %s failed handling input", payload.widget)
            await self._send_error(client, envelope.id, "bad_message", str(exc))

    async def _widget_loop(self, widget_id: str, widget: Widget) -> None:
        try:
            while self._subscribers.get(widget_id):
                await asyncio.sleep(max(0.015, float(widget.interval)))
                if not self._subscribers.get(widget_id):
                    return
                try:
                    state = await asyncio.to_thread(widget.state)
                except Exception as exc:
                    log.exception("widget %s failed", widget_id)
                    state = {"view": "error", "message": str(exc)}
                if state == self._last_states.get(widget_id):
                    continue
                self._last_states[widget_id] = state
                for subscriber in list(self._subscribers.get(widget_id, ())):
                    if widget_id in subscriber.subscriptions:
                        await self._safe_send(
                            subscriber,
                            "widget.state",
                            {"widget": widget_id, "state": state},
                        )
        except asyncio.CancelledError:
            raise
        finally:
            self._widget_tasks.pop(widget_id, None)

    # --- outbound --------------------------------------------------------------------

    async def _send_snapshot(self, client: Client) -> None:
        await self._send(client, None, "state.snapshot", self._snapshot_payload())

    def _snapshot_payload(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "pages": [page.model_dump(mode="json") for page in self.pages],
            "actions": [
                {"id": action.id, "label": action.label, "icon": action.icon}
                for action in self.config.actions.values()
            ],
            "widgets": registry.ids(),
        }

    async def _broadcast(
        self, message_type: str, payload: dict[str, Any], exclude: Client | None = None
    ) -> None:
        for client in list(self._clients):
            if client is exclude or not client.authenticated:
                continue
            await self._safe_send(client, message_type, payload)

    async def _send(
        self,
        client: Client,
        request_id: str | None,
        message_type: str,
        payload: dict[str, Any],
    ) -> None:
        message = {
            "v": PROTOCOL_VERSION,
            "id": request_id,
            "type": message_type,
            "payload": payload,
        }
        await client.websocket.send(json.dumps(message, separators=(",", ":")))

    async def _safe_send(
        self, client: Client, message_type: str, payload: dict[str, Any]
    ) -> None:
        try:
            await self._send(client, None, message_type, payload)
        except ConnectionClosed:
            pass
        except Exception:  # pragma: no cover - best effort for dead peers
            log.debug("failed to send %s", message_type, exc_info=True)

    async def _send_error(
        self,
        client: Client,
        request_id: str | None,
        code: str,
        message: str,
    ) -> None:
        try:
            await self._send(client, request_id, "error", {"code": code, "message": message})
        except ConnectionClosed:
            pass
