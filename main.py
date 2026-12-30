"""Alt+Tab Switcher — Decky backend bridge for headless overlay daemon.

Spawns `/usr/bin/python3 -u -m daemon` (which has python-evdev and PyGObject)
and bridges line-delimited JSON events/commands between the daemon and the
React Overlay frontend via `decky.emit` / `callable`.
"""
import asyncio
import base64
import glob
import http.client
import json
import os
import socket
import struct
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import decky

_PLUGIN_DIR = str(Path(__file__).resolve().parent)
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

from daemon import system_io

VALID_LAYOUTS = ("list", "thumbs")
VALID_GESTURES = ("off", "bottom", "top", "corners-swipe", "corners-tap")
VALID_THEMES = ("steam", "midnight", "green", "purple", "amber", "contrast")

DEFAULT_SETTINGS = {
    "enabled": True,
    "layout": "thumbs",
    "thumb_ttl": 300,
    "gesture": "bottom",
    "zone_px": 50,
    "zone_w_px": 480,
    "menu_gestures": True,
    "footer": True,
    "theme": "steam",
    "theme_override": True,
    "lang": "en",
}


def _cdp_force_cleanup(timeout=2.0):
    """Last-resort Failsafe #5/#6: invoke window.__alttabOverlayCleanup() via Steam CDP."""
    sock = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 8080, timeout=timeout)
        conn.request("GET", "/json/list")
        targets = json.loads(conn.getresponse().read().decode("utf-8", "ignore"))
        conn.close()
        target = next((t for t in targets if "SharedJSContext" in (t.get("title") or "") and t.get("webSocketDebuggerUrl")), None)
        if not target:
            return
        u = urllib.parse.urlparse(target["webSocketDebuggerUrl"])
        path = u.path + (("?" + u.query) if u.query else "")
        sock = socket.create_connection((u.hostname or "127.0.0.1", u.port or 8080), timeout=timeout)
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {u.hostname or '127.0.0.1'}:{u.port or 8080}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                return
            buf += chunk

        expr = "(()=>{try{if(typeof window.__alttabOverlayCleanup==='function'){window.__alttabOverlayCleanup();return 'cleaned';}}catch(e){}return 'noop';})()"
        payload = json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True}}).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        ln = len(payload)
        if ln < 126:
            header.append(0x80 | ln)
        elif ln < 65536:
            header.extend([0x80 | 126, (ln >> 8) & 0xFF, ln & 0xFF])
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", ln))
        header.extend(mask)
        sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        sock.recv(4096)
    except Exception as e:
        decky.logger.debug("CDP force cleanup skipped/failed: %s", e)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


