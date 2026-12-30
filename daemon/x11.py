"""Direct libX11 helpers, Gamescope atom access, window capture, and MRU tracking."""
import ctypes
import re
import select
import subprocess
import threading
import time

_XLIB_LOCK = threading.Lock()
_XLIB = None
_X11_ERR_HANDLER = None
_DPY = {":0": None, ":1": None}
_DPY_LOCK = {":0": threading.Lock(), ":1": threading.Lock()}
_ATOM_CACHE = {}

_XA_CARDINAL = 6
_PROP_MODE_REPLACE = 0
_PROPERTY_CHANGE_MASK = 0x400000
_PROPERTY_NOTIFY = 28

INTERNAL_APPIDS = frozenset(("769", "413090", "413091"))


class _XPropertyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("atom", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("state", ctypes.c_int),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xproperty", _XPropertyEvent),
        ("pad", ctypes.c_long * 24),
    ]


class _XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
    ]


def _xlib():
    global _XLIB, _X11_ERR_HANDLER
    if _XLIB is not None:
        return _XLIB
    with _XLIB_LOCK:
        if _XLIB is not None:
            return _XLIB
        lib = ctypes.CDLL("libX11.so.6")
        lib.XInitThreads.restype = ctypes.c_int
        lib.XInitThreads.argtypes = []
        lib.XInitThreads()
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XCloseDisplay.restype = ctypes.c_int
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        lib.XChangeProperty.restype = ctypes.c_int
        lib.XChangeProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
        ]
        lib.XFlush.restype = ctypes.c_int
        lib.XFlush.argtypes = [ctypes.c_void_p]
        lib.XFree.restype = ctypes.c_int
        lib.XFree.argtypes = [ctypes.c_void_p]
        lib.XSelectInput.restype = ctypes.c_int
        lib.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        lib.XConnectionNumber.restype = ctypes.c_int
        lib.XConnectionNumber.argtypes = [ctypes.c_void_p]
        lib.XPending.restype = ctypes.c_int
        lib.XPending.argtypes = [ctypes.c_void_p]
        lib.XNextEvent.restype = ctypes.c_int
        lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.XGetGeometry.restype = ctypes.c_int
        lib.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        lib.XGetImage.restype = ctypes.c_void_p
        lib.XGetImage.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int,
        ]
        lib.XGetPixel.restype = ctypes.c_ulong
        lib.XGetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.XDestroyImage.argtypes = [ctypes.c_void_p]
        lib.XSetErrorHandler.restype = ctypes.c_void_p
        lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        err_cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        _X11_ERR_HANDLER = err_cb_type(lambda _d, _e: 0)
        lib.XSetErrorHandler(ctypes.cast(_X11_ERR_HANDLER, ctypes.c_void_p))
        _XLIB = lib
        return _XLIB


def _x11_open(lib, disp):
    dpy = lib.XOpenDisplay(disp.encode("ascii"))
    if not dpy:
        raise RuntimeError(f"XOpenDisplay {disp} failed")
    return dpy


def _x11_atom(lib, dpy, disp, name):
    key = (disp, name)
    atom = _ATOM_CACHE.get(key)
    if not atom:
        atom = lib.XInternAtom(dpy, name.encode("ascii"), 0)
        if atom:
            _ATOM_CACHE[key] = atom
    return atom


def _x11_get_cardinals_on(lib, dpy, root, atom):
    actual_type = ctypes.c_ulong()
    actual_format = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop = ctypes.c_void_p()
    rc = lib.XGetWindowProperty(
        dpy, root, atom, 0, 4096, 0, 0,
        ctypes.byref(actual_type), ctypes.byref(actual_format),
        ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(prop),
    )
    if rc != 0:
        return None
    try:
        if actual_type.value == 0 or actual_format.value != 32 or nitems.value == 0 or not prop.value:
            return []
        arr = (ctypes.c_ulong * nitems.value).from_address(prop.value)
        return [str(arr[i] & 0xFFFFFFFF) for i in range(nitems.value)]
    finally:
        if prop.value:
            lib.XFree(prop)


def _x11_get_cardinals(prop_name, disp=":0"):
    lib = _xlib()
    with _DPY_LOCK[disp]:
        for attempt in range(2):
            dpy = _DPY[disp]
            if not dpy:
                dpy = _x11_open(lib, disp)
                _DPY[disp] = dpy
            root = lib.XDefaultRootWindow(dpy)
            atom = _x11_atom(lib, dpy, disp, prop_name)
            if not atom:
                raise RuntimeError(f"XInternAtom {prop_name} failed")
            res = _x11_get_cardinals_on(lib, dpy, root, atom)
            if res is not None:
                return res
            if attempt == 0:
                try:
                    lib.XCloseDisplay(dpy)
                except Exception:
                    pass
                _DPY[disp] = None
                _ATOM_CACHE.pop((disp, prop_name), None)
    raise RuntimeError(f"XGetWindowProperty {prop_name} failed")


