"""Application entry point and signal handling."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from .config import load_config
from .ws_server import FeltdeckServer

log = logging.getLogger(__name__)


async def _run() -> None:
    config = load_config()
    server = FeltdeckServer(config)
    await server.start(announce=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if hasattr(signal, "SIGUSR1"):
        loop.add_signal_handler(signal.SIGUSR1, server.refresh_pairing)

    try:
        await stop.wait()
    finally:
        log.info("shutting down")
        await server.stop()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
