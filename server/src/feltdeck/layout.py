"""Layout validation and edit operations."""

from __future__ import annotations

from .config import ActionConfig
from .models import (
    AddComponentOp,
    AddPageOp,
    Component,
    EditOp,
    MoveComponentOp,
    Page,
    RemoveComponentOp,
    RemovePageOp,
    Size,
    UpdateComponentOp,
)


class InvalidEdit(Exception):
    """Raised when an edit is malformed or violates layout rules."""


def seed_layout(actions: dict[str, ActionConfig]) -> list[Page]:
    """Build the first-run Home page."""
    components: list[Component] = [
        Component(
            id="clock",
            kind="widget",
            widget="clock",
            label="Clock",
            size=Size(w=2, h=1),
        ),
        Component(
            id="volume",
            kind="widget",
            widget="volume",
            label="Volume",
            size=Size(w=1, h=2),
        ),
    ]
    for action in actions.values():
        components.append(
            Component(
                id=f"action-{action.id}",
                kind="button",
                label=action.label,
                icon=action.icon,
                size=Size(w=1, h=1),
                action=action.id,
            )
        )
    components.extend(
        [
            Component(
                id="home-cpu",
                kind="widget",
                widget="cpu",
                label="CPU",
                size=Size(w=1, h=1),
            ),
            Component(
                id="home-ram",
                kind="widget",
                widget="ram",
                label="RAM",
                size=Size(w=1, h=1),
            ),
            Component(
                id="home-temp",
                kind="widget",
                widget="temp",
                label="Temp",
                size=Size(w=1, h=1),
            ),
            Component(
                id="cava",
                kind="widget",
                widget="cava",
                label="Audio",
                size=Size(w=4, h=1),
            ),
        ]
    )
    system_components: list[Component] = [
        Component(
            id="cpu",
            kind="widget",
            widget="cpu",
            label="🖥️ CPU",
            size=Size(w=1, h=1),
        ),
        Component(
            id="cpu-graph",
            kind="widget",
            widget="cpu_graph",
            label="🖥️ CPU",
            size=Size(w=2, h=1),
        ),
        Component(
            id="ram",
            kind="widget",
            widget="ram",
            label="💾 RAM",
            size=Size(w=1, h=1),
        ),
        Component(
            id="ram-graph",
            kind="widget",
            widget="ram_graph",
            label="💾 RAM",
            size=Size(w=2, h=1),
        ),
        Component(
            id="temp",
            kind="widget",
            widget="temp",
            label="🌡️ Temp",
            size=Size(w=1, h=1),
        ),
        Component(
            id="temp-graph",
            kind="widget",
            widget="temp_graph",
            label="🌡️ Temp",
            size=Size(w=2, h=1),
        ),
    ]
    return [
        Page(id="home", name="Home", components=components),
        Page(id="system", name="System", components=system_components),
    ]


def apply_edit(pages: list[Page], ops: list[EditOp]) -> list[Page]:
    """Validate and apply all ops to a copy; raise before anything is changed."""
    new_pages = [page.model_copy(deep=True) for page in pages]
    page_ids = {page.id for page in new_pages}
    component_ids = {comp.id for page in new_pages for comp in page.components}

    for op in ops:
        if isinstance(op, AddComponentOp):
            page = _find_page(new_pages, op.page_id)
            if op.component.id in component_ids:
                raise InvalidEdit(f"duplicate component id: {op.component.id}")
            index = len(page.components) if op.index is None else op.index
            if index < 0 or index > len(page.components):
                raise InvalidEdit(f"index out of range: {index}")
            page.components.insert(index, op.component)
            component_ids.add(op.component.id)

        elif isinstance(op, UpdateComponentOp):
            page, position = _find_component(new_pages, op.id)
            current = page.components[position]
            if "id" in op.fields and op.fields["id"] != current.id:
                raise InvalidEdit("component id cannot be changed")
            merged = {**current.model_dump(), **op.fields}
            try:
                updated = Component.model_validate(merged)
            except ValueError as exc:
                raise InvalidEdit(f"invalid component fields: {exc}") from exc
            page.components[position] = updated

        elif isinstance(op, MoveComponentOp):
            source_page, position = _find_component(new_pages, op.id)
            component = source_page.components.pop(position)
            target_page = _find_page(new_pages, op.page_id)
            if op.index < 0 or op.index > len(target_page.components):
                raise InvalidEdit(f"index out of range: {op.index}")
            target_page.components.insert(op.index, component)

        elif isinstance(op, RemoveComponentOp):
            page, position = _find_component(new_pages, op.id)
            page.components.pop(position)
            component_ids.discard(op.id)

        elif isinstance(op, AddPageOp):
            if op.page.id in page_ids:
                raise InvalidEdit(f"duplicate page id: {op.page.id}")
            for component in op.page.components:
                if component.id in component_ids:
                    raise InvalidEdit(f"duplicate component id: {component.id}")
                component_ids.add(component.id)
            page_ids.add(op.page.id)
            new_pages.append(op.page.model_copy(deep=True))

        elif isinstance(op, RemovePageOp):
            page = _find_page(new_pages, op.id)
            for component in page.components:
                component_ids.discard(component.id)
            new_pages.remove(page)
            page_ids.discard(op.id)

    return new_pages


def _find_page(pages: list[Page], page_id: str) -> Page:
    for page in pages:
        if page.id == page_id:
            return page
    raise InvalidEdit(f"unknown page: {page_id}")


def _find_component(pages: list[Page], component_id: str) -> tuple[Page, int]:
    for page in pages:
        for position, component in enumerate(page.components):
            if component.id == component_id:
                return page, position
    raise InvalidEdit(f"unknown component: {component_id}")
