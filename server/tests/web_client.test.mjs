import test from "node:test";
import assert from "node:assert/strict";

import {
  componentSpan,
  simulateDensePack,
  chooseGridLayout,
  renderPage,
  layoutGrid,
  observeGridLayout,
} from "../../web/js/grid.js";
import {
  NO_COOLDOWN_KEY,
  DEFAULT_REPEAT_MS,
  readNoCooldown,
  writeNoCooldown,
  createPressGate,
  setupSettingsUI,
} from "../../web/js/settings.js";
import * as state from "../../web/js/state.js";
import { resolveAppIconPath, createIcon } from "../../web/js/icons.js";
import {
  clampSpan,
  truncateLabel,
  buildPaletteItems,
  computeReorderTarget,
  setupEditorUI,
} from "../../web/js/editor.js";

// --- minimal DOM / browser test helpers --------------------------------------

function makeClassList(el) {
  const set = new Set();
  return {
    add(...names) {
      for (const n of names) set.add(n);
      el.className = [...set].join(" ");
    },
    remove(...names) {
      for (const n of names) set.delete(n);
      el.className = [...set].join(" ");
    },
    contains(name) {
      return set.has(name);
    },
    toggle(name, force) {
      const next = force === undefined ? !set.has(name) : Boolean(force);
      if (next) set.add(name);
      else set.delete(name);
      el.className = [...set].join(" ");
      return next;
    },
    _syncFromString(str) {
      set.clear();
      for (const part of String(str || "").split(/\s+/).filter(Boolean)) {
        set.add(part);
      }
    },
  };
}

function makeStyle() {
  const props = new Map();
  return new Proxy(
    {
      setProperty(k, v) {
        props.set(k, String(v));
      },
      getPropertyValue(k) {
        return props.get(k) || "";
      },
      removeProperty(k) {
        props.delete(k);
      },
    },
    {
      get(target, prop) {
        if (prop in target) return target[prop];
        return props.get(String(prop)) || "";
      },
      set(target, prop, value) {
        if (prop in target) {
          target[prop] = value;
          return true;
        }
        props.set(String(prop), String(value));
        return true;
      },
    }
  );
}

function makeElement(tagName, { id = "", namespace = null } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  let innerHtmlCalls = 0;

  const el = {
    tagName: String(tagName).toUpperCase(),
    namespaceURI: namespace,
    id,
    children: [],
    parentNode: null,
    dataset: {},
    style: makeStyle(),
    hidden: false,
    open: false,
    value: "",
    type: "",
    role: "",
    min: "",
    max: "",
    clientWidth: 0,
    clientHeight: 0,
    offsetWidth: 0,
    _textContent: "",
    _rect: { top: 0, left: 0, width: 0, height: 0 },
    _className: "",
    focused: false,

    get className() {
      return el._className;
    },
    set className(val) {
      el._className = String(val || "");
      el.classList._syncFromString(el._className);
    },
    get textContent() {
      return el._textContent;
    },
    set textContent(val) {
      el._textContent = String(val == null ? "" : val);
    },
    get innerHTML() {
      return "";
    },
    set innerHTML(_v) {
      innerHtmlCalls += 1;
      throw new Error("innerHTML must never be used");
    },
    get _innerHtmlCalls() {
      return innerHtmlCalls;
    },

    setAttribute(name, value) {
      const s = String(value);
      attrs.set(name, s);
      if (name === "open") el.open = true;
      if (name === "role") el.role = s;
    },
    getAttribute(name) {
      if (name === "open") return el.open ? "" : null;
      return attrs.has(name) ? attrs.get(name) : null;
    },
    removeAttribute(name) {
      attrs.delete(name);
      if (name === "open") el.open = false;
    },
    hasAttribute(name) {
      if (name === "open") return el.open;
      return attrs.has(name);
    },
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        if (n.parentNode && n.parentNode.children) {
          n.parentNode.children = n.parentNode.children.filter((c) => c !== n);
        }
        n.parentNode = el;
        el.children.push(n);
      }
    },
    replaceChildren(...nodes) {
      for (const c of el.children) c.parentNode = null;
      el.children = [];
      el.append(...nodes);
    },
    remove() {
      if (el.parentNode && Array.isArray(el.parentNode.children)) {
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
      }
      el.parentNode = null;
    },
    replaceWith(...nodes) {
      const parent = el.parentNode;
      if (!parent || !Array.isArray(parent.children)) return;
      const idx = parent.children.indexOf(el);
      if (idx === -1) return;
      el.parentNode = null;
      const inserted = nodes.filter(Boolean);
      for (const n of inserted) {
        if (n.parentNode && Array.isArray(n.parentNode.children)) {
          n.parentNode.children = n.parentNode.children.filter((c) => c !== n);
        }
        n.parentNode = parent;
      }
      parent.children.splice(idx, 1, ...inserted);
    },
    cloneNode(deep = false) {
      const copy = makeElement(el.tagName, { id: el.id, namespace: el.namespaceURI });
      copy.className = el.className;
      copy.textContent = el.textContent;
      copy.dataset = { ...el.dataset };
      copy.hidden = el.hidden;
      for (const [k, v] of attrs.entries()) copy.setAttribute(k, v);
      if (deep) {
        for (const child of el.children) {
          if (typeof child.cloneNode === "function") copy.append(child.cloneNode(true));
        }
      }
      return copy;
    },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === el) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    focus() {
      el.focused = true;
      if (globalThis.document) globalThis.document.activeElement = el;
    },
    showModal() {
      el.open = true;
      attrs.set("open", "");
    },
    close() {
      el.open = false;
      attrs.delete("open");
    },
    getBoundingClientRect() {
      return el._rect;
    },
    setPointerCapture() {},
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      const ev = {
        type: event.type,
        target: event.target || el,
        currentTarget: el,
        defaultPrevented: false,
        pointerType: event.pointerType || "touch",
        button: event.button ?? 0,
        pointerId: event.pointerId ?? 1,
        preventDefault() {
          this.defaultPrevented = true;
        },
        ...event,
      };
      for (const fn of [...(listeners.get(ev.type) || [])]) {
        fn(ev);
      }
      return !ev.defaultPrevented;
    },
    click() {
      el.dispatchEvent({ type: "click", target: el });
    },
  };

  el.classList = makeClassList(el);
  return el;
}

function makeMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(k) {
      return map.has(k) ? map.get(k) : null;
    },
    setItem(k, v) {
      map.set(String(k), String(v));
    },
    removeItem(k) {
      map.delete(k);
    },
    _map: map,
  };
}

function makeSeedComponents() {
  return [
    { id: "clock", kind: "widget", widget: "clock", label: "Clock", size: { w: 2, h: 1 } },
    { id: "btn-1", kind: "button", label: "Terminal", icon: "material:terminal", size: { w: 1, h: 1 }, action: "kitty" },
    { id: "btn-2", kind: "button", label: "Browser", icon: "material:web", size: { w: 1, h: 1 }, action: "browser" },
    { id: "btn-3", kind: "button", label: "Chat", icon: "material:chat", size: { w: 1, h: 1 }, action: "chat" },
    { id: "btn-4", kind: "button", label: "Code", icon: "material:code", size: { w: 1, h: 1 }, action: "code" },
    { id: "btn-5", kind: "button", label: "Files", icon: "material:folder", size: { w: 1, h: 1 }, action: "files" },
    { id: "btn-6", kind: "button", label: "Music", icon: "material:music_note", size: { w: 1, h: 1 }, action: "music" },
  ];
}

function makeManyButtons(count) {
  return Array.from({ length: count }, (_, i) => ({
    id: `tile-${i + 1}`,
    kind: "button",
    label: `App ${i + 1}`,
    icon: "material:apps",
    size: { w: 1, h: 1 },
    action: `act-${i + 1}`,
  }));
}

// =============================================================================
// 1. R1: web/js/grid.js — componentSpan, simulateDensePack, chooseGridLayout
// =============================================================================

test("componentSpan clamps missing, non-integer, and out-of-range spans to [1, 6]", () => {
  assert.deepEqual(componentSpan(null), { w: 1, h: 1 });
  assert.deepEqual(componentSpan({}), { w: 1, h: 1 });
  assert.deepEqual(componentSpan({ size: { w: 0, h: -3 } }), { w: 1, h: 1 });
  assert.deepEqual(componentSpan({ size: { w: 9, h: 12 } }), { w: 6, h: 6 });
  assert.deepEqual(componentSpan({ size: { w: "2", h: 1.5 } }), { w: 1, h: 1 });
  assert.deepEqual(componentSpan({ size: { w: 4, h: 2 } }), { w: 4, h: 2 });
});

