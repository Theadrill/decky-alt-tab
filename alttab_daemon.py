#!/usr/bin/env python3
"""Alt+Tab switcher for SteamOS Game Mode (prototype daemon).

Mechanism (proven on-device):
- Our own fullscreen X11 window on DISPLAY :1 carries STEAM_GAME=777001,
  so gamescope lists it as a focusable app.
- Normally it is mapped but never painted (its appid is absent from
  GAMESCOPECTRL_BASELAYER_APPID on DISPLAY :0).
- Alt+Tab (seen via evdev, listen-only): prepend 777001 to BASELAYER ->
  gamescope paints OUR window. Tab cycles, release Alt commits by
  writing the chosen appid first, then restoring the rest.
- Super tap: sticky version of the switcher (Enter commits, Esc cancels).
- Middle mouse button held (MIDDLE_HOLD_S): same sticky switcher,
  opened while the button is still down (listen-only, like touch).
"""
import base64
import ctypes
import fcntl
import glob
import http.client
import json
import math
import os
import queue
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import datetime
import urllib.parse

os.environ['DISPLAY'] = ':1'
APPID = '777001'
LOG_PATH = os.environ.get('ALTTAB_LOG', '/tmp/opencode/alttab-daemon.log')
# Touch edge gesture: off | bottom | top | corners-swipe | corners-tap
GESTURE_MODE = os.environ.get('ALTTAB_GESTURE', 'off').lower()
# Travel (px) the finger must move inside the activation area before
# firing (vertical for bottom/top, Manhattan-inward for corners).
# Fixed by design: the user-facing tuning knob is the size of the
# activation area itself (ALTTAB_ZONE_PX, menu slider) — a taller
# area is easier to trigger from, a shorter one demands the finger
# start closer to the edge.
TRAVEL_PX = 20
try:
    ZONE_PX = max(40, min(400, int(os.environ.get('ALTTAB_ZONE_PX', '50'))))
except Exception:
    ZONE_PX = 50
# Width (px, centred) of the bottom/top activation strip where the
# gesture must start (ALTTAB_ZONE_W_PX, menu slider). Corner zones and
# the left/right menu strips keep using ZONE_PX as their thickness.
try:
    ZONE_W_PX = max(40, min(1280, int(os.environ.get('ALTTAB_ZONE_W_PX', '480'))))
except Exception:
    ZONE_W_PX = 480
# Edge swipes for the Steam menus: left-center -> Steam (main) menu,
# right-center -> Quick Access (Options) menu, invoked through the
# SteamUI MenuStore via CDP (no virtual gamepad involved).
MENU_GESTURES = os.environ.get('ALTTAB_MENU_GESTURES', '0') == '1'
# UI language for the switcher window drawn by this daemon
# (frontend reports the Steam client language via the backend).
LANG = 'pt' if os.environ.get('ALTTAB_LANG', 'en').lower().startswith('pt') else 'en'
# Info footer ("widget bar") fixed to the bottom of the screen:
# date/time on the left, battery level on the right. Touch-sized
# per the usual tablet guidelines (Material: >=48px targets with
# >=8px spacing; Apple HIG: >=44px), scaled up ~15% for on-device
# comparison: a 64px-tall bar whose widget targets are 64px wide
# and full-height, 10px apart, with 28px screen-edge margins.
FOOTER = os.environ.get('ALTTAB_FOOTER', '1') == '1'
FOOTER_H = 64
# Canvas size in pixels: the real output size, read from Tk once
# the root exists and refreshed on hotplug resize (poll_events).
# Defaults match the Deck panel; docked outputs report other
# sizes (e.g. 1280x720), where drawing to a fixed 1280x800 canvas
# clips the bottom footer bar off-screen.
SCREEN_W = 1280
SCREEN_H = 800
# Re-fronting a stolen switcher session (Steam took the front)
# is DISABLED by default (ALTTAB_REFRONT=1 re-enables): forcing
# our fake app back to the front every second fought Steam's own
# fronting (launches, toasts) in a strobe loop that froze the UI.
# Code kept intact for the one fall-back case (volume OSD steal
# if OSD suppression ever breaks). With it off, a persistent
# steal silently closes the session instead (see mru_thread) --
# no baselayer writes at all on give-up.
REFRONT_ENABLED = os.environ.get('ALTTAB_REFRONT', '0') == '1'
# Built-in color theme for the switcher window only: 'steam'
# follows the Steam/CSS-Loader palette sampled over CDP (default);
# a preset name selects a built-in palette. THEME_OVERRIDE decides
# whether the preset wins over the sampled external palette.
THEME_MODE = os.environ.get('ALTTAB_THEME', 'steam').lower()
THEME_OVERRIDE = os.environ.get('ALTTAB_THEME_OVERRIDE', '1') == '1'
STR = {
    'en': {'title': 'Switch window', 'hint_alt': '  (release Alt to switch)',
           'hint_sticky': '  (Enter confirms, Esc cancels)',
           'hint_touch': '  (tap an app to switch)', 'empty': '(no windows)',
           'bt_connected': 'Connected', 'bt_paired': 'Paired',
           'bt_connecting': 'Connecting…', 'bt_disconnecting': 'Disconnecting…',
           'bt_new_device': 'Connect new device',
           'vol_no_apps': '(no apps playing)', 'vol_back': 'Back',
           'wifi_saved': 'Saved', 'wifi_none': '(no saved networks)',
           'wifi_new': 'Find new networks',
           'bt_none': '(no paired devices)', 'bt_on': 'On', 'bt_off': 'Off',
           'bt_more': '+%d more',
           'cal_months': ['January', 'February', 'March', 'April',
                          'May', 'June', 'July', 'August',
                          'September', 'October', 'November', 'December'],
           'cal_wd2': ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'],
           'cal_wd_full': ['Sunday', 'Monday', 'Tuesday', 'Wednesday',
                           'Thursday', 'Friday', 'Saturday'],
           'wd': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
           'mon': ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                   'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']},
    'pt': {'title': 'Alternar janela', 'hint_alt': '  (solte o Alt para trocar)',
           'hint_sticky': '  (Enter confirma, Esc cancela)',
           'hint_touch': '  (toque em um app para trocar)', 'empty': '(nenhuma janela)',
           'bt_connected': 'Conectado', 'bt_paired': 'Pareado',
           'bt_connecting': 'Conectando…', 'bt_disconnecting': 'Desconectando…',
           'bt_new_device': 'Conectar novo dispositivo',
           'vol_no_apps': '(nenhum app tocando)', 'vol_back': 'Voltar',
           'wifi_saved': 'Salva', 'wifi_none': '(nenhuma rede salva)',
           'wifi_new': 'Procurar novas redes',
           'bt_none': '(nenhum dispositivo pareado)', 'bt_on': 'Ligado', 'bt_off': 'Desligado',
           'bt_more': '+%d mais',
           'cal_months': ['janeiro', 'fevereiro', 'março', 'abril',
                          'maio', 'junho', 'julho', 'agosto',
                          'setembro', 'outubro', 'novembro', 'dezembro'],
           'cal_wd2': ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'],
           'cal_wd_full': ['domingo', 'segunda-feira', 'terça-feira',
                           'quarta-feira', 'quinta-feira', 'sexta-feira',
                           'sábado'],
           'wd': ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom'],
           'mon': ['jan', 'fev', 'mar', 'abr', 'mai', 'jun',
                   'jul', 'ago', 'set', 'out', 'nov', 'dez']},
}[LANG]

logf = open(LOG_PATH, 'a', buffering=1)
def log(*a):
    print(*a, file=logf, flush=True)
    print(*a, flush=True)

_lock_f = None

def _acquire_single_instance():
    """One daemon at a time, via flock on alttab-daemon.lock next
    to the log file. A leftover daemon from a previous loader
    generation (orphaned when its backend died without stopping
    it) would otherwise process the same keyboard/touch events
    as the new instance and fight over the baselayer. If the
    lock is held, ask the holder to exit (SIGTERM runs its
    cleanup) and take over."""
    global _lock_f
    lock_path = os.path.join(os.path.dirname(os.path.abspath(LOG_PATH)), 'alttab-daemon.lock')
    _lock_f = open(lock_path, 'a+')
    def _try():
        try:
            fcntl.flock(_lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False
    def _stamp():
        _lock_f.seek(0)
        _lock_f.truncate()
        _lock_f.write(str(os.getpid()))
        _lock_f.flush()
    if _try():
        _stamp()
        return
    try:
        _lock_f.seek(0)
        old_pid = int(_lock_f.read().strip() or 0)
    except Exception:
        old_pid = 0
    log('single-instance lock held by pid', old_pid, '- terminating it and taking over')
    if old_pid and old_pid != os.getpid():
        try:
            os.kill(old_pid, signal.SIGTERM)
        except Exception:
            pass
    for _ in range(30):
        time.sleep(0.1)
        if _try():
            _stamp()
            log('single-instance lock taken over from pid', old_pid)
            return
    log('single-instance lock unavailable; exiting')
    sys.exit(0)

_acquire_single_instance()

# ---------------- X11 direct (libX11) with xprop fallback ----------------
_XLIB_LOCK = threading.Lock()
_XLIB = None
_X11_ERR_HANDLER = None
_DPY = {':0': None, ':1': None}
_DPY_LOCK = {':0': threading.Lock(), ':1': threading.Lock()}
_ATOM_CACHE = {}  # (disp, name) -> Atom
_XA_CARDINAL = 6
_PROP_MODE_REPLACE = 0
_PROPERTY_CHANGE_MASK = 0x400000
_PROPERTY_NOTIFY = 28

class _XPropertyEvent(ctypes.Structure):
    _fields_ = [
        ('type', ctypes.c_int),
        ('serial', ctypes.c_ulong),
        ('send_event', ctypes.c_int),
        ('display', ctypes.c_void_p),
        ('window', ctypes.c_ulong),
        ('atom', ctypes.c_ulong),
        ('time', ctypes.c_ulong),
        ('state', ctypes.c_int),
    ]

class _XEvent(ctypes.Union):
    _fields_ = [
        ('type', ctypes.c_int),
        ('xproperty', _XPropertyEvent),
        ('pad', ctypes.c_long * 24),
    ]

class _XImage(ctypes.Structure):
    _fields_ = [
        ('width', ctypes.c_int),
        ('height', ctypes.c_int),
        ('xoffset', ctypes.c_int),
        ('format', ctypes.c_int),
        ('data', ctypes.c_void_p),
        ('byte_order', ctypes.c_int),
        ('bitmap_unit', ctypes.c_int),
        ('bitmap_bit_order', ctypes.c_int),
        ('bitmap_pad', ctypes.c_int),
        ('depth', ctypes.c_int),
        ('bytes_per_line', ctypes.c_int),
        ('bits_per_pixel', ctypes.c_int),
        ('red_mask', ctypes.c_ulong),
        ('green_mask', ctypes.c_ulong),
        ('blue_mask', ctypes.c_ulong),
    ]

def _xlib():
    global _XLIB, _X11_ERR_HANDLER
    if _XLIB is not None:
        return _XLIB
    with _XLIB_LOCK:
        if _XLIB is not None:
            return _XLIB
        lib = ctypes.CDLL('libX11.so.6')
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
        ERRF = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        _X11_ERR_HANDLER = ERRF(lambda d, e: 0)
        lib.XSetErrorHandler(ctypes.cast(_X11_ERR_HANDLER, ctypes.c_void_p))
        _XLIB = lib
        return _XLIB

def _x11_open(lib, disp):
    dpy = lib.XOpenDisplay(disp.encode('ascii'))
    if not dpy:
        raise RuntimeError('XOpenDisplay %s failed' % disp)
    return dpy

def _x11_atom(lib, dpy, disp, name):
    key = (disp, name)
    atom = _ATOM_CACHE.get(key)
    if not atom:
        atom = lib.XInternAtom(dpy, name.encode('ascii'), 0)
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

def _x11_get_cardinals(prop_name, disp=':0'):
    lib = _xlib()
    lock = _DPY_LOCK[disp]
    with lock:
        for attempt in range(2):
            dpy = _DPY[disp]
            if not dpy:
                dpy = _x11_open(lib, disp)
                _DPY[disp] = dpy
            root = lib.XDefaultRootWindow(dpy)
            atom = _x11_atom(lib, dpy, disp, prop_name)
            if not atom:
                raise RuntimeError('XInternAtom %s failed' % prop_name)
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
    raise RuntimeError('XGetWindowProperty %s failed' % prop_name)

def _x11_set_cardinals(prop_name, appids, disp=':0'):
    lib = _xlib()
    vals = [int(a) & 0xFFFFFFFF for a in appids]
    n = len(vals)
    arr = (ctypes.c_ulong * max(1, n))(*vals) if n else None
    lock = _DPY_LOCK[disp]
    with lock:
        dpy = _DPY[disp]
        if not dpy:
            dpy = _x11_open(lib, disp)
            _DPY[disp] = dpy
        root = lib.XDefaultRootWindow(dpy)
        atom = _x11_atom(lib, dpy, disp, prop_name)
        if not atom:
            raise RuntimeError('XInternAtom %s failed' % prop_name)
        lib.XChangeProperty(
            dpy, root, atom, _XA_CARDINAL, 32, _PROP_MODE_REPLACE,
            ctypes.cast(arr, ctypes.c_void_p) if arr is not None else None, n,
        )
        lib.XFlush(dpy)

def _x11_get_text_prop(win, prop_name, disp=':1'):
    lib = _xlib()
    wid = int(win)
    lock = _DPY_LOCK[disp]
    with lock:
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
                return b''
            return ctypes.string_at(prop.value, nitems.value)
        finally:
            if prop.value:
                lib.XFree(prop)

def xprop(args, disp, timeout=8):
    try:
        r = subprocess.run(['xprop'] + args, env={**os.environ, 'DISPLAY': disp},
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception as e:
        return ''

def read_cardinal_root(prop, disp=':0'):
    try:
        return _x11_get_cardinals(prop, disp)
    except Exception:
        out = xprop(['-root', prop], disp)
        if '=' not in out:
            return []
        return [x.strip() for x in out.split('=', 1)[1].split(',') if x.strip()]

def set_baselayer(appids):
    try:
        _x11_set_cardinals('GAMESCOPECTRL_BASELAYER_APPID', appids, ':0')
    except Exception:
        val = ', '.join(appids)
        xprop(['-root', '-f', 'GAMESCOPECTRL_BASELAYER_APPID', '32c',
               '-set', 'GAMESCOPECTRL_BASELAYER_APPID', val], ':0')

def focused_app():
    v = read_cardinal_root('GAMESCOPE_FOCUSED_APP')
    return v[0] if v else None

# ---------------- evdev ----------------
from evdev import InputDevice, ecodes

KEYS = {
    'LALT': ecodes.KEY_LEFTALT, 'RALT': ecodes.KEY_RIGHTALT,
    'TAB': ecodes.KEY_TAB, 'ESC': ecodes.KEY_ESC, 'ENTER': ecodes.KEY_ENTER,
    'UP': ecodes.KEY_UP, 'DOWN': ecodes.KEY_DOWN, 'LEFT': ecodes.KEY_LEFT,
    'RIGHT': ecodes.KEY_RIGHT,
    'LSHIFT': ecodes.KEY_LEFTSHIFT, 'RSHIFT': ecodes.KEY_RIGHTSHIFT,
    'LMETA': ecodes.KEY_LEFTMETA, 'RMETA': ecodes.KEY_RIGHTMETA,
}
REV = {v: k for k, v in KEYS.items()}
ev_queue = queue.Queue()

def evdev_worker(path, seen=None):
    # `seen` is the supervisor's set of already-started paths. It is
    # cleaned up on exit so a device that disconnects/reconnects
    # (Bluetooth sleep, battery swap) on the same node path gets a
    # fresh worker instead of being skipped forever.
    try:
        real = os.path.realpath(path)
    except Exception:
        real = path
    dev_name = None
    try:
        try:
            dev = InputDevice(path)
        except Exception as e:
            log('evdev open fail', path, e)
            return
        dev_name = dev.name
        log('evdev listening:', path, dev_name)
        try:
            for ev in dev.read_loop():
                if ev.type == ecodes.EV_KEY:
                    ts = ev.timestamp()
                    if ev.code in REV:
                        if ev.value != 2:
                            log('ev', dev_name[:24], REV[ev.code], ev.value)
                        ev_queue.put((dev_name, REV[ev.code], ev.value, ts))  # 1 press, 2 repeat, 0 release
                    elif ev.value == 1:
                        # Unlisted key (letters, F-keys...): only matters as
                        # "another key was pressed" while Meta is held, so a
                        # Meta+key chord (e.g. Fn+F5 on compact keyboards,
                        # whose Fn emits LMETA) is not mistaken for a lone
                        # Super tap. Silent unless Meta is down (no log spam
                        # while typing).
                        if meta_down_at is not None:
                            log('ev', dev_name[:24], 'OTHER:' + ecodes.KEY.get(ev.code, str(ev.code)))
                        ev_queue.put((dev_name, 'OTHER', 1, ts))
        except Exception as e:
            log('evdev loop end', path, e)
    finally:
        if dev_name is not None:
            ev_queue.put((dev_name, 'DEV_DISCONNECT', 0, time.time()))
        if seen is not None:
            seen.discard(path)
            seen.discard(real)

def is_mouse(path):
    try:
        dev = InputDevice(path)
        caps = dev.capabilities().get(ecodes.EV_KEY, [])
        dev.close()
        return (ecodes.BTN_LEFT in caps and ecodes.BTN_MIDDLE in caps
                and ecodes.KEY_TAB not in caps)
    except Exception:
        return False

def mouse_worker(path, seen=None):
    # Listen-only (no grab): forwards middle-button press/release
    # as 'MMID' events; everything else keeps flowing to the app.
    try:
        real = os.path.realpath(path)
    except Exception:
        real = path
    try:
        try:
            dev = InputDevice(path)
        except Exception as e:
            log('mouse open fail', path, e)
            return
        log('mouse listening:', path, dev.name)
        try:
            for ev in dev.read_loop():
                if ev.type == ecodes.EV_KEY and ev.code == ecodes.BTN_MIDDLE:
                    log('ev', dev.name[:24], 'MMID', ev.value)
                    ev_queue.put((dev.name, 'MMID', ev.value, ev.timestamp()))
        except Exception as e:
            log('mouse loop end', path, e)
    finally:
        if seen is not None:
            seen.discard(path)
            seen.discard(real)

def is_keyboard(path):
    try:
        dev = InputDevice(path)
        caps = dev.capabilities().get(ecodes.EV_KEY, [])
        dev.close()
        return ecodes.KEY_TAB in caps and ecodes.KEY_LEFTALT in caps
    except Exception:
        return False

def _scan_evdev_devices(seen):
    candidates = sorted(glob.glob('/dev/input/by-id/*event-kbd*')) + \
                 sorted(glob.glob('/dev/input/event[0-9]*'))
    for path in candidates:
        if path in seen:
            continue
        # resolve symlinks to avoid double-opening the same node
        try:
            real = os.path.realpath(path)
        except Exception:
            real = path
        if real in seen:
            continue
        if is_keyboard(path):
            seen.add(path)
            seen.add(real)
            threading.Thread(target=evdev_worker, args=(path, seen), daemon=True).start()
        elif is_mouse(path):
            seen.add(path)
            seen.add(real)
            threading.Thread(target=mouse_worker, args=(path, seen), daemon=True).start()

def _is_input_uevent(data):
    return b'SUBSYSTEM=input' in data and (b'ACTION=add' in data or b'ACTION=change' in data)

def evdev_supervisor():
    seen = set()
    _scan_evdev_devices(seen)
    nl = None
    try:
        # NETLINK_KOBJECT_UEVENT (15), group 2 (UDEV): fires AFTER udev
        # finishes setting GROUP="deck" permissions on /dev/input/event*.
        # Fall back to group 1 (KERNEL) if group 2 cannot be bound.
        nl = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15)
        try:
            nl.bind((0, 2))
        except Exception:
            nl.bind((0, 1))
    except Exception as e:
        log('evdev netlink unavailable, falling back to poll:', e)
        if nl is not None:
            try:
                nl.close()
            except Exception:
                pass
            nl = None
    while True:
        if nl is None:
            time.sleep(2)
            _scan_evdev_devices(seen)
            continue
        try:
            rlist, _, _ = select.select([nl], [], [], 30.0)
            if rlist:
                need_scan = False
                # Drain any burst of queued uevents before scanning once.
                while True:
                    data = nl.recv(4096)
                    if _is_input_uevent(data):
                        need_scan = True
                    r2, _, _ = select.select([nl], [], [], 0.0)
                    if not r2:
                        break
                if need_scan:
                    time.sleep(0.05)  # let udev finish creating node / perms
                    _scan_evdev_devices(seen)
            else:
                _scan_evdev_devices(seen)  # 30s safety rescan
        except Exception as e:
            log('evdev netlink loop error:', e)
            time.sleep(2)
            _scan_evdev_devices(seen)

# ---------------- touchscreen edge gestures ----------------
# Read-only evdev (no grab) on the multitouch node: the same touch
# still reaches the app underneath until gamescope paints our window,
# whereupon the rest of that contact is dropped by gamescope (it was
# begun on the previous surface). Screen mapping measured on the
# FTS3528: sx from ABS_MT_POSITION_Y (0..1280), sy from ABS_MT_POSITION_X
# inverted (0..800). The node is discovered by MT capabilities, never
# by number (event numbers differ between boots).

def touchscreen_name(path):
    """Device name if this node is a multitouch touchscreen, else None."""
    try:
        dev = InputDevice(path)
        try:
            # absinfo() raises for unsupported axes (capabilities()
            # returns (code, AbsInfo) tuples for EV_ABS in this
            # python-evdev version, so test by probing instead).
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

def _center_band():
    """(left, right) of the centred horizontal activation strip."""
    left = (1280 - ZONE_W_PX) // 2
    return left, left + ZONE_W_PX

def gesture_zone(sx, sy):
    # ZONE_PX is the activation-area height in pixels from the relevant
    # edge(s); the bottom/top modes additionally require the centred
    # horizontal band (ZONE_W_PX wide) so vertical scrolls starting
    # mid-screen don't arm the gesture.
    lo, hi = _center_band()
    if GESTURE_MODE == 'bottom':
        return 'B' if (sy >= 800 - ZONE_PX and lo <= sx <= hi) else None
    if GESTURE_MODE == 'top':
        return 'T' if (sy < ZONE_PX and lo <= sx <= hi) else None
    if GESTURE_MODE in ('corners-swipe', 'corners-tap'):
        cx = 'L' if sx < ZONE_PX else ('R' if sx > 1280 - ZONE_PX else None)
        cy = 'T' if sy < ZONE_PX else ('B' if sy > 800 - ZONE_PX else None)
        return (cx + cy) if (cx and cy) else None
    return None

def gesture_triggered(zone, start, sx, sy):
    x0, y0 = start
    if GESTURE_MODE == 'bottom':
        return (y0 - sy) >= TRAVEL_PX and abs(sx - x0) < 220
    if GESTURE_MODE == 'top':
        return (sy - y0) >= TRAVEL_PX and abs(sx - x0) < 220
    if GESTURE_MODE == 'corners-swipe':
        if zone == 'LT':
            inw = (sx - x0) + (sy - y0)
        elif zone == 'RB':
            inw = (x0 - sx) + (y0 - sy)
        elif zone == 'LB':
            inw = (sx - x0) + (y0 - sy)
        else:  # RT
            inw = (x0 - sx) + (sy - y0)
        return inw >= TRAVEL_PX
    return False

def menu_zone(sx, sy):
    # Edge strips for the Steam menus. Strip width is ZONE_PX (the
    # same menu slider as the switcher gesture): left/right-center
    # strips (middle of the screen vertically) for STEAM / Quick
    # Access, and a top-center strip (swipe down) for the Steam home
    # (main) menu.
    lo, hi = _center_band()
    if sy < ZONE_PX and lo <= sx <= hi:
        return 'MT'
    if not (300 <= sy <= 500):
        return None
    if sx < ZONE_PX:
        return 'ML'
    if sx > 1280 - ZONE_PX:
        return 'MR'
    return None

def _ws_send_frame(sock, opcode, payload):
    header = bytearray([0x80 | opcode])
    mask = os.urandom(4)
    ln = len(payload)
    if ln < 126:
        header.append(0x80 | ln)
    elif ln < 65536:
        header.append(0x80 | 126)
        header += struct.pack('!H', ln)
    else:
        header.append(0x80 | 127)
        header += struct.pack('!Q', ln)
    header += mask
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)

def _recv_exact(sock, n):
    buf = b''
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError('websocket closed')
        buf += chunk
    return buf

def _ws_recv_frame(sock):
    payload = bytearray()
    while True:
        h = _recv_exact(sock, 2)
        fin = h[0] & 0x80
        opcode = h[0] & 0x0f
        masked = h[1] & 0x80
        ln = h[1] & 0x7f
        if ln == 126:
            ln = struct.unpack('!H', _recv_exact(sock, 2))[0]
        elif ln == 127:
            ln = struct.unpack('!Q', _recv_exact(sock, 8))[0]
        mask = _recv_exact(sock, 4) if masked else None
        data = _recv_exact(sock, ln) if ln else b''
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 9:  # ping -> pong
            _ws_send_frame(sock, 0x8a, data)
            continue
        if opcode == 8:
            raise EOFError('websocket close frame')
        if opcode in (1, 2, 0):
            payload += data
            if fin:
                return bytes(payload)

def _cdp_target_wsurl(title_sub, timeout=5):
    """WebSocket URL of the first CDP page target whose title
    contains title_sub."""
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=timeout)
    conn.request('GET', '/json/list')
    resp = conn.getresponse()
    targets = json.loads(resp.read().decode('utf-8', 'ignore'))
    conn.close()
    for t in targets:
        if title_sub in (t.get('title') or '') and t.get('webSocketDebuggerUrl'):
            return t['webSocketDebuggerUrl']
    raise RuntimeError('CDP target %r not found' % title_sub)

