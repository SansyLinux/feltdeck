"""CPU temperature widgets (gauge and scrolling graph)."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

import psutil

from .base import Widget
from .cpu import _parse_hz

_PREFERRED_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")


def _read_cpu_temp() -> float:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        temps = {}

    for chip in _PREFERRED_CHIPS:
        entries = temps.get(chip)
        if entries:
            return float(entries[0].current)

    for entries in temps.values():
        if entries:
            return float(entries[0].current)

    for path in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            raw = int(path.read_text("utf-8").strip())
            if raw > 0:
                return raw / 1000.0 if raw > 1000 else float(raw)
        except (OSError, ValueError):
            continue

    return 0.0


class TempWidget(Widget):
    id = "temp"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        self._smoothed = float(_read_cpu_temp())

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        raw = float(_read_cpu_temp())
        self._smoothed = self._smoothed * 0.78 + raw * 0.22
        temp = round(self._smoothed, 1)
        return {
            "view": "gauge",
            "label": "Temp",
            "icon": "temp",
            "value": max(0.0, min(100.0, temp)),
            "display": f"{round(temp)}°",
        }


class TempGraphWidget(Widget):
    id = "temp_graph"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        initial = round(_read_cpu_temp(), 1)
        self._history: deque[float] = deque([initial] * 40, maxlen=40)

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        raw = _read_cpu_temp()
        prev = self._history[-1] if self._history else raw
        temp = round(prev * 0.8 + raw * 0.2, 1)
        self._history.append(temp)
        return {
            "view": "graph",
            "label": "🌡️ Temp",
            "value": f"{round(temp)}°C",
            "history": list(self._history),
            "min": 20,
            "max": 100,
        }
