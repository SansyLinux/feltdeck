"""Static constraint, HTTP serving, Node test suite, and real-browser WebKit2 viewport tests."""

from __future__ import annotations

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

from feltdeck.web_server import WebServer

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