test("simulateDensePack packs spans accurately and counts clamped wide spans", () => {
  assert.deepEqual(simulateDensePack([], 4), { rows: 1, filledCells: 0, clampedCount: 0 });

  const seedSpans = makeSeedComponents().map(componentSpan);
  assert.deepEqual(simulateDensePack(seedSpans, 2), { rows: 4, filledCells: 8, clampedCount: 0 });
  assert.deepEqual(simulateDensePack(seedSpans, 4), { rows: 2, filledCells: 8, clampedCount: 0 });

  // Dense fill: 1x2 at col 0, then 1x1 fills (0, 1) and (1, 1)
  const dense = simulateDensePack(
    [
      { w: 1, h: 2 },
      { w: 1, h: 1 },
      { w: 1, h: 1 },
    ],
    2
  );
  assert.deepEqual(dense, { rows: 2, filledCells: 4, clampedCount: 0 });

  // Wide span w=4 on cols=2 clamps to ew=2 and increments clampedCount
  const clamped = simulateDensePack([{ w: 4, h: 1 }, { w: 1, h: 1 }], 2);
  assert.deepEqual(clamped, { rows: 2, filledCells: 3, clampedCount: 1 });
});

test("chooseGridLayout fills width cleanly with balanced proportions across target devices (default 7 tiles)", () => {
  const seed = makeSeedComponents();
  const viewports = [
    { name: "Pixel 9 Portrait (412x915)", width: 388, height: 800 },
    { name: "Pixel 9 Landscape (915x412)", width: 875, height: 325 },
    { name: "iPad Pro 11 Portrait (834x1194)", width: 790, height: 1080 },
    { name: "iPad Pro 11 Landscape (1194x834)", width: 1150, height: 725 },
  ];

  for (const vp of viewports) {
    const gap = 12;
    const layout = chooseGridLayout({ width: vp.width, height: vp.height, components: seed, gap });
    const usedWidth = layout.cols * layout.cellW + (layout.cols - 1) * gap;

    assert.ok(Math.abs(usedWidth - vp.width) <= 1, `${vp.name}: usedWidth ${usedWidth} != ${vp.width}`);
    assert.ok(usedWidth <= vp.width + 0.5, `${vp.name}: horizontal overflow ${usedWidth} > ${vp.width}`);
    assert.ok(layout.cellW >= 84, `${vp.name}: cellW ${layout.cellW} < 84`);
    assert.ok(layout.cellH >= 84, `${vp.name}: cellH ${layout.cellH} < 84`);
    assert.equal(layout.overflowY, false, `${vp.name}: default 7 tiles should fit without scrolling`);
    assert.ok(
      layout.totalHeight >= 0.7 * vp.height,
      `${vp.name}: totalHeight ${layout.totalHeight} should fill >=70% of ${vp.height}`
    );
    const ratio = layout.cellH / layout.cellW;
    assert.ok(ratio >= 0.62 && ratio <= 1.35, `${vp.name}: unbalanced ratio ${ratio}`);
  }
});

test("chooseGridLayout handles empty, small, wide, desktop, compact phone, and large scrollable counts", () => {
  const desktop = chooseGridLayout({ width: 1230, height: 690, components: makeSeedComponents(), gap: 12 });
  assert.equal(desktop.overflowY, false);
  assert.ok(desktop.cellW >= 84 && desktop.cellH >= 84);

  // Empty page
  const empty = chooseGridLayout({ width: 388, height: 800, components: [], gap: 12 });
  assert.ok(empty.cols >= 1 && empty.rows >= 1);
  assert.equal(empty.overflowY, false);

  // Small counts (2 and 3 tiles) fit on compact phone without scrolling
  for (const count of [2, 3]) {
    const small = chooseGridLayout({ width: 336, height: 525, components: makeManyButtons(count), gap: 12 });
    assert.equal(small.overflowY, false, `360x640 with ${count} tiles must fit without scrolling`);
    assert.ok(small.cellW >= 84 && small.cellH >= 84);
  }

  // Wide span w:4 on iPad portrait prefers >=4 cols when width allows
  const wideIpad = chooseGridLayout({
    width: 790,
    height: 1080,
    components: [{ id: "w4", kind: "button", size: { w: 4, h: 1 } }, ...makeManyButtons(4)],
    gap: 12,
  });
  assert.ok(wideIpad.cols >= 4, `expected cols >= 4 for w:4 on 790px, got ${wideIpad.cols}`);

  // Large tile counts (30, 40, 96) across Pixel 9 & iPad Pro 11 keep safe cell minimums and zero horizontal overflow,
  // triggering vertical scrolling whenever tiles exceed the viewport height.
  const targets = [
    { name: "Pixel 9 Portrait", width: 388, height: 800, scrollMinCount: 36 },
    { name: "Pixel 9 Landscape", width: 875, height: 325, scrollMinCount: 24 },
    { name: "iPad Pro 11 Portrait", width: 790, height: 1080, scrollMinCount: 90 },
    { name: "iPad Pro 11 Landscape", width: 1150, height: 725, scrollMinCount: 50 },
  ];
  for (const count of [30, 40, 96]) {
    const items = makeManyButtons(count);
    for (const vp of targets) {
      const gap = 12;
      const layout = chooseGridLayout({ width: vp.width, height: vp.height, components: items, gap });
      const usedWidth = layout.cols * layout.cellW + (layout.cols - 1) * gap;
      if (count >= vp.scrollMinCount) {
        assert.equal(layout.overflowY, true, `${vp.name} (${count} tiles) should allow vertical scrolling`);
      }
      assert.ok(layout.cellW >= 84, `${vp.name} (${count} tiles): cellW ${layout.cellW} < 84`);
      assert.ok(layout.cellH >= 84, `${vp.name} (${count} tiles): cellH ${layout.cellH} < 84`);
      assert.ok(usedWidth <= vp.width + 0.5, `${vp.name} (${count} tiles): horizontal overflow`);
      const ratio = layout.cellH / layout.cellW;
      assert.ok(ratio >= 0.62 && ratio <= 1.35, `${vp.name} (${count} tiles): unbalanced ratio ${ratio}`);
    }
  }
});

