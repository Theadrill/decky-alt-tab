# Alt+Tab Switcher — Steam Overlay Mode Migration Plan

Survey date: **2026-12-29** · Baseline: **v0.2.5** (`main`, commit `6700164`)
Working branch: **`overlay`** (`main` stays untouched until final merge decision)
Environment: SteamOS (Game Mode / gamescope 3.17.2), Decky Loader v4.0.0, Steam Client (Chrome 126).

> Complete codebase inventory, architectural decisions, risks, validation spikes, and phase-by-phase plan for migrating the Switcher UI (currently a separate Tkinter X11 window backed by a fake `STEAM_GAME=777001` app) to Steam's native **Overlay composition mode** rendered in React inside Decky.

---

## 0. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Visual layout | **Keep current layout** with **high visual fidelity to v0.2.5** (`docs/screenshots/switcher-thumbs.png` & `switcher-list.png`): dark slate panel (`rgba(35, 38, 47, 0.94)`, `3px solid #4a5064`), centered bold `22px` title + mode hint, up to 5 columns of `204×172` thumb cards (`184×116` thumb box, `#1d2027` / `#2c3140` selected with `3px solid #6ea8ff`, bottom `22px` icon + `16px` name), `800px` wide / `52px` row list layout (`#3b4a73` selected row with `▸`, `40px` icon, `22px` name), round red two-tap close button (`×` → `✓`). Only the opaque `#101216` screen background becomes translucent + blurred (`rgba(10, 14, 22, 0.45)` + `backdrop-filter: blur(12px)`). |
| 2 | Gamepad navigation | Deferred to **Phase 3** (low risk; does not block core). |
| 3 | Tkinter fallback | **Drop completely.** Maintain a single implementation only. Legacy Tk code remains accessible in git history (`v0.2.5`). |
| 4 | Branch & repo workflow | Push **`overlay`** to `origin`; keep `main` untouched. Keep Phase 1 spike scripts **local only** (never commit them). Write project docs in **English** to reduce token overhead while keeping full technical depth. |
| 5 | Dev version & deploy | Bump `package.json` to **`0.3.0-dev`** on `overlay`. Dev installs copy to `/home/deck/homebrew/plugins/decky-alt-tab` and restart `plugin_loader` via `sudo`. |
| 6 | Legacy cleanup & code style | Delete legacy Tk file (`alttab_daemon.py`) right at the start of Phase 2 on `overlay`; use `git show main:alttab_daemon.py` (`v0.2.5`) as reference instead of keeping dead files side by side. Keep the codebase modular with clear separation of responsibilities, shared helpers, and strict simplicity — use **concrete classes** where state + lifecycle belong together (`SessionController`, `MruTracker`, `ThumbRefresher`, `InputMonitor`, `DaemonBridge`) and plain module functions for stateless utilities (`x11`, icon/art encoding). **NO over-engineering** (no abstract hierarchies, DI containers, factories, or ceremony). |

Consequence of decision 3: **no automatic fallback**. If the Overlay API becomes unavailable after a Steam update, the plugin disables the switcher and shows a clear notice in settings instead of trying a second UI path. Feature detection (Section 6) and cleanup/failsafes (Section 7) are therefore mandatory.

## 1. Survey Summary

- **~45% of the daemon** is manual Tkinter UI rendering (layout math, hit-testing, fast-scroll paths, panels) → **replaced by React/HTML/CSS**.
- **~15%** is workarounds for living inside a fake app (`777001`, focus-steal fighting, volume OSD suppression, `REFRONT`, `steal give-up`) → **deleted**.
- **~25%** is the core engine (evdev keyboard/mouse/touch, app discovery, MRU, icons, thumbnails, `set_baselayer` switching, Bluetooth) → **stays in Python** as a headless daemon.
- **~15%** is hand-rolled CDP bridging into Steam (audio, Wi-Fi, menus, terminate, haptics) needed only because the daemon ran outside Steam → **replaced by direct `SteamClient.*` calls**, largely push-based instead of polled.
- **Measured baseline (v0.2.5, idle):** **111 MB RSS, 17 threads, ~1% CPU** (Tk poll loop wakes every 25 ms even when idle).

## 2. Current Codebase Inventory

