"""Real Windows editor regression for a shared WebView2 profile and rejected edits."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
DLLS = ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll")


@unittest.skipUnless(sys.platform == "win32", "Requires Windows WebView2")
class SharedWebViewTests(unittest.TestCase):
    def test_second_editor_can_recover_from_a_rejected_edit_after_first_closes(self):
        from desktop import webview2_embed as web

        if not all((web.webview2_sdk_directory() / name).is_file() for name in DLLS):
            self.skipTest("Local WebView2 SDK is unavailable")
        if not (web.find_evergreen_browser_folder() or web.find_fixed_runtime()):
            self.skipTest("WebView2 Runtime is unavailable")
        # Import the editor in a separate process. Even its import-time settings,
        # logs, recovery sessions and caches must point inside this test directory.
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, AGENT_GUI_DATA_DIR=tmp, AGENT_GUI_HTTP_PORT="0", PYTHONUTF8="1")
            for key in ("AGENT_GUI_EPHEMERAL_WEBVIEW2", "AGENT_GUI_HTTP_BRIDGE", "AGENT_GUI_AUTOMATION",
                        "WEBVIEW2_USER_DATA_FOLDER"):
                env.pop(key, None)
            proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe"], cwd=ROOT,
                                  env=env, capture_output=True, encoding="utf-8", timeout=100)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


def _hidden_parent(handles):
    """Both embedded WinForms windows need a live HWND with a message pump."""
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.argtypes = [
        w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
    ]
    user.CreateWindowExW.restype = w.HWND
    hwnd = user.CreateWindowExW(0, "STATIC", "WebView2 QA", 0x80000000, 0, 0, 1024, 720, None, None, None, None)
    handles.put(hwnd)
    msg = w.MSG()
    while hwnd and user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user.TranslateMessage(ctypes.byref(msg))
        user.DispatchMessageW(ctypes.byref(msg))


def _probe():
    sys.path.insert(0, str(ROOT))
    from application.editor_service import EditorService
    from desktop import webview2_embed as web
    from desktop.webview2_cleanup import profile_in_use
    from infrastructure.paths import DATA_ROOT, ensure_user_data

    root = Path(os.environ["AGENT_GUI_DATA_DIR"]).resolve()
    if root != DATA_ROOT or any(root.iterdir()):
        raise RuntimeError("Expected a fresh, isolated application directory")
    ensure_user_data()
    sdk = root / "host"
    sdk.mkdir()
    for name in DLLS:
        shutil.copyfile(web.webview2_sdk_directory() / name, sdk / name)
    binary, details = web.ensure_webview2_host(sdk_directory=sdk)
    if not binary:
        raise RuntimeError(details)

    ui = root / "canvas_web"
    shutil.copytree(web.canvas_web_directory(), ui)
    page = ui / "index.html"
    page.write_text(page.read_text("utf-8").replace("</body>", '<script src="probe.js"></script></body>'), "utf-8")
    shutil.copyfile(ROOT / "tests/js/webview2_rejected_property.js", ui / "probe.js")
    project = {
        "project": "reject", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [{"id": "level", "type": "slider", "x": 4, "y": 8,
                   "width": 200, "height": 24, "min_value": 0, "max_value": 100, "value": 10}]},
                  {"name": "second", "widgets": []}],
    }
    path = root / "fixture.json"
    path.write_text(json.dumps(project), "utf-8")
    handles = queue.Queue()
    threading.Thread(target=_hidden_parent, args=(handles,), daemon=True).start()
    hwnd = handles.get(timeout=5)
    if not hwnd:
        raise RuntimeError("Cannot create hidden test window")
    owner = mock.Mock()
    owner.winfo_id.return_value = hwnd

    editors = []

    def launch():
        service = EditorService()
        inbox = queue.Queue()

        def dispatch(raw):
            message = json.loads(raw)
            if message.get("type") in {"probe_ready", "probe_done"}:
                inbox.put(message)
            else:
                service.handle_host_message(message)

        host = web.WebView2Host(owner, on_message=dispatch, on_state=service.handle_host_state,
                                start_page="index.html?defer_wasm=1")
        editors.append((service, host))
        service.configure_launch_mode(web.LAUNCH_DESKTOP)
        service._workspace_layout["show_welcome"] = False
        service._load_text(path.read_text("utf-8"), path=path)
        service.attach_host(host)
        if not host.initialize():
            raise RuntimeError(host.last_error)
        ready = inbox.get(timeout=20)
        if ready["type"] != "probe_ready":
            raise AssertionError(ready)
        return host, inbox

    def close(index):
        service, host = editors.pop(index)
        try:
            service.shutdown_lifecycle()
        finally:
            host.destroy()

    with mock.patch.object(web, "canvas_web_directory", return_value=ui), \
            mock.patch.object(web, "sweep_stale_profiles", return_value=0), \
            mock.patch.object(web, "ensure_webview2_host", return_value=(binary, [])):
        try:
            first, _ = launch()
            second, inbox = launch()
            if first._user_data != second._user_data or not first._user_data.is_relative_to(root):
                raise AssertionError("Editors did not share the private test profile")
            close(0)
            time.sleep(2.5)  # Beyond the old 2-second forced browser cleanup.
            second.post_json({"type": "probe_run"})
            result = inbox.get(timeout=40)
            if not result.get("ok"):
                raise AssertionError(result)
            level = json.loads(path.read_text("utf-8"))["pages"][0]["widgets"][0]
            if (level["value"], level["min_value"]) != (10, 0):
                raise AssertionError(level)
        finally:
            while editors:
                close(-1)
            for _ in range(40):
                if not profile_in_use(web.PREVIEW_CACHE_DIR / "webview2_profile"):
                    break
                time.sleep(0.25)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        _probe()
    else:
        unittest.main()
