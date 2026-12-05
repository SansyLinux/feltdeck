"""Generate JSON schemas for the shared protocol.

Run from ``feltdeck/server``::

    uv run python -m feltdeck.export_schema
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic.json_schema import models_json_schema

from .models import (
    ActionRunPayload,
    AddComponentOp,
    AddPageOp,
    Component,
    EditPayload,
    Envelope,
    HelloPayload,
    MoveComponentOp,
    Page,
    PairPayload,
    RemoveComponentOp,
    RemovePageOp,
    Size,
    UpdateComponentOp,
    WidgetInputPayload,
    WidgetSubscribePayload,
    WidgetUnsubscribePayload,
)

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"


def _write(path: Path, title: str, description: str, models: list[type]) -> None:
    _, schema = models_json_schema(
        [(model, "validation") for model in models],
        title=title,
        description=description,
    )
    schema["$schema"] = SCHEMA_DRAFT
    path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    root = Path(__file__).resolve().parents[3]
    out_dir = root / "shared" / "protocol"
    out_dir.mkdir(parents=True, exist_ok=True)

    _write(
        out_dir / "messages.schema.json",
        "Feltdeck protocol messages",
        "Envelope and client/server message payloads.",
        [
            Envelope,
            PairPayload,
            HelloPayload,
            EditPayload,
            ActionRunPayload,
            WidgetSubscribePayload,
            WidgetUnsubscribePayload,
            WidgetInputPayload,
        ],
    )
    _write(
        out_dir / "component.schema.json",
        "Feltdeck layout components and edits",
        "Layout entities and edit operations.",
        [
            Component,
            Page,
            Size,
            EditPayload,
            AddComponentOp,
            UpdateComponentOp,
            MoveComponentOp,
            RemoveComponentOp,
            AddPageOp,
            RemovePageOp,
        ],
    )


if __name__ == "__main__":
    main()
