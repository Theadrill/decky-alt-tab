"""Icon resolution (PNG alpha data URIs) and JPEG q80 thumbnail cache + async refresher."""
import base64
import glob
import os
import struct
import threading
import time

from . import x11

THUMB_BOXW = 184
THUMB_BOXH = 116
ICON_SIZE = 44
_STEAM_ROOT = os.path.expanduser("~/.local/share/Steam")
_ART_EXTS = ("png", "jpg", "jpeg", "webp")
_THEME_DIRS = [
    os.path.expanduser("~/.local/share/icons/hicolor"),
    "/usr/share/icons/hicolor",
    os.path.expanduser("~/.local/share/flatpak/exports/share/icons/hicolor"),
    "/var/lib/flatpak/exports/share/icons/hicolor",
]

CACHE_DIR = os.environ.get("ALTTAB_CACHE_DIR", "/tmp/decky-alt-tab-cache")
os.makedirs(CACHE_DIR, exist_ok=True)

_ICON_CACHE = {}  # (appid, win) -> data_uri or None
_DATA_URI_CACHE = {}  # path -> (mtime, data_uri)
_BLACK_TS = {}  # (appid, win) -> timestamp when XGetImage was all-black
_SHORTCUT_ICONS = None
_GDK_PIXBUF = None


def _get_gdk_pixbuf():
    global _GDK_PIXBUF
    if _GDK_PIXBUF is None:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        _GDK_PIXBUF = GdkPixbuf
    return _GDK_PIXBUF


def warmup_pixbuf(log_fn):
    try:
        _get_gdk_pixbuf()
    except Exception as e:
        log_fn("pixbuf warmup failed:", e)


def _encode_pixbuf_uri(pb, fmt="png", quality=None):
    if quality is not None:
        ok, buf = pb.save_to_bufferv(fmt, ["quality"], [str(quality)])
    else:
        ok, buf = pb.save_to_bufferv(fmt, [], [])
    if not ok:
        raise RuntimeError(f"GdkPixbuf encode failed for {fmt}")
    mime = "image/jpeg" if fmt == "jpeg" else "image/png"
    return buf, f"data:{mime};base64,{base64.b64encode(buf).decode('ascii')}"


def _write_atomic(dst_path, data):
    tmp = dst_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dst_path)


def _read_cached_uri(path, mime):
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None, None
    hit = _DATA_URI_CACHE.get(path)
    if hit and hit[0] == mt:
        return hit[1], mt
    try:
        with open(path, "rb") as f:
            raw = f.read()
        uri = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        _DATA_URI_CACHE[path] = (mt, uri)
        return uri, mt
    except OSError:
        return None, None


def _load_shortcut_icons():
    global _SHORTCUT_ICONS
    if _SHORTCUT_ICONS is not None:
        return _SHORTCUT_ICONS
    paths = glob.glob(os.path.join(_STEAM_ROOT, "userdata/*/config/shortcuts.vdf"))
    if not paths:
        _SHORTCUT_ICONS = []
        return _SHORTCUT_ICONS
    try:
        with open(paths[0], "rb") as f:
            data = f.read()
    except OSError:
        _SHORTCUT_ICONS = []
        return _SHORTCUT_ICONS
    pos = 0

    def cstr():
        nonlocal pos
        end = data.index(b"\x00", pos)
        s = data[pos:end].decode("utf-8", "ignore")
        pos = end + 1
        return s

    def cint(fmt):
        nonlocal pos
        val = struct.unpack_from(fmt, data, pos)[0]
        pos += struct.calcsize(fmt)
        return val

    def parse_obj():
        nonlocal pos
        out = {}
        while True:
            t = data[pos]
            pos += 1
            if t == 8:
                break
            key = cstr()
            if t == 0:
                out[key] = parse_obj()
            elif t == 1:
                out[key] = cstr()
            elif t == 2:
                out[key] = cint("<i")
            elif t == 3:
                out[key] = cint("<f")
            elif t in (4, 6):
                out[key] = cint("<I")
            elif t == 7:
                out[key] = cint("<Q")
            elif t == 5:
                chars = []
                while True:
                    c = cint("<H")
                    if c == 0:
                        break
                    chars.append(c)
                out[key] = b"".join(struct.pack("<H", c) for c in chars).decode("utf-16-le", "ignore")
            else:
                raise ValueError(f"vdf type {t}")
        return out

    out = []
    try:
        apps = parse_obj().get("shortcuts", {})
        for e in apps.values():
            if isinstance(e, dict):
                out.append(((e.get("Exe") or "").strip('"'), e.get("icon") or "", e.get("AppName") or ""))
    except Exception:
        pass
    _SHORTCUT_ICONS = out
    return _SHORTCUT_ICONS


