import type { ReactNode } from "react";

export type OverlayMode = "alt" | "sticky" | "touch";
export type LayoutMode = "thumbs" | "list";
export type SteamMenuTarget = "MAIN" | "QA" | "HOME";

export interface AppEntry {
  appid: string;
  name: string;
  icon: string | null;
  thumb: string | null;
  closable: boolean;
}

export interface Status {
  enabled: boolean;
  version: string;
  running: boolean;
  pid: number;
  layout: LayoutMode;
  thumb_ttl: number;
  gesture: string;
  zone_px: number;
  zone_w_px: number;
  menu_gestures: boolean;
  footer: boolean;
  theme: string;
  theme_override: boolean;
  lang: string;
  touch_ok: boolean;
  touch_installer: boolean;
  error: string;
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
  | { type: "thumb"; session_id: number; appid: string; data: string }
  | { type: "app_removed"; session_id: number; appid: string; sel: number }
  | {
      type: "close";
      session_id: number;
      reason: "commit" | "cancel" | "steam_menu";
      appid: string | null;
    }
  | { type: "switched"; appid: string }
  | { type: "menu_gesture"; which: SteamMenuTarget }
  | { type: "force_close" }
  | { type: "apps"; apps: AppEntry[] };

export interface OverlaySessionState {
  sessionId: number;
  mode: OverlayMode;
  sticky: boolean;
  layout: LayoutMode;
  sel: number;
  apps: AppEntry[];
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
  };
  GetFocusNavContext?: () => { m_controller?: FocusNavControllerLike } | undefined;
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
    };
    SetRunningApp?: (appid: number) => void;
  };
  SteamClient?: {
    Apps?: {
      TerminateApp?: (gameId: string, force: boolean) => void;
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
