"""Async stdlib helpers for audio mute/stream metadata and Bluetooth control.

Runs inside Decky's PluginLoader (often UID 0), so PipeWire/PulseAudio commands
target the logged-in desktop user's runtime directory instead of `/run/user/0`.
"""
import asyncio
import os
import pwd
import re

_MAC_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_DEVICE_RE = re.compile(r"^Device\s+((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s*(.*)$")
_SINK_INPUT_RE = re.compile(r"^Sink Input #(\d+)")
_PROP_RE = re.compile(r'^\s*([a-zA-Z0-9._-]+)\s*=\s*"(.*)"\s*$')


def _desktop_uid():
    if os.geteuid() != 0:
        return os.getuid()
    for user in ("deck", os.environ.get("SUDO_USER") or ""):
        if not user:
            continue
        try:
            uid = pwd.getpwnam(user).pw_uid
            if os.path.isdir(f"/run/user/{uid}"):
                return uid
        except KeyError:
            pass
    try:
        for entry in sorted(os.listdir("/run/user")):
            if entry.isdigit() and int(entry) >= 1000:
                return int(entry)
    except OSError:
        pass
    return os.getuid()


def _audio_env():
    uid = _desktop_uid()
    env = dict(os.environ)
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("LD_PRELOAD", None)
    runtime_dir = f"/run/user/{uid}"
    if not env.get("XDG_RUNTIME_DIR") or env["XDG_RUNTIME_DIR"] == "/run/user/0":
        env["XDG_RUNTIME_DIR"] = runtime_dir
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and os.path.exists(f"{runtime_dir}/bus"):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime_dir}/bus"
    return env, uid


async def _run(cmd, timeout=5.0, as_audio_user=False):
    kwargs = {
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
    }
    if as_audio_user:
        env, uid = _audio_env()
        kwargs["env"] = env
        if os.geteuid() == 0 and uid != 0:
            kwargs["user"] = uid
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)
    except Exception:
        return -1, ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return proc.returncode or 0, out.decode("utf-8", errors="replace")
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        return -1, ""
    except Exception:
        return -1, ""


def _parse_sink_inputs(text):
    streams = {}
    cur_id = None
    cur_app = ""
    cur_media = ""
    cur_pid = 0
    cur_muted = False

    def flush():
        if cur_id is not None:
            streams[cur_id] = {
                "app": cur_app,
                "media": cur_media,
                "pid": cur_pid,
                "muted": cur_muted,
            }

    for line in text.splitlines():
        m = _SINK_INPUT_RE.match(line.strip())
        if m:
            flush()
            cur_id = m.group(1)
            cur_app = ""
            cur_media = ""
            cur_pid = 0
            cur_muted = False
            continue
        if cur_id is None:
            continue
        stripped = line.strip()
        if stripped.startswith("Mute:"):
            cur_muted = "yes" in stripped.lower()
            continue
        pm = _PROP_RE.match(line)
        if not pm:
            continue
        key, val = pm.group(1), pm.group(2)
        if key == "application.name":
            cur_app = val
        elif key == "media.name":
            cur_media = val
        elif key == "application.process.id":
            try:
                cur_pid = int(val)
            except ValueError:
                cur_pid = 0
    flush()
    return streams


async def read_audio_meta():
    volume = None
    muted = False

    rc, out = await _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3.0, as_audio_user=True)
    if rc == 0:
        m = re.search(r"Volume:\s*([0-9]*\.?[0-9]+)", out)
        if m:
            volume = max(0, min(100, round(float(m.group(1)) * 100)))
            muted = "[MUTED]" in out

    if volume is None:
        rc, out = await _run(["pactl", "get-sink-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3.0, as_audio_user=True)
        if rc == 0:
            m = re.search(r"(\d+)%", out)
            if m:
                volume = max(0, min(100, int(m.group(1))))
        mrc, mout = await _run(["pactl", "get-sink-mute", "@DEFAULT_AUDIO_SINK@"], timeout=3.0, as_audio_user=True)
        if mrc == 0:
            muted = "Mute: yes" in mout

    streams = {}
    src, sout = await _run(["pactl", "list", "sink-inputs"], timeout=3.0, as_audio_user=True)
    if src == 0 and sout:
        streams = _parse_sink_inputs(sout)

    return {"volume": volume, "muted": muted, "streams": streams}


async def set_master_mute(muted: bool) -> bool:
    flag = "1" if muted else "0"
    rc, _ = await _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", flag], timeout=3.0, as_audio_user=True)
    if rc == 0:
        return True
    rc, _ = await _run(["pactl", "set-sink-mute", "@DEFAULT_AUDIO_SINK@", flag], timeout=3.0, as_audio_user=True)
    return rc == 0


async def read_bluetooth():
    powered = False
    rc, show = await _run(["bluetoothctl", "show"], timeout=5.0)
    if rc == 0:
        powered = "Powered: yes" in show

    devs = []
    seen = set()
    rc, out = await _run(["bluetoothctl", "devices", "Paired"], timeout=5.0)
    if rc == 0:
        for line in out.splitlines():
            m = _DEVICE_RE.match(line.strip())
            if m and m.group(1) not in seen:
                addr = m.group(1)
                seen.add(addr)
                devs.append({"name": (m.group(2) or addr).strip(), "addr": addr, "connected": False})

    rc, cout = await _run(["bluetoothctl", "devices", "Connected"], timeout=5.0)
    if rc == 0:
        conn = set()
        for line in cout.splitlines():
            m = _DEVICE_RE.match(line.strip())
            if m:
                conn.add(m.group(1))
        for d in devs:
            d["connected"] = d["addr"] in conn

    return {"powered": powered, "devices": devs}


async def bt_toggle_device(addr: str, connected: bool):
    addr = (addr or "").strip()
    if _MAC_RE.match(addr):
        action = "disconnect" if connected else "connect"
        await _run(["bluetoothctl", action, addr], timeout=25.0)
    return await read_bluetooth()


async def bt_set_power(on: bool):
    await _run(["bluetoothctl", "power", "on" if on else "off"], timeout=15.0)
    return await read_bluetooth()
