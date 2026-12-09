/* 4-side edge-in editor mode: palette, inspector, and pointer drag-and-drop. */

import { uniqueComponentId, widgetDefaults } from "./state.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const DRAG_THRESHOLD_PX = 6;
const MAX_LABEL_LEN = 40;

const WIDGET_ICON_MAP = {
  clock: "schedule",
  volume: "music_note",
  cpu: "cpu",
  cpu_graph: "cpu",
  ram: "ram",
  ram_graph: "ram",
  temp: "temp",
  temp_graph: "temp",
  cava: "music_note",
};

export function clampSpan(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 1;
  return Math.min(6, Math.max(1, Math.round(num)));
}

export function truncateLabel(text, max = MAX_LABEL_LEN) {
  return String(text == null ? "" : text).slice(0, max);
}

export function buildPaletteItems(snapshot) {
  const rawWidgets = Array.isArray(snapshot?.widgets) ? snapshot.widgets : [];
  const rawActions = Array.isArray(snapshot?.actions) ? snapshot.actions : [];

  const widgets = [];
  const seenWidgets = new Set();
  for (const widgetId of rawWidgets) {
    if (typeof widgetId !== "string" || !widgetId || seenWidgets.has(widgetId)) continue;
    seenWidgets.add(widgetId);
    const defaults = widgetDefaults(widgetId);
    widgets.push({
      widgetId,
      label: truncateLabel(defaults.label || widgetId),
      size: {
        w: clampSpan(defaults.size?.w),
        h: clampSpan(defaults.size?.h),
      },
      icon: WIDGET_ICON_MAP[widgetId] || "apps",
    });
  }

  const actions = [];
  const seenActions = new Set();
  for (const action of rawActions) {
    if (!action || typeof action.id !== "string" || !action.id || seenActions.has(action.id)) {
      continue;
    }
    seenActions.add(action.id);
    actions.push({
      id: action.id,
      label: truncateLabel(
        typeof action.label === "string" && action.label ? action.label : action.id
      ),
      icon: typeof action.icon === "string" && action.icon ? action.icon : null,
      size: { w: 1, h: 1 },
    });
  }

  return { widgets, actions };
}

function pointRectDistanceSq(x, y, rect) {
  const dx = x < rect.left ? rect.left - x : x > rect.right ? x - rect.right : 0;
  const dy = y < rect.top ? rect.top - y : y > rect.bottom ? y - rect.bottom : 0;
  return dx * dx + dy * dy;
}

export function computeReorderTarget({
  clientX,
  clientY,
  tileRects = [],
  fromIndex = 0,
  totalCount = 0,
} = {}) {
  if (!Array.isArray(tileRects) || tileRects.length === 0 || totalCount <= 0) {
    return null;
  }

  let best = null;
  let bestDist = Infinity;

  for (const entry of tileRects) {
    if (!entry || !entry.rect) continue;
    const d = pointRectDistanceSq(clientX, clientY, entry.rect);
    if (d < bestDist) {
      bestDist = d;
      best = entry;
    }
  }

  if (!best) return null;

  const r = best.rect;
  const w = Math.max(1, r.width || r.right - r.left || 1);
  const h = Math.max(1, r.height || r.bottom - r.top || 1);
  const cx = r.left + w / 2;
  const cy = r.top + h / 2;
  const relX = (clientX - cx) / w;
  const relY = (clientY - cy) / h;

  const side =
    Math.abs(relX) >= Math.abs(relY)
      ? clientX < cx
        ? "before"
        : "after"
      : clientY < cy
        ? "before"
        : "after";

  const slotIndex = side === "before" ? best.index : best.index + 1;
  const rawFinal = slotIndex > fromIndex ? slotIndex - 1 : slotIndex;
  const finalIndex = Math.max(0, Math.min(totalCount - 1, rawFinal));

  return {
    targetId: best.id,
    targetIndex: best.index,
    side,
    slotIndex,
    finalIndex,
  };
}

