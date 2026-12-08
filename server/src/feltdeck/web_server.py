"""Minimal static web client hosting with the Python standard library."""

from __future__ import annotations

import functools
import logging
import threading
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

log = logging.getLogger(__name__)


class WebRequestHandler(SimpleHTTPRequestHandler):
    """Serve only GET requests for files inside the configured web directory."""

    server_version = "FeltdeckWeb/0.1"

    def __init__(self, *args, directory: str | Path, **kwargs) -> None:
        super().__init__(*args, directory=str(directory), **kwargs)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        path = unquote(urlsplit(self.path).path)
        if path == "/":
            path = "/index.html"
        if path.endswith("/") or "\x00" in path or "\\" in path:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if ".." in path.split("/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        root = Path(self.directory).resolve()
        try:
            target = Path(self.translate_path(path)).resolve()
        except (OSError, ValueError):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not target.is_relative_to(root) or target.is_dir():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        self.path = path
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib naming
        self._method_not_allowed()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD

    def _method_not_allowed(self) -> None:
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Only GET is supported")

    def list_directory(self, path: str):  # type: ignore[override]
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class WebServer:
    """A daemon-thread HTTP server for the static web client."""

    def __init__(self, host: str, port: int, web_dir: Path | str) -> None:
        self.host = host
        self._requested_port = port
        self.web_dir = Path(web_dir)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._httpd is None:
            return self._requested_port
        return int(self._httpd.server_address[1])

    @property
    def port(self) -> int:
        return self.bound_port

    def start(self) -> None:
        if self._httpd is not None:
            return
        if not self.web_dir.is_dir():
            log.warning("web directory does not exist: %s", self.web_dir)
        handler = functools.partial(WebRequestHandler, directory=str(self.web_dir))
        self._httpd = ThreadingHTTPServer((self.host, self._requested_port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="feltdeck-web",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