def _glob_steam_files(base_dir, stem):
    hits = []
    for ext in _ART_EXTS:
        hits.extend(glob.glob(os.path.join(base_dir, f"{stem}.{ext}")))
    return sorted(hits)


def _theme_icon_file(names):
    sizes = ["512x512", "256x256", "128x128", "64x64", "48x48", "scalable"]
    exts = [".png", ".svg", ".jpg", ".jpeg", ".xpm"]
    for base in _THEME_DIRS:
        for name in names:
            for sz in sizes:
                for ext in exts:
                    p = os.path.join(base, sz, "apps", name + ext)
                    if os.path.exists(p):
                        return p
            for p in sorted(glob.glob(os.path.join(base, "*", "apps", name + ".*"))):
                if os.path.splitext(p)[1].lower() in exts:
                    return p
    return None


def _trim_and_scale_pixbuf(pb, target):
    GdkPixbuf = _get_gdk_pixbuf()
    try:
        if pb.get_n_channels() >= 4 and pb.get_has_alpha():
            w, h = pb.get_width(), pb.get_height()
            pxb, rs, chn = pb.get_pixels(), pb.get_rowstride(), pb.get_n_channels()
            minx, miny, maxx, maxy = w, h, -1, -1
            for yy in range(h):
                row = yy * rs
                for xx in range(w):
                    if pxb[row + xx * chn + 3] > 0:
                        if xx < minx:
                            minx = xx
                        if xx > maxx:
                            maxx = xx
                        if yy < miny:
                            miny = yy
                        if yy > maxy:
                            maxy = yy
            if maxx >= minx and maxy >= miny:
                pb = pb.new_subpixbuf(minx, miny, maxx - minx + 1, maxy - miny + 1)
    except Exception:
        pass
    w, h = pb.get_width(), pb.get_height()
    if max(w, h) > target:
        s = target / max(w, h)
        pb = pb.scale_simple(max(1, round(w * s)), max(1, round(h * s)), GdkPixbuf.InterpType.BILINEAR)
    return pb


def _file_icon_to_png_uri(src):
    GdkPixbuf = _get_gdk_pixbuf()
    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(src, 128, 128, True)
    pb = _trim_and_scale_pixbuf(pb, ICON_SIZE)
    _, uri = _encode_pixbuf_uri(pb, "png")
    return uri


def _net_wm_icon_to_png_uri(win):
    out = x11.xprop(["-id", win, "-format", "_NET_WM_ICON", "32x", "_NET_WM_ICON"], ":1", timeout=10)
    if "=" not in out:
        return None
    nums = [int(x, 16) for x in out.split("=", 1)[1].replace(",", " ").split()]
    if len(nums) < 3:
        return None
    w, h = nums[0], nums[1]
    px = nums[2:2 + w * h]
    if w <= 0 or h <= 0 or len(px) < w * h:
        return None
    rgba = bytearray(w * h * 4)
    di = 0
    for p in px:
        rgba[di] = (p >> 16) & 0xFF
        rgba[di + 1] = (p >> 8) & 0xFF
        rgba[di + 2] = p & 0xFF
        rgba[di + 3] = (p >> 24) & 0xFF
        di += 4
    GdkPixbuf = _get_gdk_pixbuf()
    pb = GdkPixbuf.Pixbuf.new_from_data(bytes(rgba), GdkPixbuf.Colorspace.RGB, True, 8, w, h, w * 4)
    pb = _trim_and_scale_pixbuf(pb, ICON_SIZE)
    _, uri = _encode_pixbuf_uri(pb, "png")
    return uri


def fetch_icon_data_uri(appid, win, classes=(), pid=None, log_fn=None):
    """Resolve app icon using the 5-step v0.2.5 order, returned as PNG data URI."""
    key = (appid, win)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    uri = None
    # 1) _NET_WM_ICON
    try:
        uri = _net_wm_icon_to_png_uri(win)
    except Exception as e:
        if log_fn:
            log_fn("icon _NET_WM_ICON fail", appid, e)
    # 2) Steam librarycache PNG
    if uri is None:
        cand = os.path.join(_STEAM_ROOT, f"appcache/librarycache/{appid}.png")
        if os.path.exists(cand):
            try:
                uri = _file_icon_to_png_uri(cand)
            except Exception:
                pass
    # 3) Custom SteamGridDB icon
    if uri is None:
        grid_icons = _glob_steam_files(os.path.join(_STEAM_ROOT, "userdata", "*", "config", "grid"), f"{appid}_icon")
        if grid_icons:
            try:
                uri = _file_icon_to_png_uri(grid_icons[0])
            except Exception:
                pass
    # 4) Freedesktop icon theme by WM_CLASS
    if uri is None and classes:
        src = _theme_icon_file(list(classes))
        if src:
            try:
                uri = _file_icon_to_png_uri(src)
            except Exception:
                pass
    # 5) shortcuts.vdf matched by process exe / cmdline
    if uri is None and pid:
        cands = []
        try:
            cands.append(os.readlink(f"/proc/{pid}/exe"))
        except OSError:
            pass
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cands += [c.decode("utf-8", "ignore") for c in f.read().split(b"\x00") if c]
        except OSError:
            pass
        for exe, icon, _name in _load_shortcut_icons():
            if not icon or not exe:
                continue
            if any(c == exe or c.endswith(exe) or exe.endswith(c) for c in cands if c):
                src = icon if icon.startswith("/") else _theme_icon_file([icon])
                if src and os.path.exists(src):
                    try:
                        uri = _file_icon_to_png_uri(src)
                        break
                    except Exception:
                        pass
    _ICON_CACHE[key] = uri
    return uri