Approximate line ranges in [alttab_daemon.py](../alttab_daemon.py) (5,737 lines), [main.py](../main.py) (450), and [src/index.tsx](../src/index.tsx) (516).

| Block | Location | Responsibility | Fate |
|---|---|---|---|
| Boot / infra | L1–205, L5675–5737 | Single-instance flock, logging, `SIGTERM`, parent-pid watchdog | **Keep** (slimmed) |
| X11 via ctypes | L207–466 | Read/write `GAMESCOPECTRL_BASELAYER_APPID`, `GAMESCOPE_FOCUSED_APP`, `FOCUSABLE_APPS/WINDOWS` | **Keep** (switching & listing) |
| Keyboard/mouse (evdev) | L470–640 | Alt, Tab, Shift, Super, Esc, Enter, arrows, middle-button hold; netlink hot-plug | **Keep** |
| Touch gestures | L642–716, L1161–1277 | Bottom/top/corner switcher gestures + Steam menu edge swipes | **Keep** |
| Hand-rolled CDP client | L718–840 | Custom RFC 6455 WebSocket client for Steam DevTools (`127.0.0.1:8080`) | **Delete** (frontend calls Steam directly; backend keeps minimal CDP only as last-resort failsafe if needed) |
| Steam helpers | L843–977 | `SetRunningApp`, `TerminateApp`, open menus, open Settings | **Move to frontend** |
| Theme/palette scraper | L979–1160 | Sample Steam/CSS Loader variables and flatten translucency to solid colors for Tk | **Delete** (native CSS inheritance) |
| MRU + focus-steal guard | L1279–1465 | Track recent apps; detect/fight Steam stealing focus | **Keep MRU; delete steal guard** |
| Tk window + fake app | L1467–1522 | Fullscreen X11 window tagged `STEAM_GAME=777001` | **Delete** |
| App info | L1524–1554 | Title/window/WM_CLASS/PID per appid (`FOCUSABLE_WINDOWS`) | **Keep** |
| Icons | L1556–1820 | `_NET_WM_ICON`, librarycache, SteamGridDB, freedesktop theme, `shortcuts.vdf` | **Keep** |
| Thumbnails | L1823–2100 | Async `XGetImage`, all-black (direct scanout) detection, local Steam/SteamGridDB art | **Keep** (deliver as data URI) |
| `Session` state machine | L2109–2210, L5348–5660 | Alt+Tab 120 ms tolerance, quick-tap direct switch, sticky mode (Super/touch/middle-hold), commit/cancel | **Keep** (headless) |
| Tk UI (consts, scroll, hit-test) | L2290–2600, L4790–5340 | Fast scroll, pointer/wheel/touch hit-testing | **Delete → React** |
| Footer + calendar | L4330–4420, L4060–4200 | Clock, battery, icons, Windows-11-style calendar flyout | **Rewrite in React** |
| Volume (master + per-app) | L2594–3330, L3700–3960 | `wpctl` + Steam Audio via CDP, ES-module closure capture for OSD suppression | **React + `SteamClient.System.Audio`** |
| Bluetooth | L3333–3425, L3985–4060 | `bluetoothctl` | **Keep Python backend; panel in React** |
| Wi-Fi | L3426–3600, L4200–4330 | `nmcli` + webpack network store hunt | **React + `SteamClient.System.Network`** |
| Haptics | L3600–3620 | `TriggerSimpleHapticEvent` | **Move to frontend** |
| `main.py` | 450 | Daemon lifecycle, env-var settings, watchdog, touch-rule installer launcher | **Keep & expand** (IPC bridge) |
| `index.tsx` | 516 | Settings QAM panel only | **Keep + add Overlay root** |

## 3. Native Steam APIs (Verified Live)

Inspected directly inside `SharedJSContext` (Chrome 126, `CSS.supports('backdrop-filter', 'blur(8px)') === true`):

