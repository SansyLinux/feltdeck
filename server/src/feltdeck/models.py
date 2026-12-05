"""Pydantic data model for layouts, edits and protocol messages."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL_VERSION = 1


class Size(BaseModel):
    model_config = ConfigDict(extra="forbid")

    w: int = Field(ge=1, le=6)
    h: int = Field(ge=1, le=6)


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["button", "widget"]
    widget: str | None = None
    label: str = Field(default="", max_length=40)
    icon: str | None = None
    size: Size = Field(default_factory=lambda: Size(w=1, h=1))
    action: str | None = None
    confirm: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    components: list[Component] = Field(default_factory=list)


class AddComponentOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_component"]
    page_id: str
    component: Component
    index: int | None = None


class UpdateComponentOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["update_component"]
    id: str
    fields: dict[str, Any]


class MoveComponentOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["move_component"]
    id: str
    page_id: str
    index: int


class RemoveComponentOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_component"]
    id: str


class AddPageOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_page"]
    page: Page


class RemovePageOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_page"]
    id: str


EditOp = Annotated[
    Union[
        AddComponentOp,
        UpdateComponentOp,
        MoveComponentOp,
        RemoveComponentOp,
        AddPageOp,
        RemovePageOp,
    ],
    Field(discriminator="op"),
]


# --- Protocol envelopes and payloads -------------------------------------------------


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    v: int
    id: str | None = None
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class PairPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    device_name: str = "device"


class HelloPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    device_name: str = "device"


class EditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: int
    ops: list[EditOp]


class ActionRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str


class WidgetSubscribePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget: str


class WidgetUnsubscribePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget: str


class WidgetInputPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget: str
    data: dict[str, Any]
