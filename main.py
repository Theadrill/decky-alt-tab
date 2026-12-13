import json
import os
import subprocess
import sys
import time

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


class _DaemonManager:
    def __init__(self):
        self.proc = None
        self.enabled = False
        self.last_error = ""
        self._last_start = 0.0

    # -- settings persistence (plugin settings dir, per Decky conventions) --
    def _settings_dir(self):
        base = getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None) or os.path.expanduser(
            "~/.config/decky-alt-tab"
        )
        os.makedirs(base, exist_ok=True)
        return base

    def _settings_path(self):
        return os.path.join(self._settings_dir(), "settings.json")

    def _load_pref(self):
        try:
            with open(self._settings_path()) as f:
                return json.load(f).get("enabled", True)
        except Exception:
            return True

    def _save_pref(self, value):
        try:
            with open(self._settings_path(), "w") as f:
                json.dump({"enabled": bool(value)}, f)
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

    # -- lifecycle ------------------------------------------------------------
    def start(self):
        if self._running():
            self.enabled = True
            return
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        daemon = self._daemon_path()
        env = dict(os.environ)
        env["ALTTAB_LOG"] = self._log_path()
        env.setdefault("HOME", "/home/deck")
        xauth = "/home/deck/.Xauthority"
        if os.path.exists(xauth):
            env["XAUTHORITY"] = xauth
        try:
            logf = open(self._log_path(), "a", buffering=1)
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
            self._save_pref(True)
            decky.logger.info("Alt+Tab Switcher daemon started (pid %s)", self.proc.pid)
        except Exception as e:
            self.last_error = str(e)
            decky.logger.warning("Alt+Tab Switcher daemon start failed: %s", e)

    def stop(self, save_pref=True):
        self.enabled = False
        if save_pref:
            self._save_pref(False)
        if self._running():
            try:
                self.proc.terminate()
                self.proc.wait(timeout=6)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        decky.logger.info("Alt+Tab Switcher daemon stopped")

    def status(self):
        # Opportunistic restart if the daemon died while enabled
        # (throttled to one attempt per 10s).
        if self.enabled and not self._running() and time.time() - self._last_start > 10:
            decky.logger.warning("Alt+Tab Switcher daemon not running; restarting")
            self.start()
        running = self._running()
        return {
            "enabled": self.enabled,
            "running": running,
            "pid": self.proc.pid if running else 0,
            "error": self.last_error,
        }


_manager = _DaemonManager()


class Plugin:
    async def _main(self):
        if _manager._load_pref():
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

    async def set_enabled(self, enabled: bool):
        if enabled:
            _manager.start()
        else:
            _manager.stop()
        return _manager.status()
