"""Leave no WebView2 browser processes or throw-away profiles behind.

The SDK host starts ``msedgewebview2.exe`` as its child. Normally that browser
exits with the host, but when start-up fails (or the host is killed) it can
outlive it, keep the profile locked, and the profile folder then cannot be
deleted. These helpers find the host's browser tree by parent process id,
stop what is still running, and remove profiles once nothing holds them.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Iterable

BROWSER_EXE = "msedgewebview2.exe"
EPHEMERAL_PROFILE_PREFIX = "ui_webview2_"
# Chromium keeps <user-data-dir>/lockfile open without sharing while it runs.
_PROFILE_LOCK = Path("EBWebView") / "lockfile"

_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_FILETIME_EPOCH_OFFSET = 116444736000000000  # 1601-01-01 to 1970-01-01, in 100 ns


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def _process_table() -> list[tuple[int, int, str]]:
    """(pid, parent pid, exe name) for every process, from one snapshot."""
    kernel32 = _kernel32()
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        return []
    rows: list[tuple[int, int, str]] = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return rows


def _created_at(pid: int) -> float | None:
    """Process start as a Unix timestamp, or None when it is gone or not ours to read."""
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return (ticks - _FILETIME_EPOCH_OFFSET) / 10_000_000
    finally:
        kernel32.CloseHandle(handle)


def browser_descendants(
    root_pid: int,
    *,
    since: float,
    table: Iterable[tuple[int, int, str]] | None = None,
    created_at: Callable[[int], float | None] = _created_at,
) -> list[int]:
    """Browser processes started by ``root_pid`` (directly or through each other).

    Windows keeps a dead parent's id in ``th32ParentProcessID``, so this also
    finds a browser whose host has already exited. A process started before
    ``since`` cannot belong to this launch (its id was reused) and is skipped.
    """
    rows = list(_process_table() if table is None else table)
    children: dict[int, list[tuple[int, str]]] = {}
    for pid, parent, exe in rows:
        if pid != parent:
            children.setdefault(parent, []).append((pid, exe))
    found: list[int] = []
    pending = [root_pid]
    seen = {root_pid}
    while pending:
        for pid, exe in children.get(pending.pop(), ()):
            if pid in seen or exe.lower() != BROWSER_EXE:
                continue
            seen.add(pid)
            started = created_at(pid)
            if started is None or started < since - 1.0:
                continue
            found.append(pid)
            pending.append(pid)
    return found


def _terminate(pids: Iterable[int]) -> None:
    kernel32 = _kernel32()
    for pid in pids:
        handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, pid)
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def stop_browser_tree(host_pid: int, *, since: float, grace_s: float = 2.0) -> list[int]:
    """Stop browsers belonging to a private, single-use profile only.

    Callers must exclude shared profiles: WebView2 can keep the first host
    as the browser's parent even after another editor attaches to it.
    Returns the ids that had to be terminated after ``grace_s``.
    """
    if sys.platform != "win32" or not host_pid:
        return []
    deadline = time.monotonic() + max(0.0, grace_s)
    while True:
        remaining = browser_descendants(host_pid, since=since)
        if not remaining:
            return []
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    _terminate(remaining)
    return remaining


def profile_in_use(profile: Path) -> bool:
    """True while a browser holds the profile's lock file.

    The check deletes a lock file nobody holds (that is how Windows tells
    whether it is open), so call it only on a profile about to be removed.
    """
    lock = Path(profile) / _PROFILE_LOCK
    if not lock.exists():
        return False
    try:
        os.remove(lock)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def remove_profile(profile: Path, *, attempts: int = 10, delay_s: float = 0.2) -> bool:
    """Delete a throw-away profile, retrying while the browser releases its files."""
    profile = Path(profile)
    for attempt in range(max(1, attempts)):
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return True
        if attempt + 1 < attempts:
            time.sleep(delay_s)
    return False


def sweep_stale_profiles(
    root: Path | None = None,
    *,
    max_age_s: float = 3600.0,
    now: float | None = None,
) -> int:
    """Remove throw-away profiles left by earlier runs; returns how many were removed.

    Only folders older than ``max_age_s`` whose browser lock is free are touched,
    so a profile still used by another running editor is left alone.
    """
    root = Path(root or tempfile.gettempdir())
    now = time.time() if now is None else now
    removed = 0
    try:
        candidates = [p for p in root.iterdir() if p.is_dir() and p.name.startswith(EPHEMERAL_PROFILE_PREFIX)]
    except OSError:
        return 0
    for profile in candidates:
        try:
            age = now - profile.stat().st_mtime
        except OSError:
            continue
        if age < max_age_s or profile_in_use(profile):
            continue
        if remove_profile(profile, attempts=1):
            removed += 1
    return removed
