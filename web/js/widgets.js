/* Rendering for the generic widget state views. */

import { createIcon } from "./icons.js";

const KNOWN_VIEWS = new Set(["text", "gauge", "slider", "buttons", "bars", "graph", "error"]);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function asText(value, fallback = "") {
  if (value === undefined || value === null) return fallback;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return fallback;
}

function asNumber(value, fallback = 0) {
  const number = typeof value === "number" ? value : Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function renderUnsupported(tile, component) {
  tile.replaceChildren();
  tile.classList.remove("widget-error");
  tile.classList.add("widget-unsupported");
  const label = asText(component.label) || asText(component.widget) || "Widget";
  tile.append(
    element("span", "widget-label", label),
    element("span", "widget-unsupported-text", "unsupported")
  );
}

function makeThrottledInput(widgetId, onInput) {
  let lastSent = 0;
  let timer = null;
  let pending = null;

  function deliver(value) {
    try {
      onInput(widgetId, { value });
    } catch (error) {
      console.error("widget input failed", error);
    }
  }

  return function send(value) {
    const now = Date.now();
    const elapsed = now - lastSent;
    if (elapsed >= 40) {
      lastSent = now;
      deliver(value);
      return;
    }
    pending = value;
    if (timer !== null) return;
    timer = setTimeout(() => {
      timer = null;
      lastSent = Date.now();
      deliver(pending);
    }, 40 - elapsed);
  };
}

function renderText(tile, component, state) {
  const isClock = component && component.widget === "clock";
  tile.classList.toggle("widget-clock", Boolean(isClock));
  if (isClock) {
    tile.append(element("span", "widget-value", asText(state.value) || "\u2014"));
    return;
  }
  const label = asText(state.label, asText(component.label));
  const value = asText(state.value);
  const sub = asText(state.sub);
  if (label) tile.append(element("span", "widget-label", label));
  tile.append(element("span", "widget-value", value || "\u2014"));
  if (sub) tile.append(element("span", "widget-sub", sub));
}

function renderGauge(tile, component, state) {
  tile.classList.add("widget-gauge-tile");
  const label = asText(state.label, asText(component.label));
  const value = clamp(asNumber(state.value), 0, 100);
  const display = asText(state.display, `${Math.round(value)}%`);
  const iconName = asText(state.icon);

  let fillEl = tile.querySelector?.(".gauge-wave-fill") || null;
  let labelEl = tile.querySelector?.(".gauge-label") || null;
  let valueEl = tile.querySelector?.(".gauge-value") || null;

  if (!fillEl || !valueEl) {
    tile.replaceChildren();
    fillEl = element("div", "gauge-wave-fill");
    fillEl.append(buildWaveSvg());

    const header = element("div", "gauge-header");
    if (iconName) {
      const icon = createIcon(iconName);
      icon.classList?.add("gauge-icon");
      header.append(icon);
    }
    labelEl = element("span", "gauge-label", label);
    header.append(labelEl);

    valueEl = element("span", "gauge-value", display);
    tile.append(fillEl, header, valueEl);
  }

  fillEl.style.height = `${value}%`;
  if (labelEl) labelEl.textContent = label;
  valueEl.textContent = display;
  tile.classList.toggle("gauge-high", value >= 22);
}

function buildWaveSvg() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 240 16");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  svg.classList?.add("slider-wave-svg");

  const waveBack = document.createElementNS("http://www.w3.org/2000/svg", "path");
  waveBack.classList?.add("slider-wave-path", "slider-wave-back");
  waveBack.setAttribute(
    "d",
    "M0 8 Q15 2 30 8 T60 8 T90 8 T120 8 T150 8 T180 8 T210 8 T240 8 V16 H0 Z"
  );

  const waveFront = document.createElementNS("http://www.w3.org/2000/svg", "path");
  waveFront.classList?.add("slider-wave-path", "slider-wave-front");
  waveFront.setAttribute(
    "d",
    "M0 8 Q15 14 30 8 T60 8 T90 8 T120 8 T150 8 T180 8 T210 8 T240 8 V16 H0 Z"
  );

  svg.append(waveBack, waveFront);
  return svg;
}