def _x11_set_cardinals(prop_name, appids, disp=":0"):
    lib = _xlib()
    vals = [int(a) & 0xFFFFFFFF for a in appids]
    n = len(vals)
    arr = (ctypes.c_ulong * max(1, n))(*vals) if n else None
    with _DPY_LOCK[disp]:
        dpy = _DPY[disp]
        if not dpy:
            dpy = _x11_open(lib, disp)
            _DPY[disp] = dpy
        root = lib.XDefaultRootWindow(dpy)
        atom = _x11_atom(lib, dpy, disp, prop_name)
        if not atom:
            raise RuntimeError(f"XInternAtom {prop_name} failed")
        lib.XChangeProperty(
            dpy, root, atom, _XA_CARDINAL, 32, _PROP_MODE_REPLACE,
            ctypes.cast(arr, ctypes.c_void_p) if arr is not None else None, n,
        )
        lib.XFlush(dpy)


def _x11_get_text_prop(win, prop_name, disp=":1"):
    lib = _xlib()
    wid = int(win)
    with _DPY_LOCK[disp]:
        dpy = _DPY[disp]
        if not dpy:
            dpy = _x11_open(lib, disp)
            _DPY[disp] = dpy
        atom = _x11_atom(lib, dpy, disp, prop_name)
        if not atom:
            return None
        actual_type = ctypes.c_ulong()
        actual_format = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bytes_after = ctypes.c_ulong()
        prop = ctypes.c_void_p()
        rc = lib.XGetWindowProperty(
            dpy, wid, atom, 0, 4096, 0, 0,
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(prop),
        )
        if rc != 0:
            return None
        try:
            if actual_type.value == 0 or actual_format.value != 8 or nitems.value == 0 or not prop.value:
                return b""
            return ctypes.string_at(prop.value, nitems.value)
        finally:
            if prop.value:
                lib.XFree(prop)