| Current workaround | Native inside Decky |
|---|---|
| `wpctl` + CDP + ES-module store capture | `SteamClient.System.Audio`: `GetDevices`, `SetDeviceVolume`, `GetApps`, `SetAppVolume`, `RegisterForDeviceVolumeChanged`, `RegisterForAppVolumeChanged`, `RegisterForAppAdded/Removed` |
| 2 s per-app volume polling | Push events (`RegisterFor*`) |
| `nmcli` + webpack store hunt | `SteamClient.System.Network`: `SetWifiEnabled`, `StartScanningForNetworks`, `RegisterForDeviceChanges`, `Device` |
| `/sys/class/power_supply` reads | `SteamClient.System.RegisterForBatteryStateChanges` |
| Open menus over CDP | `MenuStore.OpenMainMenu` / `OpenQuickAccessMenu` (direct) |
| Close app over CDP | `SteamClient.Apps.TerminateApp` |
| Volume OSD suppression refcount | No longer needed (verify z-order in Spike S2) |
| Haptics over CDP | `SteamClient.Input.TriggerSimpleHapticEvent` |
| Brightness (bonus, free) | `SteamClient.System.Display.SetBrightness` |
| **Bluetooth** | **No `SteamClient.System.Bluetooth` API** → keep `bluetoothctl` in Python |

**Overlay proof (mockup test, 2026-12-29):** `CompositionStateStore.AddMinimumCompositionStateRequest(2, key)` sets `STEAM_OVERLAY=1` and `STEAM_INPUT_FOCUS=1` on the Steam window (`UIComposition.Overlay = 2`). Takes effect when at least one non-Steam focusable window exists; otherwise Steam keeps `Opaque` (`3`).

## 4. Target Architecture

```mermaid
flowchart LR
    subgraph SteamUI["Steam (steamwebhelper)"]
        FE["Decky Frontend (React)<br/>overlay + footer + panels"]
        API["SteamClient.* (audio, net, battery, menus, apps)"]
        COMP["CompositionStateStore<br/>(requests Overlay mode)"]
        FE --> API
        FE --> COMP
    end
    subgraph Decky["Decky Backend (main.py)"]
        BR["Bridge + settings + lifecycle"]
    end
    subgraph Daemon["Headless Daemon (system python3)"]
        IN["evdev: keyboard, mouse, touch"]
        APPS["app list, MRU, icons, thumbs"]
        SW["app switching (BASELAYER)"]
        BT["bluetoothctl"]
    end
    FE <-->|"decky.emit / callable"| BR
    BR <-->|"JSON lines (stdin/stdout)"| Daemon
    IN -->|"open/nav/confirm"| BR
    SW --> GS["Gamescope"]
```

This matches the pattern used by Floater (`main.py` ↔ lightweight helper over stdin/stdout line-delimited JSON, avoiding stale socket files and bind races).

### 4.1 Bridge Protocol (Draft)

Daemon → frontend (forwarded via `main.py` → `decky.emit`):
- `open { mode: "alt" | "sticky" | "touch" }`
- `nav { dir | step }`
- `confirm`, `cancel`, `alt_released`, `force_close`
- `apps { items: [{ appid, name, icon, thumb, closable }] }` (data URI)
- `thumb { appid, data }` (incremental stale-while-revalidate update)
- `bt_state { powered, devices }`
- `settings_changed { ... }`

Frontend → daemon (via `callable` → Unix socket):
- `commit(appid)`, `cancel()`, `close_app(appid)` (or direct `TerminateApp` from frontend)
- `get_apps()`, `bt_toggle(addr)`, `bt_power(on)`
- `set_settings({ ... })` (live update, no daemon restart)
- `overlay_state({ open: bool })` (daemon tracks whether to swallow/release keys)

Rule: **evdev remains the single source of truth** for keyboard triggers/nav (`Alt`, `Tab`, `Shift`, `Super`, `Esc`, `Enter`, arrows). The DOM handles touch, mouse, wheel, and (Phase 3) gamepad.

### 4.2 Modular Layout & Engineering Principles

- **Concrete classes for state + lifecycle** (`SessionController`, `MruTracker`, `ThumbRefresher`, `InputMonitor`, `DaemonBridge`) and **plain module functions for stateless helpers** (`x11`, icon/art encoding).
- **No over-engineering:** avoid abstract base classes, service locators, factories, heavy state libraries (e.g., Redux), or multi-layer DTO wrappers.
- **No legacy side by side:** delete `alttab_daemon.py` on `overlay` at the start of Phase 2; reference `main` via `git show main:alttab_daemon.py` when porting logic.
- **Reuse shared helpers:** single Steam API facade, shared i18n, themes, and icon/thumbnail helpers.

