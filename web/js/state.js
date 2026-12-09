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

const KNOWN_WIDGET_DEFAULTS = {
  clock: { label: "Clock", size: { w: 2, h: 1 } },
  volume: { label: "Volume", size: { w: 1, h: 2 } },
  cpu: { label: "CPU", size: { w: 1, h: 1 } },
  cpu_graph: { label: "CPU Graph", size: { w: 2, h: 1 } },
  ram: { label: "RAM", size: { w: 1, h: 1 } },
  ram_graph: { label: "RAM Graph", size: { w: 2, h: 1 } },
  temp: { label: "Temp", size: { w: 1, h: 1 } },
  temp_graph: { label: "Temp Graph", size: { w: 2, h: 1 } },
  cava: { label: "Audio", size: { w: 4, h: 1 } },
};

function formatWidgetLabel(widgetId) {
  if (typeof widgetId !== "string" || !widgetId.trim()) return "Widget";
  return widgetId
    .trim()
    .split(/[_-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function widgetDefaults(widgetId) {
  const key = typeof widgetId === "string" ? widgetId.trim() : "";
  if (key && Object.prototype.hasOwnProperty.call(KNOWN_WIDGET_DEFAULTS, key)) {
    const entry = KNOWN_WIDGET_DEFAULTS[key];
    return { label: entry.label, size: { w: entry.size.w, h: entry.size.h } };
  }
  return {
    label: formatWidgetLabel(key),
    size: { w: 1, h: 1 },
  };
}

export function uniqueComponentId(pages, prefix = "tile") {
  const used = new Set();
  if (Array.isArray(pages)) {
    for (const page of pages) {
      if (!page || !Array.isArray(page.components)) continue;
      for (const component of page.components) {
        if (component && typeof component.id === "string") {
          used.add(component.id);
        }
      }
    }
  }
  const base =
    String(prefix || "tile")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^-+|-+$/g, "") || "tile";
  let n = 1;
  while (used.has(`${base}-${n}`)) {
    n += 1;
  }
  return `${base}-${n}`;
}

function isDisconnectError(error) {
  if (!error) return false;
  if (error.code === "disconnected" || error.code === "unauthorized") return true;
  const msg = typeof error.message === "string" ? error.message : "";
  return msg === "not connected" || msg === "connection lost" || msg === "connection stopped";
}

export function createEditQueue(requestEditFn, callbacks = {}) {
  const queue = [];
  let inFlight = null;
  let draining = false;

  const pendingCount = () => (inFlight ? 1 : 0) + queue.length;
  const isPending = () => pendingCount() > 0;

  const notifyPending = () => {
    try {
      callbacks?.onPendingChange?.(pendingCount());
    } catch (error) {
      console.error("edit queue pending listener failed", error);
    }
  };

  function clear(reason = "cleared") {
    if (inFlight) {
      inFlight.cleared = true;
    }
    const dropped = queue.splice(0, queue.length);
    for (const item of dropped) {
      item.resolve({ cancelled: true, reason });
    }
    notifyPending();
  }

  async function drain() {
    if (draining) return;
    draining = true;
    try {
      while (queue.length > 0) {
        const current = queue.shift();
        inFlight = current;
        notifyPending();
        try {
          const baseVersion = getSnapshot()?.version;
          const result = await requestEditFn({
            base_version: baseVersion,
            ops: current.ops,
          });
          if (current.cleared) {
            current.resolve({ cancelled: true, reason: "cleared" });
            continue;
          }
          if (result && result.reason === "stale") {
            clear("stale");
            callbacks?.onRejected?.(result, current.ops);
            current.resolve(result);
          } else if (result && Number.isInteger(result.version) && !result.reason) {
            applyPatch({ version: result.version, ops: current.ops });
            callbacks?.onApplied?.(result, current.ops);
            current.resolve(result);
          } else if (result && result.reason) {
            clear(result.reason);
            callbacks?.onRejected?.(result, current.ops);
            current.resolve(result);
          } else {
            current.resolve(result);
          }
        } catch (error) {
          if (isDisconnectError(error)) {
            clear("disconnected");
          }
          callbacks?.onError?.(error, current.ops);
          current.reject(error);
        } finally {
          inFlight = null;
          notifyPending();
        }
      }
    } finally {
      draining = false;
    }
  }

  function enqueue(ops) {
    if (typeof requestEditFn !== "function") {
      return Promise.reject(new Error("requestEditFn is required"));
    }
    if (!Array.isArray(ops) || ops.length === 0) {
      return Promise.reject(new Error("ops must be a non-empty array"));
    }
    return new Promise((resolve, reject) => {
      queue.push({ ops, resolve, reject, cleared: false });
      notifyPending();
      drain();
    });
  }

  return {
    enqueue,
    clear,
    isPending,
    pendingCount,
  };
}
