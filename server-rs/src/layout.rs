//! Layout validation and transactional edit operations.

use std::collections::HashSet;

use crate::models::{Component, EditOp, Page};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InvalidEdit(pub String);

impl std::fmt::Display for InvalidEdit {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for InvalidEdit {}

/// The first-run layout: one blank Home page.
pub fn seed_layout() -> Vec<Page> {
    vec![Page::new("home", "Home")]
}

fn find_page(pages: &[Page], page_id: &str) -> Result<usize, InvalidEdit> {
    pages
        .iter()
        .position(|page| page.id == page_id)
        .ok_or_else(|| InvalidEdit(format!("unknown page: {page_id}")))
}

fn find_component(pages: &[Page], component_id: &str) -> Result<(usize, usize), InvalidEdit> {
    for (page_index, page) in pages.iter().enumerate() {
        if let Some(position) = page
            .components
            .iter()
            .position(|component| component.id == component_id)
        {
            return Ok((page_index, position));
        }
    }
    Err(InvalidEdit(format!("unknown component: {component_id}")))
}

fn insert_component(page: &mut Page, index: i64, component: Component) -> Result<(), InvalidEdit> {
    if index < 0 || index as usize > page.components.len() {
        return Err(InvalidEdit(format!("index out of range: {index}")));
    }
    page.components.insert(index as usize, component);
    Ok(())
}

/// Validate and apply all ops to a copy; return an error before changing
/// anything if any op is invalid.
pub fn apply_edit(pages: &[Page], ops: &[EditOp]) -> Result<Vec<Page>, InvalidEdit> {
    let mut new_pages = pages.to_vec();
    let mut page_ids: HashSet<String> = new_pages.iter().map(|page| page.id.clone()).collect();
    let mut component_ids: HashSet<String> = new_pages
        .iter()
        .flat_map(|page| page.components.iter().map(|component| component.id.clone()))
        .collect();

    for op in ops {
        match op {
            EditOp::AddComponent {
                page_id,
                component,
                index,
            } => {
                let page_index = find_page(&new_pages, page_id)?;
                if component_ids.contains(&component.id) {
                    return Err(InvalidEdit(format!(
                        "duplicate component id: {}",
                        component.id
                    )));
                }
                let target = index.unwrap_or(new_pages[page_index].components.len() as i64);
                insert_component(&mut new_pages[page_index], target, component.clone())?;
                component_ids.insert(component.id.clone());
            }
            EditOp::UpdateComponent { id, fields } => {
                let (page_index, position) = find_component(&new_pages, id)?;
                let current = &new_pages[page_index].components[position];
                if let Some(new_id) = fields.get("id").and_then(serde_json::Value::as_str) {
                    if new_id != current.id {
                        return Err(InvalidEdit("component id cannot be changed".to_string()));
                    }
                }
                let mut merged = serde_json::to_value(current)
                    .map_err(|err| InvalidEdit(format!("invalid component fields: {err}")))?;
                let merged_object = merged
                    .as_object_mut()
                    .ok_or_else(|| InvalidEdit("invalid component fields".to_string()))?;
                for (key, value) in fields {
                    merged_object.insert(key.clone(), value.clone());
                }
                let updated: Component = serde_json::from_value(merged)
                    .map_err(|err| InvalidEdit(format!("invalid component fields: {err}")))?;
                new_pages[page_index].components[position] = updated;
            }
            EditOp::MoveComponent { id, page_id, index } => {
                let (source_page, position) = find_component(&new_pages, id)?;
                let component = new_pages[source_page].components.remove(position);
                let target_page = find_page(&new_pages, page_id)?;
                let target_len = new_pages[target_page].components.len();
                if *index < 0 || *index as usize > target_len {
                    return Err(InvalidEdit(format!("index out of range: {index}")));
                }
                new_pages[target_page]
                    .components
                    .insert(*index as usize, component);
            }
            EditOp::RemoveComponent { id } => {
                let (page_index, position) = find_component(&new_pages, id)?;
                new_pages[page_index].components.remove(position);
                component_ids.remove(id);
            }
            EditOp::AddPage { page } => {
                if page_ids.contains(&page.id) {
                    return Err(InvalidEdit(format!("duplicate page id: {}", page.id)));
                }
                for component in &page.components {
                    if component_ids.contains(&component.id) {
                        return Err(InvalidEdit(format!(
                            "duplicate component id: {}",
                            component.id
                        )));
                    }
                    component_ids.insert(component.id.clone());
                }
                page_ids.insert(page.id.clone());
                new_pages.push(page.clone());
            }
            EditOp::RemovePage { id } => {
                let page_index = find_page(&new_pages, id)?;
                for component in &new_pages[page_index].components {
                    component_ids.remove(&component.id);
                }
                new_pages.remove(page_index);
                page_ids.remove(id);
            }
        }
    }

    Ok(new_pages)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ComponentKind, Size};
    use serde_json::json;