Target structure:
- `daemon/` (headless system `/usr/bin/python3` package, replacing the 5,737-line monolith):
  - `daemon/x11.py` — `libX11` ctypes, Gamescope atoms, `MruTracker`, `set_baselayer`, `capture_window_rgb`.
  - `daemon/input_evdev.py` — `InputMonitor`: keyboard (`Alt+Tab`, `Super`, nav keys), mouse middle-hold, touchscreen gestures, netlink hot-plug.
  - `daemon/media.py` — icon resolution (PNG alpha data URIs) & JPEG q80 thumbnail cache + `ThumbRefresher`.
  - `daemon/session.py` — `SessionController` state machine (120 ms tolerance, quick-tap, sticky mode, commit/cancel, `force_close` Esc guard).
  - `daemon/system_io.py` — async `bluetoothctl` + PipeWire/PulseAudio mute/stream-metadata wrapper (added in Phase 3).
  - `daemon/server.py` + `daemon/__main__.py` — flock single-instance, parent-pid watch, stdin/stdout JSON-lines loop.
- `main.py` — thin Decky backend (`DaemonBridge` + `Plugin`): settings persistence, daemon spawn/watchdog, live stdin/stdout bridge (`decky.emit` / `callable`), touch installer launcher, last-resort CDP cleanup failsafe.
- `src/` (React/TypeScript frontend):
  - `src/types.ts` — shared IPC & UI data types.
  - `src/i18n.ts` — EN/PT strings & locale helper.
  - `src/steam/overlay.ts` — thin facade for `CompositionStateStore`, `SetCatchAllGamepadInput`, idempotent cleanup, feature detection, and `SteamClient.*` / `MenuStore` calls.
  - `src/hooks/useOverlaySession.ts` — subscribes to backend events, owns open/close/selection state and failsafe timer.
  - `src/components/SwitcherOverlay.tsx` — overlay backdrop + v0.2.5-faithful viewport-relative `thumbs`/`list` switcher + two-tap close X.
  - `src/components/SettingsPanel.tsx` — Decky QAM settings panel (live updates, no daemon restarts).
  - *(Phase 3)* `src/components/FooterBar.tsx`, `VolumePanel.tsx`, `WifiPanel.tsx`, `BluetoothPanel.tsx`, `CalendarPanel.tsx`, `src/themes.ts`.
  - `src/index.tsx` — minimal plugin entry registering settings, global overlay component, and `onDismount` cleanup.

## 5. Trade-offs

**Gains**
- Instant open with **no ~200 ms gamescope fade** and **no fake `777001` app** in Steam's running-apps list.
- **Real translucency & blur**; inherits Steam/CSS Loader themes natively (including glass themes).
- Eliminates ~500 lines of focus-steal fighting, `REFRONT`, and volume-OSD suppression hacks.
- **Live settings updates**: today every setting change **restarts the daemon** (hence the 600 ms slider debounce).
- Push-based footer state (battery, volume, Wi-Fi).
- Gamepad navigation support (Phase 3).
- Lower daemon footprint (target ~40–60 MB vs 111 MB baseline; **measure in Phase 4**).

**Costs**
- Rewrite ~2,400 lines of Tk UI in React.
- New daemon ↔ backend ↔ frontend IPC bridge (protocol, reconnect, lifecycle).
- Depends on internal Steam API (`CompositionStateStore`) with **no Tk fallback** (Decision 3).

## 6. Risks & Mitigations

| # | Risk | Mitigation |
|---|---|---|
| R1 | **Z-order** with QAM / Main Menu (separate windows: `QuickAccess_uid2`, `MainMenu_uid2`) and Volume OSD | Validate in Spike S2; close switcher before opening menus (matches current STEAM/OPTIONS behavior) |
| R2 | **Soft-lock**: overlay stays open if frontend crashes/reloads, leaking composition refcount | Idempotent cleanup on `window`; `onDismount` always cleans; max-session failsafe timer; daemon watches evdev `Esc`/`Steam` and sends `force_close`; backend CDP cleanup as last resort |
| R3 | **Steam update breaks internal API** | Feature-detect methods on load; if missing, disable switcher and show clear notice in settings (no Tk). Reuse `findModuleChild` pattern from `decky-pip` |
| R4 | Keyboard key-up quirks inside CEF | Keep evdev as single source of truth |
| R5 | Local file access for thumbnails | Send small JPEG data URIs over IPC; direct-scanout black-frame limitation remains unchanged |
| R6 | React cost inside `steamwebhelper` | Mount on open, **unmount on close** (decide in Spike S5); zero idle polling |
| R7 | Open latency | Benchmark mount-on-open vs pre-mounted hidden in Spike S5 |
| R8 | `steamwebhelper` restarts | `main.py` re-pushes state; frontend re-registers on mount |

