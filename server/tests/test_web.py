"""Tests for static web hosting and the browser pairing URL."""

from __future__ import annotations

import http.client
import urllib.request
from pathlib import Path

from feltdeck import pairing
from feltdeck.pairing import PairingManager
from feltdeck.web_server import WebServer


def _serve(web_dir: Path):
    server = WebServer("127.0.0.1", 0, web_dir)
    server.start()
    return server


def test_serves_index_with_no_store(tmp_path: Path) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("<!doctype html><title>feltdeck</title>", "utf-8")
    server = _serve(web_dir)
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{server.bound_port}/", timeout=5
        ) as response:
            assert response.status == 200
            assert b"feltdeck" in response.read()
            assert response.headers["Cache-Control"] == "no-store"
    finally:
        server.stop()


def test_traversal_does_not_leak_files(tmp_path: Path) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text("ok", "utf-8")
    (tmp_path / "secret.txt").write_text("TOP-SECRET", "utf-8")
    server = _serve(web_dir)
    try:
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt"):
            conn = http.client.HTTPConnection("127.0.0.1", server.bound_port, timeout=5)
            try:
                conn.request("GET", path)
                response = conn.getresponse()
                body = response.read()
                assert response.status == 404, path
                assert b"TOP-SECRET" not in body, path
            finally:
                conn.close()
    finally:
        server.stop()


def test_preferred_ipv4_order() -> None:
    addresses = ["172.20.1.2", "10.1.2.3", "192.168.1.40", "192.168.1.41"]
    assert pairing.preferred_ipv4(addresses) == "192.168.1.40"
    assert pairing.preferred_ipv4(["172.20.1.2", "172.16.0.5"]) == "172.20.1.2"
    assert pairing.preferred_ipv4(["203.0.113.5"]) == "203.0.113.5"
    assert pairing.preferred_ipv4([]) == "127.0.0.1"


def test_qr_encodes_web_pairing_url(
    monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        pairing,
        "local_ipv4_addresses",
        lambda: ["10.0.0.5", "192.168.1.20", "172.20.1.2"],
    )
    manager = PairingManager()
    manager.generate()
    manager.print_qr_and_code(8765, "ws", 8766)
    output = capsys.readouterr().out

    expected = f"http://192.168.1.20:8766/?code={manager.code}&ws=8765"
    assert f"Feltdeck pairing code: {manager.code}" in output
    assert expected in output
    assert f"http://10.0.0.5:8766/?code={manager.code}&ws=8765" in output
    assert f"http://172.20.1.2:8766/?code={manager.code}&ws=8765" in output
    assert f"feltdeck://pair?hosts=10.0.0.5,192.168.1.20,172.20.1.2&port=8765&code={manager.code}" in output


async def test_tui_model_keys_and_qr(tmp_path: Path) -> None:
    import asyncio
    from feltdeck.config import load_config
    from feltdeck.tui import FeltdeckTUI, RingLogHandler, _qr_halfblock_lines
    from feltdeck.ws_server import FeltdeckServer

    cfg = load_config(config_dir=tmp_path / "cfg", data_dir=tmp_path / "data")
    cfg.port = 0
    srv = FeltdeckServer(cfg)
    await srv.start(announce=False)
    try:
        stop = asyncio.Event()
        handler = RingLogHandler()
        tui = FeltdeckTUI(srv, stop, handler)

        qr = _qr_halfblock_lines("http://192.168.1.10:8766/?code=ABCD2345&ws=8765")
        assert qr and all(set(line) <= {" ", "▀", "▄", "█"} for line in qr)

        old_code = srv.pairing.code
        await tui._handle_key(ord("n"))
        assert srv.pairing.code and srv.pairing.code != old_code

        await tui._handle_key(ord("2"))
        assert tui.tab == 1
        await tui._handle_key(ord("s"))
        assert tui.tab == 2
        await tui._handle_key(27)
        assert tui.tab == 0
        await tui._handle_key(ord("r"))
        assert tui.restart_requested is True
        assert stop.is_set()
    finally:
        await srv.stop()


def test_find_matugen_files_and_standard_json(tmp_path: Path) -> None:
    from feltdeck.web_server import find_matugen_files, load_matugen_palette

    sub = tmp_path / "matugen"
    sub.mkdir()
    target = sub / "matugen-colors.json"
    target.write_text(
        '{"colors": {"dark": {"primary": {"default": "#123456"}, "surface": {"default": "#111111"}}}}',
        "utf-8",
    )
    found = find_matugen_files(roots=[tmp_path])
    assert target in found
    palette = load_matugen_palette(target)
    assert palette["primary"] == "#123456"
    assert palette["surface"] == "#111111"
