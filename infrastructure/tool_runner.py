"""Run external tools for the simulator and font pipelines: cancellation, progress, process trees, file digests."""
from __future__ import annotations

import hashlib
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from infrastructure.processes import consoleless_process_options


class OperationCancelled(RuntimeError):
    """Raised when a GUI preview operation has been superseded or stopped."""


ProgressCallback = Callable[[str], None]


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("操作已取消")


def _report(callback: ProgressCallback | None, message: str) -> None:
    if callback is not None:
        callback(message)


def _kill_process_tree(pid: int) -> None:
    """Stop a helper and every child.  Windows terminate() leaves ninja holding .ninja_log."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        # Localized taskkill output uses the console code page even when
        # Python runs in UTF-8 mode. Cancellation needs only the exit status.
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **consoleless_process_options())
        return
    try:
        subprocess.run(["kill", "-TERM", str(pid)], capture_output=True, timeout=5)
    except OSError:
        pass


def _run_cancellable(command: list[str], *, cancel_event: threading.Event | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a tool while giving the UI a cooperative, polling cancellation point."""
    _check_cancel(cancel_event)
    process = subprocess.Popen(
        command, cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace",
        **consoleless_process_options(),
    )
    while True:
        try:
            # communicate() drains both pipes, unlike poll(), so verbose
            # compilers cannot deadlock once their stdout buffer fills.
            stdout, stderr = process.communicate(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            if cancel_event is not None and cancel_event.is_set():
                _kill_process_tree(process.pid)
                try:
                    stdout, stderr = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
                raise OperationCancelled("操作已取消")
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _write_text_if_changed(path: Path, content: str) -> bool:
    """Avoid invalidating Ninja's dependency graph for unchanged inputs."""
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8", newline="\n")
    return True


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
