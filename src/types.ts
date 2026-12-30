import type { ReactNode } from "react";

export type OverlayMode = "alt" | "sticky" | "touch";
export type LayoutMode = "thumbs" | "list";
export type SteamMenuTarget = "MAIN" | "QA" | "HOME";
export type ThemeMode = "steam" | "midnight" | "green" | "purple" | "amber" | "contrast";
export type PanelKind = null | "calendar" | "volume" | "bluetooth" | "wifi";
export type FocusZone = "apps" | "side-left" | "side-right" | "footer" | "panel";

export interface Palette {
  backdrop: string;
  bg: string;
  panel: string;
  panelEdge: string;
  card: string;
  cardSel: string;
  cardEdge: string;
  accent: string;
  textTitle: string;
  textName: string;
  textSel: string;
  textMuted: string;
  selRow: string;
  closeBg: string;
  closeArmedBg: string;
}

export interface AppEntry {
  id: string;
  appid: string;
  win: string | null;
  name: string;
  icon: string | null;
  thumb: string | null;
  closable: boolean;
}

export interface SettingsSnapshot {
  layout: LayoutMode;
  thumb_ttl: number;
  gesture: string;
  zone_px: number;
  zone_w_px: number;
  menu_gestures: boolean;
  footer: boolean;
  theme: ThemeMode;
  theme_override: boolean;
  lang: string;
}

export interface Status extends SettingsSnapshot {
  enabled: boolean;
  version: string;
  running: boolean;
  pid: number;
  touch_ok: boolean;
  touch_installer: boolean;
  error: string;
}

export interface BatteryInfo {
  hasBattery: boolean;
  percent: number;
  charging: boolean;
  plugged: boolean;
}

export interface RawAudioStream {
  id: number;
  strName: string;
  flVolume: number;
  unPID: number;
}

export interface AudioStreamMeta {
  app: string;
  media: string;
  pid?: number;
  muted?: boolean;
}

export interface AudioMeta {
  volume: number | null;
  muted: boolean;
  streams: Record<string, AudioStreamMeta>;
}

export interface AudioStream {
  id: number;
  app: string;
  media: string;
  name: string;
  volume: number;
  pid: number;
}

export interface AudioGroup {
  key: string;
  name: string;
  volume: number;
  streams: AudioStream[];
}

export interface BtDevice {
  name: string;
  addr: string;
  connected: boolean;
}

export interface BtState {
  powered: boolean;
  devices: BtDevice[];
}

export interface WifiNetwork {
  key: string;
  name: string;
  connected: boolean;
  saved: boolean;
  deviceId: number;
  deviceWapId: number;
}

export interface WifiState {
  enabled: boolean;
  networks: WifiNetwork[];
}

export type DaemonEvent =
  | { type: "ready"; pid: number }
  | {
      type: "open";
      session_id: number;
      mode: OverlayMode;
      sticky: boolean;
      layout: LayoutMode;
      sel: number;
      apps: AppEntry[];
    }
  | { type: "nav"; session_id: number; sel: number }
  | {
      type: "thumb";
      session_id: number;
      id?: string;
      appid: string;
      win?: string | null;
      data: string;
    }
  | {
      type: "app_removed";
      session_id: number;
      id?: string;
      appid: string;
      win?: string | null;
      sel: number;
    }
  | {
      type: "close";
      session_id: number;
      reason: "commit" | "cancel" | "steam_menu";
      appid: string | null;
      win?: string | null;
    }
  | { type: "switched"; appid: string; win?: string | null }
  | { type: "menu_gesture"; which: SteamMenuTarget }
  | { type: "force_close" };

export interface OverlaySessionState {
  sessionId: number;
  mode: OverlayMode;
  sticky: boolean;
  layout: LayoutMode;
  sel: number;
  apps: AppEntry[];
}

export interface UnregisterableHandle {
  unregister?: () => void;
  Unregister?: () => void;
}

export interface CompositionStateStoreLike {
  AddMinimumCompositionStateRequest: (mode: number, key: string) => void;
  RemoveMinimumCompositionStateRequest: (mode: number, key: string) => void;
  m_mapCompostionRequestsDebugInfo?: Map<string, number>;
}

export interface CatchAllHandle {
  Unregister?: () => void;
}

export interface FocusNavControllerLike {
  SetCatchAllGamepadInput?: (
    cb: (button: number, isDown: boolean, isRepeat?: boolean) => boolean,
  ) => CatchAllHandle | void;
}