## 7. Mandatory Failsafes (Non-Negotiable)

1. Every `AddMinimumCompositionStateRequest(2, key)` has a **guaranteed paired** `RemoveMinimumCompositionStateRequest(2, key)` via an idempotent cleanup stored on `window`.
2. Every `FocusNavController.SetCatchAllGamepadInput(...)` registration has a **guaranteed paired** `catchAllHandle.Unregister()` invoked in the same idempotent cleanup (prevents leaving gamepad input captured after close/crash).
3. Plugin `onDismount` always invokes cleanup.
4. Max-session failsafe timer (e.g. 120 s) auto-closes the overlay.
5. Daemon watches `Esc` and `Steam` via evdev: if the frontend does not confirm close within 1 s, emit `force_close` (backend may invoke CDP cleanup as last resort).
6. On plugin unload/uninstall, `main.py` ensures no composition request or catch-all handler remains leaked.

## 8. Validation Spikes (Phase 1 — Local Only)

Scripts live strictly in the local scratch directory (never committed to the repo).

| # | Spike | Question | Result |
|---|---|---|---|
| S1 | Touch + drag/scroll inside overlay | Does CEF scrolling work cleanly without leaking touches to the game? | ☑ **PASS** — Smooth finger drag-scroll and tap selection across 14 items on `1280×800` internal display; zero touches leaked to the underlying app. **Constraint discovered:** panel height MUST be viewport-relative (`max-height: calc(100vh - ...)`) to fit `1280×800` handheld and `1280×720` docked displays (fixed pixel heights that fit 1080p overflow 800p). |
| S2 | QAM / Main Menu / Volume OSD while overlay open | What renders on top? Do they coexist cleanly? | ☑ **PASS** — Physical Volume +/- adjusts volume while Steam's native Volume OSD renders *behind* our overlay without stealing focus (ideal, since we provide our own volume bars). Physical `STEAM` (`27`) and `...` (`28`) buttons cleanly close the overlay and open Steam's menus when our `SetCatchAllGamepadInput` handler invokes `cleanup()` and returns `false`. |
| S3 | `backdrop-filter: blur` over running app | Does CSS blur work visually and is GPU/FPS cost acceptable? | ☑ **PASS** — `CSS.supports('backdrop-filter', 'blur(12px)') = true` (unprefixed); verified visually on device that `backdrop-filter: blur(12px)` blurs the live app behind the overlay cleanly. (`GAMESCOPE_BLUR_MODE = 0`, `GAMESCOPE_BLUR_RADIUS` absent.) |
| S4 | Data-URI thumbnails via `decky.emit` (10 apps) | Payload size and decode/paint latency? | ☑ **PASS** — Real `184×116` thumbnail (`thumb_2895711368.ppm`): JPEG q80 = 6.0 KB (8.1 KB base64 URI, 12.3 ms encode) vs PNG = 9.5 KB (12.7 KB URI, 3.8 ms encode). 10 unique JPEG q80 URIs = 78.9 KB total; browser inject 0.7 ms + decode 25.6 ms + 2× rAF paint 15.9 ms = 42.2 ms JS total (57.6 ms CDP round-trip), all decoded cleanly. **Decision:** use JPEG q80 cached per appid. |
| S5 | Mount-on-open vs pre-mounted hidden | Time to 2nd `requestAnimationFrame` | ☑ **PASS** — 5-run median to 2nd `rAF`: mount-on-open **12.8 ms** (6.1–20.6 ms) vs pre-mounted hidden **13.0 ms** (5.7–17.5 ms). **Decision:** mount-on-open (zero idle DOM/React footprint for identical open latency). |
| S6 | Reload / double-cleanup with overlay open | Refcount returns to 0 and `STEAM_OVERLAY=0`? | ☑ **PASS** — Paired add/remove + idempotent double-cleanup verified: `m_mapCompositionStateRequests.get(2)` returns to `0`, debug key removed, `STEAM_OVERLAY = 0`, `STEAM_INPUT_FOCUS = 0`. `DeckyPluginLoader.routerHook.addGlobalComponent` / `removeGlobalComponent` confirmed. |
| S7 | Gamepad (D-pad/A/B) inside overlay | Does Steam route input / `@decky/ui` focus cleanly? | ☑ **PASS** — **Critical discovery & fix:** without intercepting `FocusNavController`, D-pad/B leaked into Steam's invisible background navigation tree (`GamepadUI_Full_Root`), causing `B` to back out to Steam Home behind the overlay. Fixed cleanly via `FocusNavController.SetCatchAllGamepadInput((btn, isDown, isRepeat) => ...)`: returning `true` blocks all leakage, enables D-pad/stick/A/B handling (with Steam's auto-repeat), and closing + returning `false` on `STEAM_GUIDE (27)` / `STEAM_QUICK_MENU (28)` lets physical Steam/`...` buttons work natively. **Requirement noted:** Phase 3 gamepad navigation must cover the *entire* Switcher UI (cards/list, close X, footer bar, all flyout panels, side buttons), not only the app list. |

