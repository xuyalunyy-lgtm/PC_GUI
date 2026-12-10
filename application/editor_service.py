#!/usr/bin/env python3
"""Tk-free editor session: document, undo, canvas intents, run mode, generate."""
from __future__ import annotations

import copy
import json
import logging
import math
import re
import threading
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from application.design_review import DesignReview
from application.project_settings import ProjectSettings
from application.runtime_preview import RuntimePreview
from application.inspector_ops import InspectorOps
from application.project_io import ProjectIO
from application.editor_host import EditorHost
from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS, project_target
from application.project_assets import legacy_candidates
from application.project_changes import apply_change, plan_prevalidated_change
from application.scenario_session import ScenarioRuntime, ScenarioSession
from application.canvas_bridge import CanvasBridge, CanvasState
from application.canvas_scene import page_background
from application.project_starters import starter_choices
from codegen.names import CNameRegistry
from domain.data_contract import bindable_properties, contract_projection, migrate_project_to_v2
from application.data_binding_workflow import preflight_data_binding
from domain.generation import resolve_generation_target
from domain.presentation import color_ref
from domain.widget_content import DEFAULT_SAMPLES
from application.dsl_patch import diff_docs
from infrastructure.project_assets import ProjectAssets, normalize_asset_name
from infrastructure.paths import PREVIEW_DIR
from application.dummy_ui import (
    DummyBool,
    DummyCanvas,
    DummyEntry,
    DummyList,
    DummyNotebook,
    DummyStatus,
    DummyText,
    DummyVar,
)
from application.document_lifecycle import (
    RecoveryStore,
    atomic_write_text,
    canonical_dsl_text,
)
from application.editor_capabilities import (
    CAPABILITY_CATALOG_VERSION,
    editable_property_names,
    get_capability_catalog,
    property_support,
    widget_capability,
)
from application.editor_state import (
    EditorWorkspaceState,
    LazyEditorTextView,
    ScreenDimView,
    StatusTextView,
)
from application.editor_core import (
    CONTROL_GALLERY_EXAMPLE,
    EXAMPLE,
    LANGUAGE_PAIRS,
    LOG_PATH,
    PAGE_PARENT_LABEL,
    PreviewSession,
    ProjectDocument,
    PLACEHOLDER_IMAGE_NAME,
    SETTINGS_PATH,
    WIDGET_TYPE_GROUPS,
    WIDGET_TYPE_LABELS,
    aligned_widget_xy,
    configure_runtime_log,
    empty_project,
    image_has_visible_pixels,
    localized_text,
)
from application.project_diagnostics import diagnose_project, diagnose_project_incremental, issues_to_ui
from application.runtime_data import RuntimeDataSession
from application.runtime_commands import RuntimeCommandSession
from infrastructure.lvgl_simulator import lvgl_structure_key
from application.run_pipeline import RunController
from domain.lvgl_themes import (
    active_theme_id,
    apply_theme_to_spec,
    apply_theme_to_widget,
    build_composite_template,
    composite_templates_catalog,
    get_theme_preset,
    theme_presets_catalog,
)
from domain.project import (
    CONTAINER_TYPES,
    descendant_ids,
    external_control_properties,
    is_project_spec,
    link_keyboard_and_textarea,
    normalize_project,
    ordered_widgets,
    validate_spec,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)
from codegen.api import generate, lvgl_code

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
    ImageDraw = None
    ImageTk = None


Outbound = Callable[[dict[str, Any]], None]
_RESULT_ONLY_COMMANDS = {"request_code", "preflight_export", "preview_design_review", "discard_design_review", "get_route_history",
                         "get_translations", "export_translations", "resource_report", "preview_ai_patch", "preview_offline_draft", "get_focus_group"}


