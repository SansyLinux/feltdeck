<p align="center">
  <img src="web/icons/feltdeck.svg" width="96" height="96" alt="Feltdeck logo" />
</p>

### Feltdeck is a minimal open source web streamdeck for Linux 
Its currently written in Python and uses websocket to transfer the data packets like the buttons and volume to get to the localy hosted server.
Im planning to rewrite the server codebase in rust to have the least ram usage

## The project is developed almost Daily If you have suggestions send an email! the email adress is [SansyLinux@protonmail.com]



## Setup

Make sure you're on the same network as the server device or else it won't work

Requires Python >= 3.11 (and optionally [uv](https://docs.astral.sh/uv/); falls back to `python3 -m venv` if `uv` is not installed).

Quick install (sets up `server/.venv`, installs the `feltdeck` command to `~/.local/bin/feltdeck`, and adds `~/.local/bin` to `PATH`):

```sh
git clone https://github.com/SansyLinux/feltdeck.git
cd ./feltdeck
./install.sh
```
and you're done with the installation!
## Run

From a graphical session (open a new terminal after running `./install.sh`):

```sh
feltdeck
```

Or from the repo without the global launcher:

```sh
cd ./feltdeck/server
uv run python -m feltdeck
```

In an interactive terminal, `feltdeck` opens the server TUI (`1-3`/`Tab` switch views, `s` full output, `Esc` main TUI, `n` new pairing code, `r` restart server, `x` revoke device, `q` quit). Pass `--no-tui` for plain console logs (e.g. for autostart/init scripts), or `--find-matugen` to list discovered Matugen color files.

On startup the server generates a one-time 8-character
pairing code and QR code containing
`http://<lan-ip>:8766/?code=<THECODE>&ws=<WS-PORT>`. Open that URL on a phone or a tablet to
pair automatically. Pressing the "n" key generates a fresh code. Stop with "q", Ctrl-C, or SIGTERM.

First run creates:

- `/home/USER/.config/feltdeck/config.toml` (host, port, scheme, actions, web_port, web_dir)
- `/home/USER/.local/share/feltdeck/feltdeck.db` (layout + paired devices)
- `/home/USER/.local/share/feltdeck/icons/` (created, currently unused)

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
## Q&A
Q:How does it get the icons for the apps?
A:The webui send a applications get request to the server and the server fetches the apps from the system automatically because the server runs from the terminal

Q:Is there any telemetry?
A:No , there's no telemetry anywhere , the 'install.sh' and feltdeck run fully local that's why you need to launch the server from the terminal
