"""Headless Alt+Tab session state machine."""
import time

from . import media, x11

MIDDLE_HOLD_S = 0.45
ALT_TAP_TOLERANCE_S = 0.12
SUPER_TAP_MAX_S = 0.35
ESC_FORCE_CLOSE_S = 1.0


class SessionController:
    """Owns Alt+Tab/Super/touch trigger state, active session, app switching, and failsafes."""

    def __init__(self, emit_fn, mru, refresher, input_monitor, log_fn):
        self._emit = emit_fn
        self._mru = mru
        self._refresher = refresher
        self._input = input_monitor
        self._log = log_fn

        self.layout = "thumbs"
        self.thumb_ttl = 300

        self._next_session_id = 0
        self.session = None
        self._overlay_open = False
        self._esc_requested_at = None

        self._alt_devices = set()
        self._shift_devices = set()
        self._meta_down_at = None
        self._meta_other = False
        self._middle_down_at = None
        self._middle_fired = False
        self._pending_tap_at = None

    @property
    def _alt_down(self):
        return bool(self._alt_devices)

    @property
    def _shift_down(self):
        return bool(self._shift_devices)

    def next_timeout(self):
        if (
            self._pending_tap_at is not None
            or self._middle_down_at is not None
            or self._esc_requested_at is not None
        ):
            return 0.02
        return 1.0

    def _build_app_entries(self):
        apps = x11.focusable_apps()
        info = x11.app_info()
        entries = []
        stale_jobs = []
        for appid in apps:
            name, win, classes, pid = info.get(appid, (f"App {appid}", None, [], None))
            icon = media.fetch_icon_data_uri(appid, win, classes, pid, self._log) if win else None
            thumb = None
            if win and self.layout == "thumbs":
                thumb, is_fresh = media.get_cached_thumb_uri(appid, self.thumb_ttl)
                if thumb is None:
                    thumb = media.get_steam_art_uri(appid, self._log)
                if not is_fresh and not media.is_black_suppressed(appid, win, self.thumb_ttl):
                    stale_jobs.append((appid, win))
            entries.append({
                "appid": appid,
                "name": name,
                "icon": icon,
                "thumb": thumb,
                "closable": x11.app_closable(appid),
            })
        return entries, stale_jobs

    def _open_session(self, mode, sticky, tab_at=None, advance=0):
        cur = x11.focused_app()
        entries, stale_jobs = self._build_app_entries()
        appids = [e["appid"] for e in entries]
        hist = self._mru.snapshot()
        prev = next((a for a in hist if a != cur), None)
        if sticky:
            sel = appids.index(cur) if cur in appids else 0
        elif prev in appids:
            sel = appids.index(prev)
        elif cur in appids and len(appids) > 1:
            sel = (appids.index(cur) + 1) % len(appids)
        else:
            sel = 0
        if appids and advance:
            sel = (sel + advance) % len(appids)

        self._next_session_id += 1
        sid = self._next_session_id
        self._esc_requested_at = None
        self.session = {
            "id": sid,
            "mode": mode,
            "sticky": sticky,
            "apps": appids,
            "sel": sel,
            "tab_at": tab_at,
            "opened_at": time.time(),
        }
        self._emit({
            "type": "open",
            "session_id": sid,
            "mode": mode,
            "sticky": sticky,
            "layout": self.layout,
            "sel": sel,
            "apps": entries,
        })
        if stale_jobs:
            self._refresher.schedule(sid, stale_jobs)
        self._log(f"session open id={sid} mode={mode} sticky={sticky} apps={appids} sel={sel}")

    def _commit_appid(self, chosen):
        if not chosen:
            return None
        saved = [a for a in x11.read_cardinal_root("GAMESCOPECTRL_BASELAYER_APPID") if a != chosen]
        x11.set_baselayer([chosen] + saved)
        self._mru.push(chosen)
        self._log("commit ->", chosen)
        return chosen

    def _direct_commit_prev(self, dt_ms):
        cur = x11.focused_app()
        live = x11.focusable_apps()
        live_set = set(live)
        prev = next((a for a in self._mru.snapshot() if a != cur and a in live_set), None)
        if prev is None:
            prev = next((a for a in live if a != cur), None)
        if prev is None:
            self._log(f"alt+tab quick ({dt_ms:.0f}ms): no other live app")
            return
        self._commit_appid(prev)
        self._emit({"type": "switched", "appid": prev})

    def _end_session(self, commit, reason=None, target_appid=None, emit_close=True):
        sess = self.session
        if sess is None:
            if target_appid and commit:
                self._commit_appid(target_appid)
            return
        self.session = None
        chosen = None
        if commit:
            if target_appid:
                chosen = target_appid
            elif sess["apps"]:
                chosen = sess["apps"][sess["sel"]]
            if chosen:
                self._commit_appid(chosen)
            final_reason = reason or "commit"
        else:
            final_reason = reason or "cancel"
        if emit_close:
            self._emit({
                "type": "close",
                "session_id": sess["id"],
                "reason": final_reason,
                "appid": chosen,
            })
        self._log(f"session close id={sess['id']} reason={final_reason} appid={chosen}")

    def handle_thumb_ready(self, session_id, appid, data_uri):
        sess = self.session
        if sess is None or sess["id"] != session_id or appid not in sess["apps"]:
            return
        self._emit({
            "type": "thumb",
            "session_id": session_id,
            "appid": appid,
            "data": data_uri,
        })

    def handle_input(self, devname, name, val, ts):
        if name == "DEV_DISCONNECT":
            self._alt_devices.discard(devname)
            self._shift_devices.discard(devname)
            if not self._alt_down:
                self._pending_tap_at = None
            return

        if name in ("MENU_MAIN", "MENU_QA", "MENU_HOME"):
            if val == 1:
                fa = x11.focused_app()
                allowed = (fa is not None) if name == "MENU_HOME" else (fa not in (None, "769"))
                if allowed or self.session is not None:
                    if self.session is not None:
                        self._end_session(commit=False, reason="steam_menu")
                    which = {"MENU_MAIN": "MAIN", "MENU_QA": "QA", "MENU_HOME": "HOME"}[name]
                    self._emit({"type": "menu_gesture", "which": which})
            return

        if name == "TOUCH":
            if val == 1 and self.session is None:
                fa = x11.focused_app()
                if fa not in (None, "769") and x11.focusable_apps():
                    self._open_session("touch", sticky=True)
            return

        if name == "MMID":
            if val == 1:
                self._middle_down_at = time.time()
                self._middle_fired = self.session is not None
            elif val == 0:
                self._middle_down_at = None
                self._middle_fired = False
            return

        if self._meta_down_at is not None and val == 1 and name not in ("LMETA", "RMETA"):
            self._meta_other = True
        if name == "OTHER":
            return

        if name in ("LALT", "RALT"):
            if val == 1:
                self._alt_devices.add(devname)
            elif val == 0:
                self._alt_devices.discard(devname)
            if val == 0 and not self._alt_down:
                if self.session is not None and not self.session["sticky"]:
                    t0 = self.session["tab_at"] or self.session["opened_at"]
                    self._log(f"alt+tab release {(ts - t0) * 1000:.0f}ms")
                    self._end_session(commit=True)
                elif self._pending_tap_at is not None:
                    dt = max(0.0, (ts - self._pending_tap_at) * 1000.0)
                    self._pending_tap_at = None
                    self._direct_commit_prev(dt)
            return

        if name in ("LSHIFT", "RSHIFT"):
            if val == 1:
                self._shift_devices.add(devname)
            elif val == 0:
                self._shift_devices.discard(devname)
            return

        if name in ("LMETA", "RMETA"):
            if val == 1:
                self._meta_down_at = time.time()
                self._meta_other = False
            elif val == 0 and self._meta_down_at is not None:
                dt = time.time() - self._meta_down_at
                self._meta_down_at = None
                if dt < SUPER_TAP_MAX_S and not self._alt_down and not self._meta_other:
                    if self.session is None:
                        self._open_session("sticky", sticky=True)
                    else:
                        self._end_session(commit=False)
            return

        if self.session is not None and val in (1, 2):
            sess = self.session
            if name == "ESC":
                self._esc_requested_at = time.time()
                self._end_session(commit=False)
                return
            if name == "TAB" and sess["apps"]:
                step = -1 if self._shift_down else 1
                sess["sel"] = (sess["sel"] + step) % len(sess["apps"])
                self._emit({"type": "nav", "session_id": sess["id"], "sel": sess["sel"]})
                return
            if sess["sticky"] and name in ("DOWN", "RIGHT") and sess["apps"]:
                sess["sel"] = (sess["sel"] + 1) % len(sess["apps"])
                self._emit({"type": "nav", "session_id": sess["id"], "sel": sess["sel"]})
                return
            if sess["sticky"] and name in ("UP", "LEFT") and sess["apps"]:
                sess["sel"] = (sess["sel"] - 1) % len(sess["apps"])
                self._emit({"type": "nav", "session_id": sess["id"], "sel": sess["sel"]})
                return
            if sess["sticky"] and name == "ENTER":
                self._end_session(commit=True)
                return
            return

        if name == "ESC" and val == 1:
            if self._pending_tap_at is not None:
                self._pending_tap_at = None
                return
            if self._overlay_open:
                self._esc_requested_at = time.time()
            return

        if name == "TAB" and val == 1 and self._alt_down and self.session is None:
            if x11.focused_app() == "769":
                self._log("alt+tab ignored (Steam front)")
                return
            if self._pending_tap_at is not None:
                tab0 = self._pending_tap_at
                self._pending_tap_at = None
                self._open_session("alt", sticky=False, tab_at=tab0, advance=-1 if self._shift_down else 1)
            else:
                self._pending_tap_at = ts

    def handle_command(self, cmd):
        kind = cmd.get("cmd")
        if kind == "set_settings":
            layout = cmd.get("layout")
            if layout in ("thumbs", "list"):
                self.layout = layout
            if "thumb_ttl" in cmd:
                try:
                    self.thumb_ttl = max(0, int(cmd["thumb_ttl"]))
                except (TypeError, ValueError):
                    pass
            self._input.update_config(cmd)
            self._log(f"settings updated live: layout={self.layout} ttl={self.thumb_ttl}")
        elif kind == "commit":
            appid = cmd.get("appid")
            self._end_session(commit=True, target_appid=str(appid) if appid else None, emit_close=False)
            self._overlay_open = False
            self._esc_requested_at = None
        elif kind == "cancel":
            self._end_session(commit=False, emit_close=False)
            self._overlay_open = False
            self._esc_requested_at = None
        elif kind == "select":
            sess = self.session
            if sess is not None and sess["apps"]:
                try:
                    idx = int(cmd.get("index", 0))
                    if 0 <= idx < len(sess["apps"]):
                        sess["sel"] = idx
                except (TypeError, ValueError):
                    pass
        elif kind == "close_app":
            appid = str(cmd.get("appid") or "")
            sess = self.session
            if sess is not None and appid in sess["apps"]:
                idx = sess["apps"].index(appid)
                sess["apps"].pop(idx)
                if not sess["apps"]:
                    sess["sel"] = 0
                elif sess["sel"] >= len(sess["apps"]):
                    sess["sel"] = len(sess["apps"]) - 1
                elif sess["sel"] > idx:
                    sess["sel"] -= 1
                self._emit({"type": "app_removed", "session_id": sess["id"], "appid": appid, "sel": sess["sel"]})
        elif kind == "overlay_state":
            is_open = bool(cmd.get("open"))
            self._overlay_open = is_open
            if not is_open:
                self._esc_requested_at = None
        elif kind == "get_apps":
            entries, _ = self._build_app_entries()
            self._emit({"type": "apps", "apps": entries})

    def tick(self):
        now = time.time()
        if (
            self._middle_down_at is not None
            and not self._middle_fired
            and (now - self._middle_down_at) >= MIDDLE_HOLD_S
        ):
            self._middle_fired = True
            if self.session is None:
                self._open_session("sticky", sticky=True)

        if (
            self._pending_tap_at is not None
            and self.session is None
            and self._alt_down
            and (now - self._pending_tap_at) >= ALT_TAP_TOLERANCE_S
        ):
            tab0 = self._pending_tap_at
            self._pending_tap_at = None
            self._open_session("alt", sticky=False, tab_at=tab0)

        if self._esc_requested_at is not None and (now - self._esc_requested_at) >= ESC_FORCE_CLOSE_S:
            if self._overlay_open or self.session is not None:
                self._log("ESC ack timeout — emitting force_close failsafe")
                self.session = None
                self._overlay_open = False
                self._emit({"type": "force_close"})
            self._esc_requested_at = None
