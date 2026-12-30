"""Listen-only evdev monitor for keyboards, middle-button mouse hold, and touchscreen gestures."""
import glob
import os
import select
import socket
import threading
import time

from evdev import InputDevice, ecodes

KEYS = {
    "LALT": ecodes.KEY_LEFTALT,
    "RALT": ecodes.KEY_RIGHTALT,
    "TAB": ecodes.KEY_TAB,
    "ESC": ecodes.KEY_ESC,
    "ENTER": ecodes.KEY_ENTER,
    "UP": ecodes.KEY_UP,
    "DOWN": ecodes.KEY_DOWN,
    "LEFT": ecodes.KEY_LEFT,
    "RIGHT": ecodes.KEY_RIGHT,
    "LSHIFT": ecodes.KEY_LEFTSHIFT,
    "RSHIFT": ecodes.KEY_RIGHTSHIFT,
    "LMETA": ecodes.KEY_LEFTMETA,
    "RMETA": ecodes.KEY_RIGHTMETA,
}
REV = {v: k for k, v in KEYS.items()}
TRAVEL_PX = 20


def _is_keyboard(path):
    try:
        dev = InputDevice(path)
        caps = dev.capabilities().get(ecodes.EV_KEY, [])
        dev.close()
        return ecodes.KEY_TAB in caps and ecodes.KEY_LEFTALT in caps
    except Exception:
        return False


def _is_mouse(path):
    try:
        dev = InputDevice(path)
        caps = dev.capabilities().get(ecodes.EV_KEY, [])
        dev.close()
        return ecodes.BTN_LEFT in caps and ecodes.BTN_MIDDLE in caps and ecodes.KEY_TAB not in caps
    except Exception:
        return False


def _touchscreen_name(path):
    try:
        dev = InputDevice(path)
        try:
            dev.absinfo(ecodes.ABS_MT_POSITION_X)
            dev.absinfo(ecodes.ABS_MT_POSITION_Y)
            dev.absinfo(ecodes.ABS_MT_TRACKING_ID)
            ok = ecodes.BTN_TOUCH in dev.capabilities().get(ecodes.EV_KEY, [])
        except Exception:
            ok = False
        name = dev.name if ok else None
        dev.close()
        return name
    except Exception:
        return None


def _is_input_uevent(data):
    return b"SUBSYSTEM=input" in data and (b"ACTION=add" in data or b"ACTION=change" in data)