**Gate:** S1, S2, S4, S6, and S7 all passed; ready for Phase 2.

**Finalized Design Choices from Phase 1:**
- **Mount strategy:** mount-on-open (unmount on close) — identical latency (~12.8 ms) with zero idle footprint.
- **Visuals:** CSS `backdrop-filter: blur(12px)` + translucent dark tint; strict viewport-relative sizing (`max-height` fitting `1280×800` handheld and `1280×720` docked displays with footer space reserved).
- **Thumbnails:** JPEG q80 base64 data URIs cached per appid (~6 KB each).
- **Input isolation:** `FocusNavController.SetCatchAllGamepadInput` is **mandatory starting in Phase 2** (even before full Phase 3 gamepad navigation) so D-pad/B never drive Steam's invisible background UI while the overlay is open; closing and returning `false` on `STEAM_GUIDE (27)` / `STEAM_QUICK_MENU (28)` keeps physical Steam and `...` buttons working natively.

---

## 9. Step-by-Step Plan

Legend: ☐ pending · ☑ done. Each phase ends with focused commit(s) on `overlay`.

### Phase 0 — Preparation
- ☑ Complete codebase survey and live Steam API introspection.
- ☑ Overlay mockup test approved by user (2026-12-29).
- ☑ Local `overlay` branch created from `main` (v0.2.5 / `6700164`).
- ☑ Migration doc saved in `docs/overlay-migration.md` (translated to English).
- ☑ Toolchain verified: Node v22.24.0 via `nvm`, pnpm 9.15.9, `gh` logged in as `Theadrill`.
- ☑ Dev deploy workflow defined (`sudo` copy to `/home/deck/homebrew/plugins/decky-alt-tab` + `systemctl restart plugin_loader`).
- ☑ Baseline idle stats captured (111 MB RSS / ~1% CPU / 17 threads); open-latency baseline noted as pending Phase 4 comparison.
- ☑ Version bumped to `0.3.0-dev` in `package.json` on `overlay`.
- ☑ Branch `overlay` pushed to `origin` (`main` untouched).

### Phase 1 — Spikes (Local Scratch Only)
- ☑ 1.1 Automated benchmarks script (`S4` data URI JPEG vs PNG + 10-img decode, `S5` mount-on-open vs pre-mounted hidden, `S6` refcount/double-cleanup, `S3` gamescope blur atom inspection).
- ☑ 1.2 Interactive spike overlay harness (`S1` touch/scroll 14 cards, `S2` Main Menu/QAM/Volume OSD, `S3` live CSS blur toggle, `S7` gamepad `SetCatchAllGamepadInput` isolation).
- ☑ 1.3 User tests `S1`, `S2`, `S3`, `S7` on device (including internal `1280×800` screen, physical Vol+/-/STEAM/`...` buttons) and reports observations.
- ☑ 1.4 Record all results in Section 8 and finalize design choices (mount-on-open, JPEG q80, CSS blur, viewport-relative height, mandatory `SetCatchAllGamepadInput`).
- ☑ 1.5 **Commit:** `docs: record Phase 1 overlay spike results`.

