/* Grid and tile construction plus responsive layout computation. */

import { createIcon } from "./icons.js";
import { renderWidget } from "./widgets.js";

const MIN_CELL_W = 84;
const MIN_CELL_H = 84;
const MAX_COLS = 10;
const DEFAULT_GAP = 12;
const MIN_AVAIL_HEIGHT = 180;

export function componentSpan(component) {
  const size = component && component.size ? component.size : {};
  const w = Number.isInteger(size.w) ? Math.min(6, Math.max(1, size.w)) : 1;
  const h = Number.isInteger(size.h) ? Math.min(6, Math.max(1, size.h)) : 1;
  return { w, h };
}

function normalizeSpan(span) {
  if (!span || typeof span !== "object") return { w: 1, h: 1 };
  const w = Number.isInteger(span.w) ? Math.min(6, Math.max(1, span.w)) : 1;
  const h = Number.isInteger(span.h) ? Math.min(6, Math.max(1, span.h)) : 1;
  return { w, h };
}

export function simulateDensePack(spans, cols) {
  const safeCols = Math.max(1, Math.floor(Number.isFinite(cols) ? cols : 1));
  if (!Array.isArray(spans) || spans.length === 0) {
    return { rows: 1, filledCells: 0, clampedCount: 0 };
  }

  const occupied = [];
  let rows = 1;
  let filledCells = 0;
  let clampedCount = 0;

  const ensureRow = (rowIndex) => {
    while (occupied.length <= rowIndex) {
      occupied.push(new Array(safeCols).fill(false));
    }
  };

  const fitsAt = (r, c, ew, h) => {
    for (let dr = 0; dr < h; dr += 1) {
      ensureRow(r + dr);
      const row = occupied[r + dr];
      for (let dc = 0; dc < ew; dc += 1) {
        if (row[c + dc]) return false;
      }
    }
    return true;
  };

  const placeAt = (r, c, ew, h) => {
    for (let dr = 0; dr < h; dr += 1) {
      ensureRow(r + dr);
      const row = occupied[r + dr];
      for (let dc = 0; dc < ew; dc += 1) {
        row[c + dc] = true;
      }
    }
  };

  for (const rawSpan of spans) {
    const { w, h } = normalizeSpan(rawSpan);
    const ew = w > safeCols ? safeCols : w;
    if (w > safeCols) clampedCount += 1;

    let placed = false;
    for (let r = 0; !placed; r += 1) {
      for (let c = 0; c <= safeCols - ew; c += 1) {
        if (!fitsAt(r, c, ew, h)) continue;
        placeAt(r, c, ew, h);
        rows = Math.max(rows, r + h);
        filledCells += ew * h;
        placed = true;
        break;
      }
    }
  }

  return { rows, filledCells, clampedCount };
}

