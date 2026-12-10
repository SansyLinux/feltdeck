//! Feltdeck server library.
//!
//! The crate is split into the same layers as the original Python server:
//! configuration, SQLite persistence, layout edits, desktop discovery, widgets,
//! the WebSocket protocol, the static web server and the terminal UI.

pub mod actions;
pub mod config;
pub mod desktop_apps;
pub mod http_server;
pub mod layout;
pub mod logging;
pub mod matugen;
pub mod models;
pub mod pairing;
pub mod store;
pub mod tui;
pub mod widgets;
pub mod ws_server;

pub const PROTOCOL_VERSION: i64 = 1;