def xprop(args, disp, timeout=8):
    try:
        import os
        r = subprocess.run(
            ["xprop"] + args,
            env={**os.environ, "DISPLAY": disp},
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return r.stdout.strip()
    except Exception:
        return ""


def read_cardinal_root(prop, disp=":0"):
    try:
        return _x11_get_cardinals(prop, disp)
    except Exception:
        out = xprop(["-root", prop], disp)
        if "=" not in out:
            return []
        return [x.strip() for x in out.split("=", 1)[1].split(",") if x.strip()]


def set_baselayer(appids):
    try:
        _x11_set_cardinals("GAMESCOPECTRL_BASELAYER_APPID", appids, ":0")
    except Exception:
        val = ", ".join(appids)
        xprop(["-root", "-f", "GAMESCOPECTRL_BASELAYER_APPID", "32c", "-set", "GAMESCOPECTRL_BASELAYER_APPID", val], ":0")


def set_baselayer_window(win):
    val = str(win) if win and str(win) != "0" else "0"
    try:
        _x11_set_cardinals("GAMESCOPECTRL_BASELAYER_WINDOW", [val], ":0")
    except Exception:
        xprop(["-root", "-f", "GAMESCOPECTRL_BASELAYER_WINDOW", "32c", "-set", "GAMESCOPECTRL_BASELAYER_WINDOW", val], ":0")


def focused_app():
    vals = read_cardinal_root("GAMESCOPE_FOCUSED_APP")
    return vals[0] if vals else None


def focused_window():
    vals = read_cardinal_root("GAMESCOPE_FOCUSED_WINDOW")
    if vals and vals[0] != "0":
        return vals[0]
    return None


def app_closable(appid):
    try:
        return str(int(appid)) not in INTERNAL_APPIDS
    except (TypeError, ValueError):
        return False


def focusable_apps():
    return [a for a in read_cardinal_root("GAMESCOPE_FOCUSABLE_APPS") if a not in INTERNAL_APPIDS]


def _read_window_meta(win):
    name = None
    for prop_name in ("_NET_WM_NAME", "WM_NAME"):
        try:
            raw_name = _x11_get_text_prop(win, prop_name, ":1")
            if raw_name is not None:
                val = raw_name.decode("utf-8", "ignore").strip()
                if val:
                    name = val
                    break
        except Exception:
            pass
    if name is None:
        for prop_name in ("_NET_WM_NAME", "WM_NAME"):
            out = xprop(["-id", win, prop_name], ":1")
            if "=" in out:
                val = out.split("=", 1)[1].strip().strip('"')
                if val:
                    name = val
                    break
    classes = None
    try:
        raw_wc = _x11_get_text_prop(win, "WM_CLASS", ":1")
        if raw_wc is not None:
            classes = [p.decode("utf-8", "ignore") for p in raw_wc.split(b"\x00") if p]
    except Exception:
        classes = None
    if classes is None:
        wc = xprop(["-id", win, "WM_CLASS"], ":1")
        classes = re.findall(r'"([^"]*)"', wc)
    return name or "", [c for c in classes if c]


def app_info():
    """Return appid -> (title, win_id, wm_classes, pid) from GAMESCOPE_FOCUSABLE_WINDOWS."""
    vals = read_cardinal_root("GAMESCOPE_FOCUSABLE_WINDOWS")
    info = {}
    for i in range(0, len(vals) - 2, 3):
        win, appid = vals[i], vals[i + 1]
        if appid in INTERNAL_APPIDS or appid in info:
            continue
        name, classes = _read_window_meta(win)
        pid = vals[i + 2] if i + 2 < len(vals) else None
        info[appid] = (name or f"App {appid}", win, classes, pid)
    return info


def focusable_windows():
    """Return list of (appid, win_id, title, wm_classes, pid) for each visible window."""
    apps = focusable_apps()
    vals = read_cardinal_root("GAMESCOPE_FOCUSABLE_WINDOWS")
    by_app = {}
    seen_wins = set()
    for i in range(0, len(vals) - 2, 3):
        win, appid, pid = vals[i], vals[i + 1], vals[i + 2]
        if appid in INTERNAL_APPIDS or not win or win == "0":
            continue
        key = (appid, win)
        if key in seen_wins:
            continue
        seen_wins.add(key)
        name, classes = _read_window_meta(win)
        by_app.setdefault(appid, []).append((win, name, classes, pid))

    ordered_apps = list(apps)
    for appid in by_app:
        if appid not in ordered_apps:
            ordered_apps.append(appid)

    result = []
    for appid in ordered_apps:
        wins = by_app.get(appid)
        if not wins:
            result.append((appid, None, f"App {appid}", [], None))
            continue
        if len(wins) > 1:
            titled = [w for w in wins if w[1]]
            wins = titled if titled else [wins[0]]
        for win, name, classes, pid in wins:
            result.append((appid, win, name or f"App {appid}", classes, pid))
    return result


def _sample_ximage_rgb(img_ptr, w, h, tw, th):
    c = ctypes.cast(img_ptr, ctypes.POINTER(_XImage)).contents
    if (
        c.byte_order != 0
        or c.bits_per_pixel != 32
        or c.red_mask != 0xFF0000
        or c.green_mask != 0x00FF00
        or c.blue_mask != 0x0000FF
        or not c.data
        or c.bytes_per_line < w * 4
    ):
        return None
    raw = ctypes.string_at(c.data, c.bytes_per_line * h)
    bpl = c.bytes_per_line
    sx_offs = [min(w - 1, xx * w // tw) * 4 for xx in range(tw)]
    pixels = bytearray(tw * th * 3)
    di = 0
    for yy in range(th):
        row = min(h - 1, yy * h // th) * bpl
        for sx in sx_offs:
            o = row + sx
            pixels[di] = raw[o + 2]
            pixels[di + 1] = raw[o + 1]
            pixels[di + 2] = raw[o]
            di += 3
    return bytes(pixels), any(pixels)


def capture_window_rgb(win, max_w=184, max_h=116):
    """Capture a scaled RGB frame from DISPLAY :1 via XGetImage.
    Returns (tw, th, rgb_bytes) or None when unavailable or all-black (direct scanout)."""
    lib = _xlib()
    with _DPY_LOCK[":1"]:
        dpy = _DPY[":1"]
        if not dpy:
            dpy = _x11_open(lib, ":1")
            _DPY[":1"] = dpy
        root_id = ctypes.c_ulong()
        gx = ctypes.c_int()
        gy = ctypes.c_int()
        gw = ctypes.c_uint()
        gh = ctypes.c_uint()
        gb = ctypes.c_uint()
        gd = ctypes.c_uint()
        if (
            lib.XGetGeometry(
                dpy, int(win), ctypes.byref(root_id), ctypes.byref(gx),
                ctypes.byref(gy), ctypes.byref(gw), ctypes.byref(gh),
                ctypes.byref(gb), ctypes.byref(gd),
            )
            == 0
        ):
            return None
        w, h = gw.value, gh.value
        if w <= 0 or h <= 0:
            return None
        img = lib.XGetImage(dpy, int(win), 0, 0, w, h, 0xFFFFFFFF, 2)
        if not img:
            return None
        try:
            scale = min(max_w / w, max_h / h)
            tw = max(1, round(w * scale))
            th = max(1, round(h * scale))
            sampled = _sample_ximage_rgb(img, w, h, tw, th)
            if sampled is not None:
                pixels, any_nonzero = sampled
            else:
                any_nonzero = False
                buf = bytearray(tw * th * 3)
                di = 0
                for yy in range(th):
                    sy = min(h - 1, yy * h // th)
                    for xx in range(tw):
                        sx = min(w - 1, xx * w // tw)
                        p = lib.XGetPixel(img, sx, sy)
                        r8, g8, b8 = (p >> 16) & 0xFF, (p >> 8) & 0xFF, p & 0xFF
                        if r8 | g8 | b8:
                            any_nonzero = True
                        buf[di] = r8
                        buf[di + 1] = g8
                        buf[di + 2] = b8
                        di += 3
                pixels = bytes(buf)
        finally:
            lib.XDestroyImage(img)
    if not any_nonzero:
        return None
    return tw, th, pixels


class MruTracker:
    """Watches GAMESCOPE_FOCUSED_APP and GAMESCOPE_FOCUSED_WINDOW on :0 and tracks MRU windows."""

    def __init__(self, log_fn, stop_event):
        self._log = log_fn
        self._stop = stop_event
        self._lock = threading.Lock()
        self._mru = []
        self._thread = None

    def push(self, appid, win=None):
        if not appid or appid in INTERNAL_APPIDS:
            return
        norm_win = str(win) if win and str(win) != "0" else None
        with self._lock:
            if norm_win is not None:
                self._mru = [item for item in self._mru if item != (appid, norm_win) and item != (appid, None)]
            else:
                self._mru = [item for item in self._mru if item[0] != appid]
            self._mru.insert(0, (appid, norm_win))

    def snapshot(self):
        with self._lock:
            return list(self._mru)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self.push(focused_app(), focused_window())
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        dpy = None
        root = 0
        focused_atom = 0
        focused_win_atom = 0
        xfd = -1
        ev = _XEvent()
        lib = None
        try:
            lib = _xlib()
            dpy = _x11_open(lib, ":0")
            root = lib.XDefaultRootWindow(dpy)
            focused_atom = lib.XInternAtom(dpy, b"GAMESCOPE_FOCUSED_APP", 0)
            focused_win_atom = lib.XInternAtom(dpy, b"GAMESCOPE_FOCUSED_WINDOW", 0)
            lib.XSelectInput(dpy, root, _PROPERTY_CHANGE_MASK)
            lib.XFlush(dpy)
            xfd = lib.XConnectionNumber(dpy)
        except Exception as e:
            self._log("mru X11 event mode unavailable, polling:", e)
            if dpy and lib:
                try:
                    lib.XCloseDisplay(dpy)
                except Exception:
                    pass
            dpy = None
            xfd = -1

        try:
            skip_read = False
            while not self._stop.is_set():
                if not skip_read:
                    cur_app = None
                    cur_win = None
                    if dpy and focused_atom:
                        try:
                            vals = _x11_get_cardinals_on(lib, dpy, root, focused_atom)
                            cur_app = vals[0] if vals else None
                        except Exception:
                            cur_app = focused_app()
                    else:
                        cur_app = focused_app()
                    if dpy and focused_win_atom:
                        try:
                            wvals = _x11_get_cardinals_on(lib, dpy, root, focused_win_atom)
                            cur_win = wvals[0] if (wvals and wvals[0] != "0") else None
                        except Exception:
                            cur_win = focused_window()
                    else:
                        cur_win = focused_window()
                    if cur_app:
                        self.push(cur_app, cur_win)
                skip_read = False

                if xfd >= 0:
                    try:
                        rlist, _, _ = select.select([xfd], [], [], 1.0)
                        if rlist:
                            got_focus = False
                            while lib.XPending(dpy) > 0:
                                lib.XNextEvent(dpy, ctypes.byref(ev))
                                if ev.type == _PROPERTY_NOTIFY and ev.xproperty.atom in (focused_atom, focused_win_atom):
                                    got_focus = True
                            if not got_focus:
                                skip_read = True
                    except Exception:
                        time.sleep(0.5)
                else:
                    self._stop.wait(0.5)
        finally:
            if dpy and lib:
                try:
                    lib.XCloseDisplay(dpy)
                except Exception:
                    pass