class DaemonBridge:
    """Owns plugin settings, headless daemon process lifecycle, and stdio JSON-lines IPC."""

    def __init__(self):
        self.proc = None
        self._reader_task = None
        self._stderr_task = None
        self._watchdog_task = None
        self._write_lock = asyncio.Lock()
        self._overlay_open = False
        self._stopping = False
        self._last_start = 0.0
        self.last_error = ""
        self.settings = dict(DEFAULT_SETTINGS)

        try:
            pkg = Path(__file__).resolve().parent / "package.json"
            self.version = str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "dev")
        except Exception:
            self.version = "dev"

    # -- paths & persistence -------------------------------------------------
    def _settings_dir(self):
        base = getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None) or os.path.expanduser("~/.config/decky-alt-tab")
        os.makedirs(base, exist_ok=True)
        return base

    def _runtime_dir(self):
        base = getattr(decky, "DECKY_PLUGIN_RUNTIME_DIR", None) or self._settings_dir()
        os.makedirs(base, exist_ok=True)
        return base

    def _plugin_dir(self):
        return str(Path(__file__).resolve().parent)

    def _settings_path(self):
        return os.path.join(self._settings_dir(), "settings.json")

    def _log_path(self):
        return os.path.join(self._settings_dir(), "alttab-daemon.log")

    def _normalize_settings(self, raw):
        s = dict(self.settings)
        if isinstance(raw, dict):
            if "enabled" in raw:
                s["enabled"] = bool(raw["enabled"])
            if raw.get("layout") in VALID_LAYOUTS:
                s["layout"] = raw["layout"]
            if "thumb_ttl" in raw:
                try:
                    s["thumb_ttl"] = max(0, int(raw["thumb_ttl"]))
                except (TypeError, ValueError):
                    pass
            if raw.get("gesture") in VALID_GESTURES:
                s["gesture"] = raw["gesture"]
            if "zone_px" in raw:
                try:
                    s["zone_px"] = max(40, min(260, int(raw["zone_px"])))
                except (TypeError, ValueError):
                    pass
            if "zone_w_px" in raw:
                try:
                    s["zone_w_px"] = max(240, min(1280, int(raw["zone_w_px"])))
                except (TypeError, ValueError):
                    pass
            if "menu_gestures" in raw:
                s["menu_gestures"] = bool(raw["menu_gestures"])
            if "footer" in raw:
                s["footer"] = bool(raw["footer"])
            if raw.get("theme") in VALID_THEMES:
                s["theme"] = raw["theme"]
            if "theme_override" in raw:
                s["theme_override"] = bool(raw["theme_override"])
            if "lang" in raw:
                s["lang"] = "pt" if str(raw["lang"]).lower().startswith("pt") else "en"
        return s

    def load_settings(self):
        try:
            data = json.loads(Path(self._settings_path()).read_text(encoding="utf-8"))
            self.settings = self._normalize_settings(data)
        except Exception:
            self.settings = dict(DEFAULT_SETTINGS)

    def save_settings(self):
        try:
            tmp = Path(self._settings_path() + ".tmp")
            tmp.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            tmp.replace(self._settings_path())
        except OSError as e:
            decky.logger.warning("failed saving settings: %s", e)

    # -- touchscreen rule check & installer ----------------------------------
    @staticmethod
    def _touch_ok():
        for path in glob.glob("/dev/input/event[0-9]*"):
            try:
                base = os.path.realpath(os.path.join("/sys/class/input", os.path.basename(path)))
                name = ""
                for cand in (os.path.join(base, "device", "name"), os.path.join(os.path.dirname(base), "name")):
                    try:
                        with open(cand, encoding="utf-8") as f:
                            name = f.read()
                        if name:
                            break
                    except OSError:
                        continue
                if "FTS3528" in name and os.access(path, os.R_OK):
                    return True
            except OSError:
                continue
        return False

    @staticmethod
    def _desktop_dir():
        xdg = os.environ.get("XDG_DESKTOP_DIR")
        return Path(xdg).expanduser() if xdg else (Path.home() / "Desktop")

    def _touch_installer_path(self):
        return self._desktop_dir() / "GestureMode.desktop"

    def create_touch_installer(self):
        script = Path(__file__).resolve().parent / "install_touch_gestures.sh"
        if not script.is_file():
            raise FileNotFoundError(f"installer script missing: {script}")
        desktop = self._desktop_dir()
        desktop.mkdir(parents=True, exist_ok=True)
        lang = self.settings["lang"]
        if lang == "pt":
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
            f'Exec=/usr/bin/konsole -e /bin/bash "{script}" {lang}\n'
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
        decky.logger.info("touch installer created: %s", target)

    # -- daemon lifecycle & IPC ----------------------------------------------
    def _running(self):
        return self.proc is not None and self.proc.returncode is None

    async def start(self):
        self._stopping = False
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(self._watchdog())
        if self._running():
            self.settings["enabled"] = True
            return
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else "python3"
        plugin_dir = self._plugin_dir()
        env = dict(os.environ)
        env.pop("LD_LIBRARY_PATH", None)
        env.pop("LD_PRELOAD", None)
        env["PYTHONPATH"] = plugin_dir
        env["ALTTAB_LOG"] = self._log_path()
        env["ALTTAB_CACHE_DIR"] = os.path.join(self._runtime_dir(), "cache")
        env.setdefault("HOME", "/home/deck")
        xauth = "/home/deck/.Xauthority"
        if os.path.exists(xauth):
            env["XAUTHORITY"] = xauth
        try:
            self.proc = await asyncio.create_subprocess_exec(
                py, "-u", "-m", "daemon",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=plugin_dir,
                start_new_session=True,
                limit=4 * 1024 * 1024,
            )
            self._last_start = time.time()
            self.last_error = ""
            self.settings["enabled"] = True
            self.save_settings()
            self._reader_task = asyncio.create_task(self._read_stdout())
            self._stderr_task = asyncio.create_task(self._read_stderr())
            await self.send_settings()
            decky.logger.info("Alt+Tab Switcher headless daemon started (pid %s)", self.proc.pid)
        except Exception as e:
            self.last_error = str(e)
            decky.logger.error("Alt+Tab Switcher daemon start failed: %s", e)

    async def stop(self, save_pref=True):
        self._stopping = True
        if save_pref:
            self.settings["enabled"] = False
            self.save_settings()
        if self._overlay_open:
            self._overlay_open = False
            threading.Thread(target=_cdp_force_cleanup, daemon=True).start()
        proc = self.proc
        self.proc = None
        if proc is not None and proc.returncode is None:
            try:
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.close()
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=3)
            except Exception:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
        for task in (self._reader_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._reader_task = None
        self._stderr_task = None
        decky.logger.info("Alt+Tab Switcher headless daemon stopped")

    async def shutdown(self):
        if self._watchdog_task is not None and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except (asyncio.CancelledError, Exception):
                pass
        await self.stop(save_pref=False)

    async def _watchdog(self):
        while True:
            await asyncio.sleep(5)
            if self._stopping:
                continue
            if self.settings["enabled"] and not self._running() and (time.time() - self._last_start) > 10:
                decky.logger.warning("Alt+Tab Switcher daemon exited; restarting")
                await self.start()

    async def send_cmd(self, cmd):
        if not self._running() or self.proc.stdin is None:
            return False
        raw = (json.dumps(cmd, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            async with self._write_lock:
                self.proc.stdin.write(raw)
                await self.proc.stdin.drain()
            return True
        except Exception as e:
            decky.logger.warning("failed sending cmd %s: %s", cmd.get("cmd"), e)
            return False

    async def send_settings(self):
        s = self.settings
        await self.send_cmd({
            "cmd": "set_settings",
            "layout": s["layout"],
            "thumb_ttl": s["thumb_ttl"],
            "gesture": s["gesture"],
            "zone_px": s["zone_px"],
            "zone_w_px": s["zone_w_px"],
            "menu_gestures": s["menu_gestures"],
        })

    async def _read_stdout(self):
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            async for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    decky.logger.warning("invalid daemon stdout: %s", line[:180])
                    continue
                if not isinstance(event, dict):
                    continue
                etype = event.get("type")
                if etype == "open":
                    self._overlay_open = True
                elif etype == "close":
                    self._overlay_open = False
                elif etype == "force_close":
                    self._overlay_open = False
                    threading.Thread(target=_cdp_force_cleanup, daemon=True).start()
                try:
                    await decky.emit("alttab_event", event)
                except Exception as e:
                    decky.logger.debug("emit failed for %s: %s", etype, e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            decky.logger.warning("daemon stdout reader ended: %s", e)

    async def _read_stderr(self):
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        try:
            async for raw in proc.stderr:
                decky.logger.info("daemon: %s", raw.decode("utf-8", errors="replace").rstrip())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def status(self):
        s = self.settings
        return {
            "version": self.version,
            "enabled": bool(s["enabled"]),
            "running": self._running(),
            "pid": self.proc.pid if self._running() else 0,
            "layout": s["layout"],
            "thumb_ttl": int(s["thumb_ttl"]),
            "gesture": s["gesture"],
            "zone_px": int(s["zone_px"]),
            "zone_w_px": int(s["zone_w_px"]),
            "menu_gestures": bool(s["menu_gestures"]),
            "footer": bool(s["footer"]),
            "theme": s["theme"],
            "theme_override": bool(s["theme_override"]),
            "lang": s["lang"],
            "touch_ok": self._touch_ok(),
            "touch_installer": self._touch_installer_path().is_file(),
            "error": self.last_error,
        }


_bridge = DaemonBridge()


class Plugin:
    async def _main(self):
        _bridge.load_settings()
        if _bridge.settings["enabled"]:
            await _bridge.start()
        decky.logger.info("Alt+Tab Switcher backend ready (v%s).", _bridge.version)

    async def _unload(self):
        await _bridge.shutdown()

    async def _uninstall(self):
        await _bridge.shutdown()

    async def get_status(self):
        return _bridge.status()

    async def get_settings(self):
        return dict(_bridge.settings)

    async def audio_get_meta(self):
        return await system_io.read_audio_meta()

    async def audio_set_mute(self, muted: bool):
        ok = await system_io.set_master_mute(bool(muted))
        return {"ok": ok}

    async def bt_get_state(self):
        return await system_io.read_bluetooth()

    async def bt_toggle_device(self, addr: str, connected: bool):
        return await system_io.bt_toggle_device(str(addr), bool(connected))

    async def bt_set_power(self, on: bool):
        return await system_io.bt_set_power(bool(on))

    async def create_touch_installer(self):
        try:
            _bridge.create_touch_installer()
        except Exception as e:
            decky.logger.warning("touch installer creation failed: %s", e)
            _bridge.last_error = f"touch installer: {e}"
        return _bridge.status()

    async def set_enabled(self, enabled: bool):
        if enabled:
            await _bridge.start()
        else:
            await _bridge.stop(save_pref=True)
        return _bridge.status()

    async def set_settings(
        self,
        layout: str,
        thumb_ttl: int,
        gesture: str = "bottom",
        zone_px: int = 50,
        menu_gestures: bool = True,
        lang: str = "en",
        footer: bool = True,
        theme: str = "steam",
        theme_override: bool = True,
        zone_w_px: int = 480,
    ):
        _bridge.settings = _bridge._normalize_settings({
            "layout": layout,
            "thumb_ttl": thumb_ttl,
            "gesture": gesture,
            "zone_px": zone_px,
            "zone_w_px": zone_w_px,
            "menu_gestures": menu_gestures,
            "lang": lang,
            "footer": footer,
            "theme": theme,
            "theme_override": theme_override,
        })
        _bridge.save_settings()
        await _bridge.send_settings()
        try:
            await decky.emit("alttab_settings", dict(_bridge.settings))
        except Exception as e:
            decky.logger.debug("settings emit failed: %s", e)
        return _bridge.status()

    async def overlay_commit(self, appid: str = ""):
        await _bridge.send_cmd({"cmd": "commit", "appid": appid})
        _bridge._overlay_open = False
        return {"ok": True}

    async def overlay_cancel(self):
        await _bridge.send_cmd({"cmd": "cancel"})
        _bridge._overlay_open = False
        return {"ok": True}

    async def overlay_select(self, index: int):
        await _bridge.send_cmd({"cmd": "select", "index": int(index)})
        return {"ok": True}

    async def overlay_close_app(self, appid: str):
        await _bridge.send_cmd({"cmd": "close_app", "appid": str(appid)})
        return {"ok": True}

    async def overlay_state(self, is_open: bool):
        _bridge._overlay_open = bool(is_open)
        await _bridge.send_cmd({"cmd": "overlay_state", "open": bool(is_open)})
        return {"ok": True}

    async def overlay_get_apps(self):
        await _bridge.send_cmd({"cmd": "get_apps"})
        return {"ok": True}
