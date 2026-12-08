"""Configuration loading, default paths and first-run config file."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "feltdeck"

DEFAULT_WEB_DIR = Path(__file__).resolve().parents[3] / "web"

DEFAULT_CONFIG_TOML = """\
[server]
host = "0.0.0.0"
port = 8765
scheme = "ws"
web_port = 8766
web_dir = ""  # empty means <repo>/web

[actions.kitty]
label = "Kitty"
icon = "material:terminal"
argv = ["kitty"]

[actions.firefox]
label = "Firefox"
icon = "material:web"
argv = ["firefox"]

[actions.materialgram]
label = "Materialgram"
icon = "material:chat"
argv = ["materialgram"]

[actions.sober]
label = "Sober"
icon = "material:music_note"
argv = ["flatpak", "run", "org.vinegarhq.Sober"]

[actions.steam]
label = "Steam"
icon = "material:sports_esports"
argv = ["flatpak", "run", "com.valvesoftware.Steam"]

[actions.opencode]
label = "OpenCode"
icon = "material:code"
argv = ["flatpak", "run", "ai.opencode.opencode"]

[actions.antigravity]
label = "Antigravity"
icon = "material:code"
argv = ["/usr/bin/antigravity-ide"]

# TODO: fill flatpak app id
# [actions.youtube]
# label = "YouTube"
# icon = "material:smart_display"
# argv = ["flatpak", "run", "TODO"]

# TODO: fill flatpak app id
# [actions.geforce_infinity]
# label = "GeForce Infinity"
# icon = "material:cloud"
# argv = ["flatpak", "run", "TODO"]
"""


@dataclass(slots=True)
class ActionConfig:
    id: str
    label: str
    icon: str | None
    argv: list[str]


@dataclass(slots=True)
class Config:
    config_dir: Path
    data_dir: Path
    config_path: Path
    db_path: Path
    icons_dir: Path
    host: str = "0.0.0.0"
    port: int = 8765
    scheme: str = "ws"
    web_port: int = 8766
    web_dir: Path = DEFAULT_WEB_DIR
    actions: dict[str, ActionConfig] = field(default_factory=dict)

    @property
    def ws_base_url(self) -> str:
        """Base websocket URL; the scheme comes only from the config."""
        return f"{self.scheme}://{self.host}:{self.port}"


def _dir_from_env(env_var: str, default: Path) -> Path:
    value = os.environ.get(env_var)
    if value:
        return Path(value).expanduser()
    return default


def load_config(
    config_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
) -> Config:
    """Load config, creating directories and the default config on first run."""
    config_dir = (
        Path(config_dir).expanduser()
        if config_dir is not None
        else _dir_from_env("FELTDECK_CONFIG_DIR", Path.home() / ".config" / APP_NAME)
    )
    data_dir = (
        Path(data_dir).expanduser()
        if data_dir is not None
        else _dir_from_env("FELTDECK_DATA_DIR", Path.home() / ".local" / "share" / APP_NAME)
    )

    config_path = config_dir / "config.toml"
    db_path = data_dir / "feltdeck.db"
    icons_dir = data_dir / "icons"

    config_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    if not config_path.exists():
        config_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")

    with config_path.open("rb") as fh:
        raw = tomllib.load(fh)

    server = raw.get("server", {})
    host = str(server.get("host", "0.0.0.0"))
    port = int(server.get("port", 8765))
    scheme = str(server.get("scheme", "ws"))
    web_port = int(server.get("web_port", 8766))
    web_dir_value = str(server.get("web_dir", "") or "").strip()
    if web_dir_value:
        web_dir = Path(web_dir_value).expanduser()
        if not web_dir.is_absolute():
            web_dir = config_dir / web_dir
    else:
        web_dir = DEFAULT_WEB_DIR

    actions: dict[str, ActionConfig] = {}
    for action_id, value in raw.get("actions", {}).items():
        argv = value.get("argv", [])
        if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
            raise ValueError(f"action {action_id!r}: argv must be a list of strings")
        actions[action_id] = ActionConfig(
            id=action_id,
            label=str(value.get("label", action_id)),
            icon=value.get("icon"),
            argv=list(argv),
        )

    return Config(
        config_dir=config_dir,
        data_dir=data_dir,
        config_path=config_path,
        db_path=db_path,
        icons_dir=icons_dir,
        host=host,
        port=port,
        scheme=scheme,
        web_port=web_port,
        web_dir=web_dir,
        actions=actions,
    )
