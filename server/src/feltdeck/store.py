"""SQLite persistence for layout and paired devices."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import Component, Page

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS components (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen TEXT,
    revoked INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(slots=True)
class Device:
    id: str
    name: str
    token: str
    created_at: str
    last_seen: str | None
    revoked: bool


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """Thin sqlite3 wrapper; all access happens on the server event loop thread."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT INTO meta (version) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM meta)")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # --- meta ------------------------------------------------------------------------

    @property
    def version(self) -> int:
        row = self.conn.execute("SELECT version FROM meta LIMIT 1").fetchone()
        return int(row["version"]) if row else 0

    # --- layout ----------------------------------------------------------------------

    def load_layout(self) -> tuple[int, list[Page]]:
        version = self.version
        page_rows = self.conn.execute(
            "SELECT id, name FROM pages ORDER BY position ASC"
        ).fetchall()
        pages: list[Page] = []
        for page_row in page_rows:
            component_rows = self.conn.execute(
                "SELECT json FROM components WHERE page_id = ? ORDER BY position ASC",
                (page_row["id"],),
            ).fetchall()
            components = [Component.model_validate_json(row["json"]) for row in component_rows]
            pages.append(Page(id=page_row["id"], name=page_row["name"], components=components))
        return version, pages

    def save_layout(self, version: int, pages: list[Page]) -> None:
        """Replace the whole layout and bump the version in one transaction."""
        with self.conn:
            self.conn.execute("DELETE FROM components")
            self.conn.execute("DELETE FROM pages")
            for page_pos, page in enumerate(pages):
                self.conn.execute(
                    "INSERT INTO pages (id, name, position) VALUES (?, ?, ?)",
                    (page.id, page.name, page_pos),
                )
                for comp_pos, component in enumerate(page.components):
                    self.conn.execute(
                        "INSERT INTO components (id, page_id, position, json) VALUES (?, ?, ?, ?)",
                        (
                            component.id,
                            page.id,
                            comp_pos,
                            component.model_dump_json(),
                        ),
                    )
            self.conn.execute("UPDATE meta SET version = ?", (version,))

    # --- devices ---------------------------------------------------------------------

    def create_device(self, name: str, token: str) -> Device:
        device_id = f"dev_{_token_hex()}"
        created_at = _now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO devices (id, name, token, created_at, last_seen, revoked) "
                "VALUES (?, ?, ?, ?, NULL, 0)",
                (device_id, name, token, created_at),
            )
        return Device(
            id=device_id,
            name=name,
            token=token,
            created_at=created_at,
            last_seen=None,
            revoked=False,
        )

    def find_device_by_token(self, token: str) -> Device | None:
        row = self.conn.execute(
            "SELECT * FROM devices WHERE token = ? AND revoked = 0", (token,)
        ).fetchone()
        return _device_from_row(row) if row else None

    def touch_device(self, device_id: str) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE devices SET last_seen = ? WHERE id = ?", (_now(), device_id)
            )

    def revoke_device(self, device_id: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE devices SET revoked = 1 WHERE id = ?", (device_id,))

    def devices(self) -> list[Device]:
        rows = self.conn.execute("SELECT * FROM devices ORDER BY created_at").fetchall()
        return [_device_from_row(row) for row in rows]


def _token_hex() -> str:
    import secrets

    return secrets.token_hex(8)


def _device_from_row(row: sqlite3.Row | dict[str, Any]) -> Device:
    return Device(
        id=row["id"],
        name=row["name"],
        token=row["token"],
        created_at=row["created_at"],
        last_seen=row["last_seen"],
        revoked=bool(row["revoked"]),
    )
