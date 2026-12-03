"""Launch desktop helpers without allocating a Windows console window."""
from __future__ import annotations

import subprocess
import sys


def consoleless_process_options() -> dict[str, int]:
    # CREATE_NO_WINDOW suppresses the console, while GUI windows (SDL/Win32)
    # remain visible. Pipe capture and process cancellation work normally.
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def allow_foreground_window(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(pid)
