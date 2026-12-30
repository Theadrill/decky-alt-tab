import { addEventListener, callable, removeEventListener } from "@decky/api";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  GamepadButtonId,
  acquireOverlay,
  closeGameWindow,
  forceOverlayCleanup,
  getOverlayWindow,
  notifyRunningApp,
  openSteamMenu,
  terminateApp,
} from "../steam/overlay";
import {
  buildAudioGroups,
  connectWifi,
  disconnectWifi,
  openSteamSettings,
  readBattery,
  readSteamAudio,
  readWifiState,
  setAppVolume,
  setMasterVolume as sendMasterVolume,
  setWifiEnabled,
  subscribeBattery,
  subscribeSteamAudio,
  subscribeWifi,
  triggerHaptic,
} from "../steam/system";
import type {
  AudioGroup,
  AudioMeta,
  BatteryInfo,
  BtDevice,
  BtState,
  DaemonEvent,
  FocusZone,
  OverlaySessionState,
  PanelKind,
  RawAudioStream,
  SettingsSnapshot,
  SteamMenuTarget,
  WifiNetwork,
  WifiState,
} from "../types";

const MAX_SESSION_MS = 120_000;

const DEFAULT_SETTINGS: SettingsSnapshot = {
  layout: "thumbs",
  thumb_ttl: 300,
  gesture: "bottom",
  zone_px: 50,
  zone_w_px: 480,
  menu_gestures: true,
  footer: true,
  theme: "steam",
  theme_override: true,
  lang: "en",
};

const overlayCommit = callable<[appid?: string, win?: string], { ok: boolean }>("overlay_commit");
const overlayCancel = callable<[], { ok: boolean }>("overlay_cancel");
const overlaySelect = callable<[index: number], { ok: boolean }>("overlay_select");
const overlayCloseApp = callable<[appid: string, win?: string], { ok: boolean }>("overlay_close_app");
const overlayState = callable<[isOpen: boolean], { ok: boolean }>("overlay_state");
const getSettings = callable<[], SettingsSnapshot>("get_settings");
const audioGetMeta = callable<[], AudioMeta>("audio_get_meta");
const audioSetMute = callable<[muted: boolean], { ok: boolean }>("audio_set_mute");
const btGetState = callable<[], BtState>("bt_get_state");
const btToggleDevice = callable<[addr: string, connected: boolean], BtState>("bt_toggle_device");
const btSetPower = callable<[on: boolean], BtState>("bt_set_power");

function clampPct(v: number): number {
  return Math.max(0, Math.min(100, Math.round(v)));
}

export interface OverlaySessionControls {
  session: OverlaySessionState | null;
  settings: SettingsSnapshot;
  armedCloseIdx: number | null;
  activePanel: PanelKind;
  focusZone: FocusZone;
  footerIdx: number;
  panelIdx: number;
  // Calendar state
  calCollapsed: boolean;
  calYear: number;
  calMonth: number;
  // System states
  battery: BatteryInfo;
  masterVolume: number;
  masterMuted: boolean;
  audioGroups: AudioGroup[];
  volPopupGroupKey: string | null;
  mutedStreams: Record<number, number>;
  btState: BtState;
  btPending: Record<string, "connect" | "disconnect">;
  btPowerBusy: boolean;
  wifiState: WifiState;
  wifiPending: Record<string, "connect" | "disconnect">;
  wifiPowerBusy: boolean;
  // Actions
  commit: (appid?: string, win?: string | null) => void;
  cancel: () => void;
  openMenuAndClose: (which: SteamMenuTarget) => void;
  openSettingsAndClose: (page: "Bluetooth" | "Internet") => void;
  closeApp: (index: number) => void;
  disarmClose: () => void;
  togglePanel: (panel: Exclude<PanelKind, null>) => void;
  closePanel: () => void;
  toggleCalCollapse: () => void;
  shiftCalMonth: (delta: number) => void;
  setMasterVol: (pct: number) => void;
  toggleMasterMute: () => void;
  setGroupVol: (group: AudioGroup, pct: number) => void;
  setStreamVol: (streamId: number, pct: number) => void;
  toggleGroupMute: (group: AudioGroup) => void;
  toggleStreamMute: (streamId: number, currentVol: number) => void;
  openVolPopup: (groupKey: string) => void;
  closeVolPopup: () => void;
  toggleBtPower: () => void;
  toggleBtDevice: (dev: BtDevice) => void;
  toggleWifiPower: () => void;
  toggleWifiNetwork: (net: WifiNetwork) => void;
}

