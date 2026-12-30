"""Headless daemon entrypoint: flock, parent watch, stdin/stdout JSON-lines loop."""
import fcntl
import json
import os
import queue
import signal
import sys
import threading
import time

from . import media
from .input_evdev import InputMonitor
from .session import SessionController
from .x11 import MruTracker

_LOG_PATH = os.environ.get("ALTTAB_LOG", "/tmp/decky-alt-tab-daemon.log")
_log_file = None
_log_lock = threading.Lock()
_stdout_lock = threading.Lock()
_lock_file = None


def _open_log():
    global _log_file
    os.makedirs(os.path.dirname(os.path.abspath(_LOG_PATH)), exist_ok=True)
    _log_file = open(_LOG_PATH, "a", buffering=1, encoding="utf-8")


def log(*args):
    line = " ".join(str(a) for a in args)
    with _log_lock:
        if _log_file is not None:
            try:
                _log_file.write(line + "\n")
                _log_file.flush()
            except Exception:
                pass
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:
            pass


def emit_json(obj):
    raw = json.dumps(obj, separators=(",", ":")) + "\n"
    with _stdout_lock:
        try:
            sys.stdout.write(raw)
            sys.stdout.flush()
        except BrokenPipeError:
            pass


def _acquire_single_instance():
    global _lock_file
    lock_path = os.path.join(os.path.dirname(os.path.abspath(_LOG_PATH)), "alttab-daemon.lock")
    _lock_file = open(lock_path, "a+")

    def _try():
        try:
            fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _stamp():
        _lock_file.seek(0)
        _lock_file.truncate()
        _lock_file.write(str(os.getpid()))
        _lock_file.flush()

    if _try():
        _stamp()
        return

    try:
        _lock_file.seek(0)
        old_pid = int(_lock_file.read().strip() or 0)
    except Exception:
        old_pid = 0
    log("single-instance lock held by pid", old_pid, "- terminating it")
    if old_pid and old_pid != os.getpid():
        try:
            os.kill(old_pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(30):
        time.sleep(0.1)
        if _try():
            _stamp()
            log("single-instance lock acquired from pid", old_pid)
            return
    log("single-instance lock unavailable; exiting")
    sys.exit(0)


def _stdin_reader(work_q, stop_event):
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                log("invalid stdin JSON:", line[:200])
                continue
            if isinstance(cmd, dict):
                work_q.put(("cmd", cmd))
    except Exception as e:
        log("stdin reader error:", e)
    finally:
        log("stdin closed, exiting")
        stop_event.set()
        work_q.put(("stop", None))


def _parent_watch(work_q, stop_event):
    parent = os.getppid()
    while not stop_event.is_set():
        stop_event.wait(2.0)
        try:
            if os.getppid() != parent:
                log(f"parent gone (ppid {parent} -> {os.getppid()}), exiting")
                stop_event.set()
                work_q.put(("stop", None))
                return
        except Exception:
            return


def main():
    _open_log()
    _acquire_single_instance()

    stop_event = threading.Event()
    work_q = queue.Queue()

    def _on_signal(signum, _frame):
        log("signal", signum, "received, exiting")
        stop_event.set()
        work_q.put(("stop", None))

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    mru = MruTracker(log, stop_event)
    input_mon = InputMonitor(work_q, log, stop_event)
    controller_ref = [None]

    def _on_thumb_ready(session_id, appid, win, data_uri):
        work_q.put(("thumb", (session_id, appid, win, data_uri)))

    refresher = media.ThumbRefresher(_on_thumb_ready, log)
    controller = SessionController(emit_json, mru, refresher, input_mon, log)
    controller_ref[0] = controller

    threading.Thread(target=media.warmup_pixbuf, args=(log,), daemon=True).start()
    threading.Thread(target=_stdin_reader, args=(work_q, stop_event), daemon=True).start()
    threading.Thread(target=_parent_watch, args=(work_q, stop_event), daemon=True).start()
    mru.start()
    input_mon.start()

    emit_json({"type": "ready", "pid": os.getpid()})
    log(f"headless daemon ready (pid={os.getpid()})")

    while not stop_event.is_set():
        try:
            kind, payload = work_q.get(timeout=controller.next_timeout())
        except queue.Empty:
            controller.tick()
            continue
        if kind == "stop":
            break
        elif kind == "ev":
            controller.handle_input(*payload)
        elif kind == "cmd":
            controller.handle_command(payload)
        elif kind == "thumb":
            controller.handle_thumb_ready(*payload)
        controller.tick()

    log("headless daemon stopped")