test("renderPage, layoutGrid, and observeGridLayout clamp spans, handle zero width, scrollbar width, and cleanup", async () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevGetComputedStyle = globalThis.getComputedStyle;
  const prevRO = globalThis.ResizeObserver;
  const prevRAF = globalThis.requestAnimationFrame;
  const prevCAF = globalThis.cancelAnimationFrame;

  const winListeners = new Map();
  const docListeners = new Map();
  let roInstance = null;

  try {
    globalThis.document = {
      documentElement: { clientHeight: 915 },
      body: { style: makeStyle() },
      createElement: (tag) => makeElement(tag),
      createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
      addEventListener(t, fn) {
        if (!docListeners.has(t)) docListeners.set(t, new Set());
        docListeners.get(t).add(fn);
      },
      removeEventListener(t, fn) {
        docListeners.get(t)?.delete(fn);
      },
    };
    globalThis.window = {
      innerHeight: 915,
      addEventListener(t, fn) {
        if (!winListeners.has(t)) winListeners.set(t, new Set());
        winListeners.get(t).add(fn);
      },
      removeEventListener(t, fn) {
        winListeners.get(t)?.delete(fn);
      },
    };
    globalThis.getComputedStyle = () => ({ paddingBottom: "12px", columnGap: "12px" });
    let nextRafId = 1;
    const rafTimers = new Map();
    globalThis.requestAnimationFrame = (cb) => {
      const id = nextRafId++;
      rafTimers.set(
        id,
        setTimeout(() => {
          rafTimers.delete(id);
          cb();
        }, 0)
      );
      return id;
    };
    globalThis.cancelAnimationFrame = (id) => {
      const timer = rafTimers.get(id);
      if (timer !== undefined) {
        clearTimeout(timer);
        rafTimers.delete(id);
      }
    };
    globalThis.ResizeObserver = class {
      constructor(cb) {
        this.cb = cb;
        this.disconnected = false;
        roInstance = this;
      }
      observe() {}
      disconnect() {
        this.disconnected = true;
      }
    };

    const container = makeElement("main", { id: "grid" });
    container._rect = { top: 80, left: 0, width: 388, height: 800 };
    container.clientWidth = 0;

    const page = {
      id: "home",
      name: "Home",
      components: [
        { id: "wide-6", kind: "button", label: "Wide", icon: "material:apps", size: { w: 6, h: 2 }, action: "wide" },
        { id: "small-1", kind: "button", label: "One", icon: "material:check", size: { w: 1, h: 1 }, action: "one" },
      ],
    };

    const tiles = renderPage(container, page, { onPress() {} });
    const wideTile = tiles.get("wide-6");
    assert.equal(wideTile.dataset.spanW, "6");
    assert.equal(wideTile.dataset.spanH, "2");
    // Transient pre-layout span is clamped <= 2 so first paint never overflows
    assert.ok(Number(wideTile.style.gridColumn.replace("span ", "")) <= 2);

    // Zero width returns null without error
    assert.equal(layoutGrid(container, page.components), null);

    // Narrow viewport (388px): cols <= 4, wide-6 clamped to <= cols
    container.clientWidth = 388;
    const applied = layoutGrid(container, page.components);
    assert.ok(applied !== null);
    assert.ok(applied.cols <= 4);
    assert.equal(container.style.getPropertyValue("--grid-cols"), String(applied.cols));
    assert.equal(container.style.gridTemplateColumns, `repeat(${applied.cols}, minmax(0, 1fr))`);
    assert.equal(wideTile.style.gridColumn, `span ${Math.min(6, applied.cols)}`);
    assert.equal(wideTile.style.gridRow, "span 2");

    // Scrollbar-width re-check: if clientWidth drops after applying rows, cellH is preserved
    let widthReads = 0;
    const scrollGrid = makeElement("main", { id: "grid" });
    scrollGrid._rect = { top: 80, left: 0, width: 388, height: 800 };
    Object.defineProperty(scrollGrid, "clientWidth", {
      get() {
        widthReads += 1;
        return widthReads === 1 ? 388 : 373; // 15px scrollbar appeared
      },
    });
    const many = makeManyButtons(30);
    renderPage(scrollGrid, { id: "many", components: many }, { onPress() {} });
    const scrollLayout = layoutGrid(scrollGrid, many);
    const expectedRowH = `${Math.round(scrollLayout.cellH)}px`;
    assert.equal(scrollGrid.style.getPropertyValue("--grid-row-h"), expectedRowH);

    // observeGridLayout triggers on resize and cleans up cleanly
    let layoutCalls = 0;
    const origSetProp = container.style.setProperty.bind(container.style);
    container.style.setProperty = (k, v) => {
      if (k === "--grid-cols") layoutCalls += 1;
      origSetProp(k, v);
    };
    const stopObserve = observeGridLayout(container, () => page.components);
    await new Promise((r) => setTimeout(r, 15));
    const initialCalls = layoutCalls;
    // Duplicate notification with unchanged width/height/components should be skipped
    roInstance.cb();
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(layoutCalls, initialCalls);
    // Changing width triggers re-layout
    container.clientWidth = 875;
    globalThis.window.innerHeight = 412;
    for (const fn of winListeners.get("resize") || []) fn();
    await new Promise((r) => setTimeout(r, 15));
    assert.ok(layoutCalls > initialCalls);

    stopObserve();
    assert.equal(roInstance.disconnected, true);
    assert.equal(winListeners.get("resize")?.size ?? 0, 0);
    assert.equal(winListeners.get("orientationchange")?.size ?? 0, 0);
    assert.equal(docListeners.get("fullscreenchange")?.size ?? 0, 0);
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.getComputedStyle = prevGetComputedStyle;
    globalThis.ResizeObserver = prevRO;
    globalThis.requestAnimationFrame = prevRAF;
    globalThis.cancelAnimationFrame = prevCAF;
  }
});

// =============================================================================
// 2. R2: web/js/settings.js — storage, createPressGate, setupSettingsUI
// =============================================================================

test("readNoCooldown and writeNoCooldown persist safely and handle throwing storage", () => {
  assert.equal(NO_COOLDOWN_KEY, "feltdeck.noCooldown");
  const mem = makeMemoryStorage();
  assert.equal(readNoCooldown(mem), false);

  assert.equal(writeNoCooldown(true, mem), true);
  assert.equal(mem.getItem(NO_COOLDOWN_KEY), "true");
  assert.equal(readNoCooldown(mem), true);

  assert.equal(writeNoCooldown(false, mem), true);
  assert.equal(mem.getItem(NO_COOLDOWN_KEY), "false");
  assert.equal(readNoCooldown(mem), false);

  mem.setItem(NO_COOLDOWN_KEY, "1");
  assert.equal(readNoCooldown(mem), true);
  mem.setItem(NO_COOLDOWN_KEY, "0");
  assert.equal(readNoCooldown(mem), false);

  const broken = {
    getItem() {
      throw new Error("denied");
    },
    setItem() {
      throw new Error("quota");
    },
  };
  assert.equal(readNoCooldown(broken), false);
  assert.equal(writeNoCooldown(true, broken), false);
});

test("createPressGate enforces 400ms cooldown when off and allows immediate repeats when on", () => {
  assert.equal(DEFAULT_REPEAT_MS, 400);
  let clock = 1000;
  let noCooldown = false;
  const gate = createPressGate({
    isNoCooldown: () => noCooldown,
    now: () => clock,
  });

  // Cooldown active (default off)
  assert.equal(gate.canPress("btn-a"), true);
  clock = 1100;
  assert.equal(gate.canPress("btn-a"), false);
  // Independent component still allowed
  assert.equal(gate.canPress("btn-b"), true);
  clock = 1399;
  assert.equal(gate.canPress("btn-a"), false);
  // Suppressed press at 1399 must not have shifted lastPress, so 1400 succeeds
  clock = 1400;
  assert.equal(gate.canPress("btn-a"), true);

  // Enable no-cooldown: rapid consecutive presses all succeed immediately
  noCooldown = true;
  clock = 1401;
  assert.equal(gate.canPress("btn-a"), true);
  clock = 1410;
  assert.equal(gate.canPress("btn-a"), true);
  clock = 1450;
  assert.equal(gate.canPress("btn-a"), true);
  clock = 1600;
  assert.equal(gate.canPress("btn-a"), true);

  // Turn off again & reset
  noCooldown = false;
  gate.reset();
  clock = 1605;
  assert.equal(gate.canPress("btn-a"), true);
});

test("setupSettingsUI wires open/close, Escape, backdrop vs panel click, SVG icon, and switch toggle", async () => {
  const { createIcon } = await import("../../web/js/icons.js");
  const prevDocDesc = Object.getOwnPropertyDescriptor(globalThis, "document");
  const prevStorageDesc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  try {
    Object.defineProperty(globalThis, "document", {
      value: {
        activeElement: null,
        createElement: (tag) => makeElement(tag),
        createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
      },
      configurable: true,
      writable: true,
    });

    const button = makeElement("button", { id: "settings-button" });
    const dialog = makeElement("dialog", { id: "settings-dialog" });
    const panel = makeElement("div");
    panel.className = "dialog-panel";
    const closeButton = makeElement("button", { id: "settings-close" });
    const toggle = makeElement("button", { id: "setting-no-cooldown" });
    const stateLabel = makeElement("span", { id: "setting-no-cooldown-state" });
    panel.append(closeButton, toggle, stateLabel);
    dialog.append(panel);

    const storage = makeMemoryStorage();
    Object.defineProperty(globalThis, "localStorage", {
      value: storage,
      configurable: true,
      writable: true,
    });

    const changes = [];
    const ui = setupSettingsUI({
      button,
      dialog,
      closeButton,
      noCooldownSwitch: toggle,
      noCooldownState: stateLabel,
      createIcon,
      initialNoCooldown: false,
      onChange: (val) => changes.push(val),
    });

    // Inline SVG attached without innerHTML
    assert.equal(button._innerHtmlCalls, 0);
    assert.equal(button.children.length, 1);
    assert.equal(button.children[0].tagName, "SVG");
    assert.equal(button.getAttribute("aria-expanded"), "false");
    assert.equal(toggle.getAttribute("aria-checked"), "false");
    assert.equal(stateLabel.textContent, "Off");
    assert.equal(ui.isNoCooldown(), false);

    // Open via settings button
    button.click();
    assert.equal(dialog.open, true);
    assert.equal(button.getAttribute("aria-expanded"), "true");
    assert.equal(toggle.focused, true);

    // Inner panel click must NOT close dialog
    dialog.dispatchEvent({ type: "click", target: panel });
    assert.equal(dialog.open, true);

    // Toggle no-cooldown ON
    toggle.click();
    assert.equal(ui.isNoCooldown(), true);
    assert.equal(toggle.getAttribute("aria-checked"), "true");
    assert.equal(toggle.dataset.checked, "true");
    assert.equal(stateLabel.textContent, "On");
    assert.equal(storage.getItem(NO_COOLDOWN_KEY), "true");
    assert.deepEqual(changes, [true]);

    // Close via backdrop click (target === dialog)
    dialog.click();
    assert.equal(dialog.open, false);
    assert.equal(button.getAttribute("aria-expanded"), "false");

    // Re-open via settings button, close via closeButton
    button.click();
    assert.equal(dialog.open, true);
    closeButton.click();
    assert.equal(dialog.open, false);
    assert.equal(button.getAttribute("aria-expanded"), "false");

    // Re-open, toggle OFF, close via Escape (cancel)
    button.click();
    assert.equal(dialog.open, true);
    toggle.click();
    assert.equal(ui.isNoCooldown(), false);
    assert.equal(toggle.getAttribute("aria-checked"), "false");
    assert.equal(stateLabel.textContent, "Off");
    assert.deepEqual(changes, [true, false]);

    const cancelRes = dialog.dispatchEvent({ type: "cancel", target: dialog });
    assert.equal(cancelRes, false); // preventDefault called
    assert.equal(dialog.open, false);
    assert.equal(button.getAttribute("aria-expanded"), "false");

    // Clicking settings button twice toggles open then closed
    button.click();
    assert.equal(dialog.open, true);
    button.click();
    assert.equal(dialog.open, false);
  } finally {
    if (prevDocDesc) Object.defineProperty(globalThis, "document", prevDocDesc);
    else delete globalThis.document;
    if (prevStorageDesc) Object.defineProperty(globalThis, "localStorage", prevStorageDesc);
    else delete globalThis.localStorage;
  }
});

