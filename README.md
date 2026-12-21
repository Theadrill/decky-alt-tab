# Alt+Tab Switcher for Decky Loader

A Windows-style Alt+Tab window switcher for SteamOS **Game Mode**, with
live window thumbnails, fixed (non-MRU) list order, and touch/mouse
support. Hold **Alt**, press **Tab** to cycle, release **Alt** to switch.
Tapping **Super** opens the same switcher in sticky mode (Enter confirms,
Esc cancels); holding the mouse wheel (middle button) for about half a
second does the same. A physical keyboard is required for Alt+Tab.

## Screenshots

![Alt+Tab switcher, thumbnails layout](docs/screenshots/switcher-thumbs.png)

![Alt+Tab switcher, list layout](docs/screenshots/switcher-list.png)

## How it works

Game Mode has no global window-switching API, so the switcher is built
from the same mechanisms the Steam client itself uses:

- The daemon owns a fullscreen X11 window on the apps display carrying a
  fake `STEAM_GAME` appid (777001), which makes gamescope list it among
  the focusable apps (`GAMESCOPE_FOCUSABLE_APPS` on the Steam display).
- Normally the appid is absent from `GAMESCOPECTRL_BASELAYER_APPID`, so
  the window is mapped but never painted. Alt+Tab prepends it, and
  gamescope (SteamControlled strategy) paints our window instead of the
  current app. Committing writes the chosen appid first — exactly how
  the Steam client switches apps from its home menu. The window is
  sized to the actual output resolution (the internal 1280×800 panel
  or a docked display at 720p/1080p) and follows dock/undock resizes,
  so the info bar stays on-screen at any resolution.
- Colors follow the Steam client's CSS custom properties (accent
  ramp, greyneutral surfaces, text ramp) sampled over CDP, so
  Decky/CSS-Loader themes recolor the switcher too. Glass-style
  themes that only define their own variables (e.g. `--glassui-*`)
  are followed as well, with their translucent colors composited to
  solids (Tk has no backdrop blur or per-pixel alpha). Without theme
  variables it falls back to a built-in palette. Variables are
  sampled fresh each time the switcher opens (with a short timeout
  and last-good fallback), so theme changes apply on the next open.
  Built-in switcher-only themes (Midnight/Green/Purple/Amber/High
  contrast) can be selected in the plugin menu; with "overwrite"
  on they replace the external colors entirely, with it off the
  sampled external colors win over the preset base.
- Key events are read from `/dev/input` event nodes in listen-only mode
  (no grabbing, no virtual devices). The same applies to the optional
  touch gesture: the daemon watches the FTS3528 multitouch node
  read-only and opens the switcher on an Android/iOS-style edge swipe
  (by default, swipe up from the bottom-center edge; selectable in the
  menu). Holding the mouse wheel (middle button) down for ~0.45 s also
  opens the sticky switcher, like a Super tap; that watch is listen-only
  too, so a short middle click still reaches the app underneath. It can
  also open the Steam menus themselves — swipe from the
  middle of the left edge for the main (Steam) menu, down from the
  top-center edge for the Steam home screen, from the middle
  of the right edge for Quick Access — by calling the SteamUI
  `MenuStore` (`OpenMainMenu` / `OpenQuickAccessMenu`) over the local
  CDP endpoint, the same internal API the physical buttons use (no
  virtual gamepad). While the switcher is open, **STEAM** (left) and
  **OPTIONS** (right) buttons anchored at the vertically centred screen
  sides offer the same destinations without a gesture: tapping one
  hides the switcher and opens the corresponding Steam menu. Touch
  gestures and the middle-button hold need one-time udev rules so the
  `deck` user can read the touchscreen and mouse nodes — both default
  to root:input 0660 and logind does not grant `uaccess` ACLs for them
  in the gamescope session. The easiest way is from Game Mode itself: when the
  rule is missing, the plugin settings show a **Create installer** button.
  It creates `GestureMode.desktop` on your Desktop — switch to Desktop
  Mode, run that file, follow the Konsole instructions (it asks for your
  sudo password), then return to Game Mode. Keep the file: if a SteamOS
  update breaks touch gestures later, just run it again. Manual
  alternative (Desktop Mode terminal):

  ```sh
  sudo cp 99-alttab-touch.rules 99-alttab-mouse.rules /etc/udev/rules.d/
  sudo udevadm control --reload-rules
  sudo udevadm trigger --subsystem-match=input --action=change
  ```

  The rules make the nodes group `deck` (0660). Without them, the
  gestures simply stay inert (keyboard switching is unaffected); the
  plugin menu reports "touch gesture unavailable" in that case.
  Reinstall the rule after a SteamOS update if the node loses group
  `deck` (`ls -l /dev/input/event*` should show `root deck` for the
  FTS3528 node). Thumbnails are `XGetImage`
  snapshots taken when the switcher opens; icons come from
  `_NET_WM_ICON`, the Steam library cache, the freedesktop icon theme
  (by `WM_CLASS`), or the shortcut's `shortcuts.vdf` icon matched by
  process exe. Transparent icon borders are trimmed so artwork fills a
  uniform box.

The Decky backend (`main.py`) manages `alttab_daemon.py` as a subprocess
of the system python3 (which ships evdev/tkinter/PyGObject). Disabling
the plugin terminates the daemon, whose cleanup handler restores the
previous baselayer order.

