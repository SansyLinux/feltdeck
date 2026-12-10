//! SQLite persistence for layouts and paired devices.
//!
//! The schema is byte-compatible with the Python server so an existing
//! `feltdeck.db` keeps working.

use std::path::Path;

use chrono::{SecondsFormat, Utc};
use rand::RngCore;
use rusqlite::{params, Connection};

use crate::models::{Component, Page};

pub type StoreResult<T> = Result<T, String>;

pub const SCHEMA: &str = r#"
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
"#;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Device {
    pub id: String,
    pub name: String,
    pub token: String,
    pub created_at: String,
    pub last_seen: Option<String>,
    pub revoked: bool,
}

fn now() -> String {
    Utc::now().to_rfc3339_opts(SecondsFormat::Secs, false)
}

fn token_hex() -> String {
    let mut bytes = [0u8; 8];
    rand::thread_rng().fill_bytes(&mut bytes);
    let mut out = String::with_capacity(16);
    for byte in bytes {
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

fn db_error(context: &str, err: rusqlite::Error) -> String {
    format!("{context}: {err}")
}

pub struct Store {
    pub path: std::path::PathBuf,
    conn: Connection,
}

impl Store {
    pub fn open(path: impl AsRef<Path>) -> StoreResult<Self> {
        let path = path.as_ref().to_path_buf();
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|err| format!("create {}: {err}", parent.display()))?;
        }
        let conn = Connection::open(&path).map_err(|err| db_error("open database", err))?;
        conn.execute_batch(SCHEMA)
            .map_err(|err| db_error("create schema", err))?;
        conn.execute(
            "INSERT INTO meta (version) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM meta)",
            [],
        )
        .map_err(|err| db_error("initialise meta", err))?;
        Ok(Self { path, conn })
    }

    pub fn memory() -> StoreResult<Self> {
        let conn =
            Connection::open_in_memory().map_err(|err| db_error("open memory database", err))?;
        conn.execute_batch(SCHEMA)
            .map_err(|err| db_error("create schema", err))?;
        conn.execute(
            "INSERT INTO meta (version) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM meta)",
            [],
        )
        .map_err(|err| db_error("initialise meta", err))?;
        Ok(Self {
            path: std::path::PathBuf::new(),
            conn,
        })
    }

    pub fn version(&self) -> StoreResult<i64> {
        let mut stmt = self
            .conn
            .prepare("SELECT version FROM meta LIMIT 1")
            .map_err(|err| db_error("read version", err))?;
        let mut rows = stmt
            .query([])
            .map_err(|err| db_error("read version", err))?;
        match rows.next().map_err(|err| db_error("read version", err))? {
            Some(row) => row
                .get::<_, i64>(0)
                .map_err(|err| db_error("read version", err)),
            None => Ok(0),
        }
    }

    pub fn load_layout(&self) -> StoreResult<(i64, Vec<Page>)> {
        let version = self.version()?;
        let mut stmt = self
            .conn
            .prepare("SELECT id, name FROM pages ORDER BY position ASC")
            .map_err(|err| db_error("read pages", err))?;
        let page_rows = stmt
            .query_map([], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            })
            .map_err(|err| db_error("read pages", err))?
            .collect::<Result<Vec<_>, _>>()
            .map_err(|err| db_error("read pages", err))?;

        let mut pages = Vec::with_capacity(page_rows.len());
        for (page_id, name) in page_rows {
            let mut component_stmt = self
                .conn
                .prepare("SELECT json FROM components WHERE page_id = ? ORDER BY position ASC")
                .map_err(|err| db_error("read components", err))?;
            let component_rows = component_stmt
                .query_map(params![page_id], |row| row.get::<_, String>(0))
                .map_err(|err| db_error("read components", err))?
                .collect::<Result<Vec<_>, _>>()
                .map_err(|err| db_error("read components", err))?;
            let mut components = Vec::with_capacity(component_rows.len());
            for json in component_rows {
                let component: Component = serde_json::from_str(&json)
                    .map_err(|err| format!("invalid component json in database: {err}"))?;
                components.push(component);
            }
            pages.push(Page {
                id: page_id,
                name,
                components,
            });
        }
        Ok((version, pages))
    }

    /// Replace the whole layout and bump the version in one transaction.
    pub fn save_layout(&mut self, version: i64, pages: &[Page]) -> StoreResult<()> {
        let tx = self
            .conn
            .transaction()
            .map_err(|err| db_error("begin transaction", err))?;
        tx.execute("DELETE FROM components", [])
            .map_err(|err| db_error("clear components", err))?;
        tx.execute("DELETE FROM pages", [])
            .map_err(|err| db_error("clear pages", err))?;
        for (page_position, page) in pages.iter().enumerate() {
            tx.execute(
                "INSERT INTO pages (id, name, position) VALUES (?, ?, ?)",
                params![page.id, page.name, page_position as i64],
            )
            .map_err(|err| db_error("insert page", err))?;
            for (component_position, component) in page.components.iter().enumerate() {
                let json = serde_json::to_string(component)
                    .map_err(|err| format!("serialise component: {err}"))?;
                tx.execute(
                    "INSERT INTO components (id, page_id, position, json) VALUES (?, ?, ?, ?)",
                    params![component.id, page.id, component_position as i64, json],
                )
                .map_err(|err| db_error("insert component", err))?;
            }
        }
        tx.execute("UPDATE meta SET version = ?", params![version])
            .map_err(|err| db_error("update version", err))?;
        tx.commit().map_err(|err| db_error("commit layout", err))
    }

    pub fn create_device(&self, name: &str, token: &str) -> StoreResult<Device> {
        let device_id = format!("dev_{}", token_hex());
        let created_at = now();
        self.conn
            .execute(
                "INSERT INTO devices (id, name, token, created_at, last_seen, revoked) \
                 VALUES (?, ?, ?, ?, NULL, 0)",
                params![device_id, name, token, created_at],
            )
            .map_err(|err| db_error("insert device", err))?;
        Ok(Device {
            id: device_id,
            name: name.to_string(),
            token: token.to_string(),
            created_at,
            last_seen: None,
            revoked: false,
        })
    }

    pub fn find_device_by_token(&self, token: &str) -> StoreResult<Option<Device>> {
        if token.is_empty() {
            return Ok(None);
        }
        let mut stmt = self
            .conn
            .prepare("SELECT * FROM devices WHERE token = ? AND revoked = 0")
            .map_err(|err| db_error("find device", err))?;
        let mut rows = stmt
            .query(params![token])
            .map_err(|err| db_error("find device", err))?;
        match rows.next().map_err(|err| db_error("find device", err))? {
            Some(row) => Ok(Some(device_from_row(row)?)),
            None => Ok(None),
        }
    }

    pub fn touch_device(&self, device_id: &str) -> StoreResult<()> {
        self.conn
            .execute(
                "UPDATE devices SET last_seen = ? WHERE id = ?",
                params![now(), device_id],
            )
            .map_err(|err| db_error("touch device", err))?;
        Ok(())
    }

    pub fn revoke_device(&self, device_id: &str) -> StoreResult<()> {
        self.conn
            .execute(
                "UPDATE devices SET revoked = 1 WHERE id = ?",
                params![device_id],
            )
            .map_err(|err| db_error("revoke device", err))?;
        Ok(())
    }

    pub fn devices(&self) -> StoreResult<Vec<Device>> {
        let mut stmt = self
            .conn
            .prepare("SELECT * FROM devices ORDER BY created_at")
            .map_err(|err| db_error("list devices", err))?;
        let rows = stmt
            .query_map([], |row| {
                Ok(Device {
                    id: row.get("id")?,
                    name: row.get("name")?,
                    token: row.get("token")?,
                    created_at: row.get("created_at")?,
                    last_seen: row.get("last_seen")?,
                    revoked: row.get::<_, i64>("revoked")? != 0,
                })
            })
            .map_err(|err| db_error("list devices", err))?
            .collect::<Result<Vec<_>, _>>()
            .map_err(|err| db_error("list devices", err))?;
        Ok(rows)
    }
}

