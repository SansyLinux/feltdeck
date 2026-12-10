//! Protocol data models.
//!
//! These mirror `server/src/feltdeck/models.py`. JSON shapes, defaults and
//! validation rules intentionally match the Pydantic models so the existing web
//! client and the shared JSON schemas keep working unchanged.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const PROTOCOL_VERSION: i64 = 1;

fn default_label() -> String {
    String::new()
}

fn default_confirm() -> bool {
    false
}

fn default_config() -> Map<String, Value> {
    Map::new()
}

fn default_size() -> Size {
    Size { w: 1, h: 1 }
}

/// `1..=6` width/height pair.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Size {
    pub w: i64,
    pub h: i64,
}

impl Default for Size {
    fn default() -> Self {
        default_size()
    }
}

impl<'de> Deserialize<'de> for Size {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        #[derive(Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Raw {
            w: i64,
            h: i64,
        }
        let raw = Raw::deserialize(deserializer)?;
        if !(1..=6).contains(&raw.w) {
            return Err(serde::de::Error::custom("size.w must be between 1 and 6"));
        }
        if !(1..=6).contains(&raw.h) {
            return Err(serde::de::Error::custom("size.h must be between 1 and 6"));
        }
        Ok(Size { w: raw.w, h: raw.h })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ComponentKind {
    Button,
    Widget,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Component {
    pub id: String,
    pub kind: ComponentKind,
    pub widget: Option<String>,
    pub label: String,
    pub icon: Option<String>,
    pub size: Size,
    pub action: Option<String>,
    pub confirm: bool,
    pub config: Map<String, Value>,
}

impl Component {
    pub fn new(id: impl Into<String>, kind: ComponentKind) -> Self {
        Self {
            id: id.into(),
            kind,
            widget: None,
            label: default_label(),
            icon: None,
            size: default_size(),
            action: None,
            confirm: default_confirm(),
            config: default_config(),
        }
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.label.chars().count() > 40 {
            return Err("label must be at most 40 characters".to_string());
        }
        if !(1..=6).contains(&self.size.w) || !(1..=6).contains(&self.size.h) {
            return Err("size must be between 1 and 6".to_string());
        }
        Ok(())
    }
}

impl<'de> Deserialize<'de> for Component {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        #[derive(Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Raw {
            id: String,
            kind: ComponentKind,
            #[serde(default)]
            widget: Option<String>,
            #[serde(default)]
            label: String,
            #[serde(default)]
            icon: Option<String>,
            #[serde(default = "default_size")]
            size: Size,
            #[serde(default)]
            action: Option<String>,
            #[serde(default)]
            confirm: bool,
            #[serde(default = "default_config")]
            config: Map<String, Value>,
        }
        let raw = Raw::deserialize(deserializer)?;
        let component = Component {
            id: raw.id,
            kind: raw.kind,
            widget: raw.widget,
            label: raw.label,
            icon: raw.icon,
            size: raw.size,
            action: raw.action,
            confirm: raw.confirm,
            config: raw.config,
        };
        component.validate().map_err(serde::de::Error::custom)?;
        Ok(component)
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Page {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub components: Vec<Component>,
}

impl Page {
    pub fn new(id: impl Into<String>, name: impl Into<String>) -> Self {
        Self {
            id: id.into(),
            name: name.into(),
            components: Vec::new(),
        }
    }
}

/// A validated edit operation.
#[derive(Clone, Debug, PartialEq)]
pub enum EditOp {
    AddComponent {
        page_id: String,
        component: Component,
        index: Option<i64>,
    },
    UpdateComponent {
        id: String,
        fields: Map<String, Value>,
    },
    MoveComponent {
        id: String,
        page_id: String,
        index: i64,
    },
    RemoveComponent {
        id: String,
    },
    AddPage {
        page: Page,
    },
    RemovePage {
        id: String,
    },
}

fn object_keys_are(value: &Map<String, Value>, allowed: &[&str]) -> Result<(), String> {
    for key in value.keys() {
        if !allowed.contains(&key.as_str()) {
            return Err(format!("unexpected field: {key}"));
        }
    }
    Ok(())
}

fn required_str(value: &Map<String, Value>, key: &str) -> Result<String, String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| format!("missing or invalid field: {key}"))
}

