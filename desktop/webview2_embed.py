#!/usr/bin/env python3
"""Launch Microsoft Edge WebView2 as a top-level editor window (Windows)."""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import winreg
import zipfile
from ctypes import byref
from ctypes.wintypes import BOOL, DWORD, HWND, LPARAM
from pathlib import Path
from typing import Any, Callable

from desktop.canvas_http import CanvasHttpBridge, DEFAULT_PREFERRED_PORT
from desktop.webview2_cleanup import remove_profile, stop_browser_tree, sweep_stale_profiles
from infrastructure.paths import PREVIEW_CACHE_DIR, RESOURCE_ROOT
from infrastructure.project_assets import ProjectAssets

_LOG = logging.getLogger("ui_productivity_gui")


MessageHandler = Callable[[str], None]
StateHandler = Callable[[str, str], None]

WEBVIEW2_NUGET = {
    "version": "1.0.2903.40",
    "url": "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg",
    "sha256": "ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74",
}

DOWNLOAD_HEADERS = {"User-Agent": "UIProductivityTool/1.0"}
_EDGE_WEBVIEW_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
LAUNCH_DESKTOP = "desktop"
LAUNCH_BROWSER_DEBUG = "browser_debug"
LAUNCH_AUTOMATION = "automation"
_LAUNCH_MODES = frozenset({LAUNCH_DESKTOP, LAUNCH_BROWSER_DEBUG, LAUNCH_AUTOMATION})

user32 = ctypes.windll.user32


def application_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def webview2_cache_directory() -> Path:
    return application_directory() / "runtime" / "webview2"


def webview2_sdk_directory() -> Path:
    return webview2_cache_directory() / "sdk"


def canvas_web_directory() -> Path:
    return RESOURCE_ROOT / "canvas_web"


