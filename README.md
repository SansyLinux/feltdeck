# WORK IN PROGGRES!!!!!!!!!!!!!
# Feltdeck (stage 1: server)

Personal Android "Stream Deck" backed by a Python WebSocket server on a Linux desktop.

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

The server listens on `0.0.0.0:8765` by default. On startup it prints a one-time
8-character pairing code, an ASCII QR code (`feltdeck://pair?...`), and the WebSocket URL.
`kill -USR1 <pid>` prints a fresh code. Stop with Ctrl-C / SIGTERM.

First run creates:

- `~/.config/feltdeck/config.toml` (host, port, scheme, actions)
- `~/.local/share/feltdeck/feltdeck.db` (layout + paired devices)
- `~/.local/share/feltdeck/icons/` (created, currently unused)

Override with `FELTDECK_CONFIG_DIR` and `FELTDECK_DATA_DIR`. Action commands are only
read from `config.toml`; clients can request an action id but never send argv.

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
- A successful `pair` authenticates the connection; `hello` is still required to receive
  `welcome` + `state.snapshot`.
- Invalid edits return an `error` envelope with code `invalid_edit` (the listed error
  code); stale edits use `edit.rejected` followed by a snapshot.
- Subscribing to an unknown widget returns `bad_message` (no dedicated error code exists).
- Unknown message types, malformed JSON and bad payloads return `bad_message`.
