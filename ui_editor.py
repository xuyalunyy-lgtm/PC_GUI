#!/usr/bin/env python3
"""Launch the WebView2 editor window with a Python sidecar."""
from __future__ import annotations

import json
import logging
import argparse
import sys
from pathlib import Path

from infrastructure.paths import ensure_user_data
from application.editor_service import EditorService
from desktop.webview2_embed import (
    LAUNCH_AUTOMATION,
    LAUNCH_BROWSER_DEBUG,
    LAUNCH_DESKTOP,
    WebView2Host,
    repair_webview2,
)


def run_editor(
    service: EditorService | None = None,
    *,
    mode: str = LAUNCH_DESKTOP,
    automation_scenario: Path | None = None,
    automation_result: Path | None = None,
    automation_screenshots: Path | None = None,
    automation_timeout_sec: float = 180.0,
) -> int:
    ensure_user_data()
    service = service or EditorService()
    host = WebView2Host(
        mode=mode,
        automation_scenario=automation_scenario,
        automation_result=automation_result,
        automation_screenshots=automation_screenshots,
        automation_timeout_sec=automation_timeout_sec,
    )

    def on_state(state: str, detail: str) -> None:
        service.handle_host_state(state, detail)

    def on_message(raw: str) -> None:
        try:
            message = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            return
        if not isinstance(message, dict):
            return
        if message.get("type") == "command" and message.get("name") == "repair_webview2":
            ok, status = repair_webview2()
            service.log("修复 WebView2: " + "; ".join(status))
            if ok:
                service.publish_ui_state()
            return
        service.handle_host_message(message)

    host.on_message = on_message
    host.on_state = on_state
    # Preview compilation and diagnostics are CPU-bound Python workers. Give
    # the input and response threads a chance to run within a display frame.
    previous_interval = sys.getswitchinterval()
    interval = min(previous_interval, 0.001)
    try:
        sys.setswitchinterval(interval)
        service.configure_launch_mode(mode)
        service.attach_host(host)
        if not host.initialize():
            logging.getLogger("ui_productivity_gui").error(host.last_error or "WebView2 unavailable")
            print(host.last_error or "即时预览内核不可用", file=sys.stderr)
            return 1
        return host.wait()
    finally:
        sys.setswitchinterval(previous_interval)
        service.shutdown_lifecycle()
        host.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动 LVGL GUI WebView2 编辑器")
    parser.add_argument(
        "--browser-debug",
        action="store_true",
        help="显式启动 HTTP 浏览器调试模式；仅支持导入和下载 JSON。",
    )
    parser.add_argument("--automation-scenario", type=Path, help="WebView2 自动化场景 JSON")
    parser.add_argument("--automation-result", type=Path, help="WebView2 自动化结果 JSON")
    parser.add_argument("--automation-screenshots", type=Path, help="自动化截图输出目录")
    parser.add_argument("--automation-timeout", type=float, default=180.0, help="自动化超时秒数")
    args = parser.parse_args(argv)
    automation = args.automation_scenario is not None or args.automation_result is not None
    if automation and (args.automation_scenario is None or args.automation_result is None):
        parser.error("--automation-scenario 与 --automation-result 必须同时指定")
    if automation and args.browser_debug:
        parser.error("自动化模式不能与 --browser-debug 同时使用")
    return run_editor(
        mode=LAUNCH_AUTOMATION if automation else (LAUNCH_BROWSER_DEBUG if args.browser_debug else LAUNCH_DESKTOP),
        automation_scenario=args.automation_scenario,
        automation_result=args.automation_result,
        automation_screenshots=args.automation_screenshots,
        automation_timeout_sec=args.automation_timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
