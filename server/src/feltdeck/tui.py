"""Interactive curses Terminal UI for the Feltdeck server."""

from __future__ import annotations

import asyncio
import curses
import logging
import os
import time
from collections import deque
from typing import TYPE_CHECKING

import qrcode

from .pairing import local_ipv4_addresses, preferred_ipv4

if TYPE_CHECKING:
    from .ws_server import FeltdeckServer


class RingLogHandler(logging.Handler):
    """In-memory ring buffer log handler so logging never corrupts curses."""

    def __init__(self, maxlen: int = 200) -> None:
        super().__init__()
        self.records: deque[str] = deque(maxlen=maxlen)
        self.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-5s %(message)s", datefmt="%H:%M:%S")
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        self.records.append(msg)


def _safe_addnstr(win: curses.window, y: int, x: int, text: str, max_w: int, attr: int = 0) -> None:
    if max_w <= 0 or y < 0:
        return
    try:
        win.addnstr(y, x, text, max_w, attr)
    except curses.error:
        pass


def _qr_halfblock_lines(data: str) -> list[str]:
    """Render a compact UTF-8 half-block QR code."""
    qr = qrcode.QRCode(border=1)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    lines: list[str] = []
    rows = len(matrix)
    for r in range(0, rows, 2):
        top = matrix[r]
        bot = matrix[r + 1] if r + 1 < rows else [False] * len(top)
        chars: list[str] = []
        for t, b in zip(top, bot):
            if t and b:
                chars.append(" ")
            elif t and not b:
                chars.append("▄")
            elif not t and b:
                chars.append("▀")
            else:
                chars.append("█")
        lines.append("".join(chars))
    return lines