function renderSlider(tile, component, state, onInput) {
  tile.classList.add("widget-slider-tile");
  const label = asText(state.label, asText(component.label));
  const min = asNumber(state.min, 0);
  const max = asNumber(state.max, 100);
  const lo = Math.min(min, max);
  const hi = Math.max(min, max);
  const value = clamp(asNumber(state.value, lo), lo, hi);
  const span = hi - lo || 1;
  const pct = clamp(((value - lo) / span) * 100, 0, 100);

  const wrap = element("div", "slider-wave-wrap");
  wrap.style?.setProperty("--slider-pct", `${pct}%`);

  const track = element("div", "slider-wave-track");
  const fill = element("div", "slider-wave-fill");
  fill.append(buildWaveSvg());
  const thumb = element("div", "slider-wave-thumb");
  track.append(fill);

  const input = document.createElement("input");
  input.type = "range";
  input.className = "widget-slider";
  input.min = String(lo);
  input.max = String(hi);
  input.value = String(value);
  input.setAttribute("aria-label", label || "Slider");
  input.setAttribute("aria-orientation", "vertical");

  const readout = element("span", "widget-sub slider-value", `${Math.round(value)}%`);
  const send = makeThrottledInput(component.widget, onInput);

  function applyValue(nextRaw) {
    const next = clamp(Math.round(nextRaw), lo, hi);
    const nextPct = clamp(((next - lo) / span) * 100, 0, 100);
    tile._sliderLockUntil = Date.now() + 1200;
    input.value = String(next);
    wrap.style?.setProperty("--slider-pct", `${nextPct}%`);
    readout.textContent = `${next}%`;
    send(next);
  }

  input.addEventListener("input", () => {
    applyValue(asNumber(input.value, lo));
  });

  function updateFromPointer(event) {
    if (typeof wrap.getBoundingClientRect !== "function") return;
    const rect = wrap.getBoundingClientRect();
    if (!rect || rect.height <= 0) return;
    const ratio = clamp(1 - (event.clientY - rect.top) / rect.height, 0, 1);
    applyValue(lo + ratio * span);
  }

  wrap.addEventListener?.("pointerdown", (event) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    tile._sliderDragging = true;
    tile._sliderLockUntil = Date.now() + 1200;
    try {
      wrap.setPointerCapture?.(event.pointerId);
    } catch (error) {
      /* pointer capture optional */
    }
    updateFromPointer(event);
  });
  wrap.addEventListener?.("pointermove", (event) => {
    if (!tile._sliderDragging) return;
    updateFromPointer(event);
  });
  const stopDrag = () => {
    if (!tile._sliderDragging) return;
    tile._sliderDragging = false;
    tile._sliderLockUntil = Date.now() + 1200;
  };
  wrap.addEventListener?.("pointerup", stopDrag);
  wrap.addEventListener?.("pointercancel", stopDrag);

  wrap.append(track, thumb, input);
  tile.append(wrap, readout);
}

function renderButtons(tile, component, state, onInput) {
  const label = asText(state.label, asText(component.label));
  if (label) tile.append(element("span", "widget-label", label));
  const items = Array.isArray(state.items) ? state.items : [];
  const row = element("div", "widget-buttons");
  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "widget-button";
    let text = "Item";
    if (typeof item === "string" || typeof item === "number") {
      text = String(item);
    } else if (item && typeof item === "object") {
      text = asText(item.label, asText(item.name, asText(item.id, "Item")));
    }
    button.textContent = text;
    button.addEventListener("click", () => {
      try {
        onInput(component.widget, { item });
      } catch (error) {
        console.error("widget input failed", error);
      }
    });
    row.append(button);
  }
  if (!items.length) row.append(element("span", "widget-sub", "no items"));
  tile.append(row);
}

function renderBars(tile, component, state) {
  tile.classList.add("widget-cava-tile");
  const rawBars = Array.isArray(state.bars) ? state.bars : [];
  const count = rawBars.length > 0 ? rawBars.length : 64;

  let container = tile.querySelector?.(".cava-bars") || null;
  if (!container || container.children.length !== count) {
    tile.replaceChildren();
    container = element("div", "cava-bars");
    for (let i = 0; i < count; i += 1) {
      const bar = element("div", "cava-bar");
      container.append(bar);
    }
    tile.append(container);
  }

  for (let i = 0; i < count; i += 1) {
    const bar = container.children[i];
    if (!bar || !bar.style) continue;
    const level = clamp(asNumber(rawBars[i], 0), 0, 100);
    bar.style.height = `${Math.max(2, level)}%`;
  }
}