class EditorService(RuntimePreview, InspectorOps, ProjectIO, ProjectSettings):
    """In-memory editor used by the WebView sidecar and unit tests."""

    def __init__(self) -> None:
        self.logger = configure_runtime_log()
        # The HTTP fallback uses ThreadingHTTPServer, so commands and canvas
        # intents can arrive concurrently.  Serialize document/history/UI
        # mutations while retaining re-entrancy for command -> ui_state calls.
        self._command_lock = threading.RLock()
        self._document = ProjectDocument(empty_project())
        self._document_open_revision = self._document.revision
        self._canvas_locale = ""
        self._locale_cache = None
        self._route_motion = None
        self._ai_draft = None
        self._design_review: tuple[str, int, str, DesignReview] | None = None
        self._preview_session = PreviewSession()
        self._canvas_bridge = CanvasBridge()
        self._canvas_bridge.on_intent = self._on_canvas_intent
        self._canvas_bridge.on_outbound = self._on_bridge_outbound
        self._canvas_host: EditorHost | None = None
        self._on_ui: Outbound | None = None
        self._run_controller = RunController(PREVIEW_DIR)
        self._simulator_build_lock = threading.Lock()
        self._simulator_process = None
        self._validation_armed = False
        self._simulator_structure_key = ""
        self._history: list[tuple] = []
        self._redo_history: list[tuple] = []
        self._history_suspended = False
        self._active_widget_cache_key: tuple | None = None
        self._active_widget_cache: list[dict] = []
        self._active_widget_by_id: dict[str, dict] = {}
        self._active_widget_children: dict[str, list[dict]] = {}
        self._clipboard_widgets: list[dict] = []
        self._editor_state: dict[str, dict] = {}
        self._place_tool: dict | None = None
        self._place_hover = None
        self._inline_edit = None
        self._drag_state = None
        self._json_sync_guard = False
        self._dirty = False
        self._document_path: Path | None = None
        self._saved_fingerprint = ""
        self._disk_fingerprint: str | None = None
        self._dsl_draft: str | None = None
        self._desktop_file_io = True
        self._launch_mode = "desktop"
        self._runtime_metrics_lock = threading.Lock()
        self._runtime_samples: dict[str, list[float]] = {
            "command_ms": [], "projection_ms": [], "diagnostic_ms": [], "preview_compile_ms": [],
        }
        self._recovery = RecoveryStore()
        self._resources = ProjectAssets(self._recovery.asset_workspace(uuid.uuid4().hex))
        self._recovery_prompt: list[dict[str, Any]] | None = None
        self._last_command_result: dict[str, Any] | None = None
        # File generation can include diagnostics, asset materialization and
        # many atomic writes.  Keep it off the WebView message thread so a
        # click never makes the canvas stop painting while the export runs.
        self._generate_thread: threading.Thread | None = None
        self._code_request_seq = 0
        self._closing = False
        self._last_ui_projection: dict[str, Any] | None = None
        self._ui_projection_sequence = 0
        self._last_bridge_scene: dict[str, Any] | None = None
        self._published_canvas_options: dict[str, Any] | None = None
        self._last_change_set: dict[str, Any] | None = None
        self._last_transaction: dict[str, Any] | None = None
        self._ui_analysis_spec: dict[str, Any] | None = None
        self._ui_analysis_timer: threading.Timer | None = None
        self._ui_analysis_running = False
        self._ui_contract_cache: tuple[dict, dict] | None = None
        self._ui_widget_rows: tuple[list, list[dict]] | None = None
        self._close_request_id: str | None = None
        self._close_snapshot: tuple[ProjectDocument, int] | None = None
        self._preview_job = None
        self._preview_compile_lock = threading.Lock()
        self._preview_cache_lock = threading.RLock()
        self._preview_compile_state_lock = threading.Lock()
        # A document revision alone is not enough to identify a PreviewProgram:
        # Run mode changes controls without changing the DSL revision.
        self._preview_compile_pending = None
        self._previous_design_frame = None
        self._preview_compile_timer: threading.Timer | None = None
        self._preview_compile_thread: threading.Thread | None = None
        self._auto_rebuild_job = None
        self._nudge_stamp = None
        self._runtime_history: list[str] = []
        self._run_focus_id: str | None = None
        # Run-mode values deliberately live outside the editable DSL.  A
        # PreviewProgram may be rebuilt many times while the user is trying a
        # flow; rebuilding must not reset controls to the document defaults or
        # turn a simulator interaction into a saved design edit.
        self._runtime_page_state: dict[str, dict[str, dict[str, Any]]] = {}
        # Component children need an instance-qualified runtime snapshot;
        # storing it separately keeps component definitions immutable and
        # prevents two instances from sharing interaction state.
        self._runtime_component_state: dict[str, dict[str, Any]] = {}
        self._runtime_state_revision = 0
        self._run_epoch = 0
        self._run_input_sequence = 0
        self._runtime_data = RuntimeDataSession()
        self._runtime_data.configure(self._document.spec, preserve=False)
        self._runtime_commands = RuntimeCommandSession()
        self._runtime_commands.configure(self._document.spec, preserve=False)
        self._runtime_timeout_lock = threading.Lock()
        self._runtime_timeout_timer: threading.Timer | None = None
        self._scenario_session = ScenarioSession(ScenarioRuntime(
            project=lambda: self._document.spec,
            current_page=lambda: str(self.current_page or ""),
            is_running=lambda: self.run_mode,
            enter_run_mode=lambda: self._set_run_mode(True),
            checkpoint=self._scenario_checkpoint,
            begin_replay=self._begin_scenario_replay,
            restore_runtime=self._restore_scenario_runtime,
            apply_action=self._apply_scenario_action,
            refresh=self._refresh_scenario_runtime,
        ))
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
            "layout_version": 2,
            "theme": "dark",
            "left_width": 240,
            "right_width": 300,
            "left_collapsed": False,
            "right_collapsed": False,
            "zoom": 100,
            "zoom_mode": "fit",
            "drawer_open": False,
            "drawer_panel": "issues",
            "drawer_height": 240,
            "page_panel_height": 260,
            "page_panel_collapsed": False,
            "show_welcome": True,
        }
        self.last_generated_dir: Path | None = None
        self.recent_projects: list[str] = []
        self.project_export_settings: dict[str, dict[str, Any]] = {}
        self._session_export_settings: dict[str, Any] = {}
        self._load_workspace_settings()
        self.selected_ids: list[str] = []
        self.selected_widget: str | None = None
        self.selected_image_widget: str | None = None
        # 组件定义编辑作用域：进入后 _active_widgets 指向组件内部，与页面实例隔离。
        self._edit_scope: dict[str, Any] | None = None
        self.current_page: str | None = "main"
        self._runtime_data.set_active_page(self._document.spec, self.current_page)
        self.run_mode = False
        self.language_var = DummyVar("中文")
        self.mode_var = DummyVar("设计模式")
        self.framework_var = DummyVar("lvgl")
        self.target_version_var = DummyVar(f"LVGL {DEFAULT_RELEASE}")
        self.grid_enabled = DummyBool(True)
        self.grid_size_var = DummyVar("8")
        self._state = EditorWorkspaceState()
        self._saved_spec: dict[str, Any] | None = None
        self.screen_width = ScreenDimView(self._state, "screen_width")
        self.screen_height = ScreenDimView(self._state, "screen_height")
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
        self.editor = LazyEditorTextView(lambda: self._document.spec)
        self.log_view = DummyText()
        self.generation_view = DummyText()
        self.resources_view = DummyText()
        self.preview = DummyCanvas()
        self.status = StatusTextView(self._state, "status_text")
        self.preview_state_label = StatusTextView(self._state, "preview_badge_text")
        self.widget_list = DummyList()
        self.page_list = DummyList()
        self.left_notebook = DummyNotebook()
        self.advanced_tabs = DummyNotebook()
        self.code_tab = "code"
        self.widget_tab = "widget"
        self.inspector_hint = DummyEntry()
        self.widget_list_hint = StatusTextView(self._state, "widget_list_hint_text")
        self.chrome_summary = StatusTextView(self._state, "chrome_summary_text")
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
            self._load_text(gallery.read_text(encoding="utf-8"), path=None, mark_saved=True)
        else:
            self._write_spec_to_editor(empty_project(), mark_dirty=False)
            self._capture_save_baseline(path=None)
        self._recovery_prompt = self._recovery.list_recoverable_sessions()
        self.mode_var.trace_add("write", lambda *_args: self._mode_changed())

    def _set_status(self, text: str) -> str:
        msg = str(text)
        state = getattr(self, "_state", None)
        if state is not None:
            state.status_text = msg
        else:
            status_widget = getattr(self, "status", None)
            if status_widget is not None:
                status_widget.configure(text=msg)
        return msg

    def _status_text(self) -> str:
        state = getattr(self, "_state", None)
        if state is not None:
            return state.status_text
        status = getattr(self, "status", None)
        return str(status.cget("text")) if status is not None else ""

    def _sync_screen_state(self, spec: dict[str, Any] | None = None) -> tuple[int, int]:
        source = spec if isinstance(spec, dict) else self._document.spec
        state = getattr(self, "_state", None)
        if state is not None:
            return state.sync_screen(source)
        screen = source.get("screen") if isinstance(source, dict) and isinstance(source.get("screen"), dict) else {}
        return int(screen.get("width", 320)), int(screen.get("height", 240))

    def _screen_size(self, spec: dict[str, Any] | None = None) -> tuple[int, int]:
        source = spec if isinstance(spec, dict) else self._document.spec
        screen = source.get("screen") if isinstance(source, dict) and isinstance(source.get("screen"), dict) else {}
        try:
            w = int(screen.get("width", 0))
            h = int(screen.get("height", 0))
            if w > 0 and h > 0:
                return w, h
        except (TypeError, ValueError):
            pass
        state = getattr(self, "_state", None)
        if state is not None:
            return state.screen_width, state.screen_height
        return 320, 240

    def _set_screen_editable(self, editable: bool) -> None:
        state = getattr(self, "_state", None)
        if state is not None:
            state.screen_editable = bool(editable)

    def bind_ui(self, on_ui: Outbound) -> None:
        self._on_ui = on_ui

    def attach_host(self, host: EditorHost) -> None:
        """Connect transport output without exposing bridge/session internals."""
        self._canvas_host = host
        self._published_canvas_options = None
        host.set_project_assets(self._resources)
        self._canvas_bridge.on_outbound = self._on_bridge_outbound
        self.bind_ui(host.post_json)
        self._ensure_preview_font_mount()

    def publish_ui_state(self, *, force_full: bool = True) -> None:
        with self._command_lock:
            if self._canvas_host is not None:
                state = self.ui_state(include_scene=False, include_code=False)
                self._canvas_host.post_json(self.format_ui_message(state, force_full=force_full))

    def handle_host_state(self, state: str, detail: str) -> None:
        mapped = {
            "ready": CanvasState.READY,
            "loading": CanvasState.LOADING,
            "unavailable": CanvasState.UNAVAILABLE,
        }.get(state, CanvasState.LOADING)
        self._canvas_bridge.set_state(mapped, detail)
        self._on_canvas_state(mapped, detail)
        self.publish_ui_state()

    def handle_host_message(self, message: dict[str, Any]) -> None:
        """Dispatch decoded host messages and preserve their wire responses."""
        host = self._canvas_host
        if host is None:
            raise RuntimeError("Attach an editor host before dispatching messages")
        kind = str(message.get("type") or "")
        if kind == "command":
            if message.get("name") in {"preview_ai_patch", "preview_offline_draft"}:
                def generate_draft():
                    response = self.handle_command(message, for_host=True)
                    host.post_json({"type": "command_result", "result": response["result"]})
                threading.Thread(target=generate_draft, name="local-design-proposal", daemon=True).start()
                return
            if message.get("name") == "request_code":
                result = self.handle_command(message, for_host=True)
                if not result.get("_defer_command_result"):
                    host.post_json({"type": "command_result", "result": result.get("result") or {}})
                return
            # Dispatch and enqueue the initial response before a fast export
            # worker can enqueue its terminal response for the same request.
            with self._command_lock:
                name = str(message.get("name") or "")
                result = self.handle_command(message, for_host=True)
                if name in _RESULT_ONLY_COMMANDS:
                    host.post_json({"type": "command_result", "result": result.get("result") or {}})
                    return
                state = result.get("state") or self.ui_state(include_scene=False, include_code=False)
                if "options" in state:
                    self._post_canvas_options(state["options"])
                cmd_result = result.get("result") or {}
                if isinstance(cmd_result, dict) and cmd_result.get("request_id") is not None:
                    host.post_json({"type": "command_result", "result": cmd_result})
                host.post_json(self.format_ui_message(state))
                if cmd_result.get("allow") and name in {"request_close", "confirm_close"}:
                    host.post_json({
                        "type": "host_control", "name": "allow_close",
                        "request_id": cmd_result["close_request_id"],
                    })
            return
        if kind in {"request_ui_sync", "ready", "request_full_sync"}:
            with self._command_lock:
                if kind != "request_ui_sync":
                    self._canvas_bridge.handle_web_message(message)
                if kind != "request_full_sync":
                    self.publish_ui_state()
            return
        self._canvas_bridge.handle_web_message(message)

    def configure_launch_mode(self, mode: str) -> None:
        """Apply host-specific file-I/O restrictions before the UI connects."""
        if mode not in {"desktop", "browser_debug", "automation"}:
            raise ValueError(f"unsupported launch mode: {mode}")
        self._recovery.start_session()
        self._launch_mode = mode
        self._desktop_file_io = mode != "browser_debug"
        if not self._desktop_file_io:
            self._recovery_prompt = []
            self._set_status("浏览器调试模式：仅导入与下载 JSON，不会直接写入本地工程")

    def _record_runtime_metric(self, name: str, elapsed_ms: float) -> None:
        """Keep a bounded runtime sample window for release evidence."""
        value = max(0.0, float(elapsed_ms))
        with self._runtime_metrics_lock:
            samples = self._runtime_samples.setdefault(name, [])
            samples.append(value)
            if len(samples) > 240:
                del samples[:-240]

    def runtime_metrics(self) -> dict[str, Any]:
        def summary(values: list[float]) -> dict[str, float | int]:
            if not values:
                return {"count": 0, "last_ms": 0.0, "p95_ms": 0.0}
            ordered = sorted(values)
            rank = (len(ordered) - 1) * 0.95
            low = int(rank)
            high = min(len(ordered) - 1, low + 1)
            p95 = ordered[low] + (ordered[high] - ordered[low]) * (rank - low)
            return {"count": len(values), "last_ms": round(values[-1], 3), "p95_ms": round(p95, 3)}

        with self._runtime_metrics_lock:
            measured = {name: summary(list(values)) for name, values in self._runtime_samples.items()}
        host = self._canvas_host
        bridge = getattr(host, "bridge_telemetry", None) if host is not None else None
        return {"backend": measured, "bridge": bridge if isinstance(bridge, dict) else {}}

    def format_ui_message(self, state: dict[str, Any], *, force_full: bool = False) -> dict[str, Any]:
        """Publish a projection or its changes; absent fields keep their last value."""
        previous = self._last_ui_projection
        self._ui_projection_sequence = int(getattr(self, "_ui_projection_sequence", 0)) + 1
        current = dict(state)
        current["projection_sequence"] = self._ui_projection_sequence
        if force_full or previous is None:
            self._last_ui_projection = current
            return current
        changes = {key: value for key, value in state.items() if key not in previous or previous[key] != value}
        self._last_ui_projection = {**previous, **changes, "projection_sequence": self._ui_projection_sequence}
        if ("widgets" in changes and isinstance(previous.get("widgets"), list)
                and isinstance(changes["widgets"], list) and len(changes["widgets"]) >= 8):
            patch = self._diff_widget_rows(previous["widgets"], changes["widgets"])
            if patch is not None:
                changes = dict(changes)
                changes.pop("widgets", None)
                changes["widgets_patch"] = patch
        return {
            "type": "ui_delta",
            "protocol": 2,
            "base_revision": previous.get("revision"),
            "revision": current.get("revision"),
            "base_projection_sequence": previous.get("projection_sequence"),
            "projection_sequence": current.get("projection_sequence"),
            "changes": changes,
        }

    @staticmethod
    def _diff_widget_rows(prev_rows: list[Any], next_rows: list[Any]) -> dict[str, Any] | None:
        prev_by_id: dict[str, dict[str, Any]] = {}
        prev_order: list[str] = []
        for row in prev_rows:
            if not isinstance(row, dict) or not row.get("id"):
                return None
            wid = str(row["id"])
            prev_by_id[wid] = row
            prev_order.append(wid)
        next_by_id: dict[str, dict[str, Any]] = {}
        next_order: list[str] = []
        upserted: list[dict[str, Any]] = []
        for row in next_rows:
            if not isinstance(row, dict) or not row.get("id"):
                return None
            wid = str(row["id"])
            next_by_id[wid] = row
            next_order.append(wid)
            if prev_by_id.get(wid) != row:
                upserted.append(row)
        removed = [wid for wid in prev_order if wid not in next_by_id]
        if len(upserted) + len(removed) >= max(1, len(next_rows) // 2):
            return None
        patch: dict[str, Any] = {"upserted": upserted, "removed": removed}
        if next_order != prev_order:
            patch["order"] = next_order
        return patch

    def _emit_ui(
        self,
        *,
        include_scene: bool = True,
        include_analysis: bool = True,
        lean: bool | None = None,
        include_catalog: bool = False,
    ) -> None:
        if self._on_ui is None:
            return
        if lean is None:
            lean = (not include_scene) and (not include_analysis)
        state = self.ui_state(
            include_scene=include_scene and self._canvas_host is None,
            include_analysis=include_analysis,
            lean=lean,
            include_catalog=include_catalog,
        )
        self._post_canvas_options(state.get("options"))
        self._on_ui(self.format_ui_message(state))

    def _generator_api_version(self, spec: dict[str, Any] | None = None) -> str:
        data = spec or self._document.spec
        return f"v{resolve_generation_target(data)}"

    def _compute_ui_analysis(
        self,
        spec: dict[str, Any],
        key: int,
        *,
        include_code: bool = True,
        change_set: dict[str, Any] | None = None,
        resources: ProjectAssets | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        resources = resources or self._resources
        generator = self._generator_api_version(spec)
        try:
            previous = getattr(self, "_ui_analysis_cache", None)
            previous_issues = previous.get("issue_objects") if isinstance(previous, dict) else None
            previous_key = previous.get("key") if isinstance(previous, dict) else None
            previous_spec = getattr(self, "_ui_analysis_spec", None)
            if previous_key == key - 1 and isinstance(previous_spec, dict) and isinstance(previous_issues, list):
                diagnosed = diagnose_project_incremental(
                    spec,
                    previous_spec=previous_spec,
                    previous_issues=previous_issues,
                    change_set=change_set,
                    resources=resources,
                    generator=generator,
                    revision=key,
                    include_pass=False,
                )
            else:
                diagnosed = diagnose_project(
                    spec,
                    resources=resources,
                    generator=generator,
                    revision=key,
                    include_pass=False,
                )
            issues = issues_to_ui(diagnosed)
        except Exception as exc:  # noqa: BLE001
            issues = [{
                "level": "error",
                "level_zh": "错误",
                "stage": "diagnose",
                "code": "diagnose.failed",
                "message": str(exc),
                "revision": key,
            }]
            diagnosed = []
        code = ""
        if include_code:
            try:
                _header, code = lvgl_code(spec)
            except Exception as exc:  # noqa: BLE001
                code = str(exc)
        result = {
            "key": key,
            "issues": issues,
            "issue_objects": diagnosed,
            "code": code,
            "generator": generator,
            "legacy_assets": legacy_candidates(spec, resources) if self._desktop_file_io else [],
        }
        self._record_runtime_metric("diagnostic_ms", (time.perf_counter() - started) * 1000.0)
        return result

    def _schedule_ui_analysis(self) -> None:
        # Only one diagnostic pass may compete with the command and preview
        # threads. Read the newest immutable revision when the timer fires.
        if self._closing or self._on_ui is None or self._ui_analysis_running or self._ui_analysis_timer is not None:
            return

        def finish() -> None:
            with self._command_lock:
                self._ui_analysis_timer = None
                snapshot = self._document.spec
                revision = self._document.revision
                resources = self._resources
                cached = getattr(self, "_ui_analysis_cache", None)
                if self._closing or (cached is not None and cached.get("key") == revision):
                    return
                change_set = self._last_change_set
                self._ui_analysis_running = True
            result = None
            try:
                result = self._compute_ui_analysis(snapshot, revision, resources=resources,
                                                   include_code=False, change_set=change_set)
            finally:
                with self._command_lock:
                    self._ui_analysis_running = False
                    if not self._closing:
                        if self._document.spec is not snapshot or self._document.revision != revision or self._resources is not resources:
                            self._schedule_ui_analysis()
                        elif result is not None and getattr(self, "_ui_analysis_cache", None) is cached:
                            self._ui_analysis_cache = result
                            self._ui_analysis_spec = snapshot
                            self._emit_ui(include_scene=False, include_analysis=True)

        timer = threading.Timer(0.15, finish)
        timer.daemon = True
        self._ui_analysis_timer = timer
        timer.start()

    def ui_state(
        self,
        *,
        include_scene: bool = True,
        include_analysis: bool = True,
        lean: bool = False,
        include_catalog: bool = False,
        include_code: bool | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._command_lock:
                return self._ui_state_locked(
                    include_scene=include_scene,
                    include_analysis=include_analysis,
                    lean=lean,
                    include_catalog=include_catalog,
                    include_code=include_code,
                )
        finally:
            self._record_runtime_metric("projection_ms", (time.perf_counter() - started) * 1000.0)

    def _ui_state_locked(
        self,
        *,
        include_scene: bool = True,
        include_analysis: bool = True,
        lean: bool = False,
        include_catalog: bool = False,
        include_code: bool | None = None,
    ) -> dict[str, Any]:
        # 热路径避免整份文档 deepcopy；写路径（预览编译）内部会自行拷贝。
        spec = self._document.spec
        if include_code is None:
            include_code = bool(include_analysis)
        scene = None
        if include_scene and not lean:
            try:
                # UI 状态先返回轻量 Overlay；真实 LVGL 程序在后台完成后按 revision 投递。
                scene = self.build_preview_scene(spec, include_program=False)
                scene["document_revision"] = self._document.revision
            except Exception:  # noqa: BLE001
                scene = None
        analysis_key = int(getattr(self._document, "revision", 0) or 0)
        cached = getattr(self, "_ui_analysis_cache", None)
        if not isinstance(cached, dict) or cached.get("key") != analysis_key:
            if include_analysis or not isinstance(cached, dict):
                cached = self._compute_ui_analysis(
                    spec,
                    analysis_key,
                    include_code=bool(include_code),
                    change_set=getattr(self, "_last_change_set", None),
                )
                self._ui_analysis_cache = cached
                self._ui_analysis_spec = spec
            else:
                self._schedule_ui_analysis()
        issues = list(cached.get("issues") or [])
        code = str(cached.get("code") or "")
        # Build page and widget lists from the authoritative document, not from
        # the eventually consistent diagnosis of a prior revision.
        command_result = self._last_command_result
        self._last_command_result = None
        active_widgets = self._active_widgets(spec)
        if self._ui_widget_rows is None or self._ui_widget_rows[0] is not active_widgets:
            widgets = [self._build_ui_widget_row(widget) for widget in active_widgets]
            self._ui_widget_rows = active_widgets, widgets
        else:
            widgets = self._ui_widget_rows[1]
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
            if selected.get("type") == "button":
                rules = self._pressed_background_rules(selected)
                selected["pressed_bg_color"] = rules[-1]["props"]["bg_color"] if rules else ""
            events = selected.get("events") if isinstance(selected.get("events"), dict) else {}
            trigger = next(iter(events), "")
            event = events.get(trigger) if trigger else {}
            if not isinstance(event, dict):
                event = {}
            selected["event_trigger"] = trigger
            selected["event_action"] = str(event.get("action") or "")
            selected["event_page"] = str(event.get("page") or "")
            selected["event_transition"] = event.get("transition", "")
            selected["event_duration"] = event.get("duration_ms", 250)
            selected["event_target"] = str(event.get("target") or "")
            selected["event_property"] = str(event.get("property") or "value")
            selected["event_value"] = event.get("value", "")
            selected["event_callback"] = str(event.get("name") or "")
            selected["data_bindings"] = copy.deepcopy(selected.get("data_bindings") or selected.get("binding") or {})
            property_sources = self._property_sources_for(selected)
            if selected.get("type") == "component":
                selected["component_props"] = copy.deepcopy(selected.get("props") or {})
                definition = next((item for item in spec.get("components", []) if item["name"] == selected.get("component")), {})
                selected["component_prop_defaults"] = dict(definition.get("props") or {})
                selected["component_prop_bindings"] = definition.get("prop_bindings", {})
            layout = selected.get("layout") if isinstance(selected.get("layout"), dict) else {}
            selected["layout_type"] = str(layout.get("type") or "absolute")
            selected["layout"] = copy.deepcopy(layout) if layout else {"type": "absolute"}
            selected["grid"] = copy.deepcopy(selected.get("grid")) if isinstance(selected.get("grid"), dict) else {}
            parent_id = widget_parent_id(selected)
            parent = self._active_widget_by_id.get(parent_id)
            parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
            selected["parent_layout_type"] = str(parent_layout.get("type") or "absolute")
            selected["managed_by_layout"] = selected["parent_layout_type"] in {"flex", "grid"}
            layout_scene = scene or self._last_bridge_scene
            if selected["managed_by_layout"] and layout_scene and layout_scene.get("document_revision") == self._document.revision:
                node = next((item for item in layout_scene["nodes"] if item.get("id") == selected.get("id")), None)
                if node:
                    selected["computed_x"] = node.get("x")
                    selected["computed_y"] = node.get("y")
        generator = cached.get("generator") or self._generator_api_version(spec)
        property_capabilities: dict[str, Any] = {}
        editable_props: list[str] = []
        # Events are structural DSL entries, not ordinary widget properties.
        # Keep their capability payload separate so the web Inspector does not
        # mistake them for unsupported style/property fields.
        event_capability: dict[str, Any] = {"supported": False, "events": [], "actions": []}
        if selected and selected.get("type"):
            type_name = str(selected.get("type"))
            common = editable_property_names(type_name, generator=generator)
            if len(self.selected_ids) > 1:
                targets = [self._active_widget_by_id[wid] for wid in self.selected_ids if wid in self._active_widget_by_id]
                for other_type in {w["type"] for w in targets} - {type_name}:
                    common.intersection_update(editable_property_names(other_type, generator=generator))
                common.difference_update({"id", "parent", "asset", "image_align", "target"})
                parents = (self._active_widget_by_id.get(widget_parent_id(w), {}) for w in targets)
                if any((p.get("layout") or {}).get("type") in {"flex", "grid"} for p in parents):
                    common.difference_update({"x", "y"})
            elif selected["managed_by_layout"]:
                common.difference_update({"x", "y"})
            editable_props = sorted(common)
            widget_events = widget_capability(type_name)
            parts = set(widget_events["style_parts"])
            for other in {self._active_widget_by_id[i]["type"] for i in self.selected_ids if i in self._active_widget_by_id} - {type_name}:
                parts.intersection_update(widget_capability(other)["style_parts"])
            selected["style_parts"] = sorted(parts)
            event_capability = {
                "supported": bool(widget_events.get("events")),
                "events": list(widget_events.get("events") or []),
                "actions": list(widget_events.get("actions") or []),
            }
            field_names = set(editable_props) | set(selected.keys()) | {
                "text", "asset", "image_align", "target", "checked", "visible", "locked",
                "min_value", "max_value", "value", "bg_color", "text_color", "border_color",
                "border_width", "radius", "opa", "font_size", "font_family",
                "event_trigger", "event_action", "event_page", "event_target", "event_property",
                "event_value", "event_callback", "parent",
            }
            for name in sorted(field_names):
                property_capabilities[name] = property_support(type_name, name, generator=generator)
            if self._edit_scope:
                owner = f"component_{self._edit_scope['name']}"
            else:
                owner = ("control_" if generator == "v2" else "page_") + self.current_page
            ident = CNameRegistry().sanitize(selected["id"])
            # Existing bindings take precedence over independent setters in both generators.
            bound = selected.get("binding") or {}
            selected["external_control_apis"] = {
                prop: f"ui_{owner}_{ident}_set_{prop}" if generator != "v1" and prop not in bound else None
                for prop in external_control_properties(type_name)
            }
        screen = spec.get("screen") or {"width": 320, "height": 240}
        page = next((p for p in spec.get("pages", []) if p["name"] == self.current_page), {})
        if self._ui_contract_cache is None or self._ui_contract_cache[0] is not spec:
            self._ui_contract_cache = spec, contract_projection(spec)
        data_contract = self._ui_contract_cache[1]
        value_sources = self._selected_value_sources(spec)
        state: dict[str, Any] = {
            "type": "ui_state",
            "protocol": 2,
            "lean": bool(lean),
            "revision": self._document.revision,
            "state_revision": self._document.revision,
            "widgets": widgets,
            "current_page": self.current_page,
            "selected_ids": list(self.selected_ids),
            "selected_widget": selected,
            "selection_summary": selection_summary,
            "arrange_count": len(self._arrange_roots(self._active_widget_by_id)),
            "mixed_fields": mixed_fields,
            "property_sources": property_sources,
            "property_capabilities": property_capabilities,
            "event_capability": event_capability,
            "editable_properties": editable_props,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
            "can_paste": bool(self._clipboard_widgets),
            "run_mode": self.run_mode,
            "data_presets": list(spec.get("data_presets", {})),
            "run_epoch": self._run_epoch,
            "layout_assist": self._layout_assist,
            "grid_enabled": self.grid_enabled.get(),
            "grid_size": int(self.grid_size_var.get() or 8),
            "screen": screen,
            "page_background": page_background(page, spec),
            "lvgl_targets": list(TARGETS),
            "lvgl_release": project_target(spec).release,
            "language": self.language_var.get(),
            "canvas_locale": self._canvas_locale if self._canvas_locale in (spec.get("translations") or {}) else "",
            "canvas_locales": list(spec.get("translations") or {}),
            "status": self._status_text(),
            "badge": self._state.preview_badge_text if getattr(self, "_state", None) is not None else self.preview_state_label.cget("text"),
            "place_tool": self._place_tool,
            "parent_options": self._parent_options(spec),
            "options": self._canvas_options_payload(),
            "dirty": self._dirty,
            "document_path": str(self._document_path) if self._document_path else None,
            "document_open_revision": self._document_open_revision,
            "document_title": self._document_title(),
            "last_generated_dir": self.last_export_settings.get("folder") or (str(self._document_path.parent / "generated") if self._document_path else None),
            "last_export_settings": dict(self.last_export_settings),
            "recent_projects": self._recent_projects_payload(),
            "desktop_file_io": bool(self._desktop_file_io),
            "launch_mode": self._launch_mode,
            "debug_notice": (
                "浏览器调试模式：仅导入与下载 JSON"
                if self._launch_mode == "browser_debug" else ""
            ),
            "command_result": command_result,
            "close_request_id": self._close_request_id,
            "capability_version": CAPABILITY_CATALOG_VERSION,
            "generator": generator,
            "runtime_metrics": self.runtime_metrics(),
            "runtime_state": self._runtime_state_projection(data_contract),
            "runtime_data": self._runtime_data_ui_projection(value_sources, lean=lean),
            "runtime_commands": self._runtime_commands.projection(),
            "data_contract": data_contract,
            "selected_value_sources": value_sources,
            "scenario": self._scenario_status(),
            "active_theme": active_theme_id(spec, self.current_page),
        }
        if include_catalog:
            state["capability_catalog"] = get_capability_catalog()
        if lean:
            return state
        state.update({
            "asset_context_token": self._resources.token,
            "project_starters": starter_choices(),
            "legacy_assets": cached.get("legacy_assets", []) if self._desktop_file_io and cached.get("key") == analysis_key else [],
            **({"scene": scene} if include_scene else {}),
            "pages": [{"name": page.get("name"), "initial": page.get("name") == spec.get("initial_page")}
                      for page in spec.get("pages") or []],
            "kernel": self._canvas_bridge.state.value,
            "kernel_error": self._canvas_bridge.last_error,
            "log": self.log_view.get(),
            **({"code": code} if include_analysis and include_code else {}),
            **({"issues": issues} if include_analysis else {}),
            "generated": self.generation_view.get(),
            "theme_presets": theme_presets_catalog(),
            "composite_templates": composite_templates_catalog(),
            "board_targets": self._board_targets_catalog(),
            "widget_types": list(WIDGET_TYPE_LABELS.keys()),
            "widget_type_groups": [
                {
                    "title": title,
                    "types": [{"id": item, "label": "视频（MP4）" if item == "video" else WIDGET_TYPE_LABELS[item]}
                              for item in types],
                }
                for title, types in WIDGET_TYPE_GROUPS
            ],
            "simulator_running": self._simulator_running(),
            "simulator_stage": getattr(self._run_controller.stage, "value", str(self._run_controller.stage)),
            "workspace_layout": dict(self._workspace_layout),
            "recovery_sessions": list(self._recovery_prompt or []),
        })
        # DSL 文本仅在含场景的全量刷新时序列化，避免选中/诊断推送重复 dumps。
        if include_scene:
            state["dsl"] = json.dumps(spec, ensure_ascii=False, indent=2)
        return state

    @contextmanager
    def _timed_command_lock(self, label: str = "command"):
        with self._command_lock:
            lock_started = time.perf_counter()
            try:
                yield
            finally:
                hold_ms = (time.perf_counter() - lock_started) * 1000.0
                self._record_runtime_metric("command_lock_ms", hold_ms)
                if hold_ms > 50.0:
                    self.logger.warning("命令锁持有超过 50ms: %s (%.1f ms)", label, hold_ms)

    def handle_command(self, command: dict[str, Any], *, for_host: bool = False) -> dict[str, Any]:
        if command.get("name") in {"preview_ai_patch", "preview_offline_draft"}:
            return self._preview_ai_patch(command.get("payload") or command)
        started = time.perf_counter()
        try:
            name = str(command.get("name") or command.get("type") or "")
            raw_payload = command.get("payload") if isinstance(command.get("payload"), dict) else command
            if name == "request_code":
                return self._handle_request_code_command(raw_payload, for_host=for_host)
            updated_payload, early_cancel = self._prepare_unlocked_file_pick(name, raw_payload)
            if early_cancel is not None:
                with self._timed_command_lock(name):
                    request_id = raw_payload.get("request_id") if isinstance(raw_payload, dict) else None
                    result = {"command": name, **early_cancel, "request_id": request_id}
                    self._last_command_result = result
                    return {"ok": bool(result.get("ok")), "result": result, "state": self.ui_state(lean=True)}
            if updated_payload is not raw_payload:
                if isinstance(command.get("payload"), dict):
                    command = {**command, "payload": updated_payload}
                else:
                    command = updated_payload
            with self._timed_command_lock(name):
                return self._handle_command_locked(command, for_host=for_host)
        finally:
            self._record_runtime_metric("command_ms", (time.perf_counter() - started) * 1000.0)

    def _handle_command_locked(self, command: dict[str, Any], *, for_host: bool) -> dict[str, Any]:
        name = str(command.get("name") or command.get("type") or "")
        payload = command.get("payload") or command
        request_id = payload.get("request_id") if isinstance(payload, dict) else None
        self._last_command_result = None
        handlers = {
            "open_text": lambda: self._command_open_text(payload),
            "open_file": lambda: self._command_open_file(payload),
            "open_recent": lambda: self._command_open_recent(payload),
            "open_example": lambda: self._command_open_example(payload),
            "new_project": lambda: self._command_new_project(payload),
            "save": lambda: self._command_save(payload, save_as=False),
            "save_as": lambda: self._command_save(payload, save_as=True),
            "save_text": lambda: self._command_save(payload, save_as=False),
            "export_download": lambda: self._command_export_download(payload),
            "flush_edits": lambda: self._flush_pending_edits(payload),
            "request_close": lambda: self._command_request_close(payload),
            "confirm_close": lambda: self._command_confirm_close(payload),
            "restore_recovery": lambda: self._command_restore_recovery(payload),
            "discard_recovery": lambda: self._command_discard_recovery(payload),
            "dismiss_recovery": lambda: self._command_dismiss_recovery(),
            "focus_issue": lambda: self._command_focus_issue(payload),
            "apply_layout": lambda: self._command_apply_layout(payload),
            "preview_design_review": lambda: self._preview_design_review(payload),
            "apply_design_review": lambda: self._apply_design_review(payload),
            "discard_design_review": lambda: self._discard_design_review(payload),
            "validate": self.validate,
            "generate": lambda: self._start_generate_async(payload),
            "regenerate_last": lambda: self._command_regenerate_last(payload),
            "preflight_export": lambda: self._preflight_export(payload),
            "request_code": self._request_code,
            "undo": self._undo_edit,
            "redo": self._redo_edit,
            "set_run_mode": lambda: self._set_run_mode(bool(payload.get("run"))),
            "reset_runtime_state": lambda: self._reset_runtime_state(payload),
            "inject_data": lambda: self._inject_runtime_data(payload),
            "inject_data_batch": lambda: self._inject_runtime_data_batch(payload),
            "confirm_data_write": lambda: self._confirm_runtime_data_write(payload),
            "release_data_override": lambda: self._release_runtime_data_override(payload),
            "retry_data_write": lambda: self._retry_runtime_data_write(payload),
            "set_data_connection": lambda: self._set_runtime_data_connection(payload),
            "get_runtime_data": lambda: self._runtime_data_snapshot(payload),
            "invoke_command": lambda: self._invoke_runtime_command(payload),
            "confirm_command": lambda: self._confirm_runtime_command(payload),
            "get_runtime_commands": lambda: {"ok": True, "runtime_commands": self._runtime_commands.projection()},
            "preflight_data_binding": lambda: self._preflight_data_binding(payload),
            "apply_data_binding_plan": lambda: self._apply_data_binding_plan(payload),
            "scenario_record_start": self._scenario_record_start,
            "scenario_record_pause": self._scenario_record_pause,
            "scenario_record_resume": self._scenario_record_resume,
            "scenario_record_stop": self._scenario_record_stop,
            "scenario_status": self._scenario_status,
            "scenario_import": lambda: self._scenario_import(payload),
            "scenario_export": self._scenario_export,
            "scenario_replay_start": lambda: self._scenario_replay_start(payload),
            "scenario_replay_step": self._scenario_replay_step,
            "scenario_replay_continue": lambda: self._scenario_replay_continue(payload),
            "scenario_replay_stop": self._scenario_replay_stop,
            "set_language": lambda: self._choose_language(str(payload.get("language") or "中文")),
            "get_translations": self._get_translations,
            "edit_translations": lambda: self._edit_translations(payload),
            "export_translations": lambda: self._export_translations(payload),
            "set_canvas_locale": lambda: self._set_canvas_locale(payload),
            "resource_report": self._resource_report,
            "apply_ai_patch": lambda: self._apply_ai_patch(payload),
            "apply_offline_draft": lambda: self._apply_ai_patch(payload),
            "set_resource_budget": lambda: self._set_resource_budget(payload),
            "set_asset_settings": lambda: self._asset_settings(payload),
            "pack_project": lambda: self._project_archive(payload, unpack=False),
            "unpack_project": lambda: self._project_archive(payload, unpack=True),
            "set_page": lambda: self._select_page(str(payload.get("page") or "")),
            "select": lambda: self._select_ids(list(payload.get("ids") or [])),
            "apply_properties": lambda: self.apply_widget_patch(
                payload.get("patch") or {},
                interaction_id=str(payload.get("interaction_id") or ""),
                expected_page=str(payload.get("target_page") or ""),
                expected_scope=payload.get("target_scope"),
                expected_ids=payload.get("target_ids"),
                expected_widget_id=str(payload.get("target_widget_id") or ""),
                property_sequence=payload.get("property_sequence"),
            ),
            "import_image": lambda: self._import_image(payload),
            "import_video": lambda: self._import_video(payload),
            "migrate_legacy_assets": lambda: self._migrate_legacy_assets(payload),
            "get_focus_group": self._command_get_focus_group,
            "apply_focus_ring": self._command_apply_focus_ring,
            "set_focus_order": lambda: self._command_set_focus_order(payload),
            "set_widget_focusable": lambda: self._command_set_widget_focusable(payload),
            "apply_theme": lambda: self._command_apply_theme(payload),
            "set_page_background": lambda: self._set_page_background(payload),
            "set_presentation": lambda: self._set_presentation(payload),
            "get_route_history": lambda: {"ok": True, "history": list(self._runtime_history) if self.run_mode else []},
            "insert_template": lambda: self._command_insert_template(payload),
            "add_widget": lambda: self._add_standard_widget(str(payload.get("widget_type") or "button")),
            "arm_place": lambda: self._arm_place(str(payload.get("widget_type") or "button"), payload.get("asset")),
            "cancel_place": lambda: self._cancel_widget_placement(silent=False),
            "place_widget": lambda: self._command_place(payload),
            "delete": self._delete_selected,
            "copy": self._copy_selected,
            "paste": self._paste_selected,
            "duplicate": self._duplicate_selected,
            "group": self._group_selected,
            "ungroup": self._ungroup_selected,
            "align": lambda: self.align_widgets(str(payload.get("mode") or "")),
            "arrange_selection": lambda: self._arrange_selection(payload),
            "data_preset": lambda: self._data_preset(payload),
            "expose_component_prop": lambda: self._expose_component_prop(payload),
            "new_page": self._new_page,
            "rename_page": lambda: self._rename_page(str(payload.get("page") or ""), str(payload.get("name") or "")),
            "delete_page": lambda: self._delete_page(str(payload.get("page") or "")),
            "rename_widget": lambda: self._rename_widget(str(payload.get("id") or ""), str(payload.get("name") or "")),
            "set_initial_page": lambda: self._set_initial_page(str(payload.get("page") or "")),
            "set_screen": lambda: self._set_screen(payload),
            "set_display_target": lambda: self._set_display_target(payload),
            "save_component_definition": lambda: self._save_component_definition(payload),
            "insert_component": lambda: self._insert_component_definition(payload),
            "set_grid": lambda: self._set_grid(payload),
            "set_layout_assist": lambda: self._set_layout_assist(bool(payload.get("enabled"))),
            "upsert_data_point": lambda: self._upsert_data_point(payload),
            "delete_data_point": lambda: self._delete_data_point(payload),
            "set_workspace_layout": lambda: self._set_workspace_layout(payload),
            "nudge": lambda: self.nudge(str(payload.get("keysym") or "Right"), int(payload.get("state") or 0)),
            "enter_component": lambda: self.enter_component_scope(str(payload.get("id") or "") or None),
            "exit_scope": lambda: self.exit_edit_scope(),
            "intent": lambda: self._on_canvas_intent(payload.get("intent") or payload),
            "repair_webview2": lambda: None,
            "start_simulator": self.start_lvgl_validation,
            "stop_simulator": self.stop_lvgl_validation,
            "dsl_replace": lambda: self._import_json_from_text(str(payload.get("text") or "")),
            "get_capability_catalog": lambda: {
                "ok": True,
                "capability_catalog": get_capability_catalog(),
                "capability_version": CAPABILITY_CATALOG_VERSION,
            },
        }
        fn = handlers.get(name)
        if fn is None:
            return {"ok": False, "error": f"unknown command: {name}"}
        try:
            result = fn()
            # Keyboard handlers return Tk's "break" sentinel. At the command
            # boundary they still need a request-id-bearing acknowledgement.
            if result is None or result == "break":
                result = {"ok": True}
            deferred = isinstance(result, dict) and bool(result.get("_defer_command_result"))
            if name in _RESULT_ONLY_COMMANDS:
                result.update(command=name, request_id=request_id)
                return {"ok": result.get("ok", False), "result": result}
            cmd_result = None
            if isinstance(result, dict):
                cmd_result = dict(result)
                cmd_result.pop("_defer_command_result", None)
                cmd_result.setdefault("command", name)
                if request_id is not None and not deferred:
                    cmd_result["request_id"] = request_id
                self._last_command_result = None if deferred else cmd_result
            # Runtime data is intentionally outside the document revision and
            # undo stack. Treat its commands like selection: returning a full
            # inspector/tree projection for every device push turns a
            # 500-control page into a multi-megabyte WebView message burst.
            fast = name in {
                "select", "apply_properties", "nudge", "get_capability_catalog",
                "set_run_mode", "reset_runtime_state", "inject_data",
                "inject_data_batch", "data_preset",
                "confirm_data_write", "release_data_override", "retry_data_write",
                "set_data_connection", "get_runtime_data",
                "invoke_command", "confirm_command", "get_runtime_commands",
                "preflight_data_binding", "apply_data_binding_plan",
                "scenario_record_start", "scenario_record_pause", "scenario_record_resume",
                "scenario_record_stop", "scenario_status", "scenario_import", "scenario_export",
                "scenario_replay_start", "scenario_replay_step", "scenario_replay_continue", "scenario_replay_stop",
            } or deferred
            analysis_now = name in {
                "validate", "generate", "open_text", "open_file", "open_example",
                "new_project", "dsl_replace", "restore_recovery", "migrate_legacy_assets", "save_as", "save",
            } and not deferred
            state = self.ui_state(
                include_scene=not fast and not for_host,
                include_analysis=analysis_now,
                lean=fast,
                include_catalog=False,
                # Code generation is intentionally lazy.  Validation and
                # generation commands still compute it explicitly; ordinary
                # edits only refresh diagnostics and the lightweight
                # projection.
                include_code=name in {"validate", "generate"} and not deferred,
            )
            return {
                "ok": True,
                "result": None if deferred else cmd_result,
                "state": state,
            }
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("命令执行失败: %s", name)
            self._set_status(str(exc))
            cmd_result = {
                "command": name,
                "ok": False,
                "severity": "error",
                "error": str(exc),
                "request_id": request_id,
            }
            self._last_command_result = cmd_result
            state = self.ui_state(include_scene=not for_host, include_code=False)
            return {"ok": False, "error": str(exc), "result": cmd_result, "state": state}

    @staticmethod
    def _generate_code_files_snapshot(snapshot: dict[str, Any], revision: int, resources: ProjectAssets) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="agent-gui-code-") as folder:
            root = Path(folder)
            paths = generate(snapshot, root, resources=resources)
            files = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
                     for path in paths if path.suffix in {".c", ".h", ".cpp"}}
        return {
            "ok": True,
            "revision": revision,
            "files": files,
            "code": next((value for name, value in files.items() if name.endswith((".c", ".cpp"))), ""),
        }

    def _request_code(self) -> dict[str, Any]:
        revision = self._document.revision
        cached = getattr(self, "_code_files_cache", None)
        if cached and cached["revision"] == revision:
            return dict(cached)
        result = self._generate_code_files_snapshot(copy.deepcopy(self._document.spec), revision, self._resources)
        if self._document.revision == revision:
            self._code_files_cache = result
        return dict(result)

    def _handle_request_code_command(self, payload: dict[str, Any], *, for_host: bool) -> dict[str, Any]:
        request_id = payload.get("request_id") if isinstance(payload, dict) else None
        with self._timed_command_lock("request_code"):
            revision = self._document.revision
            cached = getattr(self, "_code_files_cache", None)
            if cached and cached["revision"] == revision:
                cmd_result = {**cached, "command": "request_code"}
                if request_id is not None:
                    cmd_result["request_id"] = request_id
                self._last_command_result = cmd_result
                return {"ok": True, "result": cmd_result}
            snapshot = copy.deepcopy(self._document.spec)
            resources = self._resources
            on_ui = self._on_ui
            if on_ui is not None:
                self._code_request_seq += 1
                seq = self._code_request_seq
                worker = threading.Thread(
                    target=self._run_request_code_async,
                    args=(request_id, seq, snapshot, revision, resources),
                    name="editor-request-code",
                    daemon=True,
                )
                worker.start()
                return {
                    "ok": True,
                    "result": None,
                    "_defer_command_result": True,
                }
        try:
            generated = self._generate_code_files_snapshot(snapshot, revision, resources)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("命令执行失败: request_code")
            cmd_result = {"command": "request_code", "ok": False, "severity": "error", "error": str(exc), "request_id": request_id}
            with self._timed_command_lock("request_code.error"):
                self._last_command_result = cmd_result
                state = self.ui_state(include_scene=not for_host, include_code=False)
            return {"ok": False, "error": str(exc), "result": cmd_result, "state": state}
        with self._timed_command_lock("request_code.store"):
            if self._document.revision == revision and self._resources is resources:
                self._code_files_cache = generated
            cmd_result = {**generated, "command": "request_code"}
            if request_id is not None:
                cmd_result["request_id"] = request_id
            self._last_command_result = cmd_result
        return {"ok": True, "result": cmd_result}

    def _run_request_code_async(
        self,
        request_id: Any,
        seq: int,
        snapshot: dict[str, Any],
        revision: int,
        resources: ProjectAssets,
    ) -> None:
        try:
            result = self._generate_code_files_snapshot(snapshot, revision, resources)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("异步代码预览生成失败")
            result = {"ok": False, "revision": revision, "error": str(exc)}
        with self._timed_command_lock("request_code.publish"):
            if self._closing or self._on_ui is None:
                return
            if result.get("ok") and self._document.revision == revision and self._resources is resources:
                self._code_files_cache = dict(result)
            payload_res = {**result, "command": "request_code"}
            if request_id is not None:
                payload_res["request_id"] = request_id
            if seq == self._code_request_seq:
                self._last_command_result = payload_res
            self._on_ui({"type": "command_result", "result": payload_res})

    def _command_place(self, payload: dict) -> None:
        self._start_widget_placement(str(payload.get("widget_type") or "button"), asset=payload.get("asset"))
        self._place_widget_at(float(payload.get("x", 8)), float(payload.get("y", 8)))

    def _select_ids(self, ids: list[str]) -> None:
        self.selected_ids = [str(i) for i in ids if i]
        self.selected_widget = self.selected_ids[0] if self.selected_ids else None
        self._update_property_panel()
        self._post_canvas_options()

    def _select_page(self, name: str) -> None:
        if not name:
            return
        previous_page = str(self.current_page or "")
        if name == previous_page and not self._edit_scope and not self.run_mode:
            self._select_ids([])
            return
        self._edit_scope = None
        self.current_page = name
        if previous_page != name:
            self._run_epoch += 1
            self._bump_runtime_state_revision()
        self._runtime_data.set_active_page(self._document.spec, name)
        self.selected_ids = []
        self.selected_widget = None
        self.render_preview()
        if previous_page != name:
            self._record_scenario_action({"type": "navigate", "page": name, "from_page": previous_page})

    def _set_screen(self, payload: dict) -> None:
        cur_w, cur_h = self._screen_size()
        width = int(payload.get("width") or cur_w)
        height = int(payload.get("height") or cur_h)
        if width <= 0 or height <= 0:
            raise ValueError("screen.width/height must be positive")
        before = self._document.spec
        old_screen = before.get("screen") if isinstance(before.get("screen"), dict) else {}
        if old_screen.get("width") == width and old_screen.get("height") == height:
            self._sync_screen_state(before)
            return
        self._push_history()
        ops: list[dict[str, Any]]
        if isinstance(before.get("screen"), dict):
            ops = [
                {"op": "replace" if "width" in old_screen else "add", "path": "/screen/width", "value": width},
                {"op": "replace" if "height" in old_screen else "add", "path": "/screen/height", "value": height},
            ]
        else:
            ops = [{"op": "add", "path": "/screen", "value": {"width": width, "height": height}}]
        change_set = {
            "kinds": ["structure"],
            "pages": [str(self.current_page or "")],
            "widget_ids": [],
            "hot": False,
            "structural": True,
            "data_changed": False,
        }
        proposal = plan_prevalidated_change(self._document, ops)
        self._last_transaction = apply_change(self._document, proposal, change_set=change_set)
        self._last_change_set = change_set
        new_spec = self._document.spec
        self._sync_screen_state(new_spec)
        if getattr(self, "_ui_contract_cache", None) is not None and self._ui_contract_cache[0] is before:
            self._ui_contract_cache = (new_spec, self._ui_contract_cache[1])
        if hasattr(self.editor, "invalidate"):
            self.editor.invalidate()
        self._dirty = True
        self._schedule_recovery_draft()
        self.render_preview(new_spec)

    def _set_grid(self, payload: dict) -> None:
        if "enabled" in payload:
            self.grid_enabled.set(bool(payload.get("enabled")))
        if payload.get("size"):
            self.grid_size_var.set(str(payload.get("size")))
        self._push_instant_canvas()

    def _set_layout_assist(self, enabled: bool) -> None:
        self._layout_assist = bool(enabled)
        self._push_instant_canvas()

    @staticmethod
    def _normalize_page_panel_height(value: Any, default: int = 260) -> int:
        if isinstance(value, bool):
            return default
        try:
            return max(180, min(1200, int(value)))
        except (TypeError, ValueError, OverflowError):
            return default

    def _load_workspace_settings(self) -> None:
        try:
            if not SETTINGS_PATH.is_file():
                return
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            layout = data.get("workspace_layout") if isinstance(data, dict) else None
            if isinstance(data, dict):
                raw_recent = data.get("recent_projects")
                if isinstance(raw_recent, list):
                    self.recent_projects = self._normalize_recent_projects(raw_recent)
                raw_project_exports = data.get("project_exports")
                if isinstance(raw_project_exports, dict):
                    cleaned_map: dict[str, dict[str, Any]] = {}
                    for raw_key, raw_entry in list(raw_project_exports.items())[:32]:
                        if not isinstance(raw_entry, dict):
                            continue
                        folder_raw = str(raw_entry.get("folder") or "").strip()
                        if not folder_raw:
                            continue
                        entry: dict[str, Any] = {"folder": folder_raw}
                        if raw_entry.get("board_target"):
                            entry["board_target"] = str(raw_entry["board_target"])
                        if raw_entry.get("lvgl_release"):
                            entry["lvgl_release"] = str(raw_entry["lvgl_release"])
                        if raw_entry.get("project_lvgl_release"):
                            entry["project_lvgl_release"] = str(raw_entry["project_lvgl_release"])
                        if "compile_check" in raw_entry:
                            entry["compile_check"] = bool(raw_entry["compile_check"])
                        cleaned_map[str(raw_key).casefold()] = entry
                    self.project_export_settings = cleaned_map
            if isinstance(layout, dict):
                # v1 stored the old two-side layout directly and could leave the
                # inspector collapsed (or a 480px tree) after the v2 migration.
                # Do not carry those stale values into the canvas-first layout.
                try:
                    incoming_version = int(layout.get("layout_version", 1) or 1)
                except (TypeError, ValueError):
                    incoming_version = 1
                if incoming_version < 2:
                    migrated = dict(layout)
                    migrated.update({
                        "layout_version": 2,
                        "left_width": 240,
                        "right_width": 300,
                        "left_collapsed": False,
                        "right_collapsed": False,
                        "drawer_open": False,
                        "drawer_panel": "issues",
                        "drawer_height": 240,
                    })
                    layout = migrated
                self._workspace_layout.update({key: layout[key] for key in self._workspace_layout if key in layout})
                self._workspace_layout["theme"] = "light" if layout.get("theme") == "light" else "dark"
                self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
                    self._workspace_layout.get("page_panel_height", 260)
                )
                if not isinstance(self._workspace_layout.get("page_panel_collapsed"), bool):
                    self._workspace_layout["page_panel_collapsed"] = False
                self._workspace_layout["show_welcome"] = bool(self._workspace_layout.get("show_welcome", True))
                # Normalize values loaded from hand-edited/older settings so a
                # malformed width cannot make the inspector disappear or starve
                # the canvas.  Persist once so the next launch is deterministic.
                self._workspace_layout["left_width"] = max(200, min(360, int(self._workspace_layout.get("left_width", 240))))
                self._workspace_layout["right_width"] = max(280, min(440, int(self._workspace_layout.get("right_width", 300))))
                self._workspace_layout["layout_version"] = 2
                self._workspace_layout["right_collapsed"] = bool(self._workspace_layout.get("right_collapsed", False))
                if incoming_version < 2:
                    self._save_workspace_settings()
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    def _save_workspace_settings(self) -> None:
        self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
            self._workspace_layout.get("page_panel_height", 260)
        )
        if not isinstance(self._workspace_layout.get("page_panel_collapsed"), bool):
            self._workspace_layout["page_panel_collapsed"] = False
        self._workspace_layout["show_welcome"] = bool(self._workspace_layout.get("show_welcome", True))
        payload = {
            "workspace_layout": dict(self._workspace_layout),
            "recent_projects": list(self.recent_projects),
            "project_exports": dict(list(self.project_export_settings.items())[-32:]),
        }
        try:
            atomic_write_text(
                SETTINGS_PATH,
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
        except OSError:
            pass

    @staticmethod
    def _normalize_recent_projects(items: list[Any], *, limit: int = 10) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            text = str(item or "").strip()
            if not text:
                continue
            key = text.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(text)
            if len(result) >= limit:
                break
        return result

    def _project_export_key(self, path: Path | None = None) -> str | None:
        target = self._document_path if path is None else path
        if target is None:
            return None
        return str(Path(target).absolute()).casefold()

    @property
    def last_export_settings(self) -> dict[str, Any]:
        key = self._project_export_key()
        if key is None:
            return dict(self._session_export_settings) if self._session_export_settings.get("_doc_open_rev") == self._document_open_revision else {}
        return dict(self.project_export_settings.get(key) or {})

    def _recent_projects_payload(self) -> list[dict[str, Any]]:
        # Avoid touching disk / disconnected network shares on every ui_state projection.
        return [{"path": raw, "name": Path(raw).name} for raw in self.recent_projects]

    def _command_open_recent(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "缺少工程路径"}
        target = Path(raw_path)
        if not target.is_file():
            key = raw_path.casefold()
            self.recent_projects = [item for item in self.recent_projects if item.casefold() != key]
            self._save_workspace_settings()
            msg = f"最近工程文件不存在，已从列表移除：{raw_path}"
            self._set_status(msg)
            return {"ok": False, "severity": "error", "error": msg}
        return self._command_open_file({"path": raw_path, "discard": payload.get("discard")})

    def _record_recent_project(self, path: Path | None) -> None:
        if path is None:
            return
        resolved = str(Path(path).absolute())
        self.recent_projects = self._normalize_recent_projects([resolved, *self.recent_projects])
        self._save_workspace_settings()

    def _migrate_session_export_settings(self, path: Path | None) -> None:
        if path is None:
            return
        if self._session_export_settings.get("_doc_open_rev") != self._document_open_revision:
            return
        migrated = {k: v for k, v in self._session_export_settings.items() if k != "_doc_open_rev"}
        if not migrated.get("folder"):
            return
        key = self._project_export_key(path)
        if key is None:
            return
        self._session_export_settings = {}
        self.project_export_settings.pop(key, None)
        self.project_export_settings[key] = migrated
        if len(self.project_export_settings) > 32:
            oldest = next(iter(self.project_export_settings))
            self.project_export_settings.pop(oldest, None)
        self._save_workspace_settings()

    def _clear_remembered_lvgl_override(self) -> None:
        key = self._project_export_key()
        if key is None:
            if self._session_export_settings.get("_doc_open_rev") == self._document_open_revision:
                self._session_export_settings.pop("lvgl_release", None)
                self._session_export_settings.pop("project_lvgl_release", None)
            return
        entry = self.project_export_settings.get(key)
        if entry and ("lvgl_release" in entry or "project_lvgl_release" in entry):
            entry.pop("lvgl_release", None)
            entry.pop("project_lvgl_release", None)
            self._save_workspace_settings()

    def _record_export_settings(
        self,
        *,
        folder: Path,
        board_target: str | None = None,
        lvgl_release: str | None = None,
        project_lvgl_release: str | None = None,
        compile_check: bool = False,
        document_path: Path | None = None,
    ) -> None:
        resolved_folder = Path(folder).absolute()
        self.last_generated_dir = resolved_folder
        settings: dict[str, Any] = {
            "folder": str(resolved_folder),
            "compile_check": bool(compile_check),
        }
        if board_target:
            settings["board_target"] = str(board_target)
        if lvgl_release and lvgl_release != project_lvgl_release:
            settings["lvgl_release"] = str(lvgl_release)
            if project_lvgl_release:
                settings["project_lvgl_release"] = str(project_lvgl_release)
        key = self._project_export_key(document_path)
        if key is None:
            self._session_export_settings = {**settings, "_doc_open_rev": self._document_open_revision}
        else:
            self.project_export_settings.pop(key, None)
            self.project_export_settings[key] = settings
            if len(self.project_export_settings) > 32:
                oldest = next(iter(self.project_export_settings))
                self.project_export_settings.pop(oldest, None)
            self._save_workspace_settings()

    def _command_regenerate_last(self, payload: dict[str, Any]) -> dict[str, Any]:
        remembered = self.last_export_settings
        folder = str(payload.get("folder") or remembered.get("folder") or "").strip()
        if not folder:
            return {"ok": False, "needs_export_dialog": True, "error": "当前工程尚未记住生成目录，请先使用“生成 LVGL 源文件”选择输出目录"}
        merged = dict(payload)
        merged["folder"] = folder
        if "board_target" not in merged and remembered.get("board_target"):
            merged["board_target"] = remembered["board_target"]
        current_proj_release = project_target(self._document.spec).release
        if "lvgl_release" not in merged and remembered.get("lvgl_release"):
            saved_base = remembered.get("project_lvgl_release")
            if saved_base and saved_base != current_proj_release:
                self._clear_remembered_lvgl_override()
            else:
                merged["lvgl_release"] = remembered["lvgl_release"]
        if "compile_check" not in merged and "compile_check" in remembered:
            merged["compile_check"] = bool(remembered["compile_check"])
        return self._start_generate_async(merged)

    def _set_workspace_layout(self, payload: dict) -> None:
        layout = payload.get("workspace_layout") if isinstance(payload.get("workspace_layout"), dict) else payload
        if not isinstance(layout, dict):
            return
        if layout.get("theme") in ("dark", "light"):
            self._workspace_layout["theme"] = layout["theme"]
        if "page_panel_height" in layout:
            self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
                layout["page_panel_height"], self._workspace_layout["page_panel_height"]
            )
        if isinstance(layout.get("page_panel_collapsed"), bool):
            self._workspace_layout["page_panel_collapsed"] = layout["page_panel_collapsed"]
        if "show_welcome" in layout:
            self._workspace_layout["show_welcome"] = bool(layout["show_welcome"])
        for key in ("left_width", "right_width", "zoom", "drawer_height", "layout_version"):
            if key in layout:
                try:
                    self._workspace_layout[key] = int(layout[key])
                except (TypeError, ValueError):
                    pass
        for key in ("left_collapsed", "right_collapsed"):
            if key in layout:
                self._workspace_layout[key] = bool(layout[key])
        if "drawer_open" in layout:
            self._workspace_layout["drawer_open"] = bool(layout["drawer_open"])
        if "drawer_panel" in layout:
            panel = str(layout["drawer_panel"] or "issues")
            self._workspace_layout["drawer_panel"] = panel if panel in {"issues", "code", "data", "dsl", "log", "i18n", "budget"} else "issues"
        if "zoom_mode" in layout:
            mode = str(layout["zoom_mode"] or "fit")
            self._workspace_layout["zoom_mode"] = mode if mode in {"fit", "manual"} else "fit"
            self._canvas_scale_mode = "fit" if self._workspace_layout["zoom_mode"] == "fit" else "manual"
        self._save_workspace_settings()
        # Workspace sizing is browser chrome, not an LVGL scene change.

    @staticmethod
    def _rewrite_data_point_references(spec: dict[str, Any], old_id: str, new_id: str) -> None:
        """Keep bindings stable when a human renames a managed data point."""
        for collection_name in ("pages", "components"):
            for scope in spec.get(collection_name) or []:
                if not isinstance(scope, dict):
                    continue
                for widget in scope.get("widgets") or []:
                    if not isinstance(widget, dict):
                        continue
                    for field_name in ("binding", "data_bindings"):
                        bindings = widget.get(field_name)
                        if not isinstance(bindings, dict):
                            continue
                        for prop, raw in list(bindings.items()):
                            if raw == old_id:
                                bindings[prop] = new_id
                            elif isinstance(raw, dict) and raw.get("point") == old_id:
                                updated = dict(raw)
                                updated["point"] = new_id
                                bindings[prop] = updated

    def _upsert_data_point(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        raw_point = payload.get("point")
        if not isinstance(raw_point, dict):
            raise ValueError("数据中心需要一个数据点对象")
        point = copy.deepcopy(raw_point)
        point_id = str(point.get("id") or "").strip()
        if not point_id:
            raise ValueError("数据点 ID 不能为空")
        point["id"] = point_id
        old_id = str(payload.get("old_id") or point_id).strip()
        # Editing the data center is the first write boundary for legacy
        # projects.  Migrate once to v2 so new points and component-instance
        # wires never reintroduce the old global binding shape.
        spec = migrate_project_to_v2(self.read_spec())
        contract = copy.deepcopy(spec.get("data_contract") or {"version": 1, "points": []})
        points = list(contract.get("points") or [])
        if not isinstance(contract, dict) or not isinstance(points, list):
            raise ValueError("data_contract 格式无效")
        index = next((i for i, item in enumerate(points) if isinstance(item, dict) and item.get("id") == old_id), None)
        if index is None:
            if any(isinstance(item, dict) and item.get("id") == point_id for item in points):
                raise ValueError(f"数据点 ID 已存在：{point_id}")
            points.append(point)
        else:
            if old_id != point_id and any(
                i != index and isinstance(item, dict) and item.get("id") == point_id
                for i, item in enumerate(points)
            ):
                raise ValueError(f"数据点 ID 已存在：{point_id}")
            points[index] = point
            if old_id != point_id:
                self._rewrite_data_point_references(spec, old_id, point_id)
        contract["version"] = 2
        contract["points"] = points
        spec["data_contract"] = contract
        validate_spec(spec)
        resolve_generation_target(spec)
        self._push_history()
        self._write_spec_to_editor(spec, change_set={
            "kinds": ["data"], "pages": [], "widget_ids": [], "hot": False, "structural": False,
        })
        self._set_status(f"已保存数据点：{point_id}")
        self.render_preview(spec)
        return {"ok": True, "point": point_id}

    def _delete_data_point(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        point_id = str(payload.get("id") or "").strip()
        if not point_id:
            raise ValueError("缺少要删除的数据点 ID")
        spec = migrate_project_to_v2(self.read_spec())
        users: list[str] = []
        for collection_name in ("pages", "components"):
            for scope in spec.get(collection_name) or []:
                if not isinstance(scope, dict):
                    continue
                scope_name = str(scope.get("name") or "")
                for widget in scope.get("widgets") or []:
                    if not isinstance(widget, dict):
                        continue
                    for field_name in ("binding", "data_bindings"):
                        binding = widget.get(field_name)
                        if not isinstance(binding, dict):
                            continue
                        for prop, raw in binding.items():
                            bound = raw if isinstance(raw, str) else raw.get("point") if isinstance(raw, dict) else None
                            if bound == point_id:
                                users.append(f"{scope_name}.{widget.get('id')}.{prop}")
        if users:
            raise ValueError(f"数据点仍被使用：{'、'.join(users)}；请先在组件属性中断开绑定")
        contract = copy.deepcopy(spec.get("data_contract") or {})
        points = [
            item for item in (contract.get("points") or [])
            if not isinstance(item, dict) or item.get("id") != point_id
        ]
        if len(points) == len(contract.get("points") or []):
            return {"ok": True, "skipped": True}
        contract["version"] = 2
        contract["points"] = points
        spec["data_contract"] = contract
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec, change_set={
            "kinds": ["data"], "pages": [], "widget_ids": [], "hot": False, "structural": False,
        })
        self._set_status(f"已删除数据点：{point_id}")
        self.render_preview(spec)
        return {"ok": True}

    def _binding_scope_name(self) -> str:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            return f"component:{scope.get('name') or ''}"
        return ""

    def _preflight_data_binding(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = project_target(self._document.spec)
        if target.max_generator_api < 3:
            return {"ok": False, "can_apply": False, "errors": [
                {"code": "binding.sdk", "message": f"LVGL {target.release} 不支持设备数据契约，请使用 LVGL 9"}
            ]}
        request = dict(payload or {})
        request.setdefault("target_page", str(self.current_page or ""))
        request.setdefault("target_scope", self._binding_scope_name())
        request.setdefault("target_ids", list(self.selected_ids or ([self.selected_widget] if self.selected_widget else [])))
        return preflight_data_binding(
            self._document.spec,
            revision=int(self._document.revision),
            payload=request,
            include_candidate=False,
        )

    def _apply_data_binding_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式不能修改数据绑定"}
        plan = payload.get("plan") if isinstance(payload.get("plan"), dict) else payload
        try:
            base_revision = int(plan.get("base_revision"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "绑定计划缺少文档版本"}
        if base_revision != int(self._document.revision):
            return {
                "ok": False, "error": "工程已发生变化，请刷新绑定预检查后重试",
                "revision_conflict": True, "revision": int(self._document.revision),
            }
        checked = preflight_data_binding(
            self._document.spec,
            revision=int(self._document.revision),
            payload=plan,
        )
        if not checked.get("can_apply"):
            checked.pop("candidate", None)
            checked.update(ok=False, error="绑定预检查未通过")
            return checked
        candidate = checked.pop("candidate")
        raw_contract = candidate.get("data_contract") if isinstance(candidate.get("data_contract"), dict) else {}
        if int(raw_contract.get("version", 1) or 1) < 2:
            candidate = migrate_project_to_v2(candidate)
        validate_spec(candidate)
        resolve_generation_target(candidate)
        self._push_history()
        self._write_spec_to_editor(
            candidate,
            change_set={
                "kind": "data_binding",
                "pages": [str(plan.get("target_page") or self.current_page or "")],
                "widgets": list(plan.get("target_ids") or []),
                "structural": str(plan.get("operation") or "") == "expose_port",
            },
            sync_editor=False,
        )
        self._set_status(f"已应用数据绑定（{len(checked.get('targets') or [])} 个控件）")
        self.render_preview(candidate)
        checked.update(ok=True, revision=int(self._document.revision))
        return checked

    def _scenario_checkpoint(self) -> dict[str, Any]:
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        self._apply_runtime_data_to_project(spec)
        controls: dict[str, dict[str, Any]] = {}
        for widget in self._runtime_page_widgets(spec):
            if not isinstance(widget, dict) or not widget.get("id"):
                continue
            values = {field: copy.deepcopy(widget.get(field)) for field in self._runtime_fields() if field in widget}
            if values:
                controls[str(widget.get("id"))] = values
            if str(widget.get("type") or "") != "component":
                continue
            component = next(
                (item for item in spec.get("components") or []
                 if isinstance(item, dict) and str(item.get("name") or "") == str(widget.get("component") or "")),
                None,
            )
            for child in (component or {}).get("widgets") or []:
                if not isinstance(child, dict) or not child.get("id"):
                    continue
                child_id = f"{widget.get('id')}/{child.get('id')}"
                effective, target = self._runtime_target_widget(spec, child_id)
                if effective is None:
                    continue
                values = {field: copy.deepcopy(effective.get(field)) for field in self._runtime_fields() if field in effective}
                if values:
                    controls[child_id] = values
        points = {
            str(row.get("id")): {
                "value": copy.deepcopy(row.get("display_value")), "source": row.get("source"),
                "device_value": copy.deepcopy(row.get("data_value")),
                "user_value": copy.deepcopy(row.get("local_value")),
                "pending": bool(row.get("pending")), "failed": copy.deepcopy(row.get("failed_value")),
            }
            for row in self._runtime_data.projection().get("points") or []
        }
        return {
            "page": str(self.current_page or ""), "focus": self._run_focus_id,
            "controls": controls, "data_points": points,
        }

    def _record_scenario_action(self, action: dict[str, Any]) -> None:
        self._scenario_session.record(action)

    def _scenario_status(self) -> dict[str, Any]:
        return self._scenario_session.status()

    def _scenario_record_start(self) -> dict[str, Any]:
        return self._scenario_session.start_recording()

    def _scenario_record_pause(self) -> dict[str, Any]:
        return self._scenario_session.pause_recording()

    def _scenario_record_resume(self) -> dict[str, Any]:
        return self._scenario_session.resume_recording()

    def _scenario_record_stop(self) -> dict[str, Any]:
        return self._scenario_session.stop_recording()

    def _scenario_export(self) -> dict[str, Any]:
        return self._scenario_session.export()

    def _scenario_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.import_text(str(payload.get("text") or ""))

    def _scenario_replay_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.start_replay(payload.get("scenario"))

    def _begin_scenario_replay(self, initial_page: str) -> dict[str, Any]:
        # This adapter owns runtime objects; ScenarioSession keeps the snapshot
        # opaque and controls when it is restored.
        backup = {
            "runtime_data": copy.deepcopy(self._runtime_data), "page_state": copy.deepcopy(self._runtime_page_state),
            "component_state": copy.deepcopy(self._runtime_component_state),
            "runtime_commands": copy.deepcopy(self._runtime_commands),
            "page": self.current_page, "history": list(self._runtime_history), "focus": self._run_focus_id,
            "run_mode": self.run_mode,
        }
        self._runtime_data = RuntimeDataSession(write_timeout_seconds=backup["runtime_data"].write_timeout_seconds)
        self._runtime_data.configure(self._document.spec, preserve=False)
        self._runtime_commands = RuntimeCommandSession()
        self._runtime_commands.configure(self._document.spec, preserve=False)
        self._runtime_page_state = {}
        self._runtime_component_state = {}
        self._runtime_history = []
        self._run_focus_id = None
        self.run_mode = True
        self._select_page(initial_page)
        return backup

    def _restore_scenario_runtime(self, backup: dict[str, Any]) -> None:
        self._runtime_data = backup["runtime_data"]
        self._runtime_commands = backup["runtime_commands"]
        self._runtime_page_state = backup["page_state"]
        self._runtime_component_state = backup["component_state"]
        self.current_page = backup["page"]
        self._runtime_history = backup["history"]
        self._run_focus_id = backup["focus"]
        self.run_mode = backup["run_mode"]

    def _refresh_scenario_runtime(self) -> None:
        self._bump_runtime_state_revision()
        self.render_preview()

    def _apply_scenario_action(self, action: dict[str, Any], request_map: dict[str, str]) -> None:
        kind = str(action.get("type") or "")
        if kind == "data":
            self._runtime_data.receive(
                str(action.get("point") or ""), action.get("value"), sequence=action.get("sequence"),
                timestamp_ms=action.get("timestamp_ms"), quality=str(action.get("quality") or "good"),
                connected=bool(action.get("connected", True)),
                write_request_id=str(action.get("write_request_id") or "") or None,
                session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "connection":
            self._runtime_data.set_connected(str(action.get("point") or ""), bool(action.get("connected")))
        elif kind == "write_confirmation":
            write_request_id = str(action.get("write_request_id") or "")
            # Request IDs are session-local.  If the replayed widget event
            # created a new pending write, bind the recorded confirmation to
            # that live request instead of treating it as stale.
            point_row = next(
                (row for row in self._runtime_data.projection().get("points") or []
                 if str(row.get("id") or "") == str(action.get("point") or "")),
                None,
            )
            pending = point_row.get("pending") if isinstance(point_row, dict) else None
            if isinstance(pending, dict) and pending.get("write_request_id"):
                write_request_id = str(pending.get("write_request_id"))
            self._runtime_data.confirm(
                str(action.get("point") or ""), write_request_id,
                accepted=bool(action.get("accepted")), value=action.get("value"), sequence=action.get("sequence"),
                reason=str(action.get("reason") or ""), session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "command":
            result = self._runtime_commands.invoke(
                str(action.get("command") or ""), copy.deepcopy(action.get("payload"))
            )
            if result.get("ok") and action.get("command_request_id"):
                request_map[str(action.get("command_request_id"))] = str(result.get("command_request_id") or "")
            if result.get("ok") and action.get("command_request_id") and action.get("accepted") is not None:
                self._runtime_commands.confirm(
                    str(result.get("command_request_id") or ""),
                    accepted=bool(action.get("accepted")),
                    result=copy.deepcopy(action.get("result")),
                    reason=str(action.get("reason") or ""),
                )
        elif kind == "command_confirmation":
            request_id = request_map.get(
                str(action.get("command_request_id") or ""),
                str(action.get("command_request_id") or ""),
            )
            self._runtime_commands.confirm(
                str(request_id),
                accepted=bool(action.get("accepted")),
                result=copy.deepcopy(action.get("result")),
                reason=str(action.get("reason") or ""),
                session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "navigate":
            self._select_page(str(action.get("page") or ""))
        elif kind == "back":
            target = str(action.get("page") or "")
            if not target:
                target = str(
                    self._runtime_history.pop()
                    if self._runtime_history
                    else self._document.spec.get("initial_page") or ""
                )
            self._select_page(target)
        elif kind in {"widget_event", "key"}:
            target = action.get("target") if isinstance(action.get("target"), dict) else {}
            widget_id = str(target.get("widget_id") or "")
            instance_path = str(target.get("instance_path") or "").strip("/")
            # The portable scenario format stores component instance and
            # child IDs separately.  Runtime hit testing still consumes its
            # compact instance/child form, so compose it only at dispatch.
            if instance_path and widget_id and "/" not in widget_id:
                widget_id = f"{instance_path}/{widget_id}"
            if kind == "key":
                self._apply_run_key(widget_id, str(action.get("key") or ""))
            else:
                self._run_canvas_event(widget_id, str(action.get("event") or "clicked"), action.get("value"),
                                       click_source=str(action.get("click_source") or "direct"))
        elif kind == "wait":
            self._runtime_data.tick()
            self._runtime_commands.tick()

    def _scenario_replay_step(self) -> dict[str, Any]:
        return self._scenario_session.step()

    def _scenario_replay_continue(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.continue_replay(int(payload.get("max_actions") or 10_000))

    def _scenario_replay_stop(self) -> dict[str, Any]:
        return self._scenario_session.stop_replay()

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
            return asset or PLACEHOLDER_IMAGE_NAME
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

    def _command_focus_issue(self, payload: dict[str, Any]) -> dict[str, Any]:
        page_id = str(payload.get("page_id") or "")
        widget_id = str(payload.get("widget_id") or "")
        prop = str(payload.get("property") or "")
        if page_id.startswith("component:"):
            name = page_id.split(":", 1)[1]
            self._enter_component_definition(name)
        elif page_id:
            if self._edit_scope:
                self.exit_edit_scope()
            self._select_page(page_id)
        if widget_id:
            self._select_ids([widget_id])
        focus_property = prop
        if prop in {"events", "event"} or prop.startswith("events."):
            focus_property = "event_action"
        elif prop in {"page", "event_page"}:
            focus_property = "event_page"
        elif prop in {"target", "event_target"}:
            focus_property = "event_target"
        return {
            "ok": True,
            "page_id": page_id,
            "widget_id": widget_id,
            "property": prop,
            "focus_property": focus_property,
        }

    def _enter_component_definition(self, component_name: str) -> None:
        """按组件定义名进入编辑作用域（问题定位用，可不依赖当前选中实例）。"""
        name = str(component_name or "")
        spec = self._document.spec
        if not name or not any(
            isinstance(item, dict) and str(item.get("name") or "") == name
            for item in (spec.get("components") or [])
        ):
            self._set_status(f"未找到组件定义: {name or '?'}")
            return
        instance_id = ""
        for page in spec.get("pages") or []:
            if str(page.get("name") or "") != str(self.current_page or ""):
                continue
            for widget in page.get("widgets") or []:
                if (
                    isinstance(widget, dict)
                    and widget.get("type") == "component"
                    and str(widget.get("component") or "") == name
                ):
                    instance_id = str(widget.get("id") or "")
                    break
            if instance_id:
                break
        self._edit_scope = {
            "kind": "component",
            "name": name,
            "instance_id": instance_id,
            "label": f"组件 {name}" + (f"（实例 {instance_id}）" if instance_id else ""),
        }
        self.selected_ids = []
        self.selected_widget = None
        self._set_status(f"已进入组件定义：{name}")
        self.render_preview()

    def _schedule_auto_preview(self) -> None:
        # 编辑路径会调用此方法；未保存标记以内容基线为准，但调度本身表示有待提交编辑。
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
        self._set_status(localized_text("就绪", language))

    def _walk_widgets(self, _root: object) -> list:
        open_btn = DummyStatus()
        open_btn.configure(text=localized_text("打开", str(self.language_var.get())))
        save_btn = DummyStatus()
        save_btn.configure(text=localized_text("保存 DSL", str(self.language_var.get())))
        return [open_btn, save_btn, self.status, self.chrome_summary, self.widget_list_hint]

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
            "lvgl_version": project["lvgl_version"],
            "screen": copy.deepcopy(project["screen"]),
            "components": copy.deepcopy(project.get("components", [])),
            "widgets": page.get("widgets", []),
        }

    def _active_widgets(self, spec: dict) -> list:
        # ui_state/build-preview repeatedly asks for the active page. Avoid
        # rebuilding page projections and component copies on every field.
        if spec is self._document.spec:
            scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
            scope_key = str(scope.get("name") or "") if scope and scope.get("kind") == "component" else ""
            key = (int(self._document.revision), str(self.current_page), scope_key)
            if getattr(self, "_active_widget_cache_key", None) == key:
                return getattr(self, "_active_widget_cache", [])
            if scope_key:
                widgets = []
                for component in spec.get("components") or []:
                    if isinstance(component, dict) and str(component.get("name") or "") == scope_key:
                        widgets = list(component.get("widgets") or [])
                        break
            else:
                pages = spec.get("pages") or []
                page = next((item for item in pages if item.get("name") == self.current_page), None)
                if page is None and pages:
                    page = pages[0]
                widgets = list((page or {}).get("widgets") or [])
            self._active_widget_cache_key = key
            self._active_widget_cache = widgets
            self._active_widget_by_id = {str(item.get("id")): item for item in widgets if item.get("id")}
            children: dict[str, list[dict]] = {wid: [] for wid in self._active_widget_by_id}
            for item in widgets:
                parent = str(widget_parent_id(item) or "")
                if parent in children:
                    children[parent].append(item)
            self._active_widget_children = children
            return widgets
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
        self._set_status(f"已进入组件定义：{name}（修改影响全部实例）")
        self.render_preview()

    def exit_edit_scope(self) -> bool:
        if not self._edit_scope:
            return False
        instance_id = str(self._edit_scope.get("instance_id") or "")
        self._edit_scope = None
        self.selected_ids = [instance_id] if instance_id else []
        self.selected_widget = instance_id or None
        self._set_status("已退出组件定义编辑")
        self.render_preview()
        return True

    def read_spec(self) -> dict:
        spec = copy.deepcopy(self._document.spec)
        spec["framework"] = "lvgl"
        spec.pop("qt_version", None)
        if not isinstance(spec.get("screen"), dict):
            w, h = self._screen_size(self._document.spec)
            spec["screen"] = {"width": w, "height": h}
        validate_spec(spec)
        return spec

    @staticmethod
    def _derive_change_set(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
        """Describe the smallest affected scopes for diagnostics/preview.

        The editor still accepts whole-spec mutations from legacy Tk handlers;
        this adapter turns those mutations into a compact ChangeSet so newer
        workers can avoid treating a one-field edit as a project-wide change.
        Unknown top-level changes remain conservative and are marked structural.
        """
        hot_fields = {
            "x", "y", "width", "height", "text", "value", "min_value", "max_value",
            "checked", "visible", "locked", "bg_color", "text_color", "border_color",
            "border_width", "radius", "opa", "font_size", "font_family", "pad_all",
            "external_control",
        }
        pages: set[str] = set()
        widget_ids: set[str] = set()
        kinds: set[str] = set()
        structural = False
        data_changed = False

        def compare_scope(scope_name: str, old_items: Any, new_items: Any, *, component: bool = False) -> None:
            nonlocal structural, data_changed
            old_order = [str(item.get("name")) for item in (old_items or []) if isinstance(item, dict) and item.get("name") is not None]
            new_order = [str(item.get("name")) for item in (new_items or []) if isinstance(item, dict) and item.get("name") is not None]
            if old_order != new_order:
                structural = True
                kinds.add("structure")
            old_map = {
                str(item.get("name")): item
                for item in (old_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            } if component else {
                str(item.get("name")): item
                for item in (old_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            }
            new_map = {
                str(item.get("name")): item
                for item in (new_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            }
            for name in set(old_map) | set(new_map):
                old_scope = old_map.get(name)
                new_scope = new_map.get(name)
                scope_id = f"component:{name}" if component else name
                if old_scope == new_scope:
                    continue
                pages.add(scope_id)
                old_widgets = (old_scope or {}).get("widgets") or []
                new_widgets = (new_scope or {}).get("widgets") or []
                old_by_id = {str(w.get("id")): w for w in old_widgets if isinstance(w, dict) and w.get("id")}
                new_by_id = {str(w.get("id")): w for w in new_widgets if isinstance(w, dict) and w.get("id")}
                for wid in set(old_by_id) | set(new_by_id):
                    left, right = old_by_id.get(wid), new_by_id.get(wid)
                    if left == right:
                        continue
                    widget_ids.add(wid)
                    if left is None or right is None:
                        structural = True
                        kinds.add("structure")
                        continue
                    changed = set(left) | set(right)
                    changed_fields = {key for key in changed if left.get(key) != right.get(key)}
                    # style values are exposed as flat Inspector fields.
                    if "style" in changed_fields:
                        old_style = left.get("style") if isinstance(left.get("style"), dict) else {}
                        new_style = right.get("style") if isinstance(right.get("style"), dict) else {}
                        changed_fields.discard("style")
                        changed_fields.update({key for key in set(old_style) | set(new_style) if old_style.get(key) != new_style.get(key)})
                    if "external_control" in changed_fields or "binding" in changed_fields or "data_bindings" in changed_fields:
                        data_changed = True
                    if changed_fields and changed_fields.issubset(hot_fields):
                        kinds.add("hot")
                    else:
                        structural = True
                        kinds.add("structure")
            if set(old_map) != set(new_map):
                structural = True
                kinds.add("structure")

        compare_scope("pages", before.get("pages"), after.get("pages"))
        compare_scope("components", before.get("components"), after.get("components"), component=True)
        ignored = {"pages", "components"}
        if any(before.get(key) != after.get(key) for key in set(before) | set(after) if key not in ignored):
            # Screen and generator changes affect the active scene/diagnostics;
            # keep the normal structural path for correctness.
            structural = True
            kinds.add("structure")
        if not kinds:
            kinds.add("hot")
        return {
            "kinds": sorted(kinds),
            "pages": sorted(pages),
            "widget_ids": sorted(widget_ids),
            "hot": kinds == {"hot"},
            "structural": structural,
            "data_changed": data_changed or structural,
        }

    def _write_spec_to_editor(
        self,
        spec: dict,
        *,
        mark_dirty: bool = True,
        change_set: dict[str, Any] | None = None,
        sync_editor: bool | None = None,
    ) -> None:
        before = self._document.spec
        spec = {**spec, "framework": "lvgl"}
        resolve_generation_target(spec)
        spec.pop("qt_version", None)
        self._last_change_set = dict(change_set or self._derive_change_set(before, spec))
        proposal = plan_prevalidated_change(self._document, diff_docs(before, spec))
        self._last_transaction = apply_change(self._document, proposal, change_set=self._last_change_set)
        spec = self._document.spec
        self.target_version_var.set(f"LVGL {project_target(spec).release}")
        # Reconcile contract edits while retaining valid live data.  Removed
        # points and type changes are discarded by the session; its values are
        # never written back to the immutable document.
        needs_data_reconfigure = (
            bool(self._last_change_set.get("structural", True))
            or bool(self._last_change_set.get("data_changed", True))
            or before.get("data_contract") != spec.get("data_contract")
            or before.get("model") != spec.get("model")
        )
        if needs_data_reconfigure:
            self._runtime_data.configure(spec, preserve=True)
            self._runtime_commands.configure(spec, preserve=True)
            self._runtime_data.set_active_page(spec, str(self.current_page or ""))
            self._prune_runtime_page_state_for_bindings(spec)
        self._invalidate_runtime_page_state(before, spec)
        self._sync_screen_state(spec)
        if hasattr(self.editor, "invalidate"):
            self.editor.invalidate()
        elif sync_editor:
            canonical_text = canonical_dsl_text(spec)
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", canonical_text)
        if mark_dirty:
            if sync_editor is True or self._last_transaction is None:
                self._cached_spec_fingerprint = None
                self._refresh_dirty_from_baseline()
            else:
                # Avoid pretty-printing the whole project on every edit.
                self._dirty = True
                self._schedule_recovery_draft()
        else:
            self._capture_save_baseline(path=self._document_path)

    def _snapshot(self) -> tuple:
        # ProjectDocument revisions are immutable after publication: edit
        # paths operate on a copy before replacing the root.  Keep the root
        # reference in history so a one-field edit does not clone a 2,000
        # widget project.
        w, h = self._screen_size(self._document.spec)
        return (self._document.spec, str(w), str(h), self.current_page)

    def _restore_snapshot(self, snapshot: tuple) -> None:
        self._history_suspended = True
        try:
            spec, _width, _height, page = snapshot
            # project_id is the document's identity, not undoable content: an
            # undo after Save As must not hand the copy its original's ID back.
            current_id = str(self._document.spec.get("project_id") or "").strip()
            if current_id and isinstance(spec, dict) and spec.get("project_id") != current_id:
                spec = {**spec, "project_id": current_id}
            self.current_page = page
            self._sync_screen_state(spec)
            self._write_spec_to_editor(spec, sync_editor=True)
            self.render_preview(spec)
        finally:
            self._history_suspended = False

    def _push_history(self) -> None:
        if not self._history_suspended:
            self._history.append(self._snapshot())
            self._history = self._history[-50:]
            self._redo_history.clear()

    def _undo_edit(self, event: Any | None = None) -> str | dict[str, Any] | None:
        if event is not None and getattr(event, "widget", None) is self.editor:
            return "break"
        if not self._history:
            return {"ok": True, "skipped": True}
        self._redo_history.append(self._snapshot())
        self._restore_snapshot(self._history.pop())
        self._set_status("已撤销操作")
        # A keyboard binding needs Tk's ``break`` sentinel, but the WebView2
        # command protocol needs a request-id-bearing object. Returning the
        # latter here lets commandAsync resolve instead of waiting forever.
        return {"ok": True}

    def _redo_edit(self) -> str | dict[str, Any] | None:
        if not self._redo_history:
            return {"ok": True, "skipped": True}
        self._history.append(self._snapshot())
        self._restore_snapshot(self._redo_history.pop())
        self._set_status("已重做操作")
        return {"ok": True}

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
        from domain.layout_engine import resolve_dimension
        px, _mode = resolve_dimension(value, int(available), content_fallback=int(content))
        return float(px)

    def _layout_widget_size(self, widget: dict, widgets: list, seen: set[str] | None = None) -> tuple[float, float]:
        from domain.layout_engine import resolve_page_layout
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

    def _arrange_roots(self, by_id: dict[str, dict]) -> list[str]:
        """Move selected ancestors as units; never move a locked or layout-managed root."""
        if len(self.selected_ids) < 2 or self.run_mode:
            return []
        selected = set(self.selected_ids)
        roots = []
        for wid in self.selected_ids:
            widget = by_id.get(wid)
            if not widget or widget.get("locked"):
                return []
            parent = by_id.get(widget_parent_id(widget))
            ancestor = parent
            while ancestor and ancestor["id"] not in selected:
                if ancestor.get("locked"):
                    return []
                ancestor = by_id.get(widget_parent_id(ancestor))
            if ancestor:
                continue
            if parent and (parent.get("layout") or {}).get("type") in ("flex", "grid"):
                return []
            roots.append(wid)
        return roots

    def _arrange_selection(self, payload: dict) -> None:
        from domain.project import validate_editable_widget_values
        if self.run_mode:
            raise ValueError("请先返回编辑模式")
        if (payload.get("revision", self._document.revision) != self._document.revision
                or payload.get("asset_context_token", self._resources.token) != self._resources.token):
            raise ValueError("工程已改变，请重新打开设置")
        if (payload.get("target_ids") != self.selected_ids or payload.get("target_page") != self.current_page
                or payload.get("target_scope") != (self._edit_scope or {}).get("name", "")):
            raise ValueError("选区已改变，请重新选择对齐对象")
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            raise ValueError("当前页面不存在")
        index_by_id = {str(w.get("id")): i for i, w in enumerate(widgets) if isinstance(w, dict) and w.get("id")}
        by_id = widgets_by_id(widgets)
        roots = self._arrange_roots(by_id)
        design_tokens = spec.get("design_tokens", {})
        if "edits" in payload:
            field, edits = payload.get("field"), payload["edits"]
            if (field not in ("x", "y", "width", "height") or len(roots) < 2 or not isinstance(edits, dict)
                    or not edits.keys() <= set(roots) or any(type(v) is not int for v in edits.values())):
                raise ValueError("排版目标已改变或几何值无效")
            ops: list[dict[str, Any]] = []
            affected_ids: list[str] = []
            affected_indices: list[int] = []
            for wid, value in edits.items():
                widget = by_id[wid]
                if widget.get(field) == value:
                    continue
                candidate = {**widget, field: value}
                validate_editable_widget_values(candidate, design_tokens=design_tokens)
                idx = index_by_id[wid]
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                ops.append({"op": "replace" if field in widget else "add", "path": f"{prefix}/{field}", "value": value})
                affected_ids.append(wid)
                affected_indices.append(idx)
            if ops:
                self._commit_widget_cow_ops(
                    ops, affected_ids=affected_ids, affected_indices=affected_indices, record_history=True
                )
            return
        modes = {
            "left": ("x", "w", 0), "hcenter": ("x", "w", .5), "right": ("x", "w", 1),
            "top": ("y", "h", 0), "vcenter": ("y", "h", .5), "bottom": ("y", "h", 1),
            "hspace": ("x", "w", None), "vspace": ("y", "h", None),
        }
        mode = payload.get("mode")
        if mode not in modes:
            raise ValueError("未识别的对齐方式")
        axis, size, fraction = modes[mode]
        if len(roots) < (3 if fraction is None else 2):
            raise ValueError("对齐需要两个可自由移动的控件，等距分布需要三个")
        scene = self.build_preview_scene(spec, include_program=False)
        boxes = {node["id"]: node for node in scene["nodes"]}
        if fraction is None:
            roots.sort(key=lambda wid: boxes[wid][axis])
            first, last = boxes[roots[0]], boxes[roots[-1]]
            occupied = sum(boxes[wid][size] for wid in roots[:-1])
            gap = (last[axis] - first[axis] - occupied) / (len(roots) - 1)
            position = first[axis] + first[size] + gap
            positions = {}
            for wid in roots[1:-1]:
                positions[wid] = round(position)
                position += boxes[wid][size] + gap
        else:
            start = min(boxes[wid][axis] for wid in roots)
            end = max(boxes[wid][axis] + boxes[wid][size] for wid in roots)
            positions = {wid: round(start + fraction * (end - start - boxes[wid][size])) for wid in roots}
        ops = []
        affected_ids = []
        affected_indices = []
        for wid, position in positions.items():
            if position != boxes[wid][axis]:
                widget = by_id[wid]
                offset = widget.get(axis, 0)
                if isinstance(offset, str) and offset.endswith("%"):
                    parent = boxes.get(widget_parent_id(widget))
                    extent = parent[size] if parent else scene["screen"]["width" if axis == "x" else "height"]
                    offset = round(extent * float(offset[:-1]) / 100)
                new_val = int(offset) + position - boxes[wid][axis]
                candidate = {**widget, axis: new_val}
                validate_editable_widget_values(candidate, design_tokens=design_tokens)
                idx = index_by_id[wid]
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}", "value": new_val})
                affected_ids.append(wid)
                affected_indices.append(idx)
        if ops:
            self._commit_widget_cow_ops(
                ops, affected_ids=affected_ids, affected_indices=affected_indices, record_history=True
            )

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
        # Page management is a design-time document change.  It must start
        # from an owned copy, never the copy-on-write view used by Run mode.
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
        for overlay in project.get("overlays", ()):
            for key in ("buttons", "show_on"):
                if key not in overlay:
                    continue
                if new is None:
                    overlay[key] = [ref for ref in overlay[key] if ref.get("page") != old]
                else:
                    for ref in overlay[key]:
                        if ref.get("page") == old:
                            ref["page"] = new
        for page in (*project.get("pages", ()), *project.get("components", ())):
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

    def _rewrite_widget_ids(self, spec: dict, widgets: list, old: str, new: str) -> None:
        if self._edit_scope:
            definition = next(c for c in spec["components"] if c["name"] == self._edit_scope["name"])
            refs = definition.get("prop_bindings", {}).values()
        else:
            page = next((p for p in spec.get("pages", ()) if p["name"] == self.current_page), spec)
            refs = [ref for t in page.get("timelines", ()) for ref in (t["trigger"], *t["tracks"])]
            refs.extend(ref for o in spec.get("overlays", ()) for ref in o.get("show_on", ()) if ref["page"] == self.current_page)
        for ref in refs:
            if ref.get("widget") == old:
                ref["widget"] = new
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
            remapped: dict[str, dict[str, Any]] = {}
            for target, fields in self._runtime_component_state.items():
                remapped[target.replace(old + "/", new + "/", 1) if target.startswith(old + "/") else target] = fields
            self._runtime_component_state = remapped

        self._page_mutation(action)
        self._set_status(f"页面已重命名为 {new}")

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
            for target in list(self._runtime_component_state):
                if target.startswith(old + "/"):
                    self._runtime_component_state.pop(target, None)
            self.selected_widget = None
            self.selected_ids = []

        self._page_mutation(action)
        self._set_status(f"已删除页面 {old}")

    def _rename_widget(self, widget_id: str, name: str) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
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
        self._rewrite_widget_ids(spec, widgets, old, new)
        self.selected_widget = new
        self.selected_ids = [new]
        validate_spec(spec)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"控件已重命名为 {new}")

    def _refresh_page_list(self, spec: dict | None = None) -> None:
        return None

    def validate(self) -> None:
        try:
            spec = self.read_spec()
        except ValueError as exc:
            self._set_status(f"校验失败: {exc}")
            self._log(f"校验失败: {exc}")
            return
        issues = diagnose_project(
            spec,
            resources=self._resources,
            generator=self._generator_api_version(spec),
            revision=int(self._document.revision),
        )
        errors = sum(1 for item in issues if item.level == "error")
        warnings = sum(1 for item in issues if item.level == "warning")
        self._ui_analysis_cache = self._compute_ui_analysis(spec, int(self._document.revision))
        if errors:
            self._set_status(f"校验失败：{errors} 个错误，{warnings} 个警告")
        elif warnings:
            self._set_status(f"校验通过（有 {warnings} 个警告）")
        else:
            self._set_status("DSL 校验通过")
        self._log(self._status_text())

    def _widget_place_defaults(self, widget_type: str, spec: dict, asset: str | None = None) -> tuple[str, str, int, int]:
        screen = spec.get("screen", {"width": 320, "height": 240})
        defaults = {
            "spinbox": ("setpoint", "", 130, 42), "line": ("line", "", 120, 8),
            "spangroup": ("rich_text", "", 150, 40),
            "label": ("label", "新文本", 120, 28),
            "button": ("button", "按钮", 112, 36),
            "slider": ("slider", "", 180, 10),
            "container": ("container", "", 180, 100),
            "custom_container": ("custom_container", "", 200, 100),
            "image": ("image", "", min(100, int(screen["width"])), min(80, int(screen["height"]))),
            "component": ("component", "", 120, 48),
            "switch": ("switch", "", 50, 26), "checkbox": ("checkbox", "选项", 110, 26),
            "bar": ("bar", "", 180, 10), "arc": ("arc", "", 108, 108),
            "dropdown": ("dropdown", "标准模式\n节能模式\n性能模式", 140, 36), "roller": ("roller", "低速\n中速\n高速\n自动", 112, 96),
            "textarea": ("textarea", "输入文本", 160, 44), "keyboard": ("keyboard", "", 240, 120),
            "list": ("list", "", 180, 120), "table": ("table", "参数|数值\n温度|24 °C\n转速|1200", 200, 112),
            "tabview": ("tabview", "概览\n参数\n日志", 240, 150),
            "tileview": ("tileview", "", 220, 140), "chart": ("chart", "", 200, 120), "scale": ("scale", "", 160, 40),
            "meter": ("meter", "", 120, 120), "spinner": ("spinner", "", 56, 56), "led": ("led", "", 24, 24),
        }
        if widget_type not in defaults:
            raise ValueError(f"未知控件类型: {widget_type}")
        prefix, text, width, height = defaults[widget_type]
        if widget_type == "image":
            asset = self._place_asset_for(widget_type, asset)
            if not asset:
                raise ValueError("图片控件需要 asset")
        return prefix, text, width, height

    @staticmethod
    def _board_targets_catalog() -> list[dict[str, str]]:
        from codegen.board_scaffolds import board_targets_catalog
        return board_targets_catalog()

    def _widget_type_caption(self, widget_type: str) -> str:
        return WIDGET_TYPE_LABELS.get(widget_type, widget_type)

    def _set_page_background(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if self._edit_scope or payload.get("page") != self.current_page:
            raise ValueError("当前页面已改变，请重新选择背景色")
        page = next(p for p in spec["pages"] if p["name"] == self.current_page)
        color = payload.get("color")
        if color != "" and not color_ref(color):
            raise ValueError("页面背景色必须是 #RRGGBB 或工程配色令牌")
        style = page.setdefault("style", {})
        if color:
            style["bg_color"] = color if color.startswith("$") else color.upper()
        else:
            theme = get_theme_preset(page.get("theme") or "")
            if theme:
                style["bg_color"] = theme.screen_bg
            else:
                style.pop("bg_color", None)
                if not style:
                    page.pop("style")
        self._commit_project_setting(spec)

    def _command_apply_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            message = "运行模式为只读，请切换到设计模式"
            self._set_status(message)
            return {"ok": False, "error": message}
        theme_id = str(payload.get("theme_id") or "").strip()
        scope = str(payload.get("scope") or "page").strip()
        spec = self.read_spec()
        theme, pages_updated, widgets_updated = apply_theme_to_spec(
            spec,
            theme_id,
            scope=scope,
            page_name=self.current_page,
        )
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        scope_label = f"全工程（{pages_updated} 页）" if scope == "project" else f"当前页（{self.current_page}）"
        self._set_status(f"已将主题「{theme.name}」套用到{scope_label}，共更新 {widgets_updated} 个控件")
        return {"ok": True, "theme_id": theme.id, "scope": scope, "pages": pages_updated, "widgets": widgets_updated}

    def _command_insert_template(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            message = "运行模式为只读，请切换到设计模式"
            self._set_status(message)
            return {"ok": False, "error": message}
        template_id = str(payload.get("template_id") or "").strip()
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        screen = spec.get("screen") or {"width": 320, "height": 240}
        existing_ids = {str(item.get("id")) for item in widgets}
        parent = None if template_id == "top_nav" else self._nest_parent_id(spec)
        parent_w = None
        parent_h = None
        if parent:
            host = widgets_by_id(widgets).get(parent) or {}
            parent_w = int(host.get("width") or 0) or None
            parent_h = int(host.get("height") or 0) or None
        same_prefix = sum(1 for item in widgets if str(item.get("id") or "").startswith(template_id))
        root_id, created = build_composite_template(
            template_id,
            existing_ids,
            int(screen.get("width") or 320),
            int(screen.get("height") or 240),
            parent=parent,
            parent_width=parent_w,
            parent_height=parent_h,
            theme_id=active_theme_id(spec, self.current_page) or None,
            offset_index=same_prefix,
        )
        widgets.extend(created)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_widget = root_id
        self.selected_ids = [root_id]
        self.selected_image_widget = None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"已插入组合模板（{len(created)} 个控件），可直接拖动整体位置")
        return {"ok": True, "template_id": template_id, "root_id": root_id, "count": len(created)}

    def _add_standard_widget(self, widget_type: str) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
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
            self._set_status(f"已在 {parent} 中添加「{caption}」")
        else:
            self._set_status(f"已添加「{caption}」；选中容器后再添加可成为子控件")

    def _arm_place(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
            return
        asset = self._place_asset_for(widget_type, asset)
        self._start_widget_placement(widget_type, asset)
        self._set_status(f"点击画布放置「{self._widget_type_caption(widget_type)}」；Esc 取消")

    def _start_widget_placement(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            return
        self._place_tool = {"type": widget_type, "asset": self._place_asset_for(widget_type, asset)}

    def _cancel_widget_placement(self, silent: bool = False) -> None:
        self._place_tool = None
        self._place_hover = None
        if not silent:
            self._set_status("已取消放置")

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
        prefix, text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        if widget_type == "component":
            if self._edit_scope:
                raise ValueError("不能在组件定义内嵌套组件实例")
            definition = next((c for c in spec.get("components", []) if c["name"] == component), None)
            if not definition:
                raise ValueError("组件定义不存在")
            width = int(definition.get("width") or width)
            height = int(definition.get("height") or height)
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
        if widget_type == "chart":
            widget["samples"] = list(DEFAULT_SAMPLES)
        if widget_type == "image":
            widget["asset"] = normalize_asset_name(asset or "")
        if widget_type == "component":
            widget["component"] = component or ""
        if widget_type in {"slider", "bar", "arc"}:
            widget["min_value"] = 0
            widget["max_value"] = 100
            widget["value"] = 65 if widget_type == "arc" else 50
        if widget_type == "dropdown":
            widget["value"] = 0
        if widget_type == "roller":
            widget["value"] = 1
        if widget_type == "led":
            widget["checked"] = True
        active_theme = get_theme_preset(active_theme_id(spec, self.current_page))
        if active_theme is not None:
            apply_theme_to_widget(widget, active_theme, screen_width=int(spec.get("screen", {}).get("width") or 320))
        widgets.append(widget)
        link_keyboard_and_textarea(widgets, widget)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_widget = widget_id
        self.selected_ids = [widget_id]
        self.selected_image_widget = widget_id if widget_type == "image" else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _delete_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self.selected_widget:
            return "break" if self.run_mode else None
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        drop: set[str] = set()
        for widget_id in self.selected_ids or [self.selected_widget]:
            if widget_id not in drop:
                drop.update(descendant_ids(widget_id, widgets))
        remaining = [item for item in widgets if item["id"] not in drop]
        if len(remaining) == len(widgets):
            return None
        self._write_project_page_widgets(spec, remaining)
        # Reject dangling references before changing selection or undo/redo.
        validate_spec(spec)
        self._push_history()
        self.selected_widget = None
        self.selected_ids = []
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _selection_subtree(self, spec: dict) -> list[dict]:
        selected = self._selected_widgets(spec)
        widgets = self._active_widgets(spec)
        selected_ids = {item["id"] for item in selected}
        roots = [item for item in selected if widget_parent_id(item) not in selected_ids]
        ids: set[str] = set()
        for root in roots:
            ids.update(descendant_ids(str(root.get("id")), widgets))
        return [item for item in widgets if item["id"] in ids]

    def _copy_selected(self, event: Any | None = None) -> str | None:
        source = self._selection_subtree(self._document.spec)
        if not source:
            return None
        self._clipboard_widgets = copy.deepcopy(source)
        return "break"

    def _duplicate_selected(self) -> str | None:
        if self.run_mode:
            return None
        spec = self.read_spec()
        source = self._selection_subtree(spec)
        return self._insert_copies(spec, source, keep_parent=True) if source else None

    def _paste_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self._clipboard_widgets:
            return None
        return self._insert_copies(self.read_spec(), self._clipboard_widgets, keep_parent=False)

    def _insert_copies(self, spec: dict, source: list[dict], *, keep_parent: bool) -> str:
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        existing = set(by_id)
        mapping: dict[str, str] = {}
        for item in source:
            old = str(item["id"])
            candidate = old + "_copy"
            n = 2
            while candidate in existing:
                candidate = f"{old}_copy_{n}"
                n += 1
            mapping[old] = candidate
            existing.add(candidate)
        copies = []
        scene = None
        for item in source:
            duplicate = copy.deepcopy(item)
            old = str(duplicate["id"])
            duplicate["id"] = mapping[old]
            parent = widget_parent_id(duplicate)
            if parent in mapping:
                duplicate["parent"] = mapping[parent]
            else:
                if not keep_parent:
                    duplicate.pop("parent", None)
                host = by_id.get(duplicate.get("parent"), {})
                if (host.get("layout") or {}).get("type") not in {"flex", "grid"}:
                    for axis, size, dimension in (("x", "w", "width"), ("y", "h", "height")):
                        offset = duplicate.get(axis, 0)
                        if isinstance(offset, str) and offset.endswith("%"):
                            if scene is None:
                                scene = self.build_preview_scene(spec, include_program=False)
                            box = next((n for n in scene["nodes"] if n["id"] == host.get("id")), None)
                            extent = box[size] if box else scene["screen"][dimension]
                            offset = round(float(offset[:-1]) * extent / 100)
                        duplicate[axis] = int(offset if offset not in ("content", "auto") else 0) + 8
            target = duplicate.get("target")
            if isinstance(target, str) and target in mapping:
                duplicate["target"] = mapping[target]
            for binding in (duplicate.get("events") or {}).values():
                target = binding.get("target")
                if isinstance(target, str) and target in mapping:
                    binding["target"] = mapping[target]
            copies.append(duplicate)
        widgets.extend(copies)
        for item in copies:
            link_keyboard_and_textarea(widgets, item)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_ids = [mapping[item["id"]] for item in source if widget_parent_id(item) not in mapping]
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
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            return None
        movers = self._selected_widgets(spec)
        if not movers:
            return None
        index_by_id = {str(w.get("id")): i for i, w in enumerate(widgets) if isinstance(w, dict) and w.get("id")}
        by_id = widgets_by_id(widgets)
        absolute_movers = []
        for widget in movers:
            parent = by_id.get(str(widget_parent_id(widget) or ""))
            parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
            if str(parent_layout.get("type") or "absolute") in {"flex", "grid"}:
                continue
            absolute_movers.append(widget)
        if not absolute_movers:
            self._set_status("Flex/Grid 子控件请用拖动重排，不能用方向键改绝对坐标")
            return "break"
        ops: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        affected_indices: list[int] = []
        for widget in absolute_movers:
            wid = str(widget.get("id") or "")
            idx = index_by_id.get(wid)
            if idx is None:
                continue
            ax, ay = widget_abs_xy(widget, widgets)
            candidate = dict(widget)
            self._set_abs_xy(candidate, widgets, ax + dx, ay + dy)
            prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
            changed_any = False
            for axis in ("x", "y"):
                if candidate.get(axis) != widget.get(axis):
                    ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}", "value": candidate[axis]})
                    changed_any = True
            if changed_any:
                affected_ids.append(wid)
                affected_indices.append(idx)
        if not ops:
            return "break"
        now = time.monotonic()
        stamp = getattr(self, "_nudge_stamp", None)
        record_history = stamp is None or now - stamp > 0.4
        self._nudge_stamp = now
        self._commit_widget_cow_ops(
            ops,
            affected_ids=affected_ids,
            affected_indices=affected_indices,
            record_history=record_history,
        )
        return "break"

    def _apply_canvas_geometry_intent(self, intent: dict) -> None:
        widget_id = str(intent.get("id") or "")
        if self.run_mode or not widget_id:
            return
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        if widget is None or collection_path is None:
            return
        kind = str(intent.get("type"))
        parent = by_id.get(str(widget_parent_id(widget) or ""))
        parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
        layout_managed = str(parent_layout.get("type") or "absolute") in {"flex", "grid"}
        if kind == "resize":
            if layout_managed:
                self._set_status("Flex/Grid 子控件尺寸由布局管理")
                return
            candidate = dict(widget)
            self._set_resize_geometry(candidate, widgets, intent)
            patch = {key: candidate[key] for key in ("x", "y", "width", "height") if key in candidate}
            if self._apply_hot_widget_patch_cow(patch, [widget_id], record_history=True) is not None:
                return
        if kind == "move":
            if layout_managed:
                self._set_status("Flex/Grid 子控件请用拖动重排，不能写绝对坐标")
                return
            abs_x = int(intent.get("x", widget.get("x", 0)))
            abs_y = int(intent.get("y", widget.get("y", 0)))
            cx = abs_x + max(1, int(widget.get("width") or 1)) / 2
            cy = abs_y + max(1, int(widget.get("height") or 1)) / 2
            exclude = descendant_ids(widget_id, widgets)
            host = self._deepest_container_at(widgets, cx, cy, exclude=exclude)
            new_parent = str(host.get("id")) if host else None
            old_parent = widget.get("parent") or None
            candidate = dict(widget)
            if new_parent:
                candidate["parent"] = new_parent
            else:
                candidate.pop("parent", None)
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            self._set_abs_xy(candidate, widgets, abs_x, abs_y)
            changes = diff_docs(widget, candidate)
            if not changes:
                return
            idx = next((i for i, w in enumerate(widgets) if isinstance(w, dict) and w.get("id") == widget_id), None)
            if idx is not None:
                prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
                for ch in changes:
                    ch["path"] = prefix + ch["path"]
                self._commit_widget_cow_ops(
                    changes,
                    affected_ids=[widget_id],
                    affected_indices=[idx],
                    record_history=True,
                    structural=(new_parent != old_parent),
                )
                return
        self._push_history()
        full_spec = self.read_spec()
        full_widgets = self._active_widgets(full_spec)
        full_widget = widgets_by_id(full_widgets).get(widget_id)
        if full_widget is None:
            return
        self._set_resize_geometry(full_widget, full_widgets, intent)
        validate_spec(full_spec)
        self._write_project_page_widgets(full_spec, full_widgets)
        self._write_spec_to_editor(full_spec)
        self.render_preview(full_spec)

    def _set_resize_geometry(self, widget: dict, widgets: list, intent: dict) -> None:
        if "x" in intent or "y" in intent:
            self._set_abs_xy(widget, widgets, int(intent.get("x", widget.get("x", 0))),
                             int(intent.get("y", widget.get("y", 0))))
        widget["width"] = max(1, int(intent.get("width", widget.get("width", 1))))
        widget["height"] = max(1, int(intent.get("height", widget.get("height", 1))))

    def _apply_canvas_move_many(self, intent: dict[str, Any]) -> None:
        """一次手势提交多控件移动，只生成一个 revision 和一个撤销记录。"""
        items = [item for item in (intent.get("items") or []) if isinstance(item, dict) and item.get("id")]
        if not items:
            return
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            return
        index_by_id = {str(w.get("id")): i for i, w in enumerate(widgets) if isinstance(w, dict) and w.get("id")}
        by_id = widgets_by_id(widgets)
        ops: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        affected_indices: list[int] = []
        for item in items:
            wid = str(item.get("id"))
            widget = by_id.get(wid)
            idx = index_by_id.get(wid)
            if widget is None or idx is None:
                continue
            abs_x = int(item.get("x", widget.get("x", 0)))
            abs_y = int(item.get("y", widget.get("y", 0)))
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            candidate = dict(widget)
            self._set_abs_xy(candidate, widgets, abs_x, abs_y)
            prefix = "/" + "/".join(str(part) for part in [*collection_path, idx])
            changed_any = False
            for axis in ("x", "y"):
                if candidate.get(axis) != widget.get(axis):
                    ops.append({"op": "replace" if axis in widget else "add", "path": f"{prefix}/{axis}", "value": candidate[axis]})
                    changed_any = True
            if changed_any:
                affected_ids.append(wid)
                affected_indices.append(idx)
        if ops:
            self._commit_widget_cow_ops(
                ops,
                affected_ids=affected_ids,
                affected_indices=affected_indices,
                record_history=True,
            )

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
