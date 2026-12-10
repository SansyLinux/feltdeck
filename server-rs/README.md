# Feltdeck server (Rust)

A drop-in Rust rewrite of `server/src/feltdeck`. The Python server, `web/` and
`shared/protocol/*.schema.json` are intentionally untouched: this crate speaks
the same WebSocket v1 protocol, serves the same static client, and reuses the
same configuration and SQLite database.

## Status

Implemented and verified:

- WebSocket v1: pairing, auth gate, `hello`/snapshot, all edit ops, stale-edit
  rejection, action launching, widget subscribe/unsubscribe/input, `4001`
  closes for invalid tokens and revoked devices.
- SQLite schema and JSON component format compatible in both directions with the
  Python implementation.
- Static HTTP server: GET-only, `no-store`, traversal/symlink protection,
  `/matugen.json` normalisation, `/desktop-icon` XDG lookup.
- Widgets: clock, volume, cava (with parec/Goertzel fallback), CPU/RAM/temp
  gauges and graphs with the same views and intervals.
- Ratatui/crossterm TUI: Pair & QR, Devices, Logs, keybindings, ring-buffer
  logging, `r` restart and `SIGUSR1` code refresh.
- CLI flags `--no-tui` and `--find-matugen`; `SIGINT`/`SIGTERM` shutdown.

Verification performed during development:

- `cargo test` (25 unit, 10 protocol, 4 HTTP integration tests).
- Side-by-side JSON equality with the Python server for snapshots (including
  discovered `.desktop` actions), multi-op edits and `state.patch` broadcasts.
- Widget state schema/label parity for all nine widget ids.
- Python -> Rust and Rust -> Python database round trips.
- `/matugen.json` output equality for standard Matugen and Serpantinum files.
- HTTP traversal, method and cache-header checks.
- TUI smoke tests in a real pty, including `q`, `SIGTERM` and `r` restart.

The existing Python pytest suite still exercises the Python implementation (it
imports `feltdeck.*` in-process). Keep the Python server around until the
WebKit2 browser E2E has been run against this binary on the target machine.

## Build

Rust 1.88 or newer is required (the locked dependency set uses recent standard
library APIs). On Artix/Arch install a C toolchain first (needed for bundled
SQLite):

```sh
sudo pacman -S --needed base-devel
cd server-rs
cargo build --release
```

The binary is `server-rs/target/release/feltdeck`.

For a fully static musl binary, use a musl-capable CC/linker (for example Zig's
`zig cc` or `musl-gcc`) together with:

```sh
rustup target add x86_64-unknown-linux-musl
cargo build --release --target x86_64-unknown-linux-musl
```

## Run

Same CLI and environment as the Python server:

```sh
./target/release/feltdeck            # TUI when stdin/stdout are TTYs
./target/release/feltdeck --no-tui   # plain console logs
./target/release/feltdeck --find-matugen
```

Configuration and data live in `~/.config/feltdeck/config.toml` and
`~/.local/share/feltdeck/feltdeck.db` by default. Override them with
`FELTDECK_CONFIG_DIR` and `FELTDECK_DATA_DIR`.

To install the binary without removing the Python launcher:

```sh
install -Dm755 target/release/feltdeck ~/.local/bin/feltdeck
```

(If a Python launcher already owns `~/.local/bin/feltdeck`, keep it under
another name or move it aside first.)

## Test

```sh
cargo test
```

`tests/protocol.rs` mirrors `server/tests/test_protocol.py`; `tests/web.rs`
covers static serving, cache headers, traversal, `405` responses and
`/matugen.json`.

There is also a manual Python-vs-Rust harness (requires the Python venv):

```sh
server/.venv/bin/python server-rs/scripts/parity_with_python.py
```

It builds the same temporary config for both servers and compares the
`state.snapshot` JSON plus the HTTP index/traversal/`405`/`/matugen.json`
behaviour. Set `FELTDECK_RS_BIN` to point at a specific binary.

## Source map

| File | Responsibility |
| --- | --- |
| `src/main.rs` | CLI, startup, signals, TUI restart |
| `src/config.rs` | XDG paths, `config.toml`, default actions |
| `src/store.rs` | SQLite schema, layouts, devices |
| `src/models.rs` | Protocol and layout models with Pydantic-compatible validation |
| `src/layout.rs` | Blank seed and transactional edit ops |
| `src/pairing.rs` | Pairing codes, LAN IP ranking, QR rendering |
| `src/desktop_apps.rs` | `.desktop` discovery and XDG icon resolution |
| `src/matugen.rs` | Matugen file discovery and Material 3 role mapping |
| `src/http_server.rs` | Static web server and special endpoints |
| `src/ws_server.rs` | WebSocket protocol, edits, widgets, broadcasts |
| `src/widgets/` | Widget registry and implementations |
| `src/tui.rs` | Ratatui terminal UI |
| `src/logging.rs` | TUI ring-buffer / stderr logger |

## Notes

- Console QR output uses compact half-block glyphs; the TUI uses the same
  renderer. The encoded URL and pairing payload are identical to Python.
- Validation error message text can differ slightly from Pydantic; protocol
  error codes and envelope shapes match.
- `web/` remains plain HTML/CSS/ES modules with no build step or network access.
