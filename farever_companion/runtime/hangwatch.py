"""Hang watchdog: write every thread's stack when the UI thread stops.

A frozen window leaves nothing behind. `run.log` on 2026-12-09 14:04 shows a
session start and then no line at all: no exception, no reentry report, no
exit marker, so the app was still alive but not processing events. A
traceback is the only thing that says WHERE it stopped.

This module keeps one cheap heartbeat: a 1 s QTimer on the GUI thread. A
daemon thread watches that beat and, when it is older than the threshold,
dumps all thread stacks through `faulthandler`. The dump goes into the dev
crash log (`FAREVER_DEV_CRASH_LOG`, i.e. `run.log`) when the launcher set
one, and to stderr otherwise: the dev launcher keeps stderr on its console,
so a stderr-only dump never reached the file. Dumps repeat at most every
30 s so one long hang does not fill the log.

It also writes one `[alive]` line a minute (uptime and memory in use). A
session that has no `[alive]` line near the freeze time was killed or
died; a session whose lines keep coming while the window is frozen is a
hang. Memory that climbs in those lines is the other suspect: the app
started to free themselves.

It never changes app behaviour: no exception is raised, nothing is blocked,
and a failure to install only prints one line.
"""
from __future__ import annotations

import faulthandler
import os
import sys
import threading
import time

#: Seconds without a heartbeat before the UI thread counts as hung. Windows
#: paints "(Not responding)" after about 5 s without a message, so a shorter
#: threshold records the stall the player actually sees (reported 2026-12-09).
DEFAULT_THRESHOLD_S = 4.0
#: Seconds between two `[alive]` lines.
ALIVE_S = 60.0
#: Seconds between two dumps while the same hang continues.
REPEAT_S = 30.0

_threshold = DEFAULT_THRESHOLD_S
_last_beat = time.monotonic()
_last_dump = 0.0
_started = time.monotonic()
last_alive = 0.0


def beat() -> None:
    """Called on the GUI thread once a second by the installed QTimer."""
    global _last_beat
    _last_beat = time.monotonic()


def rss_mb():
    """Memory this process holds, in MB, or None if Windows will not say."""
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD),
                        ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        counters = _PMC()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        # Declared types matter: without them the pseudo handle comes back
        # cut to 32 bits and the call fails with a zero answer.
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
                                               ctypes.POINTER(_PMC),
                                               wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(),
                                          ctypes.byref(counters), counters.cb):
            return None
        return counters.WorkingSetSize / (1024.0 * 1024.0)
    except Exception:
        return None


def _dev_log():
    """The dev crash log writer when the launcher set one, else None.

    Same writer and descriptor as the crash capture, so a session's entries
    stay in order. A failure here only costs the file copy.
    """
    path = os.environ.get("FAREVER_DEV_CRASH_LOG", "").strip()
    if not path:
        return None
    try:
        from . import crash_log
        return crash_log.open_dev_log(path)
    except Exception:
        return None


def _emit(text: str):
    """Write one diagnostic entry (it ends with a newline) to the dev log,
    else stderr. Returns the writer, whose file a stack dump can share, or
    None when the entry only reached stderr."""
    log = _dev_log()
    if log is not None:
        try:
            if log.append(text):
                return log
        except Exception:
            pass
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        pass
    return None


def _alive_line(now: float) -> None:
    global last_alive
    last_alive = now
    rss = rss_mb()
    mem = f"rss={rss:.0f}MB" if rss is not None else "rss=?"
    _emit(f"[alive] up={now - _started:.0f}s {mem} "
          f"gui_idle={max(0.0, now - _last_beat):.0f}s\n")


def _watch(stop: threading.Event) -> None:
    global _last_dump
    while not stop.wait(1.0):
        now = time.monotonic()
        if now - last_alive >= ALIVE_S:
            _alive_line(now)
        idle = now - _last_beat
        if idle < _threshold:
            continue
        if now - _last_dump < REPEAT_S:
            continue
        _last_dump = now
        try:
            log = _emit(
                f"\n[hang] UI thread idle for {idle:.1f}s - thread stacks follow"
                f"\n[hang] (the top frame of the GUI thread is where it stopped)\n")
            stream = log.file() if log is not None else sys.stderr
            faulthandler.dump_traceback(file=stream, all_threads=True)
            if log is None:
                sys.stderr.flush()
        except Exception:
            pass


def install(widget, threshold_s: float = DEFAULT_THRESHOLD_S) -> None:
    """Start the heartbeat on `widget` and the watcher thread beside it."""
    global _threshold, _last_beat
    from PySide6 import QtCore

    _threshold = threshold_s
    _last_beat = time.monotonic()
    timer = QtCore.QTimer(widget)
    timer.setInterval(1000)
    timer.timeout.connect(beat)
    timer.start()
    # Keep both alive for the widget's lifetime.
    widget._hangwatch_timer = timer
    stop = threading.Event()
    widget._hangwatch_stop = stop
    threading.Thread(target=_watch, args=(stop,), name="hangwatch",
                     daemon=True).start()
