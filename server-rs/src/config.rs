//! Configuration loading, XDG-style paths and the first-run config file.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};

use indexmap::IndexMap;

pub const APP_NAME: &str = "feltdeck";

pub const DEFAULT_CONFIG_TOML: &str = r#"[server]
host = "0.0.0.0"
port = 8765
scheme = "ws"
web_port = 8766
web_dir = ""  # empty means <repo>/web

[actions.kitty]
label = "Kitty"
icon = "material:terminal"
argv = ["kitty"]

[actions.firefox]
label = "Firefox"
icon = "material:web"
argv = ["firefox"]

[actions.materialgram]
label = "Materialgram"
icon = "material:chat"
argv = ["materialgram"]

[actions.sober]
label = "Sober"
icon = "material:music_note"
argv = ["flatpak", "run", "org.vinegarhq.Sober"]

[actions.steam]
label = "Steam"
icon = "material:sports_esports"
argv = ["flatpak", "run", "com.valvesoftware.Steam"]

[actions.opencode]
label = "OpenCode"
icon = "material:code"
argv = ["flatpak", "run", "ai.opencode.opencode"]

[actions.antigravity]
label = "Antigravity"
icon = "material:code"
argv = ["/usr/bin/antigravity-ide"]

# TODO: fill flatpak app id
# [actions.youtube]
# label = "YouTube"
# icon = "material:smart_display"
# argv = ["flatpak", "run", "TODO"]

# TODO: fill flatpak app id
# [actions.geforce_infinity]
# label = "GeForce Infinity"
# icon = "material:cloud"
# argv = ["flatpak", "run", "TODO"]
"#;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActionConfig {
    pub id: String,
    pub label: String,
    pub icon: Option<String>,
    pub argv: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct Config {
    pub config_dir: PathBuf,
    pub data_dir: PathBuf,
    pub config_path: PathBuf,
    pub db_path: PathBuf,
    pub icons_dir: PathBuf,
    pub host: String,
    pub port: u16,
    pub scheme: String,
    pub web_port: u16,
    pub web_dir: PathBuf,
    pub actions: IndexMap<String, ActionConfig>,
}

impl Config {
    pub fn ws_base_url(&self) -> String {
        format!("{}://{}:{}", self.scheme, self.host, self.port)
    }
}

pub fn home_dir() -> PathBuf {
    env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/"))
}

fn expand_user(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    if text == "~" {
        return home_dir();
    }
    if let Some(rest) = text.strip_prefix("~/") {
        return home_dir().join(rest);
    }
    path.to_path_buf()
}

/// Default `<repo>/web`, resolved at build time from the crate location.
pub fn default_web_dir() -> PathBuf {
    let candidate = Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("web");
    fs::canonicalize(&candidate).unwrap_or(candidate)
}

fn dir_from_env(env_var: &str, default: PathBuf) -> PathBuf {
    match env::var_os(env_var) {
        Some(value) if !value.is_empty() => expand_user(Path::new(&value)),
        _ => default,
    }
}

fn server_integer(
    server: Option<&toml::value::Table>,
    key: &str,
    fallback: i64,
) -> Result<i64, String> {
    let Some(table) = server else {
        return Ok(fallback);
    };
    match table.get(key) {
        None => Ok(fallback),
        Some(value) => value
            .as_integer()
            .ok_or_else(|| format!("server.{key} must be an integer")),
    }
}

fn port_from_i64(value: i64, name: &str) -> Result<u16, String> {
    u16::try_from(value).map_err(|_| format!("{name} must be between 0 and 65535"))
}

