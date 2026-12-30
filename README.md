# Alt+Tab Switcher for Decky Loader

A Windows-style Alt+Tab window switcher for SteamOS **Game Mode**, rendered natively in Steam's **Overlay composition mode** with real backdrop blur, live window thumbnails, touch/mouse/gamepad navigation, and a quick-access footer bar.

Hold **Alt**, press **Tab** to cycle, release **Alt** to switch. Tap **Super**, swipe from the screen edge, or hold the mouse wheel (middle button) for ~0.45 s to open the switcher in sticky mode (**Enter** / **A** confirms, **Esc** / **B** cancels). A physical keyboard is required for Alt+Tab.

## Screenshots

![Alt+Tab switcher, thumbnails layout](docs/screenshots/switcher-thumbs.png)

![Alt+Tab switcher, list layout](docs/screenshots/switcher-list.png)

## How it works

Starting in **v0.3.0**, the switcher no longer spawns a separate fake-app Tkinter window (`STEAM_GAME=777001`). Instead, the architecture splits cleanly into three lightweight layers:

- **React Overlay frontend (`src/`)**: mounts on open inside Steam's `BrowserWindow` using `CompositionStateStore.AddMinimumCompositionStateRequest(2, ...)` (`UIComposition.Overlay = 2`) with real CSS `backdrop-filter: blur(12px)`, proportional viewport/DPR scaling (`1280×800` handheld @ `dpr=1.5`, docked `720p`/`1080p`), and live resize support. Zero idle React/DOM footprint when closed.
- **Gamepad input isolation**: while open, `FocusNavController.SetCatchAllGamepadInput` prevents D-pad/stick/B input from leaking into Steam's hidden UI. You can navigate the entire UI (app cards/list, two-tap close button, `STEAM`/`OPTIONS` side buttons, footer bar, and all flyout panels/sliders) with the controller. Physical `STEAM` and `...` buttons close the overlay and pass through natively.
- **Headless Python daemon (`daemon/`)**: spawned by `main.py` over stdin/stdout JSON-lines (no sockets, no Tk, no focus-steal fighting). Handles read-only `evdev` keyboard/mouse/touch input, Gamescope X11 per-window discovery (multiple windows within the same AppID appear as separate Windows-style cards), per-window MRU tracking, `GAMESCOPECTRL_BASELAYER_APPID` + `GAMESCOPECTRL_BASELAYER_WINDOW` switching, PNG icon resolution, per-window JPEG q80 thumbnail caching, and async `bluetoothctl` / PipeWire mute helpers (`daemon/system_io.py`).
- **Native Steam APIs inside Decky**:
  - **Audio**: `SteamClient.System.Audio` push events for master and per-app volumes (`wpctl`/`pactl` used only for mute flag and stream metadata).
  - **Wi-Fi**: `SystemNetworkStore` and `SteamClient.System.Network` (toggle radio, connect/disconnect saved networks, open Steam Internet settings).
  - **Battery**: `SystemPowerStore` and `SteamClient.System.RegisterForBatteryStateChanges`.
  - **Menus, close & haptics**: `MenuStore` (`STEAM`/`OPTIONS`), `SteamUIStore.m_WindowStore.SetFocusedAppWindowID`, `SteamClient.System.UI.CloseGameWindow` (closes only the selected window when multiple windows of the same app are open), `SteamClient.Apps.TerminateApp` (only/last window), and `SteamClient.Input.TriggerSimpleHapticEvent`.
- **Live settings & themes**: changing layout, thumbnail TTL, gestures, footer, theme, or language updates immediately without restarting the daemon. Built-in themes (`Midnight`, `Green`, `Purple`, `Amber`, `High contrast`) and `Steam` (inheriting CSS Loader variables, including glass tokens) are supported.

### Touch & middle-button gestures

Touch edge swipes (default: swipe up from the bottom-center edge; Steam menu swipes from left/top/right) and holding the mouse middle button read `/dev/input/event*` in listen-only mode (no grabbing). They require one-time udev rules so user `deck` can read the nodes:

- From Game Mode, open plugin settings and tap **Create installer** to create `GestureMode.desktop` on your Desktop. Run it in Desktop Mode (it asks for your sudo password) and return to Game Mode. Keep the file to re-run after SteamOS updates if needed.
- Manual alternative (Desktop Mode terminal):

  ```sh
  sudo cp 99-alttab-touch.rules 99-alttab-mouse.rules /etc/udev/rules.d/
  sudo udevadm control --reload-rules
  sudo udevadm trigger --subsystem-match=input --action=change
  ```

## Footer & Flyout Panels

A touch-sized `64px` info bar (scaled proportionally with the display) sits at the bottom of the overlay and can be toggled in settings:

- **Date/time (left)**: opens a collapsible calendar flyout (Sunday-first 6×7 grid, month navigation, today highlighted).
- **Volume**: master slider with `−`/`+` hold-repeat buttons and mute, plus scrollable per-app volume sliders (multi-stream apps expand into a detail popup). Mouse wheel steps sliders by 1%.
- **Bluetooth**: power toggle, paired/connected devices via `bluetoothctl`, and shortcut to Steam's Bluetooth settings to pair new devices.
- **Wi-Fi**: radio toggle, saved networks via Steam's network API, and shortcut to Steam's Internet settings.
- **Battery (right)**: live percentage, charging bolt, or plugged-in checkmark.

## Limitations

- Game Mode only; a physical keyboard is required for Alt+Tab.
- **No legacy Tkinter fallback**: if Valve changes `CompositionStateStore` in a future Steam update and the Overlay API becomes unavailable, the plugin disables the switcher and displays a notice in settings (v0.2.5 remains tagged in git history).
- Thumbnails are cached snapshots (default 300 s TTL per app), not live video. Games presenting via direct scanout (common in Vulkan/Proton) can return a black buffer, in which case the app icon is shown (except for the focused app captured from gamescope's composited frame when supported).
- Listen-only input means the start of a touch edge swipe (~20 px) or a short middle-click still reaches the underlying app.
- Bluetooth still relies on `bluetoothctl` because Steam does not expose a `SteamClient.System.Bluetooth` API.

## Safety Failsafes

1. Every `AddMinimumCompositionStateRequest(2, key)` is paired with an idempotent `RemoveMinimumCompositionStateRequest` registered on `window.__alttabOverlayCleanup`.
2. Every `FocusNavController.SetCatchAllGamepadInput` handle is unregistered in the same cleanup path.
3. Plugin `onDismount` always executes cleanup.
4. A 120 s max-session failsafe timer auto-closes stuck overlays.
5. Pressing `Esc` triggers a daemon-side 1 s guard that emits `force_close` (and backend last-resort CDP cleanup) if the frontend does not confirm close.

## Credits

- Built on [decky-plugin-template](https://github.com/SteamDeckHomebrew/decky-plugin-template) and [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) by SteamDeckHomebrew.
- Gamescope baselayer switching (`GAMESCOPECTRL_BASELAYER_APPID`, `GAMESCOPE_FOCUSABLE_*`) derived from [gamescope](https://github.com/ValveSoftware/gamescope).

## License

BSD-3-Clause. See [LICENSE](LICENSE).
