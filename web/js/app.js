/* Feltdeck web client: pairing, connection lifecycle and rendering. */

import { Connection } from "./net.js";
import * as state from "./state.js";
import { layoutGrid, observeGridLayout, renderPage, updateWidgetTiles } from "./grid.js";
import { createIcon } from "./icons.js";
import {
  applyThemePack,
  createPressGate,
  readNoCooldown,
  readThemePack,
  setupSettingsUI,
  writeThemePack,
} from "./settings.js";

const TOKEN_KEY = "feltdeck.token";
const PAGE_KEY = "feltdeck.page";

const els = {
  app: document.getElementById("app"),
  pairing: document.getElementById("pairing"),
  grid: document.getElementById("grid"),
  tabs: document.getElementById("tabs"),
  status: document.getElementById("status"),
  toast: document.getElementById("toast"),
  form: document.getElementById("pair-form"),
  code: document.getElementById("pair-code"),
  pairMessage: document.getElementById("pair-message"),
  dialog: document.getElementById("confirm-dialog"),
  confirmText: document.getElementById("confirm-text"),
  confirmOk: document.getElementById("confirm-ok"),
  confirmCancel: document.getElementById("confirm-cancel"),
  fullscreen: document.getElementById("fullscreen"),
  settingsButton: document.getElementById("settings-button"),
  settingsDialog: document.getElementById("settings-dialog"),
  settingsClose: document.getElementById("settings-close"),
  noCooldownSwitch: document.getElementById("setting-no-cooldown"),
  noCooldownState: document.getElementById("setting-no-cooldown-state"),
  themePackGroup: document.getElementById("setting-theme-pack"),
};

let connection = null;
let mode = "idle";
let pendingCode = null;
let token = "";
let tiles = new Map();
let widgetStates = new Map();
let subscribed = new Set();
let activeConfirm = null;
let currentPageId = null;
let noCooldownEnabled = readNoCooldown();
let themePack = applyThemePack(readThemePack());
let settingsUI = null;
let stopGridObserver = null;
let toastTimer = null;

const flashTimers = new WeakMap();
const pressGate = createPressGate({
  isNoCooldown: () => noCooldownEnabled,
});

const DEFAULT_PAIR_TEXT = "Enter the 8-character code shown on your desktop.";

// --- small helpers -------------------------------------------------------------

function readToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch (error) {
    return "";
  }
}

function writeToken(value) {
  try {
    localStorage.setItem(TOKEN_KEY, value);
  } catch (error) {
    console.warn("could not persist token", error);
  }
}

function clearToken() {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch (error) {
    console.warn("could not clear token", error);
  }
}

function readPageId() {
  try {
    return sessionStorage.getItem(PAGE_KEY) || "";
  } catch (error) {
    return "";
  }
}

function writePageId(pageId) {
  try {
    sessionStorage.setItem(PAGE_KEY, pageId);
  } catch (error) {
    /* sessionStorage can be unavailable */
  }
}

function normalizeCode(value) {
  return String(value || "")
    .replace(/\s+/g, "")
    .toUpperCase()
    .slice(0, 8);
}

function deviceName() {
  const ua = navigator.userAgent || "";
  if (/Android/i.test(ua)) return "Android";
  if (/iPhone/i.test(ua)) return "iPhone";
  if (/iPad/i.test(ua)) return "iPad";
  if (/Windows/i.test(ua)) return "Windows";
  if (/CrOS/i.test(ua)) return "Chromebook";
  if (/Macintosh|Mac OS X/i.test(ua)) return "Mac";
  if (/Linux/i.test(ua)) return "Linux";
  return "Browser";
}

function currentPageComponents() {
  const page = pageFor(snapshot());
  return page && Array.isArray(page.components) ? page.components : [];
}

function refreshGridLayout() {
  if (!els.app || els.app.hidden || !els.grid) return;
  layoutGrid(els.grid, currentPageComponents());
}

function showApp() {
  els.pairing.hidden = true;
  els.app.hidden = false;
  refreshGridLayout();
}