def _find_steam_art(appid):
    grid_dir = os.path.join(_STEAM_ROOT, "userdata", "*", "config", "grid")
    for stem in (appid, f"{appid}_hero"):
        hits = _glob_steam_files(grid_dir, stem)
        if hits:
            return hits[0]
    lc_dir = os.path.join(_STEAM_ROOT, "appcache", "librarycache", appid)
    for stem in ("library_header", "header", "library_hero"):
        for pat in (os.path.join(lc_dir, "*"), lc_dir):
            hits = _glob_steam_files(pat, stem)
            if hits:
                return hits[0]
    return None


def _thumb_path(appid, win=None):
    name = f"thumb_{appid}_{win}.jpg" if win else f"thumb_{appid}.jpg"
    return os.path.join(CACHE_DIR, name)


def get_cached_thumb_uri(appid, thumb_ttl, win=None):
    """Return (data_uri_or_None, is_fresh) for cached JPEG q80 window snapshot."""
    path = _thumb_path(appid, win)
    uri, mt = _read_cached_uri(path, "image/jpeg")
    if uri is None:
        return None, False
    return uri, (thumb_ttl > 0 and (time.time() - mt) < thumb_ttl)


def get_steam_art_uri(appid, log_fn=None):
    """Return local Steam/SteamGridDB horizontal artwork encoded as JPEG q80 data URI."""
    src = _find_steam_art(appid)
    if not src:
        return None
    dst = os.path.join(CACHE_DIR, f"art_{appid}.jpg")
    try:
        if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
            uri, _ = _read_cached_uri(dst, "image/jpeg")
            if uri:
                return uri
        GdkPixbuf = _get_gdk_pixbuf()
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(src, THUMB_BOXW, THUMB_BOXH, True)
        buf, uri = _encode_pixbuf_uri(pb, "jpeg", quality=80)
        _write_atomic(dst, buf)
        _DATA_URI_CACHE[dst] = (os.path.getmtime(dst), uri)
        return uri
    except Exception as e:
        if log_fn:
            log_fn("steam art fail", appid, src, e)
        return None


def is_black_suppressed(appid, win, thumb_ttl):
    ts = _BLACK_TS.get((appid, win), 0.0)
    return ts > 0.0 and (time.time() - ts) < max(thumb_ttl, 60)


def capture_thumb_uri(appid, win, log_fn=None):
    """Capture a window snapshot on :1, encode as JPEG q80, save atomically, return data URI."""
    try:
        captured = x11.capture_window_rgb(win, THUMB_BOXW, THUMB_BOXH)
        if captured is None:
            _BLACK_TS[(appid, win)] = time.time()
            return None
        tw, th, rgb = captured
        _BLACK_TS.pop((appid, win), None)
        GdkPixbuf = _get_gdk_pixbuf()
        pb = GdkPixbuf.Pixbuf.new_from_data(rgb, GdkPixbuf.Colorspace.RGB, False, 8, tw, th, tw * 3)
        buf, uri = _encode_pixbuf_uri(pb, "jpeg", quality=80)
        dst = _thumb_path(appid, win)
        _write_atomic(dst, buf)
        _DATA_URI_CACHE[dst] = (os.path.getmtime(dst), uri)
        return uri
    except Exception as e:
        if log_fn:
            log_fn("capture_thumb fail", appid, win, e)
        return None


class ThumbRefresher:
    """Single-flight background worker refreshing stale/missing window thumbnails."""

    def __init__(self, on_ready, log_fn):
        self._on_ready = on_ready
        self._log = log_fn
        self._lock = threading.Lock()
        self._running = False
        self._next = None

    def schedule(self, session_id, jobs):
        if not jobs:
            return
        with self._lock:
            self._next = (session_id, list(jobs))
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            with self._lock:
                item = self._next
                self._next = None
                if item is None:
                    self._running = False
                    return
            session_id, jobs = item
            for appid, win in jobs:
                with self._lock:
                    if self._next is not None and self._next[0] != session_id:
                        break
                uri = capture_thumb_uri(appid, win, self._log)
                if uri:
                    self._on_ready(session_id, appid, win, uri)
