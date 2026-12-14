# Alt+Tab Switcher for Decky Loader

A Windows-style Alt+Tab window switcher for SteamOS **Game Mode**, with
live window thumbnails, fixed (non-MRU) list order, and touch/mouse
support. Hold **Alt**, press **Tab** to cycle, release **Alt** to switch.
Tapping **Super** opens the same switcher in sticky mode (Enter confirms,
Esc cancels). A physical keyboard is required.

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
  the Steam client switches apps from its home menu.
- Key events are read from `/dev/input` event nodes in listen-only mode
  (no grabbing, no virtual devices). Thumbnails are `XGetImage`
  snapshots taken when the switcher opens; icons come from
  `_NET_WM_ICON`, the Steam library cache, the freedesktop icon theme
  (by `WM_CLASS`), or the shortcut's `shortcuts.vdf` icon matched by
  process exe. Transparent icon borders are trimmed so artwork fills a
  uniform box.

The Decky backend (`main.py`) manages `alttab_daemon.py` as a subprocess
of the system python3 (which ships evdev/tkinter/PyGObject). Disabling
the plugin terminates the daemon, whose cleanup handler restores the
previous baselayer order.

## Limitations

- Game Mode only; a physical keyboard is required for Alt+Tab.
- The switcher's fake app (777001) also appears in the Steam home menu's
  running-apps list while the plugin is enabled.
- Thumbnails are snapshots, not live video. Each app's snapshot is
  cached for 5 minutes (per-app timer, `ALTTAB_THUMB_TTL` seconds) and
  re-captured after expiry. Some fullscreen games may not be capturable
  and fall back to their icon.
- Switching rides on gamescope's fade transitions (~200 ms each way).

## Roadmap

- Touch gesture to summon the switcher without the keyboard (decided
  2026-12-13): Android/iOS-style edge swipe — by default, swipe up from
  the bottom-center edge; selectable in the plugin menu (top-center
  swipe down, corner swipes, or corner tap). Detection reads the
  FTS3528 touchscreen evdev node in listen-only mode (no grabbing),
  which needs a one-time udev `uaccess` rule
  (`/etc/udev/rules.d/99-alttab-touch.rules`) so logind grants the
  active user read access; pending verification that the ACL is
  granted automatically after a reboot.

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
