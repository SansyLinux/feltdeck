#!/usr/bin/env python3
"""Minimal fake phone: pair, then relay JSON lines from stdin to the server.

Usage::

    uv run python scripts/fake_phone.py --code ABCD2345
    uv run python scripts/fake_phone.py --url ws://127.0.0.1:8765 --code ABCD2345

Every server reply is printed as one JSON line on stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed


def envelope(message_type: str, request_id: str | None, payload: dict) -> str:
    return json.dumps(
        {"v": 1, "id": request_id, "type": message_type, "payload": payload}
    )


async def print_replies(websocket) -> None:
    try:
        async for raw in websocket:
            print(raw, flush=True)
    except ConnectionClosed:
        pass


async def run(args: argparse.Namespace) -> int:
    async with connect(args.url) as websocket:
        await websocket.send(
            envelope(
                "pair",
                "pair",
                {"code": args.code, "device_name": args.name},
            )
        )
        paired = json.loads(await websocket.recv())
        if paired.get("type") == "error":
            print(json.dumps(paired), flush=True)
            return 1
        token = paired["payload"]["token"]
        print(json.dumps(paired), flush=True)

        await websocket.send(
            envelope("hello", "hello", {"token": token, "device_name": args.name})
        )

        printer = asyncio.create_task(print_replies(websocket))
        try:
            while True:
                line = await asyncio.to_thread(sys.stdin.readline)
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    print(f"not JSON: {line}", file=sys.stderr, flush=True)
                    continue
                await websocket.send(line)
        finally:
            printer.cancel()
            try:
                await printer
            except asyncio.CancelledError:
                pass
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Feltdeck fake phone client")
    parser.add_argument("--url", default="ws://127.0.0.1:8765")
    parser.add_argument("--code", required=True, help="8-character pairing code")
    parser.add_argument("--name", default="fake-phone")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