// =============================================================================
// 3. R2 + R3 Integration: web/js/app.js with stubbed DOM & WebSocket
// =============================================================================

test("app.js integration: no-cooldown toggle controls action.run dispatch and showPairing closes settings", async () => {
  const globalNames = [
    "document",
    "window",
    "location",
    "localStorage",
    "sessionStorage",
    "navigator",
    "history",
    "WebSocket",
    "ResizeObserver",
    "requestAnimationFrame",
    "cancelAnimationFrame",
    "getComputedStyle",
  ];
  const savedDescriptors = new Map(
    globalNames.map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)])
  );
  const setGlobal = (name, value) => {
    Object.defineProperty(globalThis, name, {
      value,
      configurable: true,
      writable: true,
    });
  };

  const ids = new Map();
  const reg = (tag, id) => {
    const el = makeElement(tag, { id });
    ids.set(id, el);
    return el;
  };

  const appRoot = reg("div", "app");
  const pairing = reg("section", "pairing");
  const grid = reg("main", "grid");
  grid.clientWidth = 388;
  grid._rect = { top: 80, left: 0, width: 388, height: 800 };
  const tabs = reg("nav", "tabs");
  const status = reg("span", "status");
  const toast = reg("div", "toast");
  const form = reg("form", "pair-form");
  const code = reg("input", "pair-code");
  const pairMessage = reg("p", "pair-message");
  const confirmDialog = reg("dialog", "confirm-dialog");
  const confirmText = reg("p", "confirm-text");
  const confirmOk = reg("button", "confirm-ok");
  const confirmCancel = reg("button", "confirm-cancel");
  const fullscreen = reg("button", "fullscreen");
  const settingsButton = reg("button", "settings-button");
  const settingsDialog = reg("dialog", "settings-dialog");
  const settingsPanel = makeElement("div");
  settingsPanel.className = "dialog-panel";
  const settingsClose = reg("button", "settings-close");
  const settingNoCooldown = reg("button", "setting-no-cooldown");
  const settingNoCooldownState = reg("span", "setting-no-cooldown-state");
  settingNoCooldownState.textContent = "Off";
  settingsPanel.append(settingsClose, settingNoCooldown, settingNoCooldownState);
  settingsDialog.append(settingsPanel);
  appRoot.append(status, settingsButton, fullscreen, tabs, grid);

  const localMem = makeMemoryStorage({ "feltdeck.token": "tok-123" });
  const sessionMem = makeMemoryStorage();
  const docListeners = new Map();
  const winListeners = new Map();
  const sockets = [];

  class MockWebSocket {
    static OPEN = 1;
    static CLOSED = 3;
    constructor(url) {
      this.url = url;
      this.readyState = MockWebSocket.OPEN;
      this.sent = [];
      this.listeners = new Map();
      sockets.push(this);
      queueMicrotask(() => this._emit("open", {}));
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }
    _emit(type, ev) {
      for (const fn of this.listeners.get(type) || []) fn(ev);
    }
    send(raw) {
      const msg = JSON.parse(raw);
      this.sent.push(msg);
      if (msg.type === "hello") {
        queueMicrotask(() => {
          this._emit("message", {
            data: JSON.stringify({ v: 1, id: msg.id, type: "welcome", payload: { ok: true } }),
          });
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: null,
              type: "state.snapshot",
              payload: {
                version: 1,
                widgets: ["clock"],
                actions: [{ id: "kitty", label: "Kitty", icon: "material:terminal" }],
                pages: [
                  {
                    id: "home",
                    name: "Home",
                    components: [
                      { id: "clock", kind: "widget", widget: "clock", label: "Clock", size: { w: 2, h: 1 } },
                      { id: "btn-kitty", kind: "button", label: "Kitty", icon: "material:terminal", size: { w: 1, h: 1 }, action: "kitty" },
                    ],
                  },
                ],
              },
            }),
          });
        });
      } else if (msg.type === "action.run") {
        queueMicrotask(() => {
          this._emit("message", {
            data: JSON.stringify({
              v: 1,
              id: msg.id,
              type: "action.result",
              payload: { action: msg.payload.action, ok: true, error: null },
            }),
          });
        });
      }
    }
    close() {
      this.readyState = MockWebSocket.CLOSED;
    }
  }

  try {
    setGlobal("localStorage", localMem);
    setGlobal("sessionStorage", sessionMem);
    setGlobal("navigator", { userAgent: "Linux" });
    setGlobal("history", { replaceState() {} });
    setGlobal("location", {
      href: "http://127.0.0.1:8766/",
      search: "",
      protocol: "http:",
      hostname: "127.0.0.1",
    });
    setGlobal("WebSocket", MockWebSocket);
    setGlobal("getComputedStyle", () => ({ paddingBottom: "12px", columnGap: "12px" }));
    let nextAppRaf = 1;
    const appRafTimers = new Map();
    setGlobal("requestAnimationFrame", (cb) => {
      const id = nextAppRaf++;
      appRafTimers.set(
        id,
        setTimeout(() => {
          appRafTimers.delete(id);
          cb();
        }, 0)
      );
      return id;
    });
    setGlobal("cancelAnimationFrame", (id) => {
      const timer = appRafTimers.get(id);
      if (timer !== undefined) {
        clearTimeout(timer);
        appRafTimers.delete(id);
      }
    });
    setGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      }
    );
    setGlobal("document", {
      documentElement: { clientHeight: 915, style: makeStyle() },
      body: { style: makeStyle() },
      activeElement: null,
      getElementById: (id) => ids.get(id) || null,
      createElement: (tag) => makeElement(tag),
      createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
      addEventListener(t, fn) {
        if (!docListeners.has(t)) docListeners.set(t, new Set());
        docListeners.get(t).add(fn);
      },
      removeEventListener(t, fn) {
        docListeners.get(t)?.delete(fn);
      },
    });
    setGlobal("window", {
      innerHeight: 915,
      location: globalThis.location,
      addEventListener(t, fn) {
        if (!winListeners.has(t)) winListeners.set(t, new Set());
        winListeners.get(t).add(fn);
      },
      removeEventListener(t, fn) {
        winListeners.get(t)?.delete(fn);
      },
    });

    await import(`../../web/js/app.js?t=${Date.now()}`);
    // Wait a few microtask ticks for hello + state.snapshot
    await new Promise((r) => setTimeout(r, 30));

    assert.equal(appRoot.hidden, false);
    assert.equal(sockets.length, 1);
    const ws = sockets[0];
    const kittyTile = grid.children.find((el) => el.dataset.componentId === "btn-kitty");
    assert.ok(kittyTile, "btn-kitty tile should be rendered in #grid");

    const pressTile = () => {
      kittyTile.dispatchEvent({ type: "pointerdown", pointerType: "touch", pointerId: 1 });
      kittyTile.dispatchEvent({ type: "pointerup", pointerType: "touch", pointerId: 1 });
    };
    const actionRunCount = () => ws.sent.filter((m) => m.type === "action.run").length;

    // 1) Default (no-cooldown OFF): two rapid presses within 400ms send only 1 action.run
    pressTile();
    pressTile();
    assert.equal(actionRunCount(), 1, "repeat press within 400ms must be suppressed when toggle is off");

    // 2) Open settings and turn no-cooldown ON
    settingsButton.click();
    assert.equal(settingsDialog.open, true);
    settingNoCooldown.click();
    assert.equal(settingNoCooldown.getAttribute("aria-checked"), "true");
    assert.equal(settingNoCooldownState.textContent, "On");
    settingsClose.click();
    assert.equal(settingsDialog.open, false);

    // 3) Three consecutive rapid presses within <400ms all dispatch action.run immediately
    const beforeOn = actionRunCount();
    pressTile();
    pressTile();
    pressTile();
    assert.equal(actionRunCount(), beforeOn + 3, "all 3 rapid presses must fire when no-cooldown is on");

    // 4) Toggle back OFF: rapid repeat is suppressed again
    settingsButton.click();
    settingNoCooldown.click();
    assert.equal(settingNoCooldown.getAttribute("aria-checked"), "false");
    assert.equal(settingNoCooldownState.textContent, "Off");
    settingsClose.click();

    const beforeOff = actionRunCount();
    pressTile();
    pressTile();
    assert.equal(actionRunCount(), beforeOff + 1, "second rapid press must be suppressed after toggling off");

    // 5) Opening settings dialog then receiving WS close 4001 closes settingsDialog over #pairing
    settingsButton.click();
    assert.equal(settingsDialog.open, true);
    ws._emit("close", { code: 4001, reason: "unauthorized" });
    assert.equal(pairing.hidden, false);
    assert.equal(settingsDialog.open, false);
  } finally {
    for (const [k, desc] of savedDescriptors.entries()) {
      if (desc) Object.defineProperty(globalThis, k, desc);
      else delete globalThis[k];
    }
  }
});

