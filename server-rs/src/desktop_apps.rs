//! Discover installed Linux desktop applications and their icons.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use indexmap::IndexMap;

use crate::config::ActionConfig;

const FIELD_CODES: &[&str] = &[
    "%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m",
];
const ALLOWED_ICON_EXTS: &[&str] = &["svg", "png", "webp", "jpg", "jpeg"];

fn app_dirs() -> Vec<PathBuf> {
    let home = crate::config::home_dir();
    vec![
        home.join(".local/share/applications"),
        home.join(".local/share/flatpak/exports/share/applications"),
        PathBuf::from("/var/lib/flatpak/exports/share/applications"),
        PathBuf::from("/usr/local/share/applications"),
        PathBuf::from("/usr/share/applications"),
    ]
}

pub fn icon_roots() -> Vec<PathBuf> {
    let home = crate::config::home_dir();
    vec![
        home.join(".local/share/icons"),
        home.join(".local/share/flatpak/exports/share/icons"),
        PathBuf::from("/var/lib/flatpak/exports/share/icons"),
        PathBuf::from("/usr/share/icons"),
        PathBuf::from("/usr/share/pixmaps"),
    ]
}

fn clean_exec(exec_line: &str) -> Vec<String> {
    let Some(tokens) = shlex::split(exec_line) else {
        return Vec::new();
    };
    tokens
        .into_iter()
        .filter(|token| !FIELD_CODES.contains(&token.as_str()))
        .collect()
}

fn slug(text: &str) -> String {
    let lower = text.to_lowercase();
    let mut result = String::with_capacity(lower.len());
    let mut in_separator = false;
    for ch in lower.chars() {
        if ch.is_ascii_alphanumeric() {
            result.push(ch);
            in_separator = false;
        } else if !in_separator {
            result.push('-');
            in_separator = true;
        }
    }
    let trimmed = result.trim_matches('-').to_string();
    if trimmed.is_empty() {
        "app".to_string()
    } else {
        trimmed
    }
}

fn truncate_chars(text: &str, limit: usize) -> String {
    text.chars().take(limit).collect()
}

fn basename(value: &str) -> String {
    Path::new(value)
        .file_name()
        .map(|name| name.to_string_lossy().to_lowercase())
        .unwrap_or_else(|| value.to_lowercase())
}

/// Minimal INI parser for `[Desktop Entry]` files.
fn parse_desktop_entry(text: &str) -> Option<HashMap<String, String>> {
    let mut entries: HashMap<String, String> = HashMap::new();
    let mut in_desktop_entry = false;
    for raw_line in text.lines() {
        let line = raw_line.trim_end();
        let trimmed = line.trim_start();
        if trimmed.is_empty() || trimmed.starts_with('#') || trimmed.starts_with(';') {
            continue;
        }
        if trimmed.starts_with('[') && trimmed.ends_with(']') {
            in_desktop_entry = &trimmed[1..trimmed.len() - 1] == "Desktop Entry";
            continue;
        }
        if !in_desktop_entry {
            continue;
        }
        // Continuation lines are rare in .desktop files; keep the first part.
        if line.starts_with(' ') || line.starts_with('\t') {
            continue;
        }
        let delimiter = line.find('=').or_else(|| line.find(':'));
        let Some(delimiter) = delimiter else {
            continue;
        };
        let key = line[..delimiter].trim().to_lowercase();
        let value = line[delimiter + 1..].trim().to_string();
        entries.insert(key, value);
    }
    if entries.is_empty() {
        None
    } else {
        Some(entries)
    }
}

/// Return discovered desktop apps not already present in `existing`.
pub fn discover_desktop_actions(
    existing: &IndexMap<String, ActionConfig>,
) -> IndexMap<String, ActionConfig> {
    let mut known_labels: HashSet<String> = existing
        .values()
        .map(|action| action.label.trim().to_lowercase())
        .collect();
    let known_bins: HashSet<String> = existing
        .values()
        .filter(|action| !action.argv.is_empty())
        .map(|action| basename(&action.argv[0]))
        .collect();
    let mut known_flatpaks: HashSet<String> = existing
        .values()
        .filter(|action| {
            action.argv.len() >= 3
                && basename(&action.argv[0]) == "flatpak"
                && action.argv[1] == "run"
        })
        .map(|action| action.argv[2].to_lowercase())
        .collect();

    let mut discovered: Vec<ActionConfig> = Vec::new();
    let mut seen_ids: HashSet<String> = existing.keys().cloned().collect();

    for directory in app_dirs() {
        if !directory.is_dir() {
            continue;
        }
        let mut files: Vec<PathBuf> = match fs::read_dir(&directory) {
            Ok(entries) => entries
                .filter_map(Result::ok)
                .map(|entry| entry.path())
                .filter(|path| {
                    path.extension()
                        .map(|ext| ext == "desktop")
                        .unwrap_or(false)
                })
                .collect(),
            Err(_) => continue,
        };
        files.sort();
        for desktop_file in files {
            let Ok(text) = fs::read_to_string(&desktop_file) else {
                continue;
            };
            let Some(entry) = parse_desktop_entry(&text) else {
                continue;
            };
            let get = |key: &str| entry.get(key).map(|value| value.trim()).unwrap_or("");
            if get("type") != "Application" {
                continue;
            }
            if get("nodisplay").eq_ignore_ascii_case("true")
                || get("hidden").eq_ignore_ascii_case("true")
            {
                continue;
            }
            let name = get("name");
            let exec_line = get("exec");
            if name.is_empty() || exec_line.is_empty() {
                continue;
            }
            let argv = clean_exec(exec_line);
            if argv.is_empty() {
                continue;
            }
            let exe_name = basename(&argv[0]);
            if known_labels.contains(&name.to_lowercase()) {
                continue;
            }
            if known_bins.contains(&exe_name) && exe_name != "flatpak" && exe_name != "env" {
                continue;
            }
            if argv.len() >= 3 && exe_name == "flatpak" && argv[1] == "run" {
                let flatpak_id = argv[2].to_lowercase();
                if known_flatpaks.contains(&flatpak_id) {
                    continue;
                }
                known_flatpaks.insert(flatpak_id);
            }

            let stem = desktop_file
                .file_stem()
                .map(|stem| stem.to_string_lossy().to_string())
                .unwrap_or_default();
            let base_id = format!("app-{}", slug(&stem));
            let mut action_id = base_id.clone();
            let mut suffix = 2;
            while seen_ids.contains(&action_id) {
                action_id = format!("{base_id}-{suffix}");
                suffix += 1;
            }
            seen_ids.insert(action_id.clone());
            known_labels.insert(name.to_lowercase());

            let icon_value = get("icon");
            let icon = if icon_value.is_empty() {
                "material:apps".to_string()
            } else {
                format!("pack:{icon_value}")
            };
            discovered.push(ActionConfig {
                id: action_id,
                label: truncate_chars(name, 40),
                icon: Some(icon),
                argv,
            });
        }
    }

    discovered.sort_by_key(|action| action.label.to_lowercase());
    discovered
        .into_iter()
        .map(|action| (action.id.clone(), action))
        .collect()
}

