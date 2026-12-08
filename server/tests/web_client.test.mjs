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