// =============================================================================
// 4. Editor Mode Unit Tests (state.js, icons.js, grid.js, editor.js)
// =============================================================================

test("state.js: uniqueComponentId and widgetDefaults handle known and custom ids", () => {
  const pages = [
    {
      id: "home",
      components: [
        { id: "clock", kind: "widget", widget: "clock" },
        { id: "clock-1", kind: "widget", widget: "clock" },
        { id: "action-kitty-1", kind: "button", action: "kitty" },
      ],
    },
    {
      id: "system",
      components: [{ id: "clock-2", kind: "widget", widget: "clock" }],
    },
  ];

  assert.equal(state.uniqueComponentId(pages, "clock"), "clock-3");
  assert.equal(state.uniqueComponentId(pages, "action-kitty"), "action-kitty-2");
  assert.equal(state.uniqueComponentId(pages, "My Cool App!"), "my-cool-app-1");
  assert.equal(state.uniqueComponentId([], ""), "tile-1");

  assert.deepEqual(state.widgetDefaults("clock"), { label: "Clock", size: { w: 2, h: 1 } });
  assert.deepEqual(state.widgetDefaults("volume"), { label: "Volume", size: { w: 1, h: 2 } });
  assert.deepEqual(state.widgetDefaults("cpu"), { label: "CPU", size: { w: 1, h: 1 } });
  assert.deepEqual(state.widgetDefaults("cpu_graph"), { label: "CPU Graph", size: { w: 2, h: 1 } });
  assert.deepEqual(state.widgetDefaults("cava"), { label: "Audio", size: { w: 4, h: 1 } });
  assert.deepEqual(state.widgetDefaults("disk_io"), { label: "Disk Io", size: { w: 1, h: 1 } });
  assert.deepEqual(state.widgetDefaults(""), { label: "Widget", size: { w: 1, h: 1 } });
});

test("state.js: createEditQueue serializes FIFO edits, applies edit.ok, and clears on stale or disconnect", async () => {
  state.setSnapshot({
    version: 1,
    pages: [
      {
        id: "home",
        name: "Home",
        components: [{ id: "btn-1", kind: "button", label: "One", size: { w: 1, h: 1 }, action: "one" }],
      },
    ],
    actions: [{ id: "one", label: "One", icon: "material:check" }],
    widgets: ["clock"],
  });

  // 1) FIFO serialization: second edit reads version 2 after first edit.ok bumps version 1 -> 2
  const seenBaseVersions = [];
  const appliedVersions = [];
  const pendingCounts = [];
  let resolvers = [];

  const queue = state.createEditQueue(
    ({ base_version, ops }) => {
      seenBaseVersions.push({ base_version, op: ops[0].op });
      return new Promise((resolve, reject) => {
        resolvers.push({ resolve, reject });
      });
    },
    {
      onApplied: (res) => appliedVersions.push(res.version),
      onPendingChange: (count) => pendingCounts.push(count),
    }
  );

  const p1 = queue.enqueue([{ op: "update_component", id: "btn-1", fields: { size: { w: 2, h: 1 } } }]);
  const p2 = queue.enqueue([{ op: "update_component", id: "btn-1", fields: { config: { fullLogo: true } } }]);

  // Only first request is in flight initially
  assert.equal(seenBaseVersions.length, 1);
  assert.equal(seenBaseVersions[0].base_version, 1);
  assert.equal(queue.isPending(), true);
  assert.equal(queue.pendingCount(), 2);

  resolvers[0].resolve({ version: 2 });
  const r1 = await p1;
  assert.deepEqual(r1, { version: 2 });
  assert.equal(state.getSnapshot().version, 2);
  assert.deepEqual(state.getSnapshot().pages[0].components[0].size, { w: 2, h: 1 });

  // Allow microtask to start second edit with base_version 2
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(seenBaseVersions.length, 2);
  assert.equal(seenBaseVersions[1].base_version, 2);

  resolvers[1].resolve({ version: 3 });
  const r2 = await p2;
  assert.deepEqual(r2, { version: 3 });
  assert.equal(state.getSnapshot().version, 3);
  assert.equal(state.getSnapshot().pages[0].components[0].config.fullLogo, true);
  assert.deepEqual(appliedVersions, [2, 3]);
  assert.equal(queue.pendingCount(), 0);
  assert.ok(pendingCounts.includes(2) && pendingCounts.at(-1) === 0);

  // 2) Stale edit.rejected clears queued follow-up edits without applying ops
  resolvers = [];
  const rejectedCalls = [];
  const staleQueue = state.createEditQueue(
    () =>
      new Promise((resolve) => {
        resolvers.push(resolve);
      }),
    {
      onRejected: (res) => rejectedCalls.push(res),
    }
  );

  const s1 = staleQueue.enqueue([{ op: "remove_component", id: "btn-1" }]);
  const s2 = staleQueue.enqueue([{ op: "update_component", id: "btn-1", fields: { label: "Never" } }]);

  resolvers[0]({ reason: "stale", current_version: 5 });
  const [sr1, sr2] = await Promise.all([s1, s2]);
  assert.deepEqual(sr1, { reason: "stale", current_version: 5 });
  assert.deepEqual(sr2, { cancelled: true, reason: "stale" });
  assert.equal(resolvers.length, 1, "second queued edit must never be sent after stale");
  assert.equal(rejectedCalls.length, 1);
  assert.equal(state.getSnapshot().version, 3);
  assert.equal(state.getSnapshot().pages[0].components.length, 1);

  // 3) invalid_edit error does not apply ops and rejects caller promise
  const errors = [];
  const errQueue = state.createEditQueue(
    async () => {
      const err = new Error("duplicate component id");
      err.code = "invalid_edit";
      throw err;
    },
    { onError: (e) => errors.push(e) }
  );
  await assert.rejects(
    errQueue.enqueue([{ op: "remove_component", id: "btn-1" }]),
    /duplicate component id/
  );
  assert.equal(errors.length, 1);
  assert.equal(state.getSnapshot().pages[0].components.length, 1);

  // 4) clear("disconnected") drops queued edits cleanly
  const discResolvers = [];
  const discQueue = state.createEditQueue(
    () => new Promise((resolve) => discResolvers.push(resolve))
  );
  const d1 = discQueue.enqueue([{ op: "update_component", id: "btn-1", fields: { label: "A" } }]);
  const d2 = discQueue.enqueue([{ op: "update_component", id: "btn-1", fields: { label: "B" } }]);
  discQueue.clear("disconnected");
  const dr2 = await d2;
  assert.deepEqual(dr2, { cancelled: true, reason: "disconnected" });
  discResolvers[0]({ version: 4 });
  const dr1 = await d1;
  assert.deepEqual(dr1, { cancelled: true, reason: "cleared" });
  assert.equal(state.getSnapshot().version, 3, "cleared in-flight edit must not apply patch");
});

test("icons.js: resolveAppIconPath respects rebound component.action and ignores stale component.id", () => {
  // Rebound from kitty -> true (material:check): must return null, NOT icons/apps/kitty.svg
  assert.equal(
    resolveAppIconPath("material:check", { id: "action-kitty", action: "true" }),
    null
  );
  assert.equal(
    resolveAppIconPath("material:web", { id: "action-kitty", action: "firefox" }),
    "icons/apps/firefox.svg"
  );
  assert.equal(
    resolveAppIconPath("material:terminal", { id: "action-kitty", action: null }),
    "icons/apps/kitty.svg"
  );
});

