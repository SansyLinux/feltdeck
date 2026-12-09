"""Application entry point and signal handling."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from .config import load_config
from .desktop_apps import merge_desktop_actions
from .tui import RingLogHandler, run_tui
from .web_server import WebServer, find_matugen_files
from .ws_server import FeltdeckServer

log = logging.getLogger(__name__)


def _use_tui() -> bool:
    if "--no-tui" in sys.argv:
        return False
    return sys.stdin.isatty() and sys.stdout.isatty()


async def _run(use_tui: bool, log_handler: RingLogHandler | None) -> bool:
    config = load_config()
    merge_desktop_actions(config.actions)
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
        await server.start(announce=not use_tui)
    except BaseException:
        web_server.stop()
        raise

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    if hasattr(signal, "SIGUSR1"):
        if use_tui:
            loop.add_signal_handler(signal.SIGUSR1, server.pairing.generate)
        else:
            loop.add_signal_handler(signal.SIGUSR1, server.refresh_pairing)

    restart_requested = False
    try:
        if use_tui and log_handler is not None:
            restart_requested = await run_tui(server, stop, log_handler)
        else:
            await stop.wait()
    finally:
        log.info("shutting down")
        await server.stop()
        web_server.stop()
    return restart_requested


def main() -> None:
    if "--find-matugen" in sys.argv:
        files = find_matugen_files()
        if not files:
            print("No matugen files found.")
        else:
            for path in files:
                print(path)
        return

    use_tui = _use_tui()
    log_handler: RingLogHandler | None = None
    if use_tui:
        log_handler = RingLogHandler()
        logging.basicConfig(level=logging.INFO, handlers=[log_handler])
    else:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            stream=sys.stderr,
        )
    restart_requested = False
    try:
        restart_requested = asyncio.run(_run(use_tui, log_handler))
    except KeyboardInterrupt:
        pass
    if restart_requested:
        os.execv(sys.executable, [sys.executable, "-m", "feltdeck", *sys.argv[1:]])


if __name__ == "__main__":
    main()