def _cdp_connect(title_sub, timeout=5):
    """Open a minimal WebSocket connection to a CDP page target
    (system python3 has no websockets module)."""
    wsurl = _cdp_target_wsurl(title_sub, timeout)
    u = urllib.parse.urlparse(wsurl)
    path = u.path + (('?' + u.query) if u.query else '')
    sock = socket.create_connection((u.hostname, u.port or 8080), timeout=timeout)
    try:
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ('GET %s HTTP/1.1\r\nHost: %s:%s\r\nUpgrade: websocket\r\n'
               'Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n'
               'Sec-WebSocket-Version: 13\r\n\r\n') % (path, u.hostname, u.port or 8080, key)
        sock.sendall(req.encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise EOFError('websocket handshake closed')
            buf += chunk
        if b' 101 ' not in buf.split(b'\r\n', 1)[0]:
            raise RuntimeError('websocket handshake failed: %r' % buf[:80])
    except Exception:
        sock.close()
        raise
    return sock

class _CdpSession:
    """Request/response calls over one CDP WebSocket connection."""

    def __init__(self, sock):
        self.sock = sock
        self.mid = 0

    def call(self, method, params=None):
        self.mid += 1
        _ws_send_frame(self.sock, 0x81, json.dumps(
            {'id': self.mid, 'method': method, 'params': params or {}}).encode())
        while True:
            msg = json.loads(_ws_recv_frame(self.sock).decode('utf-8', 'ignore'))
            if msg.get('id') == self.mid:
                return msg.get('result', {})

    def evaluate(self, expr, by_value=True, await_promise=True):
        return self.call('Runtime.evaluate', {
            'expression': expr, 'returnByValue': by_value, 'awaitPromise': await_promise})

def _cdp_evaluate(expr, title_sub='SharedJSContext', timeout=5):
    """Evaluate JS in a CDP page target (matched by title substring)."""
    sock = _cdp_connect(title_sub, timeout)
    try:
        sess = _CdpSession(sock)
        sess.call('Runtime.enable')
        res = sess.evaluate(expr)
        return res.get('result', {}).get('value', json.dumps(res)[:200])
    finally:
        try:
            sock.close()
        except Exception:
            pass

def _notify_steam_running_app(appid):
    """Tell Steam's UI which app is now front, via the same
    SetRunningApp it calls when itself switches apps. Steam's
    MainRunningAppID (menu highlight, overlay composition, virtual
    keyboard) only follows Steam-initiated switches, so our
    baselayer writes otherwise leave it stale. Fire-and-forget in a
    worker: the CDP round-trip must never block the Tk thread, and
    a wedged webhelper must not delay the switch."""
    try:
        appid = int(appid)
    except (TypeError, ValueError):
        return
    if not appid or appid in (769, 413090, 413091, int(APPID)):
        return
    def worker():
        try:
            _cdp_evaluate('window.SteamUIStore && window.SteamUIStore.SetRunningApp(%d)' % appid,
                          timeout=1.5)
        except Exception as e:
            log('steam running-app notify failed:', e)
    threading.Thread(target=worker, daemon=True).start()

def _app_closable(appid):
    """Apps the close-X may target: never the Steam client itself
    (769 and its internal shell apps) nor our fake switcher app."""
    try:
        return int(appid) not in (769, 413090, 413091, int(APPID))
    except (TypeError, ValueError):
        return False

def _terminate_app(appid):
    """Close a running app exactly like the Steam menu's Exit Game:
    TerminateApp with the app's real 64-bit gameid, resolved from
    Steam's own appStore (regular games use the appid as gameid,
    non-Steam shortcuts a derived id). Fire-and-forget in a worker,
    same reasoning as the running-app notify."""
    try:
        appid = int(appid)
    except (TypeError, ValueError):
        return
    if not appid or not _app_closable(appid):
        return
    expr = ('(()=>{try{const a=(window.appStore&&window.appStore.allApps||[])'
            '.find(x=>x.appid===%d);if(!a)return "no appStore entry";'
            'const g=a.GetGameID();SteamClient.Apps.TerminateApp(g,false);'
            'return String(g);}catch(e){return "err "+e;}})()' % appid)
    def worker():
        try:
            log('terminate app', appid, '->', _cdp_evaluate(expr, timeout=2))
        except Exception as e:
            log('terminate app failed:', e)
    threading.Thread(target=worker, daemon=True).start()

def cdp_open_menu(which):
    ms = "window.SteamUIStore&&window.SteamUIStore.ActiveWindowInstance&&window.SteamUIStore.ActiveWindowInstance.MenuStore"
    if which == 'MAIN':
        expr = ("(()=>{const ms=%s; if(!ms||typeof ms.OpenMainMenu!=='function') return 'no-ms';"
                "ms.OpenMainMenu(); return 'ok';})()" % ms)
    elif which == 'HOME':
        # Steam home screen (the INÍCIO page): navigate the main
        # window instance to its Home route, like tapping INÍCIO in
        # the Steam menu.
        expr = ("(()=>{const m=window.SteamUIStore&&window.SteamUIStore.m_WindowStore&&window.SteamUIStore.m_WindowStore.MainWindowInstance;"
                "const nav=m&&m.Navigator; if(!nav||typeof nav.Home!=='function') return 'no-nav';"
                "try{nav.Home({});}catch(e){nav.Home({partnerEvent:{}});}"
                "return 'ok';})()")
    else:
        expr = ("(()=>{const ms=%s; if(!ms) return 'no-ms';"
                "if(typeof ms.OpenQuickAccessMenu==='function'){const tab=ms.m_eQuickAccessTab;"
                "ms.OpenQuickAccessMenu(typeof tab==='number'?tab:0,true); return 'ok tab='+tab;}"
                "if(typeof ms.OpenSideMenu==='function'){ms.OpenSideMenu(2); return 'ok side2';}"
                "return 'no-api';})()" % ms)
    try:
        log('menu gesture', which, '->', _cdp_evaluate(expr))
    except Exception as e:
        log('menu gesture', which, 'CDP fail:', e)

def _cdp_open_steam_settings(section):
    """Open one of Steam's own Settings pages. The Navigator's
    Settings route dispatch takes the section name as a string
    argument: nav.Settings('Bluetooth') -> /settings/bluetooth,
    nav.Settings('Internet') -> /settings/internet."""
    expr = ("(()=>{const m=window.SteamUIStore&&window.SteamUIStore.m_WindowStore&&"
            "window.SteamUIStore.m_WindowStore.MainWindowInstance;"
            "const nav=m&&m.Navigator; if(!nav||typeof nav.Settings!=='function') return 'no-nav';"
            "nav.Settings('%s'); return 'ok';})()" % section)
    try:
        log('open steam settings', section, '->', _cdp_evaluate(expr))
    except Exception as e:
        log('open steam settings', section, 'CDP fail:', e)

def cdp_open_bluetooth_settings():
    _cdp_open_steam_settings('Bluetooth')

def open_steam_bluetooth():
    """Button action from the BT panel: close the switcher
    session (restoring the previous baselayer), then navigate
    Steam itself to its Bluetooth settings page."""
    if session is not None:
        end_session(commit=False)
    threading.Thread(target=cdp_open_bluetooth_settings, daemon=True).start()

def open_steam_wifi():
    """Button action from the Wi-Fi panel: close the switcher
    session, then navigate Steam itself to its Internet
    settings page (scanning/joining new networks happens
    there, with the gamepad keyboard for passwords)."""
    if session is not None:
        end_session(commit=False)
    threading.Thread(target=_cdp_open_steam_settings, args=('Internet',),
                     daemon=True).start()

def open_steam_menu(which):
    """Side menu button tap: close our session (restoring the app
    that was front), then open the corresponding Steam menu — the
    same destinations as the edge-swipe menu gestures."""
    if session is not None:
        end_session(commit=False)
    threading.Thread(target=cdp_open_menu, args=(which,), daemon=True).start()

# ---------------- Steam theme palette ----------------
# The switcher follows the Steam client's CSS custom properties (the
# same variables Decky/CSS-Loader themes override: accent ramp,
# greyneutral surfaces, light text ramp), sampled from the Big
# Picture page over CDP and mapped onto our palette roles. Any
# missing/unparsable value falls back to the built-in palette, so
# without a custom theme nothing changes. Sampled fresh at every
# session open (short timeout, last-good fallback).
DEFAULT_PALETTE = {
    'bg': '#101216', 'panel': '#23262f', 'panel_edge': '#4a5064',
    'card': '#1d2027', 'card_sel': '#2c3140', 'card_edge': '#3a3f4d',
    'accent': '#6ea8ff', 'text_title': '#e8eaf0', 'text_name': '#c9cedb',
    'text_sel': '#ffffff', 'text_muted': '#8a90a3', 'sel_row': '#3b4a73',
}
_PALETTE_CACHE = {'ts': 0.0, 'pal': None, 'sig': None}

def _norm_color_alpha(v):
    """Parse a CSS color to (hex, alpha) or None."""
    if not v or not isinstance(v, str):
        return None
    v = v.strip().lower()
    named = {'white': ('#ffffff', 1.0), 'black': ('#000000', 1.0)}
    if v in named:
        return named[v]
    m = re.match(r'#([0-9a-f]{6})$', v)
    if m:
        return ('#' + m.group(1), 1.0)
    m = re.match(r'#([0-9a-f]{3})$', v)
    if m:
        return ('#' + ''.join(c * 2 for c in m.group(1)), 1.0)
    m = re.match(r'rgba?\(([^)]+)\)', v) or re.match(r'^(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?$', v)
    if m:
        try:
            parts = [p.strip() for p in m.group(1).split(',')]
            rgb = [max(0, min(255, int(float(p.rstrip('%'))))) for p in parts[:3]]
            a = 1.0
            if len(parts) > 3:
                a = float(parts[3].rstrip('%'))
                if parts[3].endswith('%'):
                    a /= 100.0
            return ('#%02x%02x%02x' % tuple(rgb), max(0.0, min(1.0, a)))
        except Exception:
            return None
    return None

def _norm_color(v):
    r = _norm_color_alpha(v)
    return r[0] if r else None

def _mix(c1, c2, t):
    # t = fraction of c1
    def rgb(c):
        return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
    a, b = rgb(c1), rgb(c2)
    return '#%02x%02x%02x' % tuple(round(a[i] * t + b[i] * (1 - t)) for i in range(3))

def _derive_tints(P):
    """Derived selection tints from accent + surfaces (shared by
    the sampled palette builder and the built-in presets)."""
    P['sel_row'] = _mix(P['accent'], P['panel'], 0.38)
    P['card_sel'] = _mix(P['accent'], P['card'], 0.25)
    return P

def _build_palette(vars, base=None):
    P = dict(base) if base else dict(DEFAULT_PALETTE)
    def take(key, *names):
        for n in names:
            c = _norm_color(vars.get(n))
            if c:
                P[key] = c
                return
    take('accent', '--virtualmenu-accent', '--color-accent-8', '--color-accent-9')
    take('panel', '--color-greyneutral-6')
    take('panel_edge', '--color-greyneutral-8')
    take('card', '--color-greyneutral-4')
    take('card_edge', '--color-greyneutral-7')
    take('bg', '--color-greyneutral-2')
    take('text_title', '--color-text-light-title')
    take('text_name', '--color-text-light-subtitle')
    take('text_muted', '--color-text-body-description')
    # Glass themes (e.g. Glass UI) don't touch the tokens above; they
    # define their own translucent colors. Tk can't do backdrop blur
    # or real alpha, so approximate: composite tint/fill/line over
    # the panel/background solids.
    glass = {}
    for role, varname in (('tint', '--glassui-tint'), ('fill', '--glassui-fill'),
                          ('fill_focus', '--glassui-fill-focus'), ('edge', '--glassui-edge'),
                          ('line', '--glassui-line'), ('highlight', '--glassui-highlight')):
        c = _norm_color_alpha(vars.get(varname))
        if c:
            glass[role] = c
    derived = True
    if glass:
        try:
            if 'tint' in glass:
                P['panel'] = _mix(glass['tint'][0], P['bg'], glass['tint'][1])
            if 'edge' in glass:
                P['panel_edge'] = _mix(glass['edge'][0], P['panel'], glass['edge'][1])
            if 'fill' in glass:
                P['card'] = _mix(glass['fill'][0], P['panel'], glass['fill'][1])
            if 'line' in glass:
                P['card_edge'] = _mix(glass['line'][0], P['panel'], glass['line'][1])
            if 'fill_focus' in glass:
                P['card_sel'] = _mix(glass['fill_focus'][0], P['panel'], glass['fill_focus'][1])
                P['sel_row'] = P['card_sel']
                derived = False
            P['accent'] = _mix('#ffffff', P['panel'], 0.65)
        except Exception:
            pass
    # Derived tints from accent + surfaces.
    if derived:
        try:
            _derive_tints(P)
        except Exception:
            pass
    return P

def _preset(bg, panel, panel_edge, card, card_edge, accent,
            text_title, text_name, text_sel, text_muted):
    P = {'bg': bg, 'panel': panel, 'panel_edge': panel_edge, 'card': card,
         'card_edge': card_edge, 'accent': accent, 'text_title': text_title,
         'text_name': text_name, 'text_sel': text_sel, 'text_muted': text_muted}
    return _derive_tints(P)

# Built-in themes for the switcher window only (the Steam UI itself
# is never recolored). 'midnight' is the built-in default palette.
PRESETS = {
    'midnight': dict(DEFAULT_PALETTE),
    'green': _preset('#0a1410', '#14231b', '#2e4a3a', '#101d16', '#274434',
                     '#3ddc84', '#eafff3', '#cfe8d8', '#ffffff', '#8fae9c'),
    'purple': _preset('#140f1e', '#221831', '#453058', '#1a1226', '#38264a',
                      '#a259ff', '#f5efff', '#ddd0f2', '#ffffff', '#a695c4'),
    'amber': _preset('#171006', '#261a0c', '#54401f', '#1f150a', '#423118',
                     '#ffb000', '#fff6e0', '#f2dfba', '#ffffff', '#bfae8e'),
    'contrast': _preset('#000000', '#0a0a0a', '#f5f5f5', '#050505', '#8a8a8a',
                        '#00e5ff', '#ffffff', '#f0f0f0', '#ffffff', '#c8c8c8'),
}

_PALETTE_EXPR = (
    "JSON.stringify((()=>{const cs=getComputedStyle(document.documentElement);"
    "const g=n=>cs.getPropertyValue(n).trim();return {"
    "'--virtualmenu-accent':g('--virtualmenu-accent'),"
    "'--color-accent-8':g('--color-accent-8'),'--color-accent-9':g('--color-accent-9'),"
    "'--color-greyneutral-2':g('--color-greyneutral-2'),"
    "'--color-greyneutral-4':g('--color-greyneutral-4'),"
    "'--color-greyneutral-6':g('--color-greyneutral-6'),"
    "'--color-greyneutral-7':g('--color-greyneutral-7'),"
    "'--color-greyneutral-8':g('--color-greyneutral-8'),"
    "'--color-text-light-title':g('--color-text-light-title'),"
    "'--color-text-light-subtitle':g('--color-text-light-subtitle'),"
    "'--color-text-body-description':g('--color-text-body-description'),"
    "'--glassui-tint':g('--glassui-tint'),'--glassui-fill':g('--glassui-fill'),"
    "'--glassui-fill-focus':g('--glassui-fill-focus'),'--glassui-edge':g('--glassui-edge'),"
    "'--glassui-line':g('--glassui-line'),'--glassui-highlight':g('--glassui-highlight')"
    "};})())"
)

_theme_refresh_running = False
_theme_redraw_needed = False

def _refresh_theme_worker(base):
    global _theme_refresh_running, _theme_redraw_needed
    try:
        raw = _cdp_evaluate(_PALETTE_EXPR, 'Big Picture', timeout=1.5)
        vars = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(vars, dict) or not vars:
            raise RuntimeError('empty palette vars')
        pal = _build_palette(vars, base=base)
        sig = tuple(sorted(pal.items()))
        changed = (sig != _PALETTE_CACHE['sig'])
        if changed:
            log('theme palette accent=%s panel=%s bg=%s text=%s' %
                (pal['accent'], pal['panel'], pal['bg'], pal['text_title']))
            _PALETTE_CACHE['sig'] = sig
        _PALETTE_CACHE['pal'] = pal
        if changed:
            _theme_redraw_needed = True
    except Exception as e:
        log('theme palette fetch failed, using %s:' %
            ('last good palette' if _PALETTE_CACHE['pal'] else 'defaults'), e)
    finally:
        _theme_refresh_running = False

def fetch_theme_palette():
    # Return the cached/base palette immediately so opening never waits
    # on a CDP round-trip; refresh asynchronously and redraw only if the
    # active Steam/CSS-Loader theme actually changed.
    global _theme_refresh_running
    base = PRESETS.get(THEME_MODE) if THEME_MODE in PRESETS else None
    if base is not None and THEME_OVERRIDE:
        # Built-in theme with overwrite on: external styles are
        # ignored entirely for this switcher.
        return dict(base)
    if not _theme_refresh_running:
        _theme_refresh_running = True
        threading.Thread(target=_refresh_theme_worker, args=(base,), daemon=True).start()
    return dict(_PALETTE_CACHE['pal']) if _PALETTE_CACHE['pal'] else (dict(base) if base else dict(DEFAULT_PALETTE))

def touch_worker(path, seen=None):
    try:
        dev = InputDevice(path)
    except Exception as e:
        log('touch open fail', path, e, '(needs read access: see README udev rule)')
        if seen is not None:
            seen.discard(path)
            try:
                seen.discard(os.path.realpath(path))
            except Exception:
                pass
        return
    log('touch listening:', path, dev.name, 'gesture=', GESTURE_MODE)
    try:
        max_x = dev.absinfo(ecodes.ABS_MT_POSITION_X).max or 800
        max_y = dev.absinfo(ecodes.ABS_MT_POSITION_Y).max or 1280
    except Exception:
        max_x, max_y = 800, 1280
    slots = {}
    cur_slot = 0
    try:
        for ev in dev.read_loop():
            if ev.type != ecodes.EV_ABS:
                continue
            if ev.code == ecodes.ABS_MT_SLOT:
                cur_slot = ev.value
            elif ev.code == ecodes.ABS_MT_TRACKING_ID:
                if ev.value >= 0:
                    slots[cur_slot] = {'t': time.time(), 'mtx': None, 'mty': None,
                                       'sx': None, 'sy': None, 'start': None,
                                       'zone': None, 'fired': False}
                else:
                    s = slots.pop(cur_slot, None)
                    if (s and GESTURE_MODE == 'corners-tap' and s['zone'] and not s['fired']
                            and s['sx'] is not None and time.time() - s['t'] < 0.35):
                        dx = abs(s['sx'] - s['start'][0])
                        dy = abs(s['sy'] - s['start'][1])
                        if dx + dy < 40:
                            s['fired'] = True
                            log('touch gesture corners-tap -> open switcher')
                            ev_queue.put((dev.name, 'TOUCH', 1, ev.timestamp()))
            elif ev.code in (ecodes.ABS_MT_POSITION_X, ecodes.ABS_MT_POSITION_Y):
                s = slots.get(cur_slot)
                if s is None:
                    continue
                if ev.code == ecodes.ABS_MT_POSITION_X:
                    s['mtx'] = ev.value
                else:
                    s['mty'] = ev.value
                if s['mtx'] is None or s['mty'] is None:
                    continue
                sx = round(s['mty'] * 1280 / max_y)
                sy = round((max_x - s['mtx']) * 800 / max_x)
                s['sx'], s['sy'] = sx, sy
                if s['start'] is None:
                    s['start'] = (sx, sy)
                    s['zone'] = gesture_zone(sx, sy)
                    if not s['zone'] and MENU_GESTURES:
                        s['zone'] = menu_zone(sx, sy)
                elif not s['fired'] and s['zone']:
                    x0, y0 = s['start']
                    if s['zone'] == 'MT':
                        if (sy - y0) >= TRAVEL_PX and abs(sx - x0) < 220:
                            s['fired'] = True
                            log('touch menu gesture MT -> HOME')
                            ev_queue.put((dev.name, 'MENU_HOME', 1, ev.timestamp()))
                    elif s['zone'] in ('ML', 'MR'):
                        horiz = (sx - x0) if s['zone'] == 'ML' else (x0 - sx)
                        if horiz >= TRAVEL_PX and abs(sy - y0) < 220:
                            s['fired'] = True
                            which = 'MAIN' if s['zone'] == 'ML' else 'QA'
                            log('touch menu gesture', s['zone'], '->', which)
                            ev_queue.put((dev.name, 'MENU_' + which, 1, ev.timestamp()))
                    elif gesture_triggered(s['zone'], s['start'], sx, sy):
                        s['fired'] = True
                        log('touch gesture', GESTURE_MODE, '-> open switcher')
                        ev_queue.put((dev.name, 'TOUCH', 1, ev.timestamp()))
    except Exception as e:
        log('touch loop end', path, e)
    if seen is not None:
        seen.discard(path)
        try:
            seen.discard(os.path.realpath(path))
        except Exception:
            pass

def touch_supervisor():
    if GESTURE_MODE == 'off' and not MENU_GESTURES:
        return
    seen = set()
    while True:
        cands = []
        for path in sorted(glob.glob('/dev/input/event[0-9]*')):
            try:
                real = os.path.realpath(path)
            except Exception:
                real = path
            if path in seen or real in seen:
                continue
            name = touchscreen_name(path)
            if name:
                cands.append((path, real, name))
        # The FTS3528 HID exposes a second "... UNKNOWN" node with the
        # same MT caps; prefer the real touchscreen node when present.
        # Mark every candidate seen so lesser nodes don't get started
        # as fallbacks on the next scan.
        cands.sort(key=lambda c: ('UNKNOWN' in c[2], c[0]))
        for path, real, _name in cands:
            seen.add(path)
            seen.add(real)
        for path, _real, _name in cands[:1]:
            threading.Thread(target=touch_worker, args=(path, seen), daemon=True).start()
        time.sleep(5)

# ---------------- MRU tracker ----------------
mru = []          # appids, most recent first (excluding ours)
mru_lock = threading.Lock()

def mru_push(appid):
    if not appid or appid == APPID:
        return
    with mru_lock:
        if appid in mru:
            mru.remove(appid)
        mru.insert(0, appid)

def mru_snapshot():
    with mru_lock:
        return list(mru)

def _volume_panel_active():
    """True while the user is adjusting volume (panel open, a
    master drag, or a per-app drag inside the popup). Steam's
    volume OSD covering us is expected then, not a steal to
    give up or fight: the session must survive underneath so
    adjustment (audible via the live sends) can continue.
    Globals are defined further down; resolved at call time."""
    return bool(volume_open or _vol_drag or _vol_drag_app is not None)

def _refight_switcher():
    """Write our fake app back to the front of the baselayer.
    Captures the session first: the Tk thread may end it at any
    moment, and a stale/no session must never be re-fronted.
    Returns True if the write happened."""
    sess = session
    if sess is None:
        return False
    set_baselayer([APPID] + [a for a in sess.saved if a != APPID])
    return True

def mru_thread():
    global _focus_stolen, _vol_drag, _steal_giveup
    last = None
    last_sess = None
    seen_self = False
    skip_read = False
    cur = None
    stolen_since = None
    hold_logged = False
    refight_done = False
    was_volume_active = False
    # Dedicated :0 Display* so PropertyChangeMask + select() never
    # contend with the Tk thread's :0 connection. Falls back to
    # focused_app() + sleep(0.25) if direct X11 cannot open.
    dpy_mru = None
    root_mru = 0
    focused_atom = 0
    xfd = -1
    ev = _XEvent()
    lib = None
    try:
        lib = _xlib()
        dpy_mru = _x11_open(lib, ':0')
        root_mru = lib.XDefaultRootWindow(dpy_mru)
        focused_atom = lib.XInternAtom(dpy_mru, b'GAMESCOPE_FOCUSED_APP', 0)
        lib.XSelectInput(dpy_mru, root_mru, _PROPERTY_CHANGE_MASK)
        lib.XFlush(dpy_mru)
        xfd = lib.XConnectionNumber(dpy_mru)
    except Exception as e:
        log('mru_thread X11 event mode unavailable, falling back to poll:', e)
        if dpy_mru and lib:
            try:
                lib.XCloseDisplay(dpy_mru)
            except Exception:
                pass
        dpy_mru = None
        xfd = -1
    while True:
        sess = session
        if sess is not last_sess:
            last_sess = sess
            seen_self = False
            _focus_stolen = False
            stolen_since = None
            hold_logged = False
            refight_done = False
            skip_read = False
        if not skip_read:
            cur = None
            if dpy_mru and focused_atom:
                try:
                    vals = _x11_get_cardinals_on(lib, dpy_mru, root_mru, focused_atom)
                    if vals is not None:
                        cur = vals[0] if vals else None
                    else:
                        raise RuntimeError('XGetWindowProperty failed')
                except Exception:
                    cur = focused_app()
            else:
                cur = focused_app()
        skip_read = False
        if sess is not None and cur == APPID:
            seen_self = True
        # A fresh volume-panel opening starts a new touch
        # episode: allow one re-front again (see below).
        _vol_now = _volume_panel_active()
        if _vol_now and not was_volume_active:
            refight_done = False
            hold_logged = False
        was_volume_active = _vol_now
        if cur and cur != last:
            if cur != APPID:
                mru_push(cur)
            last = cur
        # Focus-steal recovery: ignore the old app still being reported
        # during the first 250ms of opening (before gamescope updates
        # GAMESCOPE_FOCUSED_APP to APPID) so we never raise a false steal.
        steal_eligible = sess is not None and cur is not None and cur != APPID and (
            seen_self or (time.time() - getattr(sess, '_opened_at', 0.0) >= 0.25)
        )
        if steal_eligible:
            if not _focus_stolen:
                log('focus stolen by', cur, 'while switcher open')
            _focus_stolen = True
            now = time.time()
            if stolen_since is None:
                stolen_since = now
            elif now - stolen_since > 1.0:
                if _vol_drag:
                    _vol_drag = False
                    log('volume drag interrupted by focus steal')
                elif _volume_panel_active():
                    # Adjusting volume under Steam's OSD: every
                    # send re-triggers it, so it may cover us for
                    # the whole adjustment. Keep the session (and
                    # panel) alive underneath instead of the
                    # silent give-up below; the user exits via
                    # Esc/arrows, which poll_events lets through
                    # while stolen (see the session-keys guard).
                    # One exception: a steal by the app UNDERNEATH
                    # (not Steam) happens right on the touch tap
                    # that opens the panel, before any send. That
                    # one is ours to take back — once per touch
                    # episode, never in a loop (the Dec-16 strobe
                    # came from re-fronting on a poll loop; a
                    # single write per episode cannot strobe).
                    if cur not in ('769', '413091') and not refight_done:
                        if _refight_switcher():
                            log('re-fronting switcher after steal by', cur, '(volume panel open)')
                            refight_done = True
                    elif not hold_logged:
                        log('steal persists, volume panel open: keeping session')
                        hold_logged = True
                elif REFRONT_ENABLED:
                    log('re-fronting switcher after steal by', cur)
                    _refight_switcher()
                elif not _steal_giveup:
                    # Re-fronting disabled: do not fight whoever
                    # took the front. Ask the Tk thread to close
                    # the session silently (no baselayer writes, so
                    # whoever is front stays front) so it cannot
                    # linger as a hidden zombie holding the
                    # volume-OSD suppression refcount.
                    _steal_giveup = True
                    log('steal persists, re-front disabled: closing session silently')
                stolen_since = now
        else:
            _focus_stolen = False
            stolen_since = None
            hold_logged = False
            refight_done = False
        if xfd >= 0:
            try:
                wait_s = 0.25 if session is not None else 5.0
                rlist, _, _ = select.select([xfd], [], [], wait_s)
                if rlist:
                    got_focus_ev = False
                    while lib.XPending(dpy_mru) > 0:
                        lib.XNextEvent(dpy_mru, ctypes.byref(ev))
                        if ev.type == _PROPERTY_NOTIFY and ev.xproperty.atom == focused_atom:
                            got_focus_ev = True
                    if not got_focus_ev and session is None:
                        skip_read = True
            except Exception:
                time.sleep(0.25)
        else:
            time.sleep(0.25)

# ---------------- Tk window ----------------
try:
    _xlib()  # must invoke XInitThreads() before tk.Tk() opens the first X11 Display
except Exception as e:
    log('early _xlib init failed:', e)
import tkinter as tk
import tkinter.font as tkfont

def _make_root():
    # At boot the loader spawns us before gamescope's nested X
    # display (:1) exists; tk.Tk() raises TclError until it
    # appears. Wait for it (up to 3 min) instead of dying --
    # otherwise the plugin stays dead after every reboot until
    # the user toggles it in the Decky menu.
    deadline = time.time() + 180
    attempt = 0
    while True:
        try:
            return tk.Tk()
        except tk.TclError:
            if time.time() > deadline:
                raise
            attempt += 1
            if attempt == 1 or attempt % 10 == 0:
                log('waiting for display :1 ...')
            time.sleep(0.5)

root = _make_root()
root.title('AltTabSwitcher')
try:
    SCREEN_W = max(320, root.winfo_screenwidth())
    SCREEN_H = max(240, root.winfo_screenheight())
except Exception:
    pass
root.geometry('%dx%d+0+0' % (SCREEN_W, SCREEN_H))
cv = tk.Canvas(root, width=SCREEN_W, height=SCREEN_H, bg='#101216', highlightthickness=0)
cv.pack(fill='both', expand=True)
# Touch-first UI: gamescope's touchpad emulation turns touches
# into pointer events and draws the mouse cursor while touching.
# Hide the cursor shape over our fullscreen window by default so
# touches do not show a pointer; a free mouse move (no button
# held) shows it again — see on_canvas_cursor_motion.
for _w in (root, cv):
    try:
        _w.config(cursor='none')
    except Exception:
        pass
root.update_idletasks()

def find_toplevel():
    try:
        r = subprocess.run(['xdotool', 'search', '--name', '^AltTabSwitcher$'],
                           env={**os.environ, 'DISPLAY': ':1'}, capture_output=True, text=True, timeout=8)
        ids = [x for x in r.stdout.split() if x.strip()]
        return ids
    except Exception:
        return []

for cand in find_toplevel() + [str(root.winfo_id())]:
    xprop(['-id', cand, '-f', 'STEAM_GAME', '32c', '-set', 'STEAM_GAME', APPID], ':1')
root.deiconify()
root.lift()
root.update()
log('switcher window mapped, ids:', find_toplevel(), 'tk id:', root.winfo_id())

def app_info():
    """appid -> (window title, window id) from FOCUSABLE_WINDOWS triplets."""
    vals = read_cardinal_root('GAMESCOPE_FOCUSABLE_WINDOWS')
    info = {}
    for i in range(0, len(vals) - 2, 3):
        win, appid = vals[i], vals[i + 1]
        if appid in (APPID, '769') or appid in info:
            continue
        name = None
        try:
            raw_name = _x11_get_text_prop(win, '_NET_WM_NAME', ':1')
            if raw_name is not None:
                name = raw_name.decode('utf-8', 'ignore').strip()
        except Exception:
            name = None
        if name is None:
            out = xprop(['-id', win, '_NET_WM_NAME'], ':1')
            name = out.split('=', 1)[1].strip().strip('"') if '=' in out else ''
        classes = None
        try:
            raw_wc = _x11_get_text_prop(win, 'WM_CLASS', ':1')
            if raw_wc is not None:
                classes = [p.decode('utf-8', 'ignore') for p in raw_wc.split(b'\x00') if p]
        except Exception:
            classes = None
        if classes is None:
            wc = xprop(['-id', win, 'WM_CLASS'], ':1')
            classes = re.findall(r'"([^"]*)"', wc)
        pid = vals[i + 2] if i + 2 < len(vals) else None
        info[appid] = (name or ('App ' + appid), win, [c for c in classes if c], pid)
    return info

def load_shortcut_icons():
    """Parse shortcuts.vdf -> list of (exe, icon, name). Binary KeyValues."""
    import struct
    paths = glob.glob(os.path.expanduser('~/.local/share/Steam/userdata/*/config/shortcuts.vdf'))
    if not paths:
        return []
    try:
        with open(paths[0], 'rb') as f:
            data = f.read()
    except Exception:
        return []
    pos = 0
    def cstr():
        nonlocal pos
        end = data.index(b'\x00', pos)
        s = data[pos:end].decode('utf-8', 'ignore'); pos = end + 1; return s
    def cint(fmt):
        nonlocal pos
        v = struct.unpack_from(fmt, data, pos)[0]; pos += struct.calcsize(fmt); return v
    def parse_obj():
        nonlocal pos
        out = {}
        while True:
            t = data[pos]; pos += 1
            if t == 8:
                break
            key = cstr()
            if t == 0:
                out[key] = parse_obj()
            elif t == 1:
                out[key] = cstr()
            elif t == 2:
                out[key] = cint('<i')
            elif t == 3:
                out[key] = cint('<f')
            elif t in (4, 6):
                out[key] = cint('<I')
            elif t == 7:
                out[key] = cint('<Q')
            elif t == 5:
                chars = []
                while True:
                    c = cint('<H')
                    if c == 0:
                        break
                    chars.append(c)
                out[key] = b''.join(struct.pack('<H', c) for c in chars).decode('utf-16-le', 'ignore')
            else:
                raise ValueError('vdf type %d' % t)
        return out
    try:
        apps = parse_obj().get('shortcuts', {})
    except Exception as e:
        log('shortcuts.vdf parse fail:', e)
        return []
    out = []
    for e in apps.values():
        if isinstance(e, dict):
            out.append(((e.get('Exe') or '').strip('"'), e.get('icon') or '', e.get('AppName') or ''))
    return out

SHORTCUT_ICONS = load_shortcut_icons()

ICON_DIR = os.environ.get('ALTTAB_ICON_DIR', '/tmp/opencode/alttab-icons')
os.makedirs(ICON_DIR, exist_ok=True)
ICON_CACHE = {}  # (appid, win) -> path or None

THEME_DIRS = [
    os.path.expanduser('~/.local/share/icons/hicolor'),
    '/usr/share/icons/hicolor',
    os.path.expanduser('~/.local/share/flatpak/exports/share/icons/hicolor'),
    '/var/lib/flatpak/exports/share/icons/hicolor',
]

def theme_icon_file(names):
    sizes = ['512x512', '256x256', '128x128', '64x64', '48x48', 'scalable']
    exts = ['.png', '.svg', '.jpg', '.jpeg', '.xpm']
    for base in THEME_DIRS:
        for name in names:
            for sz in sizes:
                for ext in exts:
                    p = os.path.join(base, sz, 'apps', name + ext)
                    if os.path.exists(p):
                        return p
            for p in sorted(glob.glob(os.path.join(base, '*', 'apps', name + '.*'))):
                if os.path.splitext(p)[1].lower() in exts:
                    return p
    return None

def _get_gdk_pixbuf():
    import gi
    gi.require_version('GdkPixbuf', '2.0')
    from gi.repository import GdkPixbuf
    return GdkPixbuf

def _pixbuf_to_ppm(pb, tmp_path, dst_path):
    """Write a GdkPixbuf as raw P6 PPM atomically (fast Tk load, ~0.09ms)."""
    GdkPixbuf = _get_gdk_pixbuf()
    w, h = pb.get_width(), pb.get_height()
    if pb.get_has_alpha() or pb.get_n_channels() != 3:
        pb = pb.composite_color_simple(
            w, h, GdkPixbuf.InterpType.BILINEAR, 255, 8, 0x1d2027, 0x1d2027)
    px, rs = pb.get_pixels(), pb.get_rowstride()
    row_bytes = w * 3
    if rs == row_bytes:
        body = px[:row_bytes * h]
    else:
        body = b''.join(px[y * rs:y * rs + row_bytes] for y in range(h))
    with open(tmp_path, 'wb') as f:
        f.write(b'P6\n%d %d\n255\n' % (w, h))
        f.write(body)
    os.replace(tmp_path, dst_path)

def _warmup_pixbuf():
    try:
        _get_gdk_pixbuf()
    except Exception as e:
        log('pixbuf warmup failed:', e)

def rasterize_to_png(src, dst):
    try:
        GdkPixbuf = _get_gdk_pixbuf()
        # Pre-scale large icons (e.g. 1024x1024 SteamGridDB icons) in C
        # before trimming transparent borders so Python scans <=16k pixels
        # instead of 1M+ (~350ms -> <5ms).
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(src, 128, 128, True)
        # trim transparent borders so artwork fills the 44px box
        try:
            if pb.get_n_channels() >= 4 and pb.get_has_alpha():
                W, H = pb.get_width(), pb.get_height()
                pxb, rs, chn = pb.get_pixels(), pb.get_rowstride(), pb.get_n_channels()
                minx, miny, maxx, maxy = W, H, -1, -1
                for yy0 in range(H):
                    row0 = yy0 * rs
                    for xx0 in range(W):
                        if pxb[row0 + xx0 * chn + 3] > 0:
                            if xx0 < minx: minx = xx0
                            if xx0 > maxx: maxx = xx0
                            if yy0 < miny: miny = yy0
                            if yy0 > maxy: maxy = yy0
                if maxx >= minx and maxy >= miny:
                    pb = pb.new_subpixbuf(minx, miny, maxx - minx + 1, maxy - miny + 1)
        except Exception:
            pass
        w, h = pb.get_width(), pb.get_height()
        if max(w, h) > 44:
            s = 44 / max(w, h)
            pb = pb.scale_simple(max(1, round(w * s)), max(1, round(h * s)),
                                 GdkPixbuf.InterpType.BILINEAR)
        pb.savev(dst, 'png', [], [])
        return dst
    except Exception as e:
        log('rasterize fail', src, e)
        return None

def fetch_icon_path(appid, win, class_candidates=(), pid=None):
    """Return a local image path (PPM from _NET_WM_ICON, Steam PNG, or theme icon), or None."""
    key = (appid, win)
    if key in ICON_CACHE:
        return ICON_CACHE[key]
    path = None
    # 1) _NET_WM_ICON (ARGB CARDINAL) -> scaled PPM file
    try:
        out = xprop(['-id', win, '-format', '_NET_WM_ICON', '32x', '_NET_WM_ICON'], ':1', timeout=15)
        if '=' in out:
            nums = [int(x, 16) for x in out.split('=', 1)[1].replace(',', ' ').split()]
            if len(nums) >= 3:
                w, h = nums[0], nums[1]
                px = nums[2:2 + w * h]
                if w > 0 and h > 0 and len(px) >= w * h:
                    # trim transparent borders so artwork fills the 44px box
                    minx, miny, maxx, maxy = w, h, -1, -1
                    for yy0 in range(h):
                        base0 = yy0 * w
                        for xx0 in range(w):
                            if px[base0 + xx0] >> 24:
                                if xx0 < minx: minx = xx0
                                if xx0 > maxx: maxx = xx0
                                if yy0 < miny: miny = yy0
                                if yy0 > maxy: maxy = yy0
                    if maxx < 0:
                        raise ValueError('icon fully transparent')
                    cw, chh = maxx - minx + 1, maxy - miny + 1
                    tw = max(1, round(cw * 44 / max(cw, chh)))
                    th = max(1, round(chh * 44 / max(cw, chh)))
                    buf = bytearray(b'P6\n%d %d\n255\n' % (tw, th))
                    bg = (35, 38, 47)
                    for yy in range(th):
                        sy = miny + min(chh - 1, yy * chh // th)
                        for xx in range(tw):
                            sx = minx + min(cw - 1, xx * cw // tw)
                            p = px[sy * w + sx]
                            a = (p >> 24) & 0xff
                            r, g, b = (p >> 16) & 0xff, (p >> 8) & 0xff, p & 0xff
                            if a < 255:
                                r = (r * a + bg[0] * (255 - a)) // 255
                                g = (g * a + bg[1] * (255 - a)) // 255
                                b = (b * a + bg[2] * (255 - a)) // 255
                            buf += bytes((r, g, b))
                    path = os.path.join(ICON_DIR, '%s_%s.ppm' % (appid, win))
                    with open(path, 'wb') as f:
                        f.write(bytes(buf))
    except Exception as e:
        log('icon _NET_WM_ICON fail', appid, e)
    # 2) Steam librarycache PNG fallback (+ custom SteamGridDB icon)
    if path is None:
        cand = os.path.expanduser('~/.local/share/Steam/appcache/librarycache/%s.png' % appid)
        if os.path.exists(cand):
            path = cand
    if path is None:
        grid_icons = _glob_steam_files(os.path.join(_STEAM_ROOT, 'userdata', '*', 'config', 'grid'), '%s_icon' % appid)
        if grid_icons:
            dst = os.path.join(ICON_DIR, '%s_%s_grid_icon.png' % (appid, win))
            path = rasterize_to_png(grid_icons[0], dst) or grid_icons[0]
            log('icon via grid', appid, grid_icons[0], '->', path)
    # 3) Freedesktop icon theme by WM_CLASS (e.g. orca-ide)
    if path is None and class_candidates:
        src = theme_icon_file(list(class_candidates))
        if src:
            dst = os.path.join(ICON_DIR, '%s_%s_theme.png' % (appid, win))
            path = rasterize_to_png(src, dst) or src
            log('icon via theme', appid, src, '->', path)
    # 4) Steam shortcut icon (shortcuts.vdf), matched by process exe/cmdline
    if path is None and pid:
        cands = []
        try:
            cands.append(os.readlink('/proc/%s/exe' % pid))
        except Exception:
            pass
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                raw = f.read()
            cands += [c.decode('utf-8', 'ignore') for c in raw.split(b'\x00') if c]
        except Exception:
            pass
        for (exe, icon, _nm) in SHORTCUT_ICONS:
            if not icon or not exe:
                continue
            if any(c == exe or c.endswith(exe) or exe.endswith(c) for c in cands if c):
                if icon.startswith('/'):
                    if os.path.exists(icon):
                        dst = os.path.join(ICON_DIR, '%s_%s_vdf.png' % (appid, win))
                        path = rasterize_to_png(icon, dst) or icon
                        log('icon via vdf path', appid, icon, '->', path)
                else:
                    src = theme_icon_file([icon])
                    if src:
                        dst = os.path.join(ICON_DIR, '%s_%s_vdf.png' % (appid, win))
                        path = rasterize_to_png(src, dst) or src
                        log('icon via vdf theme', appid, icon, src, '->', path)
                if path:
                    break
    ICON_CACHE[key] = path
    return path

THUMB_TTL = int(os.environ.get('ALTTAB_THUMB_TTL', '300'))
THUMB_BOXW, THUMB_BOXH = 184, 116
LAYOUT = os.environ.get('ALTTAB_LAYOUT', 'thumbs').lower()
_STEAM_ROOT = os.path.expanduser('~/.local/share/Steam')
_ART_EXTS = ('png', 'jpg', 'jpeg', 'webp')
_BLACK_TS = {}  # (appid, win) -> last timestamp XGetImage returned all-black
_thumb_q = queue.Queue()
_thumbs_dirty = False
_thumb_lock = threading.Lock()
_thumb_worker_running = False
_thumb_next = None  # latest (sess, jobs) waiting for the single-flight worker

def _glob_steam_files(base_dir, stem):
    hits = []
    for ext in _ART_EXTS:
        hits.extend(glob.glob(os.path.join(base_dir, '%s.%s' % (stem, ext))))
    return sorted(hits)

def _find_steam_art(appid):
    """Local horizontal artwork (no network): SteamGridDB custom grid
    first, then official Steam librarycache header/hero."""
    grid_dir = os.path.join(_STEAM_ROOT, 'userdata', '*', 'config', 'grid')
    for stem in (appid, appid + '_hero'):
        hits = _glob_steam_files(grid_dir, stem)
        if hits:
            return hits[0]
    lc_dir = os.path.join(_STEAM_ROOT, 'appcache', 'librarycache', appid)
    for stem in ('library_header', 'header', 'library_hero'):
        for pat in (os.path.join(lc_dir, '*'), lc_dir):
            hits = _glob_steam_files(pat, stem)
            if hits:
                return hits[0]
    return None

def _ppm_all_black(path):
    """True if a P6 PPM we wrote contains only black pixels
    (header is `P6\n<w> <h>\n255\n`; pixel data follows)."""
    try:
        with open(path, 'rb') as f:
            data = f.read()
        idx = data.find(b'255\n')
        if idx < 0:
            return False
        return not data[idx + 4:].strip(b'\x00')
    except Exception:
        return False

# Bounded Tk-thread-only PhotoImage cache (icons and cached thumbs).
# Never accessed from worker threads (Tk is single-threaded).
# Keys exclude mtime so refreshed files overwrite their previous entry
# in place instead of accumulating stale copies; mtime lives in the value.
_IMG_CACHE = {}  # key -> (mtime, PhotoImage)
_IMG_CACHE_MAX = 64

def _img_cache_get(key, mtime):
    entry = _IMG_CACHE.get(key)
    if entry is None:
        return None
    cached_mt, img = entry
    if cached_mt != mtime:
        _IMG_CACHE.pop(key, None)
        return None
    _IMG_CACHE.pop(key, None)
    _IMG_CACHE[key] = entry  # move to MRU end
    return img

def _img_cache_put(key, mtime, img):
    _IMG_CACHE.pop(key, None)
    _IMG_CACHE[key] = (mtime, img)
    while len(_IMG_CACHE) > _IMG_CACHE_MAX:
        _IMG_CACHE.pop(next(iter(_IMG_CACHE)))

def _sample_ximage_rgb(img_ptr, w, h, tw, th):
    """Fast direct-buffer sampler for 32-bpp little-endian RGB XImage.
    Returns (rgb_bytes, any_nonzero) or None to fall back to XGetPixel."""
    c = ctypes.cast(img_ptr, ctypes.POINTER(_XImage)).contents
    if (c.byte_order != 0 or c.bits_per_pixel != 32
            or c.red_mask != 0xff0000 or c.green_mask != 0xff00
            or c.blue_mask != 0xff or not c.data or c.bytes_per_line < w * 4):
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
    return pixels, any(pixels)

def _load_photo_cached(path, check_black=False):
    """Tk-thread-only PhotoImage loader backed by _IMG_CACHE keyed on path."""
    mt = os.path.getmtime(path)
    ck = (path, 0)
    cached_img = _img_cache_get(ck, mt)
    if cached_img is not None:
        return cached_img, mt
    if check_black and _ppm_all_black(path):
        return None, mt
    pimg = tk.PhotoImage(file=path)
    _img_cache_put(ck, mt, pimg)
    return pimg, mt

def _load_cached_thumb(appid, _win=None):
    """Return (PhotoImage_or_None, is_fresh) from disk/memory thumb cache.
    One file per app (thumb_<appid>.ppm), always overwritten in place."""
    cache_path = os.path.join(ICON_DIR, 'thumb_%s.ppm' % appid)
    try:
        if not os.path.exists(cache_path):
            return None, False
        pimg, mt = _load_photo_cached(cache_path, check_black=True)
        if pimg is None:
            try:
                os.remove(cache_path)
            except Exception:
                pass
            return None, False
        return pimg, (time.time() - mt < THUMB_TTL)
    except Exception:
        return None, False

def _load_steam_art_thumb(appid):
    """Scale local Steam/SteamGridDB horizontal art once to raw PPM
    (art_<appid>.ppm, one file per app, fastest Tk decode)."""
    src = _find_steam_art(appid)
    if not src:
        return None
    dst = os.path.join(ICON_DIR, 'art_%s.ppm' % appid)
    tmp = dst + '.tmp'
    try:
        if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
            try:
                pimg, _mt = _load_photo_cached(dst)
                return pimg
            except Exception:
                try:
                    os.remove(dst)
                except Exception:
                    pass
        GdkPixbuf = _get_gdk_pixbuf()
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(src, THUMB_BOXW, THUMB_BOXH, True)
        _pixbuf_to_ppm(pb, tmp, dst)
        pimg, _mt = _load_photo_cached(dst)
        return pimg
    except Exception as e:
        log('steam art load fail', appid, src, e)
        try:
            os.remove(tmp)
        except Exception:
            pass
        return None

def _capture_thumb_to_disk(appid, win):
    """Worker-thread-safe XGetImage -> scaled PPM atomic write.
    Returns written path on success, or None (black/unavailable)."""
    path = os.path.join(ICON_DIR, 'thumb_%s.ppm' % appid)
    tmp = path + '.tmp'
    try:
        lib = _xlib()
        with _DPY_LOCK[':1']:
            dpy = _DPY[':1']
            if not dpy:
                dpy = _x11_open(lib, ':1')
                _DPY[':1'] = dpy
            root_id = ctypes.c_ulong(); gx = ctypes.c_int(); gy = ctypes.c_int()
            gw = ctypes.c_uint(); gh = ctypes.c_uint(); gb = ctypes.c_uint(); gd = ctypes.c_uint()
            if lib.XGetGeometry(dpy, int(win), ctypes.byref(root_id), ctypes.byref(gx),
                                ctypes.byref(gy), ctypes.byref(gw), ctypes.byref(gh),
                                ctypes.byref(gb), ctypes.byref(gd)) == 0:
                return None
            w, h = gw.value, gh.value
            if w <= 0 or h <= 0:
                return None
            img = lib.XGetImage(dpy, int(win), 0, 0, w, h, 0xFFFFFFFF, 2)
            if not img:
                return None
            try:
                s = min(THUMB_BOXW / w, THUMB_BOXH / h)
                tw = max(1, round(w * s)); th = max(1, round(h * s))
                sampled = _sample_ximage_rgb(img, w, h, tw, th)
                if sampled is not None:
                    pixels, any_nonzero = sampled
                    buf = b'P6\n%d %d\n255\n' % (tw, th) + bytes(pixels)
                else:
                    any_nonzero = False
                    buf = bytearray(b'P6\n%d %d\n255\n' % (tw, th))
                    for yy in range(th):
                        sy = min(h - 1, yy * h // th)
                        for xx in range(tw):
                            sx = min(w - 1, xx * w // tw)
                            p = lib.XGetPixel(img, sx, sy)
                            r8, g8, b8 = (p >> 16) & 0xff, (p >> 8) & 0xff, p & 0xff
                            if r8 | g8 | b8:
                                any_nonzero = True
                            buf += bytes((r8, g8, b8))
                    buf = bytes(buf)
            finally:
                lib.XDestroyImage(img)
        if not any_nonzero:
            # Direct-scanout window (typical Vulkan/Proton game):
            # remember briefly so we keep Steam/SteamGridDB art or icon
            # without repeatedly reading back empty frames.
            _BLACK_TS[(appid, win)] = time.time()
            log('capture_thumb black (scanout window), skipping', appid)
            return None
        _BLACK_TS.pop((appid, win), None)
        with open(tmp, 'wb') as f:
            f.write(buf)
        os.replace(tmp, path)
        return path
    except Exception as e:
        log('capture_thumb fail', appid, win, e)
        try:
            os.remove(tmp)
        except Exception:
            pass
        return None

def _start_thumb_refresh(sess, jobs):
    """Single-flight launcher: coalesces rapid opens to the latest session."""
    global _thumb_worker_running, _thumb_next
    with _thumb_lock:
        _thumb_next = (sess, jobs)
        if _thumb_worker_running:
            return
        _thumb_worker_running = True
    threading.Thread(target=_thumb_refresh_worker, daemon=True).start()

def _thumb_refresh_worker():
    """Refresh stale/missing composited app thumbnails off the Tk thread."""
    global _thumb_worker_running, _thumb_next
    while True:
        with _thumb_lock:
            nxt = _thumb_next
            _thumb_next = None
            if not nxt:
                _thumb_worker_running = False
                return
        sess, jobs = nxt
        for appid, win in jobs:
            if session is not sess:
                break
            path = _capture_thumb_to_disk(appid, win)
            if path and session is sess:
                _thumb_q.put((sess, appid, path))

def _drain_thumbs():
    """Main-thread: load refreshed PPM thumbnails into the active session."""
    global _thumbs_dirty
    updated = False
    while True:
        try:
            sess, appid, path = _thumb_q.get_nowait()
        except queue.Empty:
            break
        if sess is not session or appid not in session.apps:
            continue
        try:
            pimg, _mt = _load_photo_cached(path, check_black=True)
            if pimg is not None:
                session.thumbs[appid] = pimg
                session._refs.append(pimg)
                updated = True
        except Exception as e:
            log('thumb reload fail', appid, e)
    if updated:
        _thumbs_dirty = True
    if session is None:
        _thumbs_dirty = False
    return _thumbs_dirty

def load_icon_image(path, target=44):
    try:
        mt = os.path.getmtime(path)
        ck = (path, target)
        cached = _img_cache_get(ck, mt)
        if cached is not None:
            return cached
        img = tk.PhotoImage(file=path)
        m = max(img.width(), img.height())
        if m > target:
            f = (m + target - 1) // target
            img = img.subsample(f, f)
        _img_cache_put(ck, mt, img)
        return img
    except Exception:
        return None

def focusable_apps():
    # 769 is Steam itself (its window lives on :0); never list it.
    return [a for a in read_cardinal_root('GAMESCOPE_FOCUSABLE_APPS') if a not in (APPID, '769')]

# ---------------- session state ----------------
class Session:
    def __init__(self, sticky, via_touch=False):
        global volume_open, _vol_drag, _vol_pending, bt_open, _footer_pressed, _bt_scroll, _press_info, _vol_popup_group, _vol_scroll, _vol_drag_app, wifi_open, _wifi_scroll, cal_open, _footer_refresh_pending, _thumbs_dirty
        volume_open = False
        _vol_drag = False
        _vol_pending = False
        _thumbs_dirty = False
        bt_open = False
        _footer_pressed = None
        _bt_scroll = 0
        _press_info = None
        _vol_popup_group = None
        _vol_scroll = 0
        _vol_drag_app = None
        wifi_open = False
        _wifi_scroll = 0
        cal_open = False
        _set_cursor_shown(False)
        suppress_volume_overlay()
        self.sticky = sticky
        self.via_touch = via_touch
        # Exclude our own fake app: if a previous session left it
        # in the baselayer, 'saved' must still be the real apps'
        # order, or a later cancel/commit restores a stale order
        # with 777001 in front and Steam's own fronting gets tangled.
        self.saved = [a for a in read_cardinal_root('GAMESCOPECTRL_BASELAYER_APPID') if a != APPID]
        self.current = focused_app()
        hist = mru_snapshot()
        # Fixed order (gamescope focusable order) — positions never move
        # between sessions. MRU is only used for the initial selection:
        # Alt+Tab starts on the previously focused app.
        self.apps = focusable_apps()
        info = app_info()
        self.names = {a: n for a, (n, w, c, p) in info.items()}
        self.images = {}
        self.small_images = {}
        self.thumbs = {}
        self._refs = []
        stale_jobs = []
        for appid in self.apps:
            _n, win, classes, pid = info.get(appid, (None, None, [], None))
            path = fetch_icon_path(appid, win, classes, pid) if win else None
            img = load_icon_image(path) if path else None
            if img is not None:
                self.images[appid] = img
                self._refs.append(img)
            simg = load_icon_image(path, 24) if path else None
            if simg is not None:
                self.small_images[appid] = simg
                self._refs.append(simg)
            if win and LAYOUT == 'thumbs':
                thumb, is_fresh = _load_cached_thumb(appid, win)
                if thumb is None:
                    thumb = _load_steam_art_thumb(appid)
                if thumb is not None:
                    self.thumbs[appid] = thumb
                    self._refs.append(thumb)
                if not is_fresh and time.time() - _BLACK_TS.get((appid, win), 0.0) >= max(THUMB_TTL, 60):
                    stale_jobs.append((appid, win))
        prev = next((a for a in hist if a != self.current), None)
        if sticky:
            self.sel = self.apps.index(self.current) if self.current in self.apps else 0
        elif prev in self.apps:
            self.sel = self.apps.index(prev)
        elif self.current in self.apps and len(self.apps) > 1:
            self.sel = (self.apps.index(self.current) + 1) % len(self.apps)
        else:
            self.sel = 0
        self.palette = fetch_theme_palette()
        self.scroll = 0
        _ensure_sel_visible(self)
        # Paint BEFORE flipping the baselayer: gamescope may present
        # the surface's previous frame first if the property change
        # lands before our redraw (stale-palette flash on open).
        draw(self, footer_cache_only=True)
        root.update()
        set_baselayer([APPID] + self.saved)
        self._opened_at = time.time()
        self._stale_jobs = stale_jobs
        if FOOTER:
            # First paint used cached footer states; refresh them for
            # real on the next poll tick, with the UI already visible.
            _footer_refresh_pending = True
        log('session start sticky=%s apps=%s sel=%d current=%s' % (sticky, self.apps, self.sel, self.current))

    def commit(self):
        chosen = self.apps[self.sel] if self.apps else None
        rest = [a for a in self.saved if a != APPID and a != chosen]
        if chosen:
            set_baselayer([chosen] + rest)
            _notify_steam_running_app(chosen)
        else:
            set_baselayer(self.saved)
        log('commit ->', chosen)
        return chosen

    def cancel(self):
        set_baselayer(self.saved)
        log('cancel, restored', self.saved)

session = None
alt_down = False
shift_down = False
alt_devices = set()
shift_devices = set()
meta_down_at = None
meta_other = False
# Middle-button hold -> sticky switcher (like a Super tap). Short
# clicks pass through untouched (listen-only: the press/release
# still reach the app underneath either way).
MIDDLE_HOLD_S = 0.45
middle_down_at = None
middle_fired = False
# SIGTERM/SIGINT only set this flag (see _on_term_signal at the
# bottom); cleanup() then runs from poll_events in Tk main-loop
# context instead of doing Tk work inside the signal handler,
# which could deadlock against the Tk lock (observed wedged
# orphan daemons). The signum is kept for the exit log line.
_exit_requested = False
_exit_signal = 0
_footer_stamp = None
_footer_refresh_pending = False  # post-flip footer state refresh (see poll_events)
volume_open = False
volume_pct = None
volume_muted = False
_vol_read_ts = 0.0  # last successful read_volume() (draw-path cache)
_vol_drag = False
_vol_last_send = 0.0
_vol_last_pct = None
_vol_pending = False  # local slider changes not yet sent to the audio server
_vol_remembered = None  # last non-zero level, restored on unmute
_audio_device_id = None  # Steam Audio API output device id (cached)
_suppress_active = False  # we incremented Steam's volume-overlay suppression refcount
_focus_stolen = False  # Steam took the front while a session is open (volume OSD)
_steal_giveup = False  # mru_thread -> poll_events: silent-close request after steal
_pending_tap_at = None  # Alt+Tab tolerance: first Tab press awaiting hold/release decision
bt_open = False
_bt_panel = None  # (x0, y0, x1, y1) of the bluetooth list panel
_bt_cache = None  # (devices, powered) from read_bluetooth()
_bt_cache_ts = 0.0
_bt_rows = []  # (x0, y0, x1, y1, addr, connected) touch targets, set by draw
_bt_pending = {}  # addr -> 'connect'/'disconnect' while bluetoothctl runs
_bt_done = queue.Queue()  # (addr, action, detail) worker -> poll_events
_footer_pressed = None  # footer widget currently being touched (press feedback)
_haptic_index = None  # Steam Input controller index (cached)
_slider_panel = None
_slider_mute = None
_slider_track = None  # (track_x0, track_x1, center_y)
_slider_fill = None  # item ids for the fast drag path (no redraw)
_slider_thumb = None
_slider_label = None
_slider_geom = None  # (tx0, tx1, cy, th, r)
_slider_label_colors = (None, None)  # (normal, muted)
# --- per-app volume (Steam Audio API apps = PipeWire streams) ---
_app_streams = []  # [{id, app, name, vol}] from _fetch_app_streams()
_apps_snapshot = None  # tuple compared against poll results
_apps_queue = queue.Queue()  # (streams, snapshot) worker -> main
_apps_poll_thread = None
_vol_popup_group = None  # group key whose streams are expanded, or None
_vol_drag_app = None  # (kind, key) being dragged, kind 'group'|'stream'
_vol_scroll = 0
_vol_content_h = 0
_vol_view_h = 0
_vol_thumb = None
_vol_view = (0, 0)  # (content_top, content_bottom) of the app list
_vol_vis = set()
_vol_row_defs = []  # [(kind, key, label, vol, muted, expandable)]
_vol_rows = []  # hit rects rebuilt by _refresh_vol_vis
_vol_tracks = {}  # (kind,key) -> (tx0, tx1, cy)
_vol_row_items = {}  # (kind,key) -> (fill_id, thumb_id, label_id)
_vol_mutes = {}  # (kind,key) -> rect
_vol_expands = {}  # group key -> rect
_vol_steps = {}  # (kind,key) -> (- rect, + rect)
_step_hold = None  # (delta, kind, key) while a -/+ button is held
_step_after = None  # Tk after id of the hold-repeat
_wheel_vol_at = 0.0  # last wheel volume adjust (burst detection)
_wheel_flush_after = {}  # (kind, key) -> Tk after id of deferred final send
_slider_minus = None  # master strip - button rect
_slider_plus = None  # master strip + button rect
_vol_back = None  # popup header back-button rect
_vol_close = None  # popup header X rect
_vol_menu_w = 800
_app_last_send = 0.0
_app_last_pct = None
_app_mute_memory = {}  # (kind,key) -> last non-zero fraction

NAME_FONT = tkfont.Font(family='Sans', size=22)
NAME_FONT16 = tkfont.Font(family='Sans', size=16)
TITLE_FONT = tkfont.Font(family='Sans', size=22, weight='bold')
FOOTER_FONT = tkfont.Font(family='Sans', size=21)
PANEL_FONT = tkfont.Font(family='Sans', size=20)
PANEL_BOLD_FONT = tkfont.Font(family='Sans', size=20, weight='bold')
VOL_NAME_FONT = tkfont.Font(family='Sans', size=18)
VOL_ROW_H = 68  # per-app row height (+21% over 56: easier finger grabs)
VOL_THUMB_R = 18  # slider thumb radius (36px diameter for touch)
VOL_TRACK_H = 16
CAL_TOP_FONT = tkfont.Font(family='Sans', size=16)  # calendar flyout today-header (fit_text needs a Font; 16pt fits the longest pt-BR date in 340px)
ROW_RECTS = []
SW_X_RECTS = []  # (x0, y0, x1, y1, idx) close-X touch targets per visible card/row
SW_X_HIT = 24  # close-X touch target half-size (48x48: Material dp minimum)
_sw_x_pending = None  # idx awaiting the second tap (confirmation)
FOOTER_RECTS = []  # (x0, y0, x1, y1, widget name) touch targets in the bottom bar
MENU_BTN_RECTS = []  # (x0, y0, x1, y1, 'MAIN'|'QA') side menu buttons
MENU_BTN_W = 104
MENU_BTN_H = 56
MENU_BTN_MARGIN = 12

# --- scrolling (panels are capped in height, close to their
# typical sizes, and scroll by mouse wheel / touch drag) ---
SWITCHER_MAX_H = 600  # main panel height cap (list and thumbs)
LIST_ROW_H = 52
CARD_ROW_H = 184  # CARD_H (172) + GAP (12)
BT_ROW_H = 56
_bt_scroll = 0  # px offset into the bluetooth device list
_bt_content_h = 0  # full device-list height, set by draw
_bt_view_h = 0  # visible viewport height, set by draw
_sw_panel = None  # (x0, y0, x1, y1) main switcher panel, set by draw
_pointer_down = False
_cursor_shown = False
_press_info = None  # touch/mouse press that may turn into a scroll drag
# Fast-scroll state: row items carry tags ('swcontent'/'btcontent'
# plus per-row tags); scrolling moves the tagged group with one
# cv.move call instead of redrawing (a full draw costs ~200ms
# of canvas-item recreation — unusable at drag rates).
_sw_thumb = None  # draw_scrollbar info for the main panel
_sw_view = (0, 0)  # (content_top, content_bottom) of the main panel
_sw_vis = set()  # main-panel rows currently shown (fully visible)
_bt_thumb = None  # draw_scrollbar info for the bluetooth panel
_bt_view = (0, 0)  # (content_top, content_bottom) of the BT list
_bt_vis = set()  # BT device rows currently shown (fully visible)
_bt_devs = []  # device list from the last BT panel draw
_bt_button = None  # (x0, y0, x1, y1) of the "new device" button
_bt_power_btn = None  # header power toggle rect (Bluetooth panel)
wifi_open = False
_wifi_panel = None  # (x0, y0, x1, y1) of the wifi list panel
_wifi_rows = []  # (x0, y0, x1, y1, name, connected) touch targets
_wifi_cache = None  # (networks, radio_on) from read_wifi()
_wifi_cache_ts = 0.0
_wifi_scroll = 0
_wifi_content_h = 0
_wifi_view_h = 0
_wifi_thumb = None
_wifi_view = (0, 0)
_wifi_vis = set()
_wifi_nets = []  # network list from the last wifi panel draw
_wifi_button = None  # (x0, y0, x1, y1) of the "find networks" button
_wifi_power_btn = None  # header power toggle rect (Wi-Fi panel)
_wifi_pending = {}  # name -> 'connect'/'disconnect' while nmcli runs
_wifi_done = queue.Queue()  # (name, action, detail) worker -> poll_events
cal_open = False
_cal_panel = None  # (x0, y0, x1, y1) of the calendar flyout
_cal_view = None  # (year, month) currently shown in the flyout
_cal_selected = None  # datetime.date tapped by the user (ringed)
_cal_collapsed = False  # flyout header chevron: grid hidden
_cal_prev_btn = None  # prev/next month triangle hit rects
_cal_next_btn = None
_cal_collapse_btn = None  # header chevron hit rect
_cal_cells = []  # (x0, y0, x1, y1, date) day-cell hit rects

def _clamp_scroll(offset, content_h, view_h):
    return max(0, min(int(offset), max(0, content_h - view_h)))

def _snap_scroll(offset, step, content_h, view_h):
    if step <= 0:
        return _clamp_scroll(offset, content_h, view_h)
    return _clamp_scroll(round(offset / step) * step, content_h, view_h)

def draw_scrollbar(x0, y0, x1, y1, offset, content_h, view_h, P):
    """Thin scrollbar inside a panel's right padding: card-filled
    track with an accent-tinted thumb, shown only on overflow.
    Returns (thumb_id, thumb_x, track_y0, track_y1, thumb_h) so
    fast scrolling can moveto the thumb without a redraw, or
    None when there is no overflow."""
    if content_h <= view_h or view_h <= 0:
        return None
    h = y1 - y0
    cv.create_rectangle(x0, y0, x1, y1, fill=P['card'], outline=P['card_edge'], width=1)
    th = max(28, int(h * view_h / content_h))
    maxoff = content_h - view_h
    ty = y0 + int((h - th) * offset / maxoff) if maxoff else y0
    tid = cv.create_rectangle(x0 + 2, ty, x1 - 2, ty + th,
                              fill=_mix(P['accent'], P['panel'], 0.55), outline='')
    return (tid, x0 + 2, y0, y1, th)

def _draw_power_toggle(cx, cy, on, pending, P):
    """Steam-style switch (pill track + knob) for panel headers:
    accent-filled when on, card-grey when off, knob on the
    matching side; dimmed while a power change is in flight.
    Colors come from the theme palette like everything else.
    Returns the toggle's hit rect."""
    w, h, r = 56, 28, 11
    x0, y0 = cx - w // 2, cy - h // 2
    fill = P['accent'] if on else P['card']
    if pending:
        fill = _mix(fill, P['panel'], 0.5)
    cv.create_polygon(_footer_pill_pts(x0 - 4, y0 - 6, x0 + w + 4, y0 + h + 6),
                      fill=fill, outline=P['card_edge'] if not on else P['accent'], width=2)
    knob_cx = x0 + w - r - 2 if on else x0 + r + 2
    cv.create_oval(knob_cx - r, cy - r, knob_cx + r, cy + r,
                   fill=P['text_title'], outline=P['card_edge'], width=1)
    return (x0, y0, x0 + w, y0 + h)

def _move_thumb(info, offset, content_h, view_h):
    if not info:
        return
    tid, tx0, ty0, ty1, th = info
    maxoff = content_h - view_h
    ty = ty0 + int((ty1 - ty0 - th) * offset / maxoff) if maxoff else ty0
    cv.moveto(tid, tx0, ty)

def _set_cursor_shown(shown):
    """Show the pointer shape only while the mouse is in use:
    a free mouse move shows it, any press (touch included)
    hides it again so touches never draw a cursor."""
    global _cursor_shown
    if shown == _cursor_shown:
        return
    _cursor_shown = shown
    try:
        # A named cursor: '' would inherit the root's 'none'.
        cv.config(cursor='left_ptr' if shown else 'none')
    except Exception:
        try:
            cv.config(cursor='' if shown else 'none')
        except Exception:
            pass
    log('cursor ->', 'shown' if shown else 'hidden')

def _switcher_geom(sess):
    """Shared main-panel geometry for draw/scroll/selection."""
    n = len(sess.apps)
    cap = SWITCHER_MAX_H
    if FOOTER:
        # Keep a centred panel clear of the bottom bar even on
        # shorter outputs (e.g. 720p): the centred panel bottom is
        # (SCREEN_H + panel_h) / 2, so panel_h must stay below
        # SCREEN_H - 2 * FOOTER_H to clear the bar.
        cap = min(cap, max(120, SCREEN_H - 2 * FOOTER_H - 16))
    if LAYOUT != 'thumbs':
        natural = 104 + n * LIST_ROW_H + 30
        panel_h = min(natural, cap)
        return {'kind': 'list', 'panel_h': panel_h,
                'view_h': max(1, panel_h - 134),
                'content_h': n * LIST_ROW_H, 'step': LIST_ROW_H,
                'cols': 1, 'item_h': LIST_ROW_H}
    cols = max(1, min(n, 5))
    rows = (n + cols - 1) // cols if n else 0
    natural = 64 + rows * CARD_ROW_H - 12 + 18
    panel_h = min(natural, cap)
    return {'kind': 'thumbs', 'panel_h': panel_h,
            'view_h': max(1, panel_h - 82),
            'content_h': rows * CARD_ROW_H - 12 if rows else 0,
            'step': CARD_ROW_H, 'cols': cols, 'item_h': CARD_ROW_H - 12}

def _ensure_sel_visible(sess):
    """Scroll just enough to keep the keyboard selection on
    screen (selection changes and session start only; manual
    wheel/drag scrolling is free to move away from it)."""
    g = _switcher_geom(sess)
    if g['content_h'] <= g['view_h']:
        sess.scroll = 0
        return
    if g['kind'] == 'list':
        top = sess.sel * LIST_ROW_H
    else:
        top = (sess.sel // g['cols']) * CARD_ROW_H
    bottom = top + g['item_h']
    if top < sess.scroll:
        sess.scroll = top
    elif bottom > sess.scroll + g['view_h']:
        sess.scroll = bottom - g['view_h']
    sess.scroll = _clamp_scroll(sess.scroll, g['content_h'], g['view_h'])

def _sw_row_span(sess, g, i):
    """(top, bottom) of main-panel row i at the current offset."""
    ct = _sw_view[0]
    if g['kind'] == 'list':
        top = ct + i * LIST_ROW_H - sess.scroll
        return top, top + LIST_ROW_H
    top = ct + (i // g['cols']) * CARD_ROW_H - sess.scroll
    return top, top + CARD_ROW_H - 12

def _close_x_center(g, i, top):
    """Center of entry i's close-X: right end of a list row, or the
    thumb card's top-right corner hanging slightly outside. `top`
    is the entry's row/card top, as returned by _sw_row_span."""
    if g['kind'] == 'list':
        return _sw_panel[2] - 46, top + LIST_ROW_H // 2
    cx = _sw_panel[0] + 16 + (i % g['cols']) * (204 + 12)
    return cx + 204 - 12, top + 8

def _refresh_sw_vis(g):
    """After a fast scroll move: show/hide only the rows whose
    fully-visible status changed, and rebuild ROW_RECTS and the
    close-X targets (they move with the rows too)."""
    global _sw_vis
    ct, cb = _sw_view
    vis = set()
    ROW_RECTS.clear()
    SW_X_RECTS.clear()
    for i in range(len(session.apps)):
        top, bottom = _sw_row_span(session, g, i)
        if top < ct or bottom > cb:
            continue
        vis.add(i)
        if g['kind'] == 'list':
            ROW_RECTS.append((_sw_panel[0] + 20, top, _sw_panel[2] - 20, bottom, i))
        else:
            cx = _sw_panel[0] + 16 + (i % g['cols']) * (204 + 12)
            ROW_RECTS.append((cx, top, cx + 204, bottom, i))
        if _app_closable(session.apps[i]):
            cx, cy = _close_x_center(g, i, top)
            SW_X_RECTS.append((cx - SW_X_HIT, cy - SW_X_HIT,
                               cx + SW_X_HIT, cy + SW_X_HIT, i))
    for i in vis ^ _sw_vis:
        cv.itemconfigure('swrow%d' % i,
                         state='normal' if i in vis else 'hidden')
    _sw_vis = vis

def scroll_main_to(new_offset):
    """Fast-path main-panel scroll: move the tagged row group
    instead of redrawing. Returns True when the offset changed
    (canvas already updated); False when clamped to current."""
    g = _switcher_geom(session)
    clamped = _clamp_scroll(new_offset, g['content_h'], g['view_h'])
    delta = clamped - session.scroll
    if not delta:
        return False
    session.scroll = clamped
    cv.move('swcontent', 0, -delta)
    _move_thumb(_sw_thumb, clamped, g['content_h'], g['view_h'])
    _refresh_sw_vis(g)
    return True

def _refresh_bt_vis():
    """BT counterpart of _refresh_sw_vis (also rebuilds _bt_rows)."""
    global _bt_vis, _bt_rows
    ct, cb = _bt_view
    vis = set()
    rows = []
    for i, (name, addr, connected) in enumerate(_bt_devs):
        top = ct + i * BT_ROW_H - _bt_scroll
        bottom = top + BT_ROW_H
        if top < ct or bottom > cb:
            continue
        vis.add(i)
        rows.append((_bt_panel[0], top, _bt_panel[2], bottom, addr, connected))
    for i in vis ^ _bt_vis:
        cv.itemconfigure('btrow%d' % i,
                         state='normal' if i in vis else 'hidden')
    _bt_vis = vis
    _bt_rows = rows

def scroll_bt_to(new_offset):
    """Fast-path bluetooth-list scroll (see scroll_main_to)."""
    global _bt_scroll
    clamped = _clamp_scroll(new_offset, _bt_content_h, _bt_view_h)
    delta = clamped - _bt_scroll
    if not delta:
        return False
    _bt_scroll = clamped
    cv.move('btcontent', 0, -delta)
    _move_thumb(_bt_thumb, clamped, _bt_content_h, _bt_view_h)
    _refresh_bt_vis()
    return True

def fit_text(text, max_w, font=None):
    font = font or NAME_FONT
    text = ' '.join(str(text).split())
    if font.measure(text) <= max_w:
        return text
    ell = '…'
    while text and font.measure(text + ell) > max_w:
        text = text[:-1]
    return text + ell

def read_battery():
    """(percent, status) from the first /sys/class/power_supply/BAT*
    battery (BAT1 on the Steam Deck), or None."""
    for cap in sorted(glob.glob('/sys/class/power_supply/BAT*/capacity')):
        try:
            with open(cap) as f:
                pct = max(0, min(100, int(f.read().strip())))
            with open(os.path.join(os.path.dirname(cap), 'status')) as f:
                status = f.read().strip()
            return pct, status
        except Exception:
            continue
    return None

def footer_clock_text():
    # System local timezone (SteamOS /etc/localtime) via
    # time.localtime() — follows whatever the user picked.
    # pt-BR: day-month-year, 24h. en-US: month-day-year, 12h AM/PM.
    now = time.localtime()
    if LANG == 'pt':
        return '%s, %d %s %d · %02d:%02d' % (
            STR['wd'][now.tm_wday], now.tm_mday, STR['mon'][now.tm_mon - 1],
            now.tm_year, now.tm_hour, now.tm_min)
    hour12 = now.tm_hour % 12 or 12
    return '%s, %s %d, %d · %d:%02d %s' % (
        STR['wd'][now.tm_wday], STR['mon'][now.tm_mon - 1], now.tm_mday,
        now.tm_year, hour12, now.tm_min,
        'AM' if now.tm_hour < 12 else 'PM')

def _audio_env():
    # The Decky loader service does not carry XDG_RUNTIME_DIR, which
    # wpctl/pactl need to reach the user's PipeWire/Pulse socket.
    env = dict(os.environ)
    if not env.get('XDG_RUNTIME_DIR'):
        env['XDG_RUNTIME_DIR'] = '/run/user/%d' % os.getuid()
    return env

def read_volume():
    """(percent 0..100, muted) of the default sink, or (None, False)
    when neither wpctl (WirePlumber) nor pactl is usable."""
    try:
        out = subprocess.run(['wpctl', 'get-volume', '@DEFAULT_AUDIO_SINK@'],
                             capture_output=True, text=True, timeout=3, env=_audio_env()).stdout
        m = re.search(r'Volume:\s*([0-9]*\.?[0-9]+)', out)
        if m:
            return max(0, min(100, round(float(m.group(1)) * 100))), '[MUTED]' in out
    except Exception:
        pass
    try:
        out = subprocess.run(['pactl', 'get-sink-volume', '@DEFAULT_SINK@'],
                             capture_output=True, text=True, timeout=3, env=_audio_env()).stdout
        m = re.search(r'(\d+)%', out)
        if m:
            mo = subprocess.run(['pactl', 'get-sink-mute', '@DEFAULT_SINK@'],
                                capture_output=True, text=True, timeout=3, env=_audio_env()).stdout
            return max(0, min(100, int(m.group(1)))), 'Mute: yes' in mo
    except Exception:
        pass
    return None, False

def _steam_audio_device_id():
    global _audio_device_id
    if _audio_device_id is not None:
        return _audio_device_id or None
    try:
        raw = _cdp_evaluate(
            "(async()=>{const d=await window.SteamClient.System.Audio.GetDevices();"
            "return String(d.activeOutputDeviceId);})()", 'SharedJSContext', timeout=3)
        _audio_device_id = int(raw)
    except Exception:
        _audio_device_id = False
    return _audio_device_id or None

_audio_store_ready = False  # window.__alttabAudioStore captured and usable
_audio_capture_running = False

def _ensure_audio_store():
    """True once SteamUI's audio store has been captured (see
    _capture_audio_store). Never blocks: while it is missing, it
    only (re)starts the background capture."""
    if not _audio_store_ready:
        threading.Thread(target=_audio_store_boot, daemon=True).start()
    return _audio_store_ready

_AUDIO_STORE_KEY = 'm_nSuppressVolumeOverlayRefCount'

def _capture_audio_store():
    """Locate SteamUI's audio-device store singleton on the Vite
    client and stash it on window.__alttabAudioStore.

    Steam's ES modules cannot be enumerated like webpack's module
    cache and the store is not exported, but every exported
    function carries its whole module scope as a closure, readable
    over CDP ([[Scopes]]). So: find the loaded ES module whose
    source carries the store's unique field name, then scan that
    module's scope for the object exposing the store's methods.
    Worker thread only (never the Tk thread)."""
    global _audio_store_ready
    try:
        sock = _cdp_connect('SharedJSContext', timeout=10)
    except Exception as e:
        log('audio store capture failed:', e)
        return False
    try:
        sess = _CdpSession(sock)
        sess.call('Runtime.enable')
        res = sess.evaluate(
            "window.__alttabAudioStore && typeof window.__alttabAudioStore.SuppressVolumeOverlay === 'function' ? 'have' : 'need'")
        if res.get('result', {}).get('value') == 'have':
            _audio_store_ready = True
            return True
        res = sess.evaluate("""(async()=>{
          const urls = new Set();
          for (const n of document.querySelectorAll('script[type=module][src], link[rel=modulepreload][href]')) {
            const u = n.src || n.href;
            if (u && u.includes('.js') && u.startsWith(location.origin)) urls.add(u);
          }
          const groups = [];
          for (const u of urls) {
            try {
              const txt = await (await fetch(u)).text();
              if (!txt.includes('%s')) continue;
              const ns = await import(u);
              const fns = Object.values(ns).filter(v => typeof v === 'function');
              if (fns.length) groups.push({url: u, fns});
            } catch (e) {}
          }
          window.__alttabModFns = groups;
          return groups.length;
        })()""" % _AUDIO_STORE_KEY)
        n = res.get('result', {}).get('value')
        if not isinstance(n, int) or n < 1:
            log('audio store capture: no loaded ES module carries', _AUDIO_STORE_KEY)
            return False
        capture_fn = ('function(){ if (this && this.m_nSuppressVolumeOverlayRefCount !== undefined '
                      '&& typeof this.SuppressVolumeOverlay === "function") { window.__alttabAudioStore = this; '
                      'return "CAPTURED"; } return "no"; }')
        for gi in range(n):
            res = sess.evaluate('window.__alttabModFns[%d].fns[0]' % gi, by_value=False)
            oid = (res.get('result') or {}).get('objectId')
            if not oid:
                continue
            props = sess.call('Runtime.getProperties', {'objectId': oid, 'ownProperties': False})
            scopes = next((p for p in props.get('internalProperties', [])
                           if p.get('name') == '[[Scopes]]'), None)
            if not scopes:
                continue
            sp = sess.call('Runtime.getProperties',
                           {'objectId': scopes['value']['objectId'], 'ownProperties': True})
            for entry in sp.get('result', []):
                scope = entry.get('value') or {}
                if scope.get('description') == 'Global' or not scope.get('objectId'):
                    continue
                vp = sess.call('Runtime.getProperties',
                               {'objectId': scope['objectId'], 'ownProperties': True})
                entries = vp.get('result', [])
                # The store's minified name changes between Steam
                # builds: try the current one first, then every
                # object-valued binding by fingerprint.
                entries.sort(key=lambda p: 0 if p.get('name') == 'tR' else 1)
                probes = 0
                for p in entries:
                    v = p.get('value') or {}
                    if v.get('type') != 'object' or not v.get('objectId'):
                        continue
                    if probes >= 400:
                        break
                    probes += 1
                    r = sess.call('Runtime.callFunctionOn', {
                        'objectId': v['objectId'],
                        'functionDeclaration': capture_fn,
                        'returnByValue': True})
                    if (r.get('result') or {}).get('value') == 'CAPTURED':
                        _audio_store_ready = True
                        log('audio store captured (ES module group %d, var %s)' % (gi, p.get('name')))
                        return True
        log('audio store capture: store not found in any module scope')
        return False
    except Exception as e:
        log('audio store capture failed:', e)
        return False
    finally:
        try:
            sock.close()
        except Exception:
            pass

def _audio_store_boot():
    """Capture at startup, retrying a few times while the Steam UI
    may still be loading. Idempotent: one capture at a time."""
    global _audio_capture_running
    if _audio_capture_running:
        return
    _audio_capture_running = True
    try:
        for _ in range(3):
            if _audio_store_ready or _capture_audio_store():
                return
            time.sleep(10)
    finally:
        _audio_capture_running = False

_overlay_q = queue.Queue()
_overlay_worker_started = False
_overlay_worker_lock = threading.Lock()
_overlay_op_lock = threading.Lock()
_overlay_ref_held = False
_overlay_want = False

def _overlay_do_suppress():
    global _suppress_active, _overlay_ref_held
    with _overlay_op_lock:
        if not _overlay_want:
            return
        if _overlay_ref_held:
            _suppress_active = True
            return
        if not _ensure_audio_store():
            return
        try:
            r = _cdp_evaluate(
                "(()=>{const s=window.__alttabAudioStore; if(!s||typeof s.SuppressVolumeOverlay!=='function')return 'no';"
                "s.SuppressVolumeOverlay(); return 'rc='+s.m_nSuppressVolumeOverlayRefCount;})()",
                'SharedJSContext', timeout=3)
            if str(r).startswith('rc='):
                _overlay_ref_held = True
                if _overlay_want:
                    _suppress_active = True
                log('volume overlay suppressed:', r)
        except Exception as e:
            log('suppress volume overlay failed:', e)

def _overlay_do_unsuppress():
    global _suppress_active, _overlay_ref_held
    with _overlay_op_lock:
        _suppress_active = False
        if not _overlay_ref_held:
            return
        _overlay_ref_held = False
        try:
            r = _cdp_evaluate(
                "(()=>{const s=window.__alttabAudioStore; if(!s||typeof s.UnSuppressVolumeOverlay!=='function')return 'no';"
                "s.UnSuppressVolumeOverlay(); return 'rc='+s.m_nSuppressVolumeOverlayRefCount;})()",
                'SharedJSContext', timeout=3)
            log('volume overlay unsuppressed:', r)
        except Exception as e:
            log('unsuppress volume overlay failed:', e)

def _overlay_worker():
    while True:
        cmd = _overlay_q.get()
        if cmd == 'suppress':
            _overlay_do_suppress()
        elif cmd == 'unsuppress':
            _overlay_do_unsuppress()

def _ensure_overlay_worker():
    global _overlay_worker_started
    if _overlay_worker_started:
        return
    with _overlay_worker_lock:
        if not _overlay_worker_started:
            _overlay_worker_started = True
            threading.Thread(target=_overlay_worker, daemon=True).start()

def suppress_volume_overlay():
    """Queue Steam's volume-overlay suppression refcount increment on a
    dedicated FIFO worker so opening never blocks on CDP."""
    global _overlay_want
    _overlay_want = True
    _ensure_overlay_worker()
    _overlay_q.put('suppress')

def unsuppress_volume_overlay(sync=False):
    global _suppress_active, _overlay_want
    _overlay_want = False
    _suppress_active = False
    if sync:
        _overlay_do_unsuppress()
        return
    _ensure_overlay_worker()
    _overlay_q.put('unsuppress')

def _send_volume(pct, muted):
    pct = max(0, min(100, int(round(pct))))
    # Prefer Steam's own audio API: a change originated by Steam
    # itself does not make it front its native volume OSD over
    # our switcher (verified on device: SetDeviceVolume(device,
    # AllOutput=1, fraction) applies with no focus steal).
    sent = False
    dev = _steam_audio_device_id()
    if dev:
        try:
            _cdp_evaluate(
                "(()=>{window.SteamClient.System.Audio.SetDeviceVolume(%d,1,%.3f);return 'sent';})()"
                % (dev, pct / 100.0), 'SharedJSContext', timeout=3)
            sent = True
        except Exception:
            pass
    if muted:
        # The Steam Audio API has no mute; pulse mute via wpctl.
        try:
            subprocess.run(['wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '1'],
                           capture_output=True, timeout=3, env=_audio_env())
            return True
        except Exception:
            pass
        try:
            subprocess.run(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', '1'],
                           capture_output=True, timeout=3, env=_audio_env())
            return True
        except Exception as e:
            log('volume mute failed:', e)
            return sent
    if sent:
        # Steam API has no mute; make sure the pulse mute flag is
        # cleared so unmuting by volume-up actually makes sound.
        try:
            subprocess.run(['wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '0'],
                           capture_output=True, timeout=3, env=_audio_env())
        except Exception:
            pass
        return True
    try:
        subprocess.run(['wpctl', 'set-mute', '@DEFAULT_AUDIO_SINK@', '0'],
                       capture_output=True, timeout=3, env=_audio_env())
        r = subprocess.run(['wpctl', 'set-volume', '@DEFAULT_AUDIO_SINK@', '%.2f' % (pct / 100)],
                           capture_output=True, timeout=3, env=_audio_env())
        if r.returncode != 0:
            raise RuntimeError('wpctl set-volume rc=%d' % r.returncode)
        return True
    except Exception:
        pass
    try:
        subprocess.run(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', '0'],
                       capture_output=True, timeout=3, env=_audio_env())
        subprocess.run(['pactl', 'set-sink-volume', '@DEFAULT_SINK@', '%d%%' % pct],
                       capture_output=True, timeout=3, env=_audio_env())
        return True
    except Exception as e:
        log('volume set failed:', e)
        return False

def refresh_volume(force=False):
    """Sync volume_pct/volume_muted from the audio server.

    Draw paths call this on every redraw (every motion event
    while dragging/scrolling), and read_volume is a ~20ms
    wpctl subprocess — so non-force calls reuse a read from
    the last 0.3s. Callers that compute from the value (step
    buttons, arrow keys, mute toggle, opening the slider)
    pass force=True for a fresh read."""
    global volume_pct, volume_muted, _vol_remembered, _vol_read_ts
    if _vol_pending or _vol_drag:
        # Local slider value is ahead of the audio server; a
        # refresh here would clobber the in-progress adjustment.
        return volume_pct
    now = time.time()
    if not force and volume_pct is not None and now - _vol_read_ts < 0.3:
        return volume_pct
    started = time.time()
    pct, muted = read_volume()
    if _vol_pending or _vol_drag or _vol_read_ts > started:
        # User interacted with the slider while read_volume() was in
        # flight; do not overwrite the newer local value.
        return volume_pct
    if pct is not None:
        _vol_read_ts = time.time()
        volume_pct, volume_muted = pct, muted
        if pct > 0 and not muted:
            _vol_remembered = pct
    return volume_pct

def apply_volume(pct, send=True):
    """Update the tracked volume and (unless send=False) send it
    to the audio server, throttled ~12/s. send=False is the
    fallback for the master-slider drag when Steam's volume OSD
    cannot be suppressed: local-only while dragging
    (refresh_volume must not clobber a local value ahead of the
    server), with on_canvas_release sending the final level once
    -- live sends would make the OSD front over the switcher
    mid-drag. With suppression active the drag sends live like
    arrow steps and per-app sliders (per-app sends never trigger
    the device-volume OSD)."""
    global volume_pct, volume_muted, _vol_last_send, _vol_last_pct, _vol_pending, _vol_remembered, _vol_read_ts
    pct = max(0, min(100, int(round(pct))))
    volume_pct = pct
    _vol_read_ts = time.time()  # local value is authoritative short-term
    if pct > 0:
        volume_muted = False
        _vol_remembered = pct
    if not send:
        _vol_pending = True
        return
    now = time.time()
    if pct == _vol_last_pct or (now - _vol_last_send < 0.08 and _vol_last_pct is not None):
        return
    _vol_last_send, _vol_last_pct = now, pct
    _send_volume(pct, volume_muted)
    _vol_pending = False

def toggle_volume_mute():
    """Mute remembers the level: muting drops to 0, unmuting
    restores the last non-zero level."""
    global volume_muted, volume_pct, _vol_remembered, _vol_last_pct, _vol_pending, _vol_read_ts
    refresh_volume(force=True)
    if not volume_muted:
        if volume_pct:
            _vol_remembered = volume_pct
        volume_muted = True
        target = 0
    else:
        volume_muted = False
        target = _vol_remembered or volume_pct or 0
    volume_pct = target
    _vol_last_pct = target
    _vol_pending = False
    _vol_read_ts = time.time()  # local value is authoritative short-term
    _send_volume(target, volume_muted)
    log('volume mute toggle ->', volume_muted, 'level', target, '% (remembered', _vol_remembered, ')')

def flush_volume():
    """Send pending slider changes to the audio server, once.
    Called when the slider closes or the session ends — after
    that, Steam's native OSD may flash over the target app like
    any normal volume change, but never over our open switcher."""
    global _vol_pending, _vol_last_pct
    if _vol_pending and volume_pct is not None:
        _vol_last_pct = volume_pct
        _send_volume(volume_pct, volume_muted)
        log('volume applied ->', volume_pct, '% muted=', volume_muted)
    _vol_pending = False

# --- per-app volume -------------------------------------------------
# Steam's own Audio service exposes per-stream volume (the same
# backend its mixer uses): GetApps() -> [{id, strName, flVolume,
# unPID}] where id is the PipeWire sink-input id, and
# SetAppVolume(id, fraction) sets it (2 args — the device
# channel enum does not apply here). Steam persists the level
# per app identity across stream restarts, so nothing needs to
# be remembered on our side. Names are enriched with pactl
# properties (application.name groups e.g. all Chrome tabs,
# whose processes differ) when available.

def _apps_snapshot_of(streams):
    return tuple(sorted((s['id'], s['app'], s['name'], round(s['vol'], 2))
                        for s in streams))

def _pactl_stream_props():
    """{sink_input_id: {property: value}} from pactl (best
    effort enrichment; {} when unavailable)."""
    props = {}
    try:
        out = subprocess.run(['pactl', 'list', 'sink-inputs'],
                             capture_output=True, text=True, timeout=5,
                             env=_audio_env()).stdout
    except Exception:
        return props
    cur = None
    in_props = False
    for line in out.splitlines():
        m = re.match(r'Sink Input #(\d+)', line)
        if m:
            cur = int(m.group(1))
            props[cur] = {}
            in_props = False
            continue
        if cur is None:
            continue
        if line.strip() == 'Properties:':
            in_props = True
            continue
        if in_props:
            mm = re.match(r'\s*([\w.-]+)\s*=\s*"(.*)"\s*$', line)
            if mm:
                props[cur][mm.group(1)] = mm.group(2)
    return props

def _fetch_app_streams():
    """Current audio streams with per-stream volumes:
    [{id, app, name, vol}]. app = application.name (grouping
    label), name = media.name (stream label)."""
    raw = _cdp_evaluate(
        "(()=>{const A=window.SteamClient.System.Audio; return A.GetApps();})()",
        timeout=6)
    rg = raw.get('rgApps', []) if isinstance(raw, dict) else []
    pactl = _pactl_stream_props()
    streams = []
    for a in rg:
        try:
            sid = int(a.get('id'))
            vol = float(a.get('flVolume', 1))
        except Exception:
            continue
        p = pactl.get(sid, {})
        streams.append({
            'id': sid,
            'app': p.get('application.name') or str(a.get('strName') or sid),
            'name': p.get('media.name') or str(a.get('strName') or sid),
            'vol': max(0.0, min(1.0, vol)),
        })
    return streams

def _app_groups(streams=None):
    """Group streams by app (application.name): ordered list of
    {key, app, streams, vol} where vol is the streams' average
    (display value; dragging sets every stream in the group)."""
    if streams is None:
        streams = _app_streams
    groups = []
    by_key = {}
    for s in streams:
        key = s['app'].lower()
        g = by_key.get(key)
        if g is None:
            g = {'key': key, 'app': s['app'], 'streams': [], 'vol': 0.0}
            by_key[key] = g
            groups.append(g)
        g['streams'].append(s)
    for g in groups:
        g['vol'] = sum(s['vol'] for s in g['streams']) / len(g['streams'])
    return groups

def _group_of(key):
    for g in _app_groups():
        if g['key'] == key:
            return g
    return None

def _send_app_volume(sid, frac):
    frac = max(0.0, min(1.0, float(frac)))
    expr = ("(()=>{const A=window.SteamClient.System.Audio;"
            "A.SetAppVolume(%d,%.4f); return 'sent';})()" % (int(sid), frac))
    try:
        _cdp_evaluate(expr, timeout=3)
    except Exception as e:
        log('SetAppVolume failed:', e)

def _apply_target_volume(kind, key, frac, send=True):
    """Set volume for a group (all its streams) or one stream.
    Updates local state + poll baseline so the 2s poll does
    not fight our own change with a redraw."""
    global _apps_snapshot
    frac = max(0.0, min(1.0, float(frac)))
    if kind == 'group':
        g = _group_of(key)
        targets = list(g['streams']) if g else []
    else:
        targets = [s for s in _app_streams if s['id'] == key]
    for s in targets:
        s['vol'] = frac
        if send:
            _send_app_volume(s['id'], frac)
    if frac > 0:
        _app_mute_memory[(kind, key)] = frac
    _apps_snapshot = _apps_snapshot_of(_app_streams)

def _toggle_app_mute(kind, key):
    """Group/stream mute: remember last non-zero level, drop to
    0; tap again restores it (the Steam API has no mute)."""
    if kind == 'group':
        g = _group_of(key)
        if g is None:
            return
        cur = g['vol']
    else:
        s = next((s for s in _app_streams if s['id'] == key), None)
        if s is None:
            return
        cur = s['vol']
    if cur > 0:
        _app_mute_memory[(kind, key)] = cur
        target = 0.0
    else:
        target = _app_mute_memory.get((kind, key), 1.0)
    _apply_target_volume(kind, key, target)
    log('app volume %s %s -> %.0f%%' % (kind, key, target * 100))

def _app_drag_apply(kind, key, frac):
    """Live-drag send for an app slider, throttled like the
    master slider (~80ms); local state always follows the
    finger, the final value is force-sent on release."""
    global _app_last_send, _app_last_pct, _apps_snapshot
    frac = max(0.0, min(1.0, float(frac)))
    _apply_target_volume(kind, key, frac, send=False)
    now = time.time()
    if frac == _app_last_pct or (now - _app_last_send < 0.08 and _app_last_pct is not None):
        return
    _app_last_send = now
    _app_last_pct = frac
    if kind == 'group':
        g = _group_of(key)
        targets = list(g['streams']) if g else []
    else:
        targets = [s for s in _app_streams if s['id'] == key]
    for s in targets:
        _send_app_volume(s['id'], frac)
    _apps_snapshot = _apps_snapshot_of(_app_streams)

def _step_apply(delta, kind, key):
    """One step of a -/+ button: 5 points on the master strip, 5% on
    an app row. Live sends follow the same rule as the slider drags
    (master sends live only while the OSD is suppressed); fast-path
    canvas updates keep the hold-repeat cheap."""
    if kind == 'master':
        if volume_pct is None:
            return
        apply_volume(volume_pct + delta, send=_suppress_active)
        try:
            if not _update_slider_fast():
                draw(session)
        except Exception:
            draw(session)
        return
    if kind == 'group':
        g = _group_of(key)
        cur = g['vol'] if g else None
    else:
        s = next((s for s in _app_streams if s['id'] == key), None)
        cur = s['vol'] if s else None
    if cur is None:
        return
    _app_drag_apply(kind, key, cur + delta / 100.0)
    try:
        if not _update_app_slider_fast(kind, key):
            draw(session)
    except Exception:
        draw(session)

def _step_cancel():
    """Stop a -/+ hold repeat (button released, panel closed)."""
    global _step_hold, _step_after
    _step_hold = None
    if _step_after is not None:
        try:
            root.after_cancel(_step_after)
        except Exception:
            pass
        _step_after = None

def _step_tick():
    """Hold-repeat: after the initial delay, keep stepping while the
    button stays pressed."""
    global _step_after
    _step_after = None
    if _step_hold is None or session is None or not volume_open:
        _step_cancel()
        return
    delta, kind, key = _step_hold
    _step_apply(delta, kind, key)
    _step_after = root.after(120, _step_tick)

def _step_start(delta, kind, key):
    """Press on a -/+ button: step once now, then repeat after 350ms."""
    global _step_hold, _step_after, _app_last_send, _app_last_pct
    _step_cancel()
    if kind == 'master':
        refresh_volume(force=True)
    _app_last_send = 0.0  # app rows: send the first repeat immediately
    _app_last_pct = None
    _step_hold = (delta, kind, key)
    _step_apply(delta, kind, key)
    _step_after = root.after(350, _step_tick)

def _wheel_flush(kind, key):
    """Deferred final send for wheel adjusts: the last notch of a
    burst can fall inside the 80ms send throttle, leaving the
    local value ahead of the server (later refreshes/polls would
    read the old value back and revert a step). Sending the
    current local value once things settle keeps both in sync."""
    global _vol_last_send, _vol_last_pct, _vol_pending, _app_last_send, _app_last_pct
    _wheel_flush_after.pop((kind, key), None)
    if session is None or not volume_open:
        return
    if kind == 'master':
        # _vol_pending means local-only mode (OSD suppression off):
        # the final send still happens on panel close (flush_volume).
        if not _vol_pending and volume_pct is not None and volume_pct != _vol_last_pct:
            _vol_last_send = time.time()
            _vol_last_pct = volume_pct
            _send_volume(volume_pct, volume_muted)
            log('wheel master volume flushed ->', volume_pct)
        return
    if kind == 'group':
        g = _group_of(key)
        cur = g['vol'] if g else None
    else:
        s = next((s for s in _app_streams if s['id'] == key), None)
        cur = s['vol'] if s else None
    if cur is not None:
        _app_last_send = 0.0  # bypass the drag throttle for the final value
        _app_last_pct = None
        _app_drag_apply(kind, key, cur)
        log('wheel app volume flushed', kind, key, '->', cur)

def _wheel_schedule_flush(kind, key):
    aid = _wheel_flush_after.get((kind, key))
    if aid is not None:
        try:
            root.after_cancel(aid)
        except Exception:
            pass
    _wheel_flush_after[(kind, key)] = root.after(
        120, lambda: _wheel_flush(kind, key))

def _apps_poll_worker():
    """While the volume panel is open: refetch the stream list
    every 2s OFF the UI thread and hand snapshots to the main
    thread, which redraws only on an actual change (streams
    appearing/disappearing, external volume changes)."""
    while volume_open:
        try:
            streams = _fetch_app_streams()
            _apps_queue.put((streams, _apps_snapshot_of(streams)))
        except Exception:
            pass
        for _ in range(20):
            if not volume_open:
                return
            time.sleep(0.1)

def _ensure_apps_poll():
    global _apps_poll_thread
    if _apps_poll_thread is not None and _apps_poll_thread.is_alive():
        return
    _apps_poll_thread = threading.Thread(target=_apps_poll_worker, daemon=True)
    _apps_poll_thread.start()

def _drain_apps():
    """Main-thread: apply poll snapshots that differ from what
    is on screen. Returns True when a redraw is warranted."""
    global _app_streams, _apps_snapshot, _vol_popup_group
    changed = False
    while True:
        try:
            streams, snap = _apps_queue.get_nowait()
        except queue.Empty:
            break
        if _wheel_flush_after:
            continue  # wheel adjust not sent yet: keep the local values
        if snap != _apps_snapshot:
            _app_streams = streams
            _apps_snapshot = snap
            if _vol_popup_group is not None and _group_of(_vol_popup_group) is None:
                _vol_popup_group = None
            changed = True
    return changed

def read_bluetooth():
    """(paired devices, adapter powered) via bluetoothctl.
    Devices are (name, address, connected) tuples."""
    powered = False
    try:
        show = subprocess.run(['bluetoothctl', 'show'],
                              capture_output=True, text=True, timeout=5).stdout
        powered = 'Powered: yes' in show
    except Exception:
        pass
    devs = []
    seen = set()
    try:
        out = subprocess.run(['bluetoothctl', 'devices', 'Paired'],
                             capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            m = re.match(r'Device\s+((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s+(.*)$', line.strip())
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                devs.append([m.group(2).strip(), m.group(1), False])
    except Exception:
        pass
    try:
        cout = subprocess.run(['bluetoothctl', 'devices', 'Connected'],
                              capture_output=True, text=True, timeout=5).stdout
        conn = set()
        for line in cout.splitlines():
            m = re.match(r'Device\s+((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})', line.strip())
            if m:
                conn.add(m.group(1))
        for d in devs:
            d[2] = d[1] in conn
    except Exception:
        pass
    return [(n, a, c) for n, a, c in devs], powered

def _bt_state(force=False):
    global _bt_cache, _bt_cache_ts
    now = time.time()
    if force or _bt_cache is None or now - _bt_cache_ts > 5:
        _bt_cache = read_bluetooth()
        _bt_cache_ts = now
    return _bt_cache

def _bt_state_cached():
    """Last Bluetooth read, never refreshed. First-paint path:
    opening must not block on the ~60ms of bluetoothctl; the
    post-flip refresh in poll_events fills it right after."""
    return _bt_cache if _bt_cache is not None else ([], False)

def _bt_toggle_worker(addr, action):
    """Runs bluetoothctl connect/disconnect off the UI thread
    (a connect attempt can block for seconds)."""
    try:
        r = subprocess.run(['bluetoothctl', action, addr],
                           capture_output=True, text=True, timeout=30)
        out = ((r.stdout or '') + (r.stderr or '')).strip()
        detail = ' | '.join(out.splitlines()[-2:]) or ('rc=%d' % r.returncode)
    except Exception as e:
        detail = 'err: %s' % e
    _bt_done.put((addr, action, detail))

def toggle_bluetooth_device(addr, connected):
    """Tap on a paired-device row toggles it: connected ->
    disconnect, paired-only -> connect. Runs in the background;
    the row shows Connecting…/Disconnecting… until done."""
    if addr in _bt_pending:
        log('bluetooth toggle ignored (%s already %s)' % (addr, _bt_pending[addr]))
        return
    if not _bt_state()[1]:
        log('bluetooth toggle ignored (%s): adapter off' % addr)
        return
    action = 'disconnect' if connected else 'connect'
    _bt_pending[addr] = action
    log('bluetooth %s -> %s' % (action, addr))
    threading.Thread(target=_bt_toggle_worker, args=(addr, action),
                     daemon=True).start()

def _drain_bt_done():
    """Main-thread drain of finished toggle workers: clears the
    pending markers and refreshes the cached device state."""
    changed = False
    while True:
        try:
            addr, action, detail = _bt_done.get_nowait()
        except queue.Empty:
            break
        _bt_pending.pop(addr, None)
        log('bluetooth %s done %s: %s' % (action, addr, detail))
        _bt_state(force=True)
        changed = True
    return changed

def _net_store_expr():
    """JS expression resolving Steam's network store singleton
    (locates its webpack module by its Connect() debug string,
    like the audio-store hunt; stashes window.__alttabNetStore)."""
    return ("(()=>{if(window.__alttabNetStore) return window.__alttabNetStore;"
            "if(!window.__wreq){try{window.webpackChunksteamui=window.webpackChunksteamui||[];"
            "window.webpackChunksteamui.push([[987654325],{987654325:(m,e,r)=>{window.__wreq=r;}},(r)=>{}]);}catch(e){}}"
            "const req=window.__wreq; if(!req) return null;"
            "for(const id in req.m){let src=''; try{src=String(req.m[id]);}catch(e){continue}"
            "if(!src.includes('Connecting to a network with params')) continue;"
            "try{const m=req(id); for(const k in m){const ex=m[k];"
            "if(ex&&typeof ex.Get==='function'){const s=ex.Get();"
            "if(s&&typeof s.SetWifiEnabled==='function'&&typeof s.Connect==='function')"
            "{window.__alttabNetStore=s; return s;}}}}catch(e){}}"
            "return null;})()")

def _prime_net_store():
    try:
        _cdp_evaluate(_net_store_expr(), timeout=15)
    except Exception as e:
        log('net store prime failed:', e)

def _fetch_steam_nets():
    """{radio, nets:[{name,conn,dev,wap}]} from Steam's network
    store (saved wireless APs it currently knows), or None when
    unavailable (CDP/Steam down)."""
    expr = ("(()=>{const s=%s; if(!s) return null; const out=[];"
            "try{for(const k of s.m_mapNetworkAccessPoints.keys()){"
            "const ap=s.GetAccessPoint(k);"
            "if(ap&&ap.type===2&&ap.isSaved) out.push({name:ap.displayName,"
            "conn:ap.isConnected,dev:ap.deviceId,wap:ap.deviceWapId});}}catch(e){}"
            "return {radio:!!s.m_bWifiEnabled, nets:out};})()" % _net_store_expr())
    try:
        r = _cdp_evaluate(expr, timeout=8)
    except Exception:
        return None
    return r if isinstance(r, dict) else None

def read_wifi():
    """(saved wireless networks, radio_on) for the Wi-Fi panel.
    The DISPLAY list comes from NetworkManager (every saved
    802-11-wireless profile, connected first); connect/
    disconnect goes through Steam's own network API (the
    daemon's service context is denied by Polkit for nmcli
    connection up/down: 'Not authorized to control
    networking'), so each entry also carries the Steam
    device/wap ids when Steam knows the AP (in range)."""
    radio = False
    nets = []
    try:
        out = subprocess.run(['nmcli', 'radio', 'wifi'],
                             capture_output=True, text=True, timeout=5,
                             env=_audio_env()).stdout.strip()
        radio = out == 'enabled'
    except Exception:
        pass
    try:
        out = subprocess.run(['nmcli', '-t', '-f', 'NAME,TYPE,ACTIVE', 'connection', 'show'],
                             capture_output=True, text=True, timeout=5,
                             env=_audio_env()).stdout
        for line in out.splitlines():
            parts = re.split(r'(?<!\\):', line.strip())
            if len(parts) != 3:
                continue
            name = parts[0].replace('\\:', ':').replace('\\\\', '\\')
            if parts[1] == '802-11-wireless':
                nets.append({'name': name, 'conn': parts[2] == 'yes',
                             'dev': None, 'wap': None})
    except Exception:
        pass
    steam = _fetch_steam_nets()
    if steam is not None:
        radio = bool(steam.get('radio'))
        by_name = {n.get('name'): n for n in steam.get('nets', [])}
        seen = set()
        for n in nets:
            s = by_name.get(n['name'])
            if s:
                n['dev'], n['wap'] = s.get('dev'), s.get('wap')
                # Connected = NM says active OR Steam says
                # connected: right after radio-on Steam's flag
                # lags the association, and overwriting NM's
                # True with Steam's False hid the network.
                n['conn'] = bool(n['conn'] or s.get('conn'))
                seen.add(n['name'])
        for s in steam.get('nets', []):
            if s.get('name') not in seen:
                nets.append({'name': s.get('name'), 'conn': bool(s.get('conn')),
                             'dev': s.get('dev'), 'wap': s.get('wap')})
        nets = [n for n in nets if n['name']]
    nets.sort(key=lambda n: (not n['conn'], n['name'].lower()))
    return nets, radio

def _wifi_state(force=False):
    global _wifi_cache, _wifi_cache_ts
    now = time.time()
    if force or _wifi_cache is None or now - _wifi_cache_ts > 5:
        _wifi_cache = read_wifi()
        _wifi_cache_ts = now
    return _wifi_cache

def _wifi_state_cached():
    """Last Wi-Fi read, never refreshed (first-paint path: no
    nmcli/CDP before the flip; poll_events refreshes after)."""
    return _wifi_cache if _wifi_cache is not None else ([], False)

def _wifi_toggle_worker(name, action, devid, wap):
    """Connect/disconnect via Steam's network API off the UI
    thread (an attempt can take seconds; the awaited native
    call settles when Steam reports the result)."""
    try:
        if devid is None:
            detail = 'steam does not know this AP (out of range?)'
        elif action == 'connect':
            expr = ("(()=>{const s=%s; if(!s) return 'no-store';"
                    "return s.Connect({deviceId:%d,deviceWapId:%d});})()"
                    % (_net_store_expr(), int(devid), int(wap or 0)))
            detail = 'connect -> %s' % _cdp_evaluate(expr, timeout=35)
        else:
            expr = ("(()=>window.SteamClient.System.Network.Device.Disconnect(%d))()"
                    % int(devid))
            detail = 'disconnect -> %s' % _cdp_evaluate(expr, timeout=20)
    except Exception as e:
        detail = 'err: %s' % e
    _wifi_done.put((name, action, detail))

def toggle_wifi_network(name, connected, devid=None, wap=None):
    """Tap on a saved-network row toggles it: connected ->
    disconnect, saved -> connect (background Steam network
    API; the row shows Connecting…/Disconnecting… until done)."""
    if name in _wifi_pending:
        log('wifi toggle ignored (%s already %s)' % (name, _wifi_pending[name]))
        return
    if not _wifi_state()[1]:
        log('wifi toggle ignored (%s): radio off' % name)
        return
    action = 'disconnect' if connected else 'connect'
    _wifi_pending[name] = action
    log('wifi %s -> %s' % (action, name))
    threading.Thread(target=_wifi_toggle_worker, args=(name, action, devid, wap),
                     daemon=True).start()

def toggle_wifi_power():
    """Header switch: enable/disable the Wi-Fi radio via
    Steam's SetWifiEnabled (background; drain refreshes)."""
    if '__radio__' in _wifi_pending:
        log('wifi power toggle ignored (already %s)' % _wifi_pending['__radio__'])
        return
    target = not _wifi_state()[1]
    _wifi_pending['__radio__'] = 'on' if target else 'off'
    log('wifi radio ->', 'on' if target else 'off')
    def run():
        try:
            expr = ("(()=>{window.SteamClient.System.Network.SetWifiEnabled(%s);"
                    "return 'sent';})()" % ('true' if target else 'false'))
            detail = _cdp_evaluate(expr, timeout=15)
            # SetWifiEnabled is fire-and-forget and the radio
            # settles asynchronously in Steam's service — wait
            # until the store reports the target state before
            # the main thread redraws, or the switch snaps back
            # to the stale state (needed a second tap to show
            # "off"). Bluetooth needed no wait: bluetoothctl
            # blocks until the adapter settles. When turning
            # ON, also wait until a network actually shows as
            # connected (association lags the radio flag) or
            # the panel redraws with no network marked.
            deadline = time.time() + (12 if target else 8)
            while time.time() < deadline:
                st = _fetch_steam_nets()
                if st is not None and bool(st.get('radio')) == target:
                    if not target:
                        break
                    if any(n.get('conn') for n in st.get('nets', [])):
                        break
                    try:
                        act = subprocess.run(
                            ['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active'],
                            capture_output=True, text=True, timeout=5,
                            env=_audio_env()).stdout
                        if '802-11-wireless' in act:
                            break
                    except Exception:
                        pass
                time.sleep(0.25)
        except Exception as e:
            detail = 'err: %s' % e
        _wifi_done.put(('__radio__', 'on' if target else 'off', detail))
    threading.Thread(target=run, daemon=True).start()

def toggle_bluetooth_power():
    """Header switch: BT adapter power on/off via bluetoothctl
    (background; the drain refreshes the header state)."""
    if '__power__' in _bt_pending:
        log('bt power toggle ignored (already %s)' % _bt_pending['__power__'])
        return
    target = not _bt_state()[1]
    _bt_pending['__power__'] = 'on' if target else 'off'
    log('bluetooth power ->', 'on' if target else 'off')
    def run():
        try:
            r = subprocess.run(['bluetoothctl', 'power', 'on' if target else 'off'],
                               capture_output=True, text=True, timeout=15,
                               env=_audio_env())
            out = ((r.stdout or '') + (r.stderr or '')).strip()
            detail = ' | '.join(out.splitlines()[-2:]) or ('rc=%d' % r.returncode)
        except Exception as e:
            detail = 'err: %s' % e
        _bt_done.put(('__power__', 'on' if target else 'off', detail))
    threading.Thread(target=run, daemon=True).start()

def _drain_wifi():
    """Main-thread drain of finished wifi toggle workers."""
    changed = False
    while True:
        try:
            name, action, detail = _wifi_done.get_nowait()
        except queue.Empty:
            break
        _wifi_pending.pop(name, None)
        log('wifi %s done %s: %s' % (action, name, detail))
        _wifi_state(force=True)
        changed = True
    return changed

def haptic_pulse():
    """Short rumble pulse for UI touch feedback. Drives the Deck's
    motors through Steam Input's own haptic API: the evdev FF path
    on the virtual pad accepts the effect but never reaches them.
    Fired in a worker so a wedged webhelper can never block the UI."""
    def worker():
        global _haptic_index
        try:
            if _haptic_index is None:
                raw = _cdp_evaluate(
                    "(()=>{const cs=window.ControllerStore;let i=15;"
                    "try{const l=cs?cs.GetControllers():[];"
                    "const c=l.find(c=>c.eControllerType===4)||l[0];"
                    "if(c)i=c.nControllerIndex;}catch(e){}return i;})()",
                    'SharedJSContext', timeout=2)
                _haptic_index = int(raw)
            _cdp_evaluate('SteamClient.Input.TriggerSimpleHapticEvent(%d, 2, 2, 4, -5)' % _haptic_index,
                          'SharedJSContext', timeout=2)
        except Exception:
            _haptic_index = None
    threading.Thread(target=worker, daemon=True).start()

_FOOTER_BUTTONS = ('date', 'volume', 'bluetooth', 'wifi')

def _ui_surface_at(x, y):
    """True when (x, y) is a touch-down on one of our UI surfaces
    (switcher panel, widget panel or footer button). Presses there
    are consumed by the UI, so they earn the haptic feedback; a tap
    on the empty background (which cancels) does not."""
    if FOOTER and y >= SCREEN_H - FOOTER_H:
        return any(n in _FOOTER_BUTTONS and x0 <= x <= x1 and y0 <= y <= y1
                   for (x0, y0, x1, y1, n) in FOOTER_RECTS)
    for panel in (_sw_panel, _slider_panel, _bt_panel, _wifi_panel, _cal_panel):
        if panel and panel[0] <= x <= panel[2] and panel[1] <= y <= panel[3]:
            return True
    for (x0, y0, x1, y1, _which) in MENU_BTN_RECTS:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False

def draw_placeholder_wifi(cx, fy, color):
    """Wi-Fi fan icon. Returns the created item ids (for
    tagging by callers in the scrollable wifi panel)."""
    doty = fy + 13
    ids = []
    for r in (10, 18, 26):
        pts = []
        for deg in range(45, 136, 9):
            a = math.radians(deg)
            pts += [cx + r * math.cos(a), doty - r * math.sin(a)]
        ids.append(cv.create_line(pts, fill=color, width=3))
    ids.append(cv.create_oval(cx - 3.5, doty - 3.5, cx + 3.5, doty + 3.5, fill=color, outline=''))
    return ids

def draw_placeholder_bluetooth(cx, fy, color):
    """Bluetooth bind-rune icon. Placeholder: no radio state yet.
    Returns the line item id (for tagging by callers)."""
    pts = [cx - 7.0, fy - 7.0, cx + 7.0, fy + 7.0, cx, fy + 14.0,
           cx, fy - 14.0, cx + 7.0, fy - 7.0, cx - 7.0, fy + 7.0]
    return cv.create_line(pts, fill=color, width=3, capstyle='projecting')

def draw_placeholder_volume(cx, fy, color, muted=False, pct=None):
    """Speaker icon reflecting the real volume state: X when
    muted, no waves at 0, one wave below 50%, two waves above
    (two waves when the state is unknown/placeholder).
    Returns the created item ids (for tagging by callers)."""
    ids = [cv.create_polygon([(cx - 18, fy - 5), (cx - 10, fy - 5), (cx - 1, fy - 14),
                              (cx - 1, fy + 14), (cx - 10, fy + 5), (cx - 18, fy + 5)],
                             fill=color, outline='')]
    if muted:
        ids.append(cv.create_line([(cx + 4, fy - 6), (cx + 13, fy + 6)], fill=color, width=3))
        ids.append(cv.create_line([(cx + 4, fy + 6), (cx + 13, fy - 6)], fill=color, width=3))
        return ids
    waves = (9, 16) if (pct is None or pct >= 50) else ((9,) if pct > 0 else ())
    for r in waves:
        pts = []
        for deg in range(-50, 51, 10):
            a = math.radians(deg)
            pts += [cx + 2 + r * math.cos(a), fy + r * math.sin(a)]
        ids.append(cv.create_line(pts, fill=color, width=3))
    return ids

def draw_volume_slider(P):
    """Volume overlay just above the bottom bar (anchored at the
    bar, growing upward): per-app volume list on top — apps
    grouped by application.name, each row a mute button, expand
    arrow (multi-stream apps), slider and percent; tapping the
    arrow swaps the list for that app's individual streams
    (popup with back/X in its header) — and the master slider
    at the bottom (mute icon, -/+ steps, draggable track; sends on
    release only without OSD suppression). The
    app list height is capped and scrolls. All targets are
    touch-sized (56px)."""
    global _slider_panel, _slider_mute, _slider_minus, _slider_plus, _slider_track, _slider_fill, _slider_thumb, _slider_label, _slider_geom, _slider_label_colors
    global _vol_popup_group, _vol_scroll, _vol_content_h, _vol_view_h, _vol_thumb, _vol_view, _vol_vis, _vol_row_defs, _vol_rows, _vol_tracks, _vol_row_items, _vol_mutes, _vol_expands, _vol_steps, _vol_back, _vol_close
    refresh_volume()
    _ensure_apps_poll()
    W = 800
    ROW_H = VOL_ROW_H
    MAX_VIEW_ROWS = 5
    x0 = (SCREEN_W - W) // 2
    x1 = x0 + W
    y1 = SCREEN_H - FOOTER_H - 16
    # Current view: grouped apps, or one app's streams (popup).
    groups = _app_groups()
    if _vol_popup_group is not None:
        g = _group_of(_vol_popup_group)
        if g is None:
            _vol_popup_group = None
        else:
            defs = [('stream', s['id'], s['name'], s['vol'], s['vol'] <= 0.001, False)
                    for s in g['streams']]
    if _vol_popup_group is None:
        defs = [('group', g['key'], g['app'], g['vol'], g['vol'] <= 0.001, len(g['streams']) > 1)
                for g in groups]
    _vol_row_defs = defs
    popup = _vol_popup_group is not None
    header_h = 48 if popup else 0
    content_h = max(1, len(defs)) * ROW_H
    view_h = min(content_h, MAX_VIEW_ROWS * ROW_H) if defs else ROW_H
    _vol_content_h, _vol_view_h = content_h, view_h
    _vol_scroll = _clamp_scroll(_vol_scroll, content_h, view_h)
    master_h = 72
    panel_h = 12 + header_h + view_h + 12 + master_h
    y0 = y1 - panel_h
    _slider_panel = (x0, y0, x1, y1)
    content_top = y0 + 12 + header_h
    content_bottom = content_top + view_h
    _vol_view = (content_top, content_bottom)
    cv.create_rectangle(x0, y0, x1, y1, fill=P['panel'], outline=P['panel_edge'], width=3)
    _vol_back = _vol_close = None
    if popup:
        g = _group_of(_vol_popup_group)
        _vol_back = (x0 + 8, y0 + 8, x0 + 56, y0 + 40)
        cv.create_line([(x0 + 34, y0 + 14), (x0 + 20, y0 + 24), (x0 + 34, y0 + 34)],
                       fill=P['text_title'], width=4, capstyle='projecting', joinstyle='round')
        cv.create_text(x0 + 72, y0 + 24, text=fit_text(g['app'], W - 160, PANEL_BOLD_FONT),
                       fill=P['text_title'], font=PANEL_BOLD_FONT, anchor='w')
        _vol_close = (x1 - 56, y0 + 8, x1 - 8, y0 + 40)
        cv.create_line([(x1 - 42, y0 + 15), (x1 - 22, y0 + 33)], fill=P['text_muted'], width=4)
        cv.create_line([(x1 - 42, y0 + 33), (x1 - 22, y0 + 15)], fill=P['text_muted'], width=4)
        cv.create_line(x0 + 16, y0 + 48, x1 - 16, y0 + 48, fill=P['card_edge'], width=2)
    _vol_tracks, _vol_row_items, _vol_mutes, _vol_expands = {}, {}, {}, {}
    _vol_steps = {}
    _vol_rows = []
    _vol_vis = set()
    if not defs:
        cv.create_text(SCREEN_W // 2, content_top + ROW_H // 2, text=STR['vol_no_apps'],
                       fill=P['text_muted'], font=FOOTER_FONT, anchor='center')
    for i, (kind, key, label, vol, muted, expandable) in enumerate(defs):
        _draw_vol_row(P, i, content_top + i * ROW_H - _vol_scroll, x0, x1,
                      kind, key, label, vol, muted, expandable)
    for i in range(len(defs)):
        if i not in _vol_vis:
            cv.itemconfigure('volrow%d' % i, state='hidden')
    if content_h > view_h:
        _vol_thumb = draw_scrollbar(x1 - 14, content_top + 4, x1 - 5, content_bottom - 4,
                                     _vol_scroll, content_h, view_h, P)
    else:
        _vol_thumb = None
    # Separator, then the master slider strip (unchanged layout,
    # now at the panel's bottom edge).
    my0 = y1 - master_h
    cy = (my0 + y1) // 2
    cv.create_line(x0 + 16, content_bottom + 6, x1 - 16, content_bottom + 6, fill=P['card_edge'], width=2)
    _slider_mute = (x0 + 8, my0 + 8, x0 + 64, y1 - 8)
    draw_placeholder_volume(x0 + 36, cy, P['text_muted'] if volume_muted else P['text_name'],
                            volume_muted, volume_pct)
    # -/+ step buttons flank the master track: tap steps 5 points,
    # holding repeats (_step_tick). Live sends are fine now that the
    # volume OSD is suppressed; without suppression it stays
    # local-only and sends once on release.
    _slider_minus = (x0 + 72, my0 + 8, x0 + 128, y1 - 8)
    _slider_plus = (x1 - 152, my0 + 8, x1 - 96, y1 - 8)
    for rect, glyph in ((_slider_minus, '-'), (_slider_plus, '+')):
        bcx, bcy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        br = 22
        cv.create_oval(bcx - br, bcy - br, bcx + br, bcy + br,
                       fill=P['card'], outline=P['card_edge'], width=2)
        cv.create_line([(bcx - 10, bcy), (bcx + 10, bcy)], fill=P['text_title'], width=4)
        if glyph == '+':
            cv.create_line([(bcx, bcy - 10), (bcx, bcy + 10)], fill=P['text_title'], width=4)
    tx0, tx1, th = x0 + 148, x1 - 172, 14
    _slider_track = (tx0, tx1, cy)
    cv.create_rectangle(tx0, cy - th // 2, tx1, cy + th // 2, fill=P['card'], outline=P['card_edge'], width=2)
    pct = volume_pct or 0
    fx = tx0 + round((tx1 - tx0) * pct / 100)
    r = 17
    _slider_geom = (tx0, tx1, cy, th, r)
    _slider_label_colors = (P['text_title'], P['text_muted'])
    _slider_fill = cv.create_rectangle(tx0, cy - th // 2, fx, cy + th // 2, fill=P['accent'], outline='')
    _slider_thumb = cv.create_oval(fx - r, cy - r, fx + r, cy + r, fill=P['text_title'], outline=P['accent'], width=3)
    label = '--%' if volume_pct is None else '%d%%' % volume_pct
    _slider_label = cv.create_text(x1 - 24, cy, text=label, fill=P['text_muted'] if volume_muted else P['text_title'],
                                   font=('Sans', 21, 'bold'), anchor='e')

def _update_slider_fast():
    """Drag-time volume update without a redraw: reposition the
    fill/thumb and relabel the percent (a full draw costs
    ~200ms — far too slow per motion event)."""
    if _slider_fill is None or _slider_thumb is None or _slider_geom is None:
        return False
    tx0, tx1, cy, th, r = _slider_geom
    pct = volume_pct or 0
    fx = tx0 + round((tx1 - tx0) * pct / 100)
    cv.coords(_slider_fill, tx0, cy - th // 2, fx, cy + th // 2)
    cv.moveto(_slider_thumb, fx - r, cy - r)
    if _slider_label is not None:
        normal, muted = _slider_label_colors
        cv.itemconfigure(_slider_label,
                         text='--%' if volume_pct is None else '%d%%' % volume_pct,
                         fill=muted if volume_muted else normal)
    return True

def _draw_vol_row(P, i, y_top, x0, x1, kind, key, label, vol, muted, expandable):
    """One app/stream row: mute button, expand arrow (groups
    with several streams), name, slider track, -/+ steps, percent.
    Items are tagged for fast scrolling; hit rects are registered
    only when the row is fully visible."""
    global _vol_vis, _vol_steps
    ROW_H = VOL_ROW_H
    cy = y_top + ROW_H // 2
    rtag = ('volcontent', 'volrow%d' % i)
    full = y_top >= _vol_view[0] and y_top + ROW_H <= _vol_view[1]
    if full:
        _vol_vis.add(i)
        _vol_rows.append((x0 + 8, y_top, x1 - 8, y_top + ROW_H, kind, key))
        _vol_mutes[(kind, key)] = (x0 + 8, y_top + 8, x0 + 64, y_top + 60)
        if expandable:
            _vol_expands[key] = (x0 + 70, y_top + 8, x0 + 114, y_top + 60)
    icon_ids = draw_placeholder_volume(x0 + 36, cy, P['text_muted'] if muted else P['text_name'],
                                       muted, int(round(vol * 100)))
    for iid in icon_ids:
        cv.addtag_withtag('volcontent', iid)
        cv.addtag_withtag('volrow%d' % i, iid)
    if expandable:
        cv.create_line([(x0 + 86, cy - 10), (x0 + 98, cy), (x0 + 86, cy + 10)],
                       fill=P['text_muted'], width=4, capstyle='projecting', joinstyle='round', tag=rtag)
    # Name sits right after the mute icon (and arrow, when
    # present); the track starts earlier and ends with clear
    # air before the percent label (its thumb used to cover
    # the "1" of 100%).
    name_x = x0 + 122 if expandable else x0 + 80
    tx0, tx1, th, r = x0 + 272, x1 - 244, VOL_TRACK_H, VOL_THUMB_R
    if full:
        _vol_tracks[(kind, key)] = (tx0, tx1, cy)
    cv.create_text(name_x, cy, text=fit_text(label, tx0 - name_x - 10, VOL_NAME_FONT),
                   fill=P['text_title'] if vol > 0 else P['text_muted'],
                   font=VOL_NAME_FONT, anchor='w', tag=rtag)
    cv.create_rectangle(tx0, cy - th // 2, tx1, cy + th // 2, fill=P['card'], outline=P['card_edge'], width=2, tag=rtag)
    fx = tx0 + round((tx1 - tx0) * vol)
    fill_id = cv.create_rectangle(tx0, cy - th // 2, fx, cy + th // 2, fill=P['accent'], outline='', tag=rtag)
    thumb_id = cv.create_oval(fx - r, cy - r, fx + r, cy + r, fill=P['text_title'], outline=P['accent'], width=3, tag=rtag)
    pct_id = cv.create_text(x1 - 16, cy, text='%d%%' % int(round(vol * 100)),
                            fill=P['text_muted'] if muted else P['text_title'],
                            font=('Sans', 20, 'bold'), anchor='e', tag=rtag)
    # -/+ step buttons right of the track (tap steps 5%, hold repeats),
    # sized to the Material 48x48dp touch minimum. Generous gaps so a
    # near-miss never hits the slider or the label: 12px clear of the
    # thumb at 100%, 12px between the buttons, 40px before the percent.
    minus = (x1 - 214, y_top + 6, x1 - 166, y_top + 62)
    plus = (x1 - 154, y_top + 6, x1 - 106, y_top + 62)
    for rect, glyph in ((minus, '-'), (plus, '+')):
        bcx, bcy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        br = 20
        cv.create_oval(bcx - br, bcy - br, bcx + br, bcy + br,
                       fill=P['card'], outline=P['card_edge'], width=2, tag=rtag)
        cv.create_line([(bcx - 9, bcy), (bcx + 9, bcy)], fill=P['text_title'], width=3, tag=rtag)
        if glyph == '+':
            cv.create_line([(bcx, bcy - 9), (bcx, bcy + 9)], fill=P['text_title'], width=3, tag=rtag)
    if full:
        _vol_steps[(kind, key)] = (minus, plus)
    _vol_row_items[(kind, key)] = (fill_id, thumb_id, pct_id)
    cv.create_line(x0 + 16, y_top + ROW_H, x1 - 16, y_top + ROW_H, fill=P['card_edge'], width=1, tag=rtag)

def _refresh_vol_vis():
    """After a fast vol-list scroll: show/hide changed rows and
    rebuild hit rects (same layout math as _draw_vol_row)."""
    global _vol_vis, _vol_rows, _vol_tracks, _vol_mutes, _vol_expands, _vol_steps
    ct, cb = _vol_view
    W = _vol_menu_w
    x0 = (SCREEN_W - W) // 2
    x1 = x0 + W
    vis = set()
    rows, tracks, mutes, expands, steps = [], {}, {}, {}, {}
    for i, (kind, key, label, vol, muted, expandable) in enumerate(_vol_row_defs):
        y_top = ct + i * VOL_ROW_H - _vol_scroll
        if y_top < ct or y_top + VOL_ROW_H > cb:
            continue
        vis.add(i)
        cy = y_top + VOL_ROW_H // 2
        rows.append((x0 + 8, y_top, x1 - 8, y_top + VOL_ROW_H, kind, key))
        tracks[(kind, key)] = (x0 + 272, x1 - 244, cy)
        mutes[(kind, key)] = (x0 + 8, y_top + 8, x0 + 64, y_top + 60)
        steps[(kind, key)] = ((x1 - 214, y_top + 6, x1 - 166, y_top + 62),
                             (x1 - 154, y_top + 6, x1 - 106, y_top + 62))
        if expandable:
            expands[key] = (x0 + 70, y_top + 8, x0 + 114, y_top + 60)
    for i in vis ^ _vol_vis:
        cv.itemconfigure('volrow%d' % i, state='normal' if i in vis else 'hidden')
    _vol_vis, _vol_rows, _vol_tracks, _vol_mutes, _vol_expands = vis, rows, tracks, mutes, expands
    _vol_steps = steps

def scroll_vol_to(new_offset):
    """Fast-path app-list scroll (see scroll_main_to)."""
    global _vol_scroll
    clamped = _clamp_scroll(new_offset, _vol_content_h, _vol_view_h)
    delta = clamped - _vol_scroll
    if not delta:
        return False
    _vol_scroll = clamped
    cv.move('volcontent', 0, -delta)
    _move_thumb(_vol_thumb, clamped, _vol_content_h, _vol_view_h)
    _refresh_vol_vis()
    return True

def _update_app_slider_fast(kind, key):
    """Reposition one app row's fill/thumb/percent after a local
    volume change (no redraw)."""
    items = _vol_row_items.get((kind, key))
    track = _vol_tracks.get((kind, key))
    if not items or not track:
        return False
    if kind == 'group':
        g = _group_of(key)
        if g is None:
            return False
        vol = g['vol']
    else:
        s = next((s for s in _app_streams if s['id'] == key), None)
        if s is None:
            return False
        vol = s['vol']
    fill_id, thumb_id, pct_id = items
    tx0, tx1, cy = track
    th, r = VOL_TRACK_H, VOL_THUMB_R
    fx = tx0 + round((tx1 - tx0) * vol)
    cv.coords(fill_id, tx0, cy - th // 2, fx, cy + th // 2)
    cv.moveto(thumb_id, fx - r, cy - r)
    normal, muted_c = _slider_label_colors
    cv.itemconfigure(pct_id, text='%d%%' % int(round(vol * 100)),
                     fill=muted_c if vol <= 0.001 else normal)
    return True

def draw_bluetooth_panel(P):
    """Paired-devices list above the bottom bar. Connected
    devices are marked with a check; tapping a row toggles
    connect/disconnect for that device (see
    toggle_bluetooth_device). The panel height is capped at
    MAX_ROWS rows (its previous height); longer lists scroll
    by mouse wheel / touch drag instead of truncating."""
    global _bt_panel, _bt_rows, _bt_scroll, _bt_content_h, _bt_view_h, _bt_thumb, _bt_view, _bt_vis, _bt_devs, _bt_button, _bt_power_btn
    _bt_rows = []
    _bt_vis = set()
    # Cached state (5s TTL): opening the panel and toggle
    # completion force a refresh; forcing here would run three
    # ~20ms bluetoothctl subprocesses on EVERY redraw, which
    # makes scroll drags stutter.
    devs, powered = _bt_state()
    W = 620
    HEADER_H = 48
    ROW_H = BT_ROW_H
    MAX_ROWS = 8
    content_h = len(devs) * ROW_H
    view_h = max(ROW_H, min(len(devs), MAX_ROWS) * ROW_H) if devs else ROW_H
    _bt_content_h, _bt_view_h = content_h, view_h
    _bt_scroll = _clamp_scroll(_bt_scroll, content_h, view_h)
    BUTTON_H = 56
    panel_h = HEADER_H + view_h + 12 + BUTTON_H + 12
    x0 = (SCREEN_W - W) // 2
    x1 = x0 + W
    y1 = SCREEN_H - FOOTER_H - 16
    y0 = y1 - panel_h
    _bt_panel = (x0, y0, x1, y1)
    content_top = y0 + HEADER_H
    content_bottom = content_top + view_h
    cv.create_rectangle(x0, y0, x1, y1, fill=P['panel'], outline=P['panel_edge'], width=3)
    if not devs:
        cv.create_text(SCREEN_W // 2, content_top + ROW_H // 2, text=STR['bt_none'],
                       fill=P['text_muted'], font=FOOTER_FONT, anchor='center')
    for i, dev in enumerate(devs):
        name, addr, connected = dev
        ry0 = content_top + i * ROW_H - _bt_scroll
        # All rows are created (tagged) even when offscreen —
        # fast scrolling moves/shows them without a redraw;
        # non-fully-visible rows are hidden below.
        cy = ry0 + ROW_H // 2
        if ry0 >= content_top and ry0 + ROW_H <= content_bottom:
            _bt_rows.append((x0, ry0, x1, ry0 + ROW_H, addr, connected))
            _bt_vis.add(i)
        rtag = ('btcontent', 'btrow%d' % i)
        pending = _bt_pending.get(addr)
        icon_id = draw_placeholder_bluetooth(x0 + 36, cy,
                                             P['accent'] if (connected and not pending) else P['text_muted'])
        cv.addtag_withtag('btcontent', icon_id)
        cv.addtag_withtag('btrow%d' % i, icon_id)
        fg = P['text_title'] if connected else P['text_name']
        label = fit_text(name, W - 72 - 150, PANEL_FONT)
        cv.create_text(x0 + 72, cy, text=label, fill=fg, font=PANEL_FONT, anchor='w', tag=rtag)
        if pending:
            cv.create_text(x1 - 20, cy,
                           text=STR['bt_connecting' if pending == 'connect' else 'bt_disconnecting'],
                           fill=P['text_muted'], font=FOOTER_FONT, anchor='e', tag=rtag)
        elif connected:
            off = 12 if content_h > view_h else 0  # keep clear of the scrollbar
            cv.create_line([(x1 - 158 - off, cy), (x1 - 150 - off, cy + 7), (x1 - 136 - off, cy - 10)],
                           fill=P['accent'], width=4, capstyle='projecting', joinstyle='round', tag=rtag)
            cv.create_text(x1 - 128 - off, cy, text=STR['bt_connected'], fill=P['accent'],
                           font=('Sans', 18, 'bold'), anchor='w', tag=rtag)
        else:
            cv.create_text(x1 - 20, cy, text=STR['bt_paired'], fill=P['text_muted'],
                           font=FOOTER_FONT, anchor='e', tag=rtag)
    for i in range(len(devs)):
        if i not in _bt_vis:
            cv.itemconfigure('btrow%d' % i, state='hidden')
    _bt_view = (content_top, content_bottom)
    _bt_devs = list(devs)
    if content_h > view_h:
        _bt_thumb = draw_scrollbar(x1 - 14, content_top + 4, x1 - 5, content_bottom - 4,
                                   _bt_scroll, content_h, view_h, P)
    else:
        _bt_thumb = None
    # "Connect new device" button: leaves the switcher and opens
    # Steam's own Bluetooth settings page for pairing.
    by0 = content_bottom + 12
    _bt_button = (x0 + 12, by0, x1 - 12, by0 + BUTTON_H)
    cv.create_rectangle(_bt_button[0], by0, _bt_button[2], by0 + BUTTON_H,
                        fill=_mix(P['accent'], P['panel'], 0.22), outline=P['accent'], width=2)
    cv.create_text(SCREEN_W // 2, by0 + BUTTON_H // 2,
                   text=fit_text('+  ' + STR['bt_new_device'], W - 64, PANEL_FONT),
                   fill=P['text_title'], font=('Sans', 20, 'bold'), anchor='center')
    cv.create_rectangle(x0, y0, x1, y1, outline=P['panel_edge'], width=3)
    draw_placeholder_bluetooth(x0 + 36, y0 + HEADER_H // 2, P['accent'] if powered else P['text_muted'])
    cv.create_text(x0 + 64, y0 + HEADER_H // 2, text='Bluetooth', fill=P['text_title'],
                   font=('Sans', 20, 'bold'), anchor='w')
    cv.create_text(x1 - 92, y0 + HEADER_H // 2, text=STR['bt_on'] if powered else STR['bt_off'],
                   fill=P['text_name'] if powered else P['text_muted'], font=FOOTER_FONT, anchor='e')
    _bt_power_btn = _draw_power_toggle(x1 - 48, y0 + HEADER_H // 2, powered,
                                       '__power__' in _bt_pending, P)
    cv.create_line(x0 + 16, y0 + HEADER_H, x1 - 16, y0 + HEADER_H, fill=P['card_edge'], width=2)

def _cal_shift_month(delta):
    global _cal_view
    if _cal_view is None:
        t = datetime.date.today()
        _cal_view = (t.year, t.month)
    y, m = _cal_view
    m += delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    _cal_view = (y, m)

def draw_cal_panel(P):
    """Calendar flyout above the date/time widget, in the
    Windows 11 scheme: a header row with today's full date and
    a collapse chevron, a month/year row with prev/next-month
    triangles, the weekday row (Sunday first), and a 6x7 day
    grid — today filled with the accent color, adjacent-month
    days muted, the tapped day ringed. Anchored to the left,
    above the footer widget it opened from."""
    global _cal_panel, _cal_prev_btn, _cal_next_btn, _cal_collapse_btn, _cal_cells, _cal_view, _cal_selected
    _cal_cells = []
    today = datetime.date.today()
    if _cal_view is None:
        _cal_view = (today.year, today.month)
    if _cal_selected is None:
        _cal_selected = today
    y, m = _cal_view
    CELL = 56
    PAD = 16
    W = PAD * 2 + 7 * CELL
    TOP_H = 56
    MONTH_H = 52
    WD_H = 36
    panel_h = TOP_H if _cal_collapsed else TOP_H + MONTH_H + WD_H + 6 * CELL + 14
    x0 = 16
    x1 = x0 + W
    y1 = SCREEN_H - FOOTER_H - 16
    y0 = y1 - panel_h
    _cal_panel = (x0, y0, x1, y1)
    cv.create_rectangle(x0, y0, x1, y1, fill=P['panel'], outline=P['panel_edge'], width=3)
    # Header row: today's full date + collapse chevron button.
    sun0 = (today.weekday() + 1) % 7  # 0 = Sunday
    if LANG == 'pt':
        top_text = '%s, %d de %s' % (STR['cal_wd_full'][sun0], today.day,
                                     STR['cal_months'][today.month - 1])
    else:
        top_text = '%s, %s %d' % (STR['cal_wd_full'][sun0],
                                  STR['cal_months'][today.month - 1], today.day)
    bx1 = x1 - PAD
    top_font = CAL_TOP_FONT
    top_text = fit_text(top_text, bx1 - 48 - (x0 + PAD + 4), top_font)
    cv.create_text(x0 + PAD + 4, y0 + TOP_H // 2, text=top_text,
                   fill=P['text_title'], font=top_font, anchor='w')
    _cal_collapse_btn = (bx1 - 48, y0 + 4, bx1, y0 + TOP_H - 4)
    cv.create_rectangle(bx1 - 36, y0 + 10, bx1, y0 + TOP_H - 10,
                        fill=P['card'], outline=P['card_edge'], width=1)
    ccx, ccy = bx1 - 18, y0 + TOP_H // 2
    if _cal_collapsed:
        pts = [(ccx - 8, ccy + 4), (ccx, ccy - 5), (ccx + 8, ccy + 4)]
    else:
        pts = [(ccx - 8, ccy - 4), (ccx, ccy + 5), (ccx + 8, ccy - 4)]
    cv.create_line(pts, fill=P['text_name'], width=2, capstyle='projecting', joinstyle='round')
    cv.create_line(x0 + 12, y0 + TOP_H, x1 - 12, y0 + TOP_H, fill=P['card_edge'], width=2)
    if _cal_collapsed:
        _cal_prev_btn = _cal_next_btn = None
        return
    # Month/year row + prev/next-month triangles (small glyphs,
    # 48px touch targets, like the Windows 11 flyout).
    my = y0 + TOP_H
    if LANG == 'pt':
        month_text = '%s de %d' % (STR['cal_months'][m - 1].capitalize(), y)
    else:
        month_text = '%s %d' % (STR['cal_months'][m - 1], y)
    cv.create_text(x0 + PAD + 4, my + MONTH_H // 2, text=month_text,
                   fill=P['text_title'], font=PANEL_BOLD_FONT, anchor='w')
    for btn, cx in (('prev', x1 - PAD - 76), ('next', x1 - PAD - 28)):
        rect = (cx - 24, my + 2, cx + 24, my + MONTH_H - 2)
        cy = my + MONTH_H // 2
        if btn == 'prev':
            _cal_prev_btn = rect
            tri = [(cx - 9, cy + 5), (cx, cy - 6), (cx + 9, cy + 5)]
        else:
            _cal_next_btn = rect
            tri = [(cx - 9, cy - 5), (cx, cy + 6), (cx + 9, cy - 5)]
        cv.create_polygon(tri, fill=P['text_name'], outline='')
    # Weekday row (Sunday first, the Windows order).
    wy = my + MONTH_H
    for c in range(7):
        cv.create_text(x0 + PAD + c * CELL + CELL // 2, wy + WD_H // 2,
                       text=STR['cal_wd2'][c], fill=P['text_muted'],
                       font=('Sans', 17), anchor='center')
    # Day grid: always 6 rows x 7, Sunday first.
    gy = wy + WD_H
    first = datetime.date(y, m, 1)
    start = first - datetime.timedelta(days=(first.weekday() + 1) % 7)
    for idx in range(42):
        d = start + datetime.timedelta(days=idx)
        r, c = divmod(idx, 7)
        cx0 = x0 + PAD + c * CELL
        cy0 = gy + r * CELL
        cx, cy = cx0 + CELL // 2, cy0 + CELL // 2
        _cal_cells.append((cx0, cy0, cx0 + CELL, cy0 + CELL, d))
        if d == today:
            cv.create_oval(cx - 25, cy - 25, cx + 25, cy + 25,
                           fill=P['accent'], outline='')
            cv.create_text(cx, cy, text=str(d.day), fill=P['text_title'],
                           font=('Sans', 20, 'bold'), anchor='center')
        elif d == _cal_selected:
            cv.create_oval(cx - 25, cy - 25, cx + 25, cy + 25,
                           fill='', outline=P['accent'], width=3)
            cv.create_text(cx, cy, text=str(d.day), fill=P['text_title'],
                           font=('Sans', 20), anchor='center')
        else:
            fg = P['text_name'] if (d.year, d.month) == (y, m) \
                else _mix(P['text_muted'], P['panel'], 0.45)
            cv.create_text(cx, cy, text=str(d.day), fill=fg,
                           font=('Sans', 20), anchor='center')

def draw_wifi_panel(P):
    """Saved-networks list above the bottom bar (the Wi-Fi
    counterpart of the Bluetooth panel): connected networks
    are marked with a check; tapping a row toggles
    connect/disconnect; the bottom button opens Steam's
    Internet settings page to find/join new networks. Panel
    height is capped; longer lists scroll."""
    global _wifi_panel, _wifi_rows, _wifi_scroll, _wifi_content_h, _wifi_view_h, _wifi_thumb, _wifi_view, _wifi_vis, _wifi_nets, _wifi_button, _wifi_power_btn
    _wifi_rows = []
    _wifi_vis = set()
    nets, radio = _wifi_state()
    W = 620
    HEADER_H = 48
    ROW_H = BT_ROW_H
    MAX_ROWS = 8
    content_h = len(nets) * ROW_H
    view_h = max(ROW_H, min(len(nets), MAX_ROWS) * ROW_H) if nets else ROW_H
    _wifi_content_h, _wifi_view_h = content_h, view_h
    _wifi_scroll = _clamp_scroll(_wifi_scroll, content_h, view_h)
    BUTTON_H = 56
    panel_h = HEADER_H + view_h + 12 + BUTTON_H + 12
    x0 = (SCREEN_W - W) // 2
    x1 = x0 + W
    y1 = SCREEN_H - FOOTER_H - 16
    y0 = y1 - panel_h
    _wifi_panel = (x0, y0, x1, y1)
    content_top = y0 + HEADER_H
    content_bottom = content_top + view_h
    cv.create_rectangle(x0, y0, x1, y1, fill=P['panel'], outline=P['panel_edge'], width=3)
    if not nets:
        cv.create_text(SCREEN_W // 2, content_top + ROW_H // 2, text=STR['wifi_none'],
                       fill=P['text_muted'], font=FOOTER_FONT, anchor='center')
    for i, net in enumerate(nets):
        name, connected = net['name'], net['conn']
        dev, wap = net.get('dev'), net.get('wap')
        ry0 = content_top + i * ROW_H - _wifi_scroll
        cy = ry0 + ROW_H // 2
        if ry0 >= content_top and ry0 + ROW_H <= content_bottom:
            _wifi_rows.append((x0, ry0, x1, ry0 + ROW_H, name, connected, dev, wap))
            _wifi_vis.add(i)
        rtag = ('wificontent', 'wifrow%d' % i)
        pending = _wifi_pending.get(name)
        for iid in draw_placeholder_wifi(x0 + 36, cy,
                                         P['accent'] if (connected and not pending) else P['text_muted']):
            cv.addtag_withtag('wificontent', iid)
            cv.addtag_withtag('wifrow%d' % i, iid)
        fg = P['text_title'] if connected else P['text_name']
        label = fit_text(name, W - 72 - 150, PANEL_FONT)
        cv.create_text(x0 + 72, cy, text=label, fill=fg, font=PANEL_FONT, anchor='w', tag=rtag)
        if pending:
            cv.create_text(x1 - 20, cy,
                           text=STR['bt_connecting' if pending == 'connect' else 'bt_disconnecting'],
                           fill=P['text_muted'], font=FOOTER_FONT, anchor='e', tag=rtag)
        elif connected:
            off = 12 if content_h > view_h else 0  # keep clear of the scrollbar
            cv.create_line([(x1 - 158 - off, cy), (x1 - 150 - off, cy + 7), (x1 - 136 - off, cy - 10)],
                           fill=P['accent'], width=4, capstyle='projecting', joinstyle='round', tag=rtag)
            cv.create_text(x1 - 128 - off, cy, text=STR['bt_connected'], fill=P['accent'],
                           font=('Sans', 18, 'bold'), anchor='w', tag=rtag)
        else:
            cv.create_text(x1 - 20, cy, text=STR['wifi_saved'], fill=P['text_muted'],
                           font=FOOTER_FONT, anchor='e', tag=rtag)
    for i in range(len(nets)):
        if i not in _wifi_vis:
            cv.itemconfigure('wifrow%d' % i, state='hidden')
    _wifi_view = (content_top, content_bottom)
    _wifi_nets = list(nets)
    if content_h > view_h:
        _wifi_thumb = draw_scrollbar(x1 - 14, content_top + 4, x1 - 5, content_bottom - 4,
                                     _wifi_scroll, content_h, view_h, P)
    else:
        _wifi_thumb = None
    # "Find new networks" button: leaves the switcher and opens
    # Steam's Internet settings page (scanning/joining there).
    by0 = content_bottom + 12
    _wifi_button = (x0 + 12, by0, x1 - 12, by0 + BUTTON_H)
    cv.create_rectangle(_wifi_button[0], by0, _wifi_button[2], by0 + BUTTON_H,
                        fill=_mix(P['accent'], P['panel'], 0.22), outline=P['accent'], width=2)
    cv.create_text(SCREEN_W // 2, by0 + BUTTON_H // 2,
                   text=fit_text('+  ' + STR['wifi_new'], W - 64, PANEL_FONT),
                   fill=P['text_title'], font=('Sans', 20, 'bold'), anchor='center')
    cv.create_rectangle(x0, y0, x1, y1, outline=P['panel_edge'], width=3)
    draw_placeholder_wifi(x0 + 36, y0 + HEADER_H // 2, P['accent'] if radio else P['text_muted'])
    cv.create_text(x0 + 64, y0 + HEADER_H // 2, text='Wi-Fi', fill=P['text_title'],
                   font=('Sans', 20, 'bold'), anchor='w')
    cv.create_text(x1 - 92, y0 + HEADER_H // 2, text=STR['bt_on'] if radio else STR['bt_off'],
                   fill=P['text_name'] if radio else P['text_muted'], font=FOOTER_FONT, anchor='e')
    _wifi_power_btn = _draw_power_toggle(x1 - 48, y0 + HEADER_H // 2, radio,
                                         '__radio__' in _wifi_pending, P)
    cv.create_line(x0 + 16, y0 + HEADER_H, x1 - 16, y0 + HEADER_H, fill=P['card_edge'], width=2)

def _refresh_wifi_vis():
    """After a fast wifi-list scroll: show/hide changed rows
    and rebuild _wifi_rows (BT counterpart _refresh_bt_vis)."""
    global _wifi_vis, _wifi_rows
    ct, cb = _wifi_view
    vis = set()
    rows = []
    for i, net in enumerate(_wifi_nets):
        top = ct + i * BT_ROW_H - _wifi_scroll
        bottom = top + BT_ROW_H
        if top < ct or bottom > cb:
            continue
        vis.add(i)
        rows.append((_wifi_panel[0], top, _wifi_panel[2], bottom,
                     net['name'], net['conn'], net.get('dev'), net.get('wap')))
    for i in vis ^ _wifi_vis:
        cv.itemconfigure('wifrow%d' % i,
                         state='normal' if i in vis else 'hidden')
    _wifi_vis = vis
    _wifi_rows = rows

def scroll_wifi_to(new_offset):
    """Fast-path wifi-list scroll (see scroll_bt_to)."""
    global _wifi_scroll
    clamped = _clamp_scroll(new_offset, _wifi_content_h, _wifi_view_h)
    delta = clamped - _wifi_scroll
    if not delta:
        return False
    _wifi_scroll = clamped
    cv.move('wificontent', 0, -delta)
    _move_thumb(_wifi_thumb, clamped, _wifi_content_h, _wifi_view_h)
    _refresh_wifi_vis()
    return True

def _footer_pill_pts(rx0, ry0, rx1, ry1):
    """Rounded-rect points following a footer widget's own
    bounds (inset from its touch target). Shared by the
    pressed feedback and the panel-open outline."""
    qx0, qy0, qx1, qy1 = rx0 + 4, ry0 + 6, rx1 - 4, ry1 - 6
    qr = max(8, (qy1 - qy0) // 2 - 2)
    pts = []
    for ccx, ccy, a0 in ((qx1 - qr, qy0 + qr, -90), (qx1 - qr, qy1 - qr, 0),
                         (qx0 + qr, qy1 - qr, 90), (qx0 + qr, qy0 + qr, 180)):
        for ang in range(a0, a0 + 91, 15):
            a = math.radians(ang)
            pts += [ccx + qr * math.cos(a), ccy + qr * math.sin(a)]
    return pts

def draw_footer(P, cache_only=False):
    """Info bar fixed to the bottom of the screen (full width,
    below the switcher panel, which is centered): date/time left,
    battery right, with volume/Bluetooth/Wi-Fi as dimmed
    placeholders (no system logic yet) in a group left of the
    battery; real state arrives one widget at a time.

    cache_only is the first-paint path used when a session opens:
    widget states come from memory only, so the ~130ms of system
    reads (wpctl/bluetoothctl/nmcli) never delay the flip; the
    one-shot refresh in poll_events repaints right after."""
    px0, px1, panel_bottom = 0, SCREEN_W, SCREEN_H
    global _footer_stamp
    _footer_stamp = time.strftime('%Y%m%d%H%M')
    FOOTER_RECTS.clear()
    fy0 = panel_bottom - FOOTER_H
    fy = fy0 + FOOTER_H // 2
    cv.create_rectangle(px0 + 3, fy0, px1 - 3, panel_bottom - 3, fill=P['panel'], outline='')
    cv.create_line(px0 + 3, fy0, px1 - 3, fy0, fill=P['card_edge'], width=2)
    clock_text = footer_clock_text()
    cv.create_text(px0 + 28, fy, text=clock_text, fill=P['text_muted'], font=FOOTER_FONT, anchor='w')
    # The date/time widget toggles the calendar flyout
    # (draw_cal_panel) and gets the same outline-while-open
    # treatment as the other widget panels.
    FOOTER_RECTS.append((8, fy0, 28 + FOOTER_FONT.measure(clock_text) + 16, panel_bottom, 'date'))
    bat = read_battery()
    pct_text = ''
    status = ''
    pct_left = px1 - 28
    if bat:
        pct, status = bat
        pct_text = '%d%%' % pct
        pct_left = (px1 - 28 - 51 - 14) - FOOTER_FONT.measure(pct_text)
    # Placeholder widgets (volume, Bluetooth, Wi-Fi) left of the
    # battery group: dimmed, no system state behind them yet.
    # Each gets a 64px-wide, full-bar-height touch target, 10px
    # apart, glyph centered (see FOOTER_H comment).
    ph = _mix(P['text_muted'], P['panel'], 0.65)
    cursor = pct_left - (39 if status in ('Charging', 'Not charging', 'Full') else 23)
    # Wi-Fi widget: lit while the radio is on (dark when off);
    # its touch target toggles the saved-networks panel.
    _wnets, _wifi_on = _wifi_state_cached() if cache_only else _wifi_state()
    x1 = cursor
    x0 = x1 - 64
    FOOTER_RECTS.append((x0, fy0, x1, panel_bottom, 'wifi'))
    draw_placeholder_wifi((x0 + x1) // 2, fy, P['text_name'] if _wifi_on else ph)
    cursor = x0 - 10
    # Bluetooth widget: lit while the adapter is powered (the
    # paired-device list itself is fetched when its panel opens).
    _devs, _bt_powered = _bt_state_cached() if cache_only else _bt_state()
    x1 = cursor
    x0 = x1 - 64
    FOOTER_RECTS.append((x0, fy0, x1, panel_bottom, 'bluetooth'))
    draw_placeholder_bluetooth((x0 + x1) // 2, fy, P['text_name'] if _bt_powered else ph)
    cursor = x0 - 10
    # Volume widget is live: icon reflects the real sink state and
    # its touch target toggles the slider overlay (see below).
    if not cache_only:
        refresh_volume()
    vol_color = ph if volume_pct is None else (P['text_muted'] if volume_muted else P['text_name'])
    x1 = cursor
    x0 = x1 - 64
    FOOTER_RECTS.append((x0, fy0, x1, panel_bottom, 'volume'))
    draw_placeholder_volume((x0 + x1) // 2, fy, vol_color, volume_muted, volume_pct)
    if bat:
        FOOTER_RECTS.append((pct_left - (35 if status in ('Charging', 'Not charging', 'Full') else 0),
                             fy0, px1, panel_bottom, 'battery'))
    if bat:
        bw, bh = 51, 28
        bx1, bx0 = px1 - 28, px1 - 28 - bw
        by0, by1 = fy - bh // 2, fy + bh // 2
        fill = P['accent'] if status == 'Charging' else P['text_name']
        cv.create_rectangle(bx0, by0, bx0 + bw, by1, outline=P['text_muted'], width=3)
        inner = max(0, round((bw - 6) * pct / 100))
        if inner > 0:
            cv.create_rectangle(bx0 + 3, by0 + 3, bx0 + 3 + inner, by1 - 3, fill=fill, outline='')
        cv.create_rectangle(bx1 + 1, fy - 8, bx1 + 7, fy + 8, fill=P['text_muted'], outline='')
        text_right = bx0 - 14
        cv.create_text(text_right, fy, text=pct_text, fill=P['text_name'], font=FOOTER_FONT, anchor='e')
        if status == 'Charging':
            # Lightning bolt just left of the percentage.
            cx = text_right - FOOTER_FONT.measure(pct_text) - 25
            pts = [(cx + 6, fy - 16), (cx + 18, fy - 16), (cx + 9, fy - 2),
                   (cx + 17, fy - 2), (cx + 3, fy + 16), (cx + 9, fy + 2),
                   (cx + 2, fy + 2)]
            cv.create_polygon(pts, fill=P['accent'], outline='')
        elif status in ('Not charging', 'Full'):
            # Check mark instead of the bolt: plugged in but held
            # at the charge limit (e.g. 90%) or full — connected,
            # not actively charging.
            cx = text_right - FOOTER_FONT.measure(pct_text) - 25
            cv.create_line([(cx + 2, fy + 1), (cx + 9, fy + 9), (cx + 20, fy - 11)],
                           fill=P['accent'], width=4, capstyle='projecting', joinstyle='round')
    # Outline while a widget's panel is open (volume/Bluetooth
    # icon stays outlined until its panel closes), plus the
    # filled press feedback on top while a finger is down.
    active = 'volume' if volume_open else ('bluetooth' if bt_open else ('wifi' if wifi_open else ('date' if cal_open else None)))
    if active and active != _footer_pressed:
        for (rx0, ry0, rx1, ry1, rname) in FOOTER_RECTS:
            if rname == active:
                cv.create_polygon(_footer_pill_pts(rx0, ry0, rx1, ry1),
                                  fill='', outline=P['accent'], width=3)
                break
    if _footer_pressed:
        # Press feedback like a web :active state: a rounded-rect
        # that follows the touched element's own bounds (icon
        # target or the whole date text), tinted stipple so the
        # glyph shows through dimmed, as if it sank in.
        for (rx0, ry0, rx1, ry1, rname) in FOOTER_RECTS:
            if rname == _footer_pressed:
                cv.create_polygon(_footer_pill_pts(rx0, ry0, rx1, ry1),
                                  fill=_mix(P['accent'], P['panel'], 0.30),
                                  stipple='gray50', outline=P['accent'], width=2)
                break

def draw_title_text(sess, max_w):
    hint = STR['hint_touch'] if sess.via_touch else (STR['hint_sticky'] if sess.sticky else STR['hint_alt'])
    full = STR['title'] + hint
    if TITLE_FONT.measure(full) <= max_w:
        return full
    if TITLE_FONT.measure(STR['title']) <= max_w:
        return STR['title']
    return fit_text(STR['title'], max_w, TITLE_FONT)

CLOSE_X_R = 16  # visual radius of the round close button (48x48 touch target)

def draw_close_x(cx, cy, idx, tag, hit=True):
    """Round red close button: one component drawn on every
    switcher entry (thumb card or list row). The first tap arms it
    (glyph turns into a check), the second tap closes the app.
    Registers its 48x48 touch target (Material dp guideline; the
    visible circle stays smaller) in SW_X_RECTS only when the
    entry is fully visible (offscreen rows are hidden afterwards
    and must not stay tappable)."""
    r = CLOSE_X_R
    armed = _sw_x_pending == idx
    cv.create_oval(cx - r, cy - r, cx + r, cy + r,
                   fill='#e5484d' if armed else '#b3262e',
                   outline='#ffffff' if armed else '', width=2, tag=tag)
    if armed:
        cv.create_line(cx - 6, cy + 1, cx - 1, cy + 6, cx + 7, cy - 6,
                       fill='#ffffff', width=3, capstyle='round',
                       joinstyle='round', tag=tag)
    else:
        cv.create_line(cx - 6, cy - 6, cx + 6, cy + 6, fill='#ffffff',
                       width=3, capstyle='round', tag=tag)
        cv.create_line(cx - 6, cy + 6, cx + 6, cy - 6, fill='#ffffff',
                       width=3, capstyle='round', tag=tag)
    if hit:
        SW_X_RECTS.append((cx - SW_X_HIT, cy - SW_X_HIT,
                           cx + SW_X_HIT, cy + SW_X_HIT, idx))

def draw_menu_buttons(P):
    """STEAM (left) / OPTIONS (right) buttons anchored at the
    screen sides, vertically centred. Tapping one hides our UI
    and opens the corresponding Steam menu (see open_steam_menu)
    — the button equivalent of the edge-swipe menu gestures."""
    MENU_BTN_RECTS.clear()
    cy = SCREEN_H // 2
    y0, y1 = cy - MENU_BTN_H // 2, cy + MENU_BTN_H // 2
    for label, which, x0 in (('STEAM', 'MAIN', MENU_BTN_MARGIN),
                             ('OPTIONS', 'QA', SCREEN_W - MENU_BTN_MARGIN - MENU_BTN_W)):
        x1 = x0 + MENU_BTN_W
        MENU_BTN_RECTS.append((x0, y0, x1, y1, which))
        cv.create_rectangle(x0, y0, x1, y1, fill=P['panel'], outline=P['accent'], width=2)
        cv.create_text((x0 + x1) // 2, cy, text=label, fill=P['text_name'],
                       font=('Sans', 16, 'bold'), anchor='center')

_sw_card_items = {}  # idx -> (rect_id, label_id, placeholder_id_or_None)

def _apply_sel_change(sess, old_sel):
    """Fast selector update for thumb cards (itemconfigure instead of
    rebuilding the whole canvas); falls back to cache-only full draw
    when scrolling, in list layout, or when an overlay panel is open."""
    new_sel = sess.sel
    old_scroll = getattr(sess, 'scroll', 0)
    _ensure_sel_visible(sess)
    if (LAYOUT == 'thumbs' and getattr(sess, 'scroll', 0) == old_scroll
            and not (volume_open or bt_open or wifi_open or cal_open)
            and old_sel in _sw_card_items and new_sel in _sw_card_items):
        P = sess.palette
        for idx, is_sel in ((old_sel, False), (new_sel, True)):
            rect_id, label_id, ph_id = _sw_card_items[idx]
            cv.itemconfigure(rect_id, fill=P['card_sel'] if is_sel else P['card'],
                             outline=P['accent'] if is_sel else P['card_edge'],
                             width=3 if is_sel else 1)
            cv.itemconfigure(label_id, fill=P['text_sel'] if is_sel else P['text_name'])
            if ph_id is not None:
                cv.itemconfigure(ph_id, text=('▸' if is_sel else '▫'))
        root.update_idletasks()
        return
    draw(sess, footer_cache_only=True)

def draw(sess, footer_cache_only=False):
    global _sw_panel, _sw_thumb, _sw_view, _sw_vis
    P = sess.palette
    ROW_RECTS.clear()
    SW_X_RECTS.clear()
    _sw_card_items.clear()
    cv.delete('all')
    cv.create_rectangle(0, 0, SCREEN_W, SCREEN_H, fill=P['bg'])
    if not sess.apps:
        cv.create_text(SCREEN_W // 2, SCREEN_H // 2, text=STR['empty'], fill=P['text_muted'], font=('Sans', 24))
        if FOOTER:
            draw_footer(P, cache_only=footer_cache_only)
        draw_menu_buttons(P)
        if volume_open:
            draw_volume_slider(P)
        if bt_open:
            draw_bluetooth_panel(P)
        if wifi_open:
            draw_wifi_panel(P)
        if cal_open:
            draw_cal_panel(P)
        root.update_idletasks()
        return
    if LAYOUT != 'thumbs':
        # List layout: icon + name rows (no thumbnail captures).
        # Panel height is capped; rows scroll within it.
        n = len(sess.apps)
        row_h = LIST_ROW_H
        g = _switcher_geom(sess)
        panel_h, view_h, content_h = g['panel_h'], g['view_h'], g['content_h']
        sess.scroll = _clamp_scroll(getattr(sess, 'scroll', 0), content_h, view_h)
        y0 = (SCREEN_H - panel_h) // 2
        px0 = (SCREEN_W - 800) // 2
        _sw_panel = (px0, y0, px0 + 800, y0 + panel_h)
        content_top = y0 + 104
        content_bottom = content_top + view_h
        cv.create_rectangle(px0, y0, px0 + 800, y0 + panel_h, fill=P['panel'], outline=P['panel_edge'], width=3)
        for i, appid in enumerate(sess.apps):
            y = content_top + i * row_h + row_h // 2 - sess.scroll
            # All rows are created (tagged) even when offscreen —
            # fast scrolling moves/shows them without a redraw;
            # non-fully-visible rows are hidden after the loop.
            name = sess.names.get(appid, 'App ' + appid)
            fg = P['text_sel'] if i == sess.sel else P['text_name']
            rtag = ('swcontent', 'swrow%d' % i)
            visible = y - 26 >= content_top and y + 26 <= content_bottom
            if i == sess.sel:
                cv.create_rectangle(px0 + 20, y - 26, px0 + 780, y + 26, fill=P['sel_row'], outline='', tag=rtag)
            img = sess.images.get(appid)
            if img is not None:
                cv.create_text(px0 + 28, y, text=('▸' if i == sess.sel else ''), fill=fg, font=('Sans', 22), anchor='w', tag=rtag)
                cv.create_image(px0 + 78, y, image=img, anchor='center', tag=rtag)
                tx = px0 + 112
                label = fit_text(name, px0 + 780 - tx - 52)
            else:
                tx = px0 + 60
                marker = '▸ ' if i == sess.sel else '  '
                label = fit_text(marker + name, px0 + 780 - tx - 52)
            if visible:
                ROW_RECTS.append((px0 + 20, y - 26, px0 + 780, y + 26, i))
            cv.create_text(tx, y, text=label, fill=fg, font=('Sans', 22), anchor='w', tag=rtag)
            if _app_closable(appid):
                draw_close_x(*_close_x_center(g, i, y - row_h // 2), i, rtag, hit=visible)
        _sw_view = (content_top, content_bottom)
        _sw_vis = {idx for (_x0, _y0, _x1, _y1, idx) in ROW_RECTS}
        for i in range(len(sess.apps)):
            if i not in _sw_vis:
                cv.itemconfigure('swrow%d' % i, state='hidden')
        if content_h > view_h:
            _sw_thumb = draw_scrollbar(px0 + 782, content_top + 4, px0 + 794, content_bottom - 4,
                                       sess.scroll, content_h, view_h, P)
        else:
            _sw_thumb = None
        cv.create_rectangle(px0, y0, px0 + 800, y0 + panel_h, outline=P['panel_edge'], width=3)
        cv.create_text(SCREEN_W // 2, y0 + 45, text=draw_title_text(sess, 768), fill=P['text_title'], font=TITLE_FONT)
        if FOOTER:
            draw_footer(P, cache_only=footer_cache_only)
        draw_menu_buttons(P)
        if volume_open:
            draw_volume_slider(P)
        if bt_open:
            draw_bluetooth_panel(P)
        if wifi_open:
            draw_wifi_panel(P)
        if cal_open:
            draw_cal_panel(P)
        root.update_idletasks()
        return
    n = len(sess.apps)
    CARD_W, CARD_H, THUMB_H, GAP = 204, 172, 116, 12
    g = _switcher_geom(sess)
    cols = g['cols']
    panel_w = cols * CARD_W + (cols - 1) * GAP + 32
    panel_h, view_h, content_h = g['panel_h'], g['view_h'], g['content_h']
    sess.scroll = _clamp_scroll(getattr(sess, 'scroll', 0), content_h, view_h)
    px = (SCREEN_W - panel_w) // 2
    py = (SCREEN_H - panel_h) // 2
    _sw_panel = (px, py, px + panel_w, py + panel_h)
    content_top = py + 64
    content_bottom = content_top + view_h
    cv.create_rectangle(px, py, px + panel_w, py + panel_h, fill=P['panel'], outline=P['panel_edge'], width=3)
    for i, appid in enumerate(sess.apps):
        r, c = divmod(i, cols)
        cx = px + 16 + c * (CARD_W + GAP)
        cy = content_top + r * CARD_ROW_H - sess.scroll
        # All cards are created (tagged) even when offscreen —
        # fast scrolling moves/shows them without a redraw;
        # non-fully-visible cards are hidden after the loop.
        sel = (i == sess.sel)
        rtag = ('swcontent', 'swrow%d' % i)
        visible = cy >= content_top and cy + CARD_H <= content_bottom
        rect_id = cv.create_rectangle(cx, cy, cx + CARD_W, cy + CARD_H,
                                      fill=P['card_sel'] if sel else P['card'],
                                      outline=P['accent'] if sel else P['card_edge'], width=3 if sel else 1,
                                      tag=rtag)
        if visible:
            ROW_RECTS.append((cx, cy, cx + CARD_W, cy + CARD_H, i))
        name = sess.names.get(appid, 'App ' + appid)
        thumb = sess.thumbs.get(appid)
        icon = sess.images.get(appid)
        cy_img = cy + 10 + THUMB_H // 2
        ph_id = None
        if thumb is not None:
            cv.create_image(cx + CARD_W // 2, cy_img, image=thumb, anchor='center', tag=rtag)
        elif icon is not None:
            cv.create_image(cx + CARD_W // 2, cy_img, image=icon, anchor='center', tag=rtag)
        else:
            ph_id = cv.create_text(cx + CARD_W // 2, cy_img, text=('▸' if sel else '▫'),
                                   fill=P['text_muted'], font=('Sans', 30), anchor='center', tag=rtag)
        fg = P['text_sel'] if sel else P['text_name']
        label_y = cy + 10 + THUMB_H + 26
        simg = sess.small_images.get(appid)
        if simg is not None:
            label = fit_text(name, CARD_W - 52, NAME_FONT16)
            tw = NAME_FONT16.measure(label)
            total = simg.width() + 8 + tw
            ix = cx + CARD_W // 2 - total // 2
            cv.create_image(ix + simg.width() // 2, label_y, image=simg, anchor='center', tag=rtag)
            label_id = cv.create_text(ix + simg.width() + 8, label_y, text=label,
                                      fill=fg, font=('Sans', 16), anchor='w', tag=rtag)
        else:
            label = fit_text(name, CARD_W - 20, NAME_FONT16)
            label_id = cv.create_text(cx + CARD_W // 2, label_y, text=label,
                                      fill=fg, font=('Sans', 16), anchor='center', tag=rtag)
        _sw_card_items[i] = (rect_id, label_id, ph_id)
        if _app_closable(appid):
            draw_close_x(*_close_x_center(g, i, cy), i, rtag, hit=visible)
    _sw_view = (content_top, content_bottom)
    _sw_vis = {idx for (_x0, _y0, _x1, _y1, idx) in ROW_RECTS}
    for i in range(len(sess.apps)):
        if i not in _sw_vis:
            cv.itemconfigure('swrow%d' % i, state='hidden')
    if content_h > view_h:
        _sw_thumb = draw_scrollbar(px + panel_w - 14, content_top + 4, px + panel_w - 5,
                                   content_bottom - 4, sess.scroll, content_h, view_h, P)
    else:
        _sw_thumb = None
    cv.create_rectangle(px, py, px + panel_w, py + panel_h, outline=P['panel_edge'], width=3)
    cv.create_text(SCREEN_W // 2, py + 32, text=draw_title_text(sess, panel_w - 24), fill=P['text_title'], font=TITLE_FONT)
    if FOOTER:
        draw_footer(P, cache_only=footer_cache_only)
    draw_menu_buttons(P)
    if volume_open:
        draw_volume_slider(P)
    if bt_open:
        draw_bluetooth_panel(P)
    if wifi_open:
        draw_wifi_panel(P)
    if cal_open:
        draw_cal_panel(P)
    root.update_idletasks()

def _direct_commit_prev(dt_ms):
    """Quick Alt+Tab (released inside the tolerance window):
    commit straight to the previous app without ever building
    or showing the switcher session."""
    cur = focused_app()
    # Live apps only (focusable_apps excludes our fake window and
    # the Steam UI). The MRU stack is never pruned, so a closed
    # app lingers in it as "previous" — committing to its dead
    # appid made the quick tap silently do nothing. Validate
    # against the live list, and if no live previous exists, fall
    # back to the next live app: a quick tap must always switch
    # when at least two apps are alive.
    live = focusable_apps()
    live_set = set(live)
    prev = next((a for a in mru_snapshot() if a != cur and a in live_set), None)
    if prev is None:
        prev = next((a for a in live if a != cur), None)
    if prev is None:
        log('alt+tab quick: no other live app, nothing to commit')
        return
    saved = [a for a in read_cardinal_root('GAMESCOPECTRL_BASELAYER_APPID') if a != APPID]
    set_baselayer([prev] + [a for a in saved if a != prev])
    mru_push(prev)
    _notify_steam_running_app(prev)
    log('commit ->', prev)

def end_session(commit):
    global session, volume_open, _vol_drag, bt_open, _footer_pressed, _press_info, _vol_popup_group, _vol_scroll, _vol_drag_app, wifi_open, _wifi_scroll, cal_open, _sw_x_pending, _thumbs_dirty
    if session is None:
        return
    _sw_x_pending = None
    _thumbs_dirty = False
    volume_open = False
    _vol_drag = False
    bt_open = False
    _footer_pressed = None
    _press_info = None
    _vol_popup_group = None
    _vol_scroll = 0
    _vol_drag_app = None
    wifi_open = False
    _wifi_scroll = 0
    cal_open = False
    _step_cancel()
    flush_volume()
    chosen = session.commit() if commit else (session.cancel() or None)
    session = None
    unsuppress_volume_overlay()
    mru_push(chosen) if chosen else None

def _close_app(idx):
    """Confirmed close-X: terminate the app exactly like Steam's
    Exit Game and drop its entry from the open session, keeping
    the switcher open with the updated thumbs/list."""
    global session, _sw_x_pending
    if session is None or not (0 <= idx < len(session.apps)):
        return
    appid = session.apps[idx]
    log('close app', appid, session.names.get(appid, '?'))
    _terminate_app(appid)
    _sw_x_pending = None
    session.apps.pop(idx)
    if appid in session.saved:
        session.saved.remove(appid)  # never re-front a dead app on commit/cancel
    for attr in ('names', 'thumbs', 'images', 'small_images'):
        getattr(session, attr, {}).pop(appid, None)
    if not session.apps:
        session.sel = 0
        draw(session)
        return
    if session.sel >= len(session.apps):
        session.sel = len(session.apps) - 1
    elif session.sel > idx:
        session.sel -= 1
    _ensure_sel_visible(session)
    draw(session)

def on_canvas_click(event):
    global session, volume_open, _vol_drag, _vol_last_pct, bt_open, _footer_pressed, _pointer_down, _press_info, _vol_popup_group, _vol_scroll, _vol_drag_app, _app_streams, _apps_snapshot, _app_last_send, _app_last_pct, wifi_open, cal_open, _cal_view, _cal_selected, _cal_collapsed, _sw_x_pending
    if session is None:
        return
    _pointer_down = True
    _set_cursor_shown(False)  # touches/clicks never draw a cursor
    _press_info = None
    if _ui_surface_at(event.x, event.y):
        haptic_pulse()
    # An armed close-X disarms on any press that is not on it.
    _on_x = any(x0 <= event.x <= x1 and y0 <= event.y <= y1
                for (x0, y0, x1, y1, _i) in SW_X_RECTS)
    if _sw_x_pending is not None and not _on_x:
        _sw_x_pending = None
        draw(session)
    if volume_open and _slider_panel:
        px0, py0, px1, py1 = _slider_panel
        if px0 <= event.x <= px1 and py0 <= event.y <= py1:
            # Per-app list (above the master strip): popup
            # header buttons, row mute/expand/track controls.
            # The whole header bar (with the app name) goes
            # back, not just the chevron/X buttons.
            if _vol_popup_group is not None and _vol_back \
                    and py0 <= event.y <= _vol_back[3]:
                _vol_popup_group = None
                _vol_scroll = 0
                log('vol popup back (header tap)')
                draw(session)
                return
            for rect in (_vol_back, _vol_close):
                if rect and rect[0] <= event.x <= rect[2] and rect[1] <= event.y <= rect[3]:
                    _vol_popup_group = None
                    _vol_scroll = 0
                    draw(session)
                    return
            for (kind, key), rect in list(_vol_mutes.items()):
                if rect[0] <= event.x <= rect[2] and rect[1] <= event.y <= rect[3]:
                    _toggle_app_mute(kind, key)
                    draw(session)
                    return
            for key, rect in list(_vol_expands.items()):
                # The whole name area expands too, not just the
                # arrow: hit zone stretches from the arrow to
                # just before the slider track.
                tx0 = _vol_tracks.get(('group', key), (rect[2],))[0]
                if rect[0] <= event.x <= tx0 - 8 and rect[1] <= event.y <= rect[3]:
                    _vol_popup_group = key
                    _vol_scroll = 0
                    log('expand app streams:', key)
                    draw(session)
                    return
            for (kind, key), (minus, plus) in list(_vol_steps.items()):
                for rect, delta in ((minus, -5), (plus, 5)):
                    if rect[0] <= event.x <= rect[2] and rect[1] <= event.y <= rect[3]:
                        _step_start(delta, kind, key)
                        return
            for (kind, key), (tx0, tx1, tcy) in list(_vol_tracks.items()):
                if tx0 - 8 <= event.x <= tx1 + 8 and tcy - VOL_ROW_H // 2 <= event.y <= tcy + VOL_ROW_H // 2:
                    _vol_drag_app = (kind, key)
                    _app_last_send = 0.0
                    _app_last_pct = None
                    _app_drag_apply(kind, key, (event.x - tx0) / (tx1 - tx0))
                    try:
                        _update_app_slider_fast(kind, key)
                    except Exception:
                        draw(session)
                    return
            for (rx0, ry0, rx1, ry1, kind, key) in _vol_rows:
                if rx0 <= event.x <= rx1 and ry0 <= event.y <= ry1:
                    if _vol_content_h > _vol_view_h:
                        _press_info = {'target': 'vol', 'tap': None,
                                       'start_y': event.y, 'last_y': event.y,
                                       'moved': False}
                    return  # row body: scroll-drag candidate / consumed
            mx0, my0, mx1, my1 = _slider_mute
            if mx0 <= event.x <= mx1 and my0 <= event.y <= my1:
                toggle_volume_mute()
                draw(session)
                return
            for rect, delta in ((_slider_minus, -5), (_slider_plus, 5)):
                if rect and rect[0] <= event.x <= rect[2] and rect[1] <= event.y <= rect[3]:
                    _step_start(delta, 'master', None)
                    return
            tx0, tx1, tcy = _slider_track
            if tx0 - 8 <= event.x <= tx1 + 8 and tcy - 28 <= event.y <= tcy + 28:
                _vol_drag = True
                # Send live while dragging when the volume OSD is
                # suppressed (no focus steal); if suppression is
                # unavailable, stay local-only and let the release
                # handler send once at the final level, because a
                # live send makes Steam front its OSD over the
                # switcher mid-drag (slider unusable).
                apply_volume((event.x - tx0) * 100 / (tx1 - tx0),
                             send=_suppress_active)
                draw(session)
                return
            return  # tap on the slider panel body: consumed
    if bt_open and _bt_panel:
        px0, py0, px1, py1 = _bt_panel
        if px0 <= event.x <= px1 and py0 <= event.y <= py1:
            if _bt_power_btn and _bt_power_btn[0] <= event.x <= _bt_power_btn[2] \
                    and _bt_power_btn[1] <= event.y <= _bt_power_btn[3]:
                toggle_bluetooth_power()
                draw(session)  # show pending toggle dimmed
                return
            if _bt_button and _bt_button[0] <= event.x <= _bt_button[2] \
                    and _bt_button[1] <= event.y <= _bt_button[3]:
                log('touch bluetooth new-device button -> Steam Bluetooth settings')
                open_steam_bluetooth()
                return
            scrollable = _bt_content_h > _bt_view_h
            tap = None
            for (rx0, ry0, rx1, ry1, addr, connected) in _bt_rows:
                if rx0 <= event.x <= rx1 and ry0 <= event.y <= ry1:
                    tap = (addr, connected)
                    break
            if scrollable:
                # Defer: this press may become a scroll drag; a
                # clean tap toggles on release (see on_canvas_release).
                _press_info = {'target': 'bt', 'tap': tap,
                               'start_y': event.y, 'last_y': event.y,
                               'moved': False}
                return
            if tap:
                toggle_bluetooth_device(*tap)
                draw(session)  # show Connecting…/Disconnecting… now
            else:
                log('touch bluetooth panel tap (header/body)')
            return
    if wifi_open and _wifi_panel:
        px0, py0, px1, py1 = _wifi_panel
        if px0 <= event.x <= px1 and py0 <= event.y <= py1:
            if _wifi_power_btn and _wifi_power_btn[0] <= event.x <= _wifi_power_btn[2] \
                    and _wifi_power_btn[1] <= event.y <= _wifi_power_btn[3]:
                toggle_wifi_power()
                draw(session)  # show pending toggle dimmed
                return
            if _wifi_button and _wifi_button[0] <= event.x <= _wifi_button[2] \
                    and _wifi_button[1] <= event.y <= _wifi_button[3]:
                log('touch wifi find-networks button -> Steam Internet settings')
                open_steam_wifi()
                return
            scrollable = _wifi_content_h > _wifi_view_h
            tap = None
            for (rx0, ry0, rx1, ry1, wname, connected, dev, wap) in _wifi_rows:
                if rx0 <= event.x <= rx1 and ry0 <= event.y <= ry1:
                    tap = (wname, connected, dev, wap)
                    break
            if scrollable:
                _press_info = {'target': 'wifi', 'tap': tap,
                               'start_y': event.y, 'last_y': event.y,
                               'moved': False}
                return
            if tap:
                toggle_wifi_network(*tap)
                draw(session)  # show Connecting…/Disconnecting… now
            else:
                log('touch wifi panel tap (header/body)')
            return
    if cal_open and _cal_panel:
        px0, py0, px1, py1 = _cal_panel
        if px0 <= event.x <= px1 and py0 <= event.y <= py1:
            if _cal_collapse_btn and _cal_collapse_btn[0] <= event.x <= _cal_collapse_btn[2] \
                    and _cal_collapse_btn[1] <= event.y <= _cal_collapse_btn[3]:
                _cal_collapsed = not _cal_collapsed
                log('touch calendar collapse ->', _cal_collapsed)
                draw(session)
                return
            if not _cal_collapsed:
                if _cal_prev_btn and _cal_prev_btn[0] <= event.x <= _cal_prev_btn[2] \
                        and _cal_prev_btn[1] <= event.y <= _cal_prev_btn[3]:
                    _cal_shift_month(-1)
                    draw(session)
                    return
                if _cal_next_btn and _cal_next_btn[0] <= event.x <= _cal_next_btn[2] \
                        and _cal_next_btn[1] <= event.y <= _cal_next_btn[3]:
                    _cal_shift_month(1)
                    draw(session)
                    return
                for (cx0, cy0, cx1, cy1, d) in _cal_cells:
                    if cx0 <= event.x <= cx1 and cy0 <= event.y <= cy1:
                        _cal_selected = d
                        if (d.year, d.month) != _cal_view:
                            _cal_view = (d.year, d.month)
                        log('touch calendar day ->', d.isoformat())
                        draw(session)
                        return
            return
    if FOOTER and event.y >= SCREEN_H - FOOTER_H:
        # The bottom bar is its own touch zone: taps on widgets
        # there are consumed, never a cancel/commit of the
        # switcher session. The volume widget toggles its slider.
        name = next((n for (x0, y0, x1, y1, n) in FOOTER_RECTS
                     if x0 <= event.x <= x1 and y0 <= event.y <= y1), 'bar')
        if name in _FOOTER_BUTTONS:
            _footer_pressed = name
        if name == 'volume':
            if volume_open:
                volume_open = False
                _vol_popup_group = None
                _vol_scroll = 0
                flush_volume()
            else:
                bt_open = False
                wifi_open = False
                cal_open = False
                refresh_volume(force=True)
                try:
                    _app_streams = _fetch_app_streams()
                    _apps_snapshot = _apps_snapshot_of(_app_streams)
                except Exception as e:
                    log('per-app volume fetch failed:', e)
                _vol_popup_group = None
                _vol_scroll = 0
                volume_open = True
            log('touch footer tap: volume slider ->', volume_open)
            draw(session)
        elif name == 'bluetooth':
            if bt_open:
                bt_open = False
            else:
                if volume_open:
                    volume_open = False
                    _vol_popup_group = None
                    _vol_scroll = 0
                    flush_volume()
                wifi_open = False
                cal_open = False
                _bt_state(force=True)
                bt_open = True
            log('touch footer tap: bluetooth panel ->', bt_open)
            draw(session)
        elif name == 'wifi':
            if wifi_open:
                wifi_open = False
            else:
                if volume_open:
                    volume_open = False
                    _vol_popup_group = None
                    _vol_scroll = 0
                    flush_volume()
                bt_open = False
                cal_open = False
                _wifi_state(force=True)
                wifi_open = True
            log('touch footer tap: wifi panel ->', wifi_open)
            draw(session)
        elif name == 'date':
            if cal_open:
                cal_open = False
            else:
                if volume_open:
                    volume_open = False
                    _vol_popup_group = None
                    _vol_scroll = 0
                    flush_volume()
                bt_open = False
                wifi_open = False
                _today = datetime.date.today()
                _cal_view = (_today.year, _today.month)
                _cal_selected = _today
                _cal_collapsed = False
                cal_open = True
            log('touch footer tap: calendar panel ->', cal_open)
            draw(session)
        else:
            log('touch footer tap:', name)
            if _footer_pressed == name:
                draw(session)
        return
    # Side menu buttons (STEAM left / OPTIONS right, vertically
    # centred): hide our UI and open the Steam menu instead of
    # cancelling/committing the switcher.
    for (x0, y0, x1, y1, which) in MENU_BTN_RECTS:
        if x0 <= event.x <= x1 and y0 <= event.y <= y1:
            log('touch menu button ->', which)
            open_steam_menu(which)
            return
    g = _switcher_geom(session)
    scrollable = g['content_h'] > g['view_h']
    # Close-X targets take priority over opening the entry: the
    # first tap arms (check glyph), the second tap closes.
    for (x0, y0, x1, y1, idx) in SW_X_RECTS:
        if x0 <= event.x <= x1 and y0 <= event.y <= y1:
            if _sw_x_pending == idx:
                _close_app(idx)
            else:
                _sw_x_pending = idx
                draw(session)
            return
    for (x0, y0, x1, y1, idx) in ROW_RECTS:
        if x0 <= event.x <= x1 and y0 <= event.y <= y1:
            if scrollable:
                # Defer: this press may become a scroll drag; a
                # clean tap commits on release.
                _press_info = {'target': 'switcher', 'tap': ('row', idx),
                               'start_y': event.y, 'last_y': event.y,
                               'moved': False}
                return
            session.sel = idx
            log('touch/click row', idx, session.apps[idx] if idx < len(session.apps) else '?')
            end_session(commit=True)
            return
    if _sw_panel and _sw_panel[0] <= event.x <= _sw_panel[2] and _sw_panel[1] <= event.y <= _sw_panel[3]:
        # Press inside the panel (gaps/header): consumed, and a
        # drag from here scrolls when the panel overflows.
        if scrollable:
            _press_info = {'target': 'switcher', 'tap': None,
                           'start_y': event.y, 'last_y': event.y,
                           'moved': False}
        return
    # Click/touch on the background (outside the panel, the
    # rows and the footer bar handled above): cancel back to
    # the app that was front when the session opened, whatever
    # opened it (Alt+Tab held, Super sticky, or touch gesture).
    log('click outside panel -> cancel')
    end_session(commit=False)

def on_canvas_motion(event):
    global _bt_scroll, _vol_scroll, _wifi_scroll
    if session is None:
        return
    if _vol_drag:
        if _slider_track is None:
            return
        tx0, tx1, tcy = _slider_track
        # Live send while the OSD is suppressed, local-only
        # otherwise (see the click-start comment).
        apply_volume((event.x - tx0) * 100 / (tx1 - tx0),
                     send=_suppress_active)
        try:
            if not _update_slider_fast():
                draw(session)
        except Exception as e:
            log('slider fast update failed, redrawing:', e)
            draw(session)
        return
    if _vol_drag_app:
        kind, key = _vol_drag_app
        track = _vol_tracks.get((kind, key))
        if track is not None:
            tx0, tx1, tcy = track
            _app_drag_apply(kind, key, (event.x - tx0) / (tx1 - tx0))
            try:
                _update_app_slider_fast(kind, key)
            except Exception as e:
                log('app slider fast update failed, redrawing:', e)
                draw(session)
        return
    if _press_info:
        if abs(event.y - _press_info['start_y']) > 14:
            _press_info['moved'] = True
        if _press_info['moved']:
            dy = event.y - _press_info['last_y']
            _press_info['last_y'] = event.y
            if dy:
                # Fast path: move tagged items, no redraw (a
                # full draw is ~200ms — the drag would stutter
                # at a few fps and lag behind the finger).
                try:
                    if _press_info['target'] == 'bt':
                        scroll_bt_to(_bt_scroll - dy)
                    elif _press_info['target'] == 'wifi':
                        scroll_wifi_to(_wifi_scroll - dy)
                    elif _press_info['target'] == 'vol':
                        scroll_vol_to(_vol_scroll - dy)
                    else:
                        scroll_main_to(session.scroll - dy)
                except Exception as e:
                    log('fast scroll failed, redrawing:', e)
                    if _press_info['target'] == 'bt':
                        _bt_scroll = _clamp_scroll(_bt_scroll - dy, _bt_content_h, _bt_view_h)
                    elif _press_info['target'] == 'wifi':
                        _wifi_scroll = _clamp_scroll(_wifi_scroll - dy, _wifi_content_h, _wifi_view_h)
                    elif _press_info['target'] == 'vol':
                        _vol_scroll = _clamp_scroll(_vol_scroll - dy, _vol_content_h, _vol_view_h)
                    else:
                        g = _switcher_geom(session)
                        session.scroll = _clamp_scroll(session.scroll - dy,
                                                       g['content_h'], g['view_h'])
                    draw(session)

def on_canvas_cursor_motion(event):
    # Free mouse movement (no button held): show the cursor.
    # Touch drags hold the button (_pointer_down), so they
    # never trigger this and stay cursor-less.
    if session is not None and not _pointer_down and not _vol_drag:
        _set_cursor_shown(True)

def on_canvas_wheel(event):
    global _bt_scroll, _vol_scroll, _wifi_scroll, _wheel_vol_at
    if session is None:
        return
    log('wheel num=%s at %d,%d bt_open=%s volume_open=%s' % (event.num, event.x, event.y, bt_open, volume_open))
    direction = -1 if event.num == 4 else 1  # Button-4 up, Button-5 down
    if bt_open and _bt_panel and _bt_panel[0] <= event.x <= _bt_panel[2] \
            and _bt_panel[1] <= event.y <= _bt_panel[3]:
        if _bt_content_h > _bt_view_h:
            try:
                scroll_bt_to(_bt_scroll + direction * BT_ROW_H)
            except Exception as e:
                log('bt fast scroll failed, redrawing:', e)
                _bt_scroll = _clamp_scroll(_bt_scroll + direction * BT_ROW_H,
                                           _bt_content_h, _bt_view_h)
                draw(session)
        return
    if wifi_open and _wifi_panel and _wifi_panel[0] <= event.x <= _wifi_panel[2] \
            and _wifi_panel[1] <= event.y <= _wifi_panel[3]:
        if _wifi_content_h > _wifi_view_h:
            try:
                scroll_wifi_to(_wifi_scroll + direction * BT_ROW_H)
            except Exception as e:
                log('wifi fast scroll failed, redrawing:', e)
                _wifi_scroll = _clamp_scroll(_wifi_scroll + direction * BT_ROW_H,
                                             _wifi_content_h, _wifi_view_h)
                draw(session)
        return
    if volume_open:
        # Wheel over a track adjusts that slider (1 point/notch,
        # finer than the -/+ buttons' 5); elsewhere in the panel
        # the wheel keeps scrolling the app list below.
        step = -direction  # Button-4 (up) raises, Button-5 lowers
        if _slider_track and _slider_track[0] - 8 <= event.x <= _slider_track[1] + 8 \
                and _slider_track[2] - 28 <= event.y <= _slider_track[2] + 28:
            # Refresh the base only at burst start (like _step_start):
            # per-notch forced reads race the send throttle and read
            # the pre-send value back over the local one.
            _now = time.time()
            if _now - _wheel_vol_at > 0.35:
                refresh_volume(force=True)
            _wheel_vol_at = _now
            _step_apply(step, 'master', None)
            _wheel_schedule_flush('master', None)
            log('wheel master volume ->', step)
            return
        for (kind, key), (tx0, tx1, tcy) in list(_vol_tracks.items()):
            if tx0 - 8 <= event.x <= tx1 + 8 \
                    and tcy - VOL_ROW_H // 2 <= event.y <= tcy + VOL_ROW_H // 2:
                _step_apply(step, kind, key)
                _wheel_schedule_flush(kind, key)
                log('wheel app volume', kind, key, '->', step)
                return
        if _slider_panel and _slider_panel[0] <= event.x <= _slider_panel[2] \
                and _vol_view[0] <= event.y <= _vol_view[1] and _vol_content_h > _vol_view_h:
            try:
                scroll_vol_to(_vol_scroll + direction * VOL_ROW_H)
            except Exception as e:
                log('vol fast scroll failed, redrawing:', e)
                _vol_scroll = _clamp_scroll(_vol_scroll + direction * VOL_ROW_H,
                                            _vol_content_h, _vol_view_h)
                draw(session)
        return
    g = _switcher_geom(session)
    if g['content_h'] > g['view_h']:
        try:
            if scroll_main_to(session.scroll + direction * g['step']):
                log('wheel scroll ->', session.scroll)
        except Exception as e:
            log('main fast scroll failed, redrawing:', e)
            session.scroll = _clamp_scroll(session.scroll + direction * g['step'],
                                           g['content_h'], g['view_h'])
            draw(session)

def on_canvas_release(event):
    global _vol_drag, _vol_last_pct, _vol_pending, _footer_pressed, _pointer_down, _press_info, _bt_scroll, _vol_drag_app, _app_last_send, _app_last_pct
    _pointer_down = False
    if _vol_drag:
        _vol_drag = False
        if volume_pct is not None and volume_pct != _vol_last_pct:
            _send_volume(volume_pct, volume_muted)
            _vol_last_pct = volume_pct
            log('volume slider released at', volume_pct, '%')
        # Drag over either way: if the level ended back where it
        # started, local == server and nothing is pending — clear
        # it here so flush_volume does not re-send the same level
        # (and re-trigger the OSD) when the panel later closes.
        _vol_pending = False
        if session is not None:
            try:
                if not _update_slider_fast():
                    draw(session)
            except Exception:
                draw(session)
    if _step_hold is not None:
        _step_cancel()
        if _vol_pending and volume_pct is not None:
            # Fallback (no OSD suppression): the repeats were local
            # only, so send the final level once, like the drag.
            _send_volume(volume_pct, volume_muted)
            _vol_last_pct = volume_pct
            _vol_pending = False
            log('volume step released at', volume_pct, '%')
    if _vol_drag_app:
        kind, key = _vol_drag_app
        _vol_drag_app = None
        # Final send at the released level (bypass throttle).
        if kind == 'group':
            g = _group_of(key)
            frac = g['vol'] if g else 0.0
        else:
            s = next((s for s in _app_streams if s['id'] == key), None)
            frac = s['vol'] if s else 0.0
        _app_last_send = 0.0
        _app_last_pct = None
        _app_drag_apply(kind, key, frac)
        log('app slider released', kind, key, '-> %.0f%%' % (frac * 100))
        if session is not None:
            try:
                _update_app_slider_fast(kind, key)
            except Exception:
                draw(session)
    if _press_info and session is not None:
        info = _press_info
        _press_info = None
        if info['moved']:
            # Scroll drag finished: snap to the row boundary
            # via the fast path (no redraw needed).
            try:
                if info['target'] == 'bt':
                    scroll_bt_to(_snap_scroll(_bt_scroll, BT_ROW_H, _bt_content_h, _bt_view_h))
                elif info['target'] == 'wifi':
                    scroll_wifi_to(_snap_scroll(_wifi_scroll, BT_ROW_H, _wifi_content_h, _wifi_view_h))
                elif info['target'] == 'vol':
                    scroll_vol_to(_snap_scroll(_vol_scroll, VOL_ROW_H, _vol_content_h, _vol_view_h))
                else:
                    g = _switcher_geom(session)
                    scroll_main_to(_snap_scroll(session.scroll, g['step'],
                                                g['content_h'], g['view_h']))
            except Exception as e:
                log('fast snap failed, redrawing:', e)
                draw(session)
        elif info.get('tap'):
            # Clean tap on a scrollable panel: act now.
            if info['target'] == 'bt':
                toggle_bluetooth_device(*info['tap'])
                draw(session)  # show Connecting…/Disconnecting… now
            elif info['target'] == 'wifi':
                toggle_wifi_network(*info['tap'])
                draw(session)  # show Connecting…/Disconnecting… now
            else:
                idx = info['tap'][1]
                session.sel = idx
                log('touch/click row', idx, session.apps[idx] if idx < len(session.apps) else '?')
                end_session(commit=True)
    else:
        _press_info = None
    if _footer_pressed:
        _footer_pressed = None
        if session is not None:
            draw(session)

cv.bind('<Button-1>', on_canvas_click)
cv.bind('<B1-Motion>', on_canvas_motion)
cv.bind('<ButtonRelease-1>', on_canvas_release)
cv.bind('<Motion>', on_canvas_cursor_motion)
cv.bind('<Button-4>', on_canvas_wheel)
cv.bind('<Button-5>', on_canvas_wheel)

def poll_events():
    global session, alt_down, shift_down, meta_down_at, meta_other, _footer_stamp, volume_open, _vol_drag, _vol_drag_app, _focus_stolen, bt_open, _footer_pressed, _press_info, _vol_popup_group, _vol_scroll, wifi_open, _wifi_scroll, cal_open, _sw_x_pending, _steal_giveup, _pending_tap_at, _footer_refresh_pending, _footer_refresh_running, _footer_redraw_needed, _theme_redraw_needed, _thumbs_dirty, SCREEN_W, SCREEN_H, middle_down_at, middle_fired
    if _exit_requested:
        # From a Tk callback sys.exit() can be swallowed by the
        # mainloop; os._exit after the cleanup work cannot.
        _do_cleanup()
        os._exit(0)
    # Hotplug/resize: follow the real output size (dock/undock)
    # so the canvas and the footer track the visible screen.
    try:
        nw, nh = root.winfo_width(), root.winfo_height()
        if nw > 50 and nh > 50 and (nw, nh) != (SCREEN_W, SCREEN_H):
            SCREEN_W, SCREEN_H = nw, nh
            log('screen size -> %dx%d' % (nw, nh))
            if session is not None:
                draw(session)
    except Exception:
        pass
    # Middle-button hold crossed the threshold: open the sticky
    # switcher now, while the button is still down (like Super).
    if middle_down_at is not None and not middle_fired:
        if session is None and time.time() - middle_down_at >= MIDDLE_HOLD_S:
            middle_fired = True
            log('middle-button hold %.0fms -> sticky switcher' % ((time.time() - middle_down_at) * 1000))
            session = Session(sticky=True)
        elif session is not None:
            middle_fired = True  # this press started with a session open: consume it
    nav_sess = None
    nav_old_sel = None
    try:
        while True:
            devname, name, val, ts = ev_queue.get_nowait()
            # Device disconnected: clear any modifier held on that device
            # so a BT sleep mid-Alt never leaves alt_down/shift_down stuck.
            if name == 'DEV_DISCONNECT':
                alt_devices.discard(devname)
                shift_devices.discard(devname)
                alt_down = bool(alt_devices)
                shift_down = bool(shift_devices)
                if not alt_down:
                    _pending_tap_at = None
                continue
            # --- touch edge gestures for the Steam menus (CDP) ---
            if name in ('MENU_MAIN', 'MENU_QA', 'MENU_HOME'):
                if val == 1 and session is None:
                    fa = focused_app()
                    # HOME is also allowed from 769 (e.g. menu open ->
                    # jump straight to the home screen, like tapping
                    # INÍCIO); MAIN/QA only fire from a running app.
                    allowed = (fa not in (None, APPID)) if name == 'MENU_HOME' \
                        else (fa not in (None, '769', APPID))
                    if allowed:
                        which = {'MENU_MAIN': 'MAIN', 'MENU_QA': 'QA', 'MENU_HOME': 'HOME'}[name]
                        threading.Thread(target=cdp_open_menu, args=(which,),
                                         daemon=True).start()
                    else:
                        log('menu gesture ignored (focused=%s)' % fa)
                continue
            # --- touch edge gesture: open sticky switcher ---
            if name == 'TOUCH':
                if val == 1 and session is None:
                    fa = focused_app()
                    if fa not in (None, '769', APPID) and focusable_apps():
                        session = Session(sticky=True, via_touch=True)
                    else:
                        log('touch gesture ignored (focused=%s)' % fa)
                continue
            # --- middle mouse button: hold opens the sticky switcher
            # (threshold checked at the top of poll_events); short
            # clicks do nothing here and pass through to the app.
            if name == 'MMID':
                if val == 1:
                    middle_down_at = time.time()
                    middle_fired = session is not None
                elif val == 0:
                    middle_down_at = None
                    middle_fired = False
                continue
            # Any key pressed while Meta is held makes it a chord, not a
            # lone Super tap (compact keyboards send Fn as LMETA).
            if meta_down_at is not None and val == 1 and name not in ('LMETA', 'RMETA'):
                meta_other = True
            if name == 'OTHER':
                continue
            # --- modifiers tracking (per device: multiple keyboards) ---
            if name in ('LALT', 'RALT'):
                if val == 1:
                    alt_devices.add(devname)
                elif val == 0:
                    alt_devices.discard(devname)
                alt_down = bool(alt_devices)
                if val == 0 and not alt_down and session is not None and not session.sticky and not _focus_stolen:
                    # Tap duration = first Tab press -> Alt release:
                    # the exact quantity the tolerance window uses.
                    _t0 = getattr(session, '_tab_at', None) or session._opened_at
                    log('alt+tab tap %.0fms' % ((ts - _t0) * 1000))
                    end_session(commit=True)
                elif val == 0 and not alt_down and _pending_tap_at is not None:
                    _dt = max(0.0, (ts - _pending_tap_at) * 1000)
                    _pending_tap_at = None
                    log('alt+tab tap %.0fms' % _dt)
                    _direct_commit_prev(_dt)
                continue
            if name in ('LSHIFT', 'RSHIFT'):
                if val == 1:
                    shift_devices.add(devname)
                elif val == 0:
                    shift_devices.discard(devname)
                shift_down = bool(shift_devices)
                continue
            if name in ('LMETA', 'RMETA'):
                if val == 1:
                    meta_down_at = time.time()
                    meta_other = False
                elif val == 0 and meta_down_at is not None:
                    dt = time.time() - meta_down_at
                    meta_down_at = None
                    if dt < 0.35 and not alt_down and not meta_other:
                        if session is None:
                            session = Session(sticky=True)
                        else:
                            end_session(commit=False)
                continue
            # --- session keys ---
            if session is not None and val in (1, 2):
                if _focus_stolen:
                    # Switcher is hidden behind Steam's OSD right
                    # now: ignore session keys instead of letting
                    # a blind Enter/Tab close or cycle it. Two
                    # exceptions, both aimed at the volume panel
                    # the user opened on purpose: the arrows keep
                    # adjusting (live sends give audible feedback
                    # even under the OSD) and Esc keeps its layered
                    # exit. Handlers below are reused unchanged.
                    if not (name == 'ESC' or (_volume_panel_active()
                            and name in ('LEFT', 'RIGHT', 'UP', 'DOWN'))):
                        continue
                if volume_open and name in ('LEFT', 'RIGHT', 'UP', 'DOWN'):
                    refresh_volume(force=True)
                    if volume_pct is not None:
                        apply_volume(volume_pct + (5 if name in ('RIGHT', 'UP') else -5))
                        draw(session)
                    continue
                if volume_open and name == 'ESC':
                    if _vol_popup_group is not None:
                        # Layered close: popup first, panel second.
                        _vol_popup_group = None
                        _vol_scroll = 0
                        draw(session)
                        continue
                    volume_open = False
                    flush_volume()
                    draw(session)
                    continue
                if volume_open and name == 'ENTER':
                    # Enter closes the volume slider; it must not
                    # commit the app switch while adjusting.
                    volume_open = False
                    _vol_popup_group = None
                    _vol_scroll = 0
                    flush_volume()
                    draw(session)
                    continue
                if bt_open and name in ('ESC', 'ENTER'):
                    bt_open = False
                    draw(session)
                    continue
                if wifi_open and name in ('ESC', 'ENTER'):
                    wifi_open = False
                    draw(session)
                    continue
                if cal_open and name in ('LEFT', 'RIGHT'):
                    _cal_shift_month(1 if name == 'RIGHT' else -1)
                    draw(session)
                    continue
                if cal_open and name in ('ESC', 'ENTER'):
                    cal_open = False
                    draw(session)
                    continue
                if name == 'TAB':
                    if session.apps:
                        if nav_sess is not session:
                            nav_sess, nav_old_sel = session, session.sel
                        step = -1 if shift_down else 1
                        session.sel = (session.sel + step) % len(session.apps)
                elif session.sticky and name in ('DOWN', 'RIGHT'):
                    if session.apps:
                        if nav_sess is not session:
                            nav_sess, nav_old_sel = session, session.sel
                        session.sel = (session.sel + 1) % len(session.apps)
                elif session.sticky and name in ('UP', 'LEFT'):
                    if session.apps:
                        if nav_sess is not session:
                            nav_sess, nav_old_sel = session, session.sel
                        session.sel = (session.sel - 1) % len(session.apps)
                elif name == 'ESC':
                    nav_sess = nav_old_sel = None
                    end_session(commit=False)
                elif session.sticky and name == 'ENTER':
                    nav_sess = nav_old_sel = None
                    end_session(commit=True)
                continue
            # --- start Alt+Tab session on first Tab while Alt held ---
            # The opening Tab press only opens; Session already selected
            # the previous app. Further Tab presses cycle.
            if name == 'ESC' and val == 1 and _pending_tap_at is not None and session is None:
                _pending_tap_at = None
                log('alt+tab pending cancelled (ESC)')
                continue
            if name == 'TAB' and val == 1 and alt_down and session is None:
                if focused_app() == '769':
                    # Steam UI itself is front: a reflex Alt+Tab
                    # here tangles its fronting. Ignore; switching
                    # away from Steam UI works via its own menu.
                    log('alt+tab ignored (Steam front)')
                elif _pending_tap_at is not None:
                    # Second Tab inside the tolerance window: the
                    # user is cycling, build the switcher now.
                    _tab0 = _pending_tap_at
                    _pending_tap_at = None
                    session = Session(sticky=False)
                    session._tab_at = _tab0
                    if session.apps:
                        session.sel = (session.sel + (-1 if shift_down else 1)) % len(session.apps)
                        _ensure_sel_visible(session)
                        draw(session)
                else:
                    # Tolerance window: record the kernel evdev timestamp
                    # so a Tk stall past 120ms never turns a quick tap
                    # into a full Session open once the queue drains.
                    _pending_tap_at = ts
    except queue.Empty:
        pass
    if nav_sess is session and session is not None and nav_old_sel is not None and session.sel != nav_old_sel:
        _apply_sel_change(session, nav_old_sel)
    # Silent give-up after a persistent focus steal (see
    # mru_thread): close on this (Tk) thread without touching
    # the baselayer -- whoever took the front stays front.
    if _steal_giveup and session is not None:
        _steal_giveup = False
        _focus_stolen = False
        _sw_x_pending = None
        _thumbs_dirty = False
        volume_open = False
        _vol_drag = False
        _vol_drag_app = None
        bt_open = False
        _footer_pressed = None
        _press_info = None
        _vol_popup_group = None
        _vol_scroll = 0
        wifi_open = False
        _wifi_scroll = 0
        cal_open = False
        _step_cancel()
        flush_volume()
        unsuppress_volume_overlay()
        log('session silently closed after steal (baselayer untouched)')
        session = None
    # Alt+Tab tolerance: Alt still held 120ms after the first
    # Tab press -> build the full (sync) session now. Released
    # sooner -> LALT-release handler commits direct.
    if _pending_tap_at is not None and session is None and alt_down \
            and time.time() - _pending_tap_at >= 0.12:
        _tab0 = _pending_tap_at
        _pending_tap_at = None
        session = Session(sticky=False)
        session._tab_at = _tab0
    # One-shot thumb refresh after `session` is assigned so the worker
    # sees `session is sess` (starting it inside __init__ raced None).
    if session is not None and getattr(session, '_stale_jobs', None):
        _jobs = session._stale_jobs
        session._stale_jobs = None
        _start_thumb_refresh(session, _jobs)
    # One-shot footer refresh right after a flip: the first paint
    # drew the widget states from memory only (draw_footer
    # cache_only), and system reads (bluetoothctl/nmcli/wpctl) run
    # in a background thread so they never freeze the Tk loop.
    if _footer_refresh_pending:
        _footer_refresh_pending = False
        if session is not None and not _footer_refresh_running:
            _footer_refresh_running = True
            threading.Thread(target=_footer_refresh_worker, daemon=True).start()
    if _footer_redraw_needed:
        _footer_redraw_needed = False
        if session is not None:
            draw(session)
    if _theme_redraw_needed:
        _theme_redraw_needed = False
        if session is not None and _PALETTE_CACHE['pal']:
            session.palette = dict(_PALETTE_CACHE['pal'])
            draw(session)
    # Keep the info footer fresh while a session stays open (the
    # clock/battery otherwise only update on navigation redraws).
    if session is not None and FOOTER and session.apps:
        if time.strftime('%Y%m%d%H%M') != _footer_stamp:
            draw(session)
    # Finished bluetooth connect/disconnect workers: refresh the
    # panel state on the main thread (workers never touch Tk).
    if _drain_bt_done() and session is not None and bt_open:
        draw(session)
    if _drain_wifi() and session is not None and wifi_open:
        draw(session)
    # Per-app volume poll (2s thread): redraw only on change.
    if _drain_apps() and session is not None and volume_open:
        draw(session)
    # Background XGetImage thumb refreshes (stale-while-revalidate).
    if _drain_thumbs() and session is not None and not (_vol_drag or _vol_drag_app or _press_info):
        _thumbs_dirty = False
        draw(session)
    root.after(16 if session is not None else 25, poll_events)

_footer_refresh_running = False
_footer_redraw_needed = False

def _footer_refresh_worker():
    global _footer_refresh_running, _footer_redraw_needed
    try:
        _bt_state(force=True)
        _wifi_state(force=True)
        refresh_volume(force=True)
        _footer_redraw_needed = True
    except Exception as e:
        log('footer refresh failed:', e)
    finally:
        _footer_refresh_running = False

def _do_cleanup():
    try:
        if session is not None:
            session.cancel()
        else:
            cur = read_cardinal_root('GAMESCOPECTRL_BASELAYER_APPID')
            cur = [a for a in cur if a != APPID]
            if cur:
                set_baselayer(cur)
    except Exception as e:
        log('cleanup err', e)
    unsuppress_volume_overlay(sync=True)
    try:
        root.destroy()
    except Exception:
        pass
    log('exit (signal %s)' % _exit_signal)

def cleanup(*_):
    _do_cleanup()
    sys.exit(0)

def _on_term_signal(signum, _frame):
    global _exit_requested, _exit_signal
    _exit_signal = signum
    _exit_requested = True

signal.signal(signal.SIGTERM, _on_term_signal)
signal.signal(signal.SIGINT, _on_term_signal)

def _parent_watch():
    """Exit cleanly if the backend dies without stopping us (loader
    kill, backend crash): an orphaned daemon keeps holding the
    single-instance lock and its Tk window, which wedges the next
    plugin install. The exit itself runs via _exit_requested in
    the Tk main loop."""
    global _exit_requested
    parent = os.getppid()
    while True:
        time.sleep(2)
        try:
            if os.getppid() != parent:
                log('parent gone (ppid %s -> %s), exiting' % (parent, os.getppid()))
                _exit_requested = True
                return
        except Exception:
            return

threading.Thread(target=evdev_supervisor, daemon=True).start()
threading.Thread(target=touch_supervisor, daemon=True).start()
threading.Thread(target=_parent_watch, daemon=True).start()
threading.Thread(target=mru_thread, daemon=True).start()
# Capture the SteamUI audio store in the background (module-scope
# read over CDP, Vite client) so the first switcher session does not
# pay for it.
threading.Thread(target=_audio_store_boot, daemon=True).start()
threading.Thread(target=_prime_net_store, daemon=True).start()
threading.Thread(target=_warmup_pixbuf, daemon=True).start()
fetch_theme_palette()  # warm _PALETTE_CACHE in background before first open
mru_push(focused_app())
log('daemon ready. FOCUSABLE_APPS =', focusable_apps())
root.after(25, poll_events)
root.mainloop()