export function useOverlaySession(): OverlaySessionControls {
  const [session, setSession] = useState<OverlaySessionState | null>(null);
  const [settings, setSettings] = useState<SettingsSnapshot>(DEFAULT_SETTINGS);
  const [armedCloseIdx, setArmedCloseIdx] = useState<number | null>(null);

  const [activePanel, setActivePanel] = useState<PanelKind>(null);
  const [focusZone, setFocusZone] = useState<FocusZone>("apps");
  const [footerIdx, setFooterIdx] = useState<number>(0);
  const [panelIdx, setPanelIdx] = useState<number>(0);

  const [calCollapsed, setCalCollapsed] = useState(false);
  const [calYear, setCalYear] = useState(() => new Date().getFullYear());
  const [calMonth, setCalMonth] = useState(() => new Date().getMonth());

  const [battery, setBattery] = useState<BatteryInfo>(() => readBattery());
  const [audioDeviceId, setAudioDeviceId] = useState(0);
  const [masterVolume, setMasterVolume] = useState(70);
  const [masterMuted, setMasterMuted] = useState(false);
  const [rawStreams, setRawStreams] = useState<RawAudioStream[]>([]);
  const [audioMeta, setAudioMeta] = useState<AudioMeta | null>(null);
  const [volPopupGroupKey, setVolPopupGroupKey] = useState<string | null>(null);
  const [mutedStreams, setMutedStreams] = useState<Record<number, number>>({});

  const [btState, setBtState] = useState<BtState>({ powered: false, devices: [] });
  const [btPending, setBtPending] = useState<Record<string, "connect" | "disconnect">>({});
  const [btPowerBusy, setBtPowerBusy] = useState(false);

  const [wifiState, setWifiState] = useState<WifiState>({ enabled: false, networks: [] });
  const [wifiPending, setWifiPending] = useState<Record<string, "connect" | "disconnect">>({});
  const [wifiPowerBusy, setWifiPowerBusy] = useState(false);

  const audioGroups = useMemo(
    () => buildAudioGroups(rawStreams, audioMeta),
    [rawStreams, audioMeta],
  );

  // Refs for fresh values inside gamepad / keydown callbacks without re-acquiring overlay.
  const sessionRef = useRef(session);
  const settingsRef = useRef(settings);
  const armedCloseRef = useRef(armedCloseIdx);
  const activePanelRef = useRef(activePanel);
  const focusZoneRef = useRef(focusZone);
  const footerIdxRef = useRef(footerIdx);
  const panelIdxRef = useRef(panelIdx);
  const audioGroupsRef = useRef(audioGroups);
  const volPopupRef = useRef(volPopupGroupKey);
  const masterVolRef = useRef(masterVolume);
  const masterMutedRef = useRef(masterMuted);
  const mutedStreamsRef = useRef(mutedStreams);
  const audioDevRef = useRef(audioDeviceId);
  const btStateRef = useRef(btState);
  const wifiStateRef = useRef(wifiState);
  const releaseRef = useRef<(() => void) | null>(null);
  const failsafeTimerRef = useRef<number | null>(null);

  sessionRef.current = session;
  settingsRef.current = settings;
  armedCloseRef.current = armedCloseIdx;
  activePanelRef.current = activePanel;
  focusZoneRef.current = focusZone;
  footerIdxRef.current = footerIdx;
  panelIdxRef.current = panelIdx;
  audioGroupsRef.current = audioGroups;
  volPopupRef.current = volPopupGroupKey;
  masterVolRef.current = masterVolume;
  masterMutedRef.current = masterMuted;
  mutedStreamsRef.current = mutedStreams;
  audioDevRef.current = audioDeviceId;
  btStateRef.current = btState;
  wifiStateRef.current = wifiState;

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

  const resetUiState = useCallback(() => {
    setArmedCloseIdx(null);
    setActivePanel(null);
    setFocusZone("apps");
    setPanelIdx(0);
    setVolPopupGroupKey(null);
  }, []);

  const closeLocal = useCallback(() => {
    releaseOverlay();
    resetUiState();
    setSession(null);
    void overlayState(false).catch(() => {});
  }, [releaseOverlay, resetUiState]);

  const commit = useCallback(
    (appid?: string, win?: string | null) => {
      const cur = sessionRef.current;
      const targetApp = appid || cur?.apps[cur.sel]?.appid || "";
      const targetWin = appid ? (win ?? null) : (cur?.apps[cur.sel]?.win ?? null);
      if (targetApp) {
        notifyRunningApp(targetApp, targetWin);
      }
      releaseOverlay();
      resetUiState();
      setSession(null);
      if (targetApp) {
        triggerHaptic();
        void overlayCommit(targetApp, targetWin || "").catch(() => {});
      } else {
        void overlayCancel().catch(() => {});
      }
    },
    [releaseOverlay, resetUiState],
  );

  const cancel = useCallback(() => {
    releaseOverlay();
    resetUiState();
    setSession(null);
    void overlayCancel().catch(() => {});
  }, [releaseOverlay, resetUiState]);

  const openMenuAndClose = useCallback(
    (which: SteamMenuTarget) => {
      triggerHaptic();
      releaseOverlay();
      resetUiState();
      setSession(null);
      void overlayCancel().catch(() => {});
      window.setTimeout(() => openSteamMenu(which), 20);
    },
    [releaseOverlay, resetUiState],
  );

  const openSettingsAndClose = useCallback(
    (page: "Bluetooth" | "Internet") => {
      triggerHaptic();
      releaseOverlay();
      resetUiState();
      setSession(null);
      void overlayCancel().catch(() => {});
      window.setTimeout(() => openSteamSettings(page), 20);
    },
    [releaseOverlay, resetUiState],
  );

  const closeApp = useCallback((index: number) => {
    const cur = sessionRef.current;
    if (!cur || index < 0 || index >= cur.apps.length) return;
    triggerHaptic();
    if (armedCloseRef.current !== index) {
      setArmedCloseIdx(index);
      return;
    }
    const target = cur.apps[index];
    setArmedCloseIdx(null);
    const sameAppCount = cur.apps.filter((a) => a.appid === target.appid).length;
    const closedSingle =
      sameAppCount > 1 && target.win ? closeGameWindow(target.appid, target.win) : false;
    if (!closedSingle) {
      terminateApp(target.appid);
    }
    void overlayCloseApp(target.appid, target.win || "").catch(() => {});
    setSession((prev) => {
      if (!prev) return prev;
      const nextApps = prev.apps.filter((a) => a.id !== target.id);
      let nextSel = prev.sel;
      if (nextApps.length === 0) nextSel = 0;
      else if (nextSel >= nextApps.length) nextSel = nextApps.length - 1;
      else if (nextSel > index) nextSel -= 1;
      return { ...prev, apps: nextApps, sel: nextSel };
    });
  }, []);

  const disarmClose = useCallback(() => {
    setArmedCloseIdx(null);
  }, []);

  // -- System refreshers -----------------------------------------------------
  const refreshAudio = useCallback(async () => {
    const [steam, meta] = await Promise.all([
      readSteamAudio(),
      audioGetMeta().catch(() => null),
    ]);
    if (steam.deviceId) setAudioDeviceId(steam.deviceId);
    if (steam.masterPct !== null) setMasterVolume(steam.masterPct);
    else if (meta && meta.volume !== null) setMasterVolume(meta.volume);
    if (meta) {
      setMasterMuted(meta.muted);
      setAudioMeta(meta);
    }
    setRawStreams(steam.streams);
  }, []);

  const refreshBt = useCallback(async () => {
    try {
      setBtState(await btGetState());
    } catch {
      // ignore transient error
    }
  }, []);

  const refreshWifi = useCallback(() => {
    setWifiState(readWifiState());
  }, []);

  // -- Panel & Calendar actions ----------------------------------------------
  const togglePanel = useCallback(
    (panel: Exclude<PanelKind, null>) => {
      triggerHaptic();
      const idxMap: Record<Exclude<PanelKind, null>, number> = {
        calendar: 0,
        volume: 1,
        bluetooth: 2,
        wifi: 3,
      };
      setFooterIdx(idxMap[panel]);
      setVolPopupGroupKey(null);
      if (activePanelRef.current === panel) {
        setActivePanel(null);
        setFocusZone("footer");
        return;
      }
      setActivePanel(panel);
      setFocusZone("panel");
      if (panel === "calendar") {
        const now = new Date();
        setCalYear(now.getFullYear());
        setCalMonth(now.getMonth());
        setCalCollapsed(false);
        setPanelIdx(0);
      } else if (panel === "volume") {
        void refreshAudio();
        setPanelIdx(audioGroupsRef.current.length); // start on master row
      } else if (panel === "bluetooth") {
        void refreshBt();
        setPanelIdx(0);
      } else if (panel === "wifi") {
        refreshWifi();
        setPanelIdx(0);
      }
    },
    [refreshAudio, refreshBt, refreshWifi],
  );

  const closePanel = useCallback(() => {
    setVolPopupGroupKey(null);
    setActivePanel(null);
    setFocusZone("footer");
  }, []);

  const toggleCalCollapse = useCallback(() => {
    triggerHaptic();
    setCalCollapsed((v) => !v);
  }, []);

  const shiftCalMonth = useCallback((delta: number) => {
    triggerHaptic();
    setCalMonth((prevM) => {
      let m = prevM + delta;
      let yDelta = 0;
      if (m < 0) {
        m = 11;
        yDelta = -1;
      } else if (m > 11) {
        m = 0;
        yDelta = 1;
      }
      if (yDelta !== 0) setCalYear((y) => y + yDelta);
      return m;
    });
  }, []);

  // -- Audio actions ---------------------------------------------------------
  const setMasterVol = useCallback((pct: number) => {
    const next = clampPct(pct);
    setMasterVolume(next);
    if (audioDevRef.current) sendMasterVolume(audioDevRef.current, next);
    if (next > 0 && masterMutedRef.current) {
      setMasterMuted(false);
      void audioSetMute(false).catch(() => {});
    }
  }, []);

  const toggleMasterMute = useCallback(() => {
    triggerHaptic();
    setMasterMuted((prev) => {
      const next = !prev;
      void audioSetMute(next).catch(() => {});
      return next;
    });
  }, []);

  const setStreamVol = useCallback((streamId: number, pct: number) => {
    const next = clampPct(pct);
    setAppVolume(streamId, next);
    setRawStreams((prev) =>
      prev.map((s) => (s.id === streamId ? { ...s, flVolume: next / 100 } : s)),
    );
    if (next > 0) {
      setMutedStreams((prev) => {
        if (!(streamId in prev)) return prev;
        const copy = { ...prev };
        delete copy[streamId];
        return copy;
      });
    }
  }, []);

  const setGroupVol = useCallback(
    (group: AudioGroup, pct: number) => {
      const next = clampPct(pct);
      const ids = new Set(group.streams.map((s) => s.id));
      for (const s of group.streams) setAppVolume(s.id, next);
      setRawStreams((prev) =>
        prev.map((s) => (ids.has(s.id) ? { ...s, flVolume: next / 100 } : s)),
      );
      if (next > 0) {
        setMutedStreams((prev) => {
          const copy = { ...prev };
          let changed = false;
          for (const id of ids) {
            if (id in copy) {
              delete copy[id];
              changed = true;
            }
          }
          return changed ? copy : prev;
        });
      }
    },
    [],
  );

  const toggleStreamMute = useCallback(
    (streamId: number, currentVol: number) => {
      triggerHaptic();
      const prev = mutedStreamsRef.current;
      const copy = { ...prev };
      if (streamId in copy || currentVol <= 0) {
        const restore = copy[streamId] ?? 100;
        delete copy[streamId];
        setMutedStreams(copy);
        setStreamVol(streamId, restore);
      } else {
        copy[streamId] = currentVol;
        setMutedStreams(copy);
        setStreamVol(streamId, 0);
      }
    },
    [setStreamVol],
  );

  const toggleGroupMute = useCallback((group: AudioGroup) => {
    triggerHaptic();
    const prev = mutedStreamsRef.current;
    const copy = { ...prev };
    const allMuted = group.streams.every((s) => s.id in copy || s.volume <= 0);
    const restoreMap = new Map<number, number>();
    for (const s of group.streams) {
      if (allMuted) {
        const restore = copy[s.id] ?? 100;
        delete copy[s.id];
        restoreMap.set(s.id, restore);
        setAppVolume(s.id, restore);
      } else {
        if (!(s.id in copy)) copy[s.id] = s.volume > 0 ? s.volume : 100;
        restoreMap.set(s.id, 0);
        setAppVolume(s.id, 0);
      }
    }
    setMutedStreams(copy);
    setRawStreams((rs) =>
      rs.map((r) =>
        restoreMap.has(r.id) ? { ...r, flVolume: (restoreMap.get(r.id) ?? 0) / 100 } : r,
      ),
    );
  }, []);

  const openVolPopup = useCallback((groupKey: string) => {
    triggerHaptic();
    setVolPopupGroupKey(groupKey);
    setPanelIdx(0);
  }, []);

  const closeVolPopup = useCallback(() => {
    triggerHaptic();
    setVolPopupGroupKey(null);
    setPanelIdx(0);
  }, []);

  // -- Bluetooth actions -----------------------------------------------------
  const toggleBtPower = useCallback(() => {
    triggerHaptic();
    setBtPowerBusy(true);
    const next = !btStateRef.current.powered;
    void btSetPower(next)
      .then(setBtState)
      .catch(() => {})
      .finally(() => setBtPowerBusy(false));
  }, []);

  const toggleBtDevice = useCallback((dev: BtDevice) => {
    triggerHaptic();
    const action = dev.connected ? "disconnect" : "connect";
    setBtPending((prev) => ({ ...prev, [dev.addr]: action }));
    void btToggleDevice(dev.addr, dev.connected)
      .then(setBtState)
      .catch(() => {})
      .finally(() => {
        setBtPending((prev) => {
          const copy = { ...prev };
          delete copy[dev.addr];
          return copy;
        });
      });
  }, []);

  // -- Wi-Fi actions ---------------------------------------------------------
  const toggleWifiPower = useCallback(() => {
    triggerHaptic();
    setWifiPowerBusy(true);
    const next = !wifiStateRef.current.enabled;
    void setWifiEnabled(next).finally(() => {
      window.setTimeout(() => {
        refreshWifi();
        setWifiPowerBusy(false);
      }, 450);
    });
  }, [refreshWifi]);

  const toggleWifiNetwork = useCallback(
    (net: WifiNetwork) => {
      triggerHaptic();
      const action = net.connected ? "disconnect" : "connect";
      setWifiPending((prev) => ({ ...prev, [net.key]: action }));
      const op = net.connected
        ? disconnectWifi(net.deviceId)
        : connectWifi(net.deviceId, net.deviceWapId);
      void op.finally(() => {
        window.setTimeout(() => {
          refreshWifi();
          setWifiPending((prev) => {
            const copy = { ...prev };
            delete copy[net.key];
            return copy;
          });
        }, 700);
      });
    },
    [refreshWifi],
  );

  // -- Full-UI gamepad navigation handler ------------------------------------
  const handleGamepad = useCallback(
    (button: number, isDown: boolean): boolean => {
      if (!isDown) return true;
      const cur = sessionRef.current;
      if (!cur) return true;

      const panel = activePanelRef.current;
      const zone = focusZoneRef.current;
      const footerEnabled = settingsRef.current.footer;

      if (panel !== null && zone === "panel") {
        if (button === GamepadButtonId.CANCEL) {
          triggerHaptic();
          if (panel === "volume" && volPopupRef.current) {
            setVolPopupGroupKey(null);
            setPanelIdx(0);
          } else {
            setVolPopupGroupKey(null);
            setActivePanel(null);
            setFocusZone("footer");
          }
          return true;
        }
        if (panel === "calendar") {
          if (button === GamepadButtonId.DIR_UP) {
            setPanelIdx((i) => (i + 2) % 3);
          } else if (button === GamepadButtonId.DIR_DOWN) {
            setPanelIdx((i) => (i + 1) % 3);
          } else if (button === GamepadButtonId.DIR_LEFT) {
            shiftCalMonth(-1);
          } else if (button === GamepadButtonId.DIR_RIGHT) {
            shiftCalMonth(1);
          } else if (button === GamepadButtonId.OK) {
            const i = panelIdxRef.current;
            if (i === 0) toggleCalCollapse();
            else if (i === 1) shiftCalMonth(-1);
            else shiftCalMonth(1);
          }
          return true;
        }
        if (panel === "volume") {
          const groups = audioGroupsRef.current;
          const popupGrp = volPopupRef.current
            ? groups.find((g) => g.key === volPopupRef.current) || null
            : null;
          const rowCount = popupGrp ? popupGrp.streams.length : groups.length;
          const idx = Math.max(0, Math.min(panelIdxRef.current, rowCount));
          if (button === GamepadButtonId.DIR_UP) {
            setPanelIdx(Math.max(0, idx - 1));
          } else if (button === GamepadButtonId.DIR_DOWN) {
            setPanelIdx(Math.min(rowCount, idx + 1));
          } else if (
            button === GamepadButtonId.DIR_LEFT ||
            button === GamepadButtonId.DIR_RIGHT
          ) {
            const delta = button === GamepadButtonId.DIR_RIGHT ? 5 : -5;
            if (idx === rowCount) {
              setMasterVol(masterVolRef.current + delta);
            } else if (popupGrp) {
              const st = popupGrp.streams[idx];
              if (st) setStreamVol(st.id, st.volume + delta);
            } else {
              const grp = groups[idx];
              if (grp) setGroupVol(grp, grp.volume + delta);
            }
          } else if (button === GamepadButtonId.OK) {
            if (idx === rowCount) {
              toggleMasterMute();
            } else if (popupGrp) {
              const st = popupGrp.streams[idx];
              if (st) toggleStreamMute(st.id, st.volume);
            } else {
              const grp = groups[idx];
              if (grp) {
                if (grp.streams.length > 1) openVolPopup(grp.key);
                else toggleGroupMute(grp);
              }
            }
          }
          return true;
        }
        if (panel === "bluetooth") {
          const devs = btStateRef.current.devices;
          const maxIdx = devs.length + 1;
          const idx = Math.max(0, Math.min(panelIdxRef.current, maxIdx));
          if (button === GamepadButtonId.DIR_UP) {
            setPanelIdx(Math.max(0, idx - 1));
          } else if (button === GamepadButtonId.DIR_DOWN) {
            setPanelIdx(Math.min(maxIdx, idx + 1));
          } else if (button === GamepadButtonId.OK) {
            if (idx === 0) toggleBtPower();
            else if (idx === maxIdx) openSettingsAndClose("Bluetooth");
            else if (devs[idx - 1]) toggleBtDevice(devs[idx - 1]);
          }
          return true;
        }
        if (panel === "wifi") {
          const nets = wifiStateRef.current.networks;
          const maxIdx = nets.length + 1;
          const idx = Math.max(0, Math.min(panelIdxRef.current, maxIdx));
          if (button === GamepadButtonId.DIR_UP) {
            setPanelIdx(Math.max(0, idx - 1));
          } else if (button === GamepadButtonId.DIR_DOWN) {
            setPanelIdx(Math.min(maxIdx, idx + 1));
          } else if (button === GamepadButtonId.OK) {
            if (idx === 0) toggleWifiPower();
            else if (idx === maxIdx) openSettingsAndClose("Internet");
            else if (nets[idx - 1]) toggleWifiNetwork(nets[idx - 1]);
          }
          return true;
        }
        return true;
      }

      if (zone === "footer") {
        if (button === GamepadButtonId.CANCEL) {
          cancel();
        } else if (button === GamepadButtonId.DIR_LEFT) {
          triggerHaptic();
          setFooterIdx((i) => (i + 3) % 4);
        } else if (button === GamepadButtonId.DIR_RIGHT) {
          triggerHaptic();
          setFooterIdx((i) => (i + 1) % 4);
        } else if (button === GamepadButtonId.DIR_UP) {
          triggerHaptic();
          setFocusZone("apps");
        } else if (button === GamepadButtonId.OK) {
          const panels: Array<Exclude<PanelKind, null>> = [
            "calendar",
            "volume",
            "bluetooth",
            "wifi",
          ];
          togglePanel(panels[footerIdxRef.current] || "calendar");
        }
        return true;
      }

      if (zone === "side-left") {
        if (button === GamepadButtonId.CANCEL) cancel();
        else if (button === GamepadButtonId.OK) openMenuAndClose("MAIN");
        else if (button === GamepadButtonId.DIR_RIGHT) {
          triggerHaptic();
          setFocusZone("apps");
        } else if (button === GamepadButtonId.DIR_DOWN && footerEnabled) {
          triggerHaptic();
          setFocusZone("footer");
        }
        return true;
      }

      if (zone === "side-right") {
        if (button === GamepadButtonId.CANCEL) cancel();
        else if (button === GamepadButtonId.OK) openMenuAndClose("QA");
        else if (button === GamepadButtonId.DIR_LEFT) {
          triggerHaptic();
          setFocusZone("apps");
        } else if (button === GamepadButtonId.DIR_DOWN && footerEnabled) {
          triggerHaptic();
          setFocusZone("footer");
        }
        return true;
      }

      // zone === "apps"
      const count = cur.apps.length;
      if (button === GamepadButtonId.CANCEL) {
        if (armedCloseRef.current !== null) setArmedCloseIdx(null);
        else cancel();
        return true;
      }
      if (button === GamepadButtonId.OK) {
        if (count > 0) commit();
        return true;
      }
      if (
        button === GamepadButtonId.SECONDARY ||
        button === GamepadButtonId.OPTIONS
      ) {
        if (count > 0 && cur.apps[cur.sel]?.closable) closeApp(cur.sel);
        return true;
      }

      if (count === 0) {
        if (button === GamepadButtonId.DIR_LEFT) setFocusZone("side-left");
        else if (button === GamepadButtonId.DIR_RIGHT) setFocusZone("side-right");
        else if (button === GamepadButtonId.DIR_DOWN && footerEnabled) setFocusZone("footer");
        return true;
      }

      const moveSel = (next: number) => {
        if (next === cur.sel) return;
        setArmedCloseIdx(null);
        void overlaySelect(next).catch(() => {});
        setSession({ ...cur, sel: next });
      };

      if (cur.layout === "list") {
        if (button === GamepadButtonId.DIR_UP) {
          moveSel(Math.max(0, cur.sel - 1));
        } else if (button === GamepadButtonId.DIR_DOWN) {
          if (cur.sel < count - 1) moveSel(cur.sel + 1);
          else if (footerEnabled) setFocusZone("footer");
        } else if (button === GamepadButtonId.DIR_LEFT) {
          setFocusZone("side-left");
        } else if (button === GamepadButtonId.DIR_RIGHT) {
          setFocusZone("side-right");
        }
      } else {
        const cols = Math.max(1, Math.min(count, 5));
        if (button === GamepadButtonId.DIR_LEFT) {
          if (cur.sel % cols === 0) setFocusZone("side-left");
          else moveSel(cur.sel - 1);
        } else if (button === GamepadButtonId.DIR_RIGHT) {
          if (cur.sel % cols === cols - 1 || cur.sel === count - 1) {
            setFocusZone("side-right");
          } else {
            moveSel(cur.sel + 1);
          }
        } else if (button === GamepadButtonId.DIR_UP) {
          if (cur.sel >= cols) moveSel(cur.sel - cols);
        } else if (button === GamepadButtonId.DIR_DOWN) {
          if (cur.sel + cols < count) moveSel(cur.sel + cols);
          else if (footerEnabled) setFocusZone("footer");
        }
      }
      return true;
    },
    [
      cancel,
      closeApp,
      commit,
      openMenuAndClose,
      openSettingsAndClose,
      openVolPopup,
      setGroupVol,
      setMasterVol,
      setStreamVol,
      shiftCalMonth,
      toggleBtDevice,
      toggleBtPower,
      toggleCalCollapse,
      toggleGroupMute,
      toggleMasterMute,
      togglePanel,
      toggleStreamMute,
      toggleWifiNetwork,
      toggleWifiPower,
    ],
  );

  // Hydrate settings on mount + listen for live settings emits.
  useEffect(() => {
    void getSettings()
      .then((s) => {
        if (s && typeof s === "object") setSettings((prev) => ({ ...prev, ...s }));
      })
      .catch(() => {});

    const onSettings = (s: SettingsSnapshot) => {
      if (s && typeof s === "object") setSettings((prev) => ({ ...prev, ...s }));
    };
    const listener = addEventListener<[SettingsSnapshot]>("alttab_settings", onSettings);
    return () => {
      removeEventListener("alttab_settings", listener);
    };
  }, []);

  // Acquire/release Overlay composition + CatchAll + live system subscriptions + keyboard + failsafe.
  const isOpen = session !== null;
  useEffect(() => {
    if (!isOpen) return;

    const cleanup = acquireOverlay(handleGamepad, () => {
      resetUiState();
      setSession(null);
      void overlayCancel().catch(() => {});
    });
    releaseRef.current = cleanup;
    void overlayState(true).catch(() => {});

    // Hydrate footer/panel system states asynchronously (never blocks open!).
    setBattery(readBattery());
    refreshWifi();
    void refreshAudio();
    void refreshBt();

    const unsubBat = subscribeBattery(setBattery);
    const unsubAudio = subscribeSteamAudio(() => {
      void refreshAudio();
    });
    const unsubWifi = subscribeWifi(refreshWifi);

    const bw = getOverlayWindow();
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        if (activePanelRef.current !== null) {
          if (activePanelRef.current === "volume" && volPopupRef.current) {
            setVolPopupGroupKey(null);
            setPanelIdx(0);
          } else {
            closePanel();
          }
        } else {
          cancel();
        }
      } else if (ev.key === "Enter") {
        if (activePanelRef.current !== null) {
          ev.preventDefault();
          ev.stopPropagation();
          closePanel();
        } else if (sessionRef.current?.sticky) {
          ev.preventDefault();
          ev.stopPropagation();
          commit();
        }
      }
    };
    bw?.addEventListener("keydown", onKeyDown, true);

    clearFailsafe();
    failsafeTimerRef.current = window.setTimeout(() => {
      cancel();
    }, MAX_SESSION_MS);

    return () => {
      bw?.removeEventListener("keydown", onKeyDown, true);
      unsubBat();
      unsubAudio();
      unsubWifi();
      clearFailsafe();
      releaseOverlay();
    };
  }, [
    isOpen,
    handleGamepad,
    resetUiState,
    closePanel,
    cancel,
    commit,
    refreshAudio,
    refreshBt,
    refreshWifi,
    clearFailsafe,
    releaseOverlay,
  ]);

  // Backend daemon event subscription.
  useEffect(() => {
    const onEvent = (ev: DaemonEvent) => {
      if (!ev || typeof ev !== "object") return;
      switch (ev.type) {
        case "open":
          resetUiState();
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
          setFocusZone("apps");
          setSession((prev) =>
            prev && prev.sessionId === ev.session_id ? { ...prev, sel: ev.sel } : prev,
          );
          break;
        case "thumb":
          setSession((prev) => {
            if (!prev || prev.sessionId !== ev.session_id) return prev;
            const nextApps = prev.apps.map((a) =>
              (ev.id ? a.id === ev.id : a.appid === ev.appid)
                ? { ...a, thumb: ev.data }
                : a,
            );
            return { ...prev, apps: nextApps };
          });
          break;
        case "app_removed":
          setSession((prev) => {
            if (!prev || prev.sessionId !== ev.session_id) return prev;
            const nextApps = prev.apps.filter((a) =>
              ev.id ? a.id !== ev.id : a.appid !== ev.appid,
            );
            return { ...prev, apps: nextApps, sel: ev.sel };
          });
          break;
        case "close":
          if (ev.reason === "commit" && ev.appid) {
            notifyRunningApp(ev.appid, ev.win ?? null);
          }
          closeLocal();
          break;
        case "force_close":
          closeLocal();
          break;
        case "switched":
          notifyRunningApp(ev.appid, ev.win ?? null);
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
  }, [closeLocal, releaseOverlay, resetUiState]);

  return {
    session,
    settings,
    armedCloseIdx,
    activePanel,
    focusZone,
    footerIdx,
    panelIdx,
    calCollapsed,
    calYear,
    calMonth,
    battery,
    masterVolume,
    masterMuted,
    audioGroups,
    volPopupGroupKey,
    mutedStreams,
    btState,
    btPending,
    btPowerBusy,
    wifiState,
    wifiPending,
    wifiPowerBusy,
    commit,
    cancel,
    openMenuAndClose,
    openSettingsAndClose,
    closeApp,
    disarmClose,
    togglePanel,
    closePanel,
    toggleCalCollapse,
    shiftCalMonth,
    setMasterVol,
    toggleMasterMute,
    setGroupVol,
    setStreamVol,
    toggleGroupMute,
    toggleStreamMute,
    openVolPopup,
    closeVolPopup,
    toggleBtPower,
    toggleBtDevice,
    toggleWifiPower,
    toggleWifiNetwork,
  };
}
