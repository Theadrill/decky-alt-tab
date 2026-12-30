import { addEventListener, callable, removeEventListener } from "@decky/api";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  GamepadButtonId,
  acquireOverlay,
  forceOverlayCleanup,
  getOverlayWindow,
  notifyRunningApp,
  openSteamMenu,
  terminateApp,
} from "../steam/overlay";
import type { DaemonEvent, OverlaySessionState } from "../types";

const MAX_SESSION_MS = 120_000;

const overlayCommit = callable<[appid?: string], { ok: boolean }>("overlay_commit");
const overlayCancel = callable<[], { ok: boolean }>("overlay_cancel");
const overlaySelect = callable<[index: number], { ok: boolean }>("overlay_select");
const overlayCloseApp = callable<[appid: string], { ok: boolean }>("overlay_close_app");
const overlayState = callable<[isOpen: boolean], { ok: boolean }>("overlay_state");

export interface OverlaySessionControls {
  session: OverlaySessionState | null;
  armedCloseIdx: number | null;
  commit: (appid?: string) => void;
  cancel: () => void;
  select: (index: number) => void;
  closeApp: (index: number) => void;
  disarmClose: () => void;
}

export function useOverlaySession(): OverlaySessionControls {
  const [session, setSession] = useState<OverlaySessionState | null>(null);
  const [armedCloseIdx, setArmedCloseIdx] = useState<number | null>(null);

  const sessionRef = useRef<OverlaySessionState | null>(null);
  const releaseRef = useRef<(() => void) | null>(null);
  const failsafeTimerRef = useRef<number | null>(null);
  sessionRef.current = session;

  const clearFailsafe = useCallback(() => {
    if (failsafeTimerRef.current !== null) {
      window.clearTimeout(failsafeTimerRef.current);
      failsafeTimerRef.current = null;
    }
  }, []);

  const releaseOverlay = useCallback(() => {
    clearFailsafe();
    if (releaseRef.current) {
      const fn = releaseRef.current;
      releaseRef.current = null;
      fn();
    } else {
      forceOverlayCleanup();
    }
  }, [clearFailsafe]);

  const closeLocal = useCallback(() => {
    releaseOverlay();
    setArmedCloseIdx(null);
    setSession(null);
    void overlayState(false).catch(() => {});
  }, [releaseOverlay]);

  const commit = useCallback(
    (appid?: string) => {
      const cur = sessionRef.current;
      const target = appid || cur?.apps[cur.sel]?.appid || "";
      releaseOverlay();
      setArmedCloseIdx(null);
      setSession(null);
      if (target) {
        void overlayCommit(target).catch(() => {});
        notifyRunningApp(target);
      } else {
        void overlayCancel().catch(() => {});
      }
    },
    [releaseOverlay],
  );

  const cancel = useCallback(() => {
    releaseOverlay();
    setArmedCloseIdx(null);
    setSession(null);
    void overlayCancel().catch(() => {});
  }, [releaseOverlay]);

  const select = useCallback((index: number) => {
    setSession((prev) => {
      if (!prev || prev.apps.length === 0) return prev;
      const clamped = Math.max(0, Math.min(index, prev.apps.length - 1));
      if (clamped === prev.sel) return prev;
      void overlaySelect(clamped).catch(() => {});
      return { ...prev, sel: clamped };
    });
  }, []);

  const closeApp = useCallback(
    (index: number) => {
      const cur = sessionRef.current;
      if (!cur || index < 0 || index >= cur.apps.length) return;
      if (armedCloseIdx !== index) {
        setArmedCloseIdx(index);
        return;
      }
      const target = cur.apps[index];
      setArmedCloseIdx(null);
      terminateApp(target.appid);
      void overlayCloseApp(target.appid).catch(() => {});
      setSession((prev) => {
        if (!prev) return prev;
        const nextApps = prev.apps.filter((a) => a.appid !== target.appid);
        let nextSel = prev.sel;
        if (nextApps.length === 0) nextSel = 0;
        else if (nextSel >= nextApps.length) nextSel = nextApps.length - 1;
        else if (nextSel > index) nextSel -= 1;
        return { ...prev, apps: nextApps, sel: nextSel };
      });
    },
    [armedCloseIdx],
  );

  const disarmClose = useCallback(() => {
    setArmedCloseIdx(null);
  }, []);

  // Acquire/release Overlay composition + CatchAll gamepad isolation + Escape + 120s failsafe.
  const isOpen = session !== null;
  useEffect(() => {
    if (!isOpen) return;

    const cleanup = acquireOverlay(
      (button, isDown) => {
        if (isDown) {
          const cur = sessionRef.current;
          if (!cur) return true;
          if (button === GamepadButtonId.DIR_DOWN || button === GamepadButtonId.DIR_RIGHT) {
            if (cur.apps.length > 0) {
              const next = (cur.sel + 1) % cur.apps.length;
              void overlaySelect(next).catch(() => {});
              setSession({ ...cur, sel: next });
            }
          } else if (button === GamepadButtonId.DIR_UP || button === GamepadButtonId.DIR_LEFT) {
            if (cur.apps.length > 0) {
              const next = (cur.sel - 1 + cur.apps.length) % cur.apps.length;
              void overlaySelect(next).catch(() => {});
              setSession({ ...cur, sel: next });
            }
          } else if (button === GamepadButtonId.OK) {
            commit();
          } else if (button === GamepadButtonId.CANCEL) {
            cancel();
          }
        }
        return true; // swallow all non-system buttons while overlay is open
      },
      () => {
        setArmedCloseIdx(null);
        setSession(null);
        void overlayCancel().catch(() => {});
      },
    );
    releaseRef.current = cleanup;
    void overlayState(true).catch(() => {});

    const bw = getOverlayWindow();
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        cancel();
      }
    };
    bw?.addEventListener("keydown", onKeyDown, true);

    clearFailsafe();
    failsafeTimerRef.current = window.setTimeout(() => {
      cancel();
    }, MAX_SESSION_MS);

    return () => {
      bw?.removeEventListener("keydown", onKeyDown, true);
      clearFailsafe();
      releaseOverlay();
    };
  }, [isOpen, commit, cancel, clearFailsafe, releaseOverlay]);

  // Backend event subscription.
  useEffect(() => {
    const onEvent = (ev: DaemonEvent) => {
      if (!ev || typeof ev !== "object") return;
      switch (ev.type) {
        case "open":
          setArmedCloseIdx(null);
          setSession({
            sessionId: ev.session_id,
            mode: ev.mode,
            sticky: ev.sticky,
            layout: ev.layout,
            sel: ev.sel,
            apps: ev.apps,
          });
          break;
        case "nav":
          setSession((prev) =>
            prev && prev.sessionId === ev.session_id ? { ...prev, sel: ev.sel } : prev,
          );
          break;
        case "thumb":
          setSession((prev) => {
            if (!prev || prev.sessionId !== ev.session_id) return prev;
            const nextApps = prev.apps.map((a) =>
              a.appid === ev.appid ? { ...a, thumb: ev.data } : a,
            );
            return { ...prev, apps: nextApps };
          });
          break;
        case "app_removed":
          setSession((prev) => {
            if (!prev || prev.sessionId !== ev.session_id) return prev;
            const nextApps = prev.apps.filter((a) => a.appid !== ev.appid);
            return { ...prev, apps: nextApps, sel: ev.sel };
          });
          break;
        case "close":
          if (ev.reason === "commit" && ev.appid) {
            notifyRunningApp(ev.appid);
          }
          closeLocal();
          break;
        case "force_close":
          closeLocal();
          break;
        case "switched":
          notifyRunningApp(ev.appid);
          break;
        case "menu_gesture":
          openSteamMenu(ev.which);
          break;
        default:
          break;
      }
    };

    const listener = addEventListener<[DaemonEvent]>("alttab_event", onEvent);
    return () => {
      removeEventListener("alttab_event", listener);
      releaseOverlay();
    };
  }, [closeLocal, releaseOverlay]);

  return {
    session,
    armedCloseIdx,
    commit,
    cancel,
    select,
    closeApp,
    disarmClose,
  };
}