A fixed info bar sits at the very bottom of the screen (full width,
below the centered switcher panel): the current
date/time on the left and the battery level (read from
`/sys/class/power_supply/BAT*`) on the right, both following the same
theme palette. Tapping the date/time opens a calendar flyout above
it (Windows 11 scheme: today's full-date header with a collapse
chevron, month/year row with prev/next triangles, Sunday-first
6×7 grid with today filled in the accent color; tapping a day
selects it). The bar is touch-sized: 64px-tall widget targets
with 10px spacing and 28px edge margins (Material Design's 48dp
minimum target / Apple HIG's 44pt, exceeded). It can be turned off
in the plugin menu ("Info bar").
While a session stays open, the bar refreshes when the minute
changes.

## Limitations

- Game Mode only; a physical keyboard is required for Alt+Tab.
- Thumbnails are snapshots, not live video. Each app's snapshot is
  cached for 5 minutes (per-app timer, `ALTTAB_THUMB_TTL` seconds) and
  re-captured after expiry. Games that present via direct scanout
  (common with Vulkan/Proton titles) have no CPU-readable window
  buffer, so their snapshot reads back black and the icon is shown
  instead — except for the app focused when the switcher opens,
  whose preview is grabbed from gamescope's composited frame
  (`gamescopectl screenshot`) and cached the same way.
- Switching rides on gamescope's fade transitions (~200 ms each way).
- Touch gestures are listen-only, so the start of a gesture (touch
  down plus the first ~20 px of travel) still reaches the running app
  until the overlay opens; apps with their own edge-swipe actions
  (e.g. a browser's swipe history navigation) may also react — disable
  those in the app if unwanted. The middle-button hold is likewise
  listen-only: a short middle click reaches the app as usual,
  including middle-click paste of the primary selection in a focused
  text field (Linux/X11 convention; Chrome has no switch to turn it
  off).
- The Steam-menu edge gestures call the SteamUI `MenuStore` over the
  client's local CDP endpoint (an internal API). If Valve changes it
  in a Steam update, those gestures may stop working; Alt+Tab and the
  switcher gestures are unaffected.
- The master volume slider sends live during the drag when the
  Steam volume OSD is suppressed (the plugin suppresses it while the
  switcher is open); if suppression is unavailable on the running
  Steam build, it falls back to applying the level only on release
  (finger/button release). With a mouse, the wheel over the master
  strip or an app row adjusts that slider by 1 point per notch
  (the −/+ buttons step by 5), while the wheel elsewhere in the
  panel keeps scrolling the app list. The fallback exists because a live send
  makes Steam front its native volume OSD over the switcher
  mid-drag — gamescope has no layer above the focused app for
  third-party windows, so the OSD covers the slider and steals
  focus, making the drag impossible to manipulate. When falling
  back, during the drag the percentage updates visually but the
  loudness only changes on release, after which Steam's OSD may
  flash briefly before focus returns to the switcher (the session
  and panel stay alive underneath). The master strip and every
  app/stream row have −/+ step buttons: a tap steps once and
  holding repeats; steps send live when suppression is active
  (single send on release otherwise). Arrow keys still step live
  in discrete increments, and the per-app sliders still apply live
  (they don't trigger Steam's device-volume OSD).

## Roadmap

- Info-bar widgets: date/time (tapping it opens a calendar
  flyout) and battery are implemented, and volume is live —
  tapping its icon opens a touch slider above
  the bar (drag to set the default sink via PipeWire/`wpctl`, tap
  the speaker to mute; arrow keys adjust while it is open), and
  the icon reflects mute/level. Above the master slider, the
  panel lists per-app volumes (Steam Audio per-stream API,
  grouped by app; the expand arrow opens that app's individual
  streams with a back/X header; the list refreshes itself every
  2 seconds while open). Bluetooth lists paired devices
  with connected ones marked; tapping a device connects it (or
  disconnects it when already connected) via `bluetoothctl`,
  and a button at the bottom of the panel opens Steam's own
  Bluetooth settings page for pairing new devices.
  The switcher panel and the Bluetooth list are capped in height
  (close to their typical sizes) and scroll with the mouse wheel
  or a touch drag when they overflow; the mouse cursor appears
  while the mouse moves and hides again on touch. Wi-Fi is
  live too: the icon reflects the radio state, tapping it lists
  saved networks (connected one marked; tap to
  connect/disconnect via Steam's network API — the daemon's
  service context is denied by Polkit for `nmcli`), with a
  header power toggle for the radio (Bluetooth's header has
  one too), and a button opens Steam's Internet settings
  page to find/join new networks.
- The touch edge gesture (bottom/top edge swipe, corner swipe/tap,
  selectable in the menu) is implemented; see "How it works" for
  the one-time udev rule it needs.

## Credits

- Built on the official
  [decky-plugin-template](https://github.com/SteamDeckHomebrew/decky-plugin-template)
  and [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)
  by SteamDeckHomebrew.
- The baselayer focus mechanism (`GAMESCOPECTRL_BASELAYER_APPID`,
  `GAMESCOPE_FOCUSABLE_*`) was reverse-engineered from the open-source
  [gamescope](https://github.com/ValveSoftware/gamescope) compositor.

## License

BSD-3-Clause. See [LICENSE](LICENSE).
