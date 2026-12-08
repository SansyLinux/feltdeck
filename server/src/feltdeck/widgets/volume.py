"""Volume widget backed by PipeWire (wpctl) or PulseAudio (pactl)."""

from __future__ import annotations

import logging
import re
import subprocess
import time
from typing import Any

from .base import Widget

log = logging.getLogger(__name__)

_WPCTL_RE = re.compile(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)")
_PACTL_RE = re.compile(r"(\d+)%")


def _run(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _read_system_volume() -> int | None:
    out = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    if out:
        match = _WPCTL_RE.search(out)
        if match:
            return max(0, min(100, round(float(match.group(1)) * 100)))

    out = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    if out:
        match = _PACTL_RE.search(out)
        if match:
            return max(0, min(100, int(match.group(1))))

    return None


def _write_system_volume(level: int) -> None:
    clamped = max(0, min(100, int(level)))
    if _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped}%"]) is not None:
        return
    _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{clamped}%"])


class VolumeWidget(Widget):
    id = "volume"
    interval = 1.0

    def __init__(self) -> None:
        self._last_level = 50
        self._hold_until = 0.0

    def state(self) -> dict[str, Any]:
        if time.monotonic() >= self._hold_until:
            level = _read_system_volume()
            if level is not None:
                self._last_level = level
        return {
            "view": "slider",
            "label": "Volume",
            "value": self._last_level,
            "min": 0,
            "max": 100,
        }

    def handle_input(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict) or "value" not in data:
            return
        try:
            level = max(0, min(100, round(float(data["value"]))))
        except (TypeError, ValueError):
            log.debug("ignoring invalid volume input: %r", data.get("value"))
            return
        self._last_level = level
        self._hold_until = time.monotonic() + 1.0
        _write_system_volume(level)
