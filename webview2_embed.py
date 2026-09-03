#!/usr/bin/env python3
"""Embed Microsoft Edge WebView2 inside a Tk frame (Windows)."""
from __future__ import annotations

import ctypes
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import winreg
import zipfile
from ctypes import byref
from ctypes.wintypes import BOOL, DWORD, HWND, LPARAM
from pathlib import Path
from typing import Any, Callable

from canvas_http import CanvasHttpBridge


MessageHandler = Callable[[str], None]
StateHandler = Callable[[str, str], None]

WEBVIEW2_NUGET = {
    "version": "1.0.2903.40",
    "url": "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg",
}

DOWNLOAD_HEADERS = {"User-Agent": "UIProductivityTool/1.0"}
_EDGE_WEBVIEW_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

user32 = ctypes.windll.user32


def application_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def webview2_cache_directory() -> Path:
    return application_directory() / "runtime" / "webview2"


def webview2_sdk_directory() -> Path:
    return webview2_cache_directory() / "sdk"


def canvas_web_directory() -> Path:
    return Path(__file__).resolve().parent / "canvas_web"


def host_source_path() -> Path:
    return Path(__file__).resolve().parent / "canvas_webview_host.cs"


def host_executable_path() -> Path:
    return webview2_sdk_directory() / "CanvasWebViewHost.exe"


def detect_evergreen_webview2() -> str | None:
    info = evergreen_webview2_info()
    return None if info is None else str(info["version"])