class InputMonitor:
    """Monitors physical keyboards, mice, and touchscreens in read-only mode (no grabbing)."""

    def __init__(self, out_queue, log_fn, stop_event, config=None):
        self._q = out_queue
        self._log = log_fn
        self._stop = stop_event
        self._cfg_lock = threading.Lock()
        self._cfg = {
            "gesture": "bottom",
            "zone_px": 50,
            "zone_w_px": 480,
            "menu_gestures": True,
        }
        if config:
            self.update_config(config)

    def update_config(self, changes):
        with self._cfg_lock:
            if "gesture" in changes and changes["gesture"] in ("off", "bottom", "top", "corners-swipe", "corners-tap"):
                self._cfg["gesture"] = changes["gesture"]
            if "zone_px" in changes:
                self._cfg["zone_px"] = max(40, min(260, int(changes["zone_px"])))
            if "zone_w_px" in changes:
                self._cfg["zone_w_px"] = max(240, min(1280, int(changes["zone_w_px"])))
            if "menu_gestures" in changes:
                self._cfg["menu_gestures"] = bool(changes["menu_gestures"])

    def _snapshot_cfg(self):
        with self._cfg_lock:
            return dict(self._cfg)

    def start(self):
        threading.Thread(target=self._evdev_supervisor, daemon=True).start()
        threading.Thread(target=self._touch_supervisor, daemon=True).start()

    def _emit_ev(self, dev_name, name, val, ts):
        self._q.put(("ev", (dev_name, name, val, ts)))

    def _evdev_worker(self, path, seen):
        real = os.path.realpath(path)
        dev_name = None
        try:
            try:
                dev = InputDevice(path)
            except Exception as e:
                self._log("evdev open fail", path, e)
                return
            dev_name = dev.name
            self._log("evdev listening:", path, dev_name)
            try:
                for ev in dev.read_loop():
                    if self._stop.is_set():
                        break
                    if ev.type == ecodes.EV_KEY:
                        ts = ev.timestamp()
                        if ev.code in REV:
                            self._emit_ev(dev_name, REV[ev.code], ev.value, ts)
                        elif ev.value == 1:
                            self._emit_ev(dev_name, "OTHER", 1, ts)
            except Exception as e:
                self._log("evdev loop end", path, e)
        finally:
            if dev_name is not None:
                self._emit_ev(dev_name, "DEV_DISCONNECT", 0, time.time())
            seen.discard(path)
            seen.discard(real)

    def _mouse_worker(self, path, seen):
        real = os.path.realpath(path)
        try:
            try:
                dev = InputDevice(path)
            except Exception as e:
                self._log("mouse open fail", path, e)
                return
            self._log("mouse listening:", path, dev.name)
            try:
                for ev in dev.read_loop():
                    if self._stop.is_set():
                        break
                    if ev.type == ecodes.EV_KEY and ev.code == ecodes.BTN_MIDDLE:
                        self._emit_ev(dev.name, "MMID", ev.value, ev.timestamp())
            except Exception as e:
                self._log("mouse loop end", path, e)
        finally:
            seen.discard(path)
            seen.discard(real)

    def _scan_evdev_devices(self, seen):
        candidates = sorted(glob.glob("/dev/input/by-id/*event-kbd*")) + sorted(glob.glob("/dev/input/event[0-9]*"))
        for path in candidates:
            if path in seen:
                continue
            try:
                real = os.path.realpath(path)
            except Exception:
                real = path
            if real in seen:
                continue
            if _is_keyboard(path):
                seen.add(path)
                seen.add(real)
                threading.Thread(target=self._evdev_worker, args=(path, seen), daemon=True).start()
            elif _is_mouse(path):
                seen.add(path)
                seen.add(real)
                threading.Thread(target=self._mouse_worker, args=(path, seen), daemon=True).start()

    def _evdev_supervisor(self):
        seen = set()
        self._scan_evdev_devices(seen)
        nl = None
        try:
            nl = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15)
            try:
                nl.bind((0, 2))  # UDEV group (after permissions are applied)
            except Exception:
                nl.bind((0, 1))
        except Exception as e:
            self._log("evdev netlink unavailable, polling:", e)
            if nl is not None:
                try:
                    nl.close()
                except Exception:
                    pass
                nl = None

        try:
            while not self._stop.is_set():
                if nl is None:
                    self._stop.wait(2.0)
                    self._scan_evdev_devices(seen)
                    continue
                try:
                    rlist, _, _ = select.select([nl], [], [], 30.0)
                    if rlist:
                        need_scan = False
                        while True:
                            data = nl.recv(4096)
                            if _is_input_uevent(data):
                                need_scan = True
                            r2, _, _ = select.select([nl], [], [], 0.0)
                            if not r2:
                                break
                        if need_scan:
                            time.sleep(0.05)
                            self._scan_evdev_devices(seen)
                    else:
                        self._scan_evdev_devices(seen)
                except Exception as e:
                    self._log("evdev netlink error:", e)
                    self._stop.wait(2.0)
                    self._scan_evdev_devices(seen)
        finally:
            if nl is not None:
                try:
                    nl.close()
                except Exception:
                    pass

    @staticmethod
    def _center_band(zone_w_px):
        left = (1280 - zone_w_px) // 2
        return left, left + zone_w_px

    def _gesture_zone(self, cfg, sx, sy):
        mode = cfg["gesture"]
        z = cfg["zone_px"]
        lo, hi = self._center_band(cfg["zone_w_px"])
        if mode == "bottom":
            return "B" if (sy >= 800 - z and lo <= sx <= hi) else None
        if mode == "top":
            return "T" if (sy < z and lo <= sx <= hi) else None
        if mode in ("corners-swipe", "corners-tap"):
            cx = "L" if sx < z else ("R" if sx > 1280 - z else None)
            cy = "T" if sy < z else ("B" if sy > 800 - z else None)
            return (cx + cy) if (cx and cy) else None
        return None

    @staticmethod
    def _gesture_triggered(mode, zone, start, sx, sy):
        x0, y0 = start
        if mode == "bottom":
            return (y0 - sy) >= TRAVEL_PX and abs(sx - x0) < 220
        if mode == "top":
            return (sy - y0) >= TRAVEL_PX and abs(sx - x0) < 220
        if mode == "corners-swipe":
            if zone == "LT":
                inw = (sx - x0) + (sy - y0)
            elif zone == "RB":
                inw = (x0 - sx) + (y0 - sy)
            elif zone == "LB":
                inw = (sx - x0) + (y0 - sy)
            else:
                inw = (x0 - sx) + (sy - y0)
            return inw >= TRAVEL_PX
        return False

    def _menu_zone(self, cfg, sx, sy):
        z = cfg["zone_px"]
        lo, hi = self._center_band(cfg["zone_w_px"])
        if sy < z and lo <= sx <= hi:
            return "MT"
        if not (300 <= sy <= 500):
            return None
        if sx < z:
            return "ML"
        if sx > 1280 - z:
            return "MR"
        return None

    def _touch_worker(self, path, seen):
        real = os.path.realpath(path)
        try:
            dev = InputDevice(path)
        except Exception as e:
            self._log("touch open fail", path, e)
            seen.discard(path)
            seen.discard(real)
            return
        self._log("touch listening:", path, dev.name)
        try:
            max_x = dev.absinfo(ecodes.ABS_MT_POSITION_X).max or 800
            max_y = dev.absinfo(ecodes.ABS_MT_POSITION_Y).max or 1280
        except Exception:
            max_x, max_y = 800, 1280
        slots = {}
        cur_slot = 0
        try:
            for ev in dev.read_loop():
                if self._stop.is_set():
                    break
                if ev.type != ecodes.EV_ABS:
                    continue
                if ev.code == ecodes.ABS_MT_SLOT:
                    cur_slot = ev.value
                elif ev.code == ecodes.ABS_MT_TRACKING_ID:
                    if ev.value >= 0:
                        slots[cur_slot] = {
                            "t": time.time(), "mtx": None, "mty": None,
                            "sx": None, "sy": None, "start": None,
                            "zone": None, "fired": False,
                        }
                    else:
                        s = slots.pop(cur_slot, None)
                        cfg = self._snapshot_cfg()
                        if (
                            s and cfg["gesture"] == "corners-tap" and s["zone"] and not s["fired"]
                            and s["sx"] is not None and (time.time() - s["t"]) < 0.35
                        ):
                            dx = abs(s["sx"] - s["start"][0])
                            dy = abs(s["sy"] - s["start"][1])
                            if dx + dy < 40:
                                s["fired"] = True
                                self._emit_ev(dev.name, "TOUCH", 1, ev.timestamp())
                elif ev.code in (ecodes.ABS_MT_POSITION_X, ecodes.ABS_MT_POSITION_Y):
                    s = slots.get(cur_slot)
                    if s is None:
                        continue
                    if ev.code == ecodes.ABS_MT_POSITION_X:
                        s["mtx"] = ev.value
                    else:
                        s["mty"] = ev.value
                    if s["mtx"] is None or s["mty"] is None:
                        continue
                    cfg = self._snapshot_cfg()
                    if cfg["gesture"] == "off" and not cfg["menu_gestures"]:
                        continue
                    sx = round(s["mty"] * 1280 / max_y)
                    sy = round((max_x - s["mtx"]) * 800 / max_x)
                    s["sx"], s["sy"] = sx, sy
                    if s["start"] is None:
                        s["start"] = (sx, sy)
                        s["zone"] = self._gesture_zone(cfg, sx, sy)
                        if not s["zone"] and cfg["menu_gestures"]:
                            s["zone"] = self._menu_zone(cfg, sx, sy)
                    elif not s["fired"] and s["zone"]:
                        x0, y0 = s["start"]
                        if s["zone"] == "MT":
                            if (sy - y0) >= TRAVEL_PX and abs(sx - x0) < 220:
                                s["fired"] = True
                                self._emit_ev(dev.name, "MENU_HOME", 1, ev.timestamp())
                        elif s["zone"] in ("ML", "MR"):
                            horiz = (sx - x0) if s["zone"] == "ML" else (x0 - sx)
                            if horiz >= TRAVEL_PX and abs(sy - y0) < 220:
                                s["fired"] = True
                                which = "MAIN" if s["zone"] == "ML" else "QA"
                                self._emit_ev(dev.name, "MENU_" + which, 1, ev.timestamp())
                        elif self._gesture_triggered(cfg["gesture"], s["zone"], s["start"], sx, sy):
                            s["fired"] = True
                            self._emit_ev(dev.name, "TOUCH", 1, ev.timestamp())
        except Exception as e:
            self._log("touch loop end", path, e)
        seen.discard(path)
        seen.discard(real)

    def _touch_supervisor(self):
        seen = set()
        while not self._stop.is_set():
            cands = []
            for path in sorted(glob.glob("/dev/input/event[0-9]*")):
                try:
                    real = os.path.realpath(path)
                except Exception:
                    real = path
                if path in seen or real in seen:
                    continue
                name = _touchscreen_name(path)
                if name:
                    cands.append((path, real, name))
            cands.sort(key=lambda c: ("UNKNOWN" in c[2], c[0]))
            for path, real, _name in cands:
                seen.add(path)
                seen.add(real)
            for path, _real, _name in cands[:1]:
                threading.Thread(target=self._touch_worker, args=(path, seen), daemon=True).start()
            self._stop.wait(5.0)
