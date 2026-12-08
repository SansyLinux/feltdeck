/* Quick settings persistence, repeat-press cooldown gate, and modal UI. */

export const NO_COOLDOWN_KEY = "feltdeck.noCooldown";
export const THEME_PACK_KEY = "feltdeck.themePack";
export const DEFAULT_THEME_PACK = "rose";
export const THEME_PACKS = new Set(["rose", "sage", "violet"]);
export const DEFAULT_REPEAT_MS = 400;

function safeLocalStorage() {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch (error) {
    return null;
  }
}

export function readNoCooldown(storage = safeLocalStorage()) {
  if (!storage || typeof storage.getItem !== "function") return false;
  try {
    const raw = storage.getItem(NO_COOLDOWN_KEY);
    return raw === "true" || raw === "1";
  } catch (error) {
    return false;
  }
}

export function writeNoCooldown(enabled, storage = safeLocalStorage()) {
  if (!storage || typeof storage.setItem !== "function") return false;
  try {
    storage.setItem(NO_COOLDOWN_KEY, enabled ? "true" : "false");
    return true;
  } catch (error) {
    return false;
  }
}

export function readThemePack(storage = safeLocalStorage()) {
  if (!storage || typeof storage.getItem !== "function") return DEFAULT_THEME_PACK;
  try {
    const raw = storage.getItem(THEME_PACK_KEY);
    return THEME_PACKS.has(raw) ? raw : DEFAULT_THEME_PACK;
  } catch (error) {
    return DEFAULT_THEME_PACK;
  }
}

export function writeThemePack(pack, storage = safeLocalStorage()) {
  const normalized = THEME_PACKS.has(pack) ? pack : DEFAULT_THEME_PACK;
  if (!storage || typeof storage.setItem !== "function") return false;
  try {
    storage.setItem(THEME_PACK_KEY, normalized);
    return true;
  } catch (error) {
    return false;
  }
}

export function applyThemePack(pack, root = typeof document !== "undefined" ? document.documentElement : null) {
  const normalized = THEME_PACKS.has(pack) ? pack : DEFAULT_THEME_PACK;
  if (root && root.dataset) {
    if (normalized === DEFAULT_THEME_PACK) {
      delete root.dataset.themePack;
    } else {
      root.dataset.themePack = normalized;
    }
  }
  return normalized;
}

export function createPressGate({
  repeatMs = DEFAULT_REPEAT_MS,
  isNoCooldown = () => false,
  now = () => Date.now(),
} = {}) {
  const lastPress = new Map();

  return {
    canPress(componentId) {
      const timestamp = now();
      if (!isNoCooldown()) {
        const prev = lastPress.get(componentId);
        if (prev !== undefined && timestamp - prev < repeatMs) {
          return false;
        }
      }
      lastPress.set(componentId, timestamp);
      return true;
    },
    reset() {
      lastPress.clear();
    },
  };
}

export function setupSettingsUI({
  button,
  dialog,
  closeButton,
  noCooldownSwitch,
  noCooldownState,
  createIcon,
  initialNoCooldown = false,
  onChange,
} = {}) {
  let enabled = Boolean(initialNoCooldown);

  if (button && typeof createIcon === "function") {
    const icon = createIcon("settings");
    if (icon) {
      if (typeof button.replaceChildren === "function") {
        button.replaceChildren(icon);
      } else {
        button.textContent = "";
        if (typeof button.append === "function") {
          button.append(icon);
        }
      }
    }
  }

  function syncSwitch(nextEnabled) {
    const value = Boolean(nextEnabled);
    if (noCooldownSwitch) {
      noCooldownSwitch.setAttribute?.("aria-checked", value ? "true" : "false");
      if (noCooldownSwitch.dataset) {
        noCooldownSwitch.dataset.checked = value ? "true" : "false";
      }
    }
    if (noCooldownState) {
      noCooldownState.textContent = value ? "On" : "Off";
    }
  }

  function isOpen() {
    if (!dialog) return false;
    if (dialog.open) return true;
    return typeof dialog.hasAttribute === "function" && dialog.hasAttribute("open");
  }

  function setExpanded(expanded) {
    button?.setAttribute?.("aria-expanded", expanded ? "true" : "false");
  }

  function open() {
    if (!dialog) return;
    if (!isOpen()) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute?.("open", "");
      }
    }
    setExpanded(true);
    if (noCooldownSwitch && typeof noCooldownSwitch.focus === "function") {
      noCooldownSwitch.focus();
    } else if (closeButton && typeof closeButton.focus === "function") {
      closeButton.focus();
    }
  }

  function close() {
    if (dialog && isOpen()) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute?.("open");
      }
    }
    setExpanded(false);
  }

  function setNoCooldown(nextEnabled) {
    enabled = Boolean(nextEnabled);
    syncSwitch(enabled);
    writeNoCooldown(enabled);
    if (typeof onChange === "function") {
      onChange(enabled);
    }
    return enabled;
  }

  syncSwitch(enabled);
  setExpanded(isOpen());

  button?.addEventListener?.("click", () => {
    if (isOpen()) {
      close();
    } else {
      open();
    }
  });

  closeButton?.addEventListener?.("click", () => {
    close();
  });

  dialog?.addEventListener?.("cancel", (event) => {
    event?.preventDefault?.();
    close();
  });

  dialog?.addEventListener?.("close", () => {
    setExpanded(false);
  });

  dialog?.addEventListener?.("click", (event) => {
    if (event && event.target === dialog) {
      close();
    }
  });

  noCooldownSwitch?.addEventListener?.("click", () => {
    setNoCooldown(!enabled);
  });

  return {
    isOpen,
    open,
    close,
    setNoCooldown,
    isNoCooldown: () => enabled,
  };
}