fn required_i64(value: &Map<String, Value>, key: &str) -> Result<i64, String> {
    value
        .get(key)
        .and_then(Value::as_i64)
        .ok_or_else(|| format!("missing or invalid field: {key}"))
}

impl EditOp {
    pub fn from_value(value: &Value) -> Result<Self, String> {
        let obj = value
            .as_object()
            .ok_or_else(|| "edit op must be an object".to_string())?;
        let op = obj
            .get("op")
            .and_then(Value::as_str)
            .ok_or_else(|| "missing edit op".to_string())?;
        match op {
            "add_component" => {
                object_keys_are(obj, &["op", "page_id", "component", "index"])?;
                let page_id = required_str(obj, "page_id")?;
                let component_value = obj
                    .get("component")
                    .ok_or_else(|| "missing component".to_string())?;
                let component: Component = serde_json::from_value(component_value.clone())
                    .map_err(|err| format!("invalid component: {err}"))?;
                let index = match obj.get("index") {
                    None | Some(Value::Null) => None,
                    Some(value) => Some(
                        value
                            .as_i64()
                            .ok_or_else(|| "index must be an integer".to_string())?,
                    ),
                };
                Ok(EditOp::AddComponent {
                    page_id,
                    component,
                    index,
                })
            }
            "update_component" => {
                object_keys_are(obj, &["op", "id", "fields"])?;
                let id = required_str(obj, "id")?;
                let fields = obj
                    .get("fields")
                    .and_then(Value::as_object)
                    .cloned()
                    .ok_or_else(|| "fields must be an object".to_string())?;
                Ok(EditOp::UpdateComponent { id, fields })
            }
            "move_component" => {
                object_keys_are(obj, &["op", "id", "page_id", "index"])?;
                Ok(EditOp::MoveComponent {
                    id: required_str(obj, "id")?,
                    page_id: required_str(obj, "page_id")?,
                    index: required_i64(obj, "index")?,
                })
            }
            "remove_component" => {
                object_keys_are(obj, &["op", "id"])?;
                Ok(EditOp::RemoveComponent {
                    id: required_str(obj, "id")?,
                })
            }
            "add_page" => {
                object_keys_are(obj, &["op", "page"])?;
                let page_value = obj.get("page").ok_or_else(|| "missing page".to_string())?;
                let page: Page = serde_json::from_value(page_value.clone())
                    .map_err(|err| format!("invalid page: {err}"))?;
                Ok(EditOp::AddPage { page })
            }
            "remove_page" => {
                object_keys_are(obj, &["op", "id"])?;
                Ok(EditOp::RemovePage {
                    id: required_str(obj, "id")?,
                })
            }
            other => Err(format!("unknown edit op: {other}")),
        }
    }

