import type {
  AudioGroup,
  AudioMeta,
  AudioStream,
  BatteryInfo,
  RawAudioStream,
  RawBatteryState,
  SteamGlobals,
  UnregisterableHandle,
  WifiNetwork,
  WifiState,
} from "../types";

const E_AC_CONNECTED = 2; // EACState.Connected (>= 2 includes ConnectedSlow)
const E_BATTERY_CHARGING = 2; // EBatteryState.Charging
const AUDIO_CHANNEL_ALL_OUTPUT = 1;

function g(): SteamGlobals {
  return window as unknown as SteamGlobals;
}

function unreg(handle: UnregisterableHandle | void | null): void {
  if (!handle) return;
  try {
    if (typeof handle.unregister === "function") handle.unregister();
    else if (typeof handle.Unregister === "function") handle.Unregister();
  } catch {
    // ignore unregister errors
  }
}

// -- Battery -----------------------------------------------------------------
function normalizeBattery(raw?: RawBatteryState | null): BatteryInfo {
  if (!raw || raw.bHasBattery === false) {
    return { hasBattery: false, percent: 0, charging: false, plugged: false };
  }
  const fl = typeof raw.flLevel === "number" ? raw.flLevel : 0;
  const percent = Math.max(0, Math.min(100, Math.round(fl * 100)));
  const eAC = typeof raw.eACState === "number" ? raw.eACState : 0;
  const eBat = typeof raw.eBatteryState === "number" ? raw.eBatteryState : 0;
  const charging = eBat === E_BATTERY_CHARGING;
  const plugged = eAC >= E_AC_CONNECTED && !charging;
  return { hasBattery: true, percent, charging, plugged };
}

export function readBattery(): BatteryInfo {
  try {
    return normalizeBattery(g().SystemPowerStore?.batteryState);
  } catch {
    return { hasBattery: false, percent: 0, charging: false, plugged: false };
  }
}

export function subscribeBattery(cb: (info: BatteryInfo) => void): () => void {
  const sys = g().SteamClient?.System;
  if (typeof sys?.RegisterForBatteryStateChanges !== "function") return () => {};
  try {
    const h = sys.RegisterForBatteryStateChanges((state) => cb(normalizeBattery(state)));
    return () => unreg(h);
  } catch {
    return () => {};
  }
}

// -- Audio -------------------------------------------------------------------
export interface SteamAudioSnapshot {
  deviceId: number;
  deviceName: string;
  masterPct: number | null;
  streams: RawAudioStream[];
}

export async function readSteamAudio(): Promise<SteamAudioSnapshot> {
  const audio = g().SteamClient?.System?.Audio;
  if (!audio) {
    return { deviceId: 0, deviceName: "", masterPct: null, streams: [] };
  }
  let deviceId = 0;
  let deviceName = "";
  let masterPct: number | null = null;
  let streams: RawAudioStream[] = [];

  try {
    const devs = await audio.GetDevices?.();
    if (devs?.vecDevices?.length) {
      const active =
        devs.vecDevices.find((d) => d.id === devs.activeOutputDeviceId) ||
        devs.vecDevices.find((d) => d.bHasOutput);
      if (active) {
        deviceId = active.id;
        deviceName = active.sName || "";
        if (typeof active.flOutputVolume === "number") {
          masterPct = Math.max(0, Math.min(100, Math.round(active.flOutputVolume * 100)));
        }
      }
    }
  } catch {
    // ignore transient Steam audio query error
  }

  try {
    const apps = await audio.GetApps?.();
    if (Array.isArray(apps?.rgApps)) {
      streams = apps.rgApps;
    }
  } catch {
    // ignore
  }

  return { deviceId, deviceName, masterPct, streams };
}

export function buildAudioGroups(
  rawStreams: RawAudioStream[],
  meta: AudioMeta | null,
): AudioGroup[] {
  const byApp = new Map<string, AudioStream[]>();
  for (const rs of rawStreams) {
    const info = meta?.streams?.[String(rs.id)];
    const app = (info?.app || rs.strName || "App").trim();
    const media = (info?.media || rs.strName || app).trim();
    const volume = Math.max(0, Math.min(100, Math.round((rs.flVolume ?? 1) * 100)));
    const stream: AudioStream = {
      id: rs.id,
      app,
      media,
      name: media || app,
      volume,
      pid: info?.pid || rs.unPID || 0,
    };
    const key = app.toLowerCase();
    const bucket = byApp.get(key);
    if (bucket) bucket.push(stream);
    else byApp.set(key, [stream]);
  }

  const groups: AudioGroup[] = [];
  for (const [key, list] of byApp.entries()) {
    const avg = Math.round(list.reduce((acc, s) => acc + s.volume, 0) / list.length);
    groups.push({
      key,
      name: list[0].app,
      volume: avg,
      streams: list,
    });
  }
  return groups;
}

