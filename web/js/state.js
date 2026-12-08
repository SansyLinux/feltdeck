/* Snapshot store and local application of state.patch operations. */

let snapshot = null;
const listeners = new Set();

function emit() {
  for (const listener of listeners) {
    try {
      listener(snapshot);
    } catch (error) {
      console.error("state listener failed", error);
    }
  }
}

export function getSnapshot() {
  return snapshot;
}

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setSnapshot(payload) {
  if (!payload || typeof payload !== "object") return false;
  if (!Array.isArray(payload.pages)) return false;
  snapshot = {
    version: Number.isInteger(payload.version) ? payload.version : 0,
    pages: payload.pages,
    actions: Array.isArray(payload.actions) ? payload.actions : [],
    widgets: Array.isArray(payload.widgets) ? payload.widgets : [],
  };
  emit();
  return true;
}

function findPage(pages, pageId) {
  return pages.find((page) => page && page.id === pageId) || null;
}

function findComponent(pages, componentId) {
  for (const page of pages) {
    if (!page || !Array.isArray(page.components)) continue;
    const index = page.components.findIndex(
      (component) => component && component.id === componentId
    );
    if (index !== -1) return { page, index };
  }
  return null;
}

function applyOp(pages, op) {
  if (!op || typeof op !== "object") return false;

  if (op.op === "add_component") {
    const page = findPage(pages, op.page_id);
    if (!page || !op.component || typeof op.component.id !== "string") return false;
    if (!Array.isArray(page.components)) page.components = [];
    if (findComponent(pages, op.component.id)) return false;
    const index =
      Number.isInteger(op.index) && op.index >= 0 && op.index <= page.components.length
        ? op.index
        : page.components.length;
    page.components.splice(index, 0, op.component);
    return true;
  }

  if (op.op === "update_component") {
    const found = findComponent(pages, op.id);
    if (!found || !op.fields || typeof op.fields !== "object") return false;
    found.page.components[found.index] = {
      ...found.page.components[found.index],
      ...op.fields,
      id: found.page.components[found.index].id,
    };
    return true;
  }

  if (op.op === "move_component") {
    const found = findComponent(pages, op.id);
    const target = findPage(pages, op.page_id);
    if (!found || !target) return false;
    const [component] = found.page.components.splice(found.index, 1);
    if (!Array.isArray(target.components)) target.components = [];
    const index =
      Number.isInteger(op.index) && op.index >= 0 && op.index <= target.components.length
        ? op.index
        : target.components.length;
    target.components.splice(index, 0, component);
    return true;
  }

  if (op.op === "remove_component") {
    const found = findComponent(pages, op.id);
    if (!found) return false;
    found.page.components.splice(found.index, 1);
    return true;
  }

  if (op.op === "add_page") {
    if (!op.page || typeof op.page.id !== "string") return false;
    if (findPage(pages, op.page.id)) return false;
    const page = op.page;
    pages.push({
      ...page,
      components: Array.isArray(page.components) ? page.components : [],
    });
    return true;
  }

  if (op.op === "remove_page") {
    const index = pages.findIndex((page) => page && page.id === op.id);
    if (index === -1) return false;
    pages.splice(index, 1);
    return true;
  }

  return false;
}

/**
 * Apply a patch only when it directly follows our version.
 * Returns false when the caller should reconnect and resync.
 */
export function applyPatch(payload) {
  if (!snapshot || !payload || typeof payload !== "object") return false;
  if (!Number.isInteger(payload.version)) return false;
  if (payload.version !== snapshot.version + 1) return false;
  if (!Array.isArray(payload.ops)) return false;

  for (const op of payload.ops) {
    if (!applyOp(snapshot.pages, op)) return false;
  }
  snapshot.version = payload.version;
  emit();
  return true;
}
