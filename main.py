import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import decky

# Alt+Tab Switcher — backend daemon manager.
#
# The switcher itself (alttab_daemon.py) needs python-evdev, tkinter and
# PyGObject/GdkPixbuf, which the Decky loader interpreter does not ship.
# The backend therefore manages it as a subprocess of the system python3
# (/usr/bin/python3 on SteamOS), which has all of those. The daemon:
#  - listens to physical keyboards via evdev (read-only, no grabbing);
#  - owns a fullscreen X11 window on the apps display carrying a fake
#    STEAM_GAME appid, so gamescope lists it as focusable;
#  - Alt+Tab prepends that appid to GAMESCOPECTRL_BASELAYER_APPID, which
#    makes gamescope paint our window (the same mechanism the Steam
#    client uses to switch apps in SteamControlled mode);
#  - thumbnails are snapshots via XGetImage; icons come from
#    _NET_WM_ICON, the Steam library cache, the icon theme, or the
#    shortcuts.vdf icon field matched by process exe.
# Stopping the daemon (terminate) runs its cleanup handler, which
# restores the previous BASELAYER order.
#
# Settings (persisted in the plugin settings dir):
#  - enabled:   master toggle for the daemon;
#  - layout:    "thumbs" (thumbnail grid) or "list" (icon+name rows);
#  - thumb_ttl: seconds before re-taking an app's thumbnail (per-app
#               timer; only used in thumbs layout);
#  - gesture:   touchscreen edge gesture that opens the switcher:
#               "bottom" (swipe up from bottom-center edge, Android/
#               iOS-style home gesture), "top" (swipe down from
#               top-center), "corners-swipe", "corners-tap", "off";
#  - zone_px:    height/size in pixels of the edge/corner activation
#               area where the gesture is born (the travel distance
#               inside it is fixed in the daemon). Bigger = easier
#               to trigger;
#  - menu_gestures: left/right-center edge swipes open the Steam
#               (main) menu / Quick Access menu via the SteamUI
#               MenuStore over CDP (see alttab_daemon.cdp_open_menu).
#               Needs read access to the FTS3528 evdev node (see the
#               udev rule in the repo README); without it the daemon
#               logs the failure and the gesture simply stays inert;
#  - footer:    fixed info bar at the bottom of the screen
#               (current date/time + battery/volume/bluetooth widgets);
#  - theme:     color theme for the switcher window only: "steam"
#               follows the Steam/CSS-Loader palette (default), or a
#               built-in preset (midnight/green/purple/amber/contrast);
#  - theme_override: when true and a preset is selected, the preset
#               replaces the sampled external palette entirely; when
#               false, sampled Steam/CSS-Loader colors win over the
#               preset base.
# Changing layout/ttl/gesture restarts the daemon with the new env vars.


