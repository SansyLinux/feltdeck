/* Rendering for the generic widget state views. */

const KNOWN_VIEWS = new Set(["text", "gauge", "slider", "buttons", "error"]);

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
    if (elapsed >= 100) {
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
    }, 100 - elapsed);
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
  const label = asText(state.label, asText(component.label));
  const value = clamp(asNumber(state.value), 0, 100);
  if (label) tile.append(element("span", "widget-label", label));

  const track = element("div", "gauge-track");
  track.setAttribute("role", "progressbar");
  track.setAttribute("aria-valuemin", "0");
  track.setAttribute("aria-valuemax", "100");
  track.setAttribute("aria-valuenow", String(Math.round(value)));
  const fill = element("div", "gauge-fill");
  fill.style.width = `${value}%`;
  track.append(fill);
  tile.append(track, element("span", "widget-value gauge-value", `${Math.round(value)}%`));
}

function buildWaveSvg() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 240 24");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  svg.classList?.add("slider-wave-svg");

  const waveBack = document.createElementNS("http://www.w3.org/2000/svg", "path");
  waveBack.classList?.add("slider-wave-path", "slider-wave-back");
  waveBack.setAttribute(
    "d",
    "M0 12 Q15 4 30 12 T60 12 T90 12 T120 12 T150 12 T180 12 T210 12 T240 12 V24 H0 Z"
  );

  const waveFront = document.createElementNS("http://www.w3.org/2000/svg", "path");
  waveFront.classList?.add("slider-wave-path", "slider-wave-front");
  waveFront.setAttribute(
    "d",
    "M0 12 Q15 19 30 12 T60 12 T90 12 T120 12 T150 12 T180 12 T210 12 T240 12 V24 H0 Z"
  );

  svg.append(waveBack, waveFront);
  return svg;
}

function renderSlider(tile, component, state, onInput) {
  const label = asText(state.label, asText(component.label));
  const min = asNumber(state.min, 0);
  const max = asNumber(state.max, 100);
  const lo = Math.min(min, max);
  const hi = Math.max(min, max);
  const value = clamp(asNumber(state.value, lo), lo, hi);
  const span = hi - lo || 1;
  const pct = clamp(((value - lo) / span) * 100, 0, 100);

  const header = element("div", "slider-header");
  if (label) header.append(element("span", "widget-label", label));
  const readout = element("span", "widget-sub slider-value", `${Math.round(value)}%`);
  header.append(readout);
  tile.append(header);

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

  const send = makeThrottledInput(component.widget, onInput);
  input.addEventListener("input", () => {
    const next = clamp(asNumber(input.value, lo), lo, hi);
    const nextPct = clamp(((next - lo) / span) * 100, 0, 100);
    wrap.style?.setProperty("--slider-pct", `${nextPct}%`);
    readout.textContent = `${Math.round(next)}%`;
    send(next);
  });

  wrap.append(track, thumb, input);
  tile.append(wrap);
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

  // Do not yank a slider out from under the user's finger.
  if (
    tile.dataset.view === "slider" &&
    document.activeElement &&
    tile.contains(document.activeElement)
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

  tile.replaceChildren();
  tile.classList.remove("widget-unsupported", "widget-error", "widget-clock");
  try {
    if (view === "text") renderText(tile, component, state);
    else if (view === "gauge") renderGauge(tile, component, state);
    else if (view === "slider") renderSlider(tile, component, state, onInput);
    else if (view === "buttons") renderButtons(tile, component, state, onInput);
    else if (view === "error") renderError(tile, component, state);
  } catch (error) {
    console.error("widget render failed", error);
    renderUnsupported(tile, component);
  }
}