test("grid.js: fullLogo rendering, editorMode selection, .preview-frame height, and conditional volume/cava pinning", () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevGetComputedStyle = globalThis.getComputedStyle;

  try {
    globalThis.document = {
      documentElement: { clientHeight: 900 },
      body: { style: makeStyle() },
      createElement: (tag) => makeElement(tag),
      createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
    };
    globalThis.window = { innerHeight: 900 };
    globalThis.getComputedStyle = () => ({ paddingBottom: "10px", columnGap: "12px" });

    // 1) fullLogo button vs standard sibling button (zero innerHTML)
    const appEl = makeElement("div", { id: "app" });
    appEl.classList.add("is-editing");
    const frameEl = makeElement("div");
    frameEl.className = "preview-frame";
    frameEl._rect = { top: 60, left: 100, width: 400, height: 500, bottom: 560 };

    const gridEl = makeElement("main", { id: "grid" });
    gridEl.clientWidth = 380;
    gridEl._rect = { top: 80, left: 110, width: 380, height: 470, bottom: 550 };
    gridEl.closest = (selector) => {
      if (selector === ".preview-frame") return frameEl;
      if (selector === "#app") return appEl;
      return null;
    };
    frameEl.append(gridEl);
    appEl.append(frameEl);

    const selected = [];
    const pointerDowns = [];
    const pressed = [];

    const page = {
      id: "home",
      name: "Home",
      components: [
        {
          id: "btn-logo",
          kind: "button",
          label: "Kitty",
          icon: "material:terminal",
          size: { w: 1, h: 1 },
          action: "kitty",
          config: { fullLogo: true },
        },
        {
          id: "btn-std",
          kind: "button",
          label: "Firefox",
          icon: "material:web",
          size: { w: 1, h: 1 },
          action: "firefox",
        },
      ],
    };

    const tiles = renderPage(gridEl, page, {
      editorMode: true,
      selectedId: "btn-logo",
      onSelect: (id) => selected.push(id),
      onTilePointerDown: (ev, comp) => pointerDowns.push(comp.id),
      onPress: (comp) => pressed.push(comp.id),
    });

    const logoTile = tiles.get("btn-logo");
    const stdTile = tiles.get("btn-std");
    assert.equal(logoTile._innerHtmlCalls, 0);
    assert.equal(logoTile.classList.contains("tile-button--full-logo"), true);
    assert.equal(logoTile.dataset.fullLogo, "true");
    assert.equal(logoTile.getAttribute("aria-label"), "Kitty");
    assert.equal(logoTile.classList.contains("tile-selected"), true);

    assert.equal(stdTile.classList.contains("tile-button--full-logo"), false);
    assert.equal(stdTile.dataset.fullLogo, undefined);
    assert.equal(stdTile.classList.contains("tile-selected"), false);

    // Editor mode click calls onSelect, NOT onPress
    stdTile.dispatchEvent({ type: "pointerdown", pointerType: "mouse", button: 0 });
    stdTile.dispatchEvent({ type: "pointerup", pointerType: "mouse", button: 0 });
    stdTile.click();
    assert.deepEqual(pointerDowns, ["btn-std"]);
    assert.deepEqual(pressed, []);
    assert.deepEqual(selected, ["btn-std"]);

    // _suppressEditorClick skips one click
    stdTile._suppressEditorClick = true;
    stdTile.click();
    assert.deepEqual(selected, ["btn-std"]);

    // 2) Conditional volume & cava pinning when resized or reordered
    const defaultGrid = makeElement("main", { id: "grid" });
    defaultGrid.clientWidth = 790;
    const defaultComps = [
      { id: "clock", kind: "widget", widget: "clock", size: { w: 2, h: 1 } },
      { id: "volume", kind: "widget", widget: "volume", size: { w: 1, h: 2 } },
      { id: "btn-1", kind: "button", label: "A", size: { w: 1, h: 1 }, action: "a" },
      { id: "cava", kind: "widget", widget: "cava", size: { w: 4, h: 1 } },
    ];
    const defaultTiles = renderPage(defaultGrid, { id: "home", components: defaultComps }, {});
    const defaultLayout = layoutGrid(defaultGrid, defaultComps, { width: 790, height: 1000, gap: 12 });
    assert.equal(defaultTiles.get("volume").style.gridColumn, `${defaultLayout.cols} / span 1`);
    assert.equal(defaultTiles.get("volume").style.gridRow, "1 / span 2");
    assert.equal(defaultTiles.get("cava").style.gridColumn, "1 / -1");

    // Reordered volume (index 0) and resized cava (2x1) must NOT be pinned
    const customGrid = makeElement("main", { id: "grid" });
    customGrid.clientWidth = 790;
    const customComps = [
      { id: "volume", kind: "widget", widget: "volume", size: { w: 1, h: 2 } },
      { id: "cava", kind: "widget", widget: "cava", size: { w: 2, h: 1 } },
      { id: "clock", kind: "widget", widget: "clock", size: { w: 2, h: 1 } },
    ];
    const customTiles = renderPage(customGrid, { id: "home", components: customComps }, {});
    layoutGrid(customGrid, customComps, { width: 790, height: 1000, gap: 12 });
    assert.equal(customTiles.get("volume").style.gridColumn, "span 1");
    assert.equal(customTiles.get("volume").style.gridRow, "span 2");
    assert.equal(customTiles.get("cava").style.gridColumn, "span 2");
    assert.equal(customTiles.get("cava").style.gridRow, "span 1");
    assert.equal(customTiles.get("cava").style.minHeight, "");

    // Cava at last index but resized to 1x1 must also flow normally
    const smallCavaGrid = makeElement("main", { id: "grid" });
    smallCavaGrid.clientWidth = 790;
    const smallCavaComps = [
      { id: "clock", kind: "widget", widget: "clock", size: { w: 2, h: 1 } },
      { id: "cava", kind: "widget", widget: "cava", size: { w: 1, h: 1 } },
    ];
    const smallCavaTiles = renderPage(smallCavaGrid, { id: "home", components: smallCavaComps }, {});
    layoutGrid(smallCavaGrid, smallCavaComps, { width: 790, height: 1000, gap: 12 });
    assert.equal(smallCavaTiles.get("cava").style.gridColumn, "span 1");
    assert.equal(smallCavaTiles.get("cava").style.minHeight, "");
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.getComputedStyle = prevGetComputedStyle;
  }
});

test("editor.js: helpers (clampSpan, truncateLabel, buildPaletteItems, computeReorderTarget)", () => {
  assert.equal(clampSpan(0), 1);
  assert.equal(clampSpan(9), 6);
  assert.equal(clampSpan("NaN"), 1);
  assert.equal(clampSpan(2.6), 3);

  assert.equal(truncateLabel("a".repeat(55)).length, 40);
  assert.equal(truncateLabel(null), "");

  const palette = buildPaletteItems({
    widgets: ["clock", "cpu", "clock", "custom_sensor"],
    actions: [
      { id: "kitty", label: "Kitty", icon: "material:terminal" },
      { id: "kitty", label: "Dup", icon: "material:terminal" },
      { id: "long", label: "L".repeat(50), icon: "material:star" },
    ],
  });
  assert.deepEqual(
    palette.widgets.map((w) => [w.widgetId, w.label, w.size]),
    [
      ["clock", "Clock", { w: 2, h: 1 }],
      ["cpu", "CPU", { w: 1, h: 1 }],
      ["custom_sensor", "Custom Sensor", { w: 1, h: 1 }],
    ]
  );
  assert.equal(palette.actions.length, 2);
  assert.equal(palette.actions[1].label.length, 40);
  assert.deepEqual(palette.actions[0].size, { w: 1, h: 1 });

  assert.equal(computeReorderTarget({ clientX: 50, clientY: 50, tileRects: [], totalCount: 0 }), null);

  const rects = [
    { id: "t0", index: 0, rect: { left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100 } },
    { id: "t1", index: 1, rect: { left: 110, top: 0, right: 210, bottom: 100, width: 100, height: 100 } },
    { id: "t2", index: 2, rect: { left: 220, top: 0, right: 320, bottom: 100, width: 100, height: 100 } },
  ];

  // Drag tile 2 to left half of tile 0 -> before index 0 -> finalIndex 0
  const moveLeft = computeReorderTarget({
    clientX: 15,
    clientY: 50,
    tileRects: rects,
    fromIndex: 2,
    totalCount: 3,
  });
  assert.equal(moveLeft.targetId, "t0");
  assert.equal(moveLeft.side, "before");
  assert.equal(moveLeft.finalIndex, 0);

  // Drag tile 0 to right half of tile 2 -> after index 2 (slot 3) -> finalIndex 2
  const moveRight = computeReorderTarget({
    clientX: 305,
    clientY: 50,
    tileRects: rects,
    fromIndex: 0,
    totalCount: 3,
  });
  assert.equal(moveRight.targetId, "t2");
  assert.equal(moveRight.side, "after");
  assert.equal(moveRight.finalIndex, 2);
});

