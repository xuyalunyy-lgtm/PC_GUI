#!/usr/bin/env python3
"""Tk-free editor session: document, undo, canvas intents, run mode, generate."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from canvas_bridge import CanvasBridge, CanvasState
from canvas_scene import build_scene
from dummy_ui import (
    DummyBool,
    DummyCanvas,
    DummyEntry,
    DummyList,
    DummyNotebook,
    DummyStatus,
    DummyText,
    DummyVar,
)
from editor_core import (
    CONTROL_GALLERY_EXAMPLE,
    EXAMPLE,
    IMAGE_DIR,
    LANGUAGE_PAIRS,
    LOG_PATH,
    LVGL_ASSET_DIR,
    PAGE_PARENT_LABEL,
    PreviewSession,
    ProjectDocument,
    ROOT,
    SETTINGS_PATH,
    WIDGET_TYPE_GROUPS,
    WIDGET_TYPE_LABELS,
    aligned_widget_xy,
    analyze_project_issues,
    configure_runtime_log,
    empty_project,
    english_asset_name,
    ensure_demo_gif,
    ensure_placeholder_image,
    image_has_visible_pixels,
    import_image_bytes,
    localized_text,
    pick_directory,
)
from lvgl_simulator import lvgl_structure_key
from run_pipeline import RunController, RunStage
from ui_productivity import (
    CONTAINER_TYPES,
    descendant_ids,
    generate,
    is_project_spec,
    link_keyboard_and_textarea,
    lvgl_code,
    normalize_project,
    ordered_widgets,
    ensure_page_keyboard_links,
    textarea_for_keyboard,
    validate_spec,
    verify_source,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
    ImageDraw = None
    ImageTk = None


Outbound = Callable[[dict[str, Any]], None]


class EditorService:
    """In-memory editor used by the WebView sidecar and unit tests."""

    def __init__(self) -> None:
        self.logger = configure_runtime_log()
        self._document = ProjectDocument(empty_project())
        self._preview_session = PreviewSession()
        self._canvas_bridge = CanvasBridge()
        self._canvas_bridge.on_intent = self._on_canvas_intent
        self._canvas_bridge.on_outbound = self._on_bridge_outbound
        self._canvas_host = None
        self._on_ui: Outbound | None = None
        self._run_controller = RunController(Path(__file__).resolve().parent / "runtime" / "preview")
        self._simulator_process = None
        self._validation_armed = False
        self._simulator_structure_key = ""
        self._history: list[tuple] = []
        self._redo_history: list[tuple] = []
        self._history_suspended = False
        self._clipboard_widgets: list[dict] = []
        self._editor_state: dict[str, dict] = {}
        self._place_tool: dict | None = None
        self._place_hover = None
        self._inline_edit = None
        self._drag_state = None
        self._json_sync_guard = False
        self._dirty = False
        self._preview_job = None
        self._preview_compile_lock = threading.Lock()
        self._preview_compile_state_lock = threading.Lock()
        self._preview_compile_pending: tuple[dict[str, Any], int, str | None] | None = None
        self._preview_compile_timer: threading.Timer | None = None
        self._preview_compile_thread: threading.Thread | None = None
        self._auto_rebuild_job = None
        self._last_runtime_click = 0.0
        self._last_runtime_click_id = None
        self._nudge_stamp = None
        self._runtime_history: list[str] = []
        self._run_focus_id: str | None = None
        self._gif_items: dict = {}
        self._gif_jobs: dict = {}
        self._image_refs: dict = {}
        self._lvgl_pane_origin = None
        self._canvas_transform = (1.0, 0.0, 0.0)
        self._canvas_screen_px = (320.0, 240.0)
        self._layout_screen_size = (320.0, 240.0)
        self._canvas_scale_mode = "fit"
        self._preview_display_mode = "instant"
        self._layout_assist = True
        self._force_tk_preview = False
        self._subwindow_mode = "canvas"
        self._workspace_layout = {
            "left_width": 280,
            "right_width": 300,
            "left_collapsed": False,
            "right_collapsed": False,
            "zoom": 100,
            "zoom_mode": "fit",
        }
        self._load_workspace_settings()
        self.last_generated_dir: Path | None = None
        self.selected_ids: list[str] = []
        self.selected_widget: str | None = None
        self.selected_image_widget: str | None = None
        # 组件定义编辑作用域：进入后 _active_widgets 指向组件内部，与页面实例隔离。
        self._edit_scope: dict[str, Any] | None = None
        self.current_page: str | None = "main"
        self.run_mode = False
        self.language_var = DummyVar("中文")
        self.mode_var = DummyVar("设计模式")
        self.framework_var = DummyVar("lvgl")
        self.target_version_var = DummyVar("LVGL 9")
        self.grid_enabled = DummyBool(True)
        self.grid_size_var = DummyVar("8")
        self.screen_width = DummyEntry("320")
        self.screen_height = DummyEntry("240")
        self.event_action_var = DummyVar("无")
        self.event_page_var = DummyVar("")
        self.parent_var = DummyVar(PAGE_PARENT_LABEL)
        self.scrollable_var = DummyVar("关闭")
        self.image_align_var = DummyVar("包含")
        self.align_mode_var = DummyVar("左对齐")
        self.align_target_var = DummyVar("屏幕")
        self.align_offset_x = DummyEntry("0")
        self.align_offset_y = DummyEntry("0")
        self.gif_quality_var = DummyVar("平衡（320px）")
        self.auto_rebuild_var = DummyBool(False)
        self.property_vars = {key: DummyEntry("") for key in ("x", "y", "width", "height", "text", "asset", "component")}
        self.style_vars = {key: DummyEntry("") for key in (
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all", "font_size",
            "indicator_color", "knob_color",
        )}
        self.slider_vars = {key: DummyEntry("") for key in ("min_value", "max_value", "value")}
        self.property_entries = {key: DummyEntry("") for key in ("asset", "id", "type")}
        self.property_entries["asset"].winfo_class = lambda: "TCombobox"  # type: ignore[method-assign]
        self.canvas = DummyCanvas()
        self.editor = DummyText(json.dumps(empty_project(), ensure_ascii=False, indent=2) + "\n")
        self.log_view = DummyText()
        self.generation_view = DummyText()
        self.resources_view = DummyText()
        self.preview = DummyCanvas()
        self.status = DummyStatus()
        self.preview_state_label = DummyStatus()
        self.preview_state_label.configure(text="即时预览就绪")
        self.widget_list = DummyList()
        self.page_list = DummyList()
        self.left_notebook = DummyNotebook()
        self.advanced_tabs = DummyNotebook()
        self.code_tab = "code"
        self.widget_tab = "widget"
        self.inspector_hint = DummyEntry()
        self.widget_list_hint = DummyStatus()
        self.widget_list_hint.configure(text="从顶栏点类型，再点画布放置")
        self.chrome_summary = DummyStatus()
        self.chrome_summary.configure(text="320 × 240")
        self.mode_combo = DummyEntry()
        self.mode_combo.configure(values=("设计模式", "运行模式"))
        self.language_combo = DummyEntry()
        self.parent_combo = DummyEntry()
        self.event_action_combo = DummyEntry()
        self.event_page_combo = DummyEntry()
        self.navigation_canvas = DummyCanvas()
        self._log("应用启动")
        gallery = CONTROL_GALLERY_EXAMPLE if CONTROL_GALLERY_EXAMPLE.is_file() else EXAMPLE
        if gallery.is_file():
            self._load_text(gallery.read_text(encoding="utf-8"))
        else:
            self._write_spec_to_editor(empty_project())
            self._set_dirty(False)
        self.mode_var.trace_add("write", lambda *_args: self._mode_changed())

    def bind_ui(self, on_ui: Outbound) -> None:
        self._on_ui = on_ui

    def _emit_ui(self, *, include_scene: bool = True, include_analysis: bool = True) -> None:
        if self._on_ui is None:
            return
        self._on_ui(self.ui_state(include_scene=include_scene, include_analysis=include_analysis))

    def _compute_ui_analysis(self, spec: dict[str, Any], key: int) -> dict[str, Any]:
        issues = []
        try:
            issues = [{"level": level, "message": message} for level, message in analyze_project_issues(spec, IMAGE_DIR)]
        except Exception:  # noqa: BLE001
            pass
        try:
            _header, code = lvgl_code(spec)
        except Exception as exc:  # noqa: BLE001
            code = str(exc)
        project = normalize_project(copy.deepcopy(spec)) if spec else {"pages": []}
        return {"key": key, "issues": issues, "code": code, "project": project}

    def _schedule_ui_analysis(self, spec: dict[str, Any], key: int) -> None:
        previous = getattr(self, "_ui_analysis_timer", None)
        if previous is not None:
            previous.cancel()
        snapshot = copy.deepcopy(spec)

        def finish() -> None:
            result = self._compute_ui_analysis(snapshot, key)
            if int(getattr(self._document, "revision", -1)) != key:
                return
            self._ui_analysis_cache = result
            if self._on_ui is not None:
                self._on_ui(self.ui_state(include_scene=False, include_analysis=True))

        timer = threading.Timer(0.15, finish)
        timer.daemon = True
        self._ui_analysis_timer = timer
        timer.start()

    def ui_state(self, *, include_scene: bool = True, include_analysis: bool = True) -> dict[str, Any]:
        spec = copy.deepcopy(self._document.spec)
        scene = None
        if include_scene:
            try:
                # UI 状态先返回轻量 Overlay；真实 LVGL 程序在后台完成后按 revision 投递。
                scene = self.build_preview_scene(spec, include_program=False)
                self._schedule_preview_compile(spec, int(self._document.revision))
            except Exception:  # noqa: BLE001
                scene = None
        analysis_key = int(getattr(self._document, "revision", 0) or 0)
        cached = getattr(self, "_ui_analysis_cache", None)
        if not isinstance(cached, dict) or cached.get("key") != analysis_key:
            if include_analysis or not isinstance(cached, dict):
                cached = self._compute_ui_analysis(spec, analysis_key)
                self._ui_analysis_cache = cached
            else:
                self._schedule_ui_analysis(spec, analysis_key)
        issues = list(cached.get("issues") or [])
        code = str(cached.get("code") or "")
        project = cached.get("project") or {"pages": []}
        pages = []
        for page in project.get("pages") or []:
            pages.append({"name": page.get("name"), "initial": page.get("name") == project.get("initial_page")})
        widgets = []
        for widget in self._active_widgets(spec):
            widgets.append({"id": widget.get("id"), "type": widget.get("type"), "parent": widget_parent_id(widget)})
        selected = self._selected_widget_dict(spec)
        property_sources: dict[str, str] = {}
        mixed_fields: list[str] = []
        selection_summary = ""
        if len(self.selected_ids) > 1:
            selection_summary = f"已选 {len(self.selected_ids)} 个控件"
            mixed_fields = self._mixed_property_fields(spec)
        if selected:
            selected = copy.deepcopy(selected)
            style = selected.get("style") if isinstance(selected.get("style"), dict) else {}
            for key, value in style.items():
                selected.setdefault(key, value)
            events = selected.get("events") if isinstance(selected.get("events"), dict) else {}
            trigger = next(iter(events), "")
            event = events.get(trigger) if trigger else {}
            if not isinstance(event, dict):
                event = {}
            selected["event_trigger"] = trigger
            selected["event_action"] = str(event.get("action") or "")
            selected["event_page"] = str(event.get("page") or "")
            selected["event_target"] = str(event.get("target") or "")
            property_sources = self._property_sources_for(selected)
            if selected.get("type") == "component":
                selected["component_props"] = copy.deepcopy(selected.get("props") or {})
        return {
            "type": "ui_state",
            "revision": self._document.revision,
            "spec": spec,
            "dsl": json.dumps(spec, ensure_ascii=False, indent=2),
            "scene": scene,
            "pages": pages,
            "widgets": widgets,
            "current_page": self.current_page,
            "selected_ids": list(self.selected_ids),
            "selected_widget": selected,
            "selection_summary": selection_summary,
            "mixed_fields": mixed_fields,
            "property_sources": property_sources,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
            "run_mode": self.run_mode,
            "layout_assist": self._layout_assist,
            "grid_enabled": self.grid_enabled.get(),
            "grid_size": int(self.grid_size_var.get() or 8),
            "screen": spec.get("screen") or {"width": 320, "height": 240},
            "language": self.language_var.get(),
            "status": self.status.cget("text"),
            "badge": self.preview_state_label.cget("text"),
            "kernel": self._canvas_bridge.state.value,
            "kernel_error": self._canvas_bridge.last_error,
            "log": self.log_view.get(),
            "code": code,
            "issues": issues,
            "generated": self.generation_view.get(),
            "place_tool": self._place_tool,
            "widget_types": list(WIDGET_TYPE_LABELS.keys()),
            "widget_type_groups": [
                {
                    "title": title,
                    "types": [{"id": item, "label": WIDGET_TYPE_LABELS.get(item, item)} for item in types],
                }
                for title, types in WIDGET_TYPE_GROUPS
            ],
            "parent_options": self._parent_options(spec),
            "simulator_running": self._simulator_running(),
            "simulator_stage": getattr(self._run_controller.stage, "value", str(self._run_controller.stage)),
            "options": self._canvas_options_payload(),
            "workspace_layout": dict(self._workspace_layout),
            "dirty": self._dirty,
        }

    def build_preview_scene(self, spec: dict | None = None, *, include_program: bool = True) -> dict[str, Any]:
        spec = spec or self._document.spec

        def asset_url_for(name: str) -> str:
            return "/assets/project/" + str(name).lstrip("/")

        scene = build_scene(
            spec,
            page_name=self.current_page,
            selected_ids=list(self.selected_ids),
            layout_assist=self._layout_assist or self._preview_display_mode == "compare",
            grid_enabled=bool(self.grid_enabled.get()),
            grid_size=self._grid_size(),
            asset_url_for=asset_url_for,
            run_mode=bool(self.run_mode),
            focus_id=self._run_focus_id,
            edit_scope=self._edit_scope,
        )
        if not include_program:
            return scene
        # Web 端不再自行猜测 LVGL 行为；预览命令和交付 C 共用 v3 Typed IR。
        try:
            from codegen.v3.lower import lower_project
            from codegen.v3.preview_program import emit_preview_program
            from lvgl_simulator import (
                find_embedded_runtime,
                generate_preview_font_bins,
                project_font_sizes,
                project_text,
            )

            preview_spec = copy.deepcopy(spec)
            preview_spec["framework"] = "lvgl"
            preview_spec["lvgl_version"] = "9"
            # 仅文档内容 / 当前页变化时重建 PreviewProgram；选中、网格、辅助线不 bump generation，
            # 避免切页后点选触发整帧重同步（图片/GIF 失败会误报「同步失败 · 保留上一帧」）。
            pages = preview_spec.get("pages") or []
            active_page = next(
                (page for page in pages if isinstance(page, dict) and page.get("name") == self.current_page),
                pages[0] if pages else {},
            )
            # 页面级内容指纹：修改其他页面时不让当前预览做无意义 lowering / apply。
            preview_payload = {
                "screen": preview_spec.get("screen"),
                "page": active_page,
                "components": preview_spec.get("components") or [],
                "translations": preview_spec.get("translations") or preview_spec.get("i18n") or {},
            }
            preview_key = hashlib.sha256(
                json.dumps(preview_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            cached_key = getattr(self, "_preview_program_key", None)
            cached_program = getattr(self, "_last_preview_program", None)
            if cached_key == preview_key and isinstance(cached_program, dict):
                scene["preview_program"] = cached_program
                cached_fonts = getattr(self, "_last_preview_fonts", None)
                if cached_fonts:
                    scene["preview_fonts"] = cached_fonts
                # 缓存命中也要重新 mount：否则首次 host 未就绪 / 重启 HTTP 后字库 404 → 缺字方框。
                self._ensure_preview_font_mount()
                cached_delta = getattr(self, "_last_preview_delta", None)
                if isinstance(cached_delta, dict):
                    scene["preview_delta"] = cached_delta
            else:
                self._wasm_preview_generation = int(getattr(self, "_wasm_preview_generation", 0)) + 1
                font_material = {
                    "text": project_text(preview_spec),
                    "sizes": project_font_sizes(preview_spec),
                    "bpp": 4,
                }
                font_key = hashlib.sha256(
                    json.dumps(font_material, ensure_ascii=False, sort_keys=True).encode("utf-8")
                ).hexdigest()
                font_assets: list[dict] = []
                if getattr(self, "_preview_font_key", None) == font_key:
                    font_assets = list(getattr(self, "_preview_font_assets", []) or [])
                    self._ensure_preview_font_mount()
                else:
                    try:
                        cache_root = Path(__file__).resolve().parent / ".ui_preview_cache"
                        font_assets = generate_preview_font_bins(
                            preview_spec,
                            cache_root,
                            find_embedded_runtime() or {},
                        )
                        font_dir = cache_root / "dependencies" / "fonts"
                        self._last_preview_font_dir = font_dir if font_assets else None
                        self._preview_font_key = font_key
                        self._preview_font_assets = list(font_assets)
                        self._ensure_preview_font_mount()
                    except Exception as font_exc:  # 字库失败时仍可用紧凑 CJK 降级预览。
                        scene["preview_font_error"] = str(font_exc)
                        self._last_preview_font_dir = None
                # Typed IR 按页面内容缓存；组件/翻译未变时复用整棵 ProjectIR。
                ir_payload = {
                    "screen": preview_spec.get("screen"),
                    "pages": preview_spec.get("pages") or [],
                    "components": preview_spec.get("components") or [],
                    "translations": preview_spec.get("translations") or preview_spec.get("i18n") or {},
                }
                ir_key = hashlib.sha256(
                    json.dumps(ir_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()
                if getattr(self, "_typed_ir_key", None) == ir_key and getattr(self, "_typed_ir", None) is not None:
                    project_ir = self._typed_ir
                else:
                    project_ir = lower_project(preview_spec)
                    self._typed_ir = project_ir
                    self._typed_ir_key = ir_key
                previous_program = cached_program if isinstance(cached_program, dict) else None
                program = emit_preview_program(
                    project_ir,
                    generation=self._wasm_preview_generation,
                    page_name=self.current_page,
                    fonts=[
                        {
                            "size": item["size"],
                            "asset": item["asset"],
                            "family": item.get("family", "cjk"),
                            "digest": item.get("digest") or "",
                            "bpp": item.get("bpp", 4),
                        }
                        for item in font_assets
                    ],
                )
                scene["preview_program"] = program.to_dict()
                try:
                    from codegen.v3.preview_delta import build_preview_delta

                    scene["preview_delta"] = build_preview_delta(previous_program, scene["preview_program"])
                except Exception:
                    scene["preview_delta"] = {
                        "kind": "full",
                        "generation": self._wasm_preview_generation,
                        "ops": scene["preview_program"].get("ops") or [],
                        "reasons": ["delta_fallback"],
                    }
                preview_fonts = [
                    {"size": item["size"], "asset": item["asset"], "url": "/assets/preview_fonts/" + item["asset"]}
                    for item in font_assets
                ] if font_assets else []
                if preview_fonts:
                    scene["preview_fonts"] = preview_fonts
                self._preview_program_key = preview_key
                self._last_preview_program = scene["preview_program"]
                self._last_preview_delta = scene.get("preview_delta")
                self._last_preview_fonts = preview_fonts
        except Exception as exc:  # 无效编辑内容仍保留 DOM 降级画面和明确原因。
            scene["preview_error"] = str(exc)
        return scene

    def _schedule_preview_compile(self, spec: dict[str, Any], revision: int) -> None:
        """合并高频文档更新；后台只编译最新页面，旧结果绝不覆盖当前画面。"""
        with self._preview_compile_state_lock:
            self._preview_compile_pending = (copy.deepcopy(spec), int(revision), self.current_page)
        previous = self._preview_compile_timer
        if previous is not None:
            previous.cancel()

        def start_worker() -> None:
            def worker() -> None:
                while True:
                    with self._preview_compile_state_lock:
                        pending = self._preview_compile_pending
                        self._preview_compile_pending = None
                        if pending is None:
                            self._preview_compile_thread = None
                            return
                    snapshot, requested_revision, requested_page = pending
                    started = time.perf_counter()
                    with self._preview_compile_lock:
                        compiled = self.build_preview_scene(snapshot, include_program=True)
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    with self._preview_compile_state_lock:
                        has_newer_request = self._preview_compile_pending is not None
                    if requested_revision != int(self._document.revision) or requested_page != self.current_page or has_newer_request:
                        continue
                    payload = {
                        "type": "preview_program",
                        "document_revision": requested_revision,
                        "preview_generation": (compiled.get("preview_program") or {}).get("generation"),
                        "program": compiled.get("preview_program"),
                        "preview_delta": compiled.get("preview_delta"),
                        "preview_fonts": compiled.get("preview_fonts") or [],
                        "error": compiled.get("preview_error") or compiled.get("preview_font_error") or "",
                        "metrics": {"preview_compile_ms": round(elapsed_ms, 3)},
                    }
                    if self._canvas_host is not None:
                        self._canvas_host.post_json(payload)

            with self._preview_compile_state_lock:
                running = self._preview_compile_thread
                if running is not None and running.is_alive():
                    return
                self._preview_compile_thread = threading.Thread(
                    target=worker,
                    name="preview-program",
                    daemon=True,
                )
                self._preview_compile_thread.start()

        timer = threading.Timer(0.04, start_worker)
        timer.daemon = True
        self._preview_compile_timer = timer
        timer.start()

    def _ensure_preview_font_mount(self) -> None:
        """Ensure WASM can fetch subset bins at /assets/preview_fonts/."""
        font_dir = getattr(self, "_last_preview_font_dir", None)
        if not font_dir:
            return
        host = self._canvas_host
        if host is not None and hasattr(host, "set_preview_font_root"):
            host.set_preview_font_root(Path(font_dir))

    def _on_bridge_outbound(self, message: dict[str, Any]) -> None:
        if message.get("type") in {"load", "patch"}:
            try:
                message = dict(message)
                snapshot = copy.deepcopy(message.get("snapshot") or self._document.spec)
                message["scene"] = self.build_preview_scene(snapshot, include_program=False)
                message["options"] = self._canvas_options_payload()
                self._schedule_preview_compile(snapshot, int(message.get("revision", self._document.revision)))
            except Exception:  # noqa: BLE001
                pass
        if self._canvas_host is not None:
            self._canvas_host.post_json(message)

    def _canvas_options_payload(self) -> dict[str, Any]:
        selected = list(self.selected_ids or [])
        if not selected and self.selected_widget:
            selected = [self.selected_widget]
        return {
            "page": self.current_page,
            "selected_ids": selected,
            "layout_assist": bool(self._layout_assist) or self._preview_display_mode == "compare",
            "grid_enabled": bool(self.grid_enabled.get()),
            "grid_size": self._grid_size(),
            "run_mode": bool(self.run_mode),
            "place_tool": self._place_tool,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
        }

    def _push_instant_canvas(self, *, force_full: bool = False) -> None:
        spec = copy.deepcopy(self._document.spec)
        spec["framework"] = "lvgl"
        spec["lvgl_version"] = "9"
        if force_full or self._canvas_bridge.revision == 0:
            emitted = self._canvas_bridge.load(spec, self._document.revision)
        else:
            emitted = self._canvas_bridge.sync_from_document(spec, self._document.revision)
        # load/patch 已由 _on_bridge_outbound 附带 scene+options；noop 时才补投。
        if self._canvas_host is not None and (not emitted or emitted.get("type") == "noop"):
            self._canvas_host.post_json({"type": "options", "options": self._canvas_options_payload()})
            self._canvas_host.post_json({"type": "scene", "scene": self.build_preview_scene(spec)})

    def _on_canvas_intent(self, intent: dict) -> None:
        if not isinstance(intent, dict):
            return
        kind = str(intent.get("type") or "")
        try:
            if kind == "select":
                if self.run_mode:
                    return
                ids = [str(item) for item in (intent.get("ids") or []) if item]
                self.selected_ids = ids
                self.selected_widget = ids[0] if ids else None
                self._update_property_panel()
                # 选中只更新 options/ui_state；不 bump PreviewProgram，也不全量 load/scene。
                if self._canvas_host is not None:
                    self._canvas_host.post_json({"type": "options", "options": self._canvas_options_payload()})
                self._emit_ui(include_scene=False, include_analysis=False)
                return
            if kind == "enter_component":
                if self.run_mode:
                    return
                self.enter_component_scope(str(intent.get("id") or "") or None)
                self._emit_ui()
                return
            if kind == "exit_scope":
                if self.exit_edit_scope():
                    self._emit_ui()
                return
            if kind == "place":
                if self.run_mode:
                    return
                self._place_widget_at(float(intent.get("x", 8)), float(intent.get("y", 8)))
                self._emit_ui()
                return
            if kind == "move_many":
                self._apply_canvas_move_many(intent)
                self._emit_ui(include_scene=False, include_analysis=False)
                return
            if kind == "layout_move":
                self._apply_canvas_layout_move(intent)
                self._emit_ui(include_scene=False, include_analysis=False)
                return
            if kind in {"move", "resize"}:
                self._apply_canvas_geometry_intent(intent)
                self._emit_ui(include_scene=False, include_analysis=False)
                return
            if kind == "reparent":
                return
            if kind == "toggle":
                self._set_run_mode(True)
                self._run_canvas_action(str(intent.get("id") or ""))
                self._emit_ui()
                return
            if kind == "value":
                self._set_run_mode(True)
                widget_id = str(intent.get("id") or "")
                if widget_id and "value" in intent:
                    self._apply_run_value(widget_id, int(intent.get("value")))
                self._emit_ui()
                return
            if kind == "focus":
                self._set_run_mode(True)
                self._run_focus_id = str(intent.get("id") or "") or None
                self._emit_ui()
                return
            if kind == "key":
                self._set_run_mode(True)
                self._apply_run_key(str(intent.get("id") or ""), str(intent.get("key") or ""))
                self._emit_ui()
                return
            if kind in {"navigate", "click"}:
                self._set_run_mode(True)
                self._run_canvas_action(str(intent.get("id") or ""))
                self._emit_ui()
                return
        except (ValueError, TypeError, KeyError) as exc:
            self.status.configure(text=f"画布意图失败: {exc}")

    def handle_command(self, command: dict[str, Any]) -> dict[str, Any]:
        name = str(command.get("name") or command.get("type") or "")
        payload = command.get("payload") or command
        handlers = {
            "open_text": lambda: self._load_text(str(payload.get("text") or "")),
            "open_example": lambda: self._load_text(CONTROL_GALLERY_EXAMPLE.read_text(encoding="utf-8")),
            "new_project": self.new_blank_project,
            "save_text": lambda: None,
            "validate": self.validate,
            "generate": lambda: self.generate_files(payload.get("folder")),
            "undo": self._undo_edit,
            "redo": self._redo_edit,
            "set_run_mode": lambda: self._set_run_mode(bool(payload.get("run"))),
            "set_language": lambda: self._choose_language(str(payload.get("language") or "中文")),
            "set_page": lambda: self._select_page(str(payload.get("page") or "")),
            "select": lambda: self._select_ids(list(payload.get("ids") or [])),
            "apply_properties": lambda: self.apply_widget_patch(
                payload.get("patch") or {}, interaction_id=str(payload.get("interaction_id") or "")
            ),
            "import_image": lambda: self._import_image(payload),
            "add_widget": lambda: self._add_standard_widget(str(payload.get("widget_type") or "button")),
            "arm_place": lambda: self._arm_place(str(payload.get("widget_type") or "button"), payload.get("asset")),
            "cancel_place": lambda: self._cancel_widget_placement(silent=False),
            "place_widget": lambda: self._command_place(payload),
            "delete": self._delete_selected,
            "copy": self._copy_selected,
            "paste": self._paste_selected,
            "group": self._group_selected,
            "ungroup": self._ungroup_selected,
            "align": lambda: self.align_widgets(str(payload.get("mode") or "")),
            "new_page": self._new_page,
            "rename_page": lambda: self._rename_page(str(payload.get("page") or ""), str(payload.get("name") or "")),
            "delete_page": lambda: self._delete_page(str(payload.get("page") or "")),
            "rename_widget": lambda: self._rename_widget(str(payload.get("id") or ""), str(payload.get("name") or "")),
            "set_initial_page": lambda: self._set_initial_page(str(payload.get("page") or "")),
            "set_screen": lambda: self._set_screen(payload),
            "set_grid": lambda: self._set_grid(payload),
            "set_layout_assist": lambda: self._set_layout_assist(bool(payload.get("enabled"))),
            "set_workspace_layout": lambda: self._set_workspace_layout(payload),
            "nudge": lambda: self.nudge(str(payload.get("keysym") or "Right"), int(payload.get("state") or 0)),
            "enter_component": lambda: self.enter_component_scope(str(payload.get("id") or "") or None),
            "exit_scope": lambda: self.exit_edit_scope(),
            "intent": lambda: self._on_canvas_intent(payload.get("intent") or payload),
            "repair_webview2": lambda: None,
            "start_simulator": self.start_lvgl_validation,
            "stop_simulator": self.stop_lvgl_validation,
            "dsl_replace": lambda: self._import_json_from_text(str(payload.get("text") or "")),
        }
        fn = handlers.get(name)
        if fn is None:
            return {"ok": False, "error": f"unknown command: {name}"}
        try:
            fn()
            fast = name in {"select", "apply_properties", "nudge"}
            return {
                "ok": True,
                "state": self.ui_state(include_scene=not fast, include_analysis=not fast),
            }
        except Exception as exc:  # noqa: BLE001
            self.status.configure(text=str(exc))
            return {"ok": False, "error": str(exc), "state": self.ui_state()}

    def _command_place(self, payload: dict) -> None:
        self._start_widget_placement(str(payload.get("widget_type") or "button"), asset=payload.get("asset"))
        self._place_widget_at(float(payload.get("x", 8)), float(payload.get("y", 8)))

    def _select_ids(self, ids: list[str]) -> None:
        self.selected_ids = [str(i) for i in ids if i]
        self.selected_widget = self.selected_ids[0] if self.selected_ids else None
        self._update_property_panel()
        if self._canvas_host is not None:
            self._canvas_host.post_json({"type": "options", "options": self._canvas_options_payload()})

    def _select_page(self, name: str) -> None:
        if not name:
            return
        self._edit_scope = None
        self.current_page = name
        self.selected_ids = []
        self.selected_widget = None
        self.render_preview()

    def _set_screen(self, payload: dict) -> None:
        width = int(payload.get("width") or self.screen_width.get())
        height = int(payload.get("height") or self.screen_height.get())
        self.screen_width.delete(0, "end")
        self.screen_width.insert(0, str(width))
        self.screen_height.delete(0, "end")
        self.screen_height.insert(0, str(height))
        spec = self.read_spec()
        spec["screen"] = {"width": width, "height": height}
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _set_grid(self, payload: dict) -> None:
        if "enabled" in payload:
            self.grid_enabled.set(bool(payload.get("enabled")))
        if payload.get("size"):
            self.grid_size_var.set(str(payload.get("size")))
        self._push_instant_canvas()

    def _set_layout_assist(self, enabled: bool) -> None:
        self._layout_assist = bool(enabled)

    def _load_workspace_settings(self) -> None:
        try:
            if not SETTINGS_PATH.is_file():
                return
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            layout = data.get("workspace_layout") if isinstance(data, dict) else None
            if isinstance(layout, dict):
                self._workspace_layout.update({key: layout[key] for key in self._workspace_layout if key in layout})
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    def _save_workspace_settings(self) -> None:
        payload = {"workspace_layout": dict(self._workspace_layout)}
        try:
            SETTINGS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _set_workspace_layout(self, payload: dict) -> None:
        layout = payload.get("workspace_layout") if isinstance(payload.get("workspace_layout"), dict) else payload
        if not isinstance(layout, dict):
            return
        for key in ("left_width", "right_width", "zoom"):
            if key in layout:
                try:
                    self._workspace_layout[key] = int(layout[key])
                except (TypeError, ValueError):
                    pass
        for key in ("left_collapsed", "right_collapsed"):
            if key in layout:
                self._workspace_layout[key] = bool(layout[key])
        if "zoom_mode" in layout:
            mode = str(layout["zoom_mode"] or "fit")
            self._workspace_layout["zoom_mode"] = mode if mode in {"fit", "manual"} else "fit"
            self._canvas_scale_mode = "fit" if self._workspace_layout["zoom_mode"] == "fit" else "manual"
        self._save_workspace_settings()
        # Intentionally not recorded in undo / DSL history.
        self._push_instant_canvas()

    def apply_widget_patch(self, patch: dict[str, Any], *, interaction_id: str = "") -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        targets = list(self.selected_ids or [])
        if self.selected_widget and self.selected_widget not in targets:
            targets = [self.selected_widget]
        if not targets:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        now = time.monotonic()
        previous_interaction = getattr(self, "_property_interaction_id", "")
        previous_stamp = float(getattr(self, "_property_interaction_stamp", 0.0) or 0.0)
        if not interaction_id or interaction_id != previous_interaction or now - previous_stamp > 1.0:
            self._push_history()
        self._property_interaction_id = interaction_id
        self._property_interaction_stamp = now
        # 多选时禁止改 ID，避免歧义。
        if len(targets) > 1:
            patch = {key: value for key, value in patch.items() if key != "id"}
        for index, target_id in enumerate(targets):
            widget = by_id.get(target_id)
            if widget is None:
                continue
            if index == 0 and patch.get("id") and str(patch.get("id")) != str(widget.get("id")):
                old = str(widget.get("id"))
                new = self._ident_name(str(patch.get("id")), "控件 ID")
                if any(item.get("id") == new for item in widgets):
                    raise ValueError(f"控件 ID 已存在: {new}")
                self._rewrite_widget_ids(widgets, old, new)
                widget = next(item for item in widgets if item.get("id") == new)
                self.selected_widget = new
                self.selected_ids = [new if item == old else item for item in self.selected_ids]
                by_id = widgets_by_id(widgets)
            self._apply_patch_to_widget(widget, widgets, patch, multi=len(targets) > 1)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        if len(targets) > 1:
            self.status.configure(text=f"已应用 {len(targets)} 个控件属性")
        else:
            self.status.configure(text=f"已应用 {self.selected_widget} 属性")
        self.render_preview(spec)

    def _apply_patch_to_widget(
        self,
        widget: dict[str, Any],
        widgets: list,
        patch: dict[str, Any],
        *,
        multi: bool = False,
    ) -> None:
        for key in (
            "x", "y", "width", "height", "text", "asset", "component", "image_align",
            "min_value", "max_value", "value", "scrollable", "target", "checked", "visible", "locked",
        ):
            if key in patch:
                value = patch[key]
                if value in ("", None) and key in {"text", "asset", "component", "scrollable", "target", "image_align"}:
                    widget.pop(key, None)
                else:
                    widget[key] = value
        if "props" in patch and isinstance(patch["props"], dict) and widget.get("type") == "component":
            props = dict(widget.get("props") or {})
            props.update(patch["props"])
            widget["props"] = {key: value for key, value in props.items() if value not in ("", None)}
            if not widget["props"]:
                widget.pop("props", None)
        style = dict(widget.get("style") or {})
        if "style" in patch and isinstance(patch["style"], dict):
            style.update(patch["style"])
        style_keys = (
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all",
            "font_size", "font_family", "indicator_color", "knob_color",
        )
        for key in style_keys:
            if key in patch:
                style[key] = patch[key]
        if style:
            cleaned: dict[str, Any] = {}
            for key, value in style.items():
                if value in ("", None):
                    continue
                if key in {"border_width", "radius", "opa", "pad_all", "font_size"}:
                    try:
                        cleaned[key] = int(value)
                    except (TypeError, ValueError):
                        continue
                else:
                    cleaned[key] = value
            widget["style"] = cleaned
            if not widget["style"]:
                widget.pop("style", None)
        elif "style" in patch:
            widget.pop("style", None)
        if "events" in patch and not multi:
            if patch["events"] is None:
                widget.pop("events", None)
            else:
                widget["events"] = patch["events"]
        if "parent" in patch and not multi:
            parent = patch["parent"] or None
            if parent in {PAGE_PARENT_LABEL, "(Page)"}:
                parent = None
            self._set_parent_keeping_abs(widget, widgets, parent)

    def _import_image(self, payload: dict) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        filename = str(payload.get("filename") or payload.get("name") or "image.png")
        raw = payload.get("data") or payload.get("bytes") or ""
        if isinstance(raw, str):
            raw = base64.b64decode(raw)
        else:
            raw = bytes(raw or b"")
        asset = import_image_bytes(filename, raw, IMAGE_DIR)
        replace = bool(payload.get("replace"))
        spec = self.read_spec()
        selected = self._selected_widget_dict(spec)
        if replace and selected and selected.get("type") == "image":
            self.apply_widget_patch({"asset": asset})
            self.status.configure(text=f"已导入图片 {asset}")
            return
        widgets = self._active_widgets(spec)
        screen = spec["screen"]
        _prefix, _text, width, height = self._widget_place_defaults("image", spec, asset)
        parent = self._nest_parent_id(spec)
        if parent:
            siblings = [item for item in widgets if widget_parent_id(item) == parent]
            host = widgets_by_id(widgets).get(parent) or {}
            x = min(8 + ((len(siblings) % 3) * 12), max(0, int(host.get("width") or width) - width))
            y = min(8 + ((len(siblings) // 3) * 28), max(0, int(host.get("height") or height) - height))
        else:
            x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
            y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
        self._insert_placed_widget("image", x, y, asset=asset, parent=parent)
        self.status.configure(text=f"已导入并添加图片 {asset}")

    def _apply_properties(self) -> None:
        patch: dict[str, Any] = {}
        for key in ("x", "y", "width", "height"):
            value = self.property_vars[key].get().strip()
            if value:
                patch[key] = int(value)
        for key in ("text", "asset", "component"):
            patch[key] = self.property_vars[key].get()
        style = {}
        for key, variable in self.style_vars.items():
            value = str(variable.get()).strip()
            if value:
                style[key] = int(value) if key in {"border_width", "radius", "opa", "pad_all", "font_size"} else value
        if style:
            patch["style"] = style
        if self._scrollable_key(str(self.scrollable_var.get())) == "on":
            patch["scrollable"] = True
        else:
            patch["scrollable"] = ""
        action_name = str(self.event_action_var.get())
        if action_name not in {"无", "None", ""}:
            if action_name in {"跳转页面", "Navigate"}:
                patch["events"] = {"clicked": {"action": "navigate", "page": str(self.event_page_var.get()).strip()}}
            else:
                patch["events"] = {"clicked": {"action": "back"}}
        else:
            patch["events"] = None
        chosen = str(self.parent_var.get())
        patch["parent"] = None if chosen in {PAGE_PARENT_LABEL, "(Page)", "（页面）", ""} else chosen
        for key, variable in self.slider_vars.items():
            value = str(variable.get()).strip()
            if value:
                patch[key] = int(value)
        self.apply_widget_patch(patch)

    def _update_property_panel(self, widget: dict | None = None) -> None:
        if widget is None and self.selected_widget:
            try:
                widget = self._selected_widget_dict(self._document.spec)
            except Exception:  # noqa: BLE001
                widget = None
        if widget is None:
            return
        for key in ("x", "y", "width", "height", "text", "asset", "component"):
            self.property_vars[key].delete(0, "end")
            if widget.get(key) not in (None, ""):
                self.property_vars[key].insert(0, str(widget.get(key)))
        self.parent_var.set(widget_parent_id(widget) or PAGE_PARENT_LABEL)
        self.scrollable_var.set("开启" if widget.get("scrollable") else "关闭")
        event = (widget.get("events") or {}).get("clicked") if isinstance(widget.get("events"), dict) else None
        if isinstance(event, dict) and event.get("action") == "navigate":
            self.event_action_var.set("跳转页面")
            self.event_page_var.set(str(event.get("page") or ""))
        elif isinstance(event, dict) and event.get("action") == "back":
            self.event_action_var.set("返回上一页")
        else:
            self.event_action_var.set("无")

    def _selected_widget_dict(self, spec: dict) -> dict | None:
        if not self.selected_widget:
            return None
        return next((item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget), None)

    def _parent_options(self, spec: dict) -> list[dict[str, str]]:
        options = [{"id": "", "label": PAGE_PARENT_LABEL}]
        selected = str(self.selected_widget or "")
        blocked = descendant_ids(selected, self._active_widgets(spec)) if selected else set()
        for widget in self._active_widgets(spec):
            if widget.get("type") not in CONTAINER_TYPES:
                continue
            wid = str(widget.get("id") or "")
            if not wid or wid in blocked:
                continue
            options.append({"id": wid, "label": f"{wid} · {WIDGET_TYPE_LABELS.get(str(widget.get('type')), widget.get('type'))}"})
        return options

    def _nest_parent_id(self, spec: dict) -> str | None:
        selected = self._selected_widget_dict(spec)
        if not selected:
            return None
        if selected.get("type") in CONTAINER_TYPES:
            return str(selected.get("id"))
        parent = widget_parent_id(selected)
        if not parent:
            return None
        host = widgets_by_id(self._active_widgets(spec)).get(parent)
        if host and host.get("type") in CONTAINER_TYPES:
            return parent
        return None

    def _place_asset_for(self, widget_type: str, asset: str | None = None) -> str | None:
        if widget_type == "image":
            return asset or ensure_placeholder_image()
        return asset

    def _component_name_for(self, spec: dict, component: str | None = None) -> str:
        if component:
            return str(component)
        names = [str(item.get("name") or "") for item in spec.get("components") or [] if item.get("name")]
        if not names:
            raise ValueError("请先在工程 DSL 的 components 中定义组件，再添加组件实例")
        return names[0]

    def _log(self, message: str, level: int = logging.INFO) -> None:
        self.logger.log(level, message)
        self.log_view.configure(state="normal")
        self.log_view.insert("end", message + "\n")
        self.log_view.configure(state="disabled")

    def log(self, message: str, level: int = logging.INFO) -> None:
        self._log(message, level)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty

    def _schedule_auto_preview(self) -> None:
        self._set_dirty(True)
        self._preview_job = object()

    def _choose_language(self, language: str) -> None:
        self.language_var.set(language)
        self._set_language()

    def _set_language(self) -> None:
        language = str(self.language_var.get())
        if language == "English":
            self.mode_combo.configure(values=("Design", "Run"))
            self.mode_var.set("Run" if self.run_mode else "Design")
        else:
            self.mode_combo.configure(values=("设计模式", "运行模式"))
            self.mode_var.set("运行模式" if self.run_mode else "设计模式")
        self.status.configure(text=localized_text("就绪", language))

    def _walk_widgets(self, _root: object) -> list:
        open_btn = DummyStatus()
        open_btn.configure(text=localized_text("打开", str(self.language_var.get())))
        save_btn = DummyStatus()
        save_btn.configure(text=localized_text("保存 DSL", str(self.language_var.get())))
        return [open_btn, save_btn, self.status, self.chrome_summary, self.widget_list_hint]

    def _set_run_mode(self, run: bool) -> None:
        english = str(self.language_var.get()) == "English"
        wanted = ("Run" if english else "运行模式") if run else ("Design" if english else "设计模式")
        already = bool(self.run_mode) == bool(run) and str(self.mode_var.get()) == wanted
        self.mode_var.set(wanted)
        if already:
            self.run_mode = bool(run)
            return
        self._mode_changed()

    def _mode_changed(self) -> None:
        self.run_mode = str(self.mode_var.get()) in {"运行模式", "Run"}
        if not self.run_mode:
            self._run_focus_id = None
        state = "disabled" if self.run_mode else "normal"
        self.screen_width.configure(state=state)
        self.page_list.configure(state=state)
        self._push_instant_canvas()

    def _set_preview_display_mode(self, mode: str) -> str:
        if mode in {"design", "device", "instant"}:
            self._preview_display_mode = "instant"
            self._layout_assist = True
        elif mode == "compare":
            self._preview_display_mode = "compare"
            self._lvgl_pane_origin = (340, 12)
        return "break"

    def _set_subwindow_mode(self, mode: str) -> None:
        self._subwindow_mode = mode
        if mode == "code":
            self.advanced_tabs.select(self.code_tab)

    def _set_preview_badge(self, kind: str) -> None:
        labels = {
            "ready": "即时预览就绪",
            "loading": "即时预览加载中",
            "unavailable": "即时预览内核不可用",
        }
        self.preview_state_label.configure(text=labels.get(kind, "即时预览就绪"))

    def _show_instant_unavailable(self, reason: str) -> None:
        self._canvas_bridge.mark_unavailable(reason)
        self._set_preview_badge("unavailable")

    def _on_canvas_state(self, state: CanvasState, _detail: str) -> None:
        if state == CanvasState.READY:
            self._set_preview_badge("ready")
        elif state == CanvasState.LOADING and self.preview_state_label.cget("text") == "即时预览就绪":
            return
        elif state == CanvasState.UNAVAILABLE:
            self._set_preview_badge("unavailable")

    def _show_compare_surfaces(self, *_args: object) -> None:
        self._preview_display_mode = "compare"
        self._lvgl_pane_origin = (340, 12)

    def _redraw_canvas(self, spec: dict | None = None) -> None:
        spec = spec or self._document.spec
        ids = [str(w.get("id")) for w in self._active_widgets(spec) if w.get("id")]
        self.canvas.set_widgets(ids, layout_wire=self._preview_display_mode == "compare")
        if self._preview_display_mode == "compare" and self._preview_session.snapshot is not None:
            self.canvas._tags["lvgl_snapshot"] = ["snap"]
        screen = spec.get("screen") or {}
        self.chrome_summary.configure(text=f"{screen.get('width', 320)} × {screen.get('height', 240)}")

    def render_preview(self, spec: dict | None = None) -> None:
        spec = spec or self._document.spec
        self._push_instant_canvas()
        self._redraw_canvas(spec)

    def _load_text(self, content: str) -> None:
        self._history.clear()
        self._redo_history.clear()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", content)
        try:
            data = json.loads(content)
            data["framework"] = "lvgl"
            data["lvgl_version"] = "9"
            data.pop("qt_version", None)
            if data.get("pages") and not data.get("initial_page"):
                data["initial_page"] = str(data["pages"][0].get("name") or "main")
            project = normalize_project(data)
            for page in project.get("pages") or []:
                ensure_page_keyboard_links(list(page.get("widgets") or []))
            data = project
            self.current_page = project.get("initial_page") or (project.get("pages") or [{"name": "main"}])[0].get("name") or "main"
            self.selected_ids = []
            self.selected_widget = None
            self.selected_image_widget = None
            self.framework_var.set("lvgl")
            self.target_version_var.set("LVGL 9")
            screen = data.get("screen", {"width": 320, "height": 240})
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, str(screen.get("width", 320)))
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, str(screen.get("height", 240)))
            data["screen"] = {"width": int(screen.get("width", 320)), "height": int(screen.get("height", 240))}
            try:
                validate_spec(data)
            except ValueError:
                data["framework"] = "lvgl"
                data["lvgl_version"] = "9"
                validate_spec(data)
            self._document.replace(data)
        except (ValueError, json.JSONDecodeError) as exc:
            self._document.json_error = str(exc)
        self._run_focus_id = None
        self._log("已加载 DSL 内容")
        self.render_preview()
        self._set_dirty(False)

    def new_blank_project(self) -> None:
        self._load_text(json.dumps(empty_project(), ensure_ascii=False, indent=2) + "\n")
        self.status.configure(text="已新建空白工程")

    def _import_json_from_editor(self) -> None:
        self._import_json_from_text(self.editor.get("1.0", "end"))

    def _import_json_from_text(self, text: str) -> None:
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            self._document.json_error = str(exc)
            return
        self._load_text(text)

    def _project_page(self, project: dict) -> dict:
        if not is_project_spec(project):
            return project
        pages = project.get("pages") or []
        page = next((item for item in pages if item.get("name") == self.current_page), None)
        if page is None:
            page = pages[0] if pages else {"name": "main", "widgets": []}
            self.current_page = page.get("name")
        return {
            "page": f"page_{page['name']}",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": copy.deepcopy(project["screen"]),
            "components": copy.deepcopy(project.get("components", [])),
            "widgets": page.get("widgets", []),
        }

    def _active_widgets(self, spec: dict) -> list:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component in spec.get("components") or []:
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    return list(component.get("widgets") or [])
            return []
        return self._project_page(spec).get("widgets", [])

    def _write_project_page_widgets(self, spec: dict, widgets: list) -> None:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component in spec.get("components") or []:
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    component["widgets"] = widgets
                    return
            raise ValueError(f"未找到组件定义: {name}")
        if is_project_spec(spec):
            for page in spec.get("pages", []):
                if page.get("name") == self.current_page:
                    page["widgets"] = widgets
                    return
        spec["widgets"] = widgets

    def _property_sources_for(self, widget: dict[str, Any]) -> dict[str, str]:
        """标注属性值来源：默认 / DSL / style / 组件覆盖。"""
        style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
        props = widget.get("props") if isinstance(widget.get("props"), dict) else {}
        sources: dict[str, str] = {}
        style_keys = {
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa",
            "pad_all", "font_size", "font_family", "indicator_color", "knob_color",
        }
        dsl_keys = {
            "x", "y", "width", "height", "text", "value", "min_value", "max_value",
            "checked", "visible", "locked", "asset", "parent", "target", "image_align",
        }
        for key in dsl_keys:
            if key in widget and widget.get(key) not in (None, ""):
                sources[key] = "DSL"
            else:
                sources[key] = "默认"
        for key in style_keys:
            if key in style:
                sources[key] = "style"
            elif key in widget and widget.get(key) not in (None, ""):
                sources[key] = "DSL"
            else:
                sources[key] = "默认"
        if widget.get("type") == "component":
            sources["component"] = "DSL" if widget.get("component") else "默认"
            for key in props:
                sources[f"prop:{key}"] = "组件覆盖"
        return sources

    def _mixed_property_fields(self, spec: dict) -> list[str]:
        widgets = self._selected_widgets(spec)
        if len(widgets) < 2:
            return []
        keys = [
            "type", "x", "y", "width", "height", "text", "value", "min_value", "max_value",
            "checked", "visible", "locked", "bg_color", "text_color", "border_color",
            "border_width", "radius", "opa", "font_size", "font_family", "parent",
        ]
        mixed: list[str] = []
        for key in keys:
            values = []
            for widget in widgets:
                style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
                if key in style:
                    values.append(style.get(key))
                else:
                    values.append(widget.get(key))
            normalized = [json.dumps(value, sort_keys=True, default=str) for value in values]
            if len(set(normalized)) > 1:
                mixed.append(key)
        return mixed

    def enter_component_scope(self, instance_id: str | None = None) -> None:
        if self.run_mode:
            return
        spec = self.read_spec()
        widget_id = str(instance_id or self.selected_widget or "")
        widget = next((item for item in self._active_widgets(spec) if item.get("id") == widget_id), None)
        if not widget or widget.get("type") != "component":
            raise ValueError("请先选中组件实例，再双击进入定义编辑")
        name = str(widget.get("component") or "")
        if not name:
            raise ValueError("组件实例缺少 component 名称")
        if not any(str(item.get("name") or "") == name for item in (spec.get("components") or []) if isinstance(item, dict)):
            raise ValueError(f"未找到组件定义: {name}")
        self._edit_scope = {
            "kind": "component",
            "name": name,
            "instance_id": widget_id,
            "label": f"组件 {name}（实例 {widget_id}）",
        }
        self.selected_ids = []
        self.selected_widget = None
        self.status.configure(text=f"已进入组件定义：{name}（修改影响全部实例）")
        self.render_preview()

    def exit_edit_scope(self) -> bool:
        if not self._edit_scope:
            return False
        instance_id = str(self._edit_scope.get("instance_id") or "")
        self._edit_scope = None
        self.selected_ids = [instance_id] if instance_id else []
        self.selected_widget = instance_id or None
        self.status.configure(text="已退出组件定义编辑")
        self.render_preview()
        return True

    def read_spec(self) -> dict:
        spec = copy.deepcopy(self._document.spec)
        spec["framework"] = "lvgl"
        spec["lvgl_version"] = "9"
        spec.pop("qt_version", None)
        try:
            spec["screen"] = {"width": int(self.screen_width.get()), "height": int(self.screen_height.get())}
            self._document.spec["screen"] = spec["screen"]
        except ValueError:
            spec["screen"] = copy.deepcopy(self._document.spec.get("screen", {"width": 320, "height": 240}))
        validate_spec(spec)
        return spec

    def _write_spec_to_editor(self, spec: dict) -> None:
        spec = copy.deepcopy(spec)
        spec["framework"] = "lvgl"
        spec["lvgl_version"] = "9"
        spec.pop("qt_version", None)
        self._document.replace(spec)
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        self._set_dirty(True)

    def _snapshot(self) -> tuple:
        return (copy.deepcopy(self._document.spec), self.screen_width.get(), self.screen_height.get(), self.current_page)

    def _restore_snapshot(self, snapshot: tuple) -> None:
        self._history_suspended = True
        try:
            spec, width, height, page = snapshot
            self.current_page = page
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, width)
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, height)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
        finally:
            self._history_suspended = False

    def _push_history(self) -> None:
        if not self._history_suspended:
            self._history.append(self._snapshot())
            self._history = self._history[-50:]
            self._redo_history.clear()

    def _undo_edit(self, event: Any | None = None) -> str | None:
        if event is not None and getattr(event, "widget", None) is self.editor:
            return "break"
        if not self._history:
            return None
        self._redo_history.append(self._snapshot())
        self._restore_snapshot(self._history.pop())
        self.status.configure(text="已撤销操作")
        return "break"

    def _redo_edit(self) -> str | None:
        if not self._redo_history:
            return None
        self._history.append(self._snapshot())
        self._restore_snapshot(self._redo_history.pop())
        self.status.configure(text="已重做操作")
        return "break"

    def _grid_size(self) -> int:
        try:
            return max(1, int(self.grid_size_var.get()))
        except (TypeError, ValueError):
            return 8

    def _snap(self, value: int) -> int:
        if not self.grid_enabled.get():
            return value
        size = self._grid_size()
        return int(round(value / size) * size)

    def _layout_dimension(self, value: object, available: float, *, content: float = 24.0) -> float:
        from layout_engine import resolve_dimension
        px, _mode = resolve_dimension(value, int(available), content_fallback=int(content))
        return float(px)

    def _layout_widget_size(self, widget: dict, widgets: list, seen: set[str] | None = None) -> tuple[float, float]:
        from layout_engine import resolve_page_layout
        screen_w, screen_h = getattr(self, "_layout_screen_size", (320.0, 240.0))
        page = {"name": self.current_page or "main", "widgets": widgets}
        project = {
            "framework": "lvgl",
            "screen": {"width": int(screen_w), "height": int(screen_h)},
            "pages": [page],
            "initial_page": page["name"],
        }
        snap = resolve_page_layout(project, page)
        geom = snap.widgets.get(str(widget.get("id", "")))
        if geom is None:
            return 24.0, 24.0
        return float(geom.w), float(geom.h)

    @staticmethod
    def _intersect_rect(first: tuple[float, float, float, float], second: tuple[float, float, float, float]):
        left = max(first[0], second[0])
        top = max(first[1], second[1])
        right = min(first[2], second[2])
        bottom = min(first[3], second[3])
        if left >= right or top >= bottom:
            return None
        return (left, top, right, bottom)

    def _widget_clip_rect(self, widget: dict, widgets: list):
        ax, ay = widget_abs_xy(widget, widgets)
        width, height = self._layout_widget_size(widget, widgets)
        box = (float(ax), float(ay), float(ax) + width, float(ay) + height)
        parent = widget_parent_id(widget)
        by_id = widgets_by_id(widgets)
        while parent:
            node = by_id.get(parent)
            if node is None:
                break
            px, py = widget_abs_xy(node, widgets)
            parent_width, parent_height = self._layout_widget_size(node, widgets)
            clipped = self._intersect_rect(box, (float(px), float(py), float(px) + parent_width, float(py) + parent_height))
            if clipped is None:
                return None
            box = clipped
            parent = widget_parent_id(node)
        return box

    def _set_abs_xy(self, widget: dict, widgets: list, abs_x: float, abs_y: float) -> None:
        parent = widget_parent_id(widget)
        if parent:
            node = widgets_by_id(widgets).get(parent)
            px, py = widget_abs_xy(node, widgets) if node else (0, 0)
            widget["x"] = int(round(abs_x - px))
            widget["y"] = int(round(abs_y - py))
        else:
            widget["x"] = int(round(abs_x))
            widget["y"] = int(round(abs_y))

    def _set_parent_keeping_abs(self, widget: dict, widgets: list, parent_id: str | None) -> None:
        ax, ay = widget_abs_xy(widget, widgets)
        if parent_id:
            widget["parent"] = parent_id
        else:
            widget.pop("parent", None)
        self._set_abs_xy(widget, widgets, ax, ay)

    def _deepest_container_at(self, widgets: list, x: float, y: float, exclude: set[str] | None = None):
        exclude = exclude or set()
        hit = None
        for widget in ordered_widgets(widgets):
            if widget.get("type") not in CONTAINER_TYPES:
                continue
            wid = str(widget.get("id", ""))
            if wid in exclude:
                continue
            clip = self._widget_clip_rect(widget, widgets)
            if clip and clip[0] <= x <= clip[2] and clip[1] <= y <= clip[3]:
                hit = widget
        return hit

    def _parent_bounds(self, widget: dict, spec: dict) -> tuple[int, int]:
        widgets = self._active_widgets(spec)
        parent = widgets_by_id(widgets).get(widget_parent_id(widget))
        if parent:
            return int(parent.get("width", 0)), int(parent.get("height", 0))
        screen = spec["screen"]
        return int(screen["width"]), int(screen["height"])

    def _selected_widgets(self, spec: dict) -> list:
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        if self.selected_ids:
            found = [by_id[item] for item in self.selected_ids if item in by_id]
            if found:
                return found
        if self.selected_widget and self.selected_widget in by_id:
            return [by_id[self.selected_widget]]
        indexes = getattr(self.widget_list, "_selection", ())
        return [widgets[index] for index in indexes if isinstance(index, int) and index < len(widgets)]

    def _align_mode_key(self, label: str) -> str:
        mapping = {
            "放到右侧": "outside_right", "放到左侧": "outside_left", "放到下方": "outside_bottom",
            "放到上方": "outside_top", "左对齐": "left", "水平居中": "hcenter", "右对齐": "right",
            "顶对齐": "top", "垂直居中": "vcenter", "底对齐": "bottom",
        }
        return mapping.get(label, label)

    def _align_offset(self, entry: DummyEntry) -> int:
        try:
            return int(entry.get() or 0)
        except ValueError:
            return 0

    def _scrollable_key(self, label: str) -> str:
        return "on" if label in {"开启", "On", "on", True, "True"} else "off"

    def _image_align_key(self, label: str) -> str:
        return {"包含": "contain", "铺满": "stretch", "裁切": "cover", "居中": "center"}.get(label, label)

    def align_widgets(self, mode: str | None = None) -> None:
        if self.run_mode:
            return
        spec = self.read_spec()
        widgets = self._selected_widgets(spec)
        if not widgets:
            raise ValueError("请先在控件列表中选择一个或多个控件")
        mode = mode or self._align_mode_key(str(self.align_mode_var.get()))
        ox = self._align_offset(self.align_offset_x)
        oy = self._align_offset(self.align_offset_y)
        self._push_history()
        movers, reference = self._align_movers_and_reference(spec, widgets)
        horizontal = mode in {"left", "hcenter", "right", "outside_left", "outside_right"}
        vertical = mode in {"top", "vcenter", "bottom", "outside_top", "outside_bottom"}
        all_widgets = self._active_widgets(spec)
        for widget in movers:
            ax, ay = widget_abs_xy(widget, all_widgets)
            abs_widget = dict(widget)
            abs_widget["x"], abs_widget["y"] = ax, ay
            abs_ref = dict(reference)
            if reference.get("id"):
                rx, ry = widget_abs_xy(reference, all_widgets)
                abs_ref["x"], abs_ref["y"] = rx, ry
            nx, ny = aligned_widget_xy(abs_widget, abs_ref, mode, ox, oy)
            if not (horizontal or ox):
                nx = ax
            if not (vertical or oy):
                ny = ay
            self._set_abs_xy(widget, all_widgets, nx, ny)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _align_movers_and_reference(self, spec: dict, widgets: list[dict]) -> tuple[list[dict], dict]:
        screen = spec["screen"]
        screen_box = {"x": 0, "y": 0, "width": int(screen["width"]), "height": int(screen["height"])}
        target = str(self.align_target_var.get())
        if target in {"屏幕", "Screen", localized_text("屏幕", str(self.language_var.get()))}:
            return widgets, screen_box
        reference = next((item for item in self._active_widgets(spec) if str(item.get("id")) == target), None)
        if reference is None:
            raise ValueError("请选择对齐参照控件")
        movers = [item for item in widgets if item.get("id") != reference.get("id")]
        if not movers:
            raise ValueError("请另选一个控件作为要对齐的对象；参照物本身不会移动")
        return movers, reference

    def create_page_template(self, template: str) -> None:
        templates = {
            "home": [("title", "label", "主页", 16, 12, 180, 28), ("settings", "button", "设置", 16, 52, 120, 36)],
            "settings": [("title", "label", "设置", 16, 12, 180, 28), ("back", "button", "返回", 16, 52, 120, 36)],
            "list": [("title", "label", "列表", 16, 12, 180, 28), ("list_panel", "container", "", 16, 50, 240, 130)],
            "dialog": [("dialog", "container", "", 30, 40, 240, 140)],
        }
        if template not in templates:
            return

        def action(project):
            names = {page["name"] for page in project["pages"]}
            name, index = template, 2
            while name in names:
                name = f"{template}_{index}"
                index += 1
            widgets = []
            for wid, typ, text, x, y, width, height in templates[template]:
                item = {"id": wid, "type": typ, "x": x, "y": y, "width": width, "height": height}
                if text:
                    item["text"] = text
                widgets.append(item)
            project["pages"].append({"name": name, "widgets": widgets})
            self.current_page = name

        self._page_mutation(action)

    def _page_mutation(self, action) -> None:  # noqa: ANN001
        project = normalize_project(self.read_spec())
        self._push_history()
        action(project)
        validate_spec(project)
        self._write_spec_to_editor(project)
        self.render_preview(project)

    def _new_page(self) -> None:
        def action(project):
            names = {page["name"] for page in project["pages"]}
            name = "page_2"
            index = 2
            while name in names:
                index += 1
                name = f"page_{index}"
            project["pages"].append({"name": name, "widgets": []})
            self.current_page = name
        self._page_mutation(action)

    def _set_initial_page(self, page: str = "") -> None:
        name = str(page or self.current_page or "")
        if not name:
            return
        self._page_mutation(lambda project: project.__setitem__("initial_page", name))

    def _ident_name(self, value: str, kind: str) -> str:
        name = str(value or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{kind}必须是字母或下划线开头的标识符，例如 home 或 title_2")
        return name

    def _rewrite_page_refs(self, project: dict, old: str, new: str | None) -> None:
        if new and project.get("initial_page") == old:
            project["initial_page"] = new
        for page in project.get("pages") or []:
            for widget in page.get("widgets") or []:
                events = widget.get("events")
                if not isinstance(events, dict):
                    continue
                drop: list[str] = []
                for event_name, event in events.items():
                    if not isinstance(event, dict) or event.get("action") != "navigate" or event.get("page") != old:
                        continue
                    if new:
                        event["page"] = new
                    else:
                        drop.append(event_name)
                for event_name in drop:
                    events.pop(event_name, None)
                if not events:
                    widget.pop("events", None)

    def _rewrite_widget_ids(self, widgets: list, old: str, new: str) -> None:
        for widget in widgets:
            if widget.get("id") == old:
                widget["id"] = new
            if widget.get("parent") == old:
                widget["parent"] = new
            if widget.get("target") == old:
                widget["target"] = new
            events = widget.get("events")
            if isinstance(events, dict):
                for event in events.values():
                    if isinstance(event, dict) and event.get("target") == old:
                        event["target"] = new

    def _rename_page(self, page: str, name: str) -> None:
        old = str(page or self.current_page or "")
        new = self._ident_name(name, "页面名")
        if old == new:
            return

        def action(project):
            names = {item.get("name") for item in project.get("pages") or []}
            if old not in names:
                raise ValueError(f"找不到页面: {old}")
            if new in names:
                raise ValueError(f"页面名已存在: {new}")
            for item in project.get("pages") or []:
                if item.get("name") == old:
                    item["name"] = new
                    break
            self._rewrite_page_refs(project, old, new)
            self.current_page = new if self.current_page == old else self.current_page
            self._runtime_history = [new if item == old else item for item in self._runtime_history]

        self._page_mutation(action)
        self.status.configure(text=f"页面已重命名为 {new}")

    def _delete_page(self, page: str) -> None:
        old = str(page or self.current_page or "")

        def action(project):
            pages = list(project.get("pages") or [])
            if len(pages) <= 1:
                raise ValueError("至少保留一个页面")
            if not any(item.get("name") == old for item in pages):
                raise ValueError(f"找不到页面: {old}")
            project["pages"] = [item for item in pages if item.get("name") != old]
            remaining = [str(item.get("name")) for item in project["pages"]]
            self._rewrite_page_refs(project, old, None)
            if project.get("initial_page") == old:
                project["initial_page"] = remaining[0]
            if self.current_page == old:
                self.current_page = str(project.get("initial_page") or remaining[0])
            self._runtime_history = [item for item in self._runtime_history if item != old]
            self.selected_widget = None
            self.selected_ids = []

        self._page_mutation(action)
        self.status.configure(text=f"已删除页面 {old}")

    def _rename_widget(self, widget_id: str, name: str) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        old = str(widget_id or self.selected_widget or "")
        new = self._ident_name(name, "控件 ID")
        if not old or old == new:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        if not any(item.get("id") == old for item in widgets):
            raise ValueError(f"找不到控件: {old}")
        if any(item.get("id") == new for item in widgets):
            raise ValueError(f"控件 ID 已存在: {new}")
        self._push_history()
        self._rewrite_widget_ids(widgets, old, new)
        self.selected_widget = new
        self.selected_ids = [new]
        validate_spec(spec)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self.status.configure(text=f"控件已重命名为 {new}")

    def _refresh_page_list(self, spec: dict | None = None) -> None:
        return None

    def validate(self) -> None:
        self.read_spec()
        self.status.configure(text="DSL 校验通过")
        self._log("DSL 校验通过")

    def generate_files(self, folder: str | None = None) -> None:
        spec = self.read_spec()
        ensure_placeholder_image()
        ensure_demo_gif()
        if folder:
            out = Path(folder)
        else:
            # Toolbar sends command("generate") with no folder after WebView migration.
            initial = self.last_generated_dir or (ROOT / "build" / "generated")
            picked = pick_directory(title="选择生成目录", initialdir=initial)
            if picked is None:
                self.status.configure(text="已取消生成")
                return
            out = picked
        out.mkdir(parents=True, exist_ok=True)
        paths = generate(spec, out)
        lines = []
        for path in paths:
            state = "静态校验通过"
            if path.suffix in {".c", ".h", ".cpp"}:
                if verify_source(path) != 0:
                    state = "静态校验失败"
            lines.append(f"{path.name}: {state}")
        self.generation_view.delete("1.0", "end")
        self.generation_view.insert("1.0", "\n".join(lines))
        self.last_generated_dir = out
        self.status.configure(text="已生成文件")

    def _prepare_simulator_profile(self, spec: dict) -> tuple[dict[str, str], list[str]]:
        from lvgl_assets import convert_image_to_lvgl, image_symbol
        from lvgl_simulator import (
            DEFAULT_PREVIEW_BACKEND,
            bundled_runtime_directory,
            find_embedded_runtime,
            prepare_embedded_runtime,
        )

        def progress(message: str) -> None:
            self.status.configure(text=message)
            self._log(message)
            self._emit_ui()

        dest = bundled_runtime_directory()
        profile = find_embedded_runtime()
        status: list[str] = []
        if not profile:
            profile, status = prepare_embedded_runtime(dest, progress_callback=progress)
        else:
            status = ["使用已有模拟器运行时"]
        profile = dict(profile)
        profile["backend"] = DEFAULT_PREVIEW_BACKEND
        from lvgl_simulator import prepare_sdl2_runtime, sdl2_paths_at

        sdl = sdl2_paths_at(dest)
        if not sdl.get("sdl_dll"):
            sdl, sdl_status = prepare_sdl2_runtime(dest, progress_callback=progress)
            status.extend(sdl_status)
        else:
            status.append("sdl2: 已有缓存")
        profile.update(sdl)
        project = normalize_project(spec)
        assets = sorted({
            Path(str(widget.get("asset", ""))).name
            for page in project.get("pages") or []
            for widget in page.get("widgets") or []
            if widget.get("type") == "image" and widget.get("asset")
        })
        if assets:
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            ensure_placeholder_image()
            if any(str(asset).lower().endswith(".gif") for asset in assets):
                ensure_demo_gif()
            LVGL_ASSET_DIR.mkdir(parents=True, exist_ok=True)
            for asset in assets:
                convert_image_to_lvgl(IMAGE_DIR / asset, LVGL_ASSET_DIR, image_symbol(asset), 320)
            profile["assets_dir"] = str(LVGL_ASSET_DIR)
        return profile, status

    def start_lvgl_validation(self) -> None:
        import subprocess
        import threading

        from lvgl_simulator import configure_and_build, create_project

        if self._simulator_running():
            self.stop_lvgl_validation()
            return

        spec = self.read_spec()
        self._validation_armed = True
        request = self._run_controller.request(spec, run_after_build=True, reason="validate")
        self._preview_session.begin_rebuild("验证 LVGL")
        self.status.configure(text="正在准备 LVGL 模拟器…")

        def progress(message: str) -> None:
            self.status.configure(text=message)
            self._log(message)
            self._emit_ui()

        def worker() -> None:
            try:
                profile, status = self._prepare_simulator_profile(spec)
                for line in status:
                    self._log(line)
                if self._run_controller.current is not request:
                    return
                self._run_controller.stage = RunStage.BUILDING
                self.status.configure(text="正在构建 LVGL 模拟器…")
                self._emit_ui()
                output = self._run_controller.output_dir
                output.mkdir(parents=True, exist_ok=True)
                project = create_project(spec, output, profile)
                code, log = configure_and_build(
                    project,
                    profile,
                    cancel_event=self._run_controller._cancel_event,
                    progress_callback=progress,
                )
                if log:
                    self._log(log[-4000:])
                if self._run_controller.current is not request:
                    return
                if code != 0:
                    self._preview_session.fail_current("构建失败")
                    self._run_controller.stage = RunStage.FAILED
                    self.status.configure(text="LVGL 模拟器构建失败，见运行日志")
                    self._emit_ui()
                    return
                from lvgl_simulator import find_executable
                exe = find_executable(project)
                if exe is None or not exe.is_file():
                    self._preview_session.fail_current("未找到模拟器可执行文件")
                    self._run_controller.stage = RunStage.FAILED
                    self.status.configure(text="未找到 ui_lvgl_simulator.exe")
                    self._emit_ui()
                    return
                self._simulator_process = subprocess.Popen([str(exe)], cwd=str(exe.parent))
                self._watch_simulator_process(self._simulator_process)
                self._run_controller.stage = RunStage.RUNNING
                self._preview_session.state = "live"
                self.status.configure(text=f"LVGL 模拟器已启动: {exe.name}")
                self._log(f"已启动模拟器: {exe}")
            except Exception as exc:  # noqa: BLE001
                self._log(f"验证 LVGL 失败: {exc}", logging.ERROR)
                self._preview_session.fail_current(str(exc))
                self._run_controller.stage = RunStage.FAILED
                self.status.configure(text=f"验证 LVGL 失败: {exc}")
            self._emit_ui()

        threading.Thread(target=worker, daemon=True, name="lvgl-simulator").start()

    def stop_lvgl_validation(self) -> None:
        proc = self._simulator_process
        self._simulator_process = None
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._run_controller.cancel()
        self._validation_armed = False
        self._run_controller.stage = RunStage.IDLE
        self._preview_session.reset("stopped")
        self.status.configure(text="已停止 LVGL 模拟器")
        self._emit_ui()

    def _watch_simulator_process(self, process: Any) -> None:
        def loop() -> None:
            try:
                wait = getattr(process, "wait", None)
                if callable(wait):
                    wait()
            except Exception:
                return
            if self._simulator_process is process:
                self._reap_simulator_if_exited(emit=True)

        threading.Thread(target=loop, daemon=True, name="lvgl-simulator-watch").start()

    def _reap_simulator_if_exited(self, *, emit: bool = True) -> bool:
        proc = self._simulator_process
        if proc is None:
            return False
        poll = getattr(proc, "poll", None)
        if not callable(poll):
            return False
        code = poll()
        if code is None:
            return False
        self._simulator_process = None
        self._validation_armed = False
        if self._run_controller.stage in {RunStage.RUNNING, RunStage.STARTING, RunStage.STOPPING}:
            self._run_controller.stage = RunStage.IDLE
        self._preview_session.reset("stopped")
        if code in (0, None):
            self.status.configure(text="LVGL 模拟器窗口已关闭")
        else:
            self.status.configure(text=f"LVGL 模拟器已退出 ({code})")
        self._log(self.status.cget("text"))
        if emit:
            self._emit_ui()
        return True

    def _simulator_running(self) -> bool:
        self._reap_simulator_if_exited(emit=False)
        return self._simulator_process is not None and getattr(self._simulator_process, "poll", lambda: 0)() is None

    def _live_preview_matches(self, spec: dict) -> bool:
        return False

    def _send_live_geometry_pair(self, _widget: dict) -> bool:
        return False

    def _send_live_text(self, _widget: dict) -> bool:
        return False

    def _send_live_command(self, *_args: object, **_kwargs: object) -> bool:
        return False

    def _request_preview_run(self, *_args: object, **_kwargs: object) -> None:
        return None

    def _mark_ipc_stale_and_rebuild(self, reason: str) -> None:
        self._preview_session.mark_stale(reason)
        self._request_preview_run()

    def _widget_place_defaults(self, widget_type: str, spec: dict, asset: str | None = None) -> tuple[str, str, int, int]:
        screen = spec.get("screen", {"width": 320, "height": 240})
        defaults = {
            "label": ("label", "新文本", 120, 28),
            "button": ("button", "按钮", 120, 36),
            "slider": ("slider", "", 160, 24),
            "container": ("container", "", 160, 60),
            "custom_container": ("custom_container", "", 180, 80),
            "image": ("image", "", min(100, int(screen["width"])), min(80, int(screen["height"]))),
            "component": ("component", "", 120, 48),
            "switch": ("switch", "", 56, 32), "checkbox": ("checkbox", "选项", 110, 28),
            "bar": ("bar", "", 160, 16), "arc": ("arc", "", 72, 72),
            "dropdown": ("dropdown", "选项\n项目 2", 120, 36), "roller": ("roller", "项目 1\n项目 2", 100, 80),
            "textarea": ("textarea", "输入文本", 160, 56), "keyboard": ("keyboard", "", 240, 90),
            "list": ("list", "", 180, 120), "table": ("table", "", 180, 100), "tabview": ("tabview", "", 220, 140),
            "tileview": ("tileview", "", 220, 140), "chart": ("chart", "", 180, 110), "scale": ("scale", "", 160, 40),
            "meter": ("meter", "", 120, 120), "spinner": ("spinner", "", 40, 40), "led": ("led", "", 24, 24),
        }
        if widget_type not in defaults:
            raise ValueError(f"未知控件类型: {widget_type}")
        prefix, text, width, height = defaults[widget_type]
        if widget_type == "image":
            asset = self._place_asset_for(widget_type, asset)
            if not asset:
                raise ValueError("图片控件需要 asset")
        return prefix, text, width, height

    def _widget_type_caption(self, widget_type: str) -> str:
        return WIDGET_TYPE_LABELS.get(widget_type, widget_type)

    def _add_standard_widget(self, widget_type: str) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        screen = spec["screen"]
        asset = self._place_asset_for(widget_type)
        component = self._component_name_for(spec) if widget_type == "component" else None
        _prefix, _text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        parent = self._nest_parent_id(spec)
        if parent:
            siblings = [item for item in widgets if widget_parent_id(item) == parent]
            host = widgets_by_id(widgets).get(parent) or {}
            x = min(8 + ((len(siblings) % 3) * 12), max(0, int(host.get("width") or width) - width))
            y = min(8 + ((len(siblings) // 3) * 28), max(0, int(host.get("height") or height) - height))
        else:
            x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
            y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
        self._insert_placed_widget(widget_type, x, y, asset=asset, parent=parent, component=component)
        caption = self._widget_type_caption(widget_type)
        if parent:
            self.status.configure(text=f"已在 {parent} 中添加「{caption}」")
        else:
            self.status.configure(text=f"已添加「{caption}」；选中容器后再添加可成为子控件")

    def _arm_place(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        asset = self._place_asset_for(widget_type, asset)
        self._start_widget_placement(widget_type, asset)
        self.status.configure(text=f"点击画布放置「{self._widget_type_caption(widget_type)}」；Esc 取消")

    def _start_widget_placement(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            return
        self._place_tool = {"type": widget_type, "asset": self._place_asset_for(widget_type, asset)}

    def _cancel_widget_placement(self, silent: bool = False) -> None:
        self._place_tool = None
        self._place_hover = None
        if not silent:
            self.status.configure(text="已取消放置")

    def _resolve_place_parent(self, spec: dict, x: float, y: float, width: int, height: int):
        widgets = self._active_widgets(spec)
        host = self._deepest_container_at(widgets, x, y)
        if host:
            px, py = widget_abs_xy(host, widgets)
            rel_x = self._snap(int(round(x - px)))
            rel_y = self._snap(int(round(y - py)))
            return str(host.get("id")), rel_x, rel_y, px + rel_x, py + rel_y
        placed_x = max(0, min(int(spec["screen"]["width"]) - width, self._snap(int(round(x)))))
        placed_y = max(0, min(int(spec["screen"]["height"]) - height, self._snap(int(round(y)))))
        return None, placed_x, placed_y, placed_x, placed_y

    def _place_widget_at(self, x: float, y: float) -> None:
        tool = self._place_tool
        if not tool:
            return
        spec = self.read_spec()
        asset = self._place_asset_for(tool["type"], tool.get("asset"))
        component = self._component_name_for(spec) if tool["type"] == "component" else None
        _prefix, _text, width, height = self._widget_place_defaults(tool["type"], spec, asset)
        parent, placed_x, placed_y, _ax, _ay = self._resolve_place_parent(spec, x, y, width, height)
        self._insert_placed_widget(tool["type"], placed_x, placed_y, asset=asset, parent=parent, component=component)
        self._cancel_widget_placement(silent=True)

    def _insert_placed_widget(self, widget_type: str, x: int, y: int, asset: str | None = None, parent: str | None = None, component: str | None = None) -> None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        self._push_history()
        prefix, text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        existing = {str(item.get("id")) for item in widgets}
        index = 1
        widget_id = prefix
        while widget_id in existing:
            index += 1
            widget_id = f"{prefix}_{index}"
        widget = {"id": widget_id, "type": widget_type, "x": x, "y": y, "width": width, "height": height}
        if parent:
            widget["parent"] = parent
        if text:
            widget["text"] = text
        if widget_type == "image":
            widget["asset"] = english_asset_name(asset or "")
        if widget_type == "component":
            widget["component"] = component or ""
        widgets.append(widget)
        link_keyboard_and_textarea(widgets, widget)
        validate_spec(spec)
        self.selected_widget = widget_id
        self.selected_ids = [widget_id]
        self.selected_image_widget = widget_id if widget_type == "image" else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _delete_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self.selected_widget:
            return "break" if self.run_mode else None
        spec = self.read_spec()
        self._push_history()
        drop = descendant_ids(str(self.selected_widget), self._active_widgets(spec))
        if is_project_spec(spec):
            page = next(item for item in spec["pages"] if item.get("name") == self.current_page)
            page["widgets"] = [item for item in page.get("widgets", []) if str(item.get("id")) not in drop]
        else:
            spec["widgets"] = [item for item in spec["widgets"] if str(item.get("id")) not in drop]
        self.selected_widget = None
        self.selected_ids = []
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _copy_selected(self, event: Any | None = None) -> str | None:
        spec = self.read_spec()
        selected = self._selected_widgets(spec)
        if not selected:
            return None
        widgets = self._active_widgets(spec)
        roots = [item for item in selected if widget_parent_id(item) not in {str(node.get("id")) for node in selected}]
        ids: set[str] = set()
        for root in roots:
            ids.update(descendant_ids(str(root.get("id")), widgets))
        self._clipboard_widgets = [copy.deepcopy(item) for item in widgets if str(item.get("id")) in ids]
        return "break"

    def _paste_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self._clipboard_widgets:
            return None
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        self._push_history()
        existing = {str(item.get("id")) for item in widgets}
        mapping: dict[str, str] = {}
        for item in self._clipboard_widgets:
            old = str(item["id"])
            candidate = old + "_copy"
            n = 2
            while candidate in existing or candidate in mapping.values():
                candidate = f"{old}_copy_{n}"
                n += 1
            mapping[old] = candidate
        copies = []
        for item in self._clipboard_widgets:
            duplicate = copy.deepcopy(item)
            old = str(duplicate["id"])
            duplicate["id"] = mapping[old]
            parent = widget_parent_id(duplicate)
            if parent in mapping:
                duplicate["parent"] = mapping[parent]
            elif parent:
                duplicate.pop("parent", None)
            if parent not in mapping:
                duplicate["x"] = int(duplicate.get("x", 0)) + 8
                duplicate["y"] = int(duplicate.get("y", 0)) + 8
            target = duplicate.get("target")
            if isinstance(target, str) and target in mapping:
                duplicate["target"] = mapping[target]
            copies.append(duplicate)
        widgets.extend(copies)
        for item in copies:
            link_keyboard_and_textarea(widgets, item)
        validate_spec(spec)
        self.selected_ids = [mapping[str(item["id"])] for item in self._clipboard_widgets if widget_parent_id(item) not in mapping]
        self.selected_widget = self.selected_ids[-1] if self.selected_ids else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _group_selected(self, _event: Any | None = None) -> str | None:
        spec = self.read_spec()
        widgets = self._selected_widgets(spec)
        if len(widgets) < 2:
            raise ValueError("组合至少需要选择两个控件")
        all_widgets = self._active_widgets(spec)
        roots = [item for item in widgets if not any(
            str(item.get("id")) in descendant_ids(str(other.get("id")), all_widgets) - {str(other.get("id"))} for other in widgets
        )]
        parent_ids = {widget_parent_id(item) for item in roots}
        if len(parent_ids) != 1:
            raise ValueError("组合的控件必须位于同一父容器")
        bounds = [(widget_abs_xy(item, all_widgets), int(item.get("width", 0)), int(item.get("height", 0))) for item in roots]
        left = min(x for (x, _y), _w, _h in bounds)
        top = min(y for (_x, y), _w, _h in bounds)
        right = max(x + w for (x, _y), w, _h in bounds)
        bottom = max(y + h for (_x, y), _w, h in bounds)
        existing = {str(item.get("id")) for item in all_widgets}
        index = 1
        group_id = "group"
        while group_id in existing:
            index += 1
            group_id = f"group_{index}"
        self._push_history()
        group = {"id": group_id, "type": "container", "x": left, "y": top, "width": right - left, "height": bottom - top}
        parent = parent_ids.pop()
        if parent:
            group["parent"] = parent
        all_widgets.append(group)
        for item in roots:
            self._set_parent_keeping_abs(item, all_widgets, group_id)
        validate_spec(spec)
        self.selected_widget = group_id
        self.selected_ids = [group_id]
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _ungroup_selected(self, _event: Any | None = None) -> str | None:
        spec = self.read_spec()
        all_widgets = self._active_widgets(spec)
        group = next(item for item in all_widgets if item.get("id") == self.selected_widget)
        if group.get("type") != "container":
            raise ValueError("请选择容器")
        children = [item for item in all_widgets if widget_parent_id(item) == str(group.get("id"))]
        if not children:
            raise ValueError("该容器没有直接子控件")
        self._push_history()
        parent = widget_parent_id(group) or None
        for child in children:
            self._set_parent_keeping_abs(child, all_widgets, parent)
        all_widgets.remove(group)
        validate_spec(spec)
        self.selected_ids = [str(item["id"]) for item in children]
        self.selected_widget = self.selected_ids[-1]
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _reorder_sibling(self, to_front: bool) -> None:
        if self.run_mode or not self.selected_widget:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        widget = next(item for item in widgets if item.get("id") == self.selected_widget)
        parent = widget_parent_id(widget)
        self._push_history()
        widgets.remove(widget)
        indexes = [index for index, item in enumerate(widgets) if widget_parent_id(item) == parent]
        insert_at = (indexes[-1] + 1 if indexes else len(widgets)) if to_front else (indexes[0] if indexes else 0)
        widgets.insert(insert_at, widget)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def nudge(self, keysym: str, state: int = 0) -> str | None:
        event = type("Event", (), {"keysym": keysym, "state": state, "widget": self.canvas})()
        return self._nudge_selected(event)

    def _nudge_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or event is None or not (self.selected_ids or self.selected_widget):
            return "break" if self.run_mode else None
        if getattr(event.widget, "winfo_class", lambda: "")() in {"Text", "Entry", "TEntry", "TCombobox", "Combobox"}:
            return None
        delta = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(event.keysym)
        if delta is None:
            return None
        # 方向键 1px；Shift×10；启用网格时按网格步长。
        step = self._grid_size() if self.grid_enabled.get() else 1
        if int(getattr(event, "state", 0)) & 0x0001:
            step *= 10
        dx, dy = delta[0] * step, delta[1] * step
        spec = self.read_spec()
        movers = self._selected_widgets(spec)
        if not movers:
            return None
        by_id = widgets_by_id(self._active_widgets(spec))
        absolute_movers = []
        for widget in movers:
            parent = by_id.get(str(widget_parent_id(widget) or ""))
            parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
            if str(parent_layout.get("type") or "absolute") in {"flex", "grid"}:
                continue
            absolute_movers.append(widget)
        if not absolute_movers:
            self.status.configure(text="Flex/Grid 子控件请用拖动重排，不能用方向键改绝对坐标")
            return "break"
        movers = absolute_movers
        now = time.monotonic()
        stamp = getattr(self, "_nudge_stamp", None)
        if stamp is None or now - stamp > 0.4:
            self._push_history()
        self._nudge_stamp = now
        widgets = self._active_widgets(spec)
        for widget in movers:
            ax, ay = widget_abs_xy(widget, widgets)
            self._set_abs_xy(widget, widgets, ax + dx, ay + dy)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _apply_canvas_geometry_intent(self, intent: dict) -> None:
        widget_id = str(intent.get("id") or "")
        if not widget_id:
            return
        self._push_history()
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        if widget is None:
            return
        kind = str(intent.get("type"))
        parent = by_id.get(str(widget_parent_id(widget) or ""))
        parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
        layout_managed = str(parent_layout.get("type") or "absolute") in {"flex", "grid"}
        if kind == "move":
            if layout_managed:
                self.status.configure(text="Flex/Grid 子控件请用拖动重排，不能写绝对坐标")
                return
            abs_x = int(intent.get("x", widget.get("x", 0)))
            abs_y = int(intent.get("y", widget.get("y", 0)))
            cx = abs_x + max(1, int(widget.get("width") or 1)) / 2
            cy = abs_y + max(1, int(widget.get("height") or 1)) / 2
            exclude = descendant_ids(widget_id, widgets)
            host = self._deepest_container_at(widgets, cx, cy, exclude=exclude)
            new_parent = str(host.get("id")) if host else None
            if new_parent:
                widget["parent"] = new_parent
            else:
                widget.pop("parent", None)
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            self._set_abs_xy(widget, widgets, abs_x, abs_y)
        else:
            if layout_managed:
                self.status.configure(text="Flex/Grid 子控件尺寸由布局管理")
                return
            if "x" in intent or "y" in intent:
                abs_x = int(intent.get("x", widget.get("x", 0)))
                abs_y = int(intent.get("y", widget.get("y", 0)))
                self._set_abs_xy(widget, widgets, abs_x, abs_y)
            widget["width"] = max(1, int(intent.get("width", widget.get("width", 1))))
            widget["height"] = max(1, int(intent.get("height", widget.get("height", 1))))
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _apply_canvas_move_many(self, intent: dict[str, Any]) -> None:
        """一次手势提交多控件移动，只生成一个 revision 和一个撤销记录。"""
        items = [item for item in (intent.get("items") or []) if isinstance(item, dict) and item.get("id")]
        if not items:
            return
        self._push_history()
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        for item in items:
            widget = by_id.get(str(item.get("id")))
            if widget is None:
                continue
            abs_x = int(item.get("x", widget.get("x", 0)))
            abs_y = int(item.get("y", widget.get("y", 0)))
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            self._set_abs_xy(widget, widgets, abs_x, abs_y)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _apply_canvas_layout_move(self, intent: dict[str, Any]) -> None:
        """Flex 通过顺序移动，Grid 通过交换 cell；不写入伪造的绝对坐标。"""
        widget_id = str(intent.get("id") or "")
        target_id = str(intent.get("target_id") or "")
        if not widget_id or not target_id or widget_id == target_id:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        target = by_id.get(target_id)
        if widget is None or target is None or widget_parent_id(widget) != widget_parent_id(target):
            return
        self._push_history()
        layout = str(intent.get("layout") or "")
        if layout == "grid":
            old_cell = copy.deepcopy(widget.get("grid"))
            target_cell = copy.deepcopy(target.get("grid"))
            if target_cell is not None:
                widget["grid"] = target_cell
            else:
                widget.pop("grid", None)
            if old_cell is not None:
                target["grid"] = old_cell
            else:
                target.pop("grid", None)
        else:
            moving_index = widgets.index(widget)
            target_index = widgets.index(target)
            widgets.pop(moving_index)
            if moving_index < target_index:
                target_index -= 1
            widgets.insert(target_index, widget)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _run_widget_is_on(self, widget: dict) -> bool:
        if "checked" in widget:
            return bool(widget.get("checked"))
        try:
            return float(widget.get("value") or 0) >= 1
        except (TypeError, ValueError):
            return False

    def _apply_run_key(self, keyboard_id: str, key: str) -> None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        keyboard = next((item for item in widgets if item.get("id") == keyboard_id), None)
        if not keyboard or keyboard.get("type") != "keyboard":
            return
        textarea = textarea_for_keyboard(widgets, keyboard, self._run_focus_id)
        if not textarea:
            return
        text = str(textarea.get("text") or "")
        if key in {"bksp", "backspace"}:
            text = text[:-1]
        elif key in {"space", " "}:
            text += " "
        elif key in {"ok", "enter", "ready"}:
            self._run_focus_id = None
        else:
            text += key
        self._push_history()
        textarea["text"] = text
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _apply_run_toggle(self, widget: dict) -> bool:
        wtype = str(widget.get("type") or "")
        if wtype not in {"switch", "checkbox", "led"}:
            return False
        on = not self._run_widget_is_on(widget)
        widget["checked"] = on
        if wtype in {"switch", "led"} or "value" in widget:
            widget["value"] = 1 if on else 0
        return True

    def _apply_run_value(self, widget_id: str, value: int) -> None:
        spec = self.read_spec()
        widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
        widget["value"] = value
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _apply_run_value_at(self, event: Any, *, commit: bool) -> None:
        state = self._drag_state
        if not state or state.get("mode") != "run_value":
            return
        spec = state["spec"]
        widgets = self._active_widgets(spec)
        widget = next(item for item in widgets if item.get("id") == state["id"])
        scale, ox, oy = self._canvas_transform
        ax, ay = widget_abs_xy(widget, widgets)
        width, height = self._layout_widget_size(widget, widgets)
        local_x = (event.x - ox) / max(scale, 0.001) - ax
        min_v = float(widget.get("min_value") or 0)
        max_v = float(widget.get("max_value") or 100)
        ratio = max(0.0, min(1.0, local_x / max(float(width), 1.0)))
        value = int(round(min_v + ratio * (max_v - min_v)))
        widget["value"] = value
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _runtime_page_widgets(self, spec: dict) -> list:
        """运行态事件始终解析当前页面控件，不受组件定义编辑作用域影响。"""
        if is_project_spec(spec):
            for page in spec.get("pages") or []:
                if isinstance(page, dict) and page.get("name") == self.current_page:
                    return list(page.get("widgets") or [])
            pages = [page for page in (spec.get("pages") or []) if isinstance(page, dict)]
            return list((pages[0].get("widgets") if pages else []) or [])
        return list(spec.get("widgets") or [])

    def _run_canvas_action(self, widget_id: str | None) -> None:
        if not widget_id:
            return
        now = time.monotonic()
        last_id = getattr(self, "_last_runtime_click_id", None)
        if widget_id == last_id and now - self._last_runtime_click < 0.2:
            return
        self._last_runtime_click = now
        self._last_runtime_click_id = widget_id
        project = normalize_project(self.read_spec())
        widgets = self._runtime_page_widgets(project)
        widget = next((item for item in widgets if item.get("id") == widget_id), None)
        if widget is None:
            self.status.configure(text=f"运行态未找到控件: {widget_id}")
            return
        if str(widget.get("type") or "") == "textarea":
            self._run_focus_id = widget_id
            self.render_preview(project)
            return
        if str(widget.get("type") or "") == "keyboard":
            return
        if str(widget.get("type") or "") in {"switch", "checkbox", "led"}:
            self._push_history()
            project = normalize_project(self.read_spec())
            widgets = self._runtime_page_widgets(project)
            widget = next(item for item in widgets if item.get("id") == widget_id)
            self._apply_run_toggle(widget)
            self._write_spec_to_editor(project)
            self.render_preview(project)
            events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
            event = events.get("clicked") or events.get("value_changed") or {}
        else:
            events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
            event = events.get("clicked") or events.get("value_changed") or {}
        if not isinstance(event, dict):
            event = {}
        if event.get("action") == "navigate":
            target = str(event.get("page") or "").strip()
            page_names = [str(page.get("name")) for page in project.get("pages") or []]
            if target and target in page_names:
                self._runtime_history.append(self.current_page)
                self.current_page = target
                self.selected_widget = None
                self.selected_ids = []
                self.status.configure(text=f"已跳转到页面 {target}")
                self.render_preview(project)
            else:
                self.status.configure(text=f"跳转失败：页面不存在 {target or '(空)'}")
            return
        if event.get("action") == "back":
            target = self._runtime_history.pop() if self._runtime_history else project.get("initial_page")
            if target and target != self.current_page:
                self.current_page = target
                self.selected_widget = None
                self.selected_ids = []
                self.status.configure(text=f"已返回页面 {target}")
                self.render_preview(project)

    def _run_canvas_press(self, event: Any, widget_id: str | None) -> None:
        if not self.run_mode or not widget_id:
            return
        spec = self.read_spec()
        widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
        wtype = str(widget.get("type") or "")
        if wtype in {"slider", "arc"}:
            self._push_history()
            self._drag_state = {"id": widget_id, "mode": "run_value", "spec": spec, "history_saved": True}
            self._apply_run_value_at(event, commit=False)
            return
        self._run_canvas_action(widget_id)

    def _canvas_double_click(self, _event: Any) -> str:
        if self.run_mode:
            return "break"
        return "break"

    def _canvas_press(self, event: Any) -> None:
        if self.run_mode:
            return
        additive = bool(int(getattr(event, "state", 0)) & 1)
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        hit = None
        for widget in reversed(list(ordered_widgets(widgets))):
            ax, ay = widget_abs_xy(widget, widgets)
            w, h = self._layout_widget_size(widget, widgets)
            if ax <= event.x <= ax + w and ay <= event.y <= ay + h:
                hit = str(widget.get("id"))
                break
        if hit:
            if additive and hit not in self.selected_ids:
                self.selected_ids.append(hit)
            else:
                self.selected_ids = [hit]
            self.selected_widget = hit

    def _canvas_widget_at_pointer(self, event: Any) -> str | None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        scale, ox, oy = self._canvas_transform
        x = (event.x - ox) / max(scale, 0.001)
        y = (event.y - oy) / max(scale, 0.001)
        for widget in reversed(list(ordered_widgets(widgets))):
            ax, ay = widget_abs_xy(widget, widgets)
            w, h = float(widget.get("width") or 0), float(widget.get("height") or 0)
            if ax <= x <= ax + w and ay <= y <= ay + h:
                return str(widget.get("id"))
        return None

    def _begin_inline_text_edit(self, widget: dict) -> None:
        self._inline_edit = {"id": widget.get("id"), "entry": DummyEntry(str(widget.get("text") or ""))}

    def _close_inline_text_edit(self, commit: bool = True) -> None:
        if not self._inline_edit:
            return
        if commit:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == self._inline_edit["id"])
            widget["text"] = self._inline_edit["entry"].get()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
        self._inline_edit = None

    def _layout_alignment_report(self, actual: Any, spec: dict) -> tuple[list[dict], dict]:
        if Image is None:
            return [], {"matched": 0}
        image = actual.convert("RGB")
        width, height = image.size
        pixels = image.load()
        widgets = self._active_widgets(spec)

        def box_of(widget: dict):
            clip = self._widget_clip_rect(widget, widgets)
            if clip is None:
                return None
            return (max(0, int(clip[0])), max(0, int(clip[1])), min(width, int(clip[2])), min(height, int(clip[3])))

        boxes = {str(item.get("id", "")): box_of(item) for item in widgets}
        samples = []
        step = max(1, min(width, height) // 20)
        for y in range(0, height, step):
            for x in range(0, width, step):
                if not any(box and box[0] <= x < box[2] and box[1] <= y < box[3] for box in boxes.values()):
                    samples.append(pixels[x, y])
        if not samples:
            samples = [pixels[0, 0]]
        background = tuple(sum(sample[channel] for sample in samples) // len(samples) for channel in range(3))

        def is_content(pixel: tuple) -> bool:
            return max(abs(pixel[channel] - background[channel]) for channel in range(3)) > 28

        findings = []
        matched = 0
        for wid, box in boxes.items():
            if not box:
                continue
            left, top, right, bottom = box
            content_rows = [y for y in range(top, bottom) if any(is_content(pixels[x, y]) for x in range(left, right, max(1, (right - left) // 8)))]
            if not content_rows:
                findings.append({"id": wid, "type": "布局偏移"})
                continue
            expected_mid = (top + bottom) / 2
            actual_mid = (content_rows[0] + content_rows[-1]) / 2
            if abs(actual_mid - expected_mid) > 8:
                findings.append({"id": wid, "type": "布局偏移"})
            else:
                matched += 1
        return findings, {"matched": matched}

    @staticmethod
    def _image_has_visible_pixels(image: object) -> bool:
        return image_has_visible_pixels(image)

    def _canvas_drag(self, _event: Any) -> None:
        return None

    def withdraw(self) -> None:
        return None

    def update(self) -> None:
        return None

    def update_idletasks(self) -> None:
        return None

    def destroy(self) -> None:
        return None

    def winfo_exists(self) -> bool:
        return True

    def after(self, _ms: int, callback=None) -> None:  # noqa: ANN001
        if callback:
            callback()

    def after_cancel(self, *_args: object) -> None:
        return None

    def bind_all(self, *_args: object, **_kwargs: object) -> None:
        return None

    def mainloop(self) -> None:
        from ui_editor import run_editor

        run_editor(self)