function showPairing(message) {
  settingsUI?.close();
  settleConfirm(false);
  els.app.hidden = true;
  els.pairing.hidden = false;
  els.pairMessage.textContent = message || DEFAULT_PAIR_TEXT;
  if (pendingCode) els.code.value = pendingCode;
}

function setStatus(status) {
  const labels = { connecting: "connecting", connected: "connected", offline: "offline" };
  els.status.textContent = labels[status] || status;
  els.status.dataset.status = status;
}

function showToast(message) {
  els.toast.textContent = String(message == null ? "" : message);
  els.toast.classList.add("show");
  if (toastTimer !== null) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastTimer = null;
    els.toast.classList.remove("show");
  }, 2800);
}

function flashTile(tile) {
  if (!tile) return;
  const previous = flashTimers.get(tile);
  if (previous !== undefined) {
    clearTimeout(previous);
  }
  tile.classList.remove("flash");
  void tile.offsetWidth;
  tile.classList.add("flash");
  const timer = setTimeout(() => {
    if (flashTimers.get(tile) === timer) {
      flashTimers.delete(tile);
    }
    tile.classList.remove("flash");
  }, 700);
  flashTimers.set(tile, timer);
}

function removeCodeFromUrl() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has("code")) return;
  url.searchParams.delete("code");
  history.replaceState(null, "", url.toString());
}

// --- confirm dialog ------------------------------------------------------------

function settleConfirm(value) {
  const active = activeConfirm;
  if (!active) return;
  activeConfirm = null;
  if (typeof els.dialog.close === "function" && els.dialog.open) {
    els.dialog.close();
  } else {
    els.dialog.removeAttribute("open");
  }
  active.resolve(value);
}

function confirmDialog(message) {
  if (activeConfirm) settleConfirm(false);
  return new Promise((resolve) => {
    activeConfirm = { resolve };
    els.confirmText.textContent = String(message || "");
    if (typeof els.dialog.showModal === "function") {
      els.dialog.showModal();
    } else {
      els.dialog.setAttribute("open", "");
    }
  });
}

// --- widget support ------------------------------------------------------------

function snapshot() {
  return state.getSnapshot();
}

function isWidgetSupported(widgetId) {
  const snap = snapshot();
  return Boolean(snap && Array.isArray(snap.widgets) && snap.widgets.includes(widgetId));
}

const widgetHandlers = {
  getWidgetState(widgetId) {
    return widgetStates.get(widgetId);
  },
  isWidgetSupported,
  onWidgetInput(widgetId, data) {
    if (!connection) return;
    connection.send("widget.input", { widget: widgetId, data });
  },
};

const componentHandlers = {
  onPress(component, tile) {
    pressComponent(component, tile);
  },
  getWidgetState: widgetHandlers.getWidgetState,
  isWidgetSupported: widgetHandlers.isWidgetSupported,
  onWidgetInput: widgetHandlers.onWidgetInput,
};

function subscribeWidgets() {
  const snap = snapshot();
  if (!snap || !connection) return;
  const used = new Set();
  for (const page of snap.pages) {
    if (!page || !Array.isArray(page.components)) continue;
    for (const component of page.components) {
      if (component && component.kind === "widget" && typeof component.widget === "string") {
        used.add(component.widget);
      }
    }
  }
  for (const widgetId of used) {
    if (subscribed.has(widgetId)) continue;
    subscribed.add(widgetId);
    connection.send("widget.subscribe", { widget: widgetId });
  }
}

// --- action presses ------------------------------------------------------------

