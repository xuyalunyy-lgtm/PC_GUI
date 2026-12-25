"""Sample the editor and its WebView2 descendants without third-party packages."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
        ("exe", wintypes.WCHAR * 260),
    ]


class _Counters(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD),
                ("peak", ctypes.c_size_t), ("resident", ctypes.c_size_t),
                ("other", ctypes.c_size_t * 6)]


class WorkingSetSampler:
    """Report simultaneous working sets. Shared pages may contribute to multiple processes."""
    def __init__(self, root_pid: int, *, monitor_cleanup: bool = False):
        self.pid = root_pid
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        for next_entry in (self.api.Process32FirstW, self.api.Process32NextW):
            next_entry.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        self.api.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
        self.samples = 0
        self.peak = 0
        self.processes = 0
        self.current = 0
        self._children = {} if monitor_cleanup else None
        self.api.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4

    def _birth(self, handle):
        times = [wintypes.FILETIME() for _ in range(4)]
        if self.api.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            if times[1].dwHighDateTime or times[1].dwLowDateTime:
                return None
            return times[0].dwHighDateTime, times[0].dwLowDateTime
        return None

    def surviving_children(self, grace_sec: float = 8) -> list[int]:
        """Only count previously observed, queryable descendants, excluding reused PIDs."""
        remaining = dict(self._children or {})
        deadline = time.monotonic() + grace_sec
        while remaining:
            for pid, created in list(remaining.items()):
                handle = self.api.OpenProcess(0x1000, False, pid)
                try:
                    if not handle or self._birth(handle) != created:
                        del remaining[pid]
                finally:
                    if handle:
                        self.api.CloseHandle(handle)
            if time.monotonic() >= deadline:
                break
            if remaining:
                time.sleep(0.25)
        return sorted(remaining)

    def sample(self):
        snapshot = self.api.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if snapshot == wintypes.HANDLE(-1).value:
            return
        children: dict[int, list[int]] = {}
        try:
            row = _ProcessEntry(size=ctypes.sizeof(_ProcessEntry))
            more = self.api.Process32FirstW(snapshot, ctypes.byref(row))
            while more:
                children.setdefault(row.parent, []).append(row.pid)
                more = self.api.Process32NextW(snapshot, ctypes.byref(row))
        finally:
            self.api.CloseHandle(snapshot)
        pending = [self.pid]
        seen = set()
        total = count = 0
        while pending:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            pending.extend(children.get(pid, []))
            handle = self.api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            try:
                if self._children is not None and pid != self.pid and pid not in self._children:
                    created = self._birth(handle)
                    if created:
                        self._children[pid] = created
                counters = _Counters(size=ctypes.sizeof(_Counters))
                if self.api.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size):
                    total += counters.resident
                    count += 1
            finally:
                self.api.CloseHandle(handle)
        self.current = total
        if total:
            self.peak = max(self.peak, total)
            self.processes = max(self.processes, count)
            self.samples += 1
