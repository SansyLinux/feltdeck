"""Minimal static web client hosting with the Python standard library."""

from __future__ import annotations

import functools
import json
import logging
import mimetypes
import os
import threading
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .desktop_apps import find_desktop_icon

log = logging.getLogger(__name__)

MATUGEN_COLORS_PATH = Path.home() / ".local" / "state" / "serpantinum" / "qs_matugen_colors.json"
_SKIP_SEARCH_DIRS = {"yay", "pip", "uv", "node_modules", ".git", "__pycache__"}
_MATUGEN_EXTS = {".json", ".css"}


def find_matugen_files(roots: list[Path] | None = None, max_depth: int = 4) -> list[Path]:
    """Find files with 'matugen' in the filename under XDG config/state/cache dirs."""
    if roots is None:
        home = Path.home()
        roots = [home / ".local" / "state", home / ".config", home / ".cache"]
    matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        root_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            cur = Path(dirpath)
            dirnames[:] = [d for d in dirnames if d not in _SKIP_SEARCH_DIRS]
            if len(cur.parts) - root_depth >= max_depth:
                dirnames[:] = []
            for fname in filenames:
                if "matugen" in fname.lower() and Path(fname).suffix.lower() in _MATUGEN_EXTS:
                    matches.append(cur / fname)
    matches.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return matches


def _contrast_on(hex_color: str, dark: str = "#0c0f0a", light: str = "#f2f4ee") -> str:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return light
    try:
        r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    except ValueError:
        return light
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return dark if lum > 0.45 else light


def _extract_hex_colors(raw: object) -> dict[str, str]:
    """Normalize Serpantinum or standard matugen JSON into a flat {role: #hex} dict."""
    if not isinstance(raw, dict):
        return {}
    # Standard `matugen --json hex` shape: {"colors": {"dark": {"primary": {"default": "#..."}}}}
    colors_block = raw.get("colors")
    if isinstance(colors_block, dict):
        mode_block = colors_block.get("dark") or colors_block.get("default") or colors_block
        if isinstance(mode_block, dict):
            flat: dict[str, str] = {}
            for k, v in mode_block.items():
                if isinstance(v, dict):
                    val = v.get("default") or v.get("hex") or v.get("color")
                    if isinstance(val, str) and val.startswith("#"):
                        flat[k] = val
                elif isinstance(v, str) and v.startswith("#"):
                    flat[k] = v
            if flat:
                return flat
    return {k: v for k, v in raw.items() if isinstance(v, str) and v.startswith("#") and len(v) in (4, 7)}


def load_matugen_palette(path: Path | None = None) -> dict[str, str]:
    """Map a discovered Matugen JSON file to Material 3 CSS role keys."""
    candidates: list[Path] = []
    if path is not None:
        candidates.append(path)
    else:
        if MATUGEN_COLORS_PATH.is_file():
            candidates.append(MATUGEN_COLORS_PATH)
        for found in find_matugen_files():
            if found.suffix.lower() == ".json" and found not in candidates:
                candidates.append(found)

    flat: dict[str, str] = {}
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            raw = json.loads(candidate.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        flat = _extract_hex_colors(raw)
        if flat:
            break
    if not flat:
        return {}

    def pick(*keys: str, fallback: str = "") -> str:
        for key in keys:
            val = flat.get(key)
            if isinstance(val, str) and val.startswith("#") and len(val) in (4, 7):
                return val
        return fallback

    surface = pick("surface", "crust", "base", fallback="#11140f")
    base = pick("surface_dim", "base", "crust", fallback="#0c0f0a")
    mantle = pick("surface_container_low", "mantle", "surface0", fallback="#191d17")
    surface0 = pick("surface_container", "surface0", "mantle", fallback="#1d211b")
    surface1 = pick("surface_container_high", "surface1", "surface0", fallback="#272b25")
    surface2 = pick("surface_container_highest", "surface2", "surface1", fallback="#32362f")
    on_surface = pick("on_surface", "text", "overlay0", fallback="#e1e4da")
    on_surface_var = pick("on_surface_variant", "subtext0", "text", fallback="#c3c8bc")
    outline = pick("outline", "subtext1", "subtext0", fallback="#8d9387")

    primary = pick("primary", "blue", "mauve", fallback="#a7d394")
    primary_cont = pick("primary_container", "sapphire", "surface2", fallback="#2a4f1f")
    secondary = pick("secondary", "green", "teal", fallback="#bccbb1")
    secondary_cont = pick("secondary_container", "yellow", "surface1", fallback="#3d4b36")
    tertiary = pick("tertiary", "peach", "pink", fallback="#a0cfd1")
    tertiary_cont = pick("tertiary_container", "pink", "surface2", fallback="#1e4e50")
    error = pick("error", "red", fallback="#ffb4ab")
    error_cont = pick("error_container", "maroon", fallback="#93000a")

    return {
        "primary": primary,
        "on-primary": _contrast_on(primary, base, on_surface),
        "primary-container": primary_cont,
        "on-primary-container": _contrast_on(primary_cont, base, on_surface),
        "secondary": secondary,
        "on-secondary": _contrast_on(secondary, base, on_surface),
        "secondary-container": secondary_cont,
        "on-secondary-container": _contrast_on(secondary_cont, base, on_surface),
        "tertiary": tertiary,
        "on-tertiary": _contrast_on(tertiary, base, on_surface),
        "tertiary-container": tertiary_cont,
        "on-tertiary-container": _contrast_on(tertiary_cont, base, on_surface),
        "surface": surface,
        "surface-dim": base,
        "surface-container-lowest": base,
        "surface-container-low": mantle,
        "surface-container": surface0,
        "surface-container-high": surface1,
        "surface-container-highest": surface2,
        "on-surface": on_surface,
        "on-surface-variant": on_surface_var,
        "outline": outline,
        "outline-variant": surface2,
        "error": error,
        "on-error": _contrast_on(error, base, on_surface),
        "error-container": error_cont,
        "on-error-container": _contrast_on(error_cont, base, on_surface),
        "inverse-surface": on_surface,
        "inverse-on-surface": mantle,
    }


class WebRequestHandler(SimpleHTTPRequestHandler):
    """Serve only GET requests for files inside the configured web directory."""

    server_version = "FeltdeckWeb/0.1"

    def __init__(self, *args, directory: str | Path, **kwargs) -> None:
        super().__init__(*args, directory=str(directory), **kwargs)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path == "/matugen.json":
            body = json.dumps(load_matugen_palette()).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/desktop-icon":
            params = parse_qs(parsed.query)
            icon_name = params.get("name", [""])[0]
            icon_path = find_desktop_icon(icon_name)
            if icon_path is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            try:
                body = icon_path.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(icon_path))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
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

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib naming
        log.info("web %s - %s", self.address_string(), format % args)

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