test("editor.js: setupEditorUI handles palette, inspector controls, stale selection, and pointer drag-and-drop", () => {
  const prevDocDesc = Object.getOwnPropertyDescriptor(globalThis, "document");
  const prevWinDesc = Object.getOwnPropertyDescriptor(globalThis, "window");

  const winListeners = new Map();
  try {
    Object.defineProperty(globalThis, "document", {
      value: {
        body: makeElement("body"),
        createElement: (tag) => makeElement(tag),
        createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
      },
      configurable: true,
      writable: true,
    });
    Object.defineProperty(globalThis, "window", {
      value: {
        addEventListener(t, fn) {
          if (!winListeners.has(t)) winListeners.set(t, new Set());
          winListeners.get(t).add(fn);
        },
        removeEventListener(t, fn) {
          winListeners.get(t)?.delete(fn);
        },
      },
      configurable: true,
      writable: true,
    });

    const app = makeElement("div", { id: "app" });
    const editToggle = makeElement("button", { id: "edit-toggle" });
    const exitButton = makeElement("button", { id: "editor-exit" });
    const topPanel = makeElement("aside", { id: "editor-top" });
    const leftPanel = makeElement("aside", { id: "editor-left" });
    const rightPanel = makeElement("aside", { id: "editor-right" });
    const bottomPanel = makeElement("aside", { id: "editor-bottom" });
    const pageLabel = makeElement("span", { id: "editor-page-label" });
    const syncStatus = makeElement("span", { id: "editor-sync-status" });
    const paletteWidgets = makeElement("div", { id: "editor-palette-widgets" });
    const paletteActions = makeElement("div", { id: "editor-palette-actions" });
    const inspectorEmpty = makeElement("div", { id: "inspector-empty" });
    const inspectorBody = makeElement("div", { id: "inspector-body" });
    const inspectorTitle = makeElement("span", { id: "inspector-title" });
    const inspectorKind = makeElement("span", { id: "inspector-kind" });
    const inspectorPresets = makeElement("div", { id: "inspector-presets" });
    for (const [w, h] of [[1, 1], [2, 1], [1, 2], [2, 2], [4, 1]]) {
      const p = makeElement("button");
      p.dataset.w = String(w);
      p.dataset.h = String(h);
      inspectorPresets.append(p);
    }
    const wDec = makeElement("button", { id: "inspector-w-dec" });
    const wVal = makeElement("span", { id: "inspector-w-val" });
    const wInc = makeElement("button", { id: "inspector-w-inc" });
    const hDec = makeElement("button", { id: "inspector-h-dec" });
    const hVal = makeElement("span", { id: "inspector-h-val" });
    const hInc = makeElement("button", { id: "inspector-h-inc" });
    const inspectorPages = makeElement("div", { id: "inspector-pages" });
    const inspectorButtonSection = makeElement("section", { id: "inspector-button-section" });
    const inspectorAction = makeElement("select", { id: "inspector-action" });
    const inspectorFullLogo = makeElement("button", { id: "inspector-full-logo" });
    const inspectorRemove = makeElement("button", { id: "inspector-remove" });
    const movePrev = makeElement("button", { id: "editor-move-prev" });
    const moveNext = makeElement("button", { id: "editor-move-next" });
    const pageDrops = makeElement("div", { id: "editor-page-drops" });
    const grid = makeElement("main", { id: "grid" });
    const tabs = makeElement("nav", { id: "tabs" });

    let snap = {
      version: 1,
      widgets: ["clock", "cpu"],
      actions: [
        { id: "kitty", label: "Kitty", icon: "material:terminal" },
        { id: "firefox", label: "Firefox", icon: "material:web" },
      ],
      pages: [
        {
          id: "home",
          name: "Home",
          components: [
            { id: "clock", kind: "widget", widget: "clock", label: "Clock", size: { w: 2, h: 1 } },
            { id: "action-kitty", kind: "button", label: "Kitty", icon: "material:terminal", size: { w: 1, h: 1 }, action: "kitty", config: { keepMe: 42 } },
            { id: "action-firefox", kind: "button", label: "Firefox", icon: "material:web", size: { w: 1, h: 1 }, action: "firefox" },
          ],
        },
        {
          id: "system",
          name: "System",
          components: [
            { id: "cpu", kind: "widget", widget: "cpu", label: "CPU", size: { w: 1, h: 1 } },
          ],
        },
      ],
    };
    let activePageId = "home";
    const enqueued = [];
    const modeChanges = [];

    const ui = setupEditorUI({
      app,
      editToggle,
      exitButton,
      topPanel,
      leftPanel,
      rightPanel,
      bottomPanel,
      pageLabel,
      syncStatus,
      paletteWidgets,
      paletteActions,
      inspectorEmpty,
      inspectorBody,
      inspectorTitle,
      inspectorKind,
      inspectorPresets,
      wDec,
      wVal,
      wInc,
      hDec,
      hVal,
      hInc,
      inspectorPages,
      inspectorButtonSection,
      inspectorAction,
      inspectorFullLogo,
      inspectorRemove,
      movePrev,
      moveNext,
      pageDrops,
      grid,
      tabs,
      getSnapshot: () => snap,
      getCurrentPage: () => snap.pages.find((p) => p.id === activePageId) || snap.pages[0],
      setCurrentPageId: (id) => {
        activePageId = id;
        ui.refresh();
      },
      enqueueEdit: (ops) => {
        enqueued.push(ops);
        return Promise.resolve({ version: snap.version + 1 });
      },
      onModeChange: (val) => modeChanges.push(val),
      createIcon,
    });

    // Enter editor mode
    editToggle.click();
    assert.equal(ui.isEditing(), true);
    assert.equal(app.classList.contains("is-editing"), true);
    assert.equal(topPanel.getAttribute("aria-hidden"), "false");
    assert.equal(inspectorEmpty.hidden, false);
    assert.equal(inspectorBody.hidden, true);
    assert.equal(paletteWidgets.children.length, 2);
    assert.equal(paletteActions.children.length, 2);

    // Click palette widget & action
    paletteWidgets.children[1].click(); // cpu
    assert.equal(enqueued.at(-1)[0].op, "add_component");
    assert.equal(enqueued.at(-1)[0].component.id, "cpu-1");
    assert.equal(enqueued.at(-1)[0].component.widget, "cpu");

    paletteActions.children[0].click(); // kitty
    assert.equal(enqueued.at(-1)[0].op, "add_component");
    assert.equal(enqueued.at(-1)[0].component.id, "action-kitty-1");
    assert.equal(enqueued.at(-1)[0].component.kind, "button");

    // Select action-kitty button -> test presets, steppers, fullLogo (preserving config.keepMe), action rebind, page move, remove
    ui.setSelectedId("action-kitty");
    assert.equal(inspectorEmpty.hidden, true);
    assert.equal(inspectorBody.hidden, false);
    assert.equal(inspectorButtonSection.hidden, false);
    assert.equal(wVal.textContent, "1");
    assert.equal(wDec.disabled, true);

    // Size preset 2x1
    inspectorPresets.children[1].click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "update_component", id: "action-kitty", fields: { size: { w: 2, h: 1 } } },
    ]);

    // Stepper W+ and H+
    wInc.click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "update_component", id: "action-kitty", fields: { size: { w: 2, h: 1 } } },
    ]);
    hInc.click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "update_component", id: "action-kitty", fields: { size: { w: 1, h: 2 } } },
    ]);

    // Full-tile logo toggle preserves unrelated config keys
    inspectorFullLogo.click();
    assert.deepEqual(enqueued.at(-1), [
      {
        op: "update_component",
        id: "action-kitty",
        fields: { config: { keepMe: 42, fullLogo: true } },
      },
    ]);

    // Rebind action to firefox
    inspectorAction.value = "firefox";
    inspectorAction.dispatchEvent({ type: "change" });
    assert.deepEqual(enqueued.at(-1), [
      {
        op: "update_component",
        id: "action-kitty",
        fields: { action: "firefox", label: "Firefox", icon: "material:web" },
      },
    ]);

    // Reorder earlier/later
    movePrev.click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "move_component", id: "action-kitty", page_id: "home", index: 0 },
    ]);
    moveNext.click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "move_component", id: "action-kitty", page_id: "home", index: 2 },
    ]);

    // Move to System page via Inspector page pill
    const sysPill = inspectorPages.children.find((p) => p.dataset.pageId === "system");
    assert.ok(sysPill && !sysPill.disabled);
    sysPill.click();
    assert.deepEqual(enqueued.at(-1), [
      { op: "move_component", id: "action-kitty", page_id: "system", index: 1 },
    ]);

    // Remove button
    inspectorRemove.click();
    assert.deepEqual(enqueued.at(-1), [{ op: "remove_component", id: "action-kitty" }]);

    // Stale selection clears when component disappears on refresh()
    snap.pages[0].components = snap.pages[0].components.filter((c) => c.id !== "action-kitty");
    ui.refresh();
    assert.equal(ui.getSelectedId(), null);
    assert.equal(inspectorEmpty.hidden, false);
    assert.equal(inspectorBody.hidden, true);

    // Pointer drag-and-drop: build tile rects in #grid and test <6px no-drag, >=6px reorder, and page drop
    const tClock = makeElement("div");
    tClock.dataset.componentId = "clock";
    tClock._rect = { left: 0, top: 0, right: 180, bottom: 90, width: 180, height: 90 };
    const tFirefox = makeElement("button");
    tFirefox.dataset.componentId = "action-firefox";
    tFirefox._rect = { left: 190, top: 0, right: 280, bottom: 90, width: 90, height: 90 };
    grid.replaceChildren(tClock, tFirefox);

    // <6px movement does not dispatch move_component
    const beforeSmallDrag = enqueued.length;
    ui.onTilePointerDown(
      { pointerId: 1, pointerType: "touch", button: 0, clientX: 220, clientY: 45 },
      snap.pages[0].components[1],
      tFirefox
    );
    for (const fn of [...(winListeners.get("pointermove") || [])]) {
      fn({ pointerId: 1, clientX: 223, clientY: 46 });
    }
    for (const fn of [...(winListeners.get("pointerup") || [])]) {
      fn({ pointerId: 1, clientX: 223, clientY: 46 });
    }
    assert.equal(enqueued.length, beforeSmallDrag);

    // >=6px drag of action-firefox onto left edge of clock -> index 0
    ui.onTilePointerDown(
      { pointerId: 2, pointerType: "touch", button: 0, clientX: 220, clientY: 45 },
      snap.pages[0].components[1],
      tFirefox
    );
    for (const fn of [...(winListeners.get("pointermove") || [])]) {
      fn({ pointerId: 2, clientX: 20, clientY: 45 });
    }
    assert.equal(tFirefox.classList.contains("tile-dragging"), true);
    for (const fn of [...(winListeners.get("pointerup") || [])]) {
      fn({ pointerId: 2, clientX: 20, clientY: 45 });
    }
    assert.equal(tFirefox.classList.contains("tile-dragging"), false);
    assert.deepEqual(enqueued.at(-1), [
      { op: "move_component", id: "action-firefox", page_id: "home", index: 0 },
    ]);

    // Drag onto System page drop target in #tabs -> cross-page move
    const sysTab = makeElement("button");
    sysTab.dataset.pageId = "system";
    sysTab._rect = { left: 200, top: 700, right: 300, bottom: 750, width: 100, height: 50 };
    tabs.replaceChildren(sysTab);
    ui.onTilePointerDown(
      { pointerId: 3, pointerType: "touch", button: 0, clientX: 220, clientY: 45 },
      snap.pages[0].components[1],
      tFirefox
    );
    for (const fn of [...(winListeners.get("pointermove") || [])]) {
      fn({ pointerId: 3, clientX: 250, clientY: 725 });
    }
    assert.equal(sysTab.classList.contains("drop-target-active"), true);
    for (const fn of [...(winListeners.get("pointerup") || [])]) {
      fn({ pointerId: 3, clientX: 250, clientY: 725 });
    }
    assert.equal(sysTab.classList.contains("drop-target-active"), false);
    assert.deepEqual(enqueued.at(-1), [
      { op: "move_component", id: "action-firefox", page_id: "system", index: 1 },
    ]);

    // Exit editor mode via Done button
    exitButton.click();
    assert.equal(ui.isEditing(), false);
    assert.equal(app.classList.contains("is-editing"), false);
    assert.deepEqual(modeChanges, [true, false]);
  } finally {
    if (prevDocDesc) Object.defineProperty(globalThis, "document", prevDocDesc);
    else delete globalThis.document;
    if (prevWinDesc) Object.defineProperty(globalThis, "window", prevWinDesc);
    else delete globalThis.window;
  }
});

