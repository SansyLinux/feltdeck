"""Widget discovery and registry."""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any

from .base import Widget

_classes: dict[str, type[Widget]] = {}
_discovered = False


def discover() -> None:
    """Import every widget module and register Widget subclasses by id."""
    global _discovered
    if _discovered:
        return
    package = importlib.import_module("feltdeck.widgets")
    for info in pkgutil.iter_modules(package.__path__):
        if info.name in {"base", "registry"}:
            continue
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        for obj in vars(module).values():
            if (
                isinstance(obj, type)
                and issubclass(obj, Widget)
                and obj is not Widget
                and getattr(obj, "id", "")
            ):
                _classes[obj.id] = obj
    _discovered = True


def ids() -> list[str]:
    discover()
    return sorted(_classes)


def create(widget_id: str) -> Widget | None:
    discover()
    cls = _classes.get(widget_id)
    return cls() if cls is not None else None


def get_class(widget_id: str) -> type[Widget] | None:
    discover()
    return _classes.get(widget_id)


__all__ = ["discover", "ids", "create", "get_class"]