export function setMasterVolume(deviceId: number, pct: number): void {
  if (!deviceId) return;
  const frac = Math.max(0, Math.min(1, pct / 100));
  try {
    g().SteamClient?.System?.Audio?.SetDeviceVolume?.(
      deviceId,
      AUDIO_CHANNEL_ALL_OUTPUT,
      frac,
    );
  } catch {
    // ignore
  }
}

export function setAppVolume(streamId: number, pct: number): void {
  const frac = Math.max(0, Math.min(1, pct / 100));
  try {
    g().SteamClient?.System?.Audio?.SetAppVolume?.(streamId, frac);
  } catch {
    // ignore
  }
}

export function subscribeSteamAudio(onChange: () => void): () => void {
  const audio = g().SteamClient?.System?.Audio;
  if (!audio) return () => {};
  const handles: Array<UnregisterableHandle | void> = [];
  const methods = [
    "RegisterForDeviceVolumeChanged",
    "RegisterForAppVolumeChanged",
    "RegisterForAppAdded",
    "RegisterForAppRemoved",
  ] as const;
  for (const name of methods) {
    const fn = audio[name];
    if (typeof fn === "function") {
      try {
        handles.push(fn.call(audio, onChange));
      } catch {
        // ignore
      }
    }
  }
  return () => {
    for (const h of handles) unreg(h);
  };
}

// -- Wi-Fi -------------------------------------------------------------------
export function readWifiState(): WifiState {
  try {
    const store = g().SystemNetworkStore;
    if (!store) return { enabled: false, networks: [] };
    const enabled = Boolean(store.m_bWifiEnabled ?? store.isWifiEnabled);
    const map = store.m_mapNetworkAccessPoints;
    const networks: WifiNetwork[] = [];
    const seen = new Set<string>();
    if (map && typeof store.GetAccessPoint === "function") {
      for (const [k] of map) {
        const ap = store.GetAccessPoint(k);
        if (!ap || ap.type !== 2 || !ap.isSaved) continue;
        const name = (ap.displayName || "").trim();
        if (!name || seen.has(name)) continue;
        seen.add(name);
        networks.push({
          key: k,
          name,
          connected: Boolean(ap.isConnected),
          saved: true,
          deviceId: Number(ap.deviceId || 0),
          deviceWapId: Number(ap.deviceWapId || 0),
        });
      }
    }
    networks.sort((a, b) => {
      if (a.connected !== b.connected) return a.connected ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    return { enabled, networks };
  } catch {
    return { enabled: false, networks: [] };
  }
}

export function subscribeWifi(onChange: () => void): () => void {
  const net = g().SteamClient?.System?.Network;
  if (typeof net?.RegisterForDeviceChanges !== "function") return () => {};
  try {
    const h = net.RegisterForDeviceChanges(() => onChange());
    return () => unreg(h);
  } catch {
    return () => {};
  }
}

export async function setWifiEnabled(on: boolean): Promise<void> {
  try {
    await g().SystemNetworkStore?.SetWifiEnabled?.(on);
  } catch {
    // ignore
  }
}

export async function connectWifi(deviceId: number, deviceWapId: number): Promise<void> {
  try {
    await g().SystemNetworkStore?.Connect?.({ deviceId, deviceWapId });
  } catch {
    // ignore
  }
}

export async function disconnectWifi(deviceId: number): Promise<void> {
  try {
    await g().SteamClient?.System?.Network?.Device?.Disconnect?.(deviceId);
  } catch {
    // ignore
  }
}

// -- Settings nav & Haptics --------------------------------------------------
export function openSteamSettings(page: "Bluetooth" | "Internet"): void {
  try {
    const nav = g().SteamUIStore?.m_WindowStore?.MainWindowInstance?.Navigator;
    nav?.Settings?.(page);
  } catch {
    // ignore
  }
}

let cachedControllerIdx: number | null = null;

export function triggerHaptic(): void {
  try {
    const input = g().SteamClient?.Input;
    if (typeof input?.TriggerSimpleHapticEvent !== "function") return;
    if (cachedControllerIdx === null) {
      const list = g().ControllerStore?.GetControllers?.();
      if (Array.isArray(list) && list.length > 0) {
        cachedControllerIdx = list[0].idx;
      }
    }
    if (cachedControllerIdx !== null) {
      input.TriggerSimpleHapticEvent(cachedControllerIdx, 2, 2, 4, -5);
    }
  } catch {
    // ignore
  }
}