class _DaemonManager:
    def __init__(self):
        self.proc = None
        self.enabled = False
        self.layout = "thumbs"
        self.thumb_ttl = 300
        self.gesture = "bottom"
        self.zone_px = 50
        self.zone_w_px = 480
        self.menu_gestures = True
        self.footer = True
        self.theme = "steam"
        self.theme_override = True
        self.lang = "en"
        self.last_error = ""
        self._last_start = 0.0
        self._watchdog_started = False
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "package.json")) as f:
                self.version = str(json.load(f).get("version") or "dev")
        except Exception:
            self.version = "dev"

    # -- settings persistence (plugin settings dir, per Decky conventions) --
    def _settings_dir(self):
        base = getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None) or os.path.expanduser(
            "~/.config/decky-alt-tab"
        )
        os.makedirs(base, exist_ok=True)
        return base

    def _settings_path(self):
        return os.path.join(self._settings_dir(), "settings.json")

    def _load_settings(self):
        s = {"enabled": True, "layout": "thumbs", "thumb_ttl": 300, "gesture": "bottom", "zone_px": 50, "zone_w_px": 480, "menu_gestures": True, "footer": True, "theme": "steam", "theme_override": True, "lang": "en"}
        try:
            with open(self._settings_path()) as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in s:
                    if k in data:
                        s[k] = data[k]
        except Exception:
            pass
        self.enabled = bool(s["enabled"])
        self.layout = s["layout"] if s["layout"] in ("list", "thumbs") else "thumbs"
        try:
            self.thumb_ttl = max(0, int(s["thumb_ttl"]))
        except Exception:
            self.thumb_ttl = 300
        if s["gesture"] in ("off", "bottom", "top", "corners-swipe", "corners-tap"):
            self.gesture = s["gesture"]
        else:
            self.gesture = "bottom"
        try:
            self.zone_px = max(40, min(260, int(s["zone_px"])))
        except Exception:
            self.zone_px = 50
        try:
            self.zone_w_px = max(240, min(1280, int(s.get("zone_w_px", 480))))
        except Exception:
            self.zone_w_px = 480
        self.menu_gestures = bool(s["menu_gestures"])
        self.footer = bool(s["footer"])
        self.theme = s["theme"] if s["theme"] in ("steam", "midnight", "green", "purple", "amber", "contrast") else "steam"
        self.theme_override = bool(s["theme_override"])
        self.lang = "pt" if str(s.get("lang", "en")).lower().startswith("pt") else "en"
        return s

    def _save_settings(self):
        try:
            with open(self._settings_path(), "w") as f:
                json.dump(
                    {
                        "enabled": bool(self.enabled),
                        "layout": self.layout,
                        "thumb_ttl": int(self.thumb_ttl),
                        "gesture": self.gesture,
                        "zone_px": int(self.zone_px),
                        "zone_w_px": int(self.zone_w_px),
                        "menu_gestures": bool(self.menu_gestures),
                        "footer": bool(self.footer),
                        "theme": self.theme,
                        "theme_override": bool(self.theme_override),
                        "lang": self.lang,
                    },
                    f,
                )
        except Exception:
            pass

    # -- daemon location -----------------------------------------------------
    def _daemon_path(self):
        cands = []
        try:
            cands.append(os.path.dirname(os.path.abspath(__file__)))
        except Exception:
            pass
        for attr in ("DECKY_PLUGIN_DIR",):
            v = getattr(decky, attr, None)
            if v:
                cands.append(v)
        cands.append("/home/deck/homebrew/plugins/decky-alt-tab")
        for c in cands:
            p = os.path.join(c, "alttab_daemon.py")
            if os.path.exists(p):
                return p
        return os.path.join(cands[0], "alttab_daemon.py") if cands else "alttab_daemon.py"

    def _log_path(self):
        return os.path.join(self._settings_dir(), "alttab-daemon.log")

    def _running(self):
        return bool(self.proc is not None and self.proc.poll() is None)

    def _touch_ok(self):
        # True when we can read the FTS3528 touchscreen evdev node
        # (udev rule from the README makes it group "deck"). Node
        # numbers vary between boots, so match by sysfs device name.
        import glob as _glob

        for path in _glob.glob("/dev/input/event[0-9]*"):
            try:
                # The sysfs name lives at <eventN>/device/name
                # (= the input device's name). Resolve through
                # /sys/class/input/<node>: /dev/input/<node> is a
                # device node, not a symlink, so realpath() on it
                # returns itself and sibling lookups miss.
                base = os.path.realpath(os.path.join(
                    "/sys/class/input", os.path.basename(path)))
                name = ""
                for cand in (os.path.join(base, "device", "name"),
                             os.path.join(os.path.dirname(base), "name")):
                    try:
                        with open(cand) as f:
                            name = f.read()
                        if name:
                            break
                    except Exception:
                        continue
                if "FTS3528" in name and os.access(path, os.R_OK):
                    return True
            except Exception:
                continue
        return False

    # -- touch installer launcher --------------------------------------------
    def _desktop_dir(self):
        xdg = os.environ.get("XDG_DESKTOP_DIR")
        if xdg:
            return Path(xdg).expanduser()
        return Path.home() / "Desktop"

    def _touch_installer_path(self):
        return self._desktop_dir() / "GestureMode.desktop"

    def create_touch_installer(self):
        """Write ~/Desktop/GestureMode.desktop (a user-level file only).
        Nothing privileged happens here: the launcher opens Konsole in
        Desktop Mode, where its script installs the bundled udev rule
        with sudo. The launcher is kept after success so it can simply
        be re-run if a SteamOS update drops the rule again."""
        script = Path(__file__).resolve().parent / "install_touch_gestures.sh"
        if not script.is_file():
            raise FileNotFoundError(f"installer script missing: {script}")
        desktop = self._desktop_dir()
        desktop.mkdir(parents=True, exist_ok=True)
        if self.lang == "pt":
            name = "Ativar gestos de toque (Alt+Tab)"
            comment = "Reinstala a permissão da tela de toque. Execute de novo se uma atualização quebrar os gestos."
        else:
            name = "Enable Alt+Tab touch gestures"
            comment = "Reinstalls the touchscreen permission. Run again if an update breaks touch gestures."
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={name}\n"
            f"Comment={comment}\n"
            "Exec=/usr/bin/konsole -e /bin/bash "
            f'"{script}" {self.lang}\n'
            "Icon=steamdeck-gaming-return\n"
            "Terminal=false\n"
            "Categories=Utility;\n"
        )
        target = self._touch_installer_path()
        tmp = target.with_suffix(".tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.chmod(0o755)
        tmp.replace(target)
        try:
            script.chmod(0o755)
        except OSError:
            pass
        decky.logger.info("touch installer launcher created: %s", target)

    # -- lifecycle ------------------------------------------------------------
    def _watchdog(self):
        # Respawn the daemon if it died while enabled (e.g. it was
        # spawned at boot before the session display existed).
        # Without this, recovery only happened opportunistically
        # from status() -- i.e. when the user opened the plugin
        # menu -- or via a manual off/on toggle.
        while True:
            time.sleep(5)
            try:
                if self.enabled and not self._running() \
                        and time.time() - self._last_start > 10:
                    decky.logger.warning(
                        "Alt+Tab Switcher watchdog: daemon not running; restarting")
                    self.start()
            except Exception as e:
                decky.logger.warning("Alt+Tab Switcher watchdog error: %s", e)

    def start(self):
        if not self._watchdog_started:
            self._watchdog_started = True
            threading.Thread(target=self._watchdog, daemon=True).start()
        if self._running():
            self.enabled = True
            return
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        daemon = self._daemon_path()
        env = dict(os.environ)
        # Drop PyInstaller's loader paths so system /usr/bin/python3 loads
        # shared OS libraries from /usr/lib instead of private copies in /tmp/_MEI*.
        env.pop("LD_LIBRARY_PATH", None)
        env.pop("LD_PRELOAD", None)
        env["ALTTAB_LOG"] = self._log_path()
        env["ALTTAB_LAYOUT"] = self.layout
        env["ALTTAB_THUMB_TTL"] = str(int(self.thumb_ttl))
        env["ALTTAB_GESTURE"] = self.gesture
        env["ALTTAB_ZONE_PX"] = str(int(self.zone_px))
        env["ALTTAB_ZONE_W_PX"] = str(int(self.zone_w_px))
        env["ALTTAB_MENU_GESTURES"] = "1" if self.menu_gestures else "0"
        env["ALTTAB_FOOTER"] = "1" if self.footer else "0"
        env["ALTTAB_THEME"] = self.theme
        env["ALTTAB_THEME_OVERRIDE"] = "1" if self.theme_override else "0"
        env["ALTTAB_LANG"] = self.lang
        env.setdefault("HOME", "/home/deck")
        xauth = "/home/deck/.Xauthority"
        if os.path.exists(xauth):
            env["XAUTHORITY"] = xauth
        try:
            with open(self._log_path(), "a", buffering=1) as logf:
                self.proc = subprocess.Popen(
                    [py, daemon],
                    stdout=subprocess.DEVNULL,
                    stderr=logf,
                    env=env,
                    cwd=os.path.dirname(daemon) or None,
                    start_new_session=True,
                )
            self.enabled = True
            self.last_error = ""
            self._last_start = time.time()
            self._save_settings()
            decky.logger.info(
                "Alt+Tab Switcher daemon started (pid %s, layout=%s ttl=%s gesture=%s zone=%s zone_w=%s menus=%s footer=%s theme=%s override=%s)",
                self.proc.pid,
                self.layout,
                self.thumb_ttl,
                self.gesture,
                self.zone_px,
                self.zone_w_px,
                self.menu_gestures,
                self.footer,
                self.theme,
                self.theme_override,
            )
        except Exception as e:
            self.last_error = str(e)
            decky.logger.warning("Alt+Tab Switcher daemon start failed: %s", e)

    def stop(self, save_pref=True):
        self.enabled = False
        if save_pref:
            self._save_settings()
        if self._running():
            try:
                self.proc.terminate()
                # Stay well under the loader's 5s stop budget: if it
                # SIGKILLs this backend first, the daemon is orphaned
                # (its Tk main loop may not process SIGTERM promptly).
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        decky.logger.info("Alt+Tab Switcher daemon stopped")

    def restart(self):
        was_enabled = self.enabled
        self.stop(save_pref=False)
        self.enabled = was_enabled
        if was_enabled:
            self.start()

    def status(self):
        # Opportunistic restart if the daemon died while enabled
        # (throttled to one attempt per 10s).
        if self.enabled and not self._running() and time.time() - self._last_start > 10:
            decky.logger.warning("Alt+Tab Switcher daemon not running; restarting")
            self.start()
        running = self._running()
        return {
            "version": self.version,
            "enabled": self.enabled,
            "running": running,
            "pid": self.proc.pid if running else 0,
            "layout": self.layout,
            "thumb_ttl": int(self.thumb_ttl),
            "gesture": self.gesture,
            "zone_px": int(self.zone_px),
            "zone_w_px": int(self.zone_w_px),
            "menu_gestures": bool(self.menu_gestures),
            "footer": bool(self.footer),
            "theme": self.theme,
            "theme_override": bool(self.theme_override),
            "lang": self.lang,
            "touch_ok": self._touch_ok(),
            "touch_installer": self._touch_installer_path().is_file(),
            "error": self.last_error,
        }


_manager = _DaemonManager()


class Plugin:
    async def _main(self):
        _manager._load_settings()
        if _manager.enabled:
            _manager.start()
        decky.logger.info("Alt+Tab Switcher backend ready.")

    async def _unload(self):
        # Do not persist "disabled" here: loader restarts (updates,
        # reboots) must not flip the user's saved preference off.
        _manager.stop(save_pref=False)

    async def _uninstall(self):
        _manager.stop(save_pref=False)

    async def get_status(self):
        return _manager.status()

    async def create_touch_installer(self):
        try:
            _manager.create_touch_installer()
        except Exception as e:
            decky.logger.warning("touch installer creation failed: %s", e)
            _manager.last_error = f"touch installer: {e}"
        return _manager.status()

    async def set_enabled(self, enabled: bool):
        if enabled:
            _manager.start()
        else:
            _manager.stop()
        return _manager.status()

    async def set_settings(self, layout: str, thumb_ttl: int, gesture: str = "bottom", zone_px: int = 50, menu_gestures: bool = True, lang: str = "en", footer: bool = True, theme: str = "steam", theme_override: bool = True, zone_w_px: int = 480):
        if layout in ("list", "thumbs"):
            _manager.layout = layout
        try:
            _manager.thumb_ttl = max(0, int(thumb_ttl))
        except Exception:
            pass
        if gesture in ("off", "bottom", "top", "corners-swipe", "corners-tap"):
            _manager.gesture = gesture
        try:
            _manager.zone_px = max(40, min(260, int(zone_px)))
        except Exception:
            pass
        try:
            _manager.zone_w_px = max(240, min(1280, int(zone_w_px)))
        except Exception:
            pass
        _manager.menu_gestures = bool(menu_gestures)
        _manager.footer = bool(footer)
        if theme in ("steam", "midnight", "green", "purple", "amber", "contrast"):
            _manager.theme = theme
        _manager.theme_override = bool(theme_override)
        _manager.lang = "pt" if str(lang).lower().startswith("pt") else "en"
        _manager._save_settings()
        if _manager.enabled:
            _manager.restart()
        return _manager.status()