def host_source_path() -> Path:
    return RESOURCE_ROOT / "desktop" / "canvas_webview_host.cs"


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
    sdk_directory: Path | None = None,
) -> tuple[Path | None, list[str]]:
    """Prepare the host in the normal runtime or in a package staging directory."""
    status: list[str] = []
    sdk = webview2_sdk_directory() if sdk_directory is None else sdk_directory
    host = host_executable_path() if sdk_directory is None else sdk / "CanvasWebViewHost.exe"
    loader = sdk / "WebView2Loader.dll"
    core = sdk / "Microsoft.Web.WebView2.Core.dll"
    forms = sdk / "Microsoft.Web.WebView2.WinForms.dll"

    if getattr(sys, "frozen", False):
        missing = [path.name for path in (host, loader, core, forms) if not path.is_file()]
        if missing:
            return None, ["应用文件不完整，请重新解压完整应用文件夹：" + ", ".join(missing)]
        # Release packages ship a matching precompiled host. Do not rebuild it
        # based on archive timestamps or write into a read-only installation.
        return host, [f"WebView2 宿主已就绪: {host}"]

    sdk.mkdir(parents=True, exist_ok=True)

    source = host_source_path()
    if (
        host.is_file()
        and loader.is_file()
        and core.is_file()
        and forms.is_file()
        and source.is_file()
        and host.stat().st_mtime >= source.stat().st_mtime
    ):
        status.append(f"WebView2 宿主已就绪: {host}")
        return host, status

    if not (loader.is_file() and core.is_file() and forms.is_file()):
        if sdk_directory is not None:
            return None, ["打包暂存目录缺少 WebView2 SDK DLL，请先准备本地依赖。"]
        if progress_callback:
            progress_callback("正在准备 WebView2 宿主组件…")
        try:
            request = urllib.request.Request(WEBVIEW2_NUGET["url"], headers=DOWNLOAD_HEADERS)
            with urllib.request.urlopen(request, timeout=180) as response:
                data = response.read(16 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != WEBVIEW2_NUGET["sha256"]:
                raise ValueError("WebView2 SDK 包 SHA-256 校验失败，未安装任何 DLL。")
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

    if not source.is_file():
        status.append(f"缺少宿主源码: {source}")
        return None, status

    csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        status.append("未找到 .NET Framework csc.exe，无法编译即时预览宿主")
        return None, status

    if progress_callback:
        progress_callback("正在编译即时预览宿主…")
    # Concurrent launches must neither overwrite another build's staging file
    # nor stop a running editor to replace its executable.
    with tempfile.TemporaryDirectory(prefix="host-build-", dir=sdk) as scratch:
        staged = Path(scratch) / host.name
        completed = subprocess.run(
            [str(csc), "/nologo", "/optimize", "/target:winexe", "/platform:x64",
             f"/reference:{core.name}", f"/reference:{forms.name}",
             "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
             "/reference:System.Net.Http.dll", "/reference:System.Web.Extensions.dll",
             f"/out:{staged}", str(source)],
            cwd=str(sdk), capture_output=True, text=True, check=False,
        )
        if completed.returncode != 0 or not staged.is_file():
            status.append(f"编译宿主失败: {(completed.stderr or completed.stdout or '').strip()}")
            return None, status
        try:
            os.replace(staged, host)
        except OSError as exc:
            status.append(f"无法更新宿主，请在现有编辑器中保存并关闭窗口后重试: {exc}")
            return None, status
    status.append(f"WebView2 宿主已编译: {host}")
    return host, status


def prepare_webview2_runtime(
    destination: Path | None = None,
    *,
    progress_callback: Callable[[str], None] | None = None,
) -> tuple[Path | None, list[str]]:
    """Prepare the secure SDK host required by the desktop editor."""
    status: list[str] = []
    evergreen = evergreen_webview2_info()
    if evergreen:
        status.append(f"系统 WebView2 Evergreen: {evergreen['version']}")
    host, host_status = ensure_webview2_host(progress_callback=progress_callback)
    status.extend(host_status)
    if host is not None:
        folder = find_evergreen_browser_folder() or find_fixed_runtime(destination)
        return folder, status
    status.append("即时预览宿主不可用")
    return None, status


def repair_webview2(progress_callback: Callable[[str], None] | None = None) -> tuple[bool, list[str]]:
    _folder, status = prepare_webview2_runtime(progress_callback=progress_callback)
    ok = host_executable_path().is_file()
    if ok and not any("宿主" in item for item in status):
        status.append("即时预览宿主可用")
    return ok, status


class WebView2Host:
    """Top-level WebView2 window serving the offline editor (no Tk parent)."""

    def __init__(
        self,
        parent_widget: Any = None,
        *,
        on_message: MessageHandler | None = None,
        on_state: StateHandler | None = None,
        start_page: str = "index.html",
        mode: str = LAUNCH_DESKTOP,
        automation_scenario: Path | None = None,
        automation_result: Path | None = None,
        automation_screenshots: Path | None = None,
        automation_timeout_sec: float = 180.0,
    ) -> None:
        if mode not in _LAUNCH_MODES:
            raise ValueError(f"unsupported launch mode: {mode}")
        self.parent_widget = parent_widget
        self.on_message = on_message
        self.on_state = on_state
        self._start_page = start_page
        self.mode = mode
        self._automation_scenario = Path(automation_scenario).resolve() if automation_scenario else None
        self._automation_result = Path(automation_result).resolve() if automation_result else None
        self._automation_screenshots = Path(automation_screenshots).resolve() if automation_screenshots else None
        self._automation_timeout_sec = max(1.0, float(automation_timeout_sec))
        self._hwnd = 0
        if parent_widget is not None and hasattr(parent_widget, "winfo_id"):
            try:
                self._hwnd = int(parent_widget.winfo_id())
            except Exception:
                self._hwnd = 0
        self._available = False
        self._last_error = ""
        use_ephemeral = (
            mode in {LAUNCH_AUTOMATION, LAUNCH_BROWSER_DEBUG}
            or bool(os.environ.get("AGENT_GUI_EPHEMERAL_WEBVIEW2"))
        )
        self._ephemeral_user_data = use_ephemeral
        if use_ephemeral:
            self._user_data = Path(tempfile.mkdtemp(prefix="ui_webview2_"))
        else:
            profile_dir = PREVIEW_CACHE_DIR / "webview2_profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            self._user_data = profile_dir
        self._browser_folder = find_evergreen_browser_folder() or find_fixed_runtime()
        self._edge_proc: subprocess.Popen[str] | None = None
        self._edge_launched_at = 0.0
        self._edge_hwnd: int | None = None
        self._embedded = False
        preferred_port: int | None = None
        if not use_ephemeral:
            raw_port = os.environ.get("AGENT_GUI_HTTP_PORT", "").strip()
            if raw_port:
                try:
                    parsed_port = int(raw_port)
                    preferred_port = parsed_port if parsed_port > 0 else None
                except ValueError:
                    preferred_port = DEFAULT_PREFERRED_PORT
            else:
                preferred_port = DEFAULT_PREFERRED_PORT
        self._http = CanvasHttpBridge(
            canvas_web_directory(),
            on_message=self._on_http_message,
            preferred_port=preferred_port,
        )
        preview_root = RESOURCE_ROOT / "preview_wasm"
        if preview_root.is_dir():
            self._http.set_extra_root("preview_wasm", preview_root)
        self._base_url = ""
        self._pending_attach_tries = 0
        self._use_sdk_host = mode != LAUNCH_BROWSER_DEBUG
        self._stdio_bridge = self._use_sdk_host and os.environ.get("AGENT_GUI_HTTP_BRIDGE", "").strip() != "1"
        self._stdio_stop = threading.Event()
        self._stdio_in_thread: threading.Thread | None = None
        self._stdio_out_thread: threading.Thread | None = None
        self._watch_timer: threading.Timer | None = None

    @property
    def available(self) -> bool:
        return self._available

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def bridge_transport(self) -> str:
        return "stdio" if self._stdio_bridge else "http"

    @property
    def bridge_telemetry(self) -> dict[str, Any]:
        return self._http.telemetry

    def _emit_state(self, state: str, detail: str = "") -> None:
        self._last_error = detail
        if self.on_state is not None:
            self.on_state(state, detail)

    def _on_http_message(self, message: dict[str, Any]) -> None:
        if message.get("type") == "ready":
            self._http.preview_fetch = self._stdio_bridge and message.get("preview_fetch") is True
        elif message.get("type") == "request_full_sync" and message.get("inline_preview"):
            self._http.preview_fetch = False
        if self.on_message is not None:
            self.on_message(json.dumps(message, ensure_ascii=False))

    def set_project_assets(self, resources: ProjectAssets) -> None:
        self._http.set_project_assets(resources)

    def set_preview_font_root(self, folder: Path) -> None:
        self._http.set_preview_font_root(folder)

    def initialize(self) -> bool:
        self._emit_state("loading", "正在初始化即时预览内核")
        if sys.platform != "win32":
            self._emit_state("unavailable", "即时预览内核仅支持 Windows")
            return False

        host: Path | None = None
        status: list[str] = []
        if self.mode != LAUNCH_BROWSER_DEBUG:
            host, status = ensure_webview2_host(progress_callback=lambda m: self._emit_state("loading", m))
        if self.mode != LAUNCH_BROWSER_DEBUG and host is None:
            self._emit_state(
                "unavailable",
                "安全 WebView2 宿主不可用；请使用“修复 WebView2”后重试：" + "; ".join(status),
            )
            return False
        edge = _find_edge_browser_exe() if self.mode == LAUNCH_BROWSER_DEBUG else None
        if self.mode == LAUNCH_BROWSER_DEBUG and edge is None:
            self._emit_state("unavailable", "浏览器调试不可用：未找到 Microsoft Edge")
            return False

        if self._browser_folder is None:
            self._browser_folder = find_evergreen_browser_folder() or find_fixed_runtime()
        # Throw-away profiles of earlier runs that could not be deleted then.
        threading.Thread(target=sweep_stale_profiles, name="webview2-profile-sweep", daemon=True).start()

        try:
            self._base_url = self._http.start()
        except OSError as exc:
            self._emit_state("unavailable", f"即时预览内核不可用：无法启动本地画布服务（{exc}）")
            return False

        url = self._base_url + self._start_page.lstrip("/")
        if self.mode == LAUNCH_AUTOMATION:
            # Delay WASM startup until the automation scenario has installed
            # its fixture and recorded the DOM-overlay path.  The scenario
            # explicitly starts it later for the real-WASM measurement; this
            # avoids a stale default-project compiler result monopolising the
            # WebView main thread during the initial handshake.
            separator = "&" if "?" in url else "?"
            url += separator + "automation=1&defer_wasm=1"
        if self.mode == LAUNCH_BROWSER_DEBUG:
            # The browser page authenticates HTTP control calls with this
            # per-launch token.  A fragment keeps it out of Referer headers and
            # server logs; bridge.js removes it from the address bar.
            url += "#bridge_token=" + self._http.control_token
        self._edge_launched_at = time.time()
        try:
            if self.mode != LAUNCH_BROWSER_DEBUG:
                assert host is not None
                self._use_sdk_host = True
                command = [
                    str(host),
                    f"--url={url}",
                    f"--user-data={self._user_data}",
                    f"--bridge-token={self._http.control_token}",
                ]
                if self._hwnd:
                    command.append(f"--parent={self._hwnd}")
                if self._browser_folder is not None:
                    command.append(f"--browser-folder={self._browser_folder}")
                if self.mode == LAUNCH_AUTOMATION:
                    if self._automation_scenario is None or self._automation_result is None:
                        self._emit_state("unavailable", "自动化模式需要场景文件和结果文件")
                        self._http.stop()
                        return False
                    command.extend([
                        f"--automation-scenario={self._automation_scenario}",
                        f"--automation-result={self._automation_result}",
                        f"--automation-timeout-ms={int(self._automation_timeout_sec * 1000)}",
                    ])
                    if self._automation_screenshots is not None:
                        command.append(f"--automation-screenshots={self._automation_screenshots}")
                if self._stdio_bridge:
                    command.append("--stdio-bridge")
                    self._stdio_stop.clear()
                    self._edge_proc = subprocess.Popen(
                        command,
                        cwd=str(host.parent),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        bufsize=0,
                    )
                    self._start_stdio_threads()
                else:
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
        self._schedule(0.25, self._attach_edge_window)
        return True

    def _schedule(self, delay: float, fn) -> None:  # noqa: ANN001
        if self._watch_timer is not None:
            self._watch_timer.cancel()
        self._watch_timer = threading.Timer(delay, fn)
        self._watch_timer.daemon = True
        self._watch_timer.start()

    def _attach_edge_window(self) -> None:
        self._pending_attach_tries += 1
        if self._edge_proc is not None and self._edge_proc.poll() is None:
            self._available = True
            self._embedded = bool(self._hwnd)
            self._emit_state("ready", "")
            return
        if self._pending_attach_tries < 20:
            self._schedule(0.15, self._attach_edge_window)
            return
        self._emit_state("unavailable", "即时预览内核不可用：WebView2 宿主进程已退出")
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
        return None

    def post_json(self, message: dict) -> None:
        self._http.post_json(message)

    def page_response(self):
        return self._http.page_response()

    def resize(self) -> None:
        self._resize_child()

    def wait(self) -> int:
        if self._edge_proc is None:
            return 1
        return int(self._edge_proc.wait())

    def _start_stdio_threads(self) -> None:
        proc = self._edge_proc
        if proc is None or proc.stdin is None or proc.stdout is None:
            return
        self._stdio_out_thread = threading.Thread(
            target=self._stdio_outbound_loop,
            args=(proc,),
            name="webview2-stdio-out",
            daemon=True,
        )
        inbound: queue.Queue = queue.Queue()
        self._stdio_inbound = inbound
        self._stdio_in_thread = threading.Thread(
            target=self._stdio_inbound_loop,
            args=(proc, inbound),
            name="webview2-stdio-in",
            daemon=True,
        )
        self._stdio_dispatch_thread = threading.Thread(
            target=self._inbound_dispatch_loop,
            args=(inbound,),
            name="webview2-host-dispatch",
            daemon=True,
        )
        self._stdio_out_thread.start()
        self._stdio_dispatch_thread.start()
        self._stdio_in_thread.start()

    def _stdio_outbound_loop(self, proc: subprocess.Popen[Any]) -> None:
        stdin = proc.stdin
        if stdin is None:
            return
        try:
            while not self._stdio_stop.is_set() and proc.poll() is None:
                envelope = self._http.drain_outbound_envelope(timeout=0.5)
                if not envelope:
                    continue
                if self._stdio_stop.is_set() or proc.poll() is not None:
                    break
                stdin.write(envelope + b"\n")
                stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def _stdio_inbound_loop(self, proc: subprocess.Popen[Any], inbound: queue.Queue | None = None) -> None:
        """Read host input and queue it; never run a command on this thread.

        Commands run under the editor's command lock and can take seconds. If
        this thread ran them, the pipe from the host would fill up and the
        host's UI thread would block on its next write, freezing the window.
        """
        inbound = inbound if inbound is not None else self._inbound_queue()
        stdout = proc.stdout
        reader = stdout
        try:
            if stdout is None:
                return
            # Raw FileIO.readline() releases the GIL for every byte, repeatedly
            # yielding to preview compilation. Buffer only in this thread so
            # destroy() can close the original pipe without taking a read lock.
            if isinstance(stdout, io.RawIOBase):
                reader = io.BufferedReader(stdout)
            while not self._stdio_stop.is_set():
                raw = reader.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    message = json.loads(text)
                except json.JSONDecodeError:
                    _LOG.warning("Dropped an unparsable host message (%d bytes)", len(raw))
                    continue
                if isinstance(message, dict):
                    inbound.put((message, len(raw)))
        except (OSError, ValueError):
            pass
        finally:
            inbound.put(None)  # host input ended: let the dispatcher finish
            if reader is not stdout:
                reader.close()

    def _inbound_queue(self) -> queue.Queue:
        inbound = getattr(self, "_stdio_inbound", None)
        if inbound is None:
            inbound = self._stdio_inbound = queue.Queue()
        return inbound

    def _inbound_dispatch_loop(self, inbound: queue.Queue | None = None) -> None:
        """Run host messages one at a time, in arrival order."""
        inbound = inbound if inbound is not None else self._inbound_queue()
        while True:
            item = inbound.get()
            if item is None:
                return
            message, size = item
            # This is the only consumer of host input. A failing message must
            # not end it: the window would stay up while every later click and
            # command is silently lost.
            try:
                self._http.record_inbound_message(message, size)
                self._on_http_message(message)
            except Exception:  # noqa: BLE001
                _LOG.exception("Host message handler failed: type=%s name=%s",
                               message.get("type"), message.get("name"))
                self._report_inbound_failure(message)

    def _report_inbound_failure(self, message: dict[str, Any]) -> None:
        """Answer a failed command so its caller is not left waiting for a reply."""
        if message.get("type") != "command":
            return
        payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
        request_id = payload.get("request_id")
        if request_id is None:
            return
        try:
            self.post_json({"type": "command_result", "result": {
                "ok": False, "command": str(message.get("name") or ""), "request_id": request_id,
                "severity": "error", "error": "编辑器内核处理该操作时出错，详情见运行日志",
            }})
        except Exception:  # noqa: BLE001
            _LOG.exception("Could not report the failed host message")

    def destroy(self) -> None:
        self._available = False
        self._stdio_stop.set()
        if self._watch_timer is not None:
            self._watch_timer.cancel()
            self._watch_timer = None
        if self._edge_hwnd:
            try:
                user32.ShowWindow(self._edge_hwnd, 0)
                user32.SetParent(self._edge_hwnd, 0)
            except Exception:
                pass
            self._edge_hwnd = None
        proc = self._edge_proc
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            self._edge_proc = None
            if self._use_sdk_host and self._ephemeral_user_data:
                # Persistent profiles share a browser across editor windows.
                # Its original parent PID does not imply exclusive ownership.
                # Only our private temporary profile may need forced cleanup.
                try:
                    stopped = stop_browser_tree(proc.pid, since=self._edge_launched_at)
                    if stopped:
                        _LOG.warning("Stopped %d WebView2 browser process(es) left by the host", len(stopped))
                except OSError:
                    _LOG.exception("Could not stop the WebView2 browser processes")
        self._http.stop()
        if getattr(self, "_ephemeral_user_data", True):
            if not remove_profile(self._user_data):
                _LOG.warning("WebView2 profile is still in use and will be removed later: %s", self._user_data)