/// Load configuration, creating directories and the default config on first run.
pub fn load_config(
    config_dir: Option<PathBuf>,
    data_dir: Option<PathBuf>,
) -> Result<Config, String> {
    let config_dir = match config_dir {
        Some(path) => expand_user(&path),
        None => dir_from_env(
            "FELTDECK_CONFIG_DIR",
            home_dir().join(".config").join(APP_NAME),
        ),
    };
    let data_dir = match data_dir {
        Some(path) => expand_user(&path),
        None => dir_from_env(
            "FELTDECK_DATA_DIR",
            home_dir().join(".local").join("share").join(APP_NAME),
        ),
    };

    let config_path = config_dir.join("config.toml");
    let db_path = data_dir.join("feltdeck.db");
    let icons_dir = data_dir.join("icons");

    fs::create_dir_all(&config_dir)
        .map_err(|err| format!("create {}: {err}", config_dir.display()))?;
    fs::create_dir_all(&data_dir).map_err(|err| format!("create {}: {err}", data_dir.display()))?;
    fs::create_dir_all(&icons_dir)
        .map_err(|err| format!("create {}: {err}", icons_dir.display()))?;

    if !config_path.exists() {
        fs::write(&config_path, DEFAULT_CONFIG_TOML)
            .map_err(|err| format!("write {}: {err}", config_path.display()))?;
    }

    let text = fs::read_to_string(&config_path)
        .map_err(|err| format!("read {}: {err}", config_path.display()))?;
    let document: toml::Value =
        toml::from_str(&text).map_err(|err| format!("parse {}: {err}", config_path.display()))?;

    let server = document.get("server").and_then(toml::Value::as_table);
    let host = server
        .and_then(|table| table.get("host"))
        .and_then(toml::Value::as_str)
        .unwrap_or("0.0.0.0")
        .to_string();
    let port = port_from_i64(server_integer(server, "port", 8765)?, "server.port")?;
    let scheme = server
        .and_then(|table| table.get("scheme"))
        .and_then(toml::Value::as_str)
        .unwrap_or("ws")
        .to_string();
    let web_port = port_from_i64(server_integer(server, "web_port", 8766)?, "server.web_port")?;
    let web_dir_value = server
        .and_then(|table| table.get("web_dir"))
        .and_then(toml::Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string();
    let web_dir = if web_dir_value.is_empty() {
        default_web_dir()
    } else {
        let path = expand_user(Path::new(&web_dir_value));
        if path.is_absolute() {
            path
        } else {
            config_dir.join(path)
        }
    };

    let mut actions: IndexMap<String, ActionConfig> = IndexMap::new();
    if let Some(action_table) = document.get("actions").and_then(toml::Value::as_table) {
        for (action_id, value) in action_table {
            let table = value
                .as_table()
                .ok_or_else(|| format!("action {action_id:?}: expected a table"))?;
            let argv = match table.get("argv") {
                None => Vec::new(),
                Some(value) => {
                    let argv_array = value.as_array().ok_or_else(|| {
                        format!("action {action_id:?}: argv must be a list of strings")
                    })?;
                    let mut argv = Vec::with_capacity(argv_array.len());
                    for item in argv_array {
                        let arg = item.as_str().ok_or_else(|| {
                            format!("action {action_id:?}: argv must be a list of strings")
                        })?;
                        argv.push(arg.to_string());
                    }
                    argv
                }
            };
            let label = table
                .get("label")
                .and_then(toml::Value::as_str)
                .unwrap_or(action_id)
                .to_string();
            let icon = table
                .get("icon")
                .and_then(toml::Value::as_str)
                .map(str::to_string);
            actions.insert(
                action_id.clone(),
                ActionConfig {
                    id: action_id.clone(),
                    label,
                    icon,
                    argv,
                },
            );
        }
    }

    Ok(Config {
        config_dir,
        data_dir,
        config_path,
        db_path,
        icons_dir,
        host,
        port,
        scheme,
        web_port,
        web_dir,
        actions,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_run_creates_defaults_and_parses_actions() {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        let config = load_config(Some(config_dir.clone()), Some(data_dir.clone())).unwrap();
        assert!(config.config_path.is_file());
        assert!(config.icons_dir.is_dir());
        assert_eq!(config.host, "0.0.0.0");
        assert_eq!(config.port, 8765);
        assert_eq!(config.web_port, 8766);
        assert_eq!(config.actions["kitty"].argv, vec!["kitty"]);
        // Config order is preserved.
        let ids: Vec<&str> = config.actions.keys().map(String::as_str).collect();
        assert_eq!(ids[0], "kitty");
        assert_eq!(ids[1], "firefox");
    }

    #[test]
    fn missing_argv_defaults_to_empty_like_python() {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        fs::create_dir_all(&config_dir).unwrap();
        fs::write(
            config_dir.join("config.toml"),
            "[actions.noargv]\nlabel = \"No argv\"\n",
        )
        .unwrap();
        let config = load_config(Some(config_dir), Some(data_dir)).unwrap();
        assert!(config.actions["noargv"].argv.is_empty());
    }

    #[test]
    fn non_string_argv_is_rejected() {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        fs::create_dir_all(&config_dir).unwrap();
        fs::write(
            config_dir.join("config.toml"),
            "[actions.bad]\nargv = [\"ok\", 3]\n",
        )
        .unwrap();
        assert!(load_config(Some(config_dir), Some(data_dir)).is_err());
    }

    #[test]
    fn relative_web_dir_is_relative_to_config_dir() {
        let root = tempfile::tempdir().unwrap();
        let config_dir = root.path().join("config");
        let data_dir = root.path().join("data");
        fs::create_dir_all(&config_dir).unwrap();
        fs::write(
            config_dir.join("config.toml"),
            "[server]\nweb_dir = \"site\"\n",
        )
        .unwrap();
        let config = load_config(Some(config_dir.clone()), Some(data_dir)).unwrap();
        assert_eq!(config.web_dir, config_dir.join("site"));
    }
}