export interface SteamMenuStoreLike {
  m_eQuickAccessTab?: number;
  OpenMainMenu?: () => void;
  OpenQuickAccessMenu?: (tab: number, focus?: boolean) => void;
  OpenSideMenu?: (side: number) => void;
}

export interface SteamWindowInstanceLike {
  CompositionStateStore?: CompositionStateStoreLike;
  BrowserWindow?: Window;
  MenuStore?: SteamMenuStoreLike;
  Navigator?: {
    Home?: (args: Record<string, unknown>) => void;
    Settings?: (page: string) => void;
  };
  GetFocusNavContext?: () => { m_controller?: FocusNavControllerLike } | undefined;
}

export interface RawBatteryState {
  bHasBattery?: boolean;
  eACState?: number;
  eBatteryState?: number;
  flLevel?: number;
}

export interface RawAudioDevice {
  id: number;
  sName: string;
  bHasOutput?: boolean;
  flOutputVolume?: number;
}

export interface RawAccessPoint {
  type?: number;
  displayName?: string;
  isSaved?: boolean;
  isConnected?: boolean;
  deviceId?: number;
  deviceWapId?: number;
}

export interface SteamGlobals {
  __alttabOverlayCleanup?: () => void;
  SP_REACTDOM?: {
    createPortal?: (children: ReactNode, container: Element) => ReactNode;
  };
  FocusNavController?: FocusNavControllerLike;
  SteamUIStore?: {
    ActiveWindowInstance?: SteamWindowInstanceLike;
    MainWindowInstance?: SteamWindowInstanceLike;
    m_WindowStore?: {
      MainWindowInstance?: SteamWindowInstanceLike;
      SetFocusedAppWindowID?: (appid: number, windowId: number) => void;
    };
    MainRunningAppID?: number;
    SetRunningApp?: (appid: number) => void;
  };
  SystemPowerStore?: {
    batteryState?: RawBatteryState;
  };
  SystemNetworkStore?: {
    m_bWifiEnabled?: boolean;
    isWifiEnabled?: boolean;
    m_mapNetworkAccessPoints?: Map<string, unknown>;
    GetAccessPoint?: (key: string) => RawAccessPoint | undefined;
    SetWifiEnabled?: (enabled: boolean) => Promise<unknown> | void;
    Connect?: (params: { deviceId: number; deviceWapId: number }) => Promise<unknown> | void;
  };
  ControllerStore?: {
    GetControllers?: () => Array<{ idx: number; type?: number; name?: string }>;
  };
  SteamClient?: {
    Apps?: {
      TerminateApp?: (gameId: string, force: boolean) => void;
    };
    Input?: {
      TriggerSimpleHapticEvent?: (
        idx: number,
        eHapticLocation: number,
        intensity: number,
        gainDb: number,
        other?: number,
      ) => void;
    };
    System?: {
      UI?: {
        CloseGameWindow?: (appid: number, windowId: number) => void;
      };
      RegisterForBatteryStateChanges?: (
        cb: (state: RawBatteryState) => void,
      ) => UnregisterableHandle | void;
      Audio?: {
        GetDevices?: () => Promise<{
          activeOutputDeviceId?: number;
          vecDevices?: RawAudioDevice[];
        }>;
        GetApps?: () => Promise<{ rgApps?: RawAudioStream[] }>;
        SetDeviceVolume?: (deviceId: number, eChannel: number, flVolume: number) => void;
        SetAppVolume?: (appId: number, flVolume: number) => void;
        RegisterForDeviceVolumeChanged?: (cb: () => void) => UnregisterableHandle | void;
        RegisterForAppVolumeChanged?: (cb: () => void) => UnregisterableHandle | void;
        RegisterForAppAdded?: (cb: () => void) => UnregisterableHandle | void;
        RegisterForAppRemoved?: (cb: () => void) => UnregisterableHandle | void;
      };
      Network?: {
        RegisterForDeviceChanges?: (cb: (buf?: ArrayBuffer) => void) => UnregisterableHandle | void;
        Device?: {
          Disconnect?: (deviceId: number) => Promise<unknown> | void;
        };
      };
    };
  };
  appStore?: {
    allApps?: Array<{
      appid: number;
      GetGameID: () => string;
    }>;
  };
}

declare global {
  interface Window {
    __alttabOverlayCleanup?: () => void;
  }
}
