"""RAM usage widgets (gauge and scrolling graph)."""

from __future__ import annotations

from collections import deque
from typing import Any

import psutil

from .base import Widget
from .cpu import _parse_hz


class RamWidget(Widget):
    id = "ram"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        self._smoothed = float(psutil.virtual_memory().percent)

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        self._smoothed = self._smoothed * 0.78 + float(vm.percent) * 0.22
        used_gb = vm.used / (1024 ** 3)
        return {
            "view": "gauge",
            "label": "RAM",
            "icon": "ram",
            "value": round(self._smoothed, 1),
            "display": f"{used_gb:.1f}G",
        }


class RamGraphWidget(Widget):
    id = "ram_graph"
    interval = 1.0 / 30.0

    def __init__(self) -> None:
        self._history: deque[float] = deque([0.0] * 40, maxlen=40)

    def handle_input(self, data: dict[str, Any]) -> None:
        interval = _parse_hz(data)
        if interval is not None:
            self.interval = interval

    def state(self) -> dict[str, Any]:
        raw = psutil.virtual_memory().percent
        prev = self._history[-1] if self._history else raw
        pct = round(prev * 0.8 + raw * 0.2, 1)
        self._history.append(pct)
        return {
            "view": "graph",
            "label": "💾 RAM",
            "value": f"{round(pct)}%",
            "history": list(self._history),
            "min": 0,
            "max": 100,
        }
