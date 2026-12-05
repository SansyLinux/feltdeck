"""Widget base class and the generic state view contract.

A widget's ``state()`` returns one of these generic views:

- ``{"view": "text", "label": str, "value": str, "sub": str}``
- ``{"view": "gauge", "label": str, "value": int | float}``  (value is 0-100)
- ``{"view": "slider", "label": str, "value": int | float, "min": ..., "max": ...}``
- ``{"view": "buttons", "items": [...]}``
"""

from __future__ import annotations

from typing import Any


class Widget:
    """Base class for server-side widgets."""

    id: str = ""
    interval: float = 1.0

    def state(self) -> dict[str, Any]:
        """Return the current generic state view."""
        raise NotImplementedError

    def handle_input(self, data: dict[str, Any]) -> None:
        """Handle input from a subscribed client. Default is a no-op."""
        return None
