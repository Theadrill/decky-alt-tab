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
"""
import base64
import glob
import http.client
import json
import os
import queue
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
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
# Edge swipes for the Steam menus: left-center -> Steam (main) menu,
# right-center -> Quick Access (Options) menu, invoked through the
# SteamUI MenuStore via CDP (no virtual gamepad involved).
MENU_GESTURES = os.environ.get('ALTTAB_MENU_GESTURES', '0') == '1'
# UI language for the switcher window drawn by this daemon
# (frontend reports the Steam client language via the backend).
LANG = 'pt' if os.environ.get('ALTTAB_LANG', 'en').lower().startswith('pt') else 'en'
# Info footer ("widget bar") at the bottom of the switcher panel:
# date/time on the left, battery level on the right.
FOOTER = os.environ.get('ALTTAB_FOOTER', '1') == '1'
FOOTER_H = 40
STR = {
    'en': {'title': 'Switch window', 'hint_alt': '  (release Alt to switch)',
           'hint_sticky': '  (Enter confirms, Esc cancels)',
           'hint_touch': '  (tap an app to switch)', 'empty': '(no windows)',
           'charging': 'Charging', 'full': 'Full',
           'wd': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
           'mon': ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                   'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']},
    'pt': {'title': 'Alternar janela', 'hint_alt': '  (solte o Alt para trocar)',
           'hint_sticky': '  (Enter confirma, Esc cancela)',
           'hint_touch': '  (toque em um app para trocar)', 'empty': '(nenhuma janela)',
           'charging': 'Carregando', 'full': 'Cheio',
           'wd': ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom'],
           'mon': ['jan', 'fev', 'mar', 'abr', 'mai', 'jun',
                   'jul', 'ago', 'set', 'out', 'nov', 'dez']},
}[LANG]

logf = open(LOG_PATH, 'a', buffering=1)
def log(*a):
    print(*a, file=logf, flush=True)
    print(*a, flush=True)

def xprop(args, disp, timeout=8):
    try:
        r = subprocess.run(['xprop'] + args, env={**os.environ, 'DISPLAY': disp},
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception as e:
        return ''

def read_cardinal_root(prop, disp=':0'):
    out = xprop(['-root', prop], disp)
    if '=' not in out:
        return []
    return [x.strip() for x in out.split('=', 1)[1].split(',') if x.strip()]

def set_baselayer(appids):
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
        try:
            dev = InputDevice(path)
        except Exception as e:
            log('evdev open fail', path, e)
            return
        log('evdev listening:', path, dev.name)
        try:
            for ev in dev.read_loop():
                if ev.type == ecodes.EV_KEY:
                    if ev.code in REV:
                        if ev.value != 2:
                            log('ev', dev.name[:24], REV[ev.code], ev.value)
                        ev_queue.put((dev.name, REV[ev.code], ev.value))  # 1 press, 2 repeat, 0 release
                    elif ev.value == 1:
                        # Unlisted key (letters, F-keys...): only matters as
                        # "another key was pressed" while Meta is held, so a
                        # Meta+key chord (e.g. Fn+F5 on compact keyboards,
                        # whose Fn emits LMETA) is not mistaken for a lone
                        # Super tap. Silent unless Meta is down (no log spam
                        # while typing).
                        if meta_down_at is not None:
                            log('ev', dev.name[:24], 'OTHER:' + ecodes.KEY.get(ev.code, str(ev.code)))
                        ev_queue.put((dev.name, 'OTHER', 1))
        except Exception as e:
            log('evdev loop end', path, e)
    finally:
        if seen is not None:
            seen.discard(path)
            try:
                seen.discard(os.path.realpath(path))
            except Exception:
                pass

def is_keyboard(path):
    try:
        dev = InputDevice(path)
        caps = dev.capabilities().get(ecodes.EV_KEY, [])
        dev.close()
        return ecodes.KEY_TAB in caps and ecodes.KEY_LEFTALT in caps
    except Exception:
        return False

def evdev_supervisor():
    seen = set()
    while True:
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
        time.sleep(5)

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

def gesture_zone(sx, sy):
    # ZONE_PX is the activation-area size in pixels from the relevant
    # edge(s); the bottom/top modes additionally require the central
    # horizontal band (400..880) so vertical scrolls starting mid-
    # screen don't arm the gesture.
    if GESTURE_MODE == 'bottom':
        return 'B' if (sy >= 800 - ZONE_PX and 400 <= sx <= 880) else None
    if GESTURE_MODE == 'top':
        return 'T' if (sy < ZONE_PX and 400 <= sx <= 880) else None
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
    if sy < ZONE_PX and 400 <= sx <= 880:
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

def _cdp_evaluate(expr, title_sub='SharedJSContext', timeout=5):
    """Evaluate JS in a CDP page target (matched by title substring)
    via a minimal WebSocket client (system python3 has no websockets
    module)."""
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=timeout)
    conn.request('GET', '/json/list')
    resp = conn.getresponse()
    targets = json.loads(resp.read().decode('utf-8', 'ignore'))
    conn.close()
    wsurl = None
    for t in targets:
        if title_sub in (t.get('title') or '') and t.get('webSocketDebuggerUrl'):
            wsurl = t['webSocketDebuggerUrl']
            break
    if not wsurl:
        raise RuntimeError('CDP target %r not found' % title_sub)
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
        mid = [0]
        def send(method, params):
            mid[0] += 1
            _ws_send_frame(sock, 0x81, json.dumps(
                {'id': mid[0], 'method': method, 'params': params}).encode())
            return mid[0]
        def wait_for(want):
            while True:
                msg = json.loads(_ws_recv_frame(sock).decode('utf-8', 'ignore'))
                if msg.get('id') == want:
                    return msg
        send('Runtime.enable', {})
        wait_for(mid[0])
        rid = send('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True})
        msg = wait_for(rid)
        result = msg.get('result', {}).get('result', {})
        return result.get('value', json.dumps(msg.get('result', {}))[:200])
    finally:
        try:
            sock.close()
        except Exception:
            pass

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

def _build_palette(vars):
    P = dict(DEFAULT_PALETTE)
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
            P['sel_row'] = _mix(P['accent'], P['panel'], 0.38)
            P['card_sel'] = _mix(P['accent'], P['card'], 0.25)
        except Exception:
            pass
    return P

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

def fetch_theme_palette():
    # Sampled fresh on every session open (the CSS Loader applies
    # themes instantly, so the switcher picks them up on the next
    # open). The CDP round-trip is loopback-cheap; a short timeout
    # plus last-good fallback guards against a wedged endpoint
    # delaying the switcher.
    try:
        raw = _cdp_evaluate(_PALETTE_EXPR, 'Big Picture', timeout=1.5)
        vars = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(vars, dict) or not vars:
            raise RuntimeError('empty palette vars')
        pal = _build_palette(vars)
        sig = tuple(sorted(pal.items()))
        if sig != _PALETTE_CACHE['sig']:
            log('theme palette accent=%s panel=%s bg=%s text=%s' %
                (pal['accent'], pal['panel'], pal['bg'], pal['text_title']))
            _PALETTE_CACHE['sig'] = sig
        _PALETTE_CACHE['pal'] = pal
        return pal
    except Exception as e:
        log('theme palette fetch failed, using %s:' %
            ('last good palette' if _PALETTE_CACHE['pal'] else 'defaults'), e)
        return _PALETTE_CACHE['pal'] or DEFAULT_PALETTE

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
                            ev_queue.put((dev.name, 'TOUCH', 1))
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
                            ev_queue.put((dev.name, 'MENU_HOME', 1))
                    elif s['zone'] in ('ML', 'MR'):
                        horiz = (sx - x0) if s['zone'] == 'ML' else (x0 - sx)
                        if horiz >= TRAVEL_PX and abs(sy - y0) < 220:
                            s['fired'] = True
                            which = 'MAIN' if s['zone'] == 'ML' else 'QA'
                            log('touch menu gesture', s['zone'], '->', which)
                            ev_queue.put((dev.name, 'MENU_' + which, 1))
                    elif gesture_triggered(s['zone'], s['start'], sx, sy):
                        s['fired'] = True
                        log('touch gesture', GESTURE_MODE, '-> open switcher')
                        ev_queue.put((dev.name, 'TOUCH', 1))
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

def mru_thread():
    last = None
    while True:
        cur = focused_app()
        if cur and cur != last:
            if cur != APPID:
                mru_push(cur)
            last = cur
        time.sleep(0.25)

# ---------------- Tk window ----------------
import tkinter as tk
import tkinter.font as tkfont

root = tk.Tk()
root.title('AltTabSwitcher')
root.geometry('1280x800+0+0')
cv = tk.Canvas(root, width=1280, height=800, bg='#101216', highlightthickness=0)
cv.pack(fill='both', expand=True)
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
        out = xprop(['-id', win, '_NET_WM_NAME'], ':1')
        name = out.split('=', 1)[1].strip().strip('"') if '=' in out else ''
        import re as _re
        wc = xprop(['-id', win, 'WM_CLASS'], ':1')
        classes = _re.findall(r'"([^"]*)"', wc)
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
        data = open(paths[0], 'rb').read()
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

def rasterize_to_png(src, dst):
    try:
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        pb = GdkPixbuf.Pixbuf.new_from_file(src)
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
    # 2) Steam librarycache PNG fallback
    if path is None:
        cand = os.path.expanduser('~/.local/share/Steam/appcache/librarycache/%s.png' % appid)
        if os.path.exists(cand):
            path = cand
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
            raw = open('/proc/%s/cmdline' % pid, 'rb').read()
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

_X11 = None
_X11_ERR_HANDLER = None

def _x11():
    global _X11, _X11_ERR_HANDLER
    if _X11 is not None:
        return _X11
    import ctypes
    lib = ctypes.CDLL('libX11.so.6')
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XGetGeometry.restype = ctypes.c_int
    lib.XGetGeometry.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    lib.XGetImage.restype = ctypes.c_void_p
    lib.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                              ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
    lib.XGetPixel.restype = ctypes.c_ulong
    lib.XGetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.XDestroyImage.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    ERRF = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)
    _X11_ERR_HANDLER = ERRF(lambda d: 0)
    lib.XSetErrorHandler(ctypes.cast(_X11_ERR_HANDLER, ctypes.c_void_p))
    dpy = lib.XOpenDisplay(b':1')
    if not dpy:
        raise RuntimeError('XOpenDisplay :1 failed')
    lib.XSynchronize(ctypes.c_void_p(dpy), 1) if hasattr(lib, 'XSynchronize') else None
    _X11 = (lib, dpy)
    return _X11

THUMB_TTL = int(os.environ.get('ALTTAB_THUMB_TTL', '300'))
LAYOUT = os.environ.get('ALTTAB_LAYOUT', 'thumbs').lower()

def capture_thumb(appid, win):
    """Snapshot a window via XGetImage -> scaled PPM -> Tk PhotoImage (or None).

    Per-app TTL cache: a thumbnail file younger than THUMB_TTL seconds is
    reused as-is; each app has its own timer (file mtime), so Alt+Tab
    stays instant and only expired apps are re-captured. Filenames are
    fixed per (appid, window), so nothing accumulates on disk.
    """
    import ctypes
    cache_path = os.path.join(ICON_DIR, 'thumb_%s_%s.ppm' % (appid, win))
    try:
        if os.path.exists(cache_path) and time.time() - os.path.getmtime(cache_path) < THUMB_TTL:
            log('thumb cache hit', appid)
            return tk.PhotoImage(file=cache_path)
    except Exception:
        pass
    try:
        lib, dpy = _x11()
        root_id = ctypes.c_int(); gx = ctypes.c_int(); gy = ctypes.c_int()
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
            BOXW, BOXH = 184, 116
            s = min(BOXW / w, BOXH / h)
            tw = max(1, round(w * s)); th = max(1, round(h * s))
            buf = bytearray(b'P6\n%d %d\n255\n' % (tw, th))
            for yy in range(th):
                sy = min(h - 1, yy * h // th)
                for xx in range(tw):
                    sx = min(w - 1, xx * w // tw)
                    p = lib.XGetPixel(img, sx, sy)
                    buf += bytes(((p >> 16) & 0xff, (p >> 8) & 0xff, p & 0xff))
        finally:
            lib.XDestroyImage(img)
        path = os.path.join(ICON_DIR, 'thumb_%s_%s.ppm' % (appid, win))
        with open(path, 'wb') as f:
            f.write(bytes(buf))
        return tk.PhotoImage(file=path)
    except Exception as e:
        log('capture_thumb fail', appid, win, e)
        return None

def load_icon_image(path, target=44):
    try:
        img = tk.PhotoImage(file=path)
        m = max(img.width(), img.height())
        if m > target:
            f = (m + target - 1) // target
            img = img.subsample(f, f)
        return img
    except Exception:
        return None

def focusable_apps():
    # 769 is Steam itself (its window lives on :0); never list it.
    return [a for a in read_cardinal_root('GAMESCOPE_FOCUSABLE_APPS') if a not in (APPID, '769')]

# ---------------- session state ----------------
class Session:
    def __init__(self, sticky, via_touch=False):
        self.sticky = sticky
        self.via_touch = via_touch
        self.saved = read_cardinal_root('GAMESCOPECTRL_BASELAYER_APPID')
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
            thumb = capture_thumb(appid, win) if (win and LAYOUT == 'thumbs') else None
            if thumb is not None:
                self.thumbs[appid] = thumb
                self._refs.append(thumb)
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
        # Paint BEFORE flipping the baselayer: gamescope may present
        # the surface's previous frame first if the property change
        # lands before our redraw (stale-palette flash on open).
        draw(self)
        root.update()
        set_baselayer([APPID] + self.saved)
        log('session start sticky=%s apps=%s sel=%d current=%s' % (sticky, self.apps, self.sel, self.current))

    def commit(self):
        chosen = self.apps[self.sel] if self.apps else None
        rest = [a for a in self.saved if a != APPID and a != chosen]
        if chosen:
            set_baselayer([chosen] + rest)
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
_footer_stamp = None

NAME_FONT = tkfont.Font(family='Sans', size=22)
NAME_FONT16 = tkfont.Font(family='Sans', size=16)
TITLE_FONT = tkfont.Font(family='Sans', size=22, weight='bold')
FOOTER_FONT = tkfont.Font(family='Sans', size=16)
ROW_RECTS = []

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
            pct = max(0, min(100, int(open(cap).read().strip())))
            status = open(os.path.join(os.path.dirname(cap), 'status')).read().strip()
            return pct, status
        except Exception:
            continue
    return None

def footer_clock_text():
    now = time.localtime()
    return '%s, %02d %s %d · %02d:%02d' % (
        STR['wd'][now.tm_wday], now.tm_mday, STR['mon'][now.tm_mon - 1],
        now.tm_year, now.tm_hour, now.tm_min)

def draw_footer(px0, px1, panel_bottom, P):
    """Info bar strip at the bottom of the panel (date/time left,
    battery right), inset so the panel outline stays visible.
    Future widgets (volume, Bluetooth, Wi-Fi indicators) can be
    added to the right group next to the battery — intentionally
    not implemented yet; widgets come one at a time."""
    global _footer_stamp
    _footer_stamp = time.strftime('%Y%m%d%H%M')
    fy0 = panel_bottom - FOOTER_H
    fy = fy0 + FOOTER_H // 2
    cv.create_rectangle(px0 + 3, fy0, px1 - 3, panel_bottom - 3, fill=P['card'], outline='')
    cv.create_line(px0 + 3, fy0, px1 - 3, fy0, fill=P['card_edge'], width=2)
    cv.create_text(px0 + 24, fy, text=footer_clock_text(), fill=P['text_muted'], font=FOOTER_FONT, anchor='w')
    bat = read_battery()
    if bat:
        pct, status = bat
        bw, bh = 36, 18
        bx1, bx0 = px1 - 24, px1 - 24 - bw
        by0, by1 = fy - bh // 2, fy + bh // 2
        fill = P['accent'] if status == 'Charging' else P['text_name']
        cv.create_rectangle(bx0, by0, bx0 + bw, by1, outline=P['text_muted'], width=2)
        inner = max(0, round((bw - 6) * pct / 100))
        if inner > 0:
            cv.create_rectangle(bx0 + 3, by0 + 3, bx0 + 3 + inner, by1 - 3, fill=fill, outline='')
        cv.create_rectangle(bx1 + 1, fy - 5, bx1 + 5, fy + 5, fill=P['text_muted'], outline='')
        pct_text = '%d%%' % pct
        cv.create_text(bx0 - 10, fy, text=pct_text, fill=P['text_name'], font=FOOTER_FONT, anchor='e')
        stext = STR['charging'] if status == 'Charging' else (STR['full'] if status == 'Full' else '')
        if stext:
            sx = bx0 - 10 - FOOTER_FONT.measure(pct_text) - 14
            cv.create_text(sx, fy, text=stext, fill=P['text_muted'], font=FOOTER_FONT, anchor='e')

def draw_title_text(sess, max_w):
    hint = STR['hint_touch'] if sess.via_touch else (STR['hint_sticky'] if sess.sticky else STR['hint_alt'])
    full = STR['title'] + hint
    if TITLE_FONT.measure(full) <= max_w:
        return full
    if TITLE_FONT.measure(STR['title']) <= max_w:
        return STR['title']
    return fit_text(STR['title'], max_w, TITLE_FONT)

def draw(sess):
    P = sess.palette
    ROW_RECTS.clear()
    cv.delete('all')
    cv.create_rectangle(0, 0, 1280, 800, fill=P['bg'])
    if not sess.apps:
        cv.create_text(640, 400, text=STR['empty'], fill=P['text_muted'], font=('Sans', 24))
        root.update_idletasks()
        return
    if LAYOUT != 'thumbs':
        # List layout: icon + name rows (no thumbnail captures).
        n = len(sess.apps)
        row_h = 52
        panel_h = 104 + n * row_h + 30 + (FOOTER_H if FOOTER else 0)
        y0 = (800 - panel_h) // 2
        cv.create_rectangle(240, y0, 1040, y0 + panel_h, fill=P['panel'], outline=P['panel_edge'], width=3)
        cv.create_text(640, y0 + 45, text=draw_title_text(sess, 768), fill=P['text_title'], font=TITLE_FONT)
        for i, appid in enumerate(sess.apps):
            y = y0 + 104 + i * row_h
            name = sess.names.get(appid, 'App ' + appid)
            fg = P['text_sel'] if i == sess.sel else P['text_name']
            if i == sess.sel:
                cv.create_rectangle(260, y - 26, 1020, y + 26, fill=P['sel_row'], outline='')
            img = sess.images.get(appid)
            if img is not None:
                cv.create_text(268, y, text=('▸' if i == sess.sel else ''), fill=fg, font=('Sans', 22), anchor='w')
                cv.create_image(318, y, image=img, anchor='center')
                tx = 352
                label = fit_text(name, 1020 - tx - 12)
            else:
                tx = 300
                marker = '▸ ' if i == sess.sel else '  '
                label = fit_text(marker + name, 1020 - tx - 12)
            ROW_RECTS.append((260, y - 26, 1020, y + 26, i))
            cv.create_text(tx, y, text=label, fill=fg, font=('Sans', 22), anchor='w')
        if FOOTER:
            draw_footer(240, 1040, y0 + panel_h, P)
        root.update_idletasks()
        return
    n = len(sess.apps)
    CARD_W, CARD_H, THUMB_H, GAP = 204, 172, 116, 12
    cols = max(1, min(n, 5))
    rows = (n + cols - 1) // cols
    panel_w = cols * CARD_W + (cols - 1) * GAP + 32
    panel_h = 64 + rows * (CARD_H + GAP) - GAP + 18 + (FOOTER_H if FOOTER else 0)
    px = (1280 - panel_w) // 2
    py = (800 - panel_h) // 2
    cv.create_rectangle(px, py, px + panel_w, py + panel_h, fill=P['panel'], outline=P['panel_edge'], width=3)
    cv.create_text(640, py + 32, text=draw_title_text(sess, panel_w - 24), fill=P['text_title'], font=TITLE_FONT)
    for i, appid in enumerate(sess.apps):
        r, c = divmod(i, cols)
        cx = px + 16 + c * (CARD_W + GAP)
        cy = py + 64 + r * (CARD_H + GAP)
        sel = (i == sess.sel)
        cv.create_rectangle(cx, cy, cx + CARD_W, cy + CARD_H,
                            fill=P['card_sel'] if sel else P['card'],
                            outline=P['accent'] if sel else P['card_edge'], width=3 if sel else 1)
        ROW_RECTS.append((cx, cy, cx + CARD_W, cy + CARD_H, i))
        name = sess.names.get(appid, 'App ' + appid)
        thumb = sess.thumbs.get(appid)
        icon = sess.images.get(appid)
        cy_img = cy + 10 + THUMB_H // 2
        if thumb is not None:
            cv.create_image(cx + CARD_W // 2, cy_img, image=thumb, anchor='center')
        elif icon is not None:
            cv.create_image(cx + CARD_W // 2, cy_img, image=icon, anchor='center')
        else:
            cv.create_text(cx + CARD_W // 2, cy_img, text=('▸' if sel else '▫'),
                           fill=P['text_muted'], font=('Sans', 30), anchor='center')
        fg = P['text_sel'] if sel else P['text_name']
        label_y = cy + 10 + THUMB_H + 26
        simg = sess.small_images.get(appid)
        if simg is not None:
            label = fit_text(name, CARD_W - 52, NAME_FONT16)
            tw = NAME_FONT16.measure(label)
            total = simg.width() + 8 + tw
            ix = cx + CARD_W // 2 - total // 2
            cv.create_image(ix + simg.width() // 2, label_y, image=simg, anchor='center')
            cv.create_text(ix + simg.width() + 8, label_y, text=label,
                           fill=fg, font=('Sans', 16), anchor='w')
        else:
            label = fit_text(name, CARD_W - 20, NAME_FONT16)
            cv.create_text(cx + CARD_W // 2, label_y, text=label,
                           fill=fg, font=('Sans', 16), anchor='center')
    if FOOTER:
        draw_footer(px, px + panel_w, py + panel_h, P)
    root.update_idletasks()

def end_session(commit):
    global session
    if session is None:
        return
    chosen = session.commit() if commit else (session.cancel() or None)
    session = None
    mru_push(chosen) if chosen else None

def on_canvas_click(event):
    global session
    if session is None:
        return
    for (x0, y0, x1, y1, idx) in ROW_RECTS:
        if x0 <= event.x <= x1 and y0 <= event.y <= y1:
            session.sel = idx
            log('touch/click row', idx, session.apps[idx] if idx < len(session.apps) else '?')
            end_session(commit=True)
            return
    if session.via_touch:
        # Tap outside the panel cancels a touch-opened session.
        log('touch outside panel -> cancel')
        end_session(commit=False)

cv.bind('<Button-1>', on_canvas_click)

def poll_events():
    global session, alt_down, shift_down, meta_down_at, meta_other, _footer_stamp
    try:
        while True:
            devname, name, val = ev_queue.get_nowait()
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
                if val == 0 and not alt_down and session is not None and not session.sticky:
                    end_session(commit=True)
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
                if name == 'TAB':
                    step = -1 if shift_down else 1
                    session.sel = (session.sel + step) % len(session.apps)
                    draw(session)
                elif session.sticky and name in ('DOWN', 'RIGHT'):
                    session.sel = (session.sel + 1) % len(session.apps)
                    draw(session)
                elif session.sticky and name in ('UP', 'LEFT'):
                    session.sel = (session.sel - 1) % len(session.apps)
                    draw(session)
                elif name == 'ESC':
                    end_session(commit=False)
                elif session.sticky and name == 'ENTER':
                    end_session(commit=True)
                continue
            # --- start Alt+Tab session on first Tab while Alt held ---
            # The opening Tab press only opens; Session already selected
            # the previous app. Further Tab presses cycle.
            if name == 'TAB' and val == 1 and alt_down and session is None:
                session = Session(sticky=False)
    except queue.Empty:
        pass
    # Keep the info footer fresh while a session stays open (the
    # clock/battery otherwise only update on navigation redraws).
    if session is not None and FOOTER and session.apps:
        if time.strftime('%Y%m%d%H%M') != _footer_stamp:
            draw(session)
    root.after(25, poll_events)

def cleanup(*_):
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
    try:
        root.destroy()
    except Exception:
        pass
    log('exit')
    sys.exit(0)

signal.signal(signal.SIGTERM, cleanup)
signal.signal(signal.SIGINT, cleanup)

threading.Thread(target=evdev_supervisor, daemon=True).start()
threading.Thread(target=touch_supervisor, daemon=True).start()
threading.Thread(target=mru_thread, daemon=True).start()
mru_push(focused_app())
log('daemon ready. FOCUSABLE_APPS =', focusable_apps())
root.after(25, poll_events)
root.mainloop()