/// Merge discovered desktop applications into `actions` in place.
pub fn merge_desktop_actions(actions: &mut IndexMap<String, ActionConfig>) {
    let extra = discover_desktop_actions(actions);
    for (id, action) in extra {
        actions.insert(id, action);
    }
}

fn icon_cache() -> &'static Mutex<HashMap<String, Option<PathBuf>>> {
    static CACHE: OnceLock<Mutex<HashMap<String, Option<PathBuf>>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

fn safe_file(root: &Path, candidate: &Path) -> Option<PathBuf> {
    if !candidate.is_file() {
        return None;
    }
    let resolved = fs::canonicalize(candidate).ok()?;
    if !resolved.starts_with(root) {
        return None;
    }
    Some(resolved)
}

/// Resolve a freedesktop icon name or safe path to an image file.
pub fn find_desktop_icon(name: &str) -> Option<PathBuf> {
    if name.is_empty() || name.contains('\0') || name.contains('\\') || name.contains("..") {
        return None;
    }
    {
        let cache = icon_cache().lock().expect("icon cache poisoned");
        if let Some(cached) = cache.get(name) {
            return cached.clone();
        }
    }

    let roots: Vec<PathBuf> = icon_roots()
        .into_iter()
        .filter(|root| root.exists())
        .filter_map(|root| fs::canonicalize(root).ok())
        .collect();

    let resolved = resolve_icon(name, &roots);
    icon_cache()
        .lock()
        .expect("icon cache poisoned")
        .insert(name.to_string(), resolved.clone());
    resolved
}

fn resolve_icon(name: &str, roots: &[PathBuf]) -> Option<PathBuf> {
    let candidate = Path::new(name);
    if candidate.is_absolute() {
        let resolved = fs::canonicalize(candidate).ok()?;
        let extension = resolved
            .extension()
            .map(|ext| ext.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        if !resolved.is_file() || !ALLOWED_ICON_EXTS.contains(&extension.as_str()) {
            return None;
        }
        if !roots.iter().any(|root| resolved.starts_with(root)) {
            return None;
        }
        return Some(resolved);
    }

    if name.contains('/') {
        return None;
    }

    let size_dirs = [
        "hicolor/scalable/apps",
        "hicolor/256x256/apps",
        "hicolor/128x128/apps",
        "hicolor/64x64/apps",
        "hicolor/48x48/apps",
        "hicolor/512x512/apps",
    ];
    for root in roots {
        for size_dir in size_dirs {
            for extension in ["svg", "png"] {
                let path = root.join(size_dir).join(format!("{name}.{extension}"));
                if let Some(found) = safe_file(root, &path) {
                    return Some(found);
                }
            }
        }
        for extension in ["svg", "png"] {
            let direct = root.join(format!("{name}.{extension}"));
            if let Some(found) = safe_file(root, &direct) {
                return Some(found);
            }
            // The set of allowed extensions is intentionally narrow here, matching
            // the Python reference behaviour.
        }
        let lower = name.to_lowercase();
        if lower.ends_with(".svg") || lower.ends_with(".png") {
            let direct_named = root.join(name);
            if let Some(found) = safe_file(root, &direct_named) {
                return Some(found);
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slug_and_field_codes() {
        assert_eq!(slug("Hello World!"), "hello-world");
        assert_eq!(slug("!!!"), "app");
        assert_eq!(
            clean_exec("kitty --class foo %f %U"),
            vec!["kitty", "--class", "foo"]
        );
    }

    #[test]
    fn parses_desktop_entry() {
        let text =
            "[Desktop Entry]\nType=Application\nName=Kitty\nExec=kitty %u\nNoDisplay=false\n";
        let entry = parse_desktop_entry(text).unwrap();
        assert_eq!(entry["type"], "Application");
        assert_eq!(entry["name"], "Kitty");
        assert_eq!(clean_exec(&entry["exec"]), vec!["kitty"]);
    }
}