    fn button(id: &str) -> Component {
        Component::new(id, ComponentKind::Button)
    }

    #[test]
    fn seed_is_one_blank_page() {
        let pages = seed_layout();
        assert_eq!(pages.len(), 1);
        assert_eq!(pages[0].id, "home");
        assert_eq!(pages[0].name, "Home");
        assert!(pages[0].components.is_empty());
    }

    #[test]
    fn applies_add_update_move_remove() {
        let pages = seed_layout();
        let ops = vec![
            EditOp::AddComponent {
                page_id: "home".into(),
                component: button("a"),
                index: None,
            },
            EditOp::AddComponent {
                page_id: "home".into(),
                component: button("b"),
                index: Some(0),
            },
            EditOp::UpdateComponent {
                id: "a".into(),
                fields: json!({"label": "A", "size": {"w": 2, "h": 1}})
                    .as_object()
                    .unwrap()
                    .clone(),
            },
            EditOp::MoveComponent {
                id: "a".into(),
                page_id: "home".into(),
                index: 0,
            },
            EditOp::RemoveComponent { id: "b".into() },
        ];
        let edited = apply_edit(&pages, &ops).unwrap();
        let components = &edited[0].components;
        assert_eq!(components.len(), 1);
        assert_eq!(components[0].id, "a");
        assert_eq!(components[0].label, "A");
        assert_eq!(components[0].size, Size { w: 2, h: 1 });
        // Original is untouched.
        assert!(pages[0].components.is_empty());
    }

    #[test]
    fn duplicate_ids_and_bad_indexes_are_rejected() {
        let pages = seed_layout();
        let duplicate = vec![
            EditOp::AddComponent {
                page_id: "home".into(),
                component: button("a"),
                index: None,
            },
            EditOp::AddComponent {
                page_id: "home".into(),
                component: button("a"),
                index: None,
            },
        ];
        assert!(apply_edit(&pages, &duplicate).is_err());

        let bad_index = vec![EditOp::AddComponent {
            page_id: "home".into(),
            component: button("a"),
            index: Some(4),
        }];
        assert!(apply_edit(&pages, &bad_index).is_err());

        let bad_page = vec![EditOp::AddComponent {
            page_id: "missing".into(),
            component: button("a"),
            index: None,
        }];
        assert!(apply_edit(&pages, &bad_page).is_err());
    }

    #[test]
    fn update_cannot_change_id() {
        let pages = seed_layout();
        let base = apply_edit(
            &pages,
            &[EditOp::AddComponent {
                page_id: "home".into(),
                component: button("a"),
                index: None,
            }],
        )
        .unwrap();
        let result = apply_edit(
            &base,
            &[EditOp::UpdateComponent {
                id: "a".into(),
                fields: json!({"id": "b"}).as_object().unwrap().clone(),
            }],
        );
        assert!(result.is_err());
    }

    #[test]
    fn pages_can_be_added_and_removed() {
        let pages = seed_layout();
        let added = apply_edit(
            &pages,
            &[EditOp::AddPage {
                page: Page::new("system", "System"),
            }],
        )
        .unwrap();
        assert_eq!(added.len(), 2);
        let removed = apply_edit(&added, &[EditOp::RemovePage { id: "home".into() }]).unwrap();
        assert_eq!(removed.len(), 1);
        assert_eq!(removed[0].id, "system");
    }
}