### Phase 2 — Core Switcher in Overlay
Goal: `Alt+Tab` / `Super` / touch gesture opens Overlay; shows real apps with icon + thumbnail; navigate, switch, close app (two-tap X), cancel. **No footer yet.** *(Phase 2 commits stay local until user requests push.)*

Daemon & bridge
- ☑ 2.0 Delete legacy `alttab_daemon.py` on `overlay` (Decision 6; reference `git show main:alttab_daemon.py` when porting).
- ☑ 2.1 Create modular headless `daemon/` package (no Tk, no `STEAM_GAME=777001`, no `REFRONT`, no OSD suppression):
  - `daemon/x11.py` (Gamescope atoms, `MruTracker`, `set_baselayer`, `capture_window_rgb`)
  - `daemon/input_evdev.py` (`InputMonitor`: keyboard, middle-hold mouse, touch gestures, netlink hot-plug)
  - `daemon/media.py` (icons + JPEG q80 thumbnail cache + `ThumbRefresher`)
  - `daemon/session.py` (`SessionController`: 120 ms tolerance, quick-tap, sticky, commit/cancel, `force_close` Esc guard)
  - `daemon/server.py` + `daemon/__main__.py` (flock, parent-pid watch, stdin/stdout JSON-lines server)
- ☑ 2.2 Define line-delimited JSON protocol (Section 4.1) over stdin/stdout (Floater pattern).
- ☑ 2.3 Slim `main.py` into thin bridge (`DaemonBridge` + `Plugin`): async subprocess stdio bridge, `decky.emit` / `callable` forwarding, watchdog, persisted settings (live updates, no env-var restarts), last-resort CDP `force_close` cleanup.
- ☑ 2.4 Deliver icons as PNG data URIs (alpha preserved) and thumbnails as JPEG q80 base64 data URIs (cached per appid; incremental `thumb` events).

Frontend
- ☑ 2.5 `src/types.ts`, `src/i18n.ts`, and `src/steam/overlay.ts` (thin facade: paired add/remove for state `2`, mandatory `FocusNavController.SetCatchAllGamepadInput` isolation passing `STEAM_GUIDE (27)` / `STEAM_QUICK_MENU (28)` through after closing, idempotent cleanup, feature detection, `SteamClient.*` / `MenuStore` helpers).
- ☑ 2.6 `src/hooks/useOverlaySession.ts` + overlay root registered via `routerHook.addGlobalComponent` in minimal `src/index.tsx` (mount-on-open per S5).
- ☑ 2.7 `src/components/SwitcherOverlay.tsx`: `thumbs` and `list` layouts, selection state, mode hint (alt/sticky/touch), empty state — **faithful to v0.2.5 visual layout** (`switcher-thumbs.png` / `switcher-list.png`) with translucent CSS `backdrop-filter: blur(12px)` backdrop and strict viewport-relative sizing (`max-height` fitting `1280×800` and `1280×720` with footer space reserved).
- ☑ 2.8 Extract `src/components/SettingsPanel.tsx` from `src/index.tsx` (live updates, feature-missing warning if Overlay API unavailable).
- ☑ 2.9 Interaction: touch/mouse/wheel, scroll, two-tap close (`X` → ✓), backdrop tap cancels.
- ☑ 2.10 Steam actions: direct `SetRunningApp` on commit, `TerminateApp` on close, cleanup in `onDismount`.
- ☑ 2.11 All 6 mandatory failsafes (Section 7, including `catchAllHandle.Unregister()`) implemented and tested.

Validation
- ☐ 2.12 Manual checklist: quick-tap Alt+Tab, held Alt+Tab, Shift+Tab, Super, edge gesture, middle-button hold, Esc, 1 app, 0 apps, 10+ apps (scroll), app closing mid-session.
- ☑ 2.13 Focused commits per block (daemon, bridge, frontend, failsafes).