function renderGraph(tile, component, state) {
  tile.classList.add("widget-graph-tile");
  const label = asText(state.label, asText(component.label));
  const value = asText(state.value, "\u2014");
  const min = asNumber(state.min, 0);
  const max = asNumber(state.max, 100);
  const span = max - min || 1;
  const rawHistory = Array.isArray(state.history) ? state.history : [];

  let valueEl = tile.querySelector?.(".graph-value") || null;
  let labelEl = tile.querySelector?.(".graph-label") || null;
  let areaEl = tile.querySelector?.(".graph-area") || null;
  let lineEl = tile.querySelector?.(".graph-line") || null;

  if (!valueEl || !areaEl || !lineEl) {
    tile.replaceChildren();
    const header = element("div", "graph-header");
    valueEl = element("span", "graph-value", value);
    labelEl = element("span", "graph-label", label);
    header.append(valueEl, labelEl);

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 200 60");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    svg.classList?.add("graph-svg");

    areaEl = document.createElementNS("http://www.w3.org/2000/svg", "path");
    areaEl.classList?.add("graph-area");
    lineEl = document.createElementNS("http://www.w3.org/2000/svg", "path");
    lineEl.classList?.add("graph-line");
    svg.append(areaEl, lineEl);

    tile.append(header, svg);
  }

  valueEl.textContent = value;
  if (labelEl) labelEl.textContent = label;

  const points = rawHistory.length >= 2 ? rawHistory : [min, min];
  const lastIdx = points.length - 1;
  const coords = points.map((pt, idx) => {
    const x = (idx / lastIdx) * 200;
    const norm = clamp((asNumber(pt, min) - min) / span, 0, 1);
    const y = 56 - norm * 50;
    return { x, y };
  });
  let lineD = `M${coords[0].x.toFixed(1)},${coords[0].y.toFixed(1)}`;
  for (let i = 1; i < coords.length - 1; i += 1) {
    const midX = (coords[i].x + coords[i + 1].x) / 2;
    const midY = (coords[i].y + coords[i + 1].y) / 2;
    lineD += ` Q${coords[i].x.toFixed(1)},${coords[i].y.toFixed(1)} ${midX.toFixed(1)},${midY.toFixed(1)}`;
  }
  const last = coords[coords.length - 1];
  lineD += ` T${last.x.toFixed(1)},${last.y.toFixed(1)}`;
  const areaD = `${lineD} L200,60 L0,60 Z`;
  lineEl.setAttribute("d", lineD);
  areaEl.setAttribute("d", areaD);
}

function renderError(tile, component, state) {
  const label = asText(state.label, asText(component.label));
  if (label) tile.append(element("span", "widget-label", label));
  const message = asText(state.message, "Widget error");
  tile.classList.add("widget-error");
  tile.append(element("span", "widget-error-text", message));
}

export function renderWidget(tile, component, state, options = {}) {
  const supported = options.supported !== false;
  const onInput = options.onInput || (() => {});

  // Do not yank a slider out from under the user's finger or right after release.
  if (
    tile.dataset.view === "slider" &&
    (tile._sliderDragging ||
      (tile._sliderLockUntil && Date.now() < tile._sliderLockUntil) ||
      (document.activeElement && tile.contains(document.activeElement)))
  ) {
    return;
  }

  const view =
    state && typeof state === "object" && typeof state.view === "string"
      ? state.view
      : null;

  tile.dataset.view = view || "";
  if (!supported || !view || !KNOWN_VIEWS.has(view)) {
    renderUnsupported(tile, component);
    return;
  }

  if (view === "gauge" && tile.classList?.contains("widget-gauge-tile")) {
    try {
      renderGauge(tile, component, state);
      return;
    } catch (error) {
      console.error("widget render failed", error);
    }
  }

  if (view === "bars" && tile.classList?.contains("widget-cava-tile")) {
    try {
      renderBars(tile, component, state);
      return;
    } catch (error) {
      console.error("widget render failed", error);
    }
  }

  if (view === "graph" && tile.classList?.contains("widget-graph-tile")) {
    try {
      renderGraph(tile, component, state);
      return;
    } catch (error) {
      console.error("widget render failed", error);
    }
  }

  tile.replaceChildren();
  tile.classList.remove(
    "widget-unsupported",
    "widget-error",
    "widget-clock",
    "widget-gauge-tile",
    "gauge-high",
    "widget-slider-tile",
    "widget-cava-tile",
    "widget-graph-tile"
  );
  try {
    if (view === "text") renderText(tile, component, state);
    else if (view === "gauge") renderGauge(tile, component, state);
    else if (view === "slider") renderSlider(tile, component, state, onInput);
    else if (view === "buttons") renderButtons(tile, component, state, onInput);
    else if (view === "bars") renderBars(tile, component, state);
    else if (view === "graph") renderGraph(tile, component, state);
    else if (view === "error") renderError(tile, component, state);
  } catch (error) {
    console.error("widget render failed", error);
    renderUnsupported(tile, component);
  }
}
