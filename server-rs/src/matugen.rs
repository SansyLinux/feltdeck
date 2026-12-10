//! Matugen palette discovery and Material 3 role normalisation.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use indexmap::IndexMap;
use serde_json::Value;

const SKIP_SEARCH_DIRS: &[&str] = &["yay", "pip", "uv", "node_modules", ".git", "__pycache__"];
const MATUGEN_EXTS: &[&str] = &["json", "css"];

pub fn matugen_colors_path() -> PathBuf {
    crate::config::home_dir().join(".local/state/serpantinum/qs_matugen_colors.json")
}

fn is_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64().map(|n| n != 0.0).unwrap_or(false),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn walk_matches(root: &Path, depth: usize, max_depth: usize, matches: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(root) else {
        return;
    };
    let mut dirs: Vec<PathBuf> = Vec::new();
    for entry in entries.filter_map(Result::ok) {
        let path = entry.path();
        let Ok(file_type) = entry.file_type() else {
            continue;
        };
        if file_type.is_dir() {
            let name = entry.file_name().to_string_lossy().to_string();
            if !SKIP_SEARCH_DIRS.contains(&name.as_str()) && depth < max_depth {
                dirs.push(path);
            }
            continue;
        }
        if !file_type.is_file() {
            continue;
        }
        let filename = entry.file_name().to_string_lossy().to_lowercase();
        let extension = path
            .extension()
            .map(|ext| ext.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        if filename.contains("matugen") && MATUGEN_EXTS.contains(&extension.as_str()) {
            matches.push(path);
        }
    }
    // os.walk's directory order is filesystem order; sorting makes the result
    // deterministic without changing the newest-first ordering applied below.
    dirs.sort();
    for dir in dirs {
        walk_matches(&dir, depth + 1, max_depth, matches);
    }
}

/// Find files with `matugen` in the filename under XDG config/state/cache dirs.
pub fn find_matugen_files(roots: Option<&[PathBuf]>, max_depth: usize) -> Vec<PathBuf> {
    let default_roots;
    let roots = match roots {
        Some(roots) => roots,
        None => {
            let home = crate::config::home_dir();
            default_roots = vec![
                home.join(".local/state"),
                home.join(".config"),
                home.join(".cache"),
            ];
            &default_roots
        }
    };
    let mut matches = Vec::new();
    for root in roots {
        if !root.is_dir() {
            continue;
        }
        walk_matches(root, 0, max_depth, &mut matches);
    }
    matches.sort_by(|left, right| {
        let left_time = fs::metadata(left)
            .and_then(|metadata| metadata.modified())
            .ok()
            .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        let right_time = fs::metadata(right)
            .and_then(|metadata| metadata.modified())
            .ok()
            .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        right_time.cmp(&left_time)
    });
    matches
}

fn is_hex(value: &str) -> bool {
    let length = value.chars().count();
    value.starts_with('#') && (length == 4 || length == 7)
}

/// Normalise Serpantinum or standard matugen JSON into a flat `{role: #hex}` map.
fn extract_hex_colors(raw: &Value) -> IndexMap<String, String> {
    let mut flat = IndexMap::new();
    let Some(object) = raw.as_object() else {
        return flat;
    };

    if let Some(colors) = object.get("colors").and_then(Value::as_object) {
        let mut mode = None;
        for key in ["dark", "default"] {
            if let Some(candidate) = colors.get(key).and_then(Value::as_object) {
                if !candidate.is_empty() {
                    mode = Some(candidate);
                    break;
                }
            }
        }
        let mode = mode.unwrap_or(colors);
        for (key, value) in mode {
            if let Some(inner) = value.as_object() {
                let mut chosen: Option<&Value> = None;
                for field in ["default", "hex", "color"] {
                    if let Some(candidate) = inner.get(field) {
                        if is_truthy(candidate) {
                            chosen = Some(candidate);
                            break;
                        }
                    }
                }
                if let Some(Value::String(text)) = chosen {
                    if text.starts_with('#') {
                        flat.insert(key.clone(), text.clone());
                    }
                }
            } else if let Value::String(text) = value {
                if text.starts_with('#') {
                    flat.insert(key.clone(), text.clone());
                }
            }
        }
        if !flat.is_empty() {
            return flat;
        }
    }

    for (key, value) in object {
        if let Value::String(text) = value {
            if is_hex(text) {
                flat.insert(key.clone(), text.clone());
            }
        }
    }
    flat
}

fn contrast_on(hex_color: &str, dark: &str, light: &str) -> String {
    let value = hex_color.trim_start_matches('#');
    if value.len() != 6 {
        return light.to_string();
    }
    let (Ok(r), Ok(g), Ok(b)) = (
        u8::from_str_radix(&value[0..2], 16),
        u8::from_str_radix(&value[2..4], 16),
        u8::from_str_radix(&value[4..6], 16),
    ) else {
        return light.to_string();
    };
    let luminance = (0.2126 * r as f64 + 0.7152 * g as f64 + 0.0722 * b as f64) / 255.0;
    if luminance > 0.45 {
        dark.to_string()
    } else {
        light.to_string()
    }
}

fn pick(flat: &IndexMap<String, String>, keys: &[&str], fallback: &str) -> String {
    for key in keys {
        if let Some(value) = flat.get(*key) {
            if is_hex(value) {
                return value.clone();
            }
        }
    }
    fallback.to_string()
}

/// Map a discovered matugen JSON file to Material 3 CSS role keys.
pub fn load_matugen_palette(path: Option<&Path>) -> IndexMap<&'static str, String> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    match path {
        Some(path) => candidates.push(path.to_path_buf()),
        None => {
            let preferred = matugen_colors_path();
            if preferred.is_file() {
                candidates.push(preferred);
            }
            for found in find_matugen_files(None, 4) {
                if found
                    .extension()
                    .map(|ext| ext.to_string_lossy().eq_ignore_ascii_case("json"))
                    .unwrap_or(false)
                    && !candidates.contains(&found)
                {
                    candidates.push(found);
                }
            }
        }
    }

    let mut flat = IndexMap::new();
    for candidate in candidates {
        if !candidate.is_file() {
            continue;
        }
        let Ok(text) = fs::read_to_string(&candidate) else {
            continue;
        };
        let Ok(raw) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        flat = extract_hex_colors(&raw);
        if !flat.is_empty() {
            break;
        }
    }
    if flat.is_empty() {
        return IndexMap::new();
    }

    let surface = pick(&flat, &["surface", "crust", "base"], "#11140f");
    let base = pick(&flat, &["surface_dim", "base", "crust"], "#0c0f0a");
    let mantle = pick(
        &flat,
        &["surface_container_low", "mantle", "surface0"],
        "#191d17",
    );
    let surface0 = pick(
        &flat,
        &["surface_container", "surface0", "mantle"],
        "#1d211b",
    );
    let surface1 = pick(
        &flat,
        &["surface_container_high", "surface1", "surface0"],
        "#272b25",
    );
    let surface2 = pick(
        &flat,
        &["surface_container_highest", "surface2", "surface1"],
        "#32362f",
    );
    let on_surface = pick(&flat, &["on_surface", "text", "overlay0"], "#e1e4da");
    let on_surface_var = pick(
        &flat,
        &["on_surface_variant", "subtext0", "text"],
        "#c3c8bc",
    );
    let outline = pick(&flat, &["outline", "subtext1", "subtext0"], "#8d9387");

    let primary = pick(&flat, &["primary", "blue", "mauve"], "#a7d394");
    let primary_cont = pick(
        &flat,
        &["primary_container", "sapphire", "surface2"],
        "#2a4f1f",
    );
    let secondary = pick(&flat, &["secondary", "green", "teal"], "#bccbb1");
    let secondary_cont = pick(
        &flat,
        &["secondary_container", "yellow", "surface1"],
        "#3d4b36",
    );
    let tertiary = pick(&flat, &["tertiary", "peach", "pink"], "#a0cfd1");
    let tertiary_cont = pick(
        &flat,
        &["tertiary_container", "pink", "surface2"],
        "#1e4e50",
    );
    let error = pick(&flat, &["error", "red"], "#ffb4ab");
    let error_cont = pick(&flat, &["error_container", "maroon"], "#93000a");

    let mut palette: IndexMap<&'static str, String> = IndexMap::new();
    palette.insert("primary", primary.clone());
    palette.insert("on-primary", contrast_on(&primary, &base, &on_surface));
    palette.insert("primary-container", primary_cont.clone());
    palette.insert(
        "on-primary-container",
        contrast_on(&primary_cont, &base, &on_surface),
    );
    palette.insert("secondary", secondary.clone());
    palette.insert("on-secondary", contrast_on(&secondary, &base, &on_surface));
    palette.insert("secondary-container", secondary_cont.clone());
    palette.insert(
        "on-secondary-container",
        contrast_on(&secondary_cont, &base, &on_surface),
    );
    palette.insert("tertiary", tertiary.clone());
    palette.insert("on-tertiary", contrast_on(&tertiary, &base, &on_surface));
    palette.insert("tertiary-container", tertiary_cont.clone());
    palette.insert(
        "on-tertiary-container",
        contrast_on(&tertiary_cont, &base, &on_surface),
    );
    palette.insert("surface", surface);
    palette.insert("surface-dim", base.clone());
    palette.insert("surface-container-lowest", base.clone());
    palette.insert("surface-container-low", mantle.clone());
    palette.insert("surface-container", surface0);
    palette.insert("surface-container-high", surface1);
    palette.insert("surface-container-highest", surface2.clone());
    palette.insert("on-surface", on_surface.clone());
    palette.insert("on-surface-variant", on_surface_var);
    palette.insert("outline", outline);
    palette.insert("outline-variant", surface2);
    palette.insert("error", error.clone());
    palette.insert("on-error", contrast_on(&error, &base, &on_surface));
    palette.insert("error-container", error_cont.clone());
    palette.insert(
        "on-error-container",
        contrast_on(&error_cont, &base, &on_surface),
    );
    palette.insert("inverse-surface", on_surface);
    palette.insert("inverse-on-surface", mantle);
    palette
}

