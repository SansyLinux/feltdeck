"""Application entry point and signal handling."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

from .config import load_config
from .web_server import WebServer
from .ws_server import FeltdeckServer

log = logging.getLogger(__name__)


async def _run() -> None:
    config = load_config()
    web_server = WebServer(config.host, config.web_port, config.web_dir)
    try:
        web_server.start()
    except OSError:
        log.exception("failed to start the web UI on port %s", config.web_port)
    else:
        config.web_port = web_server.bound_port
        log.info(
            "web UI on http://%s:%s serving %s",
            config.host,
            config.web_port,
            config.web_dir,
        )

    server = FeltdeckServer(config)
    try:
        await server.start(announce=True)
    except BaseException:
        web_server.stop()
        raise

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
        web_server.stop()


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
