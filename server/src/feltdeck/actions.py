"""Allowlisted action launching."""

from __future__ import annotations

import subprocess

from .config import ActionConfig


def launch(action: ActionConfig) -> tuple[bool, str | None]:
    """Start the configured argv without a shell. Returns (ok, error)."""
    if not action.argv:
        return False, "action has an empty argv"
    try:
        subprocess.Popen(
            list(action.argv),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, ValueError) as exc:
        return False, str(exc)
    return True, None