    pub fn to_value(&self) -> Value {
        match self {
            EditOp::AddComponent {
                page_id,
                component,
                index,
            } => serde_json::json!({
                "op": "add_component",
                "page_id": page_id,
                "component": component,
                "index": index,
            }),
            EditOp::UpdateComponent { id, fields } => serde_json::json!({
                "op": "update_component",
                "id": id,
                "fields": fields,
            }),
            EditOp::MoveComponent { id, page_id, index } => serde_json::json!({
                "op": "move_component",
                "id": id,
                "page_id": page_id,
                "index": index,
            }),
            EditOp::RemoveComponent { id } => serde_json::json!({
                "op": "remove_component",
                "id": id,
            }),
            EditOp::AddPage { page } => serde_json::json!({
                "op": "add_page",
                "page": page,
            }),
            EditOp::RemovePage { id } => serde_json::json!({
                "op": "remove_page",
                "id": id,
            }),
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct EditPayload {
    pub base_version: i64,
    pub ops: Vec<EditOp>,
}

impl EditPayload {
    pub fn from_value(value: &Value) -> Result<Self, String> {
        let obj = value
            .as_object()
            .ok_or_else(|| "edit payload must be an object".to_string())?;
        object_keys_are(obj, &["base_version", "ops"])?;
        let base_version = required_i64(obj, "base_version")?;
        let ops_value = obj
            .get("ops")
            .and_then(Value::as_array)
            .ok_or_else(|| "ops must be an array".to_string())?;
        let mut ops = Vec::with_capacity(ops_value.len());
        for (index, op_value) in ops_value.iter().enumerate() {
            ops.push(EditOp::from_value(op_value).map_err(|err| format!("op {index}: {err}"))?);
        }
        Ok(EditPayload { base_version, ops })
    }
}

// --- Protocol payloads ---------------------------------------------------------------

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PairPayload {
    pub code: String,
    #[serde(default = "default_device_name")]
    pub device_name: String,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HelloPayload {
    pub token: String,
    #[serde(default = "default_device_name")]
    pub device_name: String,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ActionRunPayload {
    pub action: String,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WidgetSubscribePayload {
    pub widget: String,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WidgetUnsubscribePayload {
    pub widget: String,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WidgetInputPayload {
    pub widget: String,
    pub data: Map<String, Value>,
}

fn default_device_name() -> String {
    "device".to_string()
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Envelope {
    pub v: i64,
    #[serde(default)]
    pub id: Option<String>,
    #[serde(rename = "type")]
    pub message_type: String,
    #[serde(default = "default_config")]
    pub payload: Map<String, Value>,
}

/// Extract the request id only when it is a JSON string, matching the way the
/// Python server reports errors for partially-valid envelopes.
pub fn request_id_from_value(value: &Value) -> Option<String> {
    value.get("id").and_then(Value::as_str).map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn component_defaults_match_pydantic() {
        let component: Component =
            serde_json::from_value(serde_json::json!({"id": "x", "kind": "button"})).unwrap();
        assert_eq!(component.label, "");
        assert_eq!(component.size, Size { w: 1, h: 1 });
        assert!(!component.confirm);
        assert!(component.config.is_empty());
        let serialized = serde_json::to_value(&component).unwrap();
        assert_eq!(serialized["size"], serde_json::json!({"w": 1, "h": 1}));
        assert_eq!(serialized["widget"], Value::Null);
    }

    #[test]
    fn component_rejects_extra_fields() {
        let result: Result<Component, _> =
            serde_json::from_value(serde_json::json!({"id": "x", "kind": "button", "nope": 1}));
        assert!(result.is_err());
    }

    #[test]
    fn size_is_bounded() {
        let result: Result<Component, _> = serde_json::from_value(
            serde_json::json!({"id": "x", "kind": "button", "size": {"w": 7, "h": 1}}),
        );
        assert!(result.is_err());
    }

    #[test]
    fn edit_payload_parses_and_normalizes() {
        let value = serde_json::json!({
            "base_version": 2,
            "ops": [{
                "op": "add_component",
                "page_id": "home",
                "component": {"id": "b", "kind": "button"}
            }]
        });
        let payload = EditPayload::from_value(&value).unwrap();
        assert_eq!(payload.base_version, 2);
        assert_eq!(payload.ops.len(), 1);
        let normalized = payload.ops[0].to_value();
        assert_eq!(normalized["index"], Value::Null);
        assert_eq!(normalized["component"]["label"], "");
    }

    #[test]
    fn edit_rejects_unknown_fields() {
        let value = serde_json::json!({
            "base_version": 1,
            "ops": [{"op": "remove_page", "id": "home", "extra": true}]
        });
        assert!(EditPayload::from_value(&value).is_err());
    }
}
