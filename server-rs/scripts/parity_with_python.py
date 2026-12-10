#!/usr/bin/env python3
"""Manual parity check: Python server vs the Rust binary.

Run from the repository root with the Python server virtualenv:

    server/.venv/bin/python server-rs/scripts/parity_with_python.py

Set FELTDECK_RS_BIN to override the binary location.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "server" / "src"))

from feltdeck.config import load_config
from feltdeck.desktop_apps import merge_desktop_actions
from feltdeck.ws_server import FeltdeckServer
from websockets.asyncio.client import connect

CONFIG = f'''[server]
host = "127.0.0.1"
port = 0
scheme = "ws"
web_port = 0
web_dir = "{REPO / "web"}"

[actions.true]
label = "True"
icon = "material:check"
argv = ["true"]

[actions.kitty]
label = "Kitty"
icon = "material:terminal"
argv = ["kitty"]
'''

_binary_env = os.environ.get("FELTDECK_RS_BIN")
_binary_candidates = [
    Path(_binary_env) if _binary_env else None,
    REPO / "server-rs" / "target" / "release" / "feltdeck",
    REPO / "server-rs" / "target" / "x86_64-unknown-linux-musl" / "release" / "feltdeck",
    REPO / "server-rs" / "target" / "debug" / "feltdeck",
    REPO / "server-rs" / "target" / "x86_64-unknown-linux-musl" / "debug" / "feltdeck",
]
BIN = next((path for path in _binary_candidates if path and path.exists()), None)
if BIN is None:
    raise SystemExit(
        "Rust binary not found. Build it with `cargo build --release` "
        "or set FELTDECK_RS_BIN."
    )


def make_dirs() -> Path:
    root = Path(tempfile.mkdtemp(prefix="feltdeck-parity-"))
    (root / "config").mkdir()
    (root / "data").mkdir()
    (root / "config" / "config.toml").write_text(CONFIG, encoding="utf-8")
    return root


async def send(ws, message_type: str, payload: dict, request_id: str | None = None) -> None:
    await ws.send(
        json.dumps({"v": 1, "id": request_id, "type": message_type, "payload": payload})
    )


async def recv_until(ws, message_type: str, timeout: float = 10.0) -> dict:
    while True:
        message = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if message.get("type") == message_type:
            return message


async def pair_and_hello(url: str, code: str) -> tuple[object, str, dict]:
    ws = await connect(url)
    await send(ws, "pair", {"code": code, "device_name": "parity"})
    paired = await recv_until(ws, "paired")
    token = paired["payload"]["token"]
    await send(ws, "hello", {"token": token, "device_name": "parity"})
    await recv_until(ws, "welcome")
    snapshot = await recv_until(ws, "state.snapshot")
    return ws, token, snapshot["payload"]


async def resnapshot(ws, token: str) -> dict:
    await send(ws, "hello", {"token": token, "device_name": "parity"})
    await recv_until(ws, "welcome")
    return (await recv_until(ws, "state.snapshot"))["payload"]


async def python_snapshot() -> dict:
    root = make_dirs()
    config = load_config(root / "config", root / "data")
    config.port = 0
    merge_desktop_actions(config.actions)
    server = FeltdeckServer(config)
    await server.start(announce=False)
    try:
        server.pairing.generate()
        ws, _, snapshot = await pair_and_hello(
            f"ws://127.0.0.1:{server.port}", server.pairing.code
        )
        await ws.close()
        return snapshot
    finally:
        await server.stop()


def start_rust() -> tuple[subprocess.Popen[str], str, int, str]:
    root = make_dirs()
    env = dict(
        os.environ,
        FELTDECK_CONFIG_DIR=str(root / "config"),
        FELTDECK_DATA_DIR=str(root / "data"),
    )
    process = subprocess.Popen(
        [str(BIN), "--no-tui"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    code = ws_port = None
    web_url = None
    deadline = time.time() + 10
    while time.time() < deadline:
        line = process.stdout.readline()
        if not line:
            if process.poll() is not None:
                break
            continue
        match = re.search(r"Feltdeck pairing code: (\w+)", line)
        if match:
            code = match.group(1)
        match = re.search(r"WebSocket: ws://[^:]+:(\d+)", line)
        if match:
            ws_port = int(match.group(1))
        match = re.search(r"Web UI: (http://[^\s]+)", line)
        if match and web_url is None:
            web_url = match.group(1)
        if code and ws_port and web_url:
            break
    if not (code and ws_port and web_url):
        process.kill()
        raise RuntimeError(process.stderr.read())
    return process, code, ws_port, web_url


async def rust_snapshot() -> tuple[subprocess.Popen[str], dict, str]:
    process, code, port, web_url = start_rust()
    try:
        ws, _, snapshot = await pair_and_hello(f"ws://127.0.0.1:{port}", code)
        await ws.close()
        return process, snapshot, web_url
    except Exception:
        process.kill()
        raise


def http_checks(web_url: str) -> dict[str, object]:
    from urllib.parse import urlsplit

    parsed = urlsplit(web_url)
    port = parsed.port
    result: dict[str, object] = {}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("GET", "/")
    response = connection.getresponse()
    body = response.read()
    result["index"] = (
        response.status,
        response.getheader("Cache-Control"),
        b"feltdeck" in body.lower(),
    )
    connection.close()
    for path in ("/../config/config.toml", "/%2e%2e/config/config.toml", "/..%2fconfig%2fconfig.toml"):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        result[f"traversal {path}"] = (response.status, b"[server]" not in body)
        connection.close()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/")
    response = connection.getresponse()
    response.read()
    result["post"] = response.status
    connection.close()
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/matugen.json", timeout=5) as response:
        result["matugen"] = (
            response.status,
            response.headers["Cache-Control"],
            isinstance(json.loads(response.read()), dict),
        )
    return result


async def main() -> int:
    python = await python_snapshot()
    process, rust, web_url = await rust_snapshot()
    try:
        checks: list[tuple[str, bool]] = [
            ("snapshot", python == rust),
            ("http", http_checks(web_url) == {
                "index": (200, "no-store", True),
                "traversal /../config/config.toml": (404, True),
                "traversal /%2e%2e/config/config.toml": (404, True),
                "traversal /..%2fconfig%2fconfig.toml": (404, True),
                "post": 405,
                "matugen": (200, "no-store", True),
            }),
        ]
        if python != rust:
            print("Python snapshot:")
            print(json.dumps(python, indent=2, sort_keys=True))
            print("Rust snapshot:")
            print(json.dumps(rust, indent=2, sort_keys=True))
        for name, passed in checks:
            print(f"{name}: {'PASS' if passed else 'FAIL'}")
        return 0 if all(passed for _, passed in checks) else 1
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
