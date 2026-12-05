"""Device authentication.

Every token check must go through :func:`check_token` so token hashing can be
added here later without touching the websocket layer.
"""

from __future__ import annotations

from .store import Device, Store


def check_token(store: Store, token: str) -> Device | None:
    """Return the active device for *token*, or ``None`` if unknown/revoked."""
    if not token:
        return None
    return store.find_device_by_token(token)
