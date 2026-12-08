# WORK IN PROGGRES!!!!!!!!!!!!!
# Feltdeck (stage 2a: server + web client)

Personal "Stream Deck" backed by a Python WebSocket server on a Linux desktop, with a
plain offline HTML/ES-module client for phones.

## Setup

Requires Python >= 3.11 and [uv](https://docs.astral.sh/uv/).

```sh
cd server
uv sync
```

## Run

From a graphical session (e.g. niri/Hyprland autostart):

```sh
cd server
uv run python -m feltdeck
```

The WebSocket server listens on `0.0.0.0:8765` and the web client on
`0.0.0.0:8766` by default. On startup the server prints a one-time 8-character
pairing code, the code as text, and an ASCII QR code containing
`http://<lan-ip>:8766/?code=<CODE>&ws=<ws-port>`. Open that URL on a phone to
pair automatically. One plain URL is also printed for every other LAN address.
`kill -USR1 <pid>` prints a fresh code. Stop with Ctrl-C / SIGTERM.

First run creates:

- `~/.config/feltdeck/config.toml` (host, port, scheme, actions, web_port, web_dir)
- `~/.local/share/feltdeck/feltdeck.db` (layout + paired devices)
- `~/.local/share/feltdeck/icons/` (created, currently unused)

Override with `FELTDECK_CONFIG_DIR` and `FELTDECK_DATA_DIR`. Action commands are only
read from `config.toml`; clients can request an action id but never send argv.

## Web client

The client lives in `web/` and is served by the same process using only the Python
standard library. It is plain HTML, CSS and ES modules: no build step, npm, CDN,
external fonts or other network requests. Reloading keeps the browser paired
(`localStorage["feltdeck.token"]`); restarting the server reconnects automatically.

After pairing, buttons run allowlisted actions and widgets subscribe to live state.
The selected page is remembered in `sessionStorage`. This stage is view/press only:
there is no editing UI, drag-and-drop, Matugen, TLS or service worker.

## Test

```sh
cd server
uv run pytest
```

Regenerate the shared JSON schemas after model changes:

```sh
cd server
uv run python -m feltdeck.export_schema
```

## Pairing / fake phone

Enter the printed code in the Android app, or try the bundled client:

```sh
cd server
uv run python scripts/fake_phone.py --url ws://127.0.0.1:8765 --code <CODE>
```

Then type protocol messages as JSON lines. Replies are printed as JSON lines.

## Assumptions / small choices

- Added `auth.py` (not in the file list) so every token check goes through
  `auth.check_token()`, as required; hashing can be added there later.
- The WebSocket URL scheme is a single config value: `[server] scheme = "ws"`.
  The web client still chooses `wss` when the page itself is served over HTTPS.
- A successful `pair` authenticates the connection; `hello` is still required to receive
  `welcome` + `state.snapshot`.
- Invalid edits return an `error` envelope with code `invalid_edit` (the listed error
  code); stale edits use `edit.rejected` followed by a snapshot.
- Subscribing to an unknown widget returns `bad_message` (no dedicated error code exists).
- Unknown message types, malformed JSON and bad payloads return `bad_message`.
- Stage 2a additions: `web_port` defaults to `8766`; `web_dir` is optional and empty
  means `<repo>/web`. A relative `web_dir` is resolved against the config directory.
- The web server is started by `main.py`; the in-process server tests only start the
  WebSocket server, so they never bind the web port.
- `pack:<name>` icons fall back to the generic `apps` glyph for now. The web manifest
  has no icon files yet (an empty `icons` list) to keep the client dependency-free.
- If the web port cannot be bound, the WebSocket server still starts and the error is
  logged; the pairing URL will not be reachable until the port is free.
- Sliders throttle `widget.input` to 100 ms and preserve their focus while a widget
  state update arrives.