export function chooseGridLayout({ width, height, components = [], gap = DEFAULT_GAP } = {}) {
  const safeGap = Number.isFinite(gap) && gap >= 0 ? gap : DEFAULT_GAP;
  const safeWidth = Number.isFinite(width) && width > 0 ? width : MIN_CELL_W;
  const safeHeight = Number.isFinite(height) && height > 0 ? height : MIN_AVAIL_HEIGHT;
  const list = Array.isArray(components) ? components : [];
  const spans = list.map((component) => componentSpan(component));
  const totalUnits = spans.reduce((sum, span) => sum + span.w * span.h, 0);

  const maxCols = Math.max(
    1,
    Math.min(MAX_COLS, Math.floor((safeWidth + safeGap) / (MIN_CELL_W + safeGap)))
  );

  let best = null;

  for (let cols = 1; cols <= maxCols; cols += 1) {
    const cellW = (safeWidth - safeGap * (cols - 1)) / cols;
    const pack = simulateDensePack(spans, cols);
    const cellH = Math.max(MIN_CELL_H, cellW);
    const totalHeight = pack.rows * cellH + safeGap * Math.max(0, pack.rows - 1);
    const overflowY = totalHeight > safeHeight + 1;

    const utilization = pack.filledCells / (pack.rows * cols);
    const verticalFill = Math.min(1, totalHeight / safeHeight);
    const aspectPenalty = Math.abs(Math.log(cellH / cellW));
    const crampedPenalty = cellW < 92 ? (92 - cellW) / 92 : 0;
    const oversizePenalty = cellW > 140 ? (cellW - 140) / 140 : 0;
    const scrollPenalty = overflowY
      ? 1.1 + Math.max(0, (totalHeight - safeHeight) / safeHeight) * 0.45
      : 0;
    const clampPenalty = pack.clampedCount * 2.5;

    const score =
      verticalFill * 2.2 +
      utilization * 1.6 -
      aspectPenalty * 0.7 -
      crampedPenalty * 0.8 -
      oversizePenalty * 1.1 -
      scrollPenalty -
      clampPenalty;

    const candidate = {
      cols,
      rows: pack.rows,
      cellW,
      cellH,
      gap: safeGap,
      totalHeight,
      overflowY,
      score,
      aspectPenalty,
    };

    if (!best) {
      best = candidate;
      continue;
    }

    if (candidate.score > best.score + 1e-9) {
      best = candidate;
    } else if (Math.abs(candidate.score - best.score) <= 1e-9) {
      if (candidate.aspectPenalty < best.aspectPenalty - 1e-9) {
        best = candidate;
      } else if (
        Math.abs(candidate.aspectPenalty - best.aspectPenalty) <= 1e-9 &&
        candidate.cellW > best.cellW
      ) {
        best = candidate;
      }
    }
  }

  return {
    cols: best.cols,
    rows: best.rows,
    cellW: best.cellW,
    cellH: best.cellH,
    gap: best.gap,
    totalHeight: best.totalHeight,
    overflowY: best.overflowY,
  };
}

function computeAvailableGridHeight(container) {
  const viewportH =
    (typeof window !== "undefined" && window.innerHeight) ||
    (typeof document !== "undefined" && document.documentElement
      ? document.documentElement.clientHeight
      : 0) ||
    640;
  const gridTop =
    typeof container.getBoundingClientRect === "function"
      ? container.getBoundingClientRect().top
      : 0;
  const hasComputedStyle = typeof getComputedStyle === "function";
  const bodyBottom =
    typeof document !== "undefined" && document.body
      ? hasComputedStyle
        ? parseFloat(getComputedStyle(document.body).paddingBottom) || 0
        : 0
      : 16;
  const gridBottom = hasComputedStyle
    ? parseFloat(getComputedStyle(container).paddingBottom) || 0
    : 0;
  const bottomReserve = bodyBottom + gridBottom;
  return Math.max(MIN_AVAIL_HEIGHT, viewportH - gridTop - bottomReserve);
}

function resolveGridGap(container, metrics) {
  if (Number.isFinite(metrics?.gap) && metrics.gap >= 0) return metrics.gap;
  if (typeof getComputedStyle === "function") {
    const parsed = parseFloat(getComputedStyle(container).columnGap);
    if (Number.isFinite(parsed) && parsed >= 0) return parsed;
  }
  return DEFAULT_GAP;
}

