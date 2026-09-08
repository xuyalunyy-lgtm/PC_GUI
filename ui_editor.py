#!/usr/bin/env python3
"""Launch the WebView2 editor window with a Python sidecar."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from canvas_bridge import CanvasState
from editor_core import IMAGE_DIR
from editor_service import EditorService
from webview2_embed import WebView2Host, repair_webview2


def run_editor(service: EditorService | None = None) -> int:
    service = service or EditorService()
    host = WebView2Host(asset_root=IMAGE_DIR)

    def on_state(state: str, detail: str) -> None:
        mapped = {
            "ready": CanvasState.READY,
            "loading": CanvasState.LOADING,
            "unavailable": CanvasState.UNAVAILABLE,
        }.get(state, CanvasState.LOADING)
        service._canvas_bridge.set_state(mapped, detail)
        service._on_canvas_state(mapped, detail)
        host.post_json(service.format_ui_message(service.ui_state(), force_full=True))

    def on_message(raw: str) -> None:
        try:
            message = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            return
        kind = str(message.get("type") or "")
        if kind == "command":
            name = str(message.get("name") or "")
            if name == "repair_webview2":
                ok, status = repair_webview2()
                service._log("修复 WebView2: " + "; ".join(status))
                if ok:
                    host.post_json(service.ui_state())
                return
            result = service.handle_command(message)
            if name == "request_code":
                host.post_json({"type": "command_result", "result": result.get("result") or {}})
                return
            state = result.get("state") or service.ui_state()
            cmd_result = result.get("result") or {}
            if isinstance(cmd_result, dict) and cmd_result.get("request_id") is not None:
                host.post_json({"type": "command_result", "result": cmd_result})
            host.post_json(service.format_ui_message(state))
            # 关闭允许：通知宿主退出。
            if cmd_result.get("allow") and name in {"request_close", "confirm_close"}:
                host.post_json({
                    "type": "host_control",
                    "name": "allow_close",
                    "request_id": cmd_result.get("request_id"),
                })
            return
        if kind == "request_ui_sync":
            host.post_json(service.format_ui_message(service.ui_state(), force_full=True))
            return
        service._canvas_bridge.handle_web_message(message)
        if kind == "ready":
            host.post_json(service.format_ui_message(service.ui_state(), force_full=True))

    host.on_message = on_message
    host.on_state = on_state
    service._canvas_host = host
    # 必须走 _on_bridge_outbound：给 load/patch 挂上 PreviewProgram，并在生成字库后 mount /assets/preview_fonts。
    service._canvas_bridge.on_outbound = service._on_bridge_outbound
    service.bind_ui(host.post_json)

    if not host.initialize():
        logging.getLogger("ui_productivity_gui").error(host.last_error or "WebView2 unavailable")
        print(host.last_error or "即时预览内核不可用", file=sys.stderr)
        return 1
    try:
        return host.wait()
    finally:
        service.shutdown_lifecycle()
        host.destroy()


def main() -> int:
    return run_editor()


if __name__ == "__main__":
    raise SystemExit(main())