function createEditPencilSvg() {
  if (typeof document === "undefined" || typeof document.createElementNS !== "function") {
    return null;
  }
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.classList.add("icon");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute(
    "d",
    "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04c.39-.39.39-1.02 0-1.41l-2.34-2.34a.996.996 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z"
  );
  path.setAttribute("fill", "currentColor");
  svg.append(path);
  return svg;
}

function pointInRect(x, y, rect) {
  if (!rect) return false;
  return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;
}

export function setupEditorUI({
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
  getSnapshot = () => null,
  getCurrentPage = () => null,
  setCurrentPageId = () => {},
  enqueueEdit = () => Promise.resolve(),
  onModeChange = () => {},
  onSelectChange = () => {},
  createIcon = () => null,
} = {}) {
  let editing = false;
  let selectedId = null;
  let pendingSelectId = null;
  let pendingMove = null;
  let pendingCount = 0;
  let activeDrag = null;

  if (editToggle) {
    const icon = createEditPencilSvg();
    if (icon) {
      if (typeof editToggle.replaceChildren === "function") {
        editToggle.replaceChildren(icon);
      } else {
        editToggle.textContent = "";
        editToggle.append?.(icon);
      }
    }
  }

  function updateSyncStatus() {
    if (!syncStatus) return;
    if (pendingCount > 0) {
      syncStatus.textContent = "Saving...";
      if (syncStatus.dataset) syncStatus.dataset.pending = "true";
    } else {
      syncStatus.textContent = "Saved";
      if (syncStatus.dataset) syncStatus.dataset.pending = "false";
    }
  }

  function clearDragVisuals() {
    if (!activeDrag) return;
    const {
      ghost,
      sourceTile,
      dropTile,
      dropTarget,
      moveListener,
      upListener,
      cancelListener,
      targetObj,
    } = activeDrag;

    targetObj?.removeEventListener?.("pointermove", moveListener);
    targetObj?.removeEventListener?.("pointerup", upListener);
    targetObj?.removeEventListener?.("pointercancel", cancelListener);

    ghost?.remove?.();
    sourceTile?.classList?.remove?.("tile-dragging");
    dropTile?.classList?.remove?.("tile-drop-before", "tile-drop-after");
    dropTarget?.classList?.remove?.("drop-target-active");
    activeDrag = null;
  }

  function findSelectedContext() {
    const snap = getSnapshot();
    const page = getCurrentPage();
    const components = Array.isArray(page?.components) ? page.components : [];
    const index = selectedId
      ? components.findIndex((comp) => comp && comp.id === selectedId)
      : -1;
    const component = index !== -1 ? components[index] : null;
    return { snap, page, components, index, component };
  }

  function dispatchEdit(ops) {
    return enqueueEdit(ops)
      .then((result) => {
        if (!result || result.reason || result.cancelled || !Number.isInteger(result.version)) {
          pendingMove = null;
          pendingSelectId = null;
        }
        return result;
      })
      .catch(() => {
        pendingMove = null;
        pendingSelectId = null;
      });
  }

  function moveComponentToPage(componentId, targetPageId) {
    const snap = getSnapshot();
    const pages = Array.isArray(snap?.pages) ? snap.pages : [];
    const targetPage = pages.find((p) => p && p.id === targetPageId);
    if (!targetPage) return;
    const targetIndex = Array.isArray(targetPage.components)
      ? targetPage.components.length
      : 0;
    pendingMove = { id: componentId, pageId: targetPageId };
    dispatchEdit([
      {
        op: "move_component",
        id: componentId,
        page_id: targetPageId,
        index: targetIndex,
      },
    ]);
  }

  function addWidgetFromPalette(item) {
    const snap = getSnapshot();
    const page = getCurrentPage();
    if (!snap || !page || !item?.widgetId) return;
    const id = uniqueComponentId(snap.pages, item.widgetId);
    const component = {
      id,
      kind: "widget",
      widget: item.widgetId,
      label: truncateLabel(item.label || item.widgetId),
      size: {
        w: clampSpan(item.size?.w),
        h: clampSpan(item.size?.h),
      },
    };
    pendingSelectId = id;
    dispatchEdit([
      {
        op: "add_component",
        page_id: page.id,
        component,
        index: null,
      },
    ]);
  }

  function addActionFromPalette(item) {
    const snap = getSnapshot();
    const page = getCurrentPage();
    if (!snap || !page || !item?.id) return;
    const id = uniqueComponentId(snap.pages, `action-${item.id}`);
    const component = {
      id,
      kind: "button",
      label: truncateLabel(item.label || item.id),
      icon: item.icon || null,
      size: { w: 1, h: 1 },
      action: item.id,
    };
    pendingSelectId = id;
    dispatchEdit([
      {
        op: "add_component",
        page_id: page.id,
        component,
        index: null,
      },
    ]);
  }

  function renderPalette(snap) {
    const { widgets, actions } = buildPaletteItems(snap);

    if (paletteWidgets && typeof document !== "undefined") {
      paletteWidgets.replaceChildren();
      for (const item of widgets) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "palette-item";
        btn.dataset.paletteKind = "widget";
        btn.dataset.widgetId = item.widgetId;

        const icon = createIcon(item.icon);
        if (icon) btn.append(icon);

        const copy = document.createElement("span");
        copy.className = "palette-item-copy";
        const lbl = document.createElement("span");
        lbl.className = "palette-item-label";
        lbl.textContent = item.label;
        const meta = document.createElement("span");
        meta.className = "palette-item-meta";
        meta.textContent = `${item.size.w}x${item.size.h}`;
        copy.append(lbl, meta);
        btn.append(copy);

        btn.addEventListener("click", () => addWidgetFromPalette(item));
        paletteWidgets.append(btn);
      }
    }

    if (paletteActions && typeof document !== "undefined") {
      paletteActions.replaceChildren();
      for (const item of actions) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "palette-item";
        btn.dataset.paletteKind = "action";
        btn.dataset.actionId = item.id;

        const icon = createIcon(item.icon, { action: item.id, icon: item.icon });
        if (icon) btn.append(icon);

        const copy = document.createElement("span");
        copy.className = "palette-item-copy";
        const lbl = document.createElement("span");
        lbl.className = "palette-item-label";
        lbl.textContent = item.label;
        const meta = document.createElement("span");
        meta.className = "palette-item-meta";
        meta.textContent = "1x1";
        copy.append(lbl, meta);
        btn.append(copy);

        btn.addEventListener("click", () => addActionFromPalette(item));
        paletteActions.append(btn);
      }
    }
  }

  function renderBottomPanel(snap, page, components, selectedIndex) {
    if (movePrev) {
      movePrev.disabled = selectedIndex < 0 || selectedIndex <= 0;
    }
    if (moveNext) {
      moveNext.disabled = selectedIndex < 0 || selectedIndex >= components.length - 1;
    }
    if (pageDrops && typeof document !== "undefined") {
      pageDrops.replaceChildren();
      const pages = Array.isArray(snap?.pages) ? snap.pages : [];
      for (const p of pages) {
        if (!p || typeof p.id !== "string") continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "editor-page-drop";
        btn.dataset.pageId = p.id;
        btn.textContent = typeof p.name === "string" && p.name ? p.name : p.id;
        if (page && p.id === page.id) {
          btn.classList.add("active-page");
          btn.setAttribute("aria-current", "page");
        }
        btn.addEventListener("click", () => {
          if (selectedId && page && p.id !== page.id) {
            moveComponentToPage(selectedId, p.id);
          } else if (page && p.id !== page.id) {
            setCurrentPageId(p.id);
          }
        });
        pageDrops.append(btn);
      }
    }
  }

  function renderInspector(snap, page, comp) {
    if (!comp) {
      if (inspectorEmpty) inspectorEmpty.hidden = false;
      if (inspectorBody) inspectorBody.hidden = true;
      return;
    }

    if (inspectorEmpty) inspectorEmpty.hidden = true;
    if (inspectorBody) inspectorBody.hidden = false;

    const labelText =
      typeof comp.label === "string" && comp.label
        ? comp.label
        : comp.action || comp.widget || comp.id;
    if (inspectorTitle) inspectorTitle.textContent = labelText;
    if (inspectorKind) {
      inspectorKind.textContent =
        comp.kind === "widget"
          ? `Widget (${comp.widget || "custom"})`
          : "Button";
    }

    const w = clampSpan(comp.size?.w);
    const h = clampSpan(comp.size?.h);

    if (inspectorPresets?.children) {
      for (const pill of Array.from(inspectorPresets.children)) {
        const pw = Number(pill.dataset?.w);
        const ph = Number(pill.dataset?.h);
        pill.setAttribute?.("aria-pressed", pw === w && ph === h ? "true" : "false");
      }
    }

    if (wVal) wVal.textContent = String(w);
    if (hVal) hVal.textContent = String(h);
    if (wDec) wDec.disabled = w <= 1;
    if (wInc) wInc.disabled = w >= 6;
    if (hDec) hDec.disabled = h <= 1;
    if (hInc) hInc.disabled = h >= 6;

    if (inspectorPages && typeof document !== "undefined") {
      inspectorPages.replaceChildren();
      const pages = Array.isArray(snap?.pages) ? snap.pages : [];
      for (const p of pages) {
        if (!p || typeof p.id !== "string") continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inspector-pill";
        btn.dataset.pageId = p.id;
        btn.textContent = typeof p.name === "string" && p.name ? p.name : p.id;
        const isCurrent = Boolean(page && p.id === page.id);
        btn.disabled = isCurrent;
        btn.setAttribute("aria-pressed", isCurrent ? "true" : "false");
        btn.addEventListener("click", () => {
          if (!isCurrent) {
            moveComponentToPage(comp.id, p.id);
          }
        });
        inspectorPages.append(btn);
      }
    }

    const isButton = comp.kind === "button";
    if (inspectorButtonSection) {
      inspectorButtonSection.hidden = !isButton;
    }

    if (isButton) {
      if (inspectorAction && typeof document !== "undefined") {
        inspectorAction.replaceChildren();
        const actions = Array.isArray(snap?.actions) ? snap.actions : [];
        let matched = false;
        if (!comp.action) {
          const placeholder = document.createElement("option");
          placeholder.value = "";
          placeholder.textContent = "Select action...";
          inspectorAction.append(placeholder);
        }
        for (const act of actions) {
          if (!act || typeof act.id !== "string" || !act.id) continue;
          const opt = document.createElement("option");
          opt.value = act.id;
          opt.textContent =
            typeof act.label === "string" && act.label ? act.label : act.id;
          if (act.id === comp.action) matched = true;
          inspectorAction.append(opt);
        }
        if (typeof comp.action === "string" && comp.action && !matched) {
          const fallbackOpt = document.createElement("option");
          fallbackOpt.value = comp.action;
          fallbackOpt.textContent = comp.action;
          inspectorAction.append(fallbackOpt);
        }
        inspectorAction.value = typeof comp.action === "string" ? comp.action : "";
      }

      if (inspectorFullLogo) {
        const isFull = Boolean(comp.config && comp.config.fullLogo === true);
        inspectorFullLogo.setAttribute("aria-checked", isFull ? "true" : "false");
        if (inspectorFullLogo.dataset) {
          inspectorFullLogo.dataset.checked = isFull ? "true" : "false";
        }
      }
    }
  }

  function refresh() {
    const snap = getSnapshot();
    let page = getCurrentPage();

    if (pendingMove && snap && Array.isArray(snap.pages)) {
      const targetPage = snap.pages.find((p) => p && p.id === pendingMove.pageId);
      const movedFound = targetPage?.components?.some?.(
        (c) => c && c.id === pendingMove.id
      );
      if (movedFound) {
        const movedId = pendingMove.id;
        const targetId = pendingMove.pageId;
        pendingMove = null;
        selectedId = movedId;
        if (!page || page.id !== targetId) {
          setCurrentPageId(targetId);
          return;
        }
      }
    }

    const components = Array.isArray(page?.components) ? page.components : [];

    if (pendingSelectId) {
      const added = components.find((c) => c && c.id === pendingSelectId);
      if (added) {
        selectedId = pendingSelectId;
        pendingSelectId = null;
        onSelectChange(selectedId);
      }
    }

    let selectedIndex = selectedId
      ? components.findIndex((c) => c && c.id === selectedId)
      : -1;
    let selectedComp = selectedIndex !== -1 ? components[selectedIndex] : null;

    if (selectedId && !selectedComp) {
      selectedId = null;
      selectedIndex = -1;
    }

    if (pageLabel) {
      pageLabel.textContent = page
        ? typeof page.name === "string" && page.name
          ? page.name
          : page.id
        : "";
    }

    updateSyncStatus();
    renderPalette(snap);
    renderInspector(snap, page, selectedComp);
    renderBottomPanel(snap, page, components, selectedIndex);
  }

  function setSelectedId(nextId) {
    const normalized = typeof nextId === "string" && nextId ? nextId : null;
    if (normalized === selectedId) {
      refresh();
      return;
    }
    selectedId = normalized;
    onSelectChange(selectedId);
    refresh();
  }

  function setEditing(next) {
    const value = Boolean(next);
    if (value === editing) return editing;
    editing = value;

    if (!editing) {
      clearDragVisuals();
      selectedId = null;
      pendingSelectId = null;
      pendingMove = null;
    }

    app?.classList?.toggle?.("is-editing", editing);
    editToggle?.setAttribute?.("aria-pressed", editing ? "true" : "false");
    for (const panel of [topPanel, leftPanel, rightPanel, bottomPanel]) {
      panel?.setAttribute?.("aria-hidden", editing ? "false" : "true");
    }

    refresh();
    onModeChange(editing);
    return editing;
  }

  function toggle() {
    return setEditing(!editing);
  }

  function updateSelectedSize(nextW, nextH) {
    const { component } = findSelectedContext();
    if (!component) return;
    const w = clampSpan(nextW);
    const h = clampSpan(nextH);
    const curW = clampSpan(component.size?.w);
    const curH = clampSpan(component.size?.h);
    if (w === curW && h === curH) return;
    dispatchEdit([
      {
        op: "update_component",
        id: component.id,
        fields: { size: { w, h } },
      },
    ]);
  }

  function stepSelectedOrder(delta) {
    const { page, components, index, component } = findSelectedContext();
    if (!page || !component || index < 0) return;
    const nextIndex = Math.max(0, Math.min(components.length - 1, index + delta));
    if (nextIndex === index) return;
    dispatchEdit([
      {
        op: "move_component",
        id: component.id,
        page_id: page.id,
        index: nextIndex,
      },
    ]);
  }

  function onTilePointerDown(event, component, tileEl) {
    if (!editing || !component || !tileEl) return;
    if (event.pointerType === "mouse" && event.button !== 0) return;
    clearDragVisuals();

    const startX = Number(event.clientX ?? 0);
    const startY = Number(event.clientY ?? 0);
    const pointerId = event.pointerId;
    const targetObj = typeof window !== "undefined" && window.addEventListener
      ? window
      : typeof document !== "undefined" && document.addEventListener
        ? document
        : null;
    if (!targetObj) return;

    let dragging = false;
    let ghost = null;
    let dropTile = null;
    let dropSide = null;
    let dropTarget = null;
    let activePageDropId = null;
    let lastReorder = null;

    const getPageDropCandidates = (currentPageId) => {
      const candidates = [];
      for (const parent of [pageDrops, tabs]) {
        if (!parent?.children) continue;
        for (const child of Array.from(parent.children)) {
          const pid = child?.dataset?.pageId;
          if (!pid || pid === currentPageId) continue;
          if (typeof child.getBoundingClientRect !== "function") continue;
          candidates.push(child);
        }
      }
      return candidates;
    };

    const getTileRects = () => {
      if (!grid?.children) return [];
      const out = [];
      const list = Array.from(grid.children);
      for (let i = 0; i < list.length; i += 1) {
        const el = list[i];
        const id = el?.dataset?.componentId;
        if (!id || typeof el.getBoundingClientRect !== "function") continue;
        out.push({ id, index: i, el, rect: el.getBoundingClientRect() });
      }
      return out;
    };

    const startDragging = (ev) => {
      dragging = true;
      setSelectedId(component.id);
      tileEl.classList?.add?.("tile-dragging");

      if (typeof document !== "undefined" && document.body?.append) {
        const rect =
          typeof tileEl.getBoundingClientRect === "function"
            ? tileEl.getBoundingClientRect()
            : { width: 96, height: 96 };
        ghost =
          typeof tileEl.cloneNode === "function"
            ? tileEl.cloneNode(true)
            : document.createElement("div");
        if (ghost.removeAttribute) ghost.removeAttribute("id");
        ghost.className = `${tileEl.className || "tile"} editor-drag-ghost`;
        ghost.classList?.remove?.("tile-dragging", "tile-selected");
        const gw = Math.max(64, Math.min(180, Math.round(rect.width || 96)));
        const gh = Math.max(64, Math.min(180, Math.round(rect.height || 96)));
        ghost.style.width = `${gw}px`;
        ghost.style.height = `${gh}px`;
        ghost.style.left = `${ev.clientX}px`;
        ghost.style.top = `${ev.clientY}px`;
        document.body.append(ghost);
        activeDrag.ghost = ghost;
      }
    };

    const clearIndicators = () => {
      if (dropTile) {
        dropTile.classList?.remove?.("tile-drop-before", "tile-drop-after");
        dropTile = null;
      }
      dropSide = null;
      if (dropTarget) {
        dropTarget.classList?.remove?.("drop-target-active");
        dropTarget = null;
      }
      activeDrag.dropTile = null;
      activeDrag.dropTarget = null;
    };

    const moveListener = (ev) => {
      if (pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== pointerId) {
        return;
      }
      const cx = Number(ev.clientX ?? startX);
      const cy = Number(ev.clientY ?? startY);

      if (!dragging) {
        if (Math.hypot(cx - startX, cy - startY) < DRAG_THRESHOLD_PX) return;
        startDragging(ev);
      }

      if (ghost) {
        ghost.style.left = `${cx}px`;
        ghost.style.top = `${cy}px`;
      }

      clearIndicators();

      const page = getCurrentPage();
      const pageId = page?.id || "";
      const components = Array.isArray(page?.components) ? page.components : [];
      const fromIndex = components.findIndex((c) => c && c.id === component.id);

      activePageDropId = null;
      lastReorder = null;

      for (const candidate of getPageDropCandidates(pageId)) {
        if (pointInRect(cx, cy, candidate.getBoundingClientRect())) {
          dropTarget = candidate;
          activePageDropId = candidate.dataset.pageId;
          dropTarget.classList?.add?.("drop-target-active");
          activeDrag.dropTarget = dropTarget;
          return;
        }
      }

      const tileRects = getTileRects();
      const reorder = computeReorderTarget({
        clientX: cx,
        clientY: cy,
        tileRects,
        fromIndex: fromIndex >= 0 ? fromIndex : 0,
        totalCount: tileRects.length,
      });

      if (reorder) {
        lastReorder = reorder;
        const matched = tileRects.find((t) => t.id === reorder.targetId);
        if (matched) {
          dropTile = matched.el;
          dropSide = reorder.side;
          dropTile.classList?.add?.(
            dropSide === "before" ? "tile-drop-before" : "tile-drop-after"
          );
          activeDrag.dropTile = dropTile;
        }
      }
    };

    const finishDrag = (commit) => {
      const wasDragging = dragging;
      const targetPageId = activePageDropId;
      const reorder = lastReorder;
      clearDragVisuals();

      if (!wasDragging) return;
      tileEl._suppressEditorClick = true;

      if (!commit) return;

      const page = getCurrentPage();
      if (!page) return;

      if (targetPageId && targetPageId !== page.id) {
        moveComponentToPage(component.id, targetPageId);
        return;
      }

      const components = Array.isArray(page.components) ? page.components : [];
      const fromIndex = components.findIndex((c) => c && c.id === component.id);
      if (reorder && fromIndex >= 0 && reorder.finalIndex !== fromIndex) {
        dispatchEdit([
          {
            op: "move_component",
            id: component.id,
            page_id: page.id,
            index: reorder.finalIndex,
          },
        ]);
      }
    };

    const upListener = (ev) => {
      if (pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== pointerId) {
        return;
      }
      finishDrag(true);
    };

    const cancelListener = (ev) => {
      if (pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== pointerId) {
        return;
      }
      finishDrag(false);
    };

    activeDrag = {
      ghost: null,
      sourceTile: tileEl,
      dropTile: null,
      dropTarget: null,
      moveListener,
      upListener,
      cancelListener,
      targetObj,
    };

    targetObj.addEventListener("pointermove", moveListener);
    targetObj.addEventListener("pointerup", upListener);
    targetObj.addEventListener("pointercancel", cancelListener);
  }

  // Wire static controls
  editToggle?.addEventListener?.("click", () => toggle());
  exitButton?.addEventListener?.("click", () => setEditing(false));

  if (inspectorPresets?.children) {
    for (const pill of Array.from(inspectorPresets.children)) {
      pill.addEventListener?.("click", () => {
        const w = Number(pill.dataset?.w);
        const h = Number(pill.dataset?.h);
        if (Number.isFinite(w) && Number.isFinite(h)) {
          updateSelectedSize(w, h);
        }
      });
    }
  }

  wDec?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component) return;
    updateSelectedSize(clampSpan(component.size?.w) - 1, clampSpan(component.size?.h));
  });
  wInc?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component) return;
    updateSelectedSize(clampSpan(component.size?.w) + 1, clampSpan(component.size?.h));
  });
  hDec?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component) return;
    updateSelectedSize(clampSpan(component.size?.w), clampSpan(component.size?.h) - 1);
  });
  hInc?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component) return;
    updateSelectedSize(clampSpan(component.size?.w), clampSpan(component.size?.h) + 1);
  });

  inspectorAction?.addEventListener?.("change", () => {
    const { snap, component } = findSelectedContext();
    if (!component || component.kind !== "button") return;
    const chosenId = inspectorAction.value;
    if (!chosenId) return;
    const actions = Array.isArray(snap?.actions) ? snap.actions : [];
    const chosen = actions.find((a) => a && a.id === chosenId);
    const nextLabel = chosen
      ? truncateLabel(chosen.label || chosen.id)
      : truncateLabel(chosenId);
    const nextIcon = chosen
      ? typeof chosen.icon === "string" && chosen.icon
        ? chosen.icon
        : null
      : component.icon || null;
    dispatchEdit([
      {
        op: "update_component",
        id: component.id,
        fields: {
          action: chosenId,
          label: nextLabel,
          icon: nextIcon,
        },
      },
    ]);
  });

  inspectorFullLogo?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component || component.kind !== "button") return;
    const next = !(component.config && component.config.fullLogo === true);
    dispatchEdit([
      {
        op: "update_component",
        id: component.id,
        fields: {
          config: {
            ...(component.config && typeof component.config === "object"
              ? component.config
              : {}),
            fullLogo: next,
          },
        },
      },
    ]);
  });

  inspectorRemove?.addEventListener?.("click", () => {
    const { component } = findSelectedContext();
    if (!component) return;
    dispatchEdit([{ op: "remove_component", id: component.id }]);
  });

  movePrev?.addEventListener?.("click", () => stepSelectedOrder(-1));
  moveNext?.addEventListener?.("click", () => stepSelectedOrder(1));

  return {
    isEditing: () => editing,
    setEditing,
    toggle,
    getSelectedId: () => selectedId,
    setSelectedId,
    onTilePointerDown,
    refresh,
    setPendingCount(count) {
      pendingCount = Math.max(0, Number(count) || 0);
      updateSyncStatus();
    },
    destroy() {
      clearDragVisuals();
    },
  };
}