### Phase 3 — Full Parity
- ☑ 3.1 `src/components/FooterBar.tsx`: clock (`Date`, PT/EN 24h/12h) + battery (`SystemPowerStore` + `RegisterForBatteryStateChanges`).
- ☑ 3.2 `src/components/CalendarPanel.tsx`: calendar flyout in React (collapsible, prev/next month, Sunday-first 6×7 grid, today fill, selected ring).
- ☑ 3.3 `src/components/VolumePanel.tsx`: master + per-app volume via `SteamClient.System.Audio` push events + `daemon/system_io.py` mute/metadata (`wpctl`/`pactl`).
- ☑ 3.4 `src/components/WifiPanel.tsx`: Wi-Fi via `SystemNetworkStore` + `SteamClient.System.Network` (toggle radio, connect/disconnect, open Settings → Internet).
- ☑ 3.5 `daemon/system_io.py` (`bluetoothctl` + audio mute/meta) + `src/components/BluetoothPanel.tsx`.
- ☑ 3.6 Side `STEAM` / `OPTIONS` buttons (close switcher, call `MenuStore`).
- ☑ 3.7 `src/themes.ts`: built-in color themes (Midnight/Green/Purple/Amber/High contrast); `Steam` inherits CSS Loader vars (including glass tokens); override toggle.
- ☑ 3.8 PT/EN localization fully in `src/i18n.ts` (drop `ALTTAB_LANG`).
- ☑ 3.9 **Live settings** (no daemon restart): layout, thumb TTL, gesture, zones, menu swipes, footer, theme, language (`alttab_settings` emit).
- ☑ 3.10 **Full-UI gamepad navigation** (D-pad/A/B/X/OPTIONS across the *entire* Switcher UI: app cards/list, close X, footer bar, all flyout panels, sliders, and side STEAM/OPTIONS buttons) over `SetCatchAllGamepadInput` (Decision 2 & S7 finding).
- ☑ 3.11 Touch haptics via `SteamClient.Input.TriggerSimpleHapticEvent`.
- ☑ 3.12 Audit for dead code & unused deps; update `README.md` (`package.json` kept at `0.3.0-dev` pending final release decision).
- ☑ 3.13 Focused commits per feature (local only on `overlay`).

### Phase 4 — Polish & Comparison
- ☑ 4.1 Dock/undock, 720p/1080p/800p scaling (`computeUiScale` + `resize` listener verified at `854×534 @ dpr=1.5` and `1500×844 @ dpr=1.28`; physical dock swap test still recommended).
- ☐ 4.2 Heavy games (Forza/Pinyon Shift, Wine, Chrome): FPS with overlay closed and open.
- ☑ 4.3 Measure idle/open RAM, CPU, threads, and open latency vs v0.2.5 baseline; record in Section 10.
- ☐ 4.4 Steam restart, suspend/resume, Bluetooth keyboard reconnect, hot-plug.
- ☑ 4.5 Error copy (API unavailable), logs, `README.md` updated (fake-app docs replaced with Overlay architecture & failsafes).
- ☑ 4.6 Update `decky-alt-tab-pr-draft.md` *(updated outside repo at `../decky-alt-tab-pr-draft.md` and pushed to PR #1229)*.
- ☑ 4.7 Bump to `0.3.0`, tag `v0.3.0`, and publish GitHub release (`decky-alt-tab.zip`).
- ☑ 4.8 Merge decision: `overlay` → `main` (fast-forward, `v0.2.5` tag preserved).

---

## 10. Measurements

| Metric | v0.2.5 (baseline) | v0.3.0 (overlay) |
|---|---|---|
| Daemon RSS (idle) | 111 MB | **33.7 MB** post-deploy / **64.9 MB** after 17 min + captures (-42% to -70%) |
| Threads | 17 | 11 post-deploy / 18 warm (no 25 ms Tk wake loop) |
| CPU (idle) | ~1% | **0.2%** (-80%) |
| Open latency (10 apps + thumbs, 2× rAF) | _TBD_ (plus ~200 ms gamescope fade) | **33.1 ms median** (28.6–42.5 ms; no gamescope fade) |
| In-game FPS impact (open) | _TBD_ | _TBD (4.2)_ |

## 11. Environment Notes

- Project docs folder: `docs/` (alongside `performance-optimization-plan.md` and `screenshots/`).
- Frontend build: `. ~/.nvm/nvm.sh && pnpm build` (Node v22.24.0, pnpm 9.15.9).
- Installed plugin path: `/home/deck/homebrew/plugins/decky-alt-tab` (owned by `root`; dev copy requires `sudo`).
- DevTools target: `SharedJSContext` on `127.0.0.1:8080`; Steam X11 window on `DISPLAY=:0` (`steamwebhelper`).
