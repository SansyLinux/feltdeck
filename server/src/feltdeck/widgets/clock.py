"""Clock widget."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .base import Widget


class ClockWidget(Widget):
    id = "clock"
    interval = 1.0

    def state(self) -> dict[str, Any]:
        now = datetime.now()
        return {
            "view": "text",
            "label": "Clock",
            "value": now.strftime("%H:%M"),
            "sub": f"{now.strftime('%a')} {now.day} {now.strftime('%b')}",
        }
