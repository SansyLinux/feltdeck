"""CPU usage widgets (gauge and scrolling graph)."""

from __future__ import annotations

from collections import deque
from typing import Any

import psutil

from .base import Widget

_MIN_HZ = 1
_MAX_HZ = 60


def _parse_hz(data: dict[str, Any]) -> float | None:
    if not isinstance(data, dict) or "hz" not in data:
        return None
    try:
        hz = int(round(float(data["hz"])))
    except (TypeError, ValueError):
        return None
    hz = max(_MIN_HZ, min(_MAX_HZ, hz))
    return 1.0 / hz


class CpuWidget(Widget):
    id = "cpu"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        self._smoothed = float(psutil.cpu_percent(interval=None))

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        raw = float(psutil.cpu_percent(interval=None))
        self._smoothed = self._smoothed * 0.78 + raw * 0.22
        pct = round(self._smoothed, 1)
        return {
            "view": "gauge",
            "label": "CPU",
            "icon": "cpu",
            "value": pct,
            "display": f"{round(pct)}%",
        }


class CpuGraphWidget(Widget):
    id = "cpu_graph"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)
        self._history: deque[float] = deque([0.0] * 40, maxlen=40)

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        raw = psutil.cpu_percent(interval=None)
        prev = self._history[-1] if self._history else raw
        pct = round(prev * 0.8 + raw * 0.2, 1)
        self._history.append(pct)
        return {
            "view": "graph",
            "label": "🖥️ CPU",
            "value": f"{round(pct)}%",
            "history": list(self._history),
            "min": 0,
            "max": 100,
        }
