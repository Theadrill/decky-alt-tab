"""Headless Alt+Tab session state machine."""
import time

from . import media, x11

MIDDLE_HOLD_S = 0.45
ALT_TAP_TOLERANCE_S = 0.12
SUPER_TAP_MAX_S = 0.35
ESC_FORCE_CLOSE_S = 1.0


def _entry_id(appid, win):
    return f"{appid}:{win}" if win else str(appid)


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
        windows = x11.focusable_windows()
        entries = []
        stale_jobs = []
        for appid, win, name, classes, pid in windows:
            icon = media.fetch_icon_data_uri(appid, win, classes, pid, self._log) if win else None
            thumb = None
            if win and self.layout == "thumbs":
                thumb, is_fresh = media.get_cached_thumb_uri(appid, self.thumb_ttl, win)
                if thumb is None:
                    thumb = media.get_steam_art_uri(appid, self._log)
                if not is_fresh and not media.is_black_suppressed(appid, win, self.thumb_ttl):
                    stale_jobs.append((appid, win))
            entries.append({
                "id": _entry_id(appid, win),
                "appid": appid,
                "win": win,
                "name": name,
                "icon": icon,
                "thumb": thumb,
                "closable": x11.app_closable(appid),
            })
        return entries, stale_jobs

    @staticmethod
    def _find_entry_index(sess_entries, target_app, target_win=None):
        if target_win:
            for idx, (_eid, a, w) in enumerate(sess_entries):
                if a == target_app and w == target_win:
                    return idx
        for idx, (_eid, a, _w) in enumerate(sess_entries):
            if a == target_app:
                return idx
        return -1

    def _open_session(self, mode, sticky, tab_at=None, advance=0):
        cur_app = x11.focused_app()
        cur_win = x11.focused_window()
        entries, stale_jobs = self._build_app_entries()
        sess_entries = [(e["id"], e["appid"], e["win"]) for e in entries]
        cur_idx = self._find_entry_index(sess_entries, cur_app, cur_win) if cur_app else -1
        cur_pair = (sess_entries[cur_idx][1], sess_entries[cur_idx][2]) if cur_idx >= 0 else (cur_app, cur_win)

        prev_idx = -1
        for hist_app, hist_win in self._mru.snapshot():
            if hist_app == cur_pair[0] and (hist_win == cur_pair[1] or hist_win is None):
                continue
            cand = self._find_entry_index(sess_entries, hist_app, hist_win)
            if cand >= 0 and cand != cur_idx:
                prev_idx = cand
                break

        if sticky:
            sel = cur_idx if cur_idx >= 0 else 0
        elif prev_idx >= 0:
            sel = prev_idx
        elif cur_idx >= 0 and len(sess_entries) > 1:
            sel = (cur_idx + 1) % len(sess_entries)
        else:
            sel = 0
        if sess_entries and advance:
            sel = (sel + advance) % len(sess_entries)

        self._next_session_id += 1
        sid = self._next_session_id
        self._esc_requested_at = None
        self.session = {
            "id": sid,
            "mode": mode,
            "sticky": sticky,
            "entries": sess_entries,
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
        ids = [e[0] for e in sess_entries]
        self._log(f"session open id={sid} mode={mode} sticky={sticky} entries={ids} sel={sel}")

    def _commit_target(self, appid, win=None):
        if not appid:
            return None, None
        norm_win = str(win) if win and str(win) != "0" else None
        x11.set_baselayer_window(norm_win)
        saved = [a for a in x11.read_cardinal_root("GAMESCOPECTRL_BASELAYER_APPID") if a != appid]
        x11.set_baselayer([appid] + saved)
        self._mru.push(appid, norm_win)
        self._log("commit ->", appid, norm_win)
        return appid, norm_win

    def _direct_commit_prev(self, dt_ms):
        cur_app = x11.focused_app()
        cur_win = x11.focused_window()
        live = [(_entry_id(a, w), a, w) for a, w, _n, _c, _p in x11.focusable_windows()]
        cur_idx = self._find_entry_index(live, cur_app, cur_win) if cur_app else -1
        cur_pair = (live[cur_idx][1], live[cur_idx][2]) if cur_idx >= 0 else (cur_app, cur_win)

        chosen = None
        for hist_app, hist_win in self._mru.snapshot():
            if hist_app == cur_pair[0] and (hist_win == cur_pair[1] or hist_win is None):
                continue
            cand = self._find_entry_index(live, hist_app, hist_win)
            if cand >= 0 and cand != cur_idx:
                chosen = (live[cand][1], live[cand][2])
                break
        if chosen is None:
            for idx, (_eid, a, w) in enumerate(live):
                if idx != cur_idx:
                    chosen = (a, w)
                    break
        if chosen is None:
            self._log(f"alt+tab quick ({dt_ms:.0f}ms): no other live window")
            return
        self._commit_target(chosen[0], chosen[1])
        self._emit({"type": "switched", "appid": chosen[0], "win": chosen[1]})

    def _end_session(self, commit, reason=None, target_appid=None, target_win=None, emit_close=True):
        sess = self.session
        if sess is None:
            if target_appid and commit:
                self._commit_target(target_appid, target_win)
            return
        self.session = None
        chosen_app = None
        chosen_win = None
        if commit:
            if target_appid:
                chosen_app = target_appid
                chosen_win = str(target_win) if target_win and str(target_win) != "0" else None
            elif sess["entries"]:
                _eid, chosen_app, chosen_win = sess["entries"][sess["sel"]]
            if chosen_app:
                self._commit_target(chosen_app, chosen_win)
            final_reason = reason or "commit"
        else:
            final_reason = reason or "cancel"
        if emit_close:
            self._emit({
                "type": "close",
                "session_id": sess["id"],
                "reason": final_reason,
                "appid": chosen_app,
                "win": chosen_win,
            })
        self._log(f"session close id={sess['id']} reason={final_reason} appid={chosen_app} win={chosen_win}")

    def handle_thumb_ready(self, session_id, appid, win, data_uri):
        sess = self.session
        if sess is None or sess["id"] != session_id:
            return
        eid = _entry_id(appid, win)
        if not any(e[0] == eid for e in sess["entries"]):
            return
        self._emit({
            "type": "thumb",
            "session_id": session_id,
            "id": eid,
            "appid": appid,
            "win": win,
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
            if name == "TAB" and sess["entries"]:
                step = -1 if self._shift_down else 1
                sess["sel"] = (sess["sel"] + step) % len(sess["entries"])
                self._emit({"type": "nav", "session_id": sess["id"], "sel": sess["sel"]})
                return
            if sess["sticky"] and name in ("DOWN", "RIGHT") and sess["entries"]:
                sess["sel"] = (sess["sel"] + 1) % len(sess["entries"])
                self._emit({"type": "nav", "session_id": sess["id"], "sel": sess["sel"]})
                return
            if sess["sticky"] and name in ("UP", "LEFT") and sess["entries"]:
                sess["sel"] = (sess["sel"] - 1) % len(sess["entries"])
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
            win = cmd.get("win")
            self._end_session(
                commit=True,
                target_appid=str(appid) if appid else None,
                target_win=str(win) if win else None,
                emit_close=False,
            )
            self._overlay_open = False
            self._esc_requested_at = None
        elif kind == "cancel":
            self._end_session(commit=False, emit_close=False)
            self._overlay_open = False
            self._esc_requested_at = None
        elif kind == "select":
            sess = self.session
            if sess is not None and sess["entries"]:
                try:
                    idx = int(cmd.get("index", 0))
                    if 0 <= idx < len(sess["entries"]):
                        sess["sel"] = idx
                except (TypeError, ValueError):
                    pass
        elif kind == "close_app":
            appid = str(cmd.get("appid") or "")
            raw_win = cmd.get("win")
            win = str(raw_win) if raw_win and str(raw_win) != "0" else None
            sess = self.session
            if sess is not None:
                idx = self._find_entry_index(sess["entries"], appid, win)
                if idx >= 0:
                    removed_id, removed_app, removed_win = sess["entries"].pop(idx)
                    if not sess["entries"]:
                        sess["sel"] = 0
                    elif sess["sel"] >= len(sess["entries"]):
                        sess["sel"] = len(sess["entries"]) - 1
                    elif sess["sel"] > idx:
                        sess["sel"] -= 1
                    self._emit({
                        "type": "app_removed",
                        "session_id": sess["id"],
                        "id": removed_id,
                        "appid": removed_app,
                        "win": removed_win,
                        "sel": sess["sel"],
                    })
        elif kind == "overlay_state":
            is_open = bool(cmd.get("open"))
            self._overlay_open = is_open
            if not is_open:
                self._esc_requested_at = None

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