async function pressComponent(component, tile) {
  if (!component || typeof component.action !== "string" || !component.action) {
    showToast("No action configured");
    return;
  }
  if (!pressGate.canPress(component.id)) return;

  if (typeof navigator.vibrate === "function") {
    try {
      navigator.vibrate(10);
    } catch (error) {
      /* vibration is optional */
    }
  }

  const label =
    typeof component.label === "string" && component.label
      ? component.label
      : component.action;

  if (component.confirm) {
    const accepted = await confirmDialog(`Run ${label}?`);
    if (!accepted) return;
  }

  if (!connection) {
    showToast("Offline");
    return;
  }

  try {
    const result = await connection.request("action.run", { action: component.action });
    if (result && result.ok) {
      showToast(`${label}: started`);
    } else {
      showToast(result && result.error ? String(result.error) : "Action failed");
      flashTile(tile);
    }
  } catch (error) {
    showToast(error && error.message ? error.message : "Action failed");
    flashTile(tile);
  }
}

// --- page rendering ------------------------------------------------------------

function pageFor(snap) {
  if (!snap || !Array.isArray(snap.pages) || !snap.pages.length) return null;
  let page = snap.pages.find((candidate) => candidate && candidate.id === currentPageId);
  if (!page) page = snap.pages.find((candidate) => candidate && candidate.id === readPageId());
  if (!page) page = snap.pages[0];
  if (!page) return null;
  if (page.id !== currentPageId) {
    currentPageId = page.id;
    writePageId(page.id);
  }
  return page;
}

function renderTabs(snap) {
  const pages = snap && Array.isArray(snap.pages) ? snap.pages : [];
  els.tabs.replaceChildren();
  if (pages.length <= 1) {
    els.tabs.hidden = true;
    return;
  }
  els.tabs.hidden = false;
  for (const page of pages) {
    if (!page || typeof page.id !== "string") continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "tab";
    button.textContent = typeof page.name === "string" ? page.name : page.id;
    button.dataset.pageId = page.id;
    if (page.id === currentPageId) {
      button.classList.add("active");
      button.setAttribute("aria-current", "page");
    }
    button.addEventListener("click", () => {
      currentPageId = page.id;
      writePageId(page.id);
      render();
    });
    els.tabs.append(button);
  }
}

function render() {
  const snap = snapshot();
  const page = pageFor(snap);
  renderTabs(snap);
  if (!page) {
    els.grid.replaceChildren();
    tiles = new Map();
    return;
  }
  tiles = renderPage(els.grid, page, componentHandlers);
  refreshGridLayout();
}

// --- connection -----------------------------------------------------------------

function onSnapshot(payload) {
  if (!state.setSnapshot(payload)) return;
  widgetStates.clear();
  showApp();
  render();
  subscribeWidgets();
}

function onPatch(payload) {
  if (!state.applyPatch(payload)) {
    if (connection) connection.forceReconnect();
    return;
  }
  render();
  subscribeWidgets();
}

function onWidgetState(payload) {
  if (!payload || typeof payload.widget !== "string") return;
  widgetStates.set(payload.widget, payload.state);
  const snap = snapshot();
  const page = pageFor(snap);
  if (!page) return;
  updateWidgetTiles(tiles, page, payload.widget, widgetHandlers);
}

async function onOpen() {
  subscribed.clear();
  widgetStates.clear();

  try {
    if (mode === "pair") {
      if (!pendingCode) {
        if (connection) connection.stop();
        showPairing();
        return;
      }
      const paired = await connection.request("pair", {
        code: pendingCode,
        device_name: deviceName(),
      });
      if (!paired || typeof paired.token !== "string" || !paired.token) {
        throw new Error("Pairing response did not include a token");
      }
      token = paired.token;
      writeToken(token);
      pendingCode = null;
      mode = "hello";
    }

    if (!token) {
      if (connection) connection.stop();
      showPairing();
      return;
    }

    await connection.request("hello", { token, device_name: deviceName() });
    connection.markConnected();
    showApp();
    removeCodeFromUrl();
  } catch (error) {
    const unauthorized = error && error.code === "unauthorized";
    if (unauthorized) {
      if (mode === "hello") {
        token = "";
        clearToken();
      }
      if (connection) connection.stop();
      showPairing(error.message || "Pairing rejected.");
      return;
    }
    console.error("handshake failed", error);
    if (connection) connection.forceReconnect();
  }
}

