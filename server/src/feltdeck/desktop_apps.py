"""Discover installed Linux desktop applications and their icons."""

from __future__ import annotations

import configparser
import logging
import re
import shlex
from pathlib import Path

from .config import ActionConfig

log = logging.getLogger(__name__)

_FIELD_CODES = {"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"}
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_ALLOWED_ICON_EXTS = {".svg", ".png", ".webp", ".jpg", ".jpeg"}


def _app_dirs() -> list[Path]:
    home = Path.home()
    return [
        home / ".local" / "share" / "applications",
        home / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
        Path("/var/lib/flatpak/exports/share/applications"),
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ]


def _icon_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".local" / "share" / "icons",
        home / ".local" / "share" / "flatpak" / "exports" / "share" / "icons",
        Path("/var/lib/flatpak/exports/share/icons"),
        Path("/usr/share/icons"),
        Path("/usr/share/pixmaps"),
    ]


def _clean_exec(exec_line: str) -> list[str]:
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return []
    cleaned = [tok for tok in tokens if tok not in _FIELD_CODES]
    return cleaned


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", text.lower()).strip("-") or "app"


def discover_desktop_actions(existing: dict[str, ActionConfig]) -> dict[str, ActionConfig]:
    """Return discovered desktop apps not already present in ``existing``."""
    known_labels = {act.label.strip().lower() for act in existing.values()}
    known_bins = {Path(act.argv[0]).name.lower() for act in existing.values() if act.argv}
    known_flatpaks = {
        act.argv[2].lower()
        for act in existing.values()
        if len(act.argv) >= 3 and Path(act.argv[0]).name == "flatpak" and act.argv[1] == "run"
    }

    discovered: list[ActionConfig] = []
    seen_ids = set(existing.keys())

    for directory in _app_dirs():
        if not directory.is_dir():
            continue
        for desktop_file in sorted(directory.glob("*.desktop")):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(desktop_file, encoding="utf-8")
            except (OSError, configparser.Error):
                continue
            if not parser.has_section("Desktop Entry"):
                continue
            entry = parser["Desktop Entry"]
            if entry.get("Type", "").strip() != "Application":
                continue
            if entry.get("NoDisplay", "").strip().lower() == "true":
                continue
            if entry.get("Hidden", "").strip().lower() == "true":
                continue

            name = entry.get("Name", "").strip()
            exec_line = entry.get("Exec", "").strip()
            if not name or not exec_line:
                continue

            argv = _clean_exec(exec_line)
            if not argv:
                continue

            exe_name = Path(argv[0]).name.lower()
            if name.lower() in known_labels:
                continue
            if exe_name in known_bins and exe_name not in {"flatpak", "env"}:
                continue
            if len(argv) >= 3 and exe_name == "flatpak" and argv[1] == "run":
                if argv[2].lower() in known_flatpaks:
                    continue
                known_flatpaks.add(argv[2].lower())

            base_id = f"app-{_slug(desktop_file.stem)}"
            action_id = base_id
            suffix = 2
            while action_id in seen_ids:
                action_id = f"{base_id}-{suffix}"
                suffix += 1
            seen_ids.add(action_id)
            known_labels.add(name.lower())

            icon_val = entry.get("Icon", "").strip()
            icon = f"pack:{icon_val}" if icon_val else "material:apps"
            discovered.append(
                ActionConfig(
                    id=action_id,
                    label=name[:40],
                    icon=icon,
                    argv=argv,
                )
            )

    discovered.sort(key=lambda item: item.label.lower())
    return {item.id: item for item in discovered}


def merge_desktop_actions(actions: dict[str, ActionConfig]) -> None:
    """Merge discovered desktop applications into ``actions`` in place."""
    extra = discover_desktop_actions(actions)
    actions.update(extra)


_ICON_CACHE: dict[str, Path | None] = {}


def find_desktop_icon(name: str) -> Path | None:
    """Resolve a freedesktop icon name or safe path to an image file."""
    if not name or "\x00" in name or "\\" in name or ".." in name:
        return None
    if name in _ICON_CACHE:
        return _ICON_CACHE[name]

    roots = [r.resolve() for r in _icon_roots() if r.exists()]
    candidate_path = Path(name)
    if candidate_path.is_absolute():
        try:
            resolved = candidate_path.resolve()
        except OSError:
            _ICON_CACHE[name] = None
            return None
        if (
            resolved.is_file()
            and resolved.suffix.lower() in _ALLOWED_ICON_EXTS
            and any(resolved.is_relative_to(root) for root in roots)
        ):
            _ICON_CACHE[name] = resolved
            return resolved
        _ICON_CACHE[name] = None
        return None

    if "/" in name:
        _ICON_CACHE[name] = None
        return None

    size_dirs = (
        "hicolor/scalable/apps",
        "hicolor/256x256/apps",
        "hicolor/128x128/apps",
        "hicolor/64x64/apps",
        "hicolor/48x48/apps",
        "hicolor/512x512/apps",
    )
    exts = (".svg", ".png")
    for root in roots:
        for size_dir in size_dirs:
            for ext in exts:
                path = root / size_dir / f"{name}{ext}"
                if path.is_file():
                    _ICON_CACHE[name] = path
                    return path
        for ext in exts:
            direct = root / f"{name}{ext}"
            if direct.is_file():
                _ICON_CACHE[name] = direct
                return direct
        if name.lower().endswith((".svg", ".png")):
            direct_named = root / name
            if direct_named.is_file():
                _ICON_CACHE[name] = direct_named
                return direct_named

    _ICON_CACHE[name] = None
    return None