def evergreen_webview2_info() -> dict[str, str] | None:
    """Return Evergreen WebView2 version + install location when present."""
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_EDGE_WEBVIEW_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_EDGE_WEBVIEW_GUID}"),
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_EDGE_WEBVIEW_GUID}"),
    )
    for hive, path in roots:
        try:
            with winreg.OpenKey(hive, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
                if not version or str(version) in {"", "0.0.0.0"}:
                    continue
                location = ""
                try:
                    location, _ = winreg.QueryValueEx(key, "location")
                except OSError:
                    location = ""
                return {"version": str(version), "location": str(location or "")}
        except OSError:
            continue
    return None


def find_evergreen_browser_folder() -> Path | None:
    info = evergreen_webview2_info()
    if info is None:
        return None
    location = Path(info["location"]) if info.get("location") else None
    version = info["version"]
    candidates: list[Path] = []
    if location is not None:
        candidates.append(location / version)
        candidates.append(location)
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    candidates.extend(
        [
            pf86 / "Microsoft" / "EdgeWebView" / "Application" / version,
            pf / "Microsoft" / "EdgeWebView" / "Application" / version,
        ]
    )
    for folder in candidates:
        if (folder / "msedgewebview2.exe").is_file():
            return folder
    return None


def find_fixed_runtime(root: Path | None = None) -> Path | None:
    root = (root or webview2_cache_directory()).resolve()
    if not root.is_dir():
        return None
    for exe in root.rglob("msedgewebview2.exe"):
        return exe.parent
    return None


def _find_edge_browser_exe() -> Path | None:
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    # Versioned Edge installs: Application\<ver>\msedge.exe
    for base in candidates:
        if base.is_file():
            return base
        parent = base.parent
        if parent.is_dir():
            for child in parent.glob("*/msedge.exe"):
                return child
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
            value, _ = winreg.QueryValueEx(key, None)
            path = Path(str(value))
            if path.is_file():
                return path
    except OSError:
        pass
    return None


def ensure_webview2_host(
    *,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[Path | None, list[str]]:
    """Ensure CanvasWebViewHost.exe + WebView2Loader are available."""
    status: list[str] = []
    sdk = webview2_sdk_directory()
    sdk.mkdir(parents=True, exist_ok=True)
    host = host_executable_path()
    loader = sdk / "WebView2Loader.dll"
    core = sdk / "Microsoft.Web.WebView2.Core.dll"
    forms = sdk / "Microsoft.Web.WebView2.WinForms.dll"

    if host.is_file() and loader.is_file() and core.is_file() and forms.is_file():
        status.append(f"WebView2 宿主已就绪: {host}")
        return host, status

    if progress_callback:
        progress_callback("正在准备 WebView2 宿主组件…")
    try:
        request = urllib.request.Request(WEBVIEW2_NUGET["url"], headers=DOWNLOAD_HEADERS)
        with urllib.request.urlopen(request, timeout=180) as response:
            data = response.read()
    except Exception as exc:  # noqa: BLE001
        status.append(f"下载 WebView2 SDK 失败: {exc}")
        return None, status

    wanted = {
        "lib/net462/Microsoft.Web.WebView2.Core.dll": core,
        "lib/net462/Microsoft.Web.WebView2.WinForms.dll": forms,
        "runtimes/win-x64/native/WebView2Loader.dll": loader,
    }
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for src, dst in wanted.items():
                dst.write_bytes(archive.read(src))
    except Exception as exc:  # noqa: BLE001
        status.append(f"解压 WebView2 SDK 失败: {exc}")
        return None, status

    source = host_source_path()
    if not source.is_file():
        status.append(f"缺少宿主源码: {source}")
        return None, status
    # Keep a copy beside the SDK for rebuilds.
    shutil.copy2(source, sdk / "CanvasWebViewHost.cs")

    csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        status.append("未找到 .NET Framework csc.exe，无法编译即时预览宿主")
        return None, status

    if progress_callback:
        progress_callback("正在编译即时预览宿主…")
    completed = subprocess.run(
        [
            str(csc),
            "/nologo",
            "/optimize",
            "/target:winexe",
            "/platform:x64",
            f"/reference:{core.name}",
            f"/reference:{forms.name}",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            f"/out:{host.name}",
            "CanvasWebViewHost.cs",
        ],
        cwd=str(sdk),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0 or not host.is_file():
        status.append(f"编译宿主失败: {(completed.stderr or completed.stdout or '').strip()}")
        return None, status
    status.append(f"WebView2 宿主已编译: {host}")
    return host, status


def prepare_webview2_runtime(
    destination: Path | None = None,
    *,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[Path | None, list[str]]:
    """Prepare a launchable WebView2 host. Prefer system Evergreen runtime."""
    status: list[str] = []
    evergreen = evergreen_webview2_info()
    if evergreen:
        status.append(f"系统 WebView2 Evergreen: {evergreen['version']}")
    host, host_status = ensure_webview2_host(progress_callback=progress_callback)
    status.extend(host_status)
    if host is not None:
        folder = find_evergreen_browser_folder() or find_fixed_runtime(destination)
        return folder, status
    if _find_edge_browser_exe() is not None:
        status.append("系统 Microsoft Edge 可用（备用宿主）")
        return None, status
    status.append("即时预览宿主不可用")
    return None, status


def repair_webview2(progress_callback: Callable[[str], None] | None = None) -> tuple[bool, list[str]]:
    _folder, status = prepare_webview2_runtime(progress_callback=progress_callback)
    ok = host_executable_path().is_file() or _find_edge_browser_exe() is not None
    if ok and not any("宿主" in item for item in status):
        status.append("即时预览宿主可用")
    return ok, status


class WebView2Host:
    """Hosts the offline canvas inside a Tk frame via WebView2."""

    def __init__(
        self,
        parent_widget: Any,
        *,
        on_message: MessageHandler | None = None,
        on_state: StateHandler | None = None,
        asset_root: Path | None = None,
    ) -> None:
        self.parent_widget = parent_widget
        self.on_message = on_message
        self.on_state = on_state
        self._hwnd = int(parent_widget.winfo_id())
        self._available = False
        self._last_error = ""
        self._user_data = Path(tempfile.mkdtemp(prefix="ui_webview2_"))
        self._browser_folder = find_evergreen_browser_folder() or find_fixed_runtime()
        self._edge_proc: subprocess.Popen[str] | None = None
        self._edge_hwnd: int | None = None
        self._embedded = False
        self._http = CanvasHttpBridge(canvas_web_directory(), on_message=self._on_http_message)
        if asset_root is not None:
            self._http.set_asset_root("project", Path(asset_root))
        self._base_url = ""
        self._pending_attach_tries = 0
        self._use_sdk_host = False

    @property
    def available(self) -> bool:
        return self._available

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def base_url(self) -> str:
        return self._base_url

    def _emit_state(self, state: str, detail: str = "") -> None:
        self._last_error = detail
        if self.on_state is not None:
            self.on_state(state, detail)

    def _on_http_message(self, message: dict[str, Any]) -> None:
        if self.on_message is not None:
            self.on_message(json.dumps(message, ensure_ascii=False))

    def set_asset_root(self, folder: Path) -> None:
        self._http.set_asset_root("project", Path(folder))

    def initialize(self) -> bool:
        self._emit_state("loading", "正在初始化即时预览内核")
        if sys.platform != "win32":
            self._emit_state("unavailable", "即时预览内核仅支持 Windows")
            return False

        host, status = ensure_webview2_host(progress_callback=lambda m: self._emit_state("loading", m))
        edge = _find_edge_browser_exe()
        if host is None and edge is None:
            self._emit_state("unavailable", "即时预览内核不可用：" + "; ".join(status))
            return False

        if self._browser_folder is None:
            self._browser_folder = find_evergreen_browser_folder() or find_fixed_runtime()

        try:
            self._base_url = self._http.start()
        except OSError as exc:
            self._emit_state("unavailable", f"即时预览内核不可用：无法启动本地画布服务（{exc}）")
            return False

        url = self._base_url + "index.html"
        try:
            if host is not None:
                self._use_sdk_host = True
                command = [
                    str(host),
                    f"--parent={self._hwnd}",
                    f"--url={url}",
                    f"--user-data={self._user_data}",
                ]
                if self._browser_folder is not None:
                    command.append(f"--browser-folder={self._browser_folder}")
                self._edge_proc = subprocess.Popen(command, cwd=str(host.parent))
            else:
                self._use_sdk_host = False
                self._edge_proc = subprocess.Popen(
                    [
                        str(edge),
                        f"--app={url}",
                        f"--user-data-dir={self._user_data}",
                        "--disable-features=TranslateUI",
                        "--no-first-run",
                        "--disable-extensions",
                    ],
                    cwd=str(canvas_web_directory()),
                )
        except OSError as exc:
            self._http.stop()
            self._emit_state("unavailable", f"即时预览内核不可用：无法启动宿主（{exc}）")
            return False

        self._pending_attach_tries = 0
        # SDK host parents itself; still wait briefly then mark ready.
        self.parent_widget.after(200 if self._use_sdk_host else 300, self._attach_edge_window)
        return True

    def _attach_edge_window(self) -> None:
        self._pending_attach_tries += 1
        if self._use_sdk_host:
            # Host already SetParent'd itself; confirm process is alive.
            if self._edge_proc is not None and self._edge_proc.poll() is None:
                self._available = True
                self._embedded = True
                self._emit_state("ready", "")
                try:
                    self.parent_widget.bind("<Configure>", lambda _e: self._resize_child(), add="+")
                    self.parent_widget.winfo_toplevel().bind("<Configure>", lambda _e: self._resize_child(), add="+")
                except Exception:
                    pass
                return
            if self._pending_attach_tries < 20:
                self.parent_widget.after(150, self._attach_edge_window)
                return
            self._emit_state("unavailable", "即时预览内核不可用：WebView2 宿主进程已退出")
            self.destroy()
            return

        hwnd = self._find_edge_hwnd()
        if hwnd:
            GWL_STYLE = -16
            GWL_EXSTYLE = -20
            WS_CAPTION = 0x00C00000
            WS_THICKFRAME = 0x00040000
            WS_SYSMENU = 0x00080000
            WS_MINIMIZEBOX = 0x00020000
            WS_MAXIMIZEBOX = 0x00010000
            WS_POPUP = 0x80000000
            WS_CHILD = 0x40000000
            WS_EX_TOOLWINDOW = 0x00000080
            style = user32.GetWindowLongW(hwnd, GWL_STYLE)
            style = (style | WS_POPUP) & ~WS_CAPTION & ~WS_THICKFRAME & ~WS_SYSMENU & ~WS_MINIMIZEBOX & ~WS_MAXIMIZEBOX
            user32.SetWindowLongW(hwnd, GWL_STYLE, style)
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_TOOLWINDOW)
            embedded = bool(user32.SetParent(hwnd, self._hwnd))
            if embedded:
                style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                user32.SetWindowLongW(hwnd, GWL_STYLE, (style | WS_CHILD) & ~WS_POPUP)
            self._edge_hwnd = hwnd
            self._embedded = embedded
            self._resize_child()
            self._available = True
            self._emit_state("ready", "")
            try:
                self.parent_widget.bind("<Configure>", lambda _e: self._resize_child(), add="+")
                self.parent_widget.winfo_toplevel().bind("<Configure>", lambda _e: self._resize_child(), add="+")
            except Exception:
                pass
            self.parent_widget.after(100, self._resize_child)
            return
        if self._pending_attach_tries < 40:
            self.parent_widget.after(150, self._attach_edge_window)
            return
        self._emit_state("unavailable", "即时预览内核不可用：无法将 Edge 嵌入主界面")
        self.destroy()

    def _find_edge_hwnd(self) -> int | None:
        pid = getattr(self._edge_proc, "pid", None)
        if not pid:
            return None
        found: list[int] = []

        @ctypes.WINFUNCTYPE(BOOL, HWND, LPARAM)
        def enum_proc(hwnd, _lparam):  # type: ignore[misc]
            process_id = DWORD()
            user32.GetWindowThreadProcessId(hwnd, byref(process_id))
            if process_id.value == pid and user32.IsWindowVisible(hwnd):
                if user32.GetWindow(hwnd, 4) == 0:  # GW_OWNER
                    found.append(int(hwnd))
            return True

        user32.EnumWindows(enum_proc, 0)
        return found[0] if found else None

    def _resize_child(self) -> None:
        if self._use_sdk_host:
            return  # SDK host tracks parent client rect itself.
        if not self._edge_hwnd:
            return
        try:
            self.parent_widget.update_idletasks()
            width = max(1, int(self.parent_widget.winfo_width()))
            height = max(1, int(self.parent_widget.winfo_height()))
        except Exception:
            return
        if getattr(self, "_embedded", False):
            user32.MoveWindow(self._edge_hwnd, 0, 0, width, height, True)
            return
        try:
            x = int(self.parent_widget.winfo_rootx())
            y = int(self.parent_widget.winfo_rooty())
        except Exception:
            return
        user32.SetWindowPos(self._edge_hwnd, 0, x, y, width, height, 0x0040)

    def post_json(self, message: dict) -> None:
        self._http.post_json(message)

    def resize(self) -> None:
        self._resize_child()

    def destroy(self) -> None:
        self._available = False
        if self._edge_hwnd:
            try:
                user32.ShowWindow(self._edge_hwnd, 0)
                user32.SetParent(self._edge_hwnd, 0)
            except Exception:
                pass
            self._edge_hwnd = None
        if self._edge_proc is not None and self._edge_proc.poll() is None:
            try:
                self._edge_proc.terminate()
            except OSError:
                pass
            self._edge_proc = None
        self._http.stop()
        shutil.rmtree(self._user_data, ignore_errors=True)