function onClose(code) {
  if (code === 4001) {
    if (token) {
      token = "";
      clearToken();
    }
    if (connection) connection.stop();
    showPairing("Pairing token was rejected.");
  }
}

function onServerError(payload) {
  if (payload && typeof payload.message === "string") showToast(payload.message);
}

function startConnection(nextMode) {
  if (connection) connection.stop();
  mode = nextMode;
  connection = new Connection({
    onOpen,
    onClose,
    onStatus: setStatus,
    onSnapshot,
    onPatch,
    onWidgetState,
    onError: onServerError,
  });
  connection.start();
}

// --- boot ----------------------------------------------------------------------

function setupPairing() {
  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const code = normalizeCode(els.code.value);
    if (code.length !== 8) {
      els.pairMessage.textContent = "Enter the 8-character pairing code.";
      return;
    }
    pendingCode = code;
    token = "";
    clearToken();
    showApp();
    startConnection("pair");
  });
}

function setupDialog() {
  els.confirmOk.addEventListener("click", () => settleConfirm(true));
  els.confirmCancel.addEventListener("click", () => settleConfirm(false));
  els.dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    settleConfirm(false);
  });
}

function setupFullscreen() {
  const button = els.fullscreen;
  if (!button) return;
  if (!document.documentElement.requestFullscreen) {
    button.hidden = true;
    return;
  }
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        await document.documentElement.requestFullscreen();
      }
    } catch (error) {
      console.warn("fullscreen failed", error);
    }
  });
  document.addEventListener("fullscreenchange", () => {
    button.setAttribute("aria-label", document.fullscreenElement ? "Exit fullscreen" : "Fullscreen");
    refreshGridLayout();
  });
}

export function applyTheme(paletteObject) {
  if (!paletteObject || typeof paletteObject !== "object") return;
  const root = document.documentElement;
  for (const [key, value] of Object.entries(paletteObject)) {
    if (typeof value !== "string" || !value) continue;
    let name = String(key)
      .replace(/^--/, "")
      .replace(/_/g, "-")
      .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
      .toLowerCase();
    if (name.startsWith("md-")) name = name.slice(3);
    root.style.setProperty(`--md-${name}`, value);
  }
}

function setupThemePack() {
  const group = els.themePackGroup;
  if (!group) return;
  const pills = Array.from(group.querySelectorAll(".pack-pill"));
  const sync = (activePack) => {
    for (const pill of pills) {
      const match = pill.dataset.pack === activePack;
      pill.setAttribute("aria-pressed", match ? "true" : "false");
    }
  };
  sync(themePack);
  for (const pill of pills) {
    pill.addEventListener("click", () => {
      const next = pill.dataset.pack;
      if (!next) return;
      themePack = applyThemePack(next);
      writeThemePack(themePack);
      sync(themePack);
    });
  }
}

function boot() {
  setupDialog();
  setupThemePack();
  settingsUI = setupSettingsUI({
    button: els.settingsButton,
    dialog: els.settingsDialog,
    closeButton: els.settingsClose,
    noCooldownSwitch: els.noCooldownSwitch,
    noCooldownState: els.noCooldownState,
    createIcon,
    initialNoCooldown: noCooldownEnabled,
    onChange(enabled) {
      noCooldownEnabled = Boolean(enabled);
      if (!noCooldownEnabled) {
        pressGate.reset();
      }
    },
  });
  if (stopGridObserver) stopGridObserver();
  if (els.grid) {
    stopGridObserver = observeGridLayout(els.grid, () => currentPageComponents());
  }
  setupPairing();
  setupFullscreen();
  setStatus("offline");

  token = readToken();
  const params = new URLSearchParams(window.location.search);
  const codeParam = params.get("code");

  if (token) {
    showApp();
    startConnection("hello");
  } else if (codeParam) {
    pendingCode = normalizeCode(codeParam);
    showApp();
    startConnection("pair");
  } else {
    showPairing();
  }
}

boot();