fn device_from_row(row: &rusqlite::Row<'_>) -> StoreResult<Device> {
    Ok(Device {
        id: row.get("id").map_err(|err| db_error("device row", err))?,
        name: row.get("name").map_err(|err| db_error("device row", err))?,
        token: row
            .get("token")
            .map_err(|err| db_error("device row", err))?,
        created_at: row
            .get("created_at")
            .map_err(|err| db_error("device row", err))?,
        last_seen: row
            .get("last_seen")
            .map_err(|err| db_error("device row", err))?,
        revoked: row
            .get::<_, i64>("revoked")
            .map_err(|err| db_error("device row", err))?
            != 0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_layout_and_devices() {
        let mut store = Store::memory().unwrap();
        assert_eq!(store.version().unwrap(), 0);
        let page = Page::new("home", "Home");
        store.save_layout(3, std::slice::from_ref(&page)).unwrap();
        let (version, pages) = store.load_layout().unwrap();
        assert_eq!(version, 3);
        assert_eq!(pages, vec![page]);

        let device = store.create_device("phone", "token-1").unwrap();
        assert!(device.id.starts_with("dev_"));
        assert_eq!(
            store.find_device_by_token("token-1").unwrap(),
            Some(device.clone())
        );
        store.touch_device(&device.id).unwrap();
        store.revoke_device(&device.id).unwrap();
        assert!(store.find_device_by_token("token-1").unwrap().is_none());
        assert!(store.devices().unwrap()[0].revoked);
    }
}