class FeltdeckTUI:
    def __init__(
        self,
        server: FeltdeckServer,
        stop_event: asyncio.Event,
        log_handler: RingLogHandler,
    ) -> None:
        self.server = server
        self.stop_event = stop_event
        self.log_handler = log_handler
        self.tab = 0  # 0: Pair & QR, 1: Devices, 2: Logs
        self.selected_device = 0
        self.log_scroll = 0
        self.restart_requested = False
        self._qr_cache_key = ""
        self._qr_lines: list[str] = []

    def _qr_for_url(self, url: str) -> list[str]:
        if url != self._qr_cache_key:
            self._qr_cache_key = url
            self._qr_lines = _qr_halfblock_lines(url)
        return self._qr_lines

    def _init_colors(self) -> None:
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        curses.init_pair(1, curses.COLOR_CYAN, bg)
        curses.init_pair(2, curses.COLOR_GREEN, bg)
        curses.init_pair(3, curses.COLOR_YELLOW, bg)
        curses.init_pair(4, curses.COLOR_RED, bg)
        curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_CYAN)

    def _draw(self, stdscr: curses.window) -> None:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        if h < 8 or w < 30:
            _safe_addnstr(stdscr, 0, 0, "Feltdeck TUI (resize terminal)", max(1, w - 1))
            stdscr.refresh()
            return

        c_cyan = curses.color_pair(1) | curses.A_BOLD
        c_green = curses.color_pair(2) | curses.A_BOLD
        c_yellow = curses.color_pair(3) | curses.A_BOLD
        c_red = curses.color_pair(4) | curses.A_BOLD
        c_bar = curses.color_pair(5) | curses.A_BOLD

        hosts = local_ipv4_addresses()
        primary = preferred_ipv4(hosts)
        cfg = self.server.config
        authed_count = sum(1 for c in self.server._clients if c.authenticated)

        # Header
        header = (
            f" FELTDECK  |  WS {cfg.scheme}://{primary}:{self.server.port}"
            f"  |  Web http://{primary}:{cfg.web_port}"
            f"  |  Clients: {authed_count}  |  Actions: {len(cfg.actions)}"
        )
        _safe_addnstr(stdscr, 0, 0, header.ljust(w), w, c_bar)

        # Tabs row
        tabs = [("1: Pair & QR", 0), ("2: Devices", 1), ("3: Logs", 2)]
        x = 1
        for title, idx in tabs:
            label = f" [{title}] " if idx == self.tab else f"  {title}  "
            attr = c_cyan | curses.A_REVERSE if idx == self.tab else curses.A_DIM
            _safe_addnstr(stdscr, 1, x, label, max(0, w - x), attr)
            x += len(label) + 1

        _safe_addnstr(stdscr, 2, 0, "─" * w, w, curses.A_DIM)

        body_top = 3
        body_bottom = h - 4  # reserve 2 log lines + 1 keybind bar

        if self.tab == 0:
            self._draw_pair_tab(stdscr, body_top, body_bottom, w, primary, hosts, c_cyan, c_green, c_yellow, c_red)
        elif self.tab == 1:
            self._draw_devices_tab(stdscr, body_top, body_bottom, w, c_cyan, c_green, c_red)
        else:
            self._draw_logs_tab(stdscr, body_top, body_bottom, w, c_yellow, c_red)

        # Bottom 2-line recent output strip
        recent = list(self.log_handler.records)[-2:]
        for idx in range(2):
            line = recent[idx] if idx < len(recent) else ("Server ready." if idx == 0 and not recent else "")
            _safe_addnstr(stdscr, h - 3 + idx, 0, f" {line}" if line else "", w, curses.A_DIM)

        # Footer keybinds
        footer = " [1-3/Tab] Switch  [s] Output  [Esc] Main  [n] New Code  [r] Restart  [x] Revoke  [q] Quit"
        _safe_addnstr(stdscr, h - 1, 0, footer.ljust(w), w, c_bar)
        stdscr.refresh()

    def _draw_pair_tab(
        self,
        stdscr: curses.window,
        top: int,
        bottom: int,
        w: int,
        primary: str,
        hosts: list[str],
        c_cyan: int,
        c_green: int,
        c_yellow: int,
        c_red: int,
    ) -> None:
        pm = self.server.pairing
        cfg = self.server.config
        remaining = max(0, int(pm.expires_at - time.monotonic())) if pm.code else 0
        if pm.code and remaining > 0:
            mins, secs = divmod(remaining, 60)
            code_line = f"Pairing Code:  {pm.code}   (expires in {mins}m {secs:02d}s)"
            code_attr = c_yellow
        else:
            code_line = "Pairing Code:  <none / expired> — press [r] for a new code"
            code_attr = c_red

        web_url = pm.web_url(primary, cfg.web_port, self.server.port) if pm.code else f"http://{primary}:{cfg.web_port}/?ws={self.server.port}"
        qr_lines = self._qr_for_url(web_url)
        qr_w = max((len(line) for line in qr_lines), default=0)

        # Show QR on right if terminal is wide enough, else below text
        side_by_side = w >= qr_w + 46 and (bottom - top) >= len(qr_lines)
        text_w = (w - qr_w - 4) if side_by_side else (w - 2)

        y = top
        _safe_addnstr(stdscr, y, 2, code_line, text_w, code_attr)
        y += 2
        if y < bottom:
            _safe_addnstr(stdscr, y, 2, "Web UI URL:", text_w, c_cyan)
            y += 1
        if y < bottom:
            _safe_addnstr(stdscr, y, 4, web_url, text_w - 2, c_green)
            y += 1
        for host in hosts:
            if host != primary and y < bottom:
                alt = pm.web_url(host, cfg.web_port, self.server.port) if pm.code else f"http://{host}:{cfg.web_port}/?ws={self.server.port}"
                _safe_addnstr(stdscr, y, 4, alt, text_w - 2)
                y += 1
        y += 1
        if y < bottom:
            _safe_addnstr(stdscr, y, 2, f"Layout v{self.server.version}  |  Pages: {', '.join(p.name for p in self.server.pages)}", text_w)
            y += 1
        if y < bottom:
            _safe_addnstr(stdscr, y, 2, f"Config: {cfg.config_path}", text_w, curses.A_DIM)

        if side_by_side:
            qx = w - qr_w - 2
            for idx, line in enumerate(qr_lines):
                if top + idx < bottom:
                    _safe_addnstr(stdscr, top + idx, qx, line, qr_w + 1)

    def _draw_devices_tab(
        self,
        stdscr: curses.window,
        top: int,
        bottom: int,
        w: int,
        c_cyan: int,
        c_green: int,
        c_red: int,
    ) -> None:
        if self.server.store is None:
            _safe_addnstr(stdscr, top, 2, "Store not initialized.", w - 4)
            return
        devices = self.server.store.devices()
        online_ids = {c.device_id for c in self.server._clients if c.authenticated and c.device_id}

        if not devices:
            _safe_addnstr(stdscr, top, 2, "No paired devices yet. Scan the QR code on tab [1] to pair.", w - 4)
            return

        self.selected_device = max(0, min(len(devices) - 1, self.selected_device))
        _safe_addnstr(stdscr, top, 2, "Paired Devices (↑/↓ select, [x] revoke):", w - 4, c_cyan)
        y = top + 2
        for idx, dev in enumerate(devices):
            if y >= bottom:
                break
            if dev.revoked:
                status = "REVOKED"
                attr = c_red
            elif dev.id in online_ids:
                status = "ONLINE "
                attr = c_green
            else:
                status = "paired "
                attr = curses.A_NORMAL

            prefix = "▶ " if idx == self.selected_device else "  "
            line = f"{prefix}[{status}] {dev.name:<16} {dev.id}   last seen: {dev.last_seen or 'never'}"
            if idx == self.selected_device:
                attr |= curses.A_REVERSE
            _safe_addnstr(stdscr, y, 2, line, w - 4, attr)
            y += 1

    def _draw_logs_tab(
        self,
        stdscr: curses.window,
        top: int,
        bottom: int,
        w: int,
        c_yellow: int,
        c_red: int,
    ) -> None:
        lines = list(self.log_handler.records)
        capacity = max(1, bottom - top)
        max_scroll = max(0, len(lines) - capacity)
        self.log_scroll = max(0, min(max_scroll, self.log_scroll))
        start = max(0, len(lines) - capacity - self.log_scroll)
        visible = lines[start : start + capacity]
        for idx, line in enumerate(visible):
            attr = curses.A_NORMAL
            if "ERROR" in line or "CRITICAL" in line:
                attr = c_red
            elif "WARN" in line:
                attr = c_yellow
            _safe_addnstr(stdscr, top + idx, 1, line, w - 2, attr)

    async def _handle_key(self, key: int) -> None:
        if key in (ord("q"), ord("Q")):
            self.stop_event.set()
        elif key == ord("1"):
            self.tab = 0
        elif key == ord("2"):
            self.tab = 1
        elif key == ord("3") or key in (ord("s"), ord("S")):
            self.tab = 2
            self.log_scroll = 0
        elif key == 27:  # Esc -> back to main TUI
            self.tab = 0
        elif key == 9:  # Tab
            self.tab = (self.tab + 1) % 3
        elif key in (ord("n"), ord("N")):
            self.server.pairing.generate()
            logging.getLogger(__name__).info("generated new pairing code: %s", self.server.pairing.code)
        elif key in (ord("r"), ord("R")):
            self.restart_requested = True
            self.stop_event.set()
        elif key in (curses.KEY_UP, ord("k")):
            if self.tab == 1:
                self.selected_device = max(0, self.selected_device - 1)
            elif self.tab == 2:
                self.log_scroll += 1
        elif key in (curses.KEY_DOWN, ord("j")):
            if self.tab == 1:
                self.selected_device += 1
            elif self.tab == 2:
                self.log_scroll = max(0, self.log_scroll - 1)
        elif key in (ord("x"), ord("X"), curses.KEY_DC) and self.tab == 1:
            if self.server.store is not None:
                devices = self.server.store.devices()
                if 0 <= self.selected_device < len(devices):
                    dev = devices[self.selected_device]
                    if not dev.revoked:
                        await self.server.revoke_device(dev.id)
                        logging.getLogger(__name__).info("revoked device %s (%s)", dev.name, dev.id)


async def run_tui(
    server: FeltdeckServer,
    stop_event: asyncio.Event,
    log_handler: RingLogHandler,
) -> bool:
    """Run the curses TUI loop on the asyncio event loop until stop_event is set."""
    os.environ.setdefault("ESCDELAY", "25")
    stdscr = curses.initscr()
    tui = FeltdeckTUI(server, stop_event, log_handler)
    try:
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(25)
        curses.noecho()
        curses.cbreak()
        curses.curs_set(0)
        stdscr.keypad(True)
        stdscr.nodelay(True)
        tui._init_colors()

        while not stop_event.is_set():
            tui._draw(stdscr)
            while True:
                key = stdscr.getch()
                if key == -1:
                    break
                await tui._handle_key(key)
            if stop_event.is_set():
                break
            await asyncio.sleep(0.1)
    finally:
        try:
            stdscr.keypad(False)
        except Exception:
            pass
        try:
            curses.nocbreak()
            curses.echo()
            curses.endwin()
        except Exception:
            pass
    return tui.restart_requested