export function layoutGrid(container, components, metrics) {
  if (!container) return null;
  const width = metrics?.width ?? container.clientWidth;
  if (!Number.isFinite(width) || width <= 0) return null;

  const list = Array.isArray(components) ? components : [];
  const height = metrics?.height ?? computeAvailableGridHeight(container);
  const gap = resolveGridGap(container, metrics);
  const layout = chooseGridLayout({ width, height, components: list, gap });

  container.style.setProperty("--grid-cols", String(layout.cols));
  container.style.setProperty("--grid-row-h", `${Math.round(layout.cellH)}px`);
  container.style.setProperty(
    "--cell",
    `${Math.round(Math.min(layout.cellW, layout.cellH))}px`
  );
  container.style.gridTemplateColumns = `repeat(${layout.cols}, minmax(0, 1fr))`;
  container.style.gridAutoRows = "minmax(var(--grid-row-h), auto)";

  const hasCava = list.some((component) => component && component.widget === "cava");
  let cavaRow = null;
  let cavaMinHeight = 0;
  if (hasCava) {
    const aboveSpans = list
      .filter((component) => component && component.widget !== "cava")
      .map((component) => componentSpan(component));
    const abovePack = simulateDensePack(aboveSpans, layout.cols);
    const volComp = list.find((component) => component && component.widget === "volume");
    const volRows = volComp ? componentSpan(volComp).h : 0;
    const rowsAbove = Math.max(abovePack.rows, volRows);
    const usedAboveH = rowsAbove * layout.cellH + Math.max(0, rowsAbove - 1) * gap;
    const remainingH = height - usedAboveH - gap;
    cavaRow = rowsAbove + 1;
    if (remainingH > layout.cellH) {
      cavaMinHeight = Math.floor(remainingH);
    }
  }

  const children = container.children ? Array.from(container.children) : [];
  for (let i = 0; i < children.length; i += 1) {
    const tile = children[i];
    if (!tile || !tile.style) continue;
    const rawW = Number(tile.dataset?.spanW);
    const rawH = Number(tile.dataset?.spanH);
    const fallbackSpan = i < list.length ? componentSpan(list[i]) : { w: 1, h: 1 };
    const spanW = Number.isInteger(rawW) ? Math.min(6, Math.max(1, rawW)) : fallbackSpan.w;
    const spanH = Number.isInteger(rawH) ? Math.min(6, Math.max(1, rawH)) : fallbackSpan.h;
    if (tile.dataset?.widgetId === "volume" && layout.cols >= 2) {
      tile.style.gridColumn = `${layout.cols} / span 1`;
      tile.style.gridRow = `1 / span ${spanH}`;
      tile.style.minHeight = "";
    } else if (tile.dataset?.widgetId === "cava") {
      tile.style.gridColumn = "1 / -1";
      tile.style.gridRow = cavaRow ? `${cavaRow} / span ${spanH}` : `span ${spanH}`;
      tile.style.minHeight = cavaMinHeight > 0 ? `${cavaMinHeight}px` : "";
    } else {
      tile.style.gridColumn = `span ${Math.min(spanW, layout.cols)}`;
      tile.style.gridRow = `span ${spanH}`;
      tile.style.minHeight = "";
    }
  }

  // Re-check width if adding vertical rows triggered a classic scrollbar; preserve cols and cellH.
  if (metrics?.width == null) {
    const nextWidth = container.clientWidth;
    if (Number.isFinite(nextWidth) && nextWidth > 0 && nextWidth < width) {
      const nextCellW = (nextWidth - layout.gap * (layout.cols - 1)) / layout.cols;
      layout.cellW = nextCellW;
      container.style.setProperty(
        "--cell",
        `${Math.round(Math.min(nextCellW, layout.cellH))}px`
      );
    }
  }

  return layout;
}

function componentSignature(components) {
  if (!Array.isArray(components) || components.length === 0) return "";
  return components
    .map((component, index) => {
      const { w, h } = componentSpan(component);
      const id = component && typeof component.id === "string" ? component.id : `#${index}`;
      return `${id}:${w}x${h}`;
    })
    .join("|");
}

export function observeGridLayout(container, getComponents) {
  if (!container) return () => {};

  let disposed = false;
  let rafId = null;
  let lastKey = null;

  const readComponents = () => {
    const list = typeof getComponents === "function" ? getComponents() : getComponents;
    return Array.isArray(list) ? list : [];
  };

  const apply = () => {
    rafId = null;
    if (disposed) return;
    const width = container.clientWidth;
    if (!Number.isFinite(width) || width <= 0) return;
    const viewportHeight =
      (typeof window !== "undefined" && window.innerHeight) ||
      (typeof document !== "undefined" && document.documentElement
        ? document.documentElement.clientHeight
        : 0) ||
      0;
    const components = readComponents();
    const signature = componentSignature(components);
    const key = `${width}|${viewportHeight}|${signature}`;
    if (key === lastKey) return;
    layoutGrid(container, components);
    const settledWidth = container.clientWidth > 0 ? container.clientWidth : width;
    lastKey = `${settledWidth}|${viewportHeight}|${signature}`;
  };

  const schedule = () => {
    if (disposed || rafId !== null) return;
    if (typeof requestAnimationFrame === "function") {
      rafId = requestAnimationFrame(apply);
    } else {
      apply();
    }
  };

  let observer = null;
  if (typeof ResizeObserver === "function") {
    observer = new ResizeObserver(schedule);
    observer.observe(container);
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("resize", schedule);
    window.addEventListener("orientationchange", schedule);
  }
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("fullscreenchange", schedule);
  }

  schedule();

  return () => {
    disposed = true;
    if (rafId !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    if (typeof window !== "undefined" && typeof window.removeEventListener === "function") {
      window.removeEventListener("resize", schedule);
      window.removeEventListener("orientationchange", schedule);
    }
    if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
      document.removeEventListener("fullscreenchange", schedule);
    }
  };
}

