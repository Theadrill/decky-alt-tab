import type {
  CatchAllHandle,
  SteamGlobals,
  SteamMenuTarget,
  SteamWindowInstanceLike,
} from "../types";

export const OVERLAY_COMPOSITION_MODE = 2; // UIComposition.Overlay
const REQUEST_KEY = "alttab-switcher-overlay";

function steamGlobals(): SteamGlobals {
  return window as unknown as SteamGlobals;
}

export const GamepadButtonId = {
  OK: 1,
  CANCEL: 2,
  SECONDARY: 3,
  OPTIONS: 4,
  DIR_UP: 9,
  DIR_DOWN: 10,
  DIR_LEFT: 11,
  DIR_RIGHT: 12,
  STEAM_GUIDE: 27,
  STEAM_QUICK_MENU: 28,
} as const;

function getWindowInstance(): SteamWindowInstanceLike | null {
  const g = steamGlobals();
  return (
    g.SteamUIStore?.ActiveWindowInstance ||
    g.SteamUIStore?.MainWindowInstance ||
    null
  );
}

export function getOverlayWindow(): Window | null {
  return getWindowInstance()?.BrowserWindow || null;
}

export function getOverlayMountContainer(): HTMLElement | null {
  return getOverlayWindow()?.document?.body || null;
}

export function checkOverlaySupport(): { supported: boolean; reason?: string } {
  const inst = getWindowInstance();
  const cs = inst?.CompositionStateStore;
  if (!inst || !cs) {
    return { supported: false, reason: "CompositionStateStore unavailable" };
  }
  if (
    typeof cs.AddMinimumCompositionStateRequest !== "function" ||
    typeof cs.RemoveMinimumCompositionStateRequest !== "function"
  ) {
    return { supported: false, reason: "CompositionStateStore methods missing" };
  }
  if (!getOverlayMountContainer()) {
    return { supported: false, reason: "BrowserWindow.document.body unavailable" };
  }
  return { supported: true };
}

export function forceOverlayCleanup(): void {
  try {
    if (typeof window.__alttabOverlayCleanup === "function") {
      window.__alttabOverlayCleanup();
    }
  } catch {
    // ignore cleanup errors
  }
}

/**
 * Acquire Steam's Overlay composition mode AND FocusNavController catch-all gamepad
 * isolation. Returns an idempotent cleanup function also registered on
 * `window.__alttabOverlayCleanup` for backend/onDismount failsafes.
 */
export function acquireOverlay(
  onGamepadButton: (button: number, isDown: boolean, isRepeat: boolean) => boolean,
  onSystemMenu: () => void,
): () => void {
  forceOverlayCleanup();

  const inst = getWindowInstance();
  const cs = inst?.CompositionStateStore;
  const fnc = inst?.GetFocusNavContext?.();
  const ctrl = fnc?.m_controller || steamGlobals().FocusNavController;

  let released = false;
  let catchAllHandle: CatchAllHandle | void = undefined;
  let addedRequest = false;

  const cleanup = () => {
    if (released) return;
    released = true;
    try {
      catchAllHandle?.Unregister?.();
    } catch {
      // ignore
    }
    catchAllHandle = undefined;

    if (addedRequest && cs) {
      try {
        if (
          !cs.m_mapCompostionRequestsDebugInfo ||
          cs.m_mapCompostionRequestsDebugInfo.has(REQUEST_KEY)
        ) {
          cs.RemoveMinimumCompositionStateRequest(OVERLAY_COMPOSITION_MODE, REQUEST_KEY);
        }
      } catch {
        // ignore
      }
      addedRequest = false;
    }

    if (window.__alttabOverlayCleanup === cleanup) {
      delete window.__alttabOverlayCleanup;
    }
  };

  window.__alttabOverlayCleanup = cleanup;

  if (cs && typeof cs.AddMinimumCompositionStateRequest === "function") {
    cs.AddMinimumCompositionStateRequest(OVERLAY_COMPOSITION_MODE, REQUEST_KEY);
    addedRequest = true;
  }

  if (ctrl && typeof ctrl.SetCatchAllGamepadInput === "function") {
    catchAllHandle = ctrl.SetCatchAllGamepadInput((button, isDown, isRepeat = false) => {
      if (
        button === GamepadButtonId.STEAM_GUIDE ||
        button === GamepadButtonId.STEAM_QUICK_MENU
      ) {
        if (isDown) {
          cleanup();
          onSystemMenu();
        }
        return false; // let Steam handle physical STEAM / ... buttons natively
      }
      return onGamepadButton(button, isDown, isRepeat);
    });
  }

  return cleanup;
}

export function notifyRunningApp(appid: string, win?: string | null): void {
  const num = Number(appid);
  if (!Number.isFinite(num) || num <= 0 || num === 769 || num === 413090 || num === 413091) {
    return;
  }
  try {
    const ui = steamGlobals().SteamUIStore;
    if (ui?.MainRunningAppID !== num) {
      ui?.SetRunningApp?.(num);
    }
    const numWin = win ? Number(win) : 0;
    if (Number.isFinite(numWin) && numWin > 0) {
      ui?.m_WindowStore?.SetFocusedAppWindowID?.(num, numWin);
    }
  } catch {
    // ignore
  }
}

export function closeGameWindow(appid: string, win: string | null): boolean {
  const numApp = Number(appid);
  const numWin = win ? Number(win) : 0;
  if (
    !Number.isFinite(numApp) ||
    numApp <= 0 ||
    numApp === 769 ||
    numApp === 413090 ||
    numApp === 413091 ||
    !Number.isFinite(numWin) ||
    numWin <= 0
  ) {
    return false;
  }
  try {
    const ui = steamGlobals().SteamClient?.System?.UI;
    if (typeof ui?.CloseGameWindow !== "function") return false;
    ui.CloseGameWindow(numApp, numWin);
    return true;
  } catch {
    return false;
  }
}

export function terminateApp(appid: string): void {
  const num = Number(appid);
  if (!Number.isFinite(num) || num <= 0 || num === 769 || num === 413090 || num === 413091) {
    return;
  }
  try {
    const g = steamGlobals();
    const entry = g.appStore?.allApps?.find((a) => a.appid === num);
    if (!entry) return;
    const gameId = entry.GetGameID();
    g.SteamClient?.Apps?.TerminateApp?.(gameId, false);
  } catch {
    // ignore
  }
}

export function openSteamMenu(which: SteamMenuTarget): void {
  try {
    if (which === "HOME") {
      const mainWin = steamGlobals().SteamUIStore?.m_WindowStore?.MainWindowInstance;
      const nav = mainWin?.Navigator;
      if (typeof nav?.Home === "function") {
        try {
          nav.Home({});
        } catch {
          nav.Home({ partnerEvent: {} });
        }
      }
      return;
    }
    const ms = getWindowInstance()?.MenuStore;
    if (!ms) return;
    if (which === "MAIN") {
      ms.OpenMainMenu?.();
    } else if (typeof ms.OpenQuickAccessMenu === "function") {
      const tab = typeof ms.m_eQuickAccessTab === "number" ? ms.m_eQuickAccessTab : 0;
      ms.OpenQuickAccessMenu(tab, true);
    } else {
      ms.OpenSideMenu?.(2);
    }
  } catch {
    // ignore
  }
}