pub fn palette_to_json(palette: &IndexMap<&'static str, String>) -> Value {
    let mut object = serde_json::Map::new();
    for (key, value) in palette {
        object.insert((*key).to_string(), Value::String(value.clone()));
    }
    Value::Object(object)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalises_standard_matugen_json() {
        let raw = serde_json::json!({
            "colors": {
                "dark": {
                    "primary": {"default": "#123456"},
                    "surface": {"default": "#111111"}
                }
            }
        });
        let flat = extract_hex_colors(&raw);
        assert_eq!(flat["primary"], "#123456");
        assert_eq!(flat["surface"], "#111111");
    }

    #[test]
    fn loads_palette_roles() {
        let root = tempfile::tempdir().unwrap();
        let target = root.path().join("matugen-colors.json");
        fs::write(
            &target,
            r##"{"colors":{"dark":{"primary":{"default":"#123456"},"surface":{"default":"#111111"}}}}"##,
        )
        .unwrap();
        let found = find_matugen_files(Some(&[root.path().to_path_buf()]), 4);
        assert_eq!(found, vec![target.clone()]);
        let palette = load_matugen_palette(Some(&target));
        assert_eq!(palette["primary"], "#123456");
        assert_eq!(palette["surface"], "#111111");
        assert!(palette.contains_key("on-primary"));
        assert!(palette.contains_key("surface-container-highest"));
    }
}
