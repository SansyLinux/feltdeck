"""End-to-end protocol tests against an in-process server."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from feltdeck.config import load_config
from feltdeck.ws_server import FeltdeckServer

TEST_CONFIG = """\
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
"""


@pytest.fixture
def env_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(TEST_CONFIG, encoding="utf-8")
    monkeypatch.setenv("FELTDECK_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("FELTDECK_DATA_DIR", str(data_dir))
    return tmp_path


@pytest.fixture
async def server_factory(env_dirs: Path):
    servers: list[FeltdeckServer] = []

    async def make() -> FeltdeckServer:
        config = load_config()
        config.port = 0
        server = FeltdeckServer(config)
        await server.start(announce=False)
        servers.append(server)
        return server

    yield make

    for server in reversed(servers):
        await server.stop()


@pytest.fixture
async def server(server_factory) -> FeltdeckServer:
    return await server_factory()


async def send(ws, message_type: str, payload: dict, request_id: str | None = None) -> None:
    await ws.send(
        json.dumps({"v": 1, "id": request_id, "type": message_type, "payload": payload})
    )


async def recv_until(ws, message_type: str, timeout: float = 5.0) -> dict:
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout)
        message = json.loads(raw)
        if message.get("type") == message_type:
            return message


async def connect_client(server: FeltdeckServer) -> tuple[object, dict]:
    ws = await connect(f"ws://127.0.0.1:{server.port}")
    server.pairing.generate()
    await send(ws, "pair", {"code": server.pairing.code, "device_name": "test-phone"})
    paired = await recv_until(ws, "paired")
    token = paired["payload"]["token"]
    await send(ws, "hello", {"token": token, "device_name": "test-phone"})
    await recv_until(ws, "welcome")
    snapshot = await recv_until(ws, "state.snapshot")
    return ws, snapshot["payload"]


async def test_unauthorized_before_hello(server: FeltdeckServer) -> None:
    ws = await connect(f"ws://127.0.0.1:{server.port}")
    try:
        await send(ws, "action.run", {"action": "true"}, "req-1")
        error = await recv_until(ws, "error")
        assert error["id"] == "req-1"
        assert error["payload"]["code"] == "unauthorized"
    finally:
        await ws.close()


async def test_pair_then_hello_returns_home_snapshot(server: FeltdeckServer) -> None:
    ws, snapshot = await connect_client(server)
    try:
        assert snapshot["pages"][0]["name"] == "Home"
        assert snapshot["pages"][0]["components"] == []
        assert "clock" in snapshot["widgets"]
        assert {action["id"] for action in snapshot["actions"]} == {"true", "kitty"}
        for action in snapshot["actions"]:
            assert "argv" not in action
    finally:
        await ws.close()


async def test_add_component_broadcasts_patch(server: FeltdeckServer) -> None:
    ws_a, snapshot = await connect_client(server)
    ws_b, _ = await connect_client(server)
    try:
        page_id = snapshot["pages"][0]["id"]
        version = snapshot["version"]
        component = {
            "id": "new-btn",
            "kind": "button",
            "label": "New",
            "icon": "material:star",
            "size": {"w": 1, "h": 1},
            "action": "true",
        }
        await send(
            ws_a,
            "edit",
            {
                "base_version": version,
                "ops": [
                    {"op": "add_component", "page_id": page_id, "component": component}
                ],
            },
            "edit-1",
        )
        ok = await recv_until(ws_a, "edit.ok")
        assert ok["id"] == "edit-1"
        assert ok["payload"]["version"] == version + 1

        patch = await recv_until(ws_b, "state.patch")
        assert patch["id"] is None
        assert patch["payload"]["version"] == version + 1
        op = patch["payload"]["ops"][0]
        assert op["op"] == "add_component"
        assert op["component"]["id"] == "new-btn"
    finally:
        await ws_a.close()
        await ws_b.close()


async def test_stale_edit_rejected_and_snapshot_sent(server: FeltdeckServer) -> None:
    ws, snapshot = await connect_client(server)
    try:
        version = snapshot["version"]
        page_id = snapshot["pages"][0]["id"]
        component = {"id": "stale-btn", "kind": "button", "label": "Stale"}
        await send(
            ws,
            "edit",
            {
                "base_version": version - 1,
                "ops": [
                    {"op": "add_component", "page_id": page_id, "component": component}
                ],
            },
            "stale-1",
        )
        rejected = await recv_until(ws, "edit.rejected")
        assert rejected["id"] == "stale-1"
        assert rejected["payload"] == {"reason": "stale", "current_version": version}
        follow_up = await recv_until(ws, "state.snapshot")
        assert follow_up["payload"]["version"] == version
    finally:
        await ws.close()


async def test_invalid_edit_changes_nothing(server: FeltdeckServer) -> None:
    ws, snapshot = await connect_client(server)
    try:
        version = snapshot["version"]
        page_id = snapshot["pages"][0]["id"]
        if snapshot["pages"][0]["components"]:
            existing_id = snapshot["pages"][0]["components"][0]["id"]
        else:
            existing_id = "seed-btn"
            await send(
                ws,
                "edit",
                {
                    "base_version": version,
                    "ops": [
                        {
                            "op": "add_component",
                            "page_id": page_id,
                            "component": {"id": existing_id, "kind": "button", "label": "Seed"},
                        }
                    ],
                },
                "edit-seed",
            )
            ok = await recv_until(ws, "edit.ok")
            version = ok["payload"]["version"]
        expected_count = sum(len(page.components) for page in server.pages)
        component = {"id": existing_id, "kind": "button", "label": "Duplicate"}
        await send(
            ws,
            "edit",
            {
                "base_version": version,
                "ops": [
                    {"op": "add_component", "page_id": page_id, "component": component},
                    {
                        "op": "add_component",
                        "page_id": "does-not-exist",
                        "component": {"id": "other", "kind": "button"},
                    },
                ],
            },
            "bad-1",
        )
        error = await recv_until(ws, "error")
        assert error["id"] == "bad-1"
        assert error["payload"]["code"] == "invalid_edit"
        assert server.version == version
        assert sum(len(page.components) for page in server.pages) == expected_count
    finally:
        await ws.close()


async def test_action_run_success_and_unknown(server: FeltdeckServer) -> None:
    ws, _ = await connect_client(server)
    try:
        await send(ws, "action.run", {"action": "true"}, "run-1")
        result = await recv_until(ws, "action.result")
        assert result["id"] == "run-1"
        assert result["payload"]["action"] == "true"
        assert result["payload"]["ok"] is True
        assert result["payload"]["error"] is None

        await send(ws, "action.run", {"action": "missing"}, "run-2")
        error = await recv_until(ws, "error")
        assert error["id"] == "run-2"
        assert error["payload"]["code"] == "unknown_action"
    finally:
        await ws.close()


async def test_clock_subscribe_returns_state(server: FeltdeckServer) -> None:
    ws, _ = await connect_client(server)
    try:
        await send(ws, "widget.subscribe", {"widget": "clock"}, "sub-1")
        message = await recv_until(ws, "widget.state")
        assert message["id"] == "sub-1"
        assert message["payload"]["widget"] == "clock"
        state = message["payload"]["state"]
        assert state["view"] == "text"
        assert state["label"] == "Clock"
        assert re.fullmatch(r"\d{2}:\d{2}", state["value"])
    finally:
        await ws.close()


async def test_layout_persists_across_restart(server_factory) -> None:
    server = await server_factory()
    ws, snapshot = await connect_client(server)
    page_id = snapshot["pages"][0]["id"]
    version = snapshot["version"]
    component = {"id": "persisted", "kind": "button", "label": "Persisted"}
    await send(
        ws,
        "edit",
        {
            "base_version": version,
            "ops": [{"op": "add_component", "page_id": page_id, "component": component}],
        },
        "persist-1",
    )
    await recv_until(ws, "edit.ok")
    await ws.close()
    await server.stop()

    restarted = await server_factory()
    ws2, snapshot2 = await connect_client(restarted)
    try:
        component_ids = {
            comp["id"]
            for page in snapshot2["pages"]
            for comp in page["components"]
        }
        assert "persisted" in component_ids
        assert snapshot2["version"] == version + 1
    finally:
        await ws2.close()
