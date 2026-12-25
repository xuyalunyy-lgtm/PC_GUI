"""Sample the editor and its WebView2 descendants without third-party packages."""
from __future__ import annotations

import ctypes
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
    def __init__(self, root_pid: int):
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
                counters = _Counters(size=ctypes.sizeof(_Counters))
                if self.api.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size):
                    total += counters.resident
                    count += 1
            finally:
                self.api.CloseHandle(handle)
        if total:
            self.peak = max(self.peak, total)
            self.processes = max(self.processes, count)
            self.samples += 1