test("editor.js: rebinding to null-icon action clears icon and stale/cancelled edits clear pendingMove/pendingSelectId", async () => {
  const prevDocDesc = Object.getOwnPropertyDescriptor(globalThis, "document");
  try {
    Object.defineProperty(globalThis, "document", {
      value: {
        body: makeElement("body"),
        createElement: (tag) => makeElement(tag),
        createElementNS: (ns, tag) => makeElement(tag, { namespace: ns }),
      },
      configurable: true,
      writable: true,
    });

    const app = makeElement("div", { id: "app" });
    const editToggle = makeElement("button", { id: "edit-toggle" });
    const exitButton = makeElement("button", { id: "editor-exit" });
    const paletteWidgets = makeElement("div", { id: "editor-palette-widgets" });
    const paletteActions = makeElement("div", { id: "editor-palette-actions" });
    const inspectorEmpty = makeElement("div", { id: "inspector-empty" });
    const inspectorBody = makeElement("div", { id: "inspector-body" });
    const inspectorPages = makeElement("div", { id: "inspector-pages" });
    const inspectorButtonSection = makeElement("section", { id: "inspector-button-section" });
    const inspectorAction = makeElement("select", { id: "inspector-action" });
    const inspectorFullLogo = makeElement("button", { id: "inspector-full-logo" });

    const snap = {
      version: 1,
      widgets: ["clock"],
      actions: [
        { id: "steam", label: "Steam", icon: "pack:steam" },
        { id: "noicon", label: "No Icon", icon: null },
      ],
      pages: [
        {
          id: "home",
          name: "Home",
          components: [
            {
              id: "action-steam",
              kind: "button",
              label: "Steam",
              icon: "pack:steam",
              size: { w: 1, h: 1 },
              action: "steam",
            },
          ],
        },
        {
          id: "system",
          name: "System",
          components: [],
        },
      ],
    };

    let activePageId = "home";
    const pageSwitches = [];
    const enqueued = [];
    let nextResult = { version: 2 };

    const ui = setupEditorUI({
      app,
      editToggle,
      exitButton,
      paletteWidgets,
      paletteActions,
      inspectorEmpty,
      inspectorBody,
      inspectorPages,
      inspectorButtonSection,
      inspectorAction,
      inspectorFullLogo,
      getSnapshot: () => snap,
      getCurrentPage: () => snap.pages.find((p) => p.id === activePageId) || snap.pages[0],
      setCurrentPageId: (id) => {
        activePageId = id;
        pageSwitches.push(id);
      },
      enqueueEdit: (ops) => {
        enqueued.push(ops);
        return Promise.resolve(nextResult);
      },
      createIcon,
    });

    ui.setEditing(true);
    ui.setSelectedId("action-steam");

    // 1) Rebinding from pack:steam to an action with icon: null must set fields.icon === null
    inspectorAction.value = "noicon";
    inspectorAction.dispatchEvent({ type: "change" });
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(enqueued.at(-1), [
      {
        op: "update_component",
        id: "action-steam",
        fields: { action: "noicon", label: "No Icon", icon: null },
      },
    ]);

    // 2) Stale result on cross-page move clears pendingMove so refresh() does not switch pages
    nextResult = { reason: "stale", current_version: 2 };
    const sysBtn = inspectorPages.children.find((b) => b.dataset.pageId === "system");
    assert.ok(sysBtn);
    sysBtn.click();
    await new Promise((r) => setTimeout(r, 0));

    // Simulate another client moving action-steam to system later, then refresh()
    snap.pages[0].components = [];
    snap.pages[1].components.push({
      id: "action-steam",
      kind: "button",
      label: "Steam",
      icon: "pack:steam",
      size: { w: 1, h: 1 },
      action: "steam",
    });
    ui.refresh();
    assert.equal(activePageId, "home", "stale move must not switch currentPageId on later refresh");
    assert.deepEqual(pageSwitches, []);

    // 3) Cancelled/stale result on palette add clears pendingSelectId so refresh() does not hijack selectedId
    nextResult = { cancelled: true, reason: "stale" };
    const clockBtn = paletteWidgets.children.find((b) => b.dataset.widgetId === "clock");
    assert.ok(clockBtn);
    clockBtn.click();
    await new Promise((r) => setTimeout(r, 0));

    // Simulate clock-1 appearing later on home
    snap.pages[0].components.push({
      id: "clock-1",
      kind: "widget",
      widget: "clock",
      label: "Clock",
      size: { w: 2, h: 1 },
    });
    ui.refresh();
    assert.equal(ui.getSelectedId(), null, "cancelled/stale add must not hijack selectedId on later refresh");
  } finally {
    if (prevDocDesc) Object.defineProperty(globalThis, "document", prevDocDesc);
    else delete globalThis.document;
  }
});