function applySpan(tile, component, cols = 2) {
  const { w, h } = componentSpan(component);
  tile.dataset.spanW = String(w);
  tile.dataset.spanH = String(h);
  tile.style.gridColumn = `span ${Math.min(w, cols)}`;
  tile.style.gridRow = `span ${h}`;
}

function createButtonTile(component, handlers) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "tile tile-button";
  button.dataset.componentId = component.id;
  applySpan(button, component);

  button.append(createIcon(component.icon, component));
  const label = document.createElement("span");
  label.className = "tile-label";
  label.textContent =
    typeof component.label === "string" && component.label
      ? component.label
      : component.action || "";
  button.append(label);

  let pressed = false;
  button.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    pressed = true;
    button.classList.add("pressed");
    try {
      button.setPointerCapture(event.pointerId);
    } catch (error) {
      /* pointer capture is optional */
    }
  });

  const release = () => {
    if (!pressed) return false;
    pressed = false;
    button.classList.remove("pressed");
    return true;
  };

  button.addEventListener("pointerup", () => {
    if (release()) handlers?.onPress?.(component, button);
  });
  button.addEventListener("pointercancel", release);
  button.addEventListener("lostpointercapture", release);
  button.addEventListener("contextmenu", (event) => event.preventDefault());

  return button;
}

function createWidgetTile(component, handlers) {
  const tile = document.createElement("div");
  tile.className = "tile tile-widget";
  tile.dataset.componentId = component.id;
  applySpan(tile, component);
  const widgetId = typeof component.widget === "string" ? component.widget : "";
  tile.dataset.widgetId = widgetId;
  renderWidget(tile, component, handlers?.getWidgetState?.(widgetId), {
    supported: handlers?.isWidgetSupported ? handlers.isWidgetSupported(widgetId) : true,
    onInput: handlers?.onWidgetInput,
  });
  return tile;
}

/** Render one page and return a component id -> tile map. */
export function renderPage(container, page, handlers) {
  container.replaceChildren();
  const tiles = new Map();
  const rawComponents = page && Array.isArray(page.components) ? page.components : [];
  const components = [];
  for (const component of rawComponents) {
    if (!component || typeof component.id !== "string") continue;
    const tile =
      component.kind === "button"
        ? createButtonTile(component, handlers)
        : createWidgetTile(component, handlers);
    tiles.set(component.id, tile);
    components.push(component);
    container.append(tile);
  }
  if (container.clientWidth > 0) {
    layoutGrid(container, components);
  }
  return tiles;
}

/** Re-render only tiles that use the given widget id. */
export function updateWidgetTiles(tiles, page, widgetId, handlers) {
  const components = page && Array.isArray(page.components) ? page.components : [];
  for (const component of components) {
    if (!component || component.kind !== "widget" || component.widget !== widgetId) {
      continue;
    }
    const tile = tiles.get(component.id);
    if (!tile) continue;
    renderWidget(tile, component, handlers?.getWidgetState?.(widgetId), {
      supported: handlers?.isWidgetSupported ? handlers.isWidgetSupported(widgetId) : true,
      onInput: handlers?.onWidgetInput,
    });
  }
}
