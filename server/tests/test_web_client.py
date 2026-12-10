"""Static constraint, HTTP serving, Node test suite, and real-browser WebKit2 viewport tests."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from feltdeck.config import load_config
from feltdeck.web_server import WebServer
from feltdeck.ws_server import FeltdeckServer

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
NODE_TEST_FILE = REPO_ROOT / "server" / "tests" / "web_client.test.mjs"

TARGET_VIEWPORTS = [
    ("Pixel 9 Portrait", 412, 915),
    ("Pixel 9 Landscape", 915, 412),
    ("iPad Pro 11 Portrait", 834, 1194),
    ("iPad Pro 11 Landscape", 1194, 834),
]

ALLOWED_EXTERNAL_URLS = {"http://www.w3.org/2000/svg"}


class _DomNode:
    def __init__(self, tag: str, attrs: dict[str, str | None]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_DomNode] = []
        self.text_parts: list[str] = []

    @property
    def id(self) -> str:
        return self.attrs.get("id") or ""

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    @property
    def text(self) -> str:
        return "".join(self.text_parts).strip()

    def descendants(self) -> list[_DomNode]:
        out: list[_DomNode] = []
        for child in self.children:
            out.append(child)
            out.extend(child.descendants())
        return out

    def find_by_id(self, target_id: str) -> _DomNode | None:
        if self.id == target_id:
            return self
        for child in self.children:
            found = child.find_by_id(target_id)
            if found is not None:
                return found
        return None


class _TreeBuilder(HTMLParser):
    VOID_TAGS = {"meta", "link", "input", "br", "hr", "img"}

    def __init__(self) -> None:
        super().__init__()
        self.root = _DomNode("root", {})
        self.stack: list[_DomNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _DomNode(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _DomNode(tag, dict(attrs))
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        self.stack[-1].text_parts.append(data)


def _iter_web_files() -> list[Path]:
    exts = {".html", ".css", ".js", ".webmanifest"}
    return sorted(
        p for p in WEB_DIR.rglob("*") if p.is_file() and p.suffix in exts
    )


def test_web_no_unsafe_dom_apis() -> None:
    forbidden = re.compile(
        r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b"
    )
    for path in _iter_web_files():
        text = path.read_text(encoding="utf-8")
        match = forbidden.search(text)
        assert match is None, f"Forbidden DOM API {match.group(0)!r} found in {path}"


def test_web_no_external_urls() -> None:
    http_url_re = re.compile(r"https?://[^\s\"'<>)]+")
    proto_rel_re = re.compile(r"""(?:src|href|url)\s*[=(]\s*["']?//""")

    for path in _iter_web_files():
        text = path.read_text(encoding="utf-8")
        for match in http_url_re.finditer(text):
            url = match.group(0).rstrip(".,;:")
            assert url in ALLOWED_EXTERNAL_URLS, (
                f"External URL {url!r} disallowed in {path}"
            )
        rel_match = proto_rel_re.search(text)
        assert rel_match is None, (
            f"Protocol-relative URL {rel_match.group(0)!r} disallowed in {path}"
        )


def test_web_no_node_build_artifacts() -> None:
    assert not (WEB_DIR / "package.json").exists()
    assert not (WEB_DIR / "package-lock.json").exists()
    assert not (WEB_DIR / "node_modules").exists()


def test_index_html_settings_structure() -> None:
    parser = _TreeBuilder()
    parser.feed((WEB_DIR / "index.html").read_text(encoding="utf-8"))
    root = parser.root

    topbar = next(
        (n for n in root.descendants() if n.tag == "header" and "topbar" in n.classes),
        None,
    )
    assert topbar is not None, ".topbar header missing in web/index.html"

    settings_btn = topbar.find_by_id("settings-button")
    assert settings_btn is not None, "#settings-button must live inside .topbar"
    assert settings_btn.attrs.get("aria-haspopup") == "dialog"
    assert settings_btn.attrs.get("aria-controls") == "settings-dialog"
    assert settings_btn.attrs.get("aria-expanded") == "false"

    dialog = root.find_by_id("settings-dialog")
    assert dialog is not None and dialog.tag == "dialog"
    panel = next((n for n in dialog.descendants() if "dialog-panel" in n.classes), None)
    assert panel is not None, "#settings-dialog must wrap content in .dialog-panel"

    close_btn = panel.find_by_id("settings-close")
    assert close_btn is not None

    toggle = panel.find_by_id("setting-no-cooldown")
    assert toggle is not None
    assert toggle.attrs.get("role") == "switch"
    assert toggle.attrs.get("aria-checked") == "false"

    state_label = panel.find_by_id("setting-no-cooldown-state")
    assert state_label is not None
    assert state_label.text == "Off"


def test_theme_css_responsive_rules() -> None:
    css = (WEB_DIR / "theme.css").read_text(encoding="utf-8")

    # .grid must use minmax(0, 1fr) so tracks cannot force horizontal overflow
    grid_blocks = re.findall(r"\.grid\s*\{([^}]*)\}", css, flags=re.DOTALL)
    assert any("minmax(0, 1fr)" in blk for blk in grid_blocks), (
        ".grid must use minmax(0, 1fr)"
    )

    # .tile must allow shrinking inside CSS grid tracks
    tile_blocks = re.findall(r"\.tile[^{]*\{([^}]*)\}", css, flags=re.DOTALL)
    assert any("min-width: 0" in blk for blk in tile_blocks), (
        ".tile must set min-width: 0"
    )

    # .icon-button .icon must bound header SVG sizes
    icon_btn_blocks = re.findall(
        r"\.icon-button\s+\.icon\s*\{([^}]*)\}", css, flags=re.DOTALL
    )
    assert icon_btn_blocks, ".icon-button .icon rule must exist in theme.css"
    assert any("width:" in blk and "height:" in blk for blk in icon_btn_blocks)

    # Document root must not block vertical scrolling with overflow: hidden
    root_blocks = re.findall(
        r"(?:html\s*,\s*body|body)\s*\{([^}]*)\}", css, flags=re.DOTALL
    )
    for blk in root_blocks:
        assert "overflow: hidden" not in blk, (
            "html/body must not set overflow: hidden blocking vertical scroll"
        )


def test_webserver_serves_client_modules() -> None:
    server = WebServer("127.0.0.1", 0, WEB_DIR)
    server.start()
    try:
        for path in (
            "/",
            "/index.html",
            "/theme.css",
            "/js/grid.js",
            "/js/settings.js",
            "/js/state.js",
            "/js/icons.js",
            "/js/editor.js",
            "/js/app.js",
        ):
            with urllib.request.urlopen(
                f"http://127.0.0.1:{server.bound_port}{path}", timeout=5
            ) as resp:
                assert resp.status == 200, path
                assert resp.headers["Cache-Control"] == "no-store", path
                assert len(resp.read()) > 0, path
    finally:
        server.stop()


def test_node_web_client_suite() -> None:
    proc = subprocess.run(
        ["node", "--test", str(NODE_TEST_FILE)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"node --test failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def _find_free_broadway_display() -> int:
    for display_num in range(15, 60):
        port = 8080 + display_num
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return display_num
    raise RuntimeError("No free broadwayd display slot found")


def test_webkit2_real_viewports_and_settings_flow() -> None:
    """Render the live web/ client in WebKit2 across all target viewports and test settings + cooldown."""
    display_num = _find_free_broadway_display()
    broadway = subprocess.Popen(
        ["broadwayd", f":{display_num}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    web_server = WebServer("127.0.0.1", 0, WEB_DIR)
    web_server.start()

    webkit_driver = r"""
import json
import sys
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2

Gdk.Screen.get_default().set_resolution(96.0)
Gtk.Settings.get_default().set_property("gtk-xft-dpi", 96 * 1024)

base_url = sys.argv[1]
viewports = json.loads(sys.argv[2])

USER_SCRIPT = r'''
(() => {
  window.__sentMessages = [];

  const params = new URLSearchParams(window.location.search);
  const scenario = params.get("scenario") || "seed7";

  const seedComponents = [
    { id: "clock", kind: "widget", widget: "clock", label: "Clock", size: { w: 2, h: 1 } },
    { id: "act-1", kind: "button", label: "Terminal", icon: "material:terminal", size: { w: 1, h: 1 }, action: "kitty" },
    { id: "act-2", kind: "button", label: "Browser", icon: "material:web", size: { w: 1, h: 1 }, action: "browser" },
    { id: "act-3", kind: "button", label: "Chat", icon: "material:chat", size: { w: 1, h: 1 }, action: "chat" },
    { id: "act-4", kind: "button", label: "Code", icon: "material:code", size: { w: 1, h: 1 }, action: "code" },
    { id: "act-5", kind: "button", label: "Files", icon: "material:folder", size: { w: 1, h: 1 }, action: "files" },
    { id: "act-6", kind: "button", label: "Music", icon: "material:music_note", size: { w: 1, h: 1 }, action: "music" },
  ];

  const manyComponents = Array.from({ length: 96 }, (_, i) => ({
    id: `many-${i + 1}`,
    kind: "button",
    label: `Launch Item ${i + 1}`,
    icon: "material:apps",
    size: { w: 1, h: 1 },
    action: `act-${i + 1}`,
  }));

  const components = scenario === "many96" ? manyComponents : seedComponents;

  class FakeWebSocket {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSING = 2;
    static CLOSED = 3;
    constructor(url) {
      this.url = url;
      this.readyState = FakeWebSocket.OPEN;
      this._listeners = new Map();
      setTimeout(() => this._emit("open", {}), 0);
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    _emit(type, ev) {
      for (const fn of this._listeners.get(type) || []) fn(ev);
    }
    send(raw) {
      const msg = JSON.parse(raw);
      window.__sentMessages.push(msg);
      if (msg.type === "pair") {
        setTimeout(() => {
          this._emit("message", { data: JSON.stringify({ v: 1, id: msg.id, type: "paired", payload: { token: "webkit-e2e-token" } }) });
        }, 0);
      } else if (msg.type === "hello") {
        setTimeout(() => {
          this._emit("message", { data: JSON.stringify({ v: 1, id: msg.id, type: "welcome", payload: { ok: true } }) });
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: null,
              type: "state.snapshot",
              payload: {
                version: 1,
                widgets: ["clock"],
                actions: components.filter(c => c.action).map(c => ({ id: c.action, label: c.label, icon: c.icon })),
                pages: [{ id: "home", name: "Home", components }],
              },
            }),
          });
        }, 0);
      } else if (msg.type === "widget.subscribe") {
        setTimeout(() => {
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: null,
              type: "widget.state",
              payload: { widget: "clock", state: { view: "text", label: "Clock", value: "12:34" } },
            }),
          });
        }, 0);
      } else if (msg.type === "action.run") {
        setTimeout(() => {
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: msg.id,
              type: "action.result",
              payload: { action: msg.payload.action, ok: true, error: null },
            }),
          });
        }, 0);
      }
    }
    close() {
      this.readyState = FakeWebSocket.CLOSED;
    }
  }
  window.WebSocket = FakeWebSocket;
})();
'''

def run_check(url, width, height, js_expr):
    ucm = WebKit2.UserContentManager()
    ucm.add_script(
        WebKit2.UserScript(
            USER_SCRIPT,
            WebKit2.UserContentInjectedFrames.ALL_FRAMES,
            WebKit2.UserScriptInjectionTime.START,
            [],
            [],
        )
    )
    win = Gtk.Window()
    win.set_default_size(width, height)
    win.resize(width, height)
    view = WebKit2.WebView.new_with_user_content_manager(ucm)
    view.set_size_request(width, height)
    win.add(view)
    win.show_all()

    out = {}
    loop = GLib.MainLoop()

    def on_js(v, res):
        val = v.evaluate_javascript_finish(res)
        out["result"] = json.loads(val.to_string())
        loop.quit()

    def poll_ready():
        view.evaluate_javascript(
            "Boolean(document.querySelectorAll('#grid .tile').length > 0 && !document.getElementById('app').hidden)",
            -1, None, None, None,
            lambda v, r: (
                GLib.timeout_add(80, lambda: (view.evaluate_javascript(js_expr, -1, None, None, None, on_js), False)[1])
                if v.evaluate_javascript_finish(r).to_boolean()
                else GLib.timeout_add(40, poll_ready)
            ),
        )
        return False

    def on_load(v, ev):
        if ev == WebKit2.LoadEvent.FINISHED:
            GLib.timeout_add(60, poll_ready)

    view.connect("load-changed", on_load)
    view.load_uri(url)
    GLib.timeout_add_seconds(10, loop.quit)
    loop.run()
    win.destroy()
    return out.get("result")

MEASURE_LAYOUT_JS = r'''
JSON.stringify((() => {
  const docEl = document.documentElement;
  const grid = document.getElementById("grid");
  const tiles = [...grid.querySelectorAll(".tile")];
  const tileRects = tiles.map(t => {
    const r = t.getBoundingClientRect();
    const label = t.querySelector(".tile-label");
    const lr = label ? label.getBoundingClientRect() : null;
    return {
      id: t.dataset.componentId,
      spanW: Number(t.dataset.spanW || 1),
      left: r.left,
      right: r.right,
      top: r.top,
      bottom: r.bottom,
      width: r.width,
      height: r.height,
      labelClippedX: label ? label.scrollWidth > label.clientWidth + 1 : false,
      labelOutsideTile: lr ? (lr.left < r.left - 1 || lr.right > r.right + 1 || lr.top < r.top - 1 || lr.bottom > r.bottom + 1) : false,
    };
  });
  const btn = document.getElementById("settings-button");
  const btnRect = btn.getBoundingClientRect();
  const svgRect = btn.querySelector("svg")?.getBoundingClientRect();
  const gridRect = grid.getBoundingClientRect();
  const beforeScrollY = window.scrollY;
  window.scrollTo(0, 300);
  const afterScrollY = window.scrollY;
  window.scrollTo(0, 0);
  return {
    innerWidth: window.innerWidth,
    innerHeight: window.innerHeight,
    clientWidth: docEl.clientWidth,
    clientHeight: docEl.clientHeight,
    scrollWidth: docEl.scrollWidth,
    scrollHeight: docEl.scrollHeight,
    gridClientWidth: grid.clientWidth,
    gridLeft: gridRect.left,
    gridRight: gridRect.right,
    gridBottom: gridRect.bottom,
    cols: Number(grid.style.getPropertyValue("--grid-cols")),
    btnRect: { left: btnRect.left, right: btnRect.right, width: btnRect.width, height: btnRect.height },
    svgWidth: svgRect ? svgRect.width : 0,
    tileCount: tiles.length,
    tiles: tileRects,
    scrolledY: afterScrollY - beforeScrollY,
  };
})())
'''

SETTINGS_FLOW_JS = r'''
JSON.stringify((() => {
  const tile = document.querySelector("#grid .tile-button");
  const firePress = () => {
    tile.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1, pointerType: "touch", button: 0 }));
    tile.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerId: 1, pointerType: "touch", button: 0 }));
  };
  const actionCount = () => window.__sentMessages.filter(m => m.type === "action.run").length;

  firePress();
  firePress();
  const countAfterTwoOff = actionCount();

  const btn = document.getElementById("settings-button");
  const dlg = document.getElementById("settings-dialog");
  const toggle = document.getElementById("setting-no-cooldown");
  const state = document.getElementById("setting-no-cooldown-state");
  const closeBtn = document.getElementById("settings-close");

  btn.click();
  const openAfterBtn = dlg.open;
  const expandedOpen = btn.getAttribute("aria-expanded");
  const toggleRect = toggle.getBoundingClientRect();

  toggle.click();
  const checkedOn = toggle.getAttribute("aria-checked");
  const stateOn = state.textContent;

  closeBtn.click();
  const openAfterClose = dlg.open;
  const expandedClosed = btn.getAttribute("aria-expanded");

  const beforeOn = actionCount();
  firePress();
  firePress();
  firePress();
  const firedDuringOn = actionCount() - beforeOn;

  return {
    countAfterTwoOff,
    openAfterBtn,
    expandedOpen,
    toggleWidth: toggleRect.width,
    toggleHeight: toggleRect.height,
    checkedOn,
    stateOn,
    openAfterClose,
    expandedClosed,
    firedDuringOn,
  };
})())
'''

report = {"seed7": {}, "many96": {}, "settingsFlow": None}
for name, w, h in viewports:
    report["seed7"][name] = run_check(f"{base_url}/?code=ABCD2345&scenario=seed7", w, h, MEASURE_LAYOUT_JS)
    report["many96"][name] = run_check(f"{base_url}/?code=ABCD2345&scenario=many96", w, h, MEASURE_LAYOUT_JS)

report["settingsFlow"] = run_check(f"{base_url}/?code=ABCD2345&scenario=seed7", 412, 915, SETTINGS_FLOW_JS)
print(json.dumps(report))
"""

    try:
        # Wait until broadwayd socket is listening
        broadway_port = 8080 + display_num
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if broadway.poll() is not None:
                raise RuntimeError("broadwayd exited unexpectedly")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", broadway_port)) == 0:
                    break
            time.sleep(0.05)

        env = os.environ.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = f":{display_num}"

        proc = subprocess.run(
            [
                "/usr/bin/python3",
                "-c",
                webkit_driver,
                f"http://127.0.0.1:{web_server.bound_port}",
                json.dumps(TARGET_VIEWPORTS),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, (
            f"WebKit2 runner failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

        # Last stdout line is the JSON report
        json_line = proc.stdout.strip().splitlines()[-1]
        report = json.loads(json_line)

        # Verify default 7-tile layout across all 4 target viewports
        for name, w, h in TARGET_VIEWPORTS:
            m = report["seed7"][name]
            assert m is not None, f"Missing WebKit2 measurement for seed7 {name}"
            assert m["innerWidth"] == w and m["innerHeight"] == h
            assert m["scrollWidth"] <= m["clientWidth"], (
                f"seed7 {name}: horizontal overflow {m['scrollWidth']} > {m['clientWidth']}"
            )
            assert m["tileCount"] == 7
            assert m["btnRect"]["width"] >= 36 and m["btnRect"]["height"] >= 36
            assert m["btnRect"]["right"] <= w + 1
            assert 16 <= m["svgWidth"] <= 24, f"Unexpected settings icon width: {m['svgWidth']}"

            min_left = min(t["left"] for t in m["tiles"])
            max_right = max(t["right"] for t in m["tiles"])
            max_bottom = max(t["bottom"] for t in m["tiles"])
            span_width = max_right - min_left
            assert span_width >= m["gridClientWidth"] * 0.94, (
                f"seed7 {name}: tiles span {span_width} < 94% of gridClientWidth {m['gridClientWidth']}"
            )
            assert max_bottom >= h * 0.65, (
                f"seed7 {name}: tiles only reach {max_bottom}px out of {h}px height"
            )
            for t in m["tiles"]:
                assert t["width"] >= 82 and t["height"] >= 82, f"seed7 {name} cramped tile: {t}"
                assert t["left"] >= -1 and t["right"] <= w + 1, f"seed7 {name} offscreen tile: {t}"
                assert not t["labelClippedX"], f"seed7 {name} clipped label X: {t}"
                assert not t["labelOutsideTile"], f"seed7 {name} label outside tile: {t}"

        # Verify 96-tile layout scrolls vertically without horizontal overflow or clipped labels
        for name, w, h in TARGET_VIEWPORTS:
            m = report["many96"][name]
            assert m is not None, f"Missing WebKit2 measurement for many96 {name}"
            assert m["scrollWidth"] <= m["clientWidth"], (
                f"many96 {name}: horizontal overflow {m['scrollWidth']} > {m['clientWidth']}"
            )
            assert m["scrollHeight"] > m["clientHeight"], (
                f"many96 {name}: expected vertical scroll ({m['scrollHeight']} <= {m['clientHeight']})"
            )
            assert m["scrolledY"] > 0, f"many96 {name}: document failed to scroll vertically"
            assert m["tileCount"] == 96
            for t in m["tiles"]:
                assert t["width"] >= 82 and t["height"] >= 82, f"many96 {name} cramped tile: {t}"
                assert not t["labelClippedX"], f"many96 {name} clipped label X: {t}"
                assert not t["labelOutsideTile"], f"many96 {name} label outside tile: {t}"

        # Verify live WebKit2 settings UI + no-cooldown toggle -> action.run dispatch
        flow = report["settingsFlow"]
        assert flow is not None
        assert flow["countAfterTwoOff"] == 1
        assert flow["openAfterBtn"] is True
        assert flow["expandedOpen"] == "true"
        assert flow["toggleWidth"] >= 40 and flow["toggleHeight"] >= 24
        assert flow["checkedOn"] == "true"
        assert flow["stateOn"] == "On"
        assert flow["openAfterClose"] is False
        assert flow["expandedClosed"] == "false"
        assert flow["firedDuringOn"] == 3
    finally:
        web_server.stop()
        broadway.terminate()
        try:
            broadway.wait(timeout=3)
        except subprocess.TimeoutExpired:
            broadway.kill()


async def test_editor_real_server_webkit2_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real-server + WebKit2 E2E test for 4-side editor mode, live edits, WS patches, and reload persistence."""
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir()
    marker_file = tmp_path / "rebound-action-ran.txt"

    config_toml = f"""\
[server]
host = "127.0.0.1"
port = 0
scheme = "ws"

[actions.kitty]
label = "Kitty"
icon = "material:terminal"
argv = ["true"]

[actions.firefox]
label = "Firefox"
icon = "material:web"
argv = ["true"]

[actions.marker]
label = "Marker Test"
icon = "material:check"
argv = ["touch", "{marker_file}"]
"""
    (config_dir / "config.toml").write_text(config_toml, encoding="utf-8")
    monkeypatch.setenv("FELTDECK_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("FELTDECK_DATA_DIR", str(data_dir))

    config = load_config()
    config.port = 0
    ws_server = FeltdeckServer(config)
    await ws_server.start(announce=False)

    from feltdeck.models import Component, Page, Size

    ws_server.pages = [
        Page(
            id="home",
            name="Home",
            components=[
                Component(id="clock", kind="widget", widget="clock", label="Clock", size=Size(w=2, h=1)),
                Component(id="action-kitty", kind="button", label="Kitty", icon="material:terminal", size=Size(w=1, h=1), action="kitty"),
                Component(id="action-firefox", kind="button", label="Firefox", icon="material:web", size=Size(w=1, h=1), action="firefox"),
            ],
        ),
        Page(
            id="system",
            name="System",
            components=[
                Component(id="cpu", kind="widget", widget="cpu", label="CPU", size=Size(w=1, h=1)),
                Component(id="temp-graph", kind="widget", widget="temp_graph", label="Temp", size=Size(w=2, h=1)),
            ],
        ),
    ]
    ws_server.version = 2
    assert ws_server.store is not None
    ws_server.store.save_layout(ws_server.version, ws_server.pages)

    web_server = WebServer("127.0.0.1", 0, WEB_DIR)
    web_server.start()

    # Secondary Python WebSocket client observing live state.patch broadcasts
    observer_ws = await connect(f"ws://127.0.0.1:{ws_server.port}")
    patches_seen: list[dict] = []
    observer_stop = asyncio.Event()

    async def observer_loop() -> None:
        try:
            while not observer_stop.is_set():
                try:
                    raw = await asyncio.wait_for(observer_ws.recv(), timeout=0.2)
                except TimeoutError:
                    continue
                msg = json.loads(raw)
                if msg.get("type") == "state.patch":
                    patches_seen.append(msg["payload"])
        except Exception:
            pass

    ws_server.pairing.generate()
    await observer_ws.send(
        json.dumps(
            {
                "v": 1,
                "id": "obs-pair",
                "type": "pair",
                "payload": {"code": ws_server.pairing.code, "device_name": "observer"},
            }
        )
    )
    obs_paired = json.loads(await asyncio.wait_for(observer_ws.recv(), timeout=5.0))
    obs_token = obs_paired["payload"]["token"]
    await observer_ws.send(
        json.dumps(
            {
                "v": 1,
                "id": "obs-hello",
                "type": "hello",
                "payload": {"token": obs_token, "device_name": "observer"},
            }
        )
    )
    # Drain welcome + initial state.snapshot
    while True:
        init_msg = json.loads(await asyncio.wait_for(observer_ws.recv(), timeout=5.0))
        if init_msg.get("type") == "state.snapshot":
            break

    observer_task = asyncio.create_task(observer_loop())

    # Generate pairing code for the WebKit2 browser session
    ws_server.pairing.generate()
    browser_code = ws_server.pairing.code

    wk_home = tmp_path / "wk_home"
    for sub in ("data", "cache", "run"):
        (wk_home / sub).mkdir(parents=True, exist_ok=True)
    os.chmod(wk_home / "run", 0o700)

    wk_env = os.environ.copy()
    wk_env["HOME"] = str(wk_home)
    wk_env["XDG_DATA_HOME"] = str(wk_home / "data")
    wk_env["XDG_CACHE_HOME"] = str(wk_home / "cache")
    wk_env["XDG_RUNTIME_DIR"] = str(wk_home / "run")

    display_num = _find_free_broadway_display()
    broadway = subprocess.Popen(
        ["broadwayd", f":{display_num}"],
        env=wk_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    webkit_e2e_driver = r"""
import json
import sys
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2

Gdk.Screen.get_default().set_resolution(96.0)
Gtk.Settings.get_default().set_property("gtk-xft-dpi", 96 * 1024)

pair_url = sys.argv[1]
reload_url = sys.argv[2]

PHASE1_JS = r'''
(() => {
  window.__phase1Done = false;
  window.__phase1Error = null;
  window.__phase1Result = null;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const waitFor = async (fn, label, timeoutMs = 8000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const val = fn();
      if (val) return val;
      await sleep(25);
    }
    throw new Error("Timed out waiting for: " + label);
  };

  const waitSaved = async () => {
    await sleep(40);
    await waitFor(() => {
      const el = document.getElementById("editor-sync-status");
      return el && el.dataset.pending === "false" && el.textContent === "Saved";
    }, "editor Saved status");
    await sleep(40);
  };

  const rectObj = (el) => {
    const r = el.getBoundingClientRect();
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
  };

  (async () => {
    try {
      const app = document.getElementById("app");
      const editToggle = document.getElementById("edit-toggle");
      const editorExit = document.getElementById("editor-exit");
      const topPanel = document.getElementById("editor-top");
      const rightPanel = document.getElementById("editor-right");
      const bottomPanel = document.getElementById("editor-bottom");
      const leftPanel = document.getElementById("editor-left");
      const stage = document.getElementById("editor-stage");
      const frame = stage.querySelector(".preview-frame");

      const vw = window.innerWidth;
      const vh = window.innerHeight;

      // 1) 4-side edge-in editor enter/exit
      const normalEditing = app.classList.contains("is-editing");
      const normalTopVis = getComputedStyle(topPanel).visibility;
      const normalFrameW = frame.getBoundingClientRect().width;

      editToggle.click();
      await waitFor(() => {
        const ps = [topPanel, rightPanel, bottomPanel, leftPanel];
        return (
          app.classList.contains("is-editing") &&
          ps.every((p) => getComputedStyle(p).visibility === "visible" && parseFloat(getComputedStyle(p).opacity) >= 0.99) &&
          Math.abs(topPanel.getBoundingClientRect().top) <= 0.5 &&
          Math.abs(leftPanel.getBoundingClientRect().left) <= 0.5
        );
      }, "4-side editor panels enter transition");
      await sleep(80);

      const enterEditing = app.classList.contains("is-editing");
      const enterPressed = editToggle.getAttribute("aria-pressed");
      const panelStyles = [topPanel, rightPanel, bottomPanel, leftPanel].map((p) => {
        const cs = getComputedStyle(p);
        return { id: p.id, visibility: cs.visibility, opacity: parseFloat(cs.opacity), rect: rectObj(p) };
      });
      const stageRect = rectObj(stage);
      const frameRect = rectObj(frame);
      const firstTileRect = rectObj(document.querySelector("#grid .tile"));

      editorExit.click();
      await waitFor(() => (
        !app.classList.contains("is-editing") &&
        getComputedStyle(topPanel).visibility === "hidden" &&
        frame.getBoundingClientRect().width > stageRect.width + 80
      ), "editor exit transition");
      await sleep(60);

      const exitedEditing = app.classList.contains("is-editing");
      const exitedPressed = editToggle.getAttribute("aria-pressed");
      const exitedTopVis = getComputedStyle(topPanel).visibility;
      const exitedFrameW = frame.getBoundingClientRect().width;

      // Re-enter editor mode for live editing steps
      editToggle.click();
      await sleep(360);

      // 2) Drag/reorder action-kitty onto left side of clock (index 0)
      const clockTile = document.querySelector('#grid .tile[data-component-id="clock"]');
      const kittyTile = document.querySelector('#grid .tile[data-component-id="action-kitty"]');
      const kRect = kittyTile.getBoundingClientRect();
      const cRect = clockTile.getBoundingClientRect();
      const startX = kRect.left + kRect.width / 2;
      const startY = kRect.top + kRect.height / 2;
      const dropX = cRect.left + 12;
      const dropY = cRect.top + cRect.height / 2;

      kittyTile.dispatchEvent(new PointerEvent("pointerdown", {
        bubbles: true, pointerId: 11, pointerType: "mouse", button: 0, clientX: startX, clientY: startY,
      }));
      window.dispatchEvent(new PointerEvent("pointermove", {
        bubbles: true, pointerId: 11, clientX: dropX, clientY: dropY,
      }));
      const dragClassesDuringMove = {
        dragging: kittyTile.classList.contains("tile-dragging"),
        dropBefore: clockTile.classList.contains("tile-drop-before"),
        ghostCount: document.querySelectorAll(".editor-drag-ghost").length,
      };
      window.dispatchEvent(new PointerEvent("pointerup", {
        bubbles: true, pointerId: 11, clientX: dropX, clientY: dropY,
      }));
      await waitSaved();
      await waitFor(() => {
        const first = document.querySelector("#grid .tile");
        return first && first.dataset.componentId === "action-kitty";
      }, "action-kitty moved to index 0");
      const homeIdsAfterReorder = [...document.querySelectorAll("#grid .tile")].map((t) => t.dataset.componentId);

      // 3) Drag action-kitty onto bottom System page drop target (cross-page Home -> System)
      const movedSrc = document.querySelector('#grid .tile[data-component-id="action-kitty"]');
      const sysDrop = document.querySelector('#editor-page-drops .editor-page-drop[data-page-id="system"]');
      const msRect = movedSrc.getBoundingClientRect();
      const sdRect = sysDrop.getBoundingClientRect();
      movedSrc.dispatchEvent(new PointerEvent("pointerdown", {
        bubbles: true, pointerId: 12, pointerType: "mouse", button: 0,
        clientX: msRect.left + msRect.width / 2, clientY: msRect.top + msRect.height / 2,
      }));
      window.dispatchEvent(new PointerEvent("pointermove", {
        bubbles: true, pointerId: 12,
        clientX: sdRect.left + sdRect.width / 2, clientY: sdRect.top + sdRect.height / 2,
      }));
      const liveSysDrop = document.querySelector('#editor-page-drops .editor-page-drop[data-page-id="system"]');
      const pageDropHighlighted = Boolean(liveSysDrop && liveSysDrop.classList.contains("drop-target-active"));
      window.dispatchEvent(new PointerEvent("pointerup", {
        bubbles: true, pointerId: 12,
        clientX: sdRect.left + sdRect.width / 2, clientY: sdRect.top + sdRect.height / 2,
      }));
      await waitSaved();
      await waitFor(() => (
        document.getElementById("editor-page-label").textContent === "System" &&
        Boolean(document.querySelector('#grid .tile[data-component-id="action-kitty"]'))
      ), "switched to System with action-kitty");

      // 3b) Remove temp-graph on System page
      const tempGraphTile = document.querySelector('#grid .tile[data-component-id="temp-graph"]');
      tempGraphTile.click();
      await waitFor(() => !document.getElementById("inspector-body").hidden, "inspector visible for temp-graph");
      document.getElementById("inspector-remove").click();
      await waitSaved();
      await waitFor(() => !document.querySelector('#grid .tile[data-component-id="temp-graph"]'), "temp-graph removed");

      // 3c) Move cpu from System -> Home via inspector page pill
      const sysCpuTile = document.querySelector('#grid .tile[data-component-id="cpu"]');
      sysCpuTile.click();
      await waitFor(() => document.getElementById("inspector-title").textContent.includes("CPU"), "cpu selected");
      document.querySelector('#inspector-pages button[data-page-id="home"]').click();
      await waitSaved();
      await waitFor(() => (
        document.getElementById("editor-page-label").textContent === "Home" &&
        Boolean(document.querySelector('#grid .tile[data-component-id="cpu"]'))
      ), "switched to Home with cpu moved from System");

      // 4) Resize action-firefox from 1x1 -> 2x1
      const ffTileBefore = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
      const ffWidthBefore = ffTileBefore.getBoundingClientRect().width;
      ffTileBefore.click();
      await waitFor(() => document.getElementById("inspector-title").textContent === "Firefox", "firefox selected");
      document.querySelector('#inspector-presets button[data-w="2"][data-h="1"]').click();
      await waitSaved();
      const ffTileAfter = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
        return el && el.dataset.spanW === "2" ? el : null;
      }, "firefox resized to 2x1");
      await sleep(60);
      const ffWidthAfter = ffTileAfter.getBoundingClientRect().width;

      // 5) Add clock widget and kitty button from Left Palette
      const paletteWidgetCount = document.querySelectorAll("#editor-palette-widgets .palette-item").length;
      const paletteActionCount = document.querySelectorAll("#editor-palette-actions .palette-item").length;

      document.querySelector('#editor-palette-widgets button[data-widget-id="clock"]').click();
      await waitSaved();
      const addedClock = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="clock-1"]');
        const val = el?.querySelector(".widget-value")?.textContent || "";
        return /^\d{2}:\d{2}$/.test(val) ? { el, val } : null;
      }, "added clock-1 with live HH:MM");

      document.querySelector('#editor-palette-actions button[data-action-id="kitty"]').click();
      await waitSaved();
      const addedBtn = await waitFor(() => (
        document.querySelector('#grid .tile[data-component-id="action-kitty-1"]')
      ), "added action-kitty-1");

      // 6) Full-tile logo toggle on action-kitty-1 ONLY, toggle off, then toggle back on for reload check
      addedBtn.click();
      await waitFor(() => document.getElementById("inspector-full-logo"), "inspector full-logo button");
      const fullLogoSwitch = document.getElementById("inspector-full-logo");

      fullLogoSwitch.click();
      await waitSaved();
      const logoTileOn = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="action-kitty-1"]');
        return el && el.classList.contains("tile-button--full-logo") ? el : null;
      }, "fullLogo enabled on action-kitty-1");
      const logoRect = logoTileOn.getBoundingClientRect();
      const logoImgRect = logoTileOn.querySelector(".app-icon").getBoundingClientRect();
      const logoLabelDisplayOn = getComputedStyle(logoTileOn.querySelector(".tile-label")).display;

      const siblingFf = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
      const siblingHasFullLogo = siblingFf.classList.contains("tile-button--full-logo");
      const siblingLabelDisplay = getComputedStyle(siblingFf.querySelector(".tile-label")).display;

      // Toggle back off
      fullLogoSwitch.click();
      await waitSaved();
      await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="action-kitty-1"]');
        return el && !el.classList.contains("tile-button--full-logo");
      }, "fullLogo disabled on action-kitty-1");
      const logoLabelDisplayOff = getComputedStyle(
        document.querySelector('#grid .tile[data-component-id="action-kitty-1"] .tile-label')
      ).display;

      // Toggle back ON so persistence across reload is verified too
      fullLogoSwitch.click();
      await waitSaved();
      await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="action-kitty-1"]');
        return el && el.classList.contains("tile-button--full-logo");
      }, "fullLogo re-enabled for reload persistence");

      // 7) Rebind action-firefox to marker action
      document.querySelector('#grid .tile[data-component-id="action-firefox"]').click();
      const actionSelect = await waitFor(() => document.getElementById("inspector-action"), "inspector action select");
      actionSelect.value = "marker";
      actionSelect.dispatchEvent(new Event("change", { bubbles: true }));
      await waitSaved();
      const reboundTile = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
        return el && el.querySelector(".tile-label")?.textContent === "Marker Test" ? el : null;
      }, "action-firefox rebound to Marker Test");
      const reboundUsesAppImg = Boolean(reboundTile.querySelector("img.app-icon"));
      const reboundHasSvg = Boolean(reboundTile.querySelector("svg.icon"));

      window.__phase1Result = {
        viewport: { vw, vh },
        normal: { editing: normalEditing, topVis: normalTopVis, frameW: normalFrameW },
        entered: {
          editing: enterEditing,
          pressed: enterPressed,
          panels: panelStyles,
          stageRect,
          frameRect,
          firstTileRect,
        },
        exited: { editing: exitedEditing, pressed: exitedPressed, topVis: exitedTopVis, frameW: exitedFrameW },
        dragClassesDuringMove,
        homeIdsAfterReorder,
        pageDropHighlighted,
        ffWidthBefore,
        ffWidthAfter,
        paletteWidgetCount,
        paletteActionCount,
        addedClockVal: addedClock.val,
        fullLogo: {
          logoRect,
          logoImgRect,
          logoLabelDisplayOn,
          siblingHasFullLogo,
          siblingLabelDisplay,
          logoLabelDisplayOff,
        },
        reboundUsesAppImg,
        reboundHasSvg,
        savedToken: Boolean(localStorage.getItem("feltdeck.token")),
      };
    } catch (err) {
      window.__phase1Error = String(err && err.stack ? err.stack : err);
    } finally {
      window.__phase1Done = true;
    }
  })();
})()
'''

PHASE2_JS = r'''
(() => {
  window.__phase2Done = false;
  window.__phase2Error = null;
  window.__phase2Result = null;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const waitFor = async (fn, label, timeoutMs = 8000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const val = fn();
      if (val) return val;
      await sleep(25);
    }
    throw new Error("Timed out waiting for: " + label);
  };

  const waitSaved = async () => {
    await sleep(40);
    await waitFor(() => {
      const el = document.getElementById("editor-sync-status");
      return el && el.dataset.pending === "false" && el.textContent === "Saved";
    }, "editor Saved status");
    await sleep(40);
  };

  (async () => {
    try {
      // Ensure we are on Home after reload
      const homeTab = document.querySelector('#tabs .tab[data-page-id="home"]');
      if (homeTab && !homeTab.classList.contains("active")) {
        homeTab.click();
        await sleep(80);
      }

      const homeIdsAfterReload = [...document.querySelectorAll("#grid .tile")].map((t) => t.dataset.componentId);
      const ffAfterReload = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
      const ffSpanW = ffAfterReload?.dataset.spanW;
      const ffLabel = ffAfterReload?.querySelector(".tile-label")?.textContent;
      const clock1Val = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="clock-1"] .widget-value');
        return el && /^\d{2}:\d{2}$/.test(el.textContent) ? el.textContent : null;
      }, "clock-1 live value after reload");
      const logoPersisted = Boolean(
        document.querySelector('#grid .tile[data-component-id="action-kitty-1"]')?.classList.contains("tile-button--full-logo")
      );
      const ffNotFullLogo = !ffAfterReload?.classList.contains("tile-button--full-logo");

      // Check System page persisted state
      document.querySelector('#tabs .tab[data-page-id="system"]').click();
      await waitFor(() => document.querySelector('#grid .tile[data-component-id="action-kitty"]'), "System tab loaded");
      const systemIdsAfterReload = [...document.querySelectorAll("#grid .tile")].map((t) => t.dataset.componentId);

      // Switch back to Home, enter editor mode, add temp_graph (which is now absent everywhere) and verify live widget.state arrives without reload
      document.querySelector('#tabs .tab[data-page-id="home"]').click();
      await waitFor(() => document.querySelector('#grid .tile[data-component-id="action-firefox"]'), "Home tab restored");

      document.getElementById("edit-toggle").click();
      await sleep(360);

      document.querySelector('#editor-palette-widgets button[data-widget-id="temp_graph"]').click();
      await waitSaved();
      const tempGraphLiveVal = await waitFor(() => {
        const el = document.querySelector('#grid .tile[data-component-id="temp_graph-1"] .graph-value');
        return el && /°C$/.test(el.textContent) ? el.textContent : null;
      }, "temp_graph-1 receives live widget.state without reload");

      // Exit editor mode, then click the rebound Marker Test button in normal mode
      document.getElementById("editor-exit").click();
      await sleep(360);
      const exitedAfterReload = !document.getElementById("app").classList.contains("is-editing");

      const markerBtn = document.querySelector('#grid .tile[data-component-id="action-firefox"]');
      markerBtn.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 21, pointerType: "touch", button: 0 }));
      markerBtn.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerId: 21, pointerType: "touch", button: 0 }));

      const toastText = await waitFor(() => {
        const t = document.getElementById("toast");
        return t && t.textContent.includes("Marker Test: started") ? t.textContent : null;
      }, "Marker Test action toast");

      window.__phase2Result = {
        homeIdsAfterReload,
        ffSpanW,
        ffLabel,
        clock1Val,
        logoPersisted,
        ffNotFullLogo,
        systemIdsAfterReload,
        tempGraphLiveVal,
        exitedAfterReload,
        toastText,
      };
    } catch (err) {
      window.__phase2Error = String(err && err.stack ? err.stack : err);
    } finally {
      window.__phase2Done = true;
    }
  })();
})()
'''

win = Gtk.Window()
win.set_default_size(834, 1194)
win.resize(834, 1194)
view = WebKit2.WebView()
view.set_size_request(834, 1194)
win.add(view)
win.show_all()

loop = GLib.MainLoop()
state = {"phase": 1, "phase1": None, "phase2": None, "error": None}

def eval_js(expr, cb):
    view.evaluate_javascript(expr, -1, None, None, None, cb)

def read_done(done_var, err_var, res_var, on_complete):
    def check():
        eval_js(
            f"JSON.stringify({{done: Boolean(window.{done_var}), err: window.{err_var}, res: window.{res_var}}})",
            lambda v, r: handle(v, r),
        )
        return False

    def handle(v, r):
        data = json.loads(v.evaluate_javascript_finish(r).to_string())
        if not data["done"]:
            GLib.timeout_add(40, check)
            return
        if data["err"]:
            state["error"] = data["err"]
            loop.quit()
            return
        on_complete(data["res"])

    check()

def poll_connected(after_connected):
    def check():
        eval_js(
            "Boolean(!document.getElementById('app').hidden && document.getElementById('status')?.dataset.status === 'connected' && document.querySelectorAll('#grid .tile').length > 0)",
            lambda v, r: (
                GLib.timeout_add(60, lambda: (after_connected(), False)[1])
                if v.evaluate_javascript_finish(r).to_boolean()
                else GLib.timeout_add(40, check)
            ),
        )
        return False
    check()

def on_load(v, ev):
    if ev != WebKit2.LoadEvent.FINISHED:
        return
    if state["phase"] == 1:
        def start_p1():
            eval_js(PHASE1_JS, lambda _v, _r: None)
            def done_p1(res):
                state["phase1"] = res
                state["phase"] = 2
                view.load_uri(reload_url)
            read_done("__phase1Done", "__phase1Error", "__phase1Result", done_p1)
        poll_connected(start_p1)
    elif state["phase"] == 2:
        state["phase"] = 3
        def start_p2():
            eval_js(PHASE2_JS, lambda _v, _r: None)
            def done_p2(res):
                state["phase2"] = res
                loop.quit()
            read_done("__phase2Done", "__phase2Error", "__phase2Result", done_p2)
        poll_connected(start_p2)

view.connect("load-changed", on_load)
view.load_uri(pair_url)
GLib.timeout_add_seconds(45, loop.quit)
loop.run()
win.destroy()
print(json.dumps(state))
"""

    try:
        broadway_port = 8080 + display_num
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if broadway.poll() is not None:
                raise RuntimeError("broadwayd exited unexpectedly")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", broadway_port)) == 0:
                    break
            time.sleep(0.05)

        env = wk_env.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = f":{display_num}"

        pair_url = (
            f"http://127.0.0.1:{web_server.bound_port}/"
            f"?code={browser_code}&ws={ws_server.port}"
        )
        reload_url = f"http://127.0.0.1:{web_server.bound_port}/?ws={ws_server.port}"

        proc = await asyncio.to_thread(
            subprocess.run,
            ["/usr/bin/python3", "-c", webkit_e2e_driver, pair_url, reload_url],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, (
            f"WebKit2 E2E failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

        report = json.loads(proc.stdout.strip().splitlines()[-1])
        assert report["error"] is None, f"Browser JS error: {report['error']}"
        p1 = report["phase1"]
        p2 = report["phase2"]
        assert p1 is not None and p2 is not None, f"Incomplete E2E report: {report}"

        # 1) 4-side edge-in editor enter/exit assertions
        vw = p1["viewport"]["vw"]
        vh = p1["viewport"]["vh"]
        assert p1["normal"]["editing"] is False
        assert p1["normal"]["topVis"] == "hidden"

        assert p1["entered"]["editing"] is True
        assert p1["entered"]["pressed"] == "true"
        panels = {p["id"]: p for p in p1["entered"]["panels"]}
        for pid, pinfo in panels.items():
            assert pinfo["visibility"] == "visible", f"{pid} should be visible"
            assert pinfo["opacity"] >= 0.99, f"{pid} opacity {pinfo['opacity']}"
        assert panels["editor-top"]["rect"]["top"] <= 1
        assert panels["editor-top"]["rect"]["width"] >= vw - 2
        assert panels["editor-bottom"]["rect"]["bottom"] >= vh - 1
        assert panels["editor-bottom"]["rect"]["width"] >= vw - 2
        assert panels["editor-left"]["rect"]["left"] <= 1
        assert panels["editor-right"]["rect"]["right"] >= vw - 1

        sr = p1["entered"]["stageRect"]
        fr = p1["entered"]["frameRect"]
        tr = p1["entered"]["firstTileRect"]
        assert sr["left"] >= panels["editor-left"]["rect"]["right"] - 2
        assert sr["right"] <= panels["editor-right"]["rect"]["left"] + 2
        assert sr["top"] >= panels["editor-top"]["rect"]["bottom"] - 2
        assert sr["bottom"] <= panels["editor-bottom"]["rect"]["top"] + 2
        assert fr["width"] < p1["normal"]["frameW"]
        assert tr["width"] >= 60 and tr["height"] >= 60

        assert p1["exited"]["editing"] is False
        assert p1["exited"]["pressed"] == "false"
        assert p1["exited"]["topVis"] == "hidden"
        assert p1["exited"]["frameW"] > fr["width"]

        # 2) Drag reorder & cross-page drop assertions
        assert p1["dragClassesDuringMove"] == {
            "dragging": True,
            "dropBefore": True,
            "ghostCount": 1,
        }
        assert p1["homeIdsAfterReorder"][0] == "action-kitty"
        assert p1["pageDropHighlighted"] is True

        # 3) Resize, palette, full-logo, and action rebind assertions (live)
        assert p1["ffWidthAfter"] > p1["ffWidthBefore"] * 1.5
        assert p1["paletteWidgetCount"] == len(ws_server._snapshot_payload()["widgets"])
        assert p1["paletteActionCount"] == len(ws_server._snapshot_payload()["actions"])
        assert re.fullmatch(r"\d{2}:\d{2}", p1["addedClockVal"])

        fl = p1["fullLogo"]
        assert fl["logoLabelDisplayOn"] == "none"
        assert fl["logoImgRect"]["width"] >= fl["logoRect"]["width"] - 2
        assert fl["logoImgRect"]["height"] >= fl["logoRect"]["height"] - 2
        assert fl["siblingHasFullLogo"] is False
        assert fl["siblingLabelDisplay"] != "none"
        assert fl["logoLabelDisplayOff"] != "none"

        assert p1["reboundUsesAppImg"] is False
        assert p1["reboundHasSvg"] is True
        assert p1["savedToken"] is True

        # 4) Reload persistence + post-reload live widget.subscribe + rebound action execution
        assert "action-kitty" not in p2["homeIdsAfterReload"]
        assert "cpu" in p2["homeIdsAfterReload"]
        assert "clock-1" in p2["homeIdsAfterReload"]
        assert "action-kitty-1" in p2["homeIdsAfterReload"]
        assert p2["ffSpanW"] == "2"
        assert p2["ffLabel"] == "Marker Test"
        assert re.fullmatch(r"\d{2}:\d{2}", p2["clock1Val"])
        assert p2["logoPersisted"] is True
        assert p2["ffNotFullLogo"] is True

        assert "action-kitty" in p2["systemIdsAfterReload"]
        assert "cpu" not in p2["systemIdsAfterReload"]
        assert "temp-graph" not in p2["systemIdsAfterReload"]

        assert p2["tempGraphLiveVal"].endswith("°C")
        assert p2["exitedAfterReload"] is True
        assert "Marker Test: started" in p2["toastText"]

        # Wait briefly for subprocess.Popen(["touch", marker_file]) to create the marker
        marker_deadline = time.monotonic() + 3.0
        while not marker_file.exists() and time.monotonic() < marker_deadline:
            await asyncio.sleep(0.05)
        assert marker_file.exists(), "Rebound marker action did not execute on the server"

        # 5) Secondary Python WebSocket observer saw state.patch broadcasts for all live edits
        patch_ops = [op["op"] for patch in patches_seen for op in patch["ops"]]
        for expected_op in ("move_component", "remove_component", "update_component", "add_component"):
            assert expected_op in patch_ops, f"Observer missed {expected_op} in {patch_ops}"
        patch_versions = [patch["version"] for patch in patches_seen]
        assert patch_versions == sorted(patch_versions) and len(set(patch_versions)) == len(patch_versions)
        assert patch_versions[-1] == ws_server.version
    finally:
        observer_stop.set()
        observer_task.cancel()
        try:
            await observer_task
        except asyncio.CancelledError:
            pass
        await observer_ws.close()
        web_server.stop()
        await ws_server.stop()
        broadway.terminate()
        try:
            broadway.wait(timeout=3)
        except subprocess.TimeoutExpired:
            broadway.kill()


def test_editor_phone_viewports_webkit2_responsive() -> None:
    """Verify phone portrait (412x915) and landscape (915x412) editor mode layout, inspector bounds, and exit."""
    phone_viewports = [
        ("Pixel 9 Portrait", 412, 915),
        ("Pixel 9 Landscape", 915, 412),
    ]
    display_num = _find_free_broadway_display()
    broadway = subprocess.Popen(
        ["broadwayd", f":{display_num}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    web_server = WebServer("127.0.0.1", 0, WEB_DIR)
    web_server.start()

    webkit_phone_driver = r"""
import json
import sys
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2

Gdk.Screen.get_default().set_resolution(96.0)
Gtk.Settings.get_default().set_property("gtk-xft-dpi", 96 * 1024)

base_url = sys.argv[1]
viewports = json.loads(sys.argv[2])

USER_SCRIPT = r'''
(() => {
  const components = [
    { id: "clock", kind: "widget", widget: "clock", label: "Clock", size: { w: 2, h: 1 } },
    { id: "act-1", kind: "button", label: "Terminal", icon: "material:terminal", size: { w: 1, h: 1 }, action: "kitty" },
    { id: "act-2", kind: "button", label: "Browser", icon: "material:web", size: { w: 1, h: 1 }, action: "firefox" },
    { id: "act-3", kind: "button", label: "Files", icon: "material:folder", size: { w: 1, h: 1 }, action: "files" },
  ];
  class FakeWebSocket {
    static OPEN = 1;
    static CLOSED = 3;
    constructor(url) {
      this.url = url;
      this.readyState = FakeWebSocket.OPEN;
      this._listeners = new Map();
      setTimeout(() => this._emit("open", {}), 0);
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    _emit(type, ev) {
      for (const fn of this._listeners.get(type) || []) fn(ev);
    }
    send(raw) {
      const msg = JSON.parse(raw);
      if (msg.type === "pair") {
        setTimeout(() => this._emit("message", { data: JSON.stringify({ v: 1, id: msg.id, type: "paired", payload: { token: "phone-e2e-token" } }) }), 0);
      } else if (msg.type === "hello") {
        setTimeout(() => {
          this._emit("message", { data: JSON.stringify({ v: 1, id: msg.id, type: "welcome", payload: { ok: true } }) });
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: null,
              type: "state.snapshot",
              payload: {
                version: 1,
                widgets: ["clock"],
                actions: [
                  { id: "kitty", label: "Terminal", icon: "material:terminal" },
                  { id: "firefox", label: "Browser", icon: "material:web" },
                ],
                pages: [{ id: "home", name: "Home", components }],
              },
            }),
          });
        }, 0);
      } else if (msg.type === "widget.subscribe") {
        setTimeout(() => {
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: null,
              type: "widget.state",
              payload: { widget: "clock", state: { view: "text", label: "Clock", value: "12:34" } },
            }),
          });
        }, 0);
      }
    }
    close() {
      this.readyState = FakeWebSocket.CLOSED;
    }
  }
  window.WebSocket = FakeWebSocket;
})();
'''

MEASURE_PHONE_EDITOR_JS = r'''
(() => {
  window.__phoneDone = false;
  window.__phoneError = null;
  window.__phoneResult = null;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const waitFor = async (fn, label, timeoutMs = 6000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const v = fn();
      if (v) return v;
      await sleep(25);
    }
    throw new Error("Timed out waiting for: " + label);
  };
  const rectObj = (el) => {
    const r = el.getBoundingClientRect();
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
  };

  (async () => {
    try {
      const app = document.getElementById("app");
      const editToggle = document.getElementById("edit-toggle");
      const editorExit = document.getElementById("editor-exit");
      const editorRight = document.getElementById("editor-right");
      const rightScroll = editorRight.querySelector(".editor-panel-scroll");
      const stage = document.getElementById("editor-stage");
      const grid = document.getElementById("grid");

      editToggle.click();
      await waitFor(() => (
        app.classList.contains("is-editing") &&
        getComputedStyle(editorRight).visibility === "visible" &&
        parseFloat(getComputedStyle(editorRight).opacity) >= 0.99 &&
        Math.abs(editorRight.getBoundingClientRect().right - window.innerWidth) <= 1
      ), "editor panels enter");
      await sleep(80);

      // Select button tile to open button inspector controls
      const btnTile = document.querySelector('#grid .tile-button[data-component-id="act-1"]');
      btnTile.click();
      await waitFor(() => !document.getElementById("inspector-body").hidden, "inspector body visible");
      await sleep(50);

      const docEl = document.documentElement;
      const rightRect = rectObj(editorRight);
      const stageRect = rectObj(stage);
      const wIncRect = rectObj(document.getElementById("inspector-w-inc"));
      const hIncRect = rectObj(document.getElementById("inspector-h-inc"));
      const fullLogoRect = rectObj(document.getElementById("inspector-full-logo"));
      const switchLabelRect = rectObj(editorRight.querySelector(".inspector-switch-label"));

      const tiles = [...grid.querySelectorAll(".tile")].map((t) => {
        const r = t.getBoundingClientRect();
        const label = t.querySelector(".tile-label");
        return {
          id: t.dataset.componentId,
          left: r.left,
          right: r.right,
          width: r.width,
          height: r.height,
          labelClippedX: label ? label.scrollWidth > label.clientWidth + 1 : false,
        };
      });

      const enteringMetrics = {
        innerWidth: window.innerWidth,
        innerHeight: window.innerHeight,
        docClientWidth: docEl.clientWidth,
        docScrollWidth: docEl.scrollWidth,
        rightClientWidth: rightScroll.clientWidth,
        rightScrollWidth: rightScroll.scrollWidth,
        rightRect,
        stageRect,
        cols: Number(grid.style.getPropertyValue("--grid-cols")),
        wIncRect,
        hIncRect,
        fullLogoRect,
        switchLabelRect,
        tiles,
      };

      editorExit.click();
      await waitFor(() => (
        !app.classList.contains("is-editing") &&
        getComputedStyle(editorRight).visibility === "hidden"
      ), "editor exit");
      await sleep(60);

      window.__phoneResult = {
        entering: enteringMetrics,
        exited: {
          editing: app.classList.contains("is-editing"),
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
        },
      };
    } catch (err) {
      window.__phoneError = String(err && err.stack ? err.stack : err);
    } finally {
      window.__phoneDone = true;
    }
  })();
})()
'''

def run_phone(url, width, height):
    ucm = WebKit2.UserContentManager()
    ucm.add_script(
        WebKit2.UserScript(
            USER_SCRIPT,
            WebKit2.UserContentInjectedFrames.ALL_FRAMES,
            WebKit2.UserScriptInjectionTime.START,
            [],
            [],
        )
    )
    win = Gtk.Window()
    win.set_default_size(width, height)
    win.resize(width, height)
    view = WebKit2.WebView.new_with_user_content_manager(ucm)
    view.set_size_request(width, height)
    win.add(view)
    win.show_all()

    out = {"result": None, "error": None}
    loop = GLib.MainLoop()

    def check_done():
        view.evaluate_javascript(
            "JSON.stringify({done: Boolean(window.__phoneDone), err: window.__phoneError, res: window.__phoneResult})",
            -1, None, None, None,
            lambda v, r: handle_done(v, r),
        )
        return False

    def handle_done(v, r):
        data = json.loads(v.evaluate_javascript_finish(r).to_string())
        if not data["done"]:
            GLib.timeout_add(40, check_done)
            return
        out["result"] = data["res"]
        out["error"] = data["err"]
        loop.quit()

    def poll_ready():
        view.evaluate_javascript(
            "Boolean(document.querySelectorAll('#grid .tile').length > 0 && !document.getElementById('app').hidden)",
            -1, None, None, None,
            lambda v, r: (
                (view.evaluate_javascript(MEASURE_PHONE_EDITOR_JS, -1, None, None, None, lambda _v, _r: None), check_done())[1]
                if v.evaluate_javascript_finish(r).to_boolean()
                else GLib.timeout_add(40, poll_ready)
            ),
        )
        return False

    def on_load(v, ev):
        if ev == WebKit2.LoadEvent.FINISHED:
            GLib.timeout_add(60, poll_ready)

    view.connect("load-changed", on_load)
    view.load_uri(url)
    GLib.timeout_add_seconds(15, loop.quit)
    loop.run()
    win.destroy()
    return out

report = {}
for name, w, h in viewports:
    report[name] = run_phone(f"{base_url}/?code=ABCD2345", w, h)
print(json.dumps(report))
"""

    try:
        broadway_port = 8080 + display_num
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if broadway.poll() is not None:
                raise RuntimeError("broadwayd exited unexpectedly")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", broadway_port)) == 0:
                    break
            time.sleep(0.05)

        env = os.environ.copy()
        env["GDK_BACKEND"] = "broadway"
        env["BROADWAY_DISPLAY"] = f":{display_num}"

        proc = subprocess.run(
            [
                "/usr/bin/python3",
                "-c",
                webkit_phone_driver,
                f"http://127.0.0.1:{web_server.bound_port}",
                json.dumps(phone_viewports),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, (
            f"WebKit2 phone editor runner failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

        report = json.loads(proc.stdout.strip().splitlines()[-1])
        for name, w, h in phone_viewports:
            entry = report[name]
            assert entry["error"] is None, f"{name} JS error: {entry['error']}"
            m = entry["result"]["entering"]
            ex = entry["result"]["exited"]

            assert m["innerWidth"] == w and m["innerHeight"] == h
            assert m["docScrollWidth"] <= m["docClientWidth"], (
                f"{name}: horizontal document overflow {m['docScrollWidth']} > {m['docClientWidth']}"
            )
            assert m["rightScrollWidth"] <= m["rightClientWidth"], (
                f"{name}: #editor-right .editor-panel-scroll horizontal overflow {m['rightScrollWidth']} > {m['rightClientWidth']}"
            )

            rr = m["rightRect"]
            for ctrl_name in ("wIncRect", "hIncRect", "fullLogoRect", "switchLabelRect"):
                cr = m[ctrl_name]
                assert cr["left"] >= rr["left"] - 1 and cr["right"] <= rr["right"] + 1, (
                    f"{name} {ctrl_name} clipped outside #editor-right: {cr} vs {rr}"
                )
            assert m["switchLabelRect"]["width"] > 30, (
                f"{name} .inspector-switch-label cramped: {m['switchLabelRect']}"
            )

            sr = m["stageRect"]
            if w == 412:
                assert m["cols"] >= 2, f"{name}: expected >= 2 visible columns in #editor-stage, got {m['cols']}"
            for t in m["tiles"]:
                assert t["width"] >= 40 and t["height"] >= 40, f"{name} cramped tile: {t}"
                assert t["left"] >= sr["left"] - 1 and t["right"] <= sr["right"] + 1, (
                    f"{name} tile outside #editor-stage: {t} vs {sr}"
                )
                assert not t["labelClippedX"], f"{name} tile label clipped X: {t}"

            assert ex["editing"] is False
            assert ex["docScrollWidth"] <= ex["docClientWidth"]
    finally:
        web_server.stop()
        broadway.terminate()
        try:
            broadway.wait(timeout=3)
        except subprocess.TimeoutExpired:
            broadway.kill()
