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
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from application.design_review import DesignReview, compare_designs, instance_counts, review_appearance
from application.editor_host import EditorHost
from domain.display_profile import project_for_display
from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS, project_target, unsupported_widget_setting
from application.project_assets import legacy_candidates, migrate_legacy_assets, portable_asset_intents
from application.project_changes import apply_change, plan_prevalidated_change
from application.project_export import ExportVerificationError, prepare_export
from application.scenario_session import ScenarioRuntime, ScenarioSession
from application.canvas_bridge import CanvasBridge, CanvasState
from application.canvas_scene import build_scene, page_background
from application.project_starters import starter_choices, starter_project
from codegen.names import CNameRegistry
from domain.data_binding_graph import apply_transform, iter_binding_routes
from domain.data_contract import bindable_properties, contract_projection, migrate_project_to_v2, parse_binding
from application.data_binding_workflow import preflight_data_binding
from domain.generation import resolve_generation_target
from domain.widget_content import DEFAULT_SAMPLES
from application.dsl_patch import diff_docs
from infrastructure.project_assets import AssetConflict, ProjectAssets, import_project_mp4, iter_asset_refs, normalize_asset_name
from infrastructure.publication import PublicationConflict, file_digest, publish_files, recover_publication
from infrastructure.paths import DEFAULT_GENERATED_DIR, PREVIEW_CACHE_DIR, PREVIEW_DIR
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
    pick_open_file,
    pick_open_json_file,
    pick_save_json_file,
    spec_fingerprint,
)
from application.editor_capabilities import (
    CAPABILITY_CATALOG_VERSION,
    editable_property_names,
    get_capability_catalog,
    property_support,
    widget_capability,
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
    pick_directory,
)
from application.project_diagnostics import diagnose_project, diagnose_project_incremental, has_errors, issues_to_ui
from application.runtime_data import RuntimeDataSession
from application.runtime_commands import RuntimeCommandSession
from infrastructure.lvgl_simulator import lvgl_structure_key
from application.run_pipeline import RunController, RunStage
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
    ensure_page_keyboard_links,
    textarea_for_keyboard,
    validate_editable_widget_values,
    validate_spec,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)
from ui_productivity import generate, lvgl_code, verify_source

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None
    ImageDraw = None
    ImageTk = None


Outbound = Callable[[dict[str, Any]], None]
_LAYOUT_MISSING = object()
_RESULT_ONLY_COMMANDS = {"request_code", "preflight_export", "preview_design_review", "discard_design_review"}


@dataclass(frozen=True)
class _ExportRequest:
    output: Path
    document: ProjectDocument
    revision: int
    spec: dict[str, Any]
    path: Path | None
    disk_digest: str | None
    resources: ProjectAssets


class EditorService:
    """In-memory editor used by the WebView sidecar and unit tests."""

    def __init__(self) -> None:
        self.logger = configure_runtime_log()
        # The HTTP fallback uses ThreadingHTTPServer, so commands and canvas
        # intents can arrive concurrently.  Serialize document/history/UI
        # mutations while retaining re-entrancy for command -> ui_state calls.
        self._command_lock = threading.RLock()
        self._document = ProjectDocument(empty_project())
        self._document_open_revision = self._document.revision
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
        self._preview_compile_pending: tuple[dict[str, Any], int, str | None, int, int, ProjectAssets] | None = None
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
        }
        self._load_workspace_settings()
        self.last_generated_dir: Path | None = None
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
            self._load_text(gallery.read_text(encoding="utf-8"), path=None, mark_saved=True)
        else:
            self._write_spec_to_editor(empty_project(), mark_dirty=False)
            self._capture_save_baseline(path=None)
        self._recovery_prompt = self._recovery.list_recoverable_sessions()
        self.mode_var.trace_add("write", lambda *_args: self._mode_changed())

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
            self.status.configure(text="浏览器调试模式：仅导入与下载 JSON，不会直接写入本地工程")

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
        return {
            "type": "ui_delta",
            "protocol": 2,
            "base_revision": previous.get("revision"),
            "revision": current.get("revision"),
            "base_projection_sequence": previous.get("projection_sequence"),
            "projection_sequence": current.get("projection_sequence"),
            "changes": changes,
        }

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

    def _runtime_data_ui_projection(self, value_sources: list[dict[str, Any]], *, lean: bool) -> dict[str, Any]:
        """Keep routine UI deltas small while preserving source explanations.

        The data drawer is an explicit diagnostic surface.  When it is closed
        (or a lean patch is being published), send only points referenced by
        the selected control plus counts and status metadata; opening the
        drawer causes the next normal UI state to carry the complete cache.
        """
        drawer_open = bool(self._workspace_layout.get("drawer_open"))
        drawer_panel = str(self._workspace_layout.get("drawer_panel") or "")
        full = drawer_open and drawer_panel == "data" and not lean
        if full:
            return self._runtime_data.projection()
        selected_points = {
            str(row.get("point") or "")
            for row in value_sources
            if isinstance(row, dict) and row.get("point")
        }
        selected_points.update(self._runtime_data.active_projection_point_ids())
        return self._runtime_data.projection(point_ids=selected_points, include_log=False)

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
            widgets = [{
                "id": widget.get("id"),
                "type": widget.get("type"),
                **({"component": widget["component"]} if widget.get("component") else {}),
                "parent": widget_parent_id(widget),
                "text": widget.get("text"),
                **({"native_mp4": widget["native_mp4"]} if "native_mp4" in widget else {}),
                "visible": widget.get("visible", True) is not False,
                "locked": bool(widget.get("locked")),
                "data_bound": bool(widget.get("data_bindings") or widget.get("binding")),
                "layout_type": ((widget.get("layout") or {}) if isinstance(widget.get("layout"), dict) else {}).get("type") or "absolute",
            } for widget in active_widgets]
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
            "layout_assist": self._layout_assist,
            "grid_enabled": self.grid_enabled.get(),
            "grid_size": int(self.grid_size_var.get() or 8),
            "screen": screen,
            "page_background": page_background(page, spec),
            "lvgl_targets": list(TARGETS),
            "lvgl_release": project_target(spec).release,
            "language": self.language_var.get(),
            "status": self.status.cget("text"),
            "badge": self.preview_state_label.cget("text"),
            "place_tool": self._place_tool,
            "parent_options": self._parent_options(spec),
            "options": self._canvas_options_payload(),
            "dirty": self._dirty,
            "document_path": str(self._document_path) if self._document_path else None,
            "document_open_revision": self._document_open_revision,
            "document_title": self._document_title(),
            "last_generated_dir": str(self.last_generated_dir) if self.last_generated_dir else None,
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

    def build_preview_scene(
        self,
        spec: dict | None = None,
        *,
        include_program: bool = True,
        page_name: str | None = None,
        run_mode: bool | None = None,
        runtime_revision: int | None = None,
        resources: ProjectAssets | None = None,
    ) -> dict[str, Any]:
        spec = spec or self._document.spec
        resources = resources or self._resources
        selected_page = self.current_page if page_name is None else page_name
        selected_run_mode = self.run_mode if run_mode is None else bool(run_mode)
        # The document remains the source of truth for design/save/generate.
        # Only a run-mode render sees the small per-page runtime overlay.
        preview_source = self._runtime_project_view(
            spec,
            mutable_page=str(selected_page or ""),
        ) if selected_run_mode else spec
        if selected_run_mode:
            self._apply_runtime_data_to_project(preview_source)
            preview_source = project_for_display(preview_source)

        scene = build_scene(
            preview_source,
            page_name=selected_page,
            selected_ids=list(self.selected_ids),
            layout_assist=self._layout_assist or self._preview_display_mode == "compare",
            grid_enabled=bool(self.grid_enabled.get()),
            grid_size=self._grid_size(),
            asset_url_for=resources.url,
            run_mode=selected_run_mode,
            focus_id=self._run_focus_id,
            edit_scope=self._edit_scope,
        )
        # This monotonically increases independently of ProjectDocument.  It
        # prevents a late compiler result for the same DSL revision from
        # replacing a newer interactive switch/text/slider frame in WebView2.
        scene["runtime_revision"] = int(
            self._runtime_state_revision if runtime_revision is None else runtime_revision
        )
        if not include_program:
            return scene
        scene.update(self._build_preview_program(preview_source, selected_page, resources))
        return scene

    def _build_preview_program(self, preview_source: dict[str, Any], selected_page: str | None,
                               resources: ProjectAssets) -> dict[str, Any]:
        if not project_target(preview_source).wasm_preview:
            return {}
        scene: dict[str, Any] = {}
        # Web 端不再自行猜测 LVGL 行为；预览命令和交付 C 共用 v3 Typed IR。
        try:
            from codegen.v3.lower import lower_project
            from codegen.v3.preview_program import emit_preview_program
            from infrastructure.lvgl_simulator import (
                generate_preview_font_bins,
                project_font_sizes,
                project_text,
            )

            # Normalize legacy pages without copying published document roots.
            preview_spec = normalize_project(preview_source, copy_data=False)
            preview_spec["framework"] = "lvgl"
            # 仅文档内容 / 当前页变化时重建 PreviewProgram；选中、网格、辅助线不 bump generation，
            # 避免切页后点选触发整帧重同步（图片/GIF 失败会误报「同步失败 · 保留上一帧」）。
            pages = preview_spec.get("pages") or []
            wanted_page = selected_page or preview_spec.get("initial_page")
            active_page = next(
                (page for page in pages if isinstance(page, dict) and page.get("name") == wanted_page),
                pages[0] if pages else {},
            )
            # 页面级内容指纹：修改其他页面时不让当前预览做无意义 lowering / apply。
            preview_payload = {
                "assets_scope": resources.token,
                "screen": preview_spec.get("screen"),
                "page": active_page,
                "page_names": [page.get("name") for page in pages],
                "components": preview_spec.get("components") or [],
                "translations": preview_spec.get("translations") or preview_spec.get("i18n") or {},
            }
            preview_key = hashlib.sha256(
                json.dumps(preview_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            with self._preview_cache_lock:
                cached_key = getattr(self, "_preview_program_key", None)
                cached_program = getattr(self, "_last_preview_program", None)
                cached_fonts = getattr(self, "_last_preview_fonts", None)
                cached_delta = getattr(self, "_last_preview_delta", None)
            if cached_key == preview_key and isinstance(cached_program, dict):
                scene["preview_program"] = cached_program
                if cached_fonts:
                    scene["preview_fonts"] = cached_fonts
                # 缓存命中也要重新 mount：否则首次 host 未就绪 / 重启 HTTP 后字库 404 → 缺字方框。
                self._ensure_preview_font_mount()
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
                with self._preview_cache_lock:
                    cached_font_key = getattr(self, "_preview_font_key", None)
                    cached_font_assets = getattr(self, "_preview_font_assets", [])
                if cached_font_key == font_key:
                    font_assets = list(cached_font_assets or [])
                    self._ensure_preview_font_mount()
                else:
                    try:
                        cache_root = PREVIEW_CACHE_DIR / "font-subsets" / font_key
                        font_assets = generate_preview_font_bins(
                            preview_spec,
                            cache_root,
                        )
                        font_dir = cache_root / "dependencies" / "fonts"
                        with self._preview_cache_lock:
                            self._last_preview_font_dir = font_dir if font_assets else None
                            self._preview_font_key = font_key
                            self._preview_font_assets = list(font_assets)
                        self._ensure_preview_font_mount()
                    except Exception as font_exc:  # 字库失败时仍可用紧凑 CJK 降级预览。
                        scene["preview_font_error"] = str(font_exc)
                        with self._preview_cache_lock:
                            self._last_preview_font_dir = None
                project_ir = lower_project(preview_spec, preview_page=active_page.get("name"))
                previous_program = cached_program if isinstance(cached_program, dict) else None
                program = emit_preview_program(
                    project_ir,
                    generation=self._wasm_preview_generation,
                    page_name=wanted_page,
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
                scene["preview_program"]["resource_scope"] = resources.token
                # Scope only the editor wire program. Portable generated
                # source and the saved DSL retain their logical references.
                for op in scene["preview_program"]["ops"]:
                    if op.get("op") == "load_image":
                        op["asset"] = resources.wire_name(op["asset"])
                if (previous_program and previous_program.get("initial_page") == active_page.get("name")
                        and previous_program.get("resource_scope") == resources.token):
                    from codegen.v3.preview_delta import build_preview_delta

                    delta = build_preview_delta(previous_program, scene["preview_program"])
                    if delta["kind"] in {"hot", "resource"}:
                        scene["preview_delta"] = {key: delta[key] for key in (
                            "kind", "generation", "base_generation", "screen", "ops", "reasons")}
                preview_fonts = [
                    {"size": item["size"], "asset": item["asset"], "url": "/assets/preview_fonts/" + item["asset"]}
                    for item in font_assets
                ] if font_assets else []
                if preview_fonts:
                    scene["preview_fonts"] = preview_fonts
                with self._preview_cache_lock:
                    self._preview_program_key = preview_key
                    self._last_preview_program = scene["preview_program"]
                    self._last_preview_delta = scene.get("preview_delta")
                    self._last_preview_fonts = preview_fonts
        except Exception as exc:  # 无效编辑内容仍保留 DOM 降级画面和明确原因。
            scene["preview_error"] = str(exc)
        return scene

    def _schedule_preview_compile(self, spec: dict[str, Any], revision: int) -> None:
        """合并高频文档更新；后台只编译最新页面，旧结果绝不覆盖当前画面。"""
        requested_page = self.current_page
        requested_run_mode = bool(self.run_mode)
        requested_runtime_revision = int(self._runtime_state_revision)
        requested_input_sequence = self._run_input_sequence
        prepared = self._runtime_project_view(
            spec, mutable_page=str(requested_page or "")
        ) if requested_run_mode else spec
        if requested_run_mode:
            self._apply_runtime_data_to_project(prepared)
            prepared = project_for_display(prepared)
        with self._preview_compile_state_lock:
            self._preview_compile_pending = (
                prepared,
                int(revision),
                requested_page,
                requested_runtime_revision,
                requested_input_sequence,
                self._resources,
            )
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
                    snapshot, requested_revision, requested_page, requested_runtime_revision, requested_input_sequence, resources = pending
                    started = time.perf_counter()
                    try:
                        with self._preview_compile_lock:
                            compiled = self._build_preview_program(snapshot, requested_page, resources)
                    except Exception as exc:  # noqa: BLE001
                        # A failed background build must not leave the worker
                        # pointer wedged or silently strand a later page task.
                        self.logger.exception("后台预览编译失败")
                        compiled = {"preview_error": str(exc)}
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    self._record_runtime_metric("preview_compile_ms", elapsed_ms)
                    with self._preview_compile_state_lock:
                        has_newer_request = self._preview_compile_pending is not None
                    current_runtime_revision = int(self._runtime_state_revision)
                    if (self._closing or
                        requested_revision != int(self._document.revision)
                        or resources is not self._resources
                        or requested_page != self.current_page
                        or requested_runtime_revision != current_runtime_revision
                        or has_newer_request
                    ):
                        continue
                    payload = {
                        "type": "preview_program",
                        "protocol": 2,
                        "document_revision": requested_revision,
                        "runtime_revision": requested_runtime_revision,
                        "run_input_sequence": requested_input_sequence,
                        "page": requested_page,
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
        with self._preview_cache_lock:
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
                snapshot = message.get("snapshot") or self._document.spec
                message.setdefault("protocol", 2)
                if message.get("type") == "patch":
                    message["change_set"] = message.get("change_set") or self._classify_patch_operations(message.get("operations") or [])
                built_scene = self.build_preview_scene(snapshot, include_program=False)
                built_scene["document_revision"] = message["revision"]
                # Hot edits still need an authoritative correction. If the
                # previous scene is for another page or scope, send the scene.
                previous = self._last_bridge_scene
                if (message["type"] == "patch" and message["change_set"].get("hot") and previous
                        and previous.get("document_revision") == message["base_revision"]
                        and previous["page"] == built_scene["page"]
                        and previous["edit_scope"] == built_scene["edit_scope"]
                        and previous["runtime_revision"] == built_scene["runtime_revision"]):
                    message["scene_delta"] = self._scene_delta(previous, built_scene)
                else:
                    message["scene"] = built_scene
                    message["scene_delta"] = {"kind": "full"}
                self._last_bridge_scene = built_scene
                message["options"] = self._canvas_options_payload()
                self._published_canvas_options = message["options"]
            except Exception:  # noqa: BLE001
                # Never lose a transport update silently.  The browser can
                # request a revision resync after a malformed scene, while
                # the server log retains the original exception for diagnosis.
                self.logger.exception("画布增量准备失败")
        if self._canvas_host is not None:
            self._canvas_host.post_json(message)
            if message.get("type") in {"load", "patch"}:
                self._schedule_preview_compile(self._document.spec, int(message["revision"]))

    @staticmethod
    def _classify_patch_operations(operations: list[dict[str, Any]]) -> dict[str, Any]:
        """Classify JSON Patch paths so the web side can choose hot paths."""
        hot = {"x", "y", "width", "height", "text", "value", "min_value", "max_value",
               "checked", "visible", "locked", "bg_color", "text_color", "border_color",
               "border_width", "radius", "opa", "font_size", "font_family"}
        kinds: set[str] = set()
        ids: set[str] = set()
        for op in operations:
            path = str(op.get("path") or "")
            parts = path.strip("/").split("/") if path else []
            field = parts[-1] if parts else ""
            if field in hot:
                kinds.add("hot")
            elif field in {"widgets", "pages", "parent", "layout", "grid", "styles", "events"} or op.get("op") != "replace":
                kinds.add("structure")
            else:
                kinds.add("resource")
            if len(parts) >= 4 and parts[-2] == "widgets":
                ids.add(parts[-1])
        if not kinds:
            kinds.add("hot")
        return {"kinds": sorted(kinds), "widget_ids": sorted(ids), "hot": kinds == {"hot"}}

    @staticmethod
    def _scene_delta(previous: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
        if not previous:
            return {"kind": "full"}
        old = {str(node.get("id")): node for node in previous.get("nodes") or [] if node.get("id")}
        new = {str(node.get("id")): node for node in current.get("nodes") or [] if node.get("id")}
        upsert = [node for key, node in new.items() if key not in old or node != old[key]]
        removed = [key for key in old if key not in new]
        return {
            "kind": "incremental",
            "upsert_nodes": upsert,
            "remove_ids": removed,
            "selected_ids": list(current.get("selected_ids") or []),
            "screen": current.get("screen"),
            "runtime_revision": current.get("runtime_revision"),
        }

    def _canvas_options_payload(self) -> dict[str, Any]:
        selected = list(self.selected_ids or [])
        if not selected and self.selected_widget:
            selected = [self.selected_widget]
        return {
            "page": self.current_page,
            "asset_context_token": self._resources.token,
            "selected_ids": selected,
            "wasm_preview": project_target(self._document.spec).wasm_preview,
            "layout_assist": bool(self._layout_assist) or self._preview_display_mode == "compare",
            "grid_enabled": bool(self.grid_enabled.get()),
            "grid_size": self._grid_size(),
            "run_mode": bool(self.run_mode),
            "run_epoch": self._run_epoch,
            "run_input_sequence": self._run_input_sequence,
            "place_tool": self._place_tool,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
        }

    def _post_canvas_options(self, options: dict[str, Any] | None = None) -> None:
        if self._canvas_host is None:
            return
        options = options if options is not None else self._canvas_options_payload()
        if options != self._published_canvas_options:
            self._published_canvas_options = options
            self._canvas_host.post_json({"type": "options", "options": options})

    def _push_instant_canvas(self, *, force_full: bool = False) -> None:
        # ProjectDocument publishes immutable revisions; bridge/load performs
        # its own defensive copy only for a full sync.
        spec = self._document.spec
        if force_full or self._canvas_bridge.revision == 0:
            emitted = self._canvas_bridge.load(spec, self._document.revision)
        else:
            emitted = self._canvas_bridge.sync_from_document(
                spec,
                self._document.revision,
                change_set=getattr(self, "_last_change_set", None),
                operations=(getattr(self, "_last_transaction", None) or {}).get("operations"),
            )
        # load/patch 已由 _on_bridge_outbound 附带 scene+options；noop 时才补投。
        if self._canvas_host is not None and (not emitted or emitted.get("type") == "noop"):
            revision = self._document.revision
            scene = self.build_preview_scene(spec, include_program=False)
            scene["document_revision"] = revision
            self._last_bridge_scene = scene
            # One authoritative view update: do not repaint a guessed page
            # between receiving its options and its scene.
            options = self._canvas_options_payload()
            self._published_canvas_options = options
            self._canvas_host.post_json({"type": "scene", "revision": revision, "options": options, "scene": scene})
            self._schedule_preview_compile(spec, revision)

    def _on_canvas_intent(self, intent: dict) -> None:
        with self._command_lock:
            self._on_canvas_intent_locked(intent)

    @staticmethod
    def _scenario_target(page: str | None, widget_id: Any) -> dict[str, str]:
        """Return a stable semantic target for a recorded runtime action.

        Canvas/runtime IDs use ``instance/child`` for component children so
        hit testing can resolve them without carrying a second object.  The
        scenario format intentionally keeps those pieces separate: this
        prevents an instance ID from being mistaken for a top-level widget
        after a component is reused or the layout changes.
        """
        raw = str(widget_id or "")
        instance_path, child_id = "", raw
        if "/" in raw:
            instance_path, child_id = raw.split("/", 1)
        return {
            "page": str(page or ""),
            "instance_path": instance_path,
            "widget_id": child_id,
        }

    def _matches_run_input_context(self, intent: dict[str, Any]) -> bool:
        return (
            self.run_mode
            and intent.get("run_epoch") == self._run_epoch
            and intent.get("page") == self.current_page
            and intent.get("document_revision") == self._document.revision
            and intent.get("resource_scope") == self._resources.token
        )

    def _apply_wasm_events(self, intent: dict[str, Any]) -> None:
        sequence, events = intent.get("sequence"), intent.get("events")
        if (not self._matches_run_input_context(intent) or not isinstance(events, list)
                or type(sequence) is not int or sequence <= self._run_input_sequence):
            return
        self._run_input_sequence = sequence
        previous_revision = self._runtime_state_revision
        event_page = self.current_page
        value_changed = False
        for row in events:
            # Navigation is already effective on the server. The rest of the
            # native tick belongs to the old page, even if the next page uses
            # the same widget IDs.
            if not self._matches_run_input_context(intent):
                break
            if not isinstance(row, dict):
                continue
            widget_id, event_name = str(row.get("id") or ""), str(row.get("event") or "")
            value = row.get("value")
            value_changed = value_changed or event_name == "value_changed"
            self._run_canvas_event(widget_id, event_name, value, click_source="wasm", render=False)
            self._record_scenario_action({
                "type": "widget_event", "event": event_name, "value": value, "click_source": "wasm",
                "target": self._scenario_target(event_page, widget_id),
            })
        # A read-bound or otherwise unchanged value still needs a fresh
        # authoritative frame to reconcile the native host's local value.
        if value_changed and self._runtime_state_revision == previous_revision:
            self._bump_runtime_state_revision()
        if self._runtime_state_revision != previous_revision:
            self.render_preview()
        self._emit_ui(include_scene=False, include_analysis=False, lean=True)

    def _on_canvas_intent_locked(self, intent: dict) -> None:
        if not isinstance(intent, dict):
            return
        kind = str(intent.get("type") or "")
        try:
            if kind == "event" and intent.get("source") == "wasm":
                self._apply_wasm_events(intent)
                return
            if "run_epoch" in intent and not self._matches_run_input_context(intent):
                return
            if kind == "select":
                if self.run_mode:
                    return
                self._select_ids(intent.get("ids") or [])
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
                widget_id = str(intent.get("id") or "")
                event_page = self.current_page
                previous_revision = self._runtime_state_revision
                self._run_canvas_event(widget_id, "value_changed", render=False)
                self._record_scenario_action({"type": "widget_event", "event": "value_changed", "target": self._scenario_target(event_page, widget_id)})
                if self.current_page == event_page:
                    self._run_canvas_event(widget_id, "clicked", click_source="toggle", render=False)
                    self._record_scenario_action({"type": "widget_event", "event": "clicked", "click_source": "toggle",
                                                  "target": self._scenario_target(event_page, widget_id)})
                if self._runtime_state_revision != previous_revision:
                    self.render_preview()
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
            if kind == "value":
                self._set_run_mode(True)
                widget_id = str(intent.get("id") or "")
                event_page = self.current_page
                self._run_canvas_event(widget_id, "value_changed", intent.get("value"))
                self._record_scenario_action({"type": "widget_event", "event": "value_changed", "value": intent.get("value"), "target": self._scenario_target(event_page, widget_id)})
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
            if kind == "focus":
                self._set_run_mode(True)
                self._run_canvas_event(str(intent.get("id") or ""), "focused")
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
            if kind == "key":
                self._set_run_mode(True)
                self._apply_run_key(str(intent.get("id") or ""), str(intent.get("key") or ""))
                self._record_scenario_action({"type": "key", "key": str(intent.get("key") or ""), "target": self._scenario_target(self.current_page, intent.get("id"))})
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
            if kind in {"navigate", "click"}:
                self._set_run_mode(True)
                event_page = self.current_page
                self._run_canvas_event(str(intent.get("id") or ""), "clicked")
                self._record_scenario_action({"type": "widget_event", "event": "clicked", "target": self._scenario_target(event_page, intent.get("id"))})
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
            if kind == "event":
                self._set_run_mode(True)
                event_page = self.current_page
                self._run_canvas_event(
                    str(intent.get("id") or ""),
                    str(intent.get("event") or ""),
                    intent.get("value"),
                )
                self._record_scenario_action({"type": "widget_event", "event": str(intent.get("event") or ""), "value": intent.get("value"), "target": self._scenario_target(event_page, intent.get("id"))})
                self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                return
        except (ValueError, TypeError, KeyError) as exc:
            self.status.configure(text=f"画布意图失败: {exc}")

    def _start_generate_async(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._generate_thread is not None:
            return {"ok": False, "error": "生成正在进行，请稍候", "busy": True}
        request = self._capture_export(payload.get("folder"), payload)
        if isinstance(request, dict):
            return request
        if self._on_ui is None:
            return self._publish_export(request)

        request_id = str(payload.get("request_id") or f"generate-{time.monotonic_ns()}")
        self.status.configure(text="正在生成文件…")
        worker = threading.Thread(target=self._run_generate_async, args=(request_id, request),
                                  name="editor-generate", daemon=True)
        self._generate_thread = worker
        try:
            worker.start()
        except RuntimeError:
            self._generate_thread = None
            raise
        return {"ok": True, "pending": True, "_defer_command_result": True}

    def _run_generate_async(self, request_id: str, request: _ExportRequest) -> None:
        try:
            result = self._publish_export(request)
        except Exception as exc:
            self.logger.exception("异步生成失败")
            result = {"ok": False, "error": str(exc), "open_issues": True}
        with self._command_lock:
            self._generate_thread = None
            if self._closing or self._on_ui is None:
                return
            result.update(command="generate", request_id=request_id)
            # Always resolve the request, even if the user opened another
            # project. Never attach the old export's issues to the new one.
            self._on_ui({"type": "command_result", "result": result})
            if (self._document is request.document and self._document.revision == request.revision
                    and self._resources is request.resources):
                self._last_command_result = result
                state = self.ui_state(include_scene=False, include_analysis=True, include_code=False)
                self._on_ui(self.format_ui_message(state))

    def handle_command(self, command: dict[str, Any], *, for_host: bool = False) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            with self._command_lock:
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
            "apply_theme": lambda: self._command_apply_theme(payload),
            "set_page_background": lambda: self._set_page_background(payload),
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
                "inject_data_batch",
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
            self.status.configure(text=str(exc))
            cmd_result = {
                "command": name,
                "ok": False,
                "error": str(exc),
                "request_id": request_id,
            }
            self._last_command_result = cmd_result
            state = self.ui_state(include_scene=not for_host, include_code=False)
            return {"ok": False, "error": str(exc), "result": cmd_result, "state": state}

    def _request_code(self) -> dict[str, Any]:
        revision = self._document.revision
        cached = getattr(self, "_code_files_cache", None)
        if cached and cached["revision"] == revision:
            return dict(cached)
        snapshot = self._document.spec
        with tempfile.TemporaryDirectory(prefix="agent-gui-code-") as folder:
            root = Path(folder)
            paths = generate(snapshot, root, resources=self._resources)
            files = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
                     for path in paths if path.suffix in {".c", ".h", ".cpp"}}
        result = {"ok": True, "revision": revision, "files": files,
                  "code": next((value for name, value in files.items() if name.endswith((".c", ".cpp"))), "")}
        if self._document.revision == revision:
            self._code_files_cache = result
        return dict(result)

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
        width = int(payload.get("width") or self.screen_width.get())
        height = int(payload.get("height") or self.screen_height.get())
        self.screen_width.delete(0, "end")
        self.screen_width.insert(0, str(width))
        self.screen_height.delete(0, "end")
        self.screen_height.insert(0, str(height))
        spec = self.read_spec()
        spec.setdefault("screen", {}).update(width=width, height=height)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _settings_project(self, payload: dict) -> dict:
        if self.run_mode:
            raise ValueError("请先返回编辑模式")
        if (payload.get("revision", self._document.revision) != self._document.revision
                or payload.get("asset_context_token", self._resources.token) != self._resources.token):
            raise ValueError("工程已改变，请重新打开设置")
        return self.read_spec()

    def _commit_project_setting(self, spec: dict) -> None:
        validate_spec(spec)
        resolve_generation_target(spec)
        if spec != self._document.spec:
            self._push_history()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)

    def _preview_design_review(self, payload: dict) -> dict:
        self._design_review = None
        revision, token = self._document.revision, self._resources.token
        if self.run_mode or (payload.get("revision"), payload.get("asset_context_token")) != (revision, token):
            raise ValueError("编辑目标已改变，请在编辑模式下重新比较")
        project = self._document.spec
        if payload.get("appearance_source") is not None:
            scope = ("components", self._edit_scope["name"]) if self._edit_scope else ("pages", self.current_page)
            if list(scope) != payload.get("target_scope") or not self.selected_ids or self.selected_ids != payload.get("target_ids"):
                raise ValueError("选区已改变，请重新选择外观目标")
            review = review_appearance(project, payload["appearance_source"], scope, self.selected_ids)
        else:
            drafts = []
            for key, label in (("original", "原稿"), ("updated", "新稿")):
                try:
                    drafts.append(self._parse_and_validate_project(payload[key]))
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"{label}需要有效的 LVGL 工程 JSON：{exc}") from exc
            review = compare_designs(*drafts, project)
        review_id = uuid.uuid4().hex
        self._design_review = review_id, revision, token, review
        return {"ok": True, "review_id": review_id, "revision": revision, "changes": copy.deepcopy(review.changes),
                "skipped": list(review.skipped), "instances": instance_counts(project)}

    def _discard_design_review(self, payload: dict) -> None:
        if self._design_review and self._design_review[0] == payload.get("review_id"):
            self._design_review = None

    def _apply_design_review(self, payload: dict) -> dict:
        expected = (payload.get("review_id"), self._document.revision, self._resources.token)
        if self.run_mode or not self._design_review or self._design_review[:3] != expected:
            raise ValueError("工程或改稿预览已改变，请重新比较")
        selected = payload.get("selected")
        candidate = self._design_review[3].candidate(self._document.spec, selected)
        self._commit_project_setting(candidate)
        self._design_review = None
        self.status.configure(text=f"已应用 {len(selected)} 项外观改动，可一次撤销")
        return {"ok": True, "applied": len(selected)}

    def _set_display_target(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if "lvgl_release" in payload:
            release = payload["lvgl_release"]
            if not isinstance(release, str) or release not in TARGETS:
                raise ValueError("请选择已注册的 LVGL 目标版本")
            spec.update(lvgl_release=release, lvgl_version=TARGETS[release].major)
        if payload.get("target") is None:
            spec.pop("display_target", None)
        else:
            spec["display_target"] = payload["target"]
        self._commit_project_setting(spec)

    def _save_component_definition(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        definition = copy.deepcopy(payload.get("definition"))
        if not isinstance(definition, dict):
            raise ValueError("需要组件定义")
        name = definition.get("name")
        definitions = spec.setdefault("components", [])
        if not isinstance(name, str) or any(c["name"].casefold() == name.casefold() for c in definitions):
            raise ValueError("组件名为空或与现有组件重名")
        if payload.get("from_selection"):
            root = self._selected_widget_dict(spec)
            if not root or len(self.selected_ids) != 1:
                raise ValueError("请先选择一个控件或容器")
            widgets = self._active_widgets(spec)
            ids = descendant_ids(root["id"], widgets)
            tree = copy.deepcopy([w for w in widgets if w["id"] in ids])
            first = next(w for w in tree if w["id"] == root["id"])
            first.pop("parent", None)
            first.pop("grid", None)
            first.update(x=0, y=0, width="100%", height="100%")
            node = next(n for n in self.build_preview_scene(spec, include_program=False)["nodes"] if n["id"] == root["id"])
            definition.update(width=max(1, node["w"]), height=max(1, node["h"]), plain_root=True, widgets=tree)
        if not isinstance(definition.get("widgets"), list) or any(
            not isinstance(w, dict) or w.get("type") == "component" for w in definition["widgets"]
        ):
            raise ValueError("组件定义需要控件列表，不能嵌套其他组件实例")
        definitions.append(definition)
        validate_spec(spec)
        if any(w.get("events") for w in definition["widgets"]):
            if any(e.get("action") == "callback" for w in definition["widgets"] for e in (w.get("events") or {}).values()):
                raise ValueError("页面专用回调不能直接复用；请将其留在页面，或改用组件命令端口")
            # Instance-local events need the router and user-data storage in v4.
            spec["generator_api_version"] = 4
        self._commit_project_setting(spec)

    def _insert_component_definition(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if self._edit_scope:
            raise ValueError("请退出组件定义，再向页面插入实例")
        name = payload.get("component")
        if not any(c["name"] == name for c in spec.get("components", [])):
            raise ValueError("组件定义不存在")
        self._insert_placed_widget("component", 0, 0, component=name, parent=self._nest_parent_id(spec))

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
        payload = {"workspace_layout": dict(self._workspace_layout)}
        try:
            atomic_write_text(
                SETTINGS_PATH,
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
        except OSError:
            pass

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
            self._workspace_layout["drawer_panel"] = panel if panel in {"issues", "code", "data", "dsl", "log"} else "issues"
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
        self.status.configure(text=f"已保存数据点：{point_id}")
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
        self.status.configure(text=f"已删除数据点：{point_id}")
        self.render_preview(spec)
        return {"ok": True}

    def _apply_hot_widget_patch_cow(
        self,
        patch: dict[str, Any],
        targets: list[str],
        *,
        record_history: bool,
    ) -> dict[str, Any] | None:
        """Apply scalar/style edits with path-level COW.

        Returns ``None`` for legacy/structural patches.  Browser editing uses
        this path for text, geometry, value and style changes; parent/layout,
        event, ID and component edits retain the validated legacy path.
        """
        if self._on_ui is None:
            return None
        allowed = {
            "x", "y", "width", "height", "text", "image_align",
            "min_value", "max_value", "value", "checked", "visible", "locked",
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all",
            "font_size", "font_family", "indicator_color", "knob_color", "style",
        }
        if not patch or any(key not in allowed for key in patch):
            return None
        if "style" in patch and not isinstance(patch.get("style"), dict):
            return None
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        by_id = {str(item.get("id")): (index, item) for index, item in enumerate(widgets) if item.get("id")}
        if not by_id:
            return {"ok": True, "skipped": True}

        # Locate the active page/component array once; JSON Pointer operations
        # then copy only the page, widget list and touched widget containers.
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        collection_path: list[str | int] | None = None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component_index, component in enumerate(spec.get("components") or []):
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    collection_path = ["components", component_index, "widgets"]
                    break
        else:
            for page_index, page in enumerate(spec.get("pages") or []):
                if isinstance(page, dict) and page.get("name") == self.current_page:
                    collection_path = ["pages", page_index, "widgets"]
                    break
        if collection_path is None:
            return None

        operations: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        for target_id in targets:
            entry = by_id.get(str(target_id))
            if entry is None:
                continue
            index, widget = entry
            parent_id = str(widget_parent_id(widget) or "")
            parent = by_id.get(parent_id)
            parent_layout = parent[1].get("layout") if parent and isinstance(parent[1].get("layout"), dict) else {}
            local_patch = dict(patch)
            if str(parent_layout.get("type") or "") in {"flex", "grid"}:
                local_patch.pop("x", None)
                local_patch.pop("y", None)
            candidate = dict(widget)
            self._apply_patch_to_widget(candidate, widgets, local_patch, multi=len(targets) > 1)
            validate_editable_widget_values(candidate)
            changes = diff_docs(widget, candidate)
            if changes:
                affected_ids.append(str(target_id))
                prefix = "/" + "/".join(str(part) for part in [*collection_path, index])
                for change in changes:
                    change["path"] = prefix + change["path"]
                operations.extend(changes)
        if not operations:
            return {"ok": True, "skipped": True}
        change_set = {
            "kinds": ["hot"],
            "pages": [f"component:{scope.get('name')}" if scope and scope.get("kind") == "component" else str(self.current_page)],
            "widget_ids": sorted(set(affected_ids)),
            "hot": True,
            "structural": False,
        }
        before = self._document.spec
        proposal = plan_prevalidated_change(self._document, operations)
        if record_history:
            self._push_history()
        self._last_transaction = apply_change(self._document, proposal, change_set=change_set)
        self._last_change_set = change_set
        self._active_widget_cache_key = None
        self._invalidate_runtime_page_state(before, self._document.spec)
        self._dirty = True
        self._schedule_recovery_draft()
        if len(affected_ids) > 1:
            self.status.configure(text=f"已应用 {len(affected_ids)} 个控件属性")
        else:
            self.status.configure(text=f"已应用 {affected_ids[0]} 属性")
        self.render_preview(self._document.spec)
        return {"ok": True}

    def apply_widget_patch(
        self,
        patch: dict[str, Any],
        *,
        interaction_id: str = "",
        expected_page: str = "",
        expected_scope: str | None = None,
        expected_ids: list[str] | None = None,
        expected_widget_id: str = "",
        property_sequence: Any = None,
    ) -> dict[str, Any]:
        sequence = None
        try:
            if property_sequence is not None:
                sequence = int(property_sequence)
        except (TypeError, ValueError):
            sequence = None
        if expected_page and str(self.current_page or "") != str(expected_page):
            return {"ok": False, "error": "属性提交已过期：当前页面已切换", "property_stale": True, "property_sequence": sequence}
        active_scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        current_scope = str((active_scope or {}).get("name") or "")
        if expected_scope is not None and current_scope != str(expected_scope):
            return {"ok": False, "error": "属性提交已过期：编辑作用域已切换", "property_stale": True, "property_sequence": sequence}
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        targets = list(self.selected_ids or [])
        if self.selected_widget and self.selected_widget not in targets:
            targets = [self.selected_widget]
        if expected_widget_id and expected_widget_id not in targets:
            return {"ok": False, "error": "属性提交已过期：选区已切换", "property_stale": True, "property_sequence": sequence}
        if expected_ids is not None and set(expected_ids) != set(targets):
            return {"ok": False, "error": "属性提交已过期：多选范围已变化", "property_stale": True, "property_sequence": sequence}
        if not targets:
            return {"ok": True, "skipped": True, "property_sequence": sequence}
        now = time.monotonic()
        previous_interaction = getattr(self, "_property_interaction_id", "")
        previous_stamp = float(getattr(self, "_property_interaction_stamp", 0.0) or 0.0)
        record_history = not interaction_id or interaction_id != previous_interaction or now - previous_stamp > 1.0
        fast_result = self._apply_hot_widget_patch_cow(patch, targets, record_history=record_history)
        if fast_result is not None:
            if not fast_result.get("skipped"):
                self._property_interaction_id = interaction_id
                self._property_interaction_stamp = now
            if sequence is not None:
                fast_result["property_sequence"] = sequence
            return fast_result
        spec = self.read_spec()
        # Any direct Inspector binding edit is a data-configuration edit.  If
        # this is the first such edit on a v1 document, migrate the candidate
        # transactionally so the persisted DSL becomes v2 without marking a
        # merely opened legacy project dirty.
        raw_contract = spec.get("data_contract") if isinstance(spec.get("data_contract"), dict) else {}
        if ("binding" in patch or "data_bindings" in patch) and int(raw_contract.get("version", 1) or 1) < 2:
            spec = migrate_project_to_v2(spec)
        # Component definitions expose UI ports; they must never regain a
        # device-point ID through the generic Inspector submit path.  Device
        # wiring belongs to each component instance's ``data_bindings``.
        if "binding" in patch and isinstance(patch.get("binding"), dict):
            edit_scope = self._edit_scope if isinstance(self._edit_scope, dict) else {}
            if edit_scope.get("kind") == "component":
                for property_name, raw_binding in patch["binding"].items():
                    parsed_binding, binding_issues = parse_binding(raw_binding, str(property_name))
                    if parsed_binding is not None and not binding_issues and parsed_binding.point_id and not parsed_binding.port_id:
                        raise ValueError("组件定义只能绑定公开端口；请先使用‘公开为组件端口’，再到组件实例接入数据点")
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        # 多选时禁止改 ID，避免歧义。
        if len(targets) > 1:
            patch = {key: value for key, value in patch.items() if key != "id"}
        for index, target_id in enumerate(targets):
            widget = by_id.get(target_id)
            if widget is None:
                continue
            parent = by_id.get(widget_parent_id(widget))
            parent_layout = parent.get("layout") if isinstance(parent, dict) and isinstance(parent.get("layout"), dict) else {}
            local_patch = dict(patch)
            if str(parent_layout.get("type") or "") in {"flex", "grid"}:
                local_patch.pop("x", None)
                local_patch.pop("y", None)
            if index == 0 and local_patch.get("id") and str(local_patch.get("id")) != str(widget.get("id")):
                old = str(widget.get("id"))
                new = self._ident_name(str(local_patch.get("id")), "控件 ID")
                if any(item.get("id") == new for item in widgets):
                    raise ValueError(f"控件 ID 已存在: {new}")
                self._rewrite_widget_ids(widgets, old, new)
                widget = next(item for item in widgets if item.get("id") == new)
                self.selected_widget = new
                self.selected_ids = [new if item == old else item for item in self.selected_ids]
                by_id = widgets_by_id(widgets)
            self._apply_patch_to_widget(widget, widgets, local_patch, multi=len(targets) > 1)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        if spec != self._document.spec and record_history:
            self._push_history()
        self._property_interaction_id = interaction_id
        self._property_interaction_stamp = now
        self._write_spec_to_editor(spec)
        if len(targets) > 1:
            self.status.configure(text=f"已应用 {len(targets)} 个控件属性")
        else:
            self.status.configure(text=f"已应用 {self.selected_widget} 属性")
        self.render_preview(spec)
        return {"ok": True, "property_sequence": sequence}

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
        self.status.configure(text=f"已应用数据绑定（{len(checked.get('targets') or [])} 个控件）")
        self.render_preview(candidate)
        checked.update(ok=True, revision=int(self._document.revision))
        return checked

    def _selected_value_sources(self, spec: dict[str, Any]) -> list[dict[str, Any]]:
        """Explain the final value for each binding on the primary selection."""
        selected = self._selected_widget_dict(spec)
        target_scope = ""
        if selected is None and self.selected_widget:
            selected, target_scope = self._runtime_target_widget(spec, str(self.selected_widget))
        if not isinstance(selected, dict):
            return []
        # A component instance exposes data_bindings at the instance boundary;
        # its definition bindings live on child widgets and therefore are not
        # present in ``selected['binding']``.  Build the same canonical route
        # view used by preview/codegen so the Inspector can explain a port
        # without leaking a device point into the component definition.
        if str(selected.get("type") or "") == "component" and isinstance(selected.get("data_bindings"), dict):
            target_scope = f"{self.current_page}/{selected.get('id') or ''}"
        bindings = selected.get("binding")
        if not isinstance(bindings, dict):
            bindings = {}
        route_map = {}
        if target_scope:
            prefix = target_scope + "/"
            route_map = {route.target[len(prefix):]: route
                         for route in iter_binding_routes(spec, page_name=str(self.current_page or ""))
                         if route.target.startswith(prefix)}
        if target_scope:
            bindings = {name: {} for name in route_map}
        if not bindings:
            return []
        runtime = self._runtime_data.projection()
        point_states = {str(row.get("id") or ""): row for row in runtime.get("points") or []}
        page_fields = ((self._runtime_page_state.get(str(self.current_page or "")) or {}).get(str(selected.get("id") or "")) or {})
        rows: list[dict[str, Any]] = []
        labels = {
            "design": "设计值", "page": "页面状态", "session": "用户覆盖",
            "data": "设备值", "pending": "等待设备", "offline": "离线缓存", "failed": "写入失败",
        }
        for property_name, raw in bindings.items():
            route = route_map.get(str(property_name)) if target_scope else None
            field_name = route.property if route is not None else str(property_name)
            design_widget = selected
            if route is not None and "/" in str(property_name):
                child_id = str(property_name).split("/", 1)[0]
                child, _child_scope = self._runtime_target_widget(
                    spec, f"{selected.get('id') or ''}/{child_id}"
                )
                if isinstance(child, dict):
                    design_widget = child
            if target_scope:
                if route is None or not route.point:
                    continue
                point_id, mode, transform = route.point, route.mode, route.transform
            else:
                binding, issues = parse_binding(raw, str(property_name))
                if binding is None or issues:
                    continue
                point_id, mode, transform = binding.point_id, binding.mode, binding.transform
            point = point_states.get(point_id, {})
            available, value, source = self._runtime_data.value_for(point_id, mode)
            if available:
                try:
                    value = apply_transform(value, transform, direction="read")
                except (TypeError, ValueError):
                    available = False
            page_value = page_fields.get(field_name)
            if not available and page_value is not None:
                value, source = page_value, "page"
            if not available and value is None:
                value, source = design_widget.get(field_name), "design"
                if field_name in {"bg_color", "text_color"}:
                    value = (design_widget.get("style") or {}).get(field_name)
            pending = point.get("pending") if isinstance(point.get("pending"), dict) else None
            if point.get("failed_value") is not None:
                display_source = "failed"
            elif pending is not None:
                display_source = "pending"
            elif point.get("connected") is False and point.get("data_value") is not None:
                display_source = "offline"
            else:
                display_source = source
            reason = {
                "design": "尚无页面状态或有效设备值，采用设计初始值",
                "page": "未绑定属性恢复了本页运行快照",
                "session": "当前归属策略保留用户输入，直到恢复数据控制",
                "data": "当前绑定由最新有效设备数据控制",
                "pending": "已本地反馈，正在等待设备确认",
                "offline": "设备离线，保留最后一次有效设备值",
                "failed": "最近一次写入失败，保留失败输入供重试",
            }.get(display_source, "按当前绑定方向与归属策略仲裁")
            rows.append({
                "widget_id": str(selected.get("id") or ""),
                "target": route.target if target_scope and route is not None else f"{self.current_page}/{selected.get('id')}/{property_name}",
                "instance_path": route.instance_path if target_scope and route is not None else "",
                "property": field_name,
                "property_path": str(property_name),
                "point": point_id, "mode": mode,
                "port": route.port if route is not None else "",
                "design_value": copy.deepcopy(
                    (design_widget.get("style") or {}).get(field_name)
                    if field_name in {"bg_color", "text_color"}
                    else design_widget.get(field_name)
                ),
                "page_value": copy.deepcopy(page_value),
                "device_value": copy.deepcopy(point.get("data_value")),
                "user_value": copy.deepcopy(point.get("local_value")),
                "pending": copy.deepcopy(pending), "queued_value": copy.deepcopy(point.get("queued_value")),
                "failed_value": copy.deepcopy(point.get("failed_value")),
                "final_value": copy.deepcopy(value), "source": display_source,
                "source_label": labels.get(display_source, display_source), "reason": reason,
                "connected": point.get("connected", True),
                "restore_value": copy.deepcopy(point.get("data_value") if point.get("data_value") is not None else point.get("default_value")),
            })
        return rows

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

    @staticmethod
    def _pressed_background_rules(widget: dict) -> list[dict]:
        return [rule for rule in widget.get("styles") or []
                if rule.get("part", "main") == "main" and rule.get("state") == "pressed"
                and "bg_color" in rule.get("props", {})]

    def _apply_patch_to_widget(
        self,
        widget: dict[str, Any],
        widgets: list,
        patch: dict[str, Any],
        *,
        multi: bool = False,
    ) -> None:
        for key in (
            "x", "y", "width", "height", "text", "samples", "asset", "component", "image_align",
            "min_value", "max_value", "value", "scrollable", "target", "checked", "visible", "locked",
            "external_control",
        ):
            if key in patch:
                value = patch[key]
                if value in ("", None) and key in {"text", "asset", "component", "scrollable", "target", "image_align"}:
                    widget.pop(key, None)
                elif key == "external_control":
                    if isinstance(value, dict) and isinstance(value.get("properties"), list) and value["properties"]:
                        widget[key] = {"properties": list(value["properties"])}
                    elif value in (False, None, ""):
                        widget.pop(key, None)
                    else:
                        widget[key] = value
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
        if "pressed_bg_color" in patch:
            if multi or widget.get("type") != "button":
                raise ValueError("请单独选中一个按钮，再设置按下时的背景色")
            color = patch["pressed_bg_color"]
            rules = self._pressed_background_rules(widget)
            if color != "":
                if rules:
                    rules[-1]["props"]["bg_color"] = color
                else:
                    widget.setdefault("styles", []).append({"part": "main", "state": "pressed", "props": {"bg_color": color}})
            else:
                # Remove all matching overrides so an older rule cannot reappear.
                for rule in rules:
                    del rule["props"]["bg_color"]
                    if not rule["props"] and set(rule) <= {"part", "state", "props"}:
                        widget["styles"].remove(rule)
                if rules and not widget["styles"]:
                    del widget["styles"]
        if "events" in patch and not multi:
            if patch["events"] is None:
                widget.pop("events", None)
            else:
                widget["events"] = patch["events"]
        if "binding" in patch and not multi:
            binding = patch["binding"]
            if binding is None or binding == "":
                widget.pop("binding", None)
            elif isinstance(binding, dict):
                cleaned = {
                    str(key): copy.deepcopy(value)
                    for key, value in binding.items()
                    if value not in ("", None)
                }
                if cleaned:
                    widget["binding"] = cleaned
                else:
                    widget.pop("binding", None)
            else:
                raise ValueError("数据绑定必须是对象")
        if "data_bindings" in patch and not multi:
            if str(widget.get("type") or "") != "component":
                raise ValueError("仅组件实例支持 data_bindings")
            bindings = patch["data_bindings"]
            if bindings is None or bindings == "":
                widget.pop("data_bindings", None)
            elif isinstance(bindings, dict):
                cleaned = {
                    str(key): copy.deepcopy(value)
                    for key, value in bindings.items()
                    if value not in ("", None)
                }
                if cleaned:
                    widget["data_bindings"] = cleaned
                else:
                    widget.pop("data_bindings", None)
            else:
                raise ValueError("组件数据接线必须是对象")
        if "parent" in patch and not multi:
            parent = patch["parent"] or None
            if parent in {PAGE_PARENT_LABEL, "(Page)"}:
                parent = None
            self._set_parent_keeping_abs(widget, widgets, parent)
        if "layout" in patch and not multi:
            layout = patch["layout"]
            if layout is None or layout == "" or (isinstance(layout, dict) and layout.get("type") in {None, "", "absolute"}):
                widget.pop("layout", None)
            elif isinstance(layout, dict):
                cleaned = {key: value for key, value in layout.items() if value not in ("", None)}
                if cleaned.get("type") in {"flex", "grid"}:
                    widget["layout"] = cleaned
                else:
                    raise ValueError("layout.type 必须是 absolute / flex / grid")
        if "grid" in patch and not multi:
            grid = patch["grid"]
            if grid is None or grid == "":
                widget.pop("grid", None)
            elif isinstance(grid, dict):
                cleaned = {key: value for key, value in grid.items() if value not in ("", None)}
                widget["grid"] = cleaned if cleaned else None
                if not widget.get("grid"):
                    widget.pop("grid", None)

    def _import_video(self, payload: dict) -> dict:
        if not self._desktop_file_io:
            raise ValueError("请使用桌面编辑器选择本地 MP4 文件")
        spec = self._settings_project(payload)
        if spec.get("framework") != "lvgl":
            raise ValueError("视频播放需要 LVGL 工程")
        if self._edit_scope or payload.get("page", self.current_page) != self.current_page:
            raise ValueError("请在当前页面中添加视频")
        widgets = self._active_widgets(spec)
        replace_id = payload.get("replace_id")
        if replace_id:
            video = next((w for w in widgets if w["id"] == replace_id and "native_mp4" in w), None)
            if video is None or self.selected_ids != [replace_id]:
                raise ValueError("请重新选中要更换的视频")
        else:
            if any("native_mp4" in w for w in widgets):
                raise ValueError("每页只能添加一个视频；选中已有视频，在属性中点「更换视频」")
            parent = self._nest_parent_id(spec)
            if parent:
                from domain.layout_engine import resolve_page_layout
                geometry = resolve_page_layout(spec, self.current_page, copy_data=False).widgets[parent]
                area_width, area_height = max(1, geometry.w), max(1, geometry.h)
            else:
                area_width, area_height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
            width = max(1, min(300, area_width, area_height * 16 // 9))
            height = max(1, width * 9 // 16)
            ids = {w["id"] for w in widgets}
            name = "video"
            index = 1
            while name in ids:
                index += 1
                name = f"video_{index}"
            video = {"id": name, "type": "container", "width": width, "height": height,
                     "x": (area_width - width) // 2, "y": (area_height - height) // 2,
                     "style": {"bg_color": "#000000", "border_width": 0, "pad_all": 0}}
            if parent:
                video["parent"] = parent
            widgets.append(video)
        target = project_target(spec)
        if target.major == "8":
            # A legacy V8 project without a pinned SDK otherwise defaults to
            # generator v1; the V8 native driver needs the v2 page API.
            spec.setdefault("lvgl_release", target.release)
            for scope in [*spec["pages"], *spec.get("components", ())]:
                for widget in scope.get("widgets", ()):
                    unsupported = unsupported_widget_setting(target.major, widget)
                    if unsupported:
                        raise ValueError(f"{scope['name']}.{widget['id']}: {unsupported[1]}")
        resolve_generation_target(spec)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        chosen = pick_open_file(title="选择 MP4 视频", initialdir=self._document_path.parent if self._document_path else Path.home(),
                                filetypes=[("MP4 视频", "*.mp4")])
        if chosen is None:
            return {"ok": False, "cancelled": True}
        video["native_mp4"] = import_project_mp4(self._resources.project_dir, chosen)
        self.selected_widget = video["id"]
        self.selected_ids = [video["id"]]
        self.selected_image_widget = None
        self._commit_project_setting(spec)
        self.status.configure(text=f"视频：{chosen.name}。可调整播放区域，点「原生验证」播放。")
        return {"ok": True}

    def _import_image(self, payload: dict) -> None:
        if "density" in payload:
            spec = self._settings_project(payload)
            density = str(payload["density"])
            widget = self._selected_widget_dict(spec)
            base = payload.get("base_asset")
            if density not in {"2", "3", "4"} or not widget or widget.get("asset") != base or not base:
                raise ValueError("请选择对应的图片控件及有效的倍率")
            base = normalize_asset_name(base)
            if payload.get("remove"):
                versions = spec.get("image_variants", {}).get(base, {})
                versions.pop(density, None)
                if not versions and base in spec.get("image_variants", {}):
                    del spec["image_variants"][base]
                if not spec.get("image_variants"):
                    spec.pop("image_variants", None)
            else:
                raw = base64.b64decode(payload["data"], validate=True)
                from io import BytesIO
                from PIL import Image
                original = self._resources.resolve(base)
                if original is None:
                    raise ValueError(f"缺少 1× 图片：{base}")
                with Image.open(original) as image, Image.open(BytesIO(raw)) as variant:
                    expected = tuple(n * int(density) for n in image.size)
                    if variant.size != expected:
                        raise ValueError(f"{density}× 图片应为 {expected[0]}×{expected[1]}，并保留相同裁切和透明边距")
                asset = self._resources.import_image(str(payload["filename"]), raw)
                spec.setdefault("image_variants", {}).setdefault(base, {})[density] = asset
            self._commit_project_setting(spec)
            return
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        filename = str(payload.get("filename") or payload.get("name") or "image.png")
        raw = payload.get("data") or payload.get("bytes") or ""
        if isinstance(raw, str):
            raw = base64.b64decode(raw)
        else:
            raw = bytes(raw or b"")
        asset = self._resources.import_image(filename, raw)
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
        if spec is self._document.spec:
            self._active_widgets(spec)
            return self._active_widget_by_id.get(str(self.selected_widget))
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

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)
        self._schedule_recovery_draft()

    def _document_title(self) -> str:
        if self._document_path is not None:
            return self._document_path.name
        return "未命名工程"

    def _current_fingerprint(self) -> str:
        return spec_fingerprint(self._document.spec)

    def _refresh_dirty_from_baseline(self) -> None:
        current = self._current_fingerprint()
        dirty = current != self._saved_fingerprint or bool(self._dsl_draft)
        self._dirty = dirty
        self._schedule_recovery_draft()

    def _capture_save_baseline(self, *, path: Path | None, disk_digest: str | None = None) -> None:
        self._document_path = Path(path).absolute() if path else None
        self._saved_fingerprint = self._current_fingerprint()
        self._disk_fingerprint = disk_digest if disk_digest is not None or path is None else file_digest(path)
        self._dsl_draft = None
        self._dirty = False

    def _schedule_recovery_draft(self) -> bool:
        recovery = getattr(self, "_recovery", None)
        if recovery is None:
            return False
        try:
            recovery.schedule(
                document=self._document.spec,
                dsl_draft=self._dsl_draft,
                document_path=self._document_path,
                current_page=self.current_page,
                dirty=bool(self._dirty),
                saved_fingerprint=self._saved_fingerprint or None,
                disk_fingerprint=self._disk_fingerprint,
                asset_workspace=(self._resources.image_dir.parent.name if self._document_path is None else None),
            )
        except (OSError, RuntimeError, ValueError):
            self.logger.exception("无法安排恢复草稿写盘")
            return False
        return True

    def _flush_pending_edits(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        dsl_text = payload.get("dsl_text")
        user_edited = payload.get("dsl_user_edited")
        base_rev = payload.get("dsl_base_revision")
        if dsl_text is not None and user_edited is True and base_rev is not None:
            try:
                current_revision = int(base_rev) == self._document.revision
            except (ValueError, TypeError):
                current_revision = False
            if not current_revision:
                self._dsl_draft = str(dsl_text)
                self._set_dirty(True)
                return {"ok": False, "dsl_error": True, "conflict": True, "error": "DSL 草稿基于过期版本，请先比较当前工程"}
        # lean ui_state 可能不刷新前端 DSL：未声明“用户改过 DSL”且版本落后时，忽略过期回传。
        if dsl_text is not None and user_edited is False:
            dsl_text = None
        elif dsl_text is not None and user_edited is not True and base_rev is not None:
            try:
                if int(base_rev) < int(getattr(self._document, "revision", 0) or 0):
                    dsl_text = None
            except (TypeError, ValueError):
                pass
        if dsl_text is not None:
            text = str(dsl_text)
            current = self.editor.get("1.0", "end")
            if user_edited is True or text != current:
                try:
                    project = self._parse_and_validate_project(text)
                except json.JSONDecodeError as exc:
                    self._dsl_draft = text
                    self._dirty = True
                    self._schedule_recovery_draft()
                    line = getattr(exc, "lineno", None)
                    col = getattr(exc, "colno", None)
                    where = f" 第 {line} 行第 {col} 列" if line else ""
                    message = f"DSL 语法错误{where}: {exc.msg}"
                    self.status.configure(text=message)
                    return {"ok": False, "error": message, "dsl_error": True, "line": line, "column": col}
                except ValueError as exc:
                    self._dsl_draft = text
                    self._dirty = True
                    self._schedule_recovery_draft()
                    self.status.configure(text=f"DSL 校验失败: {exc}")
                    return {"ok": False, "error": str(exc), "dsl_error": True}
                self._apply_validated_project(project, keep_history=True)
            self._dsl_draft = None
        elif self._dsl_draft is not None:
            return {"ok": False, "dsl_error": True, "error": "尚有未解决的 DSL 草稿，请先修正或明确放弃"}
        self._refresh_dirty_from_baseline()
        return {"ok": True}

    def _parse_and_validate_project(self, content: str) -> dict[str, Any]:
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("DSL 根节点必须是对象")
        data["framework"] = "lvgl"
        data.setdefault("lvgl_version", project_target(data).major)
        if str(data["lvgl_version"]) == "8":
            data.setdefault("lvgl_release", project_target(data).release)
        if data.get("pages") and not data.get("initial_page"):
            data["initial_page"] = str(data["pages"][0].get("name") or "main")
        project = normalize_project(data)
        project.pop("qt_version", None)  # The shared legacy normalizer also serves Qt projects.
        for page in project.get("pages") or []:
            ensure_page_keyboard_links(list(page.get("widgets") or []))
        screen = project.get("screen", {"width": 320, "height": 240})
        project["screen"] = {**screen, "width": int(screen.get("width", 320)), "height": int(screen.get("height", 240))}
        validate_spec(project)
        # Validate target policy while this is still a private candidate. A
        # rejected target must not replace the document and then break ui_state.
        resolve_generation_target(project)
        return project

    def _apply_validated_project(self, project: dict[str, Any], *, keep_history: bool = False) -> None:
        if keep_history:
            operations = diff_docs(self._document.spec, project)
            if not operations:
                return
            proposal = plan_prevalidated_change(self._document, operations)
            self._push_history()
            self._last_transaction = apply_change(self._document, proposal)
        else:
            self._history.clear()
            self._redo_history.clear()
            # Opening a file changes its identity without breaking revision
            # continuity on the existing connection.
            self._document = ProjectDocument(project, revision=self._document.revision + 1)
            self._document_open_revision = self._document.revision
            self._design_review = None
            self._last_transaction = None
        self._last_change_set = None
        self.current_page = project.get("initial_page") or (project.get("pages") or [{"name": "main"}])[0].get("name") or "main"
        self.selected_ids = []
        self.selected_widget = None
        self.selected_image_widget = None
        self._edit_scope = None
        self.framework_var.set("lvgl")
        self.target_version_var.set(f"LVGL {project_target(project).release}")
        screen = project.get("screen", {"width": 320, "height": 240})
        self.screen_width.delete(0, "end")
        self.screen_width.insert(0, str(screen.get("width", 320)))
        self.screen_height.delete(0, "end")
        self.screen_height.insert(0, str(screen.get("height", 240)))
        # Opening/replacing a project starts a new runtime session.  This is
        # deliberately separate from ordinary document edits: device values
        # never become DSL content or undo history.
        self._runtime_data.reset()
        self._runtime_data.configure(project, preserve=False)
        self._runtime_commands.reset()
        self._runtime_commands.configure(project, preserve=False)
        self._runtime_data.set_active_page(project, str(self.current_page or ""))
        self._arm_runtime_timeout()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", canonical_dsl_text(project))
        self._run_focus_id = None
        self._clear_runtime_page_state()
        self.render_preview()

    def _guard_dirty_replace(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        if self._dirty and not bool(payload.get("discard")):
            return {"ok": False, "needs_confirm": "dirty", "dirty": True}
        return None

    def _command_new_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        starter = str(payload.get("starter", "blank"))
        if starter == "blank":
            self.new_blank_project()
        else:
            project = starter_project(starter)
            self._load_text(canonical_dsl_text(project), path=None, mark_saved=True)
            self.status.configure(text="已从模板新建工程")
        return {"ok": True}

    def _command_open_example(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        path = CONTROL_GALLERY_EXAMPLE if CONTROL_GALLERY_EXAMPLE.is_file() else EXAMPLE
        self._load_text(path.read_text(encoding="utf-8"), path=None, mark_saved=True)
        self.status.configure(text="已加载示例")
        return {"ok": True}

    def _command_open_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        text = str(payload.get("text") or "")
        path_raw = payload.get("path")
        path = Path(str(path_raw)).absolute() if path_raw and self._desktop_file_io else None
        digest = None
        try:
            if path is not None:
                recover_publication(document=path)
                try:
                    raw = path.read_bytes()
                except FileNotFoundError:
                    pass
                else:
                    digest = hashlib.sha256(raw).hexdigest()
                    if raw.decode("utf-8").replace("\r\n", "\n") != text.replace("\r\n", "\n"):
                        raise PublicationConflict("导入的内容与磁盘文件不同，请重新打开工程")
            self._load_text(text, path=path, mark_saved=True, disk_digest=digest)
        except (ValueError, OSError) as exc:
            self.status.configure(text=f"打开失败: {exc}")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(path) if path else None}

    def _command_open_file(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式请使用“打开”导入 JSON 文件"}
        path_raw = payload.get("path")
        if path_raw:
            path = Path(str(path_raw))
        else:
            initial = self._document_path.parent if self._document_path else Path.home()
            path = pick_open_json_file(title="打开 DSL", initialdir=initial)
            if path is None:
                self.status.configure(text="已取消打开")
                return {"ok": False, "cancelled": True}
        try:
            recover_publication(document=path)
            raw = path.read_bytes()
            self._load_text(raw.decode("utf-8"), path=path, mark_saved=True,
                            disk_digest=hashlib.sha256(raw).hexdigest())
        except (ValueError, OSError) as exc:
            self.status.configure(text=f"打开失败: {exc}")
            return {"ok": False, "error": str(exc)}
        self.status.configure(text=f"已打开 {path.name}")
        return {"ok": True, "path": str(path)}

    def _command_export_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        """浏览器调试：仅导出，不视为已确认写盘。"""
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return flush
        text = canonical_dsl_text(self._document.spec)
        self.status.configure(text="已导出（浏览器下载，未确认写盘）")
        return {"ok": True, "exported": True, "text": text, "filename": self._document_title() if self._document_path else "project.json"}

    def _set_project_assets(self, resources: ProjectAssets) -> None:
        self._resources = resources
        self._ui_analysis_cache = None
        self._ui_analysis_spec = None
        self._code_files_cache = None
        self._last_bridge_scene = None
        if self._canvas_host is not None:
            self._canvas_host.set_project_assets(resources)

    def _migrate_legacy_assets(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能迁入本地文件"}
        if payload.get("token") != self._resources.token or payload.get("base_revision") != self._document.revision:
            return {"ok": False, "error": "工程已切换或修改，请重新核对资源来源", "asset_conflict": True}
        try:
            migrate_legacy_assets(self._document.spec, self._resources, payload.get("confirmed"))
        except (ValueError, OSError) as exc:
            self.status.configure(text=f"资源迁入失败: {exc}")
            return {"ok": False, "error": str(exc), "asset_conflict": True}
        # The DSL did not change. Rotate the resource namespace so a cached
        # missing/previous image cannot survive the confirmed migration.
        self._set_project_assets(replace(self._resources, token=uuid.uuid4().hex))
        self.render_preview()
        self.status.configure(text="已将确认的图片迁入工程")
        return {"ok": True, "revision": self._document.revision}

    def _command_save(self, payload: dict[str, Any], *, save_as: bool) -> dict[str, Any]:
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return flush
        if not self._desktop_file_io:
            return self._command_export_download(payload)

        path = self._document_path
        if save_as or path is None:
            initialdir = path.parent if path else Path.home()
            initialfile = path.name if path else "project.json"
            chosen = pick_save_json_file(
                title="另存为" if save_as or path is None else "保存 DSL",
                initialdir=initialdir,
                initialfile=initialfile,
            )
            if chosen is None:
                self.status.configure(text="已取消保存")
                return {"ok": False, "cancelled": True}
            path = chosen

        path = path.absolute()
        revision = self._document.revision
        data = canonical_dsl_text(self._document.spec).encode("utf-8")
        fingerprint_before_write = hashlib.sha256(data).hexdigest()
        target = self._resources if path == self._document_path else replace(
            self._resources, image_dir=path.parent / "images", token=uuid.uuid4().hex,
        )
        try:
            recover_publication(document=path, output=path.parent)
            expected = file_digest(path)
            if path == self._document_path and not payload.get("force_overwrite") and expected != self._disk_fingerprint:
                self.status.configure(text="外部文件已变化，请选择覆盖、另存为或取消")
                return {"ok": False, "conflict": True, "path": str(path), "message": self.status.cget("text")}
            files = portable_asset_intents(self._document.spec, self._resources, target)
            if path in files:
                raise AssetConflict(f"工程路径与图片冲突: {path}")
            files[path] = (expected, data)
            files.publish(document=path, output=path.parent)
        except AssetConflict as exc:
            self.status.configure(text=f"保存失败: {exc}")
            return {"ok": False, "asset_conflict": True, "error": str(exc)}
        except PublicationConflict as exc:
            self.status.configure(text=f"保存冲突: {exc}")
            return {"ok": False, "asset_conflict": True, "error": str(exc)}
        except (OSError, ValueError) as exc:
            self.status.configure(text=f"保存失败: {exc}")
            return {"ok": False, "error": str(exc)}

        # 保存期间若文档又变了，基线只对齐已写入内容，保留未保存标记。
        self._document_path = path
        if target is not self._resources:
            self._set_project_assets(target)
            self.render_preview()
        self._disk_fingerprint = fingerprint_before_write
        self._saved_fingerprint = fingerprint_before_write
        self._dsl_draft = None
        current = self._current_fingerprint()
        self._dirty = current != self._saved_fingerprint
        if not self._dirty:
            self._recovery.clear_if_matches(fingerprint_before_write)
        else:
            self._schedule_recovery_draft()
        self.status.configure(text=f"已保存 {path.name}" + ("（仍有新修改未保存）" if self._dirty else ""))
        self._log(f"已保存: {path}")
        return {"ok": True, "path": str(path), "dirty": self._dirty, "revision": revision}

    def _command_request_close(self, payload: dict[str, Any]) -> dict[str, Any]:
        close_id = str(payload.get("close_request_id") or "")
        self._close_request_id = None
        self._close_snapshot = None
        if not close_id:
            return {"ok": False, "allow": False, "error": "缺少窗口关闭请求标识"}
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return {"ok": False, "allow": False, "error": flush.get("error")}
        if self._dirty:
            self._close_request_id = close_id
            self._close_snapshot = self._document, self._document.revision
            return {"ok": True, "allow": False, "needs_confirm": "dirty", "close_request_id": close_id}
        self._recovery.mark_clean_shutdown()
        return {"ok": True, "allow": True, "close_request_id": close_id}

    def _command_confirm_close(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "cancel")
        close_id = str(payload.get("close_request_id") or "")
        if close_id != self._close_request_id or self._close_snapshot is None:
            return {"ok": False, "allow": False, "error": "关闭确认已过期"}
        document, revision = self._close_snapshot
        self._close_request_id = None
        self._close_snapshot = None
        if self._document is not document or self._document.revision != revision:
            return {"ok": False, "allow": False, "error": "工程已改变，请重新关闭"}
        if action not in {"save", "discard", "cancel"}:
            return {"ok": False, "allow": False, "error": "未知的关闭操作"}
        if action == "cancel":
            return {"ok": True, "allow": False}
        if action == "save":
            saved = self._command_save(payload, save_as=False)
            if not saved.get("ok"):
                return {**saved, "allow": False}
            if self._dirty:
                return {"ok": False, "allow": False, "error": "保存后仍有未保存修改"}
        # discard or successful save
        flushed = self._recovery.flush_now()
        if not flushed:
            message = "恢复草稿写盘失败或尚未完成，请检查存储后重试"
            self.status.configure(text=message)
            return {"ok": False, "allow": False, "error": message}
        self._recovery.mark_clean_shutdown()
        return {"ok": True, "allow": True, "close_request_id": close_id}

    def _command_restore_recovery(self, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = str(payload.get("session_id") or "")
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能恢复本地工程草稿"}
        try:
            draft = self._recovery.load_session_draft(session_id)
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": f"恢复草稿不可用: {exc}"}
        try:
            project = normalize_project(draft.document)
            validate_spec(project)
            path = Path(draft.document_path).absolute() if draft.document_path else None
            if path is not None:
                recover_publication(document=path)
            resources = self._resources_for_document(path)
            if path is None and draft.asset_workspace:
                # Recover ALL session originals, including a reference present
                # only in the (possibly invalid) DSL text draft.
                self._recovery.restore_asset_workspace(session_id, draft.asset_workspace, resources.image_dir)
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": f"草稿无法恢复: {exc}"}
        self._set_project_assets(resources)
        self._apply_validated_project(project, keep_history=False)
        if draft.current_page:
            self.current_page = draft.current_page
        self._document_path = path
        self._saved_fingerprint = str(draft.saved_fingerprint or "")
        # Restoring unsaved work must not bless an external edit made since
        # the crash. Older drafts have no raw digest: require confirmation
        # before replacing an existing file rather than guessing its base.
        self._disk_fingerprint = draft.disk_fingerprint
        self._dsl_draft = draft.dsl_draft
        self._dirty = True
        durable = self._schedule_recovery_draft() and self._recovery.flush_now()
        if durable:
            self._recovery.delete_session(session_id)
            self._recovery_prompt = [item for item in (self._recovery_prompt or []) if item.get("session_id") != session_id]
            message = "已恢复草稿（未保存，不会自动覆盖原文件）"
        else:
            message = "草稿已恢复到编辑器，但新恢复副本未写入；原恢复会话已保留"
            self._log(message, logging.WARNING)
        self.status.configure(text=message)
        self.render_preview()
        return {"ok": True, "dirty": True, "recovery_persisted": durable}

    def _command_discard_recovery(self, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = str(payload.get("session_id") or "")
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能删除本地工程草稿"}
        try:
            self._recovery.delete_session(session_id)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"恢复会话不可用: {exc}"}
        self._recovery_prompt = [item for item in (self._recovery_prompt or []) if item.get("session_id") != session_id]
        return {"ok": True}

    def _command_dismiss_recovery(self) -> dict[str, Any]:
        # 全部忽略必须持久化，否则下次启动仍会弹出同一批草稿。
        ids = [str(item.get("session_id") or "") for item in (self._recovery_prompt or [])]
        self._recovery.ignore_sessions(ids)
        self._recovery_prompt = []
        return {"ok": True, "ignored": [item for item in ids if item]}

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
            self.status.configure(text=f"未找到组件定义: {name or '?'}")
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
        self.status.configure(text=f"已进入组件定义：{name}")
        self.render_preview()

    def _command_apply_layout(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读"}
        if len(self.selected_ids) != 1 and not self.selected_widget:
            return {"ok": False, "error": "布局编辑仅支持单选"}
        if len(self.selected_ids) > 1:
            return {"ok": False, "error": "轨道/容器布局仅支持单选"}
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        target_id = self.selected_ids[0] if self.selected_ids else self.selected_widget
        widget = by_id.get(str(target_id))
        if widget is None:
            return {"ok": False, "error": "未选中控件"}
        layout = payload.get("layout", _LAYOUT_MISSING)
        grid = payload.get("grid", _LAYOUT_MISSING)
        # 缩减 Grid 轨道时阻止导致子项越界。
        if layout is not _LAYOUT_MISSING and isinstance(layout, dict) and layout.get("type") == "grid":
            columns = layout.get("columns")
            rows = layout.get("rows")
            blockers: list[str] = []
            children = [item for item in widgets if widget_parent_id(item) == str(widget.get("id"))]
            col_count = len(columns) if isinstance(columns, list) else None
            row_count = len(rows) if isinstance(rows, list) else None
            for child in children:
                cell = child.get("grid") if isinstance(child.get("grid"), dict) else {}
                col = int(cell.get("column", 0) or 0)
                row = int(cell.get("row", 0) or 0)
                col_span = int(cell.get("column_span", 1) or 1)
                row_span = int(cell.get("row_span", 1) or 1)
                if col_count is not None and col + col_span > col_count:
                    blockers.append(str(child.get("id")))
                if row_count is not None and row + row_span > row_count:
                    blockers.append(str(child.get("id")))
            if blockers:
                unique = sorted(set(blockers))
                message = "缩减 Grid 轨道会导致子项越界，请先调整: " + ", ".join(unique)
                self.status.configure(text=message)
                return {"ok": False, "error": message, "blockers": unique}
        patch: dict[str, Any] = {}
        if layout is not _LAYOUT_MISSING:
            patch["layout"] = layout
        if grid is not _LAYOUT_MISSING:
            patch["grid"] = grid
        # 尺寸等标量可一并提交
        for key in ("width", "height", "x", "y"):
            if key in payload:
                patch[key] = payload[key]
        try:
            self.apply_widget_patch(patch, interaction_id=str(payload.get("interaction_id") or "layout"))
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def shutdown_lifecycle(self) -> None:
        with self._command_lock:
            self._closing = True
            if self._ui_analysis_timer is not None:
                self._ui_analysis_timer.cancel()
                self._ui_analysis_timer = None
        with self._runtime_timeout_lock:
            timer = self._runtime_timeout_timer
            self._runtime_timeout_timer = None
            if timer is not None:
                timer.cancel()
        try:
            flushed = self._recovery.flush_now()
            if flushed and not self._dirty and not self._dsl_draft:
                self._recovery.mark_clean_shutdown()
            elif not flushed:
                self._log("恢复草稿写盘失败或尚未完成，未标记正常退出", logging.WARNING)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._recovery.end_session()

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
        else:
            self._mode_changed()
        self.status.configure(text=(
            ("Interactive preview enabled" if run else "Edit mode enabled") if english else
            ("交互预览已开启，可操作画布控件" if run else "已返回编辑，可选择和调整控件")
        ))

    def _mode_changed(self) -> None:
        was_run_mode = bool(self.run_mode)
        self.run_mode = str(self.mode_var.get()) in {"运行模式", "Run"}
        if was_run_mode != self.run_mode:
            self._run_epoch += 1
            self._bump_runtime_state_revision()
        if not self.run_mode:
            if self._run_focus_id is not None:
                self._bump_runtime_state_revision()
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

    def _resources_for_document(self, path: Path | None) -> ProjectAssets:
        folder = path.absolute().parent / "images" if path is not None else self._recovery.asset_workspace(uuid.uuid4().hex)
        return replace(self._resources, image_dir=folder, token=uuid.uuid4().hex)

    def _load_text(self, content: str, *, path: Path | None = None, mark_saved: bool = True,
                   disk_digest: str | None = None) -> None:
        # 先读取校验，再替换文档；失败不得清空现有工程。
        project = self._parse_and_validate_project(content)
        self._set_project_assets(self._resources_for_document(path))
        self._apply_validated_project(project, keep_history=False)
        if mark_saved:
            self._capture_save_baseline(path=path, disk_digest=disk_digest)
        else:
            self._document_path = Path(path) if path else self._document_path
            self._dirty = True
            self._schedule_recovery_draft()
        self._log("已加载 DSL 内容" + (f": {path}" if path else ""))
        self._document.json_error = None

    def new_blank_project(self) -> None:
        self._load_text(json.dumps(empty_project(), ensure_ascii=False, indent=2) + "\n", path=None, mark_saved=True)
        self.status.configure(text="已新建空白工程")

    def _import_json_from_editor(self) -> None:
        self._import_json_from_text(self.editor.get("1.0", "end"))

    def _import_json_from_text(self, text: str) -> None:
        try:
            project = self._parse_and_validate_project(text)
        except json.JSONDecodeError as exc:
            self._document.json_error = str(exc)
            self._dsl_draft = text
            self._dirty = True
            self._schedule_recovery_draft()
            self.status.configure(text=f"DSL 语法错误: {exc.msg}")
            return
        except ValueError as exc:
            self._document.json_error = str(exc)
            self._dsl_draft = text
            self._dirty = True
            self._schedule_recovery_draft()
            self.status.configure(text=f"DSL 校验失败: {exc}")
            return
        self._apply_validated_project(project, keep_history=True)
        self._dsl_draft = None
        self._refresh_dirty_from_baseline()
        self.status.configure(text="已应用 DSL")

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
            "checked", "visible", "locked", "asset", "parent", "target", "image_align", "samples",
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
            "type", "x", "y", "width", "height", "text", "samples", "value", "min_value", "max_value",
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
        spec.pop("qt_version", None)
        try:
            spec.setdefault("screen", {}).update(width=int(self.screen_width.get()), height=int(self.screen_height.get()))
        except ValueError:
            spec["screen"] = copy.deepcopy(self._document.spec.get("screen", {"width": 320, "height": 240}))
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

        def compare_scope(scope_name: str, old_items: Any, new_items: Any, *, component: bool = False) -> None:
            nonlocal structural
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
        self._runtime_data.configure(spec, preserve=True)
        self._runtime_commands.configure(spec, preserve=True)
        self._runtime_data.set_active_page(spec, str(self.current_page or ""))
        self._invalidate_runtime_page_state(before, spec)
        self._prune_runtime_page_state_for_bindings(spec)
        # WebView clients render DSL from document patches on demand.
        if sync_editor is None:
            sync_editor = self._on_ui is None
        if sync_editor:
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", canonical_dsl_text(spec))
        if mark_dirty:
            if sync_editor:
                self._refresh_dirty_from_baseline()
            elif self._last_transaction is not None:
                # Avoid pretty-printing the whole project on a browser edit.
                self._dirty = True
                self._schedule_recovery_draft()
        else:
            self._capture_save_baseline(path=self._document_path)

    def _snapshot(self) -> tuple:
        # ProjectDocument revisions are immutable after publication: edit
        # paths operate on a copy before replacing the root.  Keep the root
        # reference in history so a one-field edit does not clone a 2,000
        # widget project.
        return (self._document.spec, self.screen_width.get(), self.screen_height.get(), self.current_page)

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

    def _undo_edit(self, event: Any | None = None) -> str | dict[str, Any] | None:
        if event is not None and getattr(event, "widget", None) is self.editor:
            return "break"
        if not self._history:
            return {"ok": True, "skipped": True}
        self._redo_history.append(self._snapshot())
        self._restore_snapshot(self._history.pop())
        self.status.configure(text="已撤销操作")
        # A keyboard binding needs Tk's ``break`` sentinel, but the WebView2
        # command protocol needs a request-id-bearing object. Returning the
        # latter here lets commandAsync resolve instead of waiting forever.
        return {"ok": True}

    def _redo_edit(self) -> str | dict[str, Any] | None:
        if not self._redo_history:
            return {"ok": True, "skipped": True}
        self._history.append(self._snapshot())
        self._restore_snapshot(self._redo_history.pop())
        self.status.configure(text="已重做操作")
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
        spec = self._settings_project(payload)
        if (payload.get("target_ids") != self.selected_ids or payload.get("target_page") != self.current_page
                or payload.get("target_scope") != (self._edit_scope or {}).get("name", "")):
            raise ValueError("选区已改变，请重新选择对齐对象")
        modes = {
            "left": ("x", "w", 0), "hcenter": ("x", "w", .5), "right": ("x", "w", 1),
            "top": ("y", "h", 0), "vcenter": ("y", "h", .5), "bottom": ("y", "h", 1),
            "hspace": ("x", "w", None), "vspace": ("y", "h", None),
        }
        mode = payload.get("mode")
        if mode not in modes:
            raise ValueError("未识别的对齐方式")
        axis, size, fraction = modes[mode]
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        roots = self._arrange_roots(by_id)
        if len(roots) < (3 if fraction is None else 2):
            raise ValueError("对齐需要两个可自由移动的控件，等距分布需要三个")
        # The same resolved geometry as the canvas includes percentage/content
        # sizes, positioned ancestors and the dimensions of a component definition.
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
        changed = False
        for wid, position in positions.items():
            if position != boxes[wid][axis]:
                widget = by_id[wid]
                offset = widget.get(axis, 0)
                if isinstance(offset, str) and offset.endswith("%"):
                    parent = boxes.get(widget_parent_id(widget))
                    extent = parent[size] if parent else scene["screen"]["width" if axis == "x" else "height"]
                    offset = round(extent * float(offset[:-1]) / 100)
                # A free child can itself be inside a layout-positioned ancestor.
                widget[axis] = int(offset) + position - boxes[wid][axis]
                changed = True
        if changed:
            self._write_project_page_widgets(spec, widgets)
            self._commit_project_setting(spec)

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
            remapped: dict[str, dict[str, Any]] = {}
            for target, fields in self._runtime_component_state.items():
                remapped[target.replace(old + "/", new + "/", 1) if target.startswith(old + "/") else target] = fields
            self._runtime_component_state = remapped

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
            for target in list(self._runtime_component_state):
                if target.startswith(old + "/"):
                    self._runtime_component_state.pop(target, None)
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
        try:
            spec = self.read_spec()
        except ValueError as exc:
            self.status.configure(text=f"校验失败: {exc}")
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
            self.status.configure(text=f"校验失败：{errors} 个错误，{warnings} 个警告")
        elif warnings:
            self.status.configure(text=f"校验通过（有 {warnings} 个警告）")
        else:
            self.status.configure(text="DSL 校验通过")
        self._log(self.status.cget("text"))

    @staticmethod
    def _export_target_spec(spec: dict, payload: dict) -> dict:
        if "lvgl_release" not in payload:
            return spec
        target = project_target({"lvgl_release": payload["lvgl_release"]})
        return {**spec, "lvgl_release": target.release, "lvgl_version": target.major}

    def _preflight_export(self, payload: dict) -> dict:
        """Check the same candidate as generation without applying a DSL edit."""
        spec = self._document.spec
        try:
            if payload.get("dsl_user_edited"):
                if payload.get("dsl_base_revision") != self._document.revision:
                    return {"ok": False, "error": "DSL 草稿基于过期版本，请先比较当前工程"}
                spec = self._parse_and_validate_project(payload["dsl_text"])
            elif self._dsl_draft is not None:
                return {"ok": False, "error": "尚有未解决的 DSL 草稿，请先修正或放弃"}
            spec = self._export_target_spec(spec, payload)
            release = project_target(spec).release
            issues = [item.to_dict() for item in diagnose_project(spec, resources=self._resources)
                      if item.level in {"error", "warning"}]
            if release == "8.4.0":
                for scope, widget, asset in iter_asset_refs(project_for_display(spec)):
                    if asset.lower().endswith(".gif"):
                        detail = ("按工程设置导出为静态首帧" if spec.get("lvgl8_gif_mode") == "first_frame"
                                  else "保留 GIF 播放，设备需启用 LV_USE_GIF=1")
                        issues.append({"level": "warning", "page_id": scope,
                                       "widget_id": widget, "message": f"{asset}：{detail}"})
            return {"ok": True, "issues": issues, "lvgl_release": release}
        except (ValueError, TypeError, KeyError) as exc:
            return {"ok": False, "error": str(exc)}

    def _capture_export(self, folder: str | None, payload: dict[str, Any]) -> _ExportRequest | dict[str, Any]:
        """Called under the command lock, before the worker can see a newer document."""
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不写入生成目录，请使用桌面编辑器或 CLI 生成"}
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return {**flush, "open_issues": True}
        if not folder:
            if self._on_ui is not None:
                return {"ok": False, "requires_folder": True, "error": "请先选择生成文件的存放目录"}
            chosen = pick_directory(title="选择生成目录", initialdir=self.last_generated_dir or DEFAULT_GENERATED_DIR)
            if chosen is None:
                return {"ok": False, "cancelled": True}
            folder = str(chosen)
        spec = self._export_target_spec(self._document.spec, payload)
        if "lvgl_release" in payload:
            resolve_generation_target(spec)
        return _ExportRequest(Path(folder).absolute(), self._document, self._document.revision,
                              spec, self._document_path, self._disk_fingerprint, self._resources)

    def _publish_export(self, request: _ExportRequest) -> dict[str, Any]:
        release = project_target(request.spec).release
        project_issues_apply = project_target(request.document.spec).release == release
        def current() -> None:
            # The command lock spans the version check and commit. The input
            # file may still change independently until the publication guard.
            if request.path is not None and file_digest(request.path) != request.disk_digest:
                raise PublicationConflict("磁盘上的工程已改变；请重新打开或保存后再生成")

        try:
            recover_publication(document=request.path, output=request.output)
            issues = diagnose_project(request.spec, resources=request.resources,
                                      generator=self._generator_api_version(request.spec), revision=request.revision)
            warnings = sum(issue.level == "warning" for issue in issues)
            if has_errors(issues):
                errors = sum(issue.level == "error" for issue in issues)
                first = next(issue for issue in issues if issue.level == "error")
                message = f"生成 LVGL {release} 已阻止：{errors} 个错误（警告 {warnings}）。{first.message}"
                result = {"ok": False, "blocked": True, "error": message, "open_issues": project_issues_apply,
                          "errors": errors, "warnings": warnings}
            else:
                spec = request.spec
                if spec.get("framework") == "lvgl" and "lvgl_release" not in spec and resolve_generation_target(spec) >= 2:
                    # The picker also resolves major-only projects to a device SDK.
                    # Give the emitter the same target so it includes the device fonts.
                    spec = {**spec, "lvgl_release": release}
                with prepare_export(request.output, spec,
                                    emit=lambda stage: generate(spec, stage, preserve=True, resources=request.resources),
                                    verify=verify_source) as delivery:
                    with self._command_lock:
                        if (self._closing or self._document is not request.document or self._resources is not request.resources
                                or self._document.revision != request.revision or self._document_path != request.path):
                            raise PublicationConflict("工程在生成期间已更改；未发布旧版本")
                        if request.path in delivery.files:
                            raise PublicationConflict("导出文件与工程 JSON 路径重叠")
                        publish_files(delivery.files, document=request.path, output=request.output, guard=current)
                        self.last_generated_dir = request.output
                        self.generation_view.delete("1.0", "end")
                        self.generation_view.insert("1.0", "\n".join(str(p.relative_to(request.output)) for p in delivery.paths))
                        self.status.configure(text=f"已生成文件：LVGL {release}" + (f"（含 {warnings} 个警告）" if warnings else ""))
                return {"ok": True, "path": str(request.output), "revision": request.revision, "lvgl_release": release,
                        "warnings": warnings, "open_issues": bool(warnings) and project_issues_apply}
        except (OSError, ValueError) as exc:
            result = {"ok": False, "error": str(exc), "open_issues": project_issues_apply}
            if isinstance(exc, ExportVerificationError):
                result["failed_files"] = exc.failed_files
            if isinstance(exc, PublicationConflict):
                result["conflict"] = True
        with self._command_lock:
            if self._document is request.document and self._document.revision == request.revision:
                self.status.configure(text=f"生成失败: {result['error']}")
            self._log(f"生成失败: {result['error']}")
        return result

    def generate_files(self, folder: str | None = None, *, dsl_text: str | None = None) -> dict[str, Any]:
        with self._command_lock:
            request = self._capture_export(folder, {"dsl_text": dsl_text})
        return request if isinstance(request, dict) else self._publish_export(request)

    def _prepare_simulator_profile(
        self,
        spec: dict,
        *,
        cancel_event: threading.Event | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> tuple[dict[str, str], list[str]]:
        from infrastructure.lvgl_simulator import (
            DEFAULT_PREVIEW_BACKEND,
            OperationCancelled,
            bundled_runtime_directory,
            find_embedded_runtime,
            prepare_embedded_runtime,
        )

        def check_cancelled() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise OperationCancelled("操作已取消")

        def progress(message: str) -> None:
            check_cancelled()
            if progress_callback is not None:
                progress_callback(message)
                return
            self.status.configure(text=message)
            self._log(message)
            self._emit_ui()

        check_cancelled()
        dest = bundled_runtime_directory()
        target = project_target(spec)
        profile = find_embedded_runtime(target.release)
        status: list[str] = []
        if not profile:
            profile, status = prepare_embedded_runtime(dest, release=target.release, cancel_event=cancel_event, progress_callback=progress)
        else:
            status = ["使用已有模拟器运行时"]
        profile = dict(profile)
        profile["backend"] = DEFAULT_PREVIEW_BACKEND
        from infrastructure.lvgl_simulator import prepare_sdl2_runtime, sdl2_paths_at

        # Discovery already validates the sidecar's headers, library and DLL.
        # Keep those read-only paths instead of downloading into the user cache.
        if all(profile.get(key) for key in ("sdl_include", "sdl_import", "sdl_dll")):
            status.append("sdl2: 使用已有运行时")
        else:
            sdl = sdl2_paths_at(dest)
            if not sdl:
                sdl, sdl_status = prepare_sdl2_runtime(dest, cancel_event=cancel_event, progress_callback=progress)
                status.extend(sdl_status)
            else:
                status.append("sdl2: 已有缓存")
            profile.update(sdl)
        check_cancelled()
        return profile, status

    def start_lvgl_validation(self) -> None:
        import subprocess
        import threading

        from infrastructure.lvgl_simulator import OperationCancelled, configure_and_build, create_project, find_executable

        with self._command_lock:
            if self._simulator_running():
                self.stop_lvgl_validation()
                return
            if self._run_controller.busy:
                return
            spec = self.read_spec()
            resources = self._resources
            document_dir = resources.project_dir
            self._validation_armed = True
            request = self._run_controller.request(spec, run_after_build=True, reason="validate")
            # Capture this request's token before a later stop/retry replaces it.
            cancel_event = self._run_controller.cancel_event_for(request)
            self._preview_session.begin_rebuild("验证 LVGL")
            self.status.configure(text="正在准备 LVGL 模拟器…")
            self._emit_ui()

        def progress(message: str) -> None:
            with self._command_lock:
                if not self._run_controller.is_current(request):
                    return
                self.status.configure(text=message)
                self._log(message)
                self._emit_ui()

        def worker() -> None:
            try:
                # A cancelled worker may still be finishing project/font writes.
                # Keep retries off the shared output until that worker unwinds.
                with self._simulator_build_lock:
                    if not self._run_controller.is_current(request):
                        return
                    profile, status = self._prepare_simulator_profile(
                        spec, cancel_event=cancel_event, progress_callback=progress,
                    )
                    with self._command_lock:
                        if not self._run_controller.advance(request, RunStage.BUILDING):
                            return
                        for line in status:
                            self._log(line)
                        self.status.configure(text="正在构建 LVGL 模拟器…")
                        self._emit_ui()
                    output = request.output_dir
                    output.mkdir(parents=True, exist_ok=True)
                    project = create_project(spec, output, profile, resources=resources, document_dir=document_dir)
                    if not self._run_controller.is_current(request):
                        return
                    code, log = configure_and_build(
                        project,
                        profile,
                        cancel_event=cancel_event,
                        progress_callback=progress,
                    )
                    with self._command_lock:
                        if not self._run_controller.is_current(request):
                            return
                        if log:
                            self._log(log[-4000:])
                        if code != 0:
                            self._preview_session.fail_current("构建失败")
                            self._run_controller.fail(request)
                            self.status.configure(text="LVGL 模拟器构建失败，见运行日志")
                            self._emit_ui()
                            return
                        exe = find_executable(project)
                        if exe is None or not exe.is_file():
                            self._preview_session.fail_current("未找到模拟器可执行文件")
                            self._run_controller.fail(request)
                            self.status.configure(text="未找到 ui_lvgl_simulator.exe")
                            self._emit_ui()
                            return
                        from infrastructure.processes import consoleless_process_options

                        self._simulator_process = subprocess.Popen(
                            [str(exe)], cwd=str(exe.parent), **consoleless_process_options(),
                        )
                        self._run_controller.complete(request, running=True)
                        self._preview_session.state = "live"
                        self.status.configure(text=f"LVGL 模拟器已启动: {exe.name}")
                        self._log(f"已启动模拟器: {exe}")
                        self._watch_simulator_process(self._simulator_process)
                        if self._canvas_host is not None:
                            self._canvas_host.post_json({"type": "host_control", "name": "show_simulator",
                                                         "pid": self._simulator_process.pid})
                        self._emit_ui()
            except OperationCancelled:
                # Stop already invalidated this request and published its state.
                return
            except Exception as exc:  # noqa: BLE001
                with self._command_lock:
                    if not self._run_controller.fail(request):
                        return
                    self._log(f"验证 LVGL 失败: {exc}", logging.ERROR)
                    self._preview_session.fail_current(str(exc))
                    self.status.configure(text=f"验证 LVGL 失败: {exc}")
                    self._emit_ui()

        threading.Thread(target=worker, daemon=True, name="lvgl-simulator").start()

    def stop_lvgl_validation(self) -> None:
        with self._command_lock:
            proc = self._simulator_process
            self._simulator_process = None
            self._run_controller.cancel()
            if proc is not None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            self._validation_armed = False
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
            with self._command_lock:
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

    def _widget_type_caption(self, widget_type: str) -> str:
        return WIDGET_TYPE_LABELS.get(widget_type, widget_type)

    def _set_page_background(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if self._edit_scope or payload.get("page") != self.current_page:
            raise ValueError("当前页面已改变，请重新选择背景色")
        page = next(p for p in spec["pages"] if p["name"] == self.current_page)
        color = payload.get("color")
        if color != "" and (not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("页面背景色必须是 #RRGGBB")
        style = page.setdefault("style", {})
        if color:
            style["bg_color"] = color.upper()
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
            self.status.configure(text=message)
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
        self.status.configure(text=f"已将主题「{theme.name}」套用到{scope_label}，共更新 {widgets_updated} 个控件")
        return {"ok": True, "theme_id": theme.id, "scope": scope, "pages": pages_updated, "widgets": widgets_updated}

    def _command_insert_template(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            message = "运行模式为只读，请切换到设计模式"
            self.status.configure(text=message)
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
        self.status.configure(text=f"已插入组合模板（{len(created)} 个控件），可直接拖动整体位置")
        return {"ok": True, "template_id": template_id, "root_id": root_id, "count": len(created)}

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
        if self.run_mode or not widget_id:
            return
        # Resize never changes widget identity, layout membership or data
        # routes. Feed the same path-level transaction as Inspector geometry.
        if intent.get("type") == "resize" and self._on_ui is not None:
            widgets = self._active_widgets(self._document.spec)
            widget = self._active_widget_by_id.get(widget_id)
            if widget is None:
                return
            parent = self._active_widget_by_id.get(widget_parent_id(widget))
            layout = parent.get("layout") if parent and isinstance(parent.get("layout"), dict) else {}
            if layout.get("type") in {"flex", "grid"}:
                self.status.configure(text="Flex/Grid 子控件尺寸由布局管理")
                return
            candidate = dict(widget)
            self._set_resize_geometry(candidate, widgets, intent)
            patch = {key: candidate[key] for key in ("x", "y", "width", "height") if key in candidate}
            if self._apply_hot_widget_patch_cow(patch, [widget_id], record_history=True) is not None:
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
            self._set_resize_geometry(widget, widgets, intent)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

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
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        widgets = self._runtime_page_widgets(spec)
        keyboard = next((item for item in widgets if item.get("id") == keyboard_id), None)
        if not keyboard or keyboard.get("type") != "keyboard":
            return
        textarea = textarea_for_keyboard(widgets, keyboard, self._run_focus_id)
        if not textarea:
            return
        focus_before = self._run_focus_id
        text = str(textarea.get("text") or "")
        if key in {"bksp", "backspace"}:
            text = text[:-1]
        elif key in {"space", " "}:
            text += " "
        elif key in {"ok", "enter", "ready"}:
            self._run_focus_id = None
        else:
            text += key
        textarea["text"] = text
        if self._run_focus_id != focus_before:
            self._bump_runtime_state_revision()
        self._remember_runtime_page_state(spec)
        self.render_preview()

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
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        widget = next(item for item in self._runtime_page_widgets(spec) if item.get("id") == widget_id)
        widget["value"] = value
        self._remember_runtime_page_state(spec)
        self.render_preview()

    def _apply_run_value_at(self, event: Any, *, commit: bool) -> None:
        state = self._drag_state
        if not state or state.get("mode") != "run_value":
            return
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        self._apply_runtime_data_to_project(spec)
        widgets = self._runtime_page_widgets(spec)
        widget, target_scope = self._runtime_target_widget(spec, str(state["id"]))
        if widget is None:
            return
        if target_scope:
            widget["_runtime_target"] = target_scope
        scale, ox, oy = self._canvas_transform
        ax, ay = widget_abs_xy(widget, widgets)
        width, height = self._layout_widget_size(widget, widgets)
        local_x = (event.x - ox) / max(scale, 0.001) - ax
        min_v = float(widget.get("min_value") or 0)
        max_v = float(widget.get("max_value") or 100)
        ratio = max(0.0, min(1.0, local_x / max(float(width), 1.0)))
        value = int(round(min_v + ratio * (max_v - min_v)))
        widget["value"] = value
        self._request_runtime_data_write(widget, "value", value)
        self._remember_runtime_page_state(spec)
        self.render_preview()

    @staticmethod
    def _runtime_fields() -> tuple[str, ...]:
        """Widget fields that are interaction state rather than DSL structure."""
        return (
            "checked", "value", "text", "options", "visible", "enabled",
            "asset", "bg_color", "text_color", "style",
        )

    @staticmethod
    def _runtime_binding(widget: dict[str, Any], property_name: str) -> tuple[str, str, dict[str, Any]] | None:
        """Return a valid ``(point, mode, transform)`` tuple for one widget property."""
        bindings = widget.get("binding") if isinstance(widget.get("binding"), dict) else {}
        raw = bindings.get(property_name)
        if raw is None:
            return None
        binding, issues = parse_binding(raw, property_name)
        if binding is None or not binding.point_id or any(issue.level == "error" for issue in issues):
            return None
        return binding.point_id, binding.mode, binding.transform

    def _runtime_target_widget(self, project: dict[str, Any], widget_id: str) -> tuple[dict[str, Any] | None, str]:
        """Resolve a page widget or an instance-qualified component child."""
        widgets = self._runtime_page_widgets(project)
        direct = next((item for item in widgets if str(item.get("id") or "") == str(widget_id)), None)
        if direct is not None:
            return direct, ""
        parts = str(widget_id or "").split("/", 1)
        if len(parts) != 2 or not is_project_spec(project):
            return None, ""
        instance_id, child_id = parts
        instance = next(
            (item for item in widgets
             if str(item.get("id") or "") == instance_id and str(item.get("type") or "") == "component"),
            None,
        )
        if not isinstance(instance, dict):
            return None, ""
        component_name = str(instance.get("component") or "")
        component = next(
            (item for item in project.get("components") or []
             if isinstance(item, dict) and str(item.get("name") or "") == component_name),
            None,
        )
        if not isinstance(component, dict):
            return None, ""
        child = next(
            (item for item in component.get("widgets") or []
             if isinstance(item, dict) and str(item.get("id") or "") == child_id),
            None,
        )
        if not isinstance(child, dict):
            return None, ""
        effective = copy.deepcopy(child)
        prefix = f"{self.current_page}/{instance_id}/{child_id}/"
        overrides = project.get("_runtime_component_overrides")
        if isinstance(overrides, dict):
            for prop in ("text", "options", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"):
                key = prefix + prop
                if key not in overrides:
                    continue
                if prop in {"bg_color", "text_color"}:
                    style = dict(effective.get("style") or {})
                    style[prop] = copy.deepcopy(overrides[key])
                    effective["style"] = style
                else:
                    effective[prop] = copy.deepcopy(overrides[key])
        return effective, f"{self.current_page}/{instance_id}/{child_id}"

    def _runtime_binding_for_target(self, target: str, property_name: str) -> tuple[str, str, dict[str, Any]] | None:
        if not target:
            return None
        for route in iter_binding_routes(self._document.spec, page_name=str(self.current_page or "")):
            if route.target == f"{target}/{property_name}" or route.route_id == f"{target}/{property_name}":
                if route.point:
                    return route.point, route.mode, route.transform
        return None

    def _apply_runtime_data_to_project(self, project: dict[str, Any]) -> None:
        """Overlay arbitrated data values onto the mutable preview projection."""
        if not is_project_spec(project):
            return
        page_name = str(self.current_page or "")
        page = next(
            (item for item in project.get("pages") or []
             if isinstance(item, dict) and str(item.get("name") or "") == page_name),
            None,
        )
        if not isinstance(page, dict):
            return
        component_overrides: dict[str, Any] = {}
        for target, fields in self._runtime_component_state.items():
            if not target.startswith(page_name + "/"):
                continue
            for field, field_value in (fields or {}).items():
                component_overrides[f"{target}/{field}"] = copy.deepcopy(field_value)
        for route in iter_binding_routes(project, page_name=page_name):
            if not route.point:
                continue
            available, value, _source = self._runtime_data.value_for(route.point, route.mode)
            if not available:
                continue
            try:
                value = apply_transform(value, route.transform, direction="read")
            except (TypeError, ValueError):
                continue
            if route.instance_path:
                component_overrides[route.target] = copy.deepcopy(value)
                continue
            target_widget = next(
                (item for item in page.get("widgets") or []
                 if isinstance(item, dict) and str(item.get("id") or "") == route.widget_id),
                None,
            )
            if not isinstance(target_widget, dict):
                continue
            if route.property in {"bg_color", "text_color"}:
                style = dict(target_widget.get("style") or {})
                style[route.property] = value
                target_widget["style"] = style
            else:
                target_widget[route.property] = value
        if component_overrides:
            project["_runtime_component_overrides"] = component_overrides
        else:
            project.pop("_runtime_component_overrides", None)

    def _remember_runtime_component_state(self, widget: dict[str, Any], target_scope: str) -> bool:
        """Persist unbound component-child interaction fields by instance path."""
        if not target_scope or "/" not in target_scope:
            return False
        page_name, instance_id, child_id = (target_scope.split("/", 2) + [""])[:3]
        page = next(
            (item for item in self._document.spec.get("pages") or []
             if isinstance(item, dict) and str(item.get("name") or "") == page_name),
            None,
        )
        instance = next(
            (item for item in (page or {}).get("widgets") or []
             if isinstance(item, dict) and str(item.get("id") or "") == instance_id),
            None,
        )
        component_name = str((instance or {}).get("component") or "")
        component = next(
            (item for item in self._document.spec.get("components") or []
             if isinstance(item, dict) and str(item.get("name") or "") == component_name),
            None,
        )
        original = next(
            (item for item in (component or {}).get("widgets") or []
             if isinstance(item, dict) and str(item.get("id") or "") == child_id),
            None,
        )
        if not isinstance(original, dict):
            return False
        stored = dict(self._runtime_component_state.get(target_scope) or {})
        for field in self._runtime_fields():
            if field in {"style", "bg_color", "text_color"}:
                continue
            if self._runtime_binding_for_target(target_scope, field) is not None:
                continue
            if field in widget and widget.get(field) != original.get(field):
                stored[field] = copy.deepcopy(widget.get(field))
            elif field in stored and widget.get(field) == original.get(field):
                stored.pop(field, None)
        style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
        original_style = original.get("style") if isinstance(original.get("style"), dict) else {}
        for field in ("bg_color", "text_color"):
            if self._runtime_binding_for_target(target_scope, field) is not None:
                continue
            if field in style and style.get(field) != original_style.get(field):
                stored[field] = copy.deepcopy(style.get(field))
            elif field in stored and style.get(field) == original_style.get(field):
                stored.pop(field, None)
        if stored:
            self._runtime_component_state[target_scope] = stored
        else:
            self._runtime_component_state.pop(target_scope, None)
        self._bump_runtime_state_revision()
        return True

    def _request_runtime_data_write(self, widget: dict[str, Any], property_name: str, value: Any) -> None:
        descriptor = self._runtime_binding(widget, property_name)
        if descriptor is None:
            target = str(widget.get("_runtime_target") or "")
            descriptor = self._runtime_binding_for_target(target, property_name)
        if descriptor is None:
            return
        point_id, mode, transform = descriptor
        if mode not in {"write", "two_way"}:
            return
        try:
            outbound = apply_transform(value, transform, direction="write")
            result = self._runtime_data.request_write(point_id, outbound)
        except ValueError as exc:
            self.status.configure(text=str(exc))
            return
        self._bump_runtime_state_revision()
        request_id = str(result.get("request_id") or "")
        self.status.configure(text=(f"等待设备确认：{point_id}" if request_id else f"已合并待发送值：{point_id}"))
        self._arm_runtime_timeout()

    def _request_runtime_bound_widget_values(self, widget: dict[str, Any]) -> None:
        """Forward changed user-facing values to their write/two-way points.

        Read bindings are intentionally ignored here.  The data arbiter owns
        their value and will repaint it on the next projection instead of
        accidentally treating a DOM event as an authoritative device write.
        """
        for property_name in (
            "checked", "value", "text", "options", "visible", "enabled",
            "asset", "bg_color", "text_color",
        ):
            descriptor = self._runtime_binding(widget, property_name)
            if descriptor is None:
                descriptor = self._runtime_binding_for_target(str(widget.get("_runtime_target") or ""), property_name)
            if descriptor is None or descriptor[1] not in {"write", "two_way"}:
                continue
            value = widget.get(property_name)
            if property_name in {"bg_color", "text_color"}:
                value = (widget.get("style") or {}).get(property_name)
            if property_name in widget or value is not None:
                self._request_runtime_data_write(widget, property_name, value)

    def _runtime_data_updated(self, message: str = "") -> None:
        self._runtime_data.tick()
        expired_commands = self._runtime_commands.tick()
        self._arm_runtime_timeout()
        self._bump_runtime_state_revision()
        if message:
            self.status.configure(text=message)
        elif expired_commands:
            self.status.configure(text="runtime command timeout: " + str(len(expired_commands)))
        self.render_preview()

    def _inject_runtime_data(self, payload: dict[str, Any]) -> dict[str, Any]:
        point_id = str(payload.get("point") or payload.get("id") or "").strip()
        if not point_id:
            raise ValueError("缺少数据点 ID")
        result = self._runtime_data.receive(
            point_id,
            payload.get("value"),
            sequence=payload.get("sequence"),
            timestamp_ms=payload.get("timestamp_ms"),
            quality=str(payload.get("quality") or "good"),
            connected=bool(payload.get("connected", True)),
            write_request_id=str(payload.get("write_request_id") or "") or None,
            session_id=str(payload.get("session_id") or "") or None,
        )
        self._runtime_data_updated(f"已接收数据：{point_id}")
        self._record_scenario_action({
            "type": "data", "point": point_id, "value": copy.deepcopy(payload.get("value")),
            "sequence": payload.get("sequence"), "timestamp_ms": payload.get("timestamp_ms"),
            "quality": payload.get("quality"), "connected": payload.get("connected", True),
            "write_request_id": payload.get("write_request_id"), "session_id": payload.get("session_id"),
        })
        return result

    def _confirm_runtime_data_write(self, payload: dict[str, Any]) -> dict[str, Any]:
        point_id = str(payload.get("point") or payload.get("id") or "").strip()
        write_request_id = str(
            payload.get("write_request_id") or payload.get("request_id") or ""
        ).strip()
        if not point_id or not write_request_id:
            raise ValueError("确认写入需要数据点 ID 和 write_request_id")
        result = self._runtime_data.confirm(
            point_id,
            write_request_id,
            accepted=bool(payload.get("accepted")),
            value=payload.get("value"),
            reason=str(payload.get("reason") or ""),
            sequence=payload.get("sequence"),
            session_id=str(payload.get("session_id") or "") or None,
        )
        self._runtime_data_updated(f"数据写入{'已确认' if payload.get('accepted') else '被拒绝'}：{point_id}")
        self._record_scenario_action({
            "type": "write_confirmation", "point": point_id, "write_request_id": write_request_id,
            "accepted": bool(payload.get("accepted")), "value": copy.deepcopy(payload.get("value")),
            "sequence": payload.get("sequence"), "reason": str(payload.get("reason") or ""),
            "session_id": payload.get("session_id"),
        })
        return result

    def _arm_runtime_timeout(self) -> None:
        """Wake on the earliest device acknowledgement deadline."""
        delays = [
            delay for delay in (
                self._runtime_data.next_timeout_delay(),
                self._runtime_commands.next_timeout_delay(),
            ) if delay is not None
        ]
        delay = min(delays) if delays else None
        with self._runtime_timeout_lock:
            previous = self._runtime_timeout_timer
            self._runtime_timeout_timer = None
            if previous is not None and previous is not threading.current_thread():
                previous.cancel()
            if delay is None:
                return

            def expire() -> None:
                with self._command_lock:
                    expired = self._runtime_data.tick()
                    expired_commands = self._runtime_commands.tick()
                    if expired or expired_commands:
                        self._bump_runtime_state_revision()
                        if expired_commands and not expired:
                            self.status.configure(text="runtime command timeout: " + str(len(expired_commands)))
                        elif expired:
                            self.status.configure(text="设备写入确认超时：" + "、".join(expired))
                        self.render_preview()
                        self._emit_ui(include_scene=False, include_analysis=False, lean=True)
                    self._arm_runtime_timeout()

            timer = threading.Timer(max(0.01, delay), expire)
            timer.daemon = True
            self._runtime_timeout_timer = timer
            timer.start()

    def _release_runtime_data_override(self, payload: dict[str, Any]) -> dict[str, Any]:
        point_id = str(payload.get("point") or payload.get("id") or "").strip()
        if not point_id:
            raise ValueError("缺少数据点 ID")
        result = self._runtime_data.release(point_id)
        self._runtime_data_updated(f"已恢复数据控制：{point_id}")
        return result

    def _retry_runtime_data_write(self, payload: dict[str, Any]) -> dict[str, Any]:
        point_id = str(payload.get("point") or payload.get("id") or "").strip()
        if not point_id:
            raise ValueError("缺少数据点 ID")
        result = self._runtime_data.retry(point_id)
        if result.get("ok"):
            self._runtime_data_updated(f"已重试数据写入：{point_id}")
        return result

    def _set_runtime_data_connection(self, payload: dict[str, Any]) -> dict[str, Any]:
        point_id = str(payload.get("point") or payload.get("id") or "").strip()
        if not point_id:
            raise ValueError("缺少数据点 ID")
        result = self._runtime_data.set_connected(point_id, bool(payload.get("connected")))
        self._runtime_data_updated(f"数据点 {point_id}{'已连接' if result['connected'] else '已断线'}")
        self._record_scenario_action({"type": "connection", "point": point_id, "connected": bool(result["connected"])})
        return result

    def _runtime_data_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Read one runtime point (or the bounded session projection) for hosts.

        This is a diagnostic/readback endpoint only: it never edits the DSL,
        creates an undo entry, or advances the document revision.  The real
        WebView2 acceptance runner uses it after dispatching a canvas event so
        browser-side panel scheduling cannot hide a correctly queued device
        write.
        """
        requested = str(payload.get("point") or payload.get("id") or "").strip()
        projection = self._runtime_data.projection()
        if not requested:
            return {"ok": True, "runtime_data": projection}
        point = next(
            (item for item in projection.get("points") or [] if str(item.get("id") or "") == requested),
            None,
        )
        if point is None:
            raise ValueError(f"未知数据点：{requested}")
        return {
            "ok": True,
            "point": requested,
            "session_id": projection.get("session_id"),
            "runtime_point": point,
        }

    def _invoke_runtime_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Invoke a one-shot device command without touching document state."""
        command_id = str(payload.get("command") or payload.get("command_id") or "").strip()
        if not command_id:
            raise ValueError("缺少命令 ID")
        result = self._runtime_commands.invoke(command_id, copy.deepcopy(payload.get("payload")))
        if result.get("ok"):
            self._record_scenario_action({
                "type": "command", "command": command_id,
                "payload": copy.deepcopy(payload.get("payload")),
                "command_request_id": result.get("command_request_id"),
                "session_id": result.get("session_id"),
            })
        self._bump_runtime_state_revision()
        self._arm_runtime_timeout()
        return result

    def _inject_runtime_data_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Inject a telemetry burst and publish one lean runtime update."""
        samples = payload.get("samples") if isinstance(payload, dict) else None
        if not isinstance(samples, list):
            raise ValueError("samples must be an array")
        result = self._runtime_data.receive_batch(
            samples,
            session_id=str(payload.get("session_id") or "") or None,
        )
        # A burst is one scenario action and one UI-state emission.  The
        # per-point log still records operation order for deterministic replay.
        self._bump_runtime_state_revision()
        self._arm_runtime_timeout()
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            point_id = str(sample.get("point") or sample.get("id") or "").strip()
            if not point_id:
                continue
            # Keep the scenario format stable (one semantic data action per
            # point) while preserving the batch's single UI publication.
            self._record_scenario_action({
                "type": "data", "point": point_id,
                "value": copy.deepcopy(sample.get("value")),
                "sequence": sample.get("sequence"),
                "timestamp_ms": sample.get("timestamp_ms"),
                "quality": sample.get("quality"),
                "connected": sample.get("connected", True),
                "write_request_id": sample.get("write_request_id"),
                "session_id": sample.get("session_id"),
            })
        return result

    def _confirm_runtime_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Finish exactly one command request; stale sessions are ignored."""
        request_id = str(
            payload.get("command_request_id") or payload.get("request_id") or ""
        ).strip()
        if not request_id:
            raise ValueError("命令确认需要 command_request_id")
        result = self._runtime_commands.confirm(
            request_id,
            accepted=bool(payload.get("accepted")),
            result=copy.deepcopy(payload.get("result")),
            reason=str(payload.get("reason") or ""),
            session_id=str(payload.get("session_id") or "") or None,
        )
        if result.get("ok") and not result.get("stale"):
            self._record_scenario_action({
                "type": "command_confirmation",
                "command_request_id": request_id,
                "accepted": bool(payload.get("accepted")),
                "result": copy.deepcopy(payload.get("result")),
                "reason": str(payload.get("reason") or ""),
                "session_id": payload.get("session_id"),
            })
        self._bump_runtime_state_revision()
        self._arm_runtime_timeout()
        return result

    def _runtime_state_projection(self, contract: dict[str, Any]) -> dict[str, Any]:
        """Expose the state layers without leaking the mutable runtime map."""
        priority_counts: dict[str, int] = {}
        for binding in contract.get("bindings") or []:
            priority = str(binding.get("priority") or "data")
            priority_counts[priority] = priority_counts.get(priority, 0) + 1
        page_snapshots = {
            page: sum(len(fields) for fields in widgets.values())
            for page, widgets in self._runtime_page_state.items()
        }
        data_state = self._runtime_data.projection()
        pending_count = sum(1 for item in data_state["points"] if item.get("pending"))
        override_count = sum(1 for item in data_state["points"] if item.get("has_ui_override"))
        return {
            "active_layer": "session" if self.run_mode else "design",
            "layers": [
                {"id": "design", "priority": 0, "label": "design default"},
                {"id": "page", "priority": 10, "label": "page snapshot"},
                {"id": "session", "priority": 20, "label": "current interaction"},
                {"id": "data", "priority": 30, "label": "bound data"},
            ],
            "page_snapshots": page_snapshots,
            "component_snapshots": {
                target: len(fields or {}) for target, fields in self._runtime_component_state.items()
            },
            "session": {
                "focus_id": self._run_focus_id,
                "history_depth": len(self._runtime_history),
                "data_overrides": override_count,
            },
            "data": {"pending_count": pending_count, "point_count": len(data_state["points"])},
            "binding_priority_counts": priority_counts,
        }

    def _reset_runtime_state(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Reset a selected runtime layer without touching the DSL document."""
        layer = str(payload.get("layer") or "all").strip().lower()
        if layer not in {"page", "session", "all"}:
            raise ValueError("runtime state layer must be page, session, or all")
        if layer in {"page", "all"}:
            if layer == "page":
                self._runtime_page_state.pop(str(self.current_page or ""), None)
                prefix = str(self.current_page or "") + "/"
                for target in list(self._runtime_component_state):
                    if target.startswith(prefix):
                        self._runtime_component_state.pop(target, None)
            else:
                self._runtime_page_state.clear()
                self._runtime_component_state.clear()
        if layer in {"session", "all"}:
            self._run_focus_id = None
            # A session reset intentionally retains the newest device values.
            # It only releases UI overrides/pending writes and navigation/focus
            # that belong to this editor run session.
            self._runtime_history.clear()
            self._runtime_data.reset_overrides()
        self._run_epoch += 1
        self._bump_runtime_state_revision()
        self.status.configure(text=f"已重置运行态：{layer}")
        self.render_preview()
        return {"ok": True, "layer": layer}

    def _bump_runtime_state_revision(self) -> None:
        """Invalidate asynchronous PreviewProgram work for the old run frame."""
        self._runtime_state_revision = int(self._runtime_state_revision) + 1

    def _clear_runtime_page_state(self) -> None:
        if self._runtime_page_state or self._runtime_component_state:
            self._runtime_page_state.clear()
            self._runtime_component_state.clear()
            self._bump_runtime_state_revision()

    def _prune_runtime_page_state_for_bindings(self, spec: dict[str, Any]) -> None:
        """Invalidate only runtime fields that a design edit made data-owned.

        This prevents an old page snapshot from resurfacing when a property is
        newly bound, while leaving unrelated controls interactive during a
        design-time adjustment in a running session.
        """
        if not is_project_spec(spec):
            return
        changed = False
        for page in spec.get("pages") or []:
            if not isinstance(page, dict):
                continue
            page_name = str(page.get("name") or "")
            stored = self._runtime_page_state.get(page_name)
            if not stored:
                continue
            widgets = {
                str(widget.get("id") or ""): widget
                for widget in page.get("widgets") or []
                if isinstance(widget, dict) and widget.get("id")
            }
            for widget_id in list(stored):
                widget = widgets.get(widget_id)
                if widget is None:
                    stored.pop(widget_id, None)
                    changed = True
                    continue
                fields = stored[widget_id]
                for field in list(fields):
                    if self._runtime_binding(widget, field) is not None:
                        fields.pop(field, None)
                        changed = True
                if not fields:
                    stored.pop(widget_id, None)
            if not stored:
                self._runtime_page_state.pop(page_name, None)
        components = {
            str(item.get("name") or ""): item
            for item in spec.get("components") or []
            if isinstance(item, dict) and item.get("name")
        }
        for target in list(self._runtime_component_state):
            parts = target.split("/", 2)
            if len(parts) != 3:
                self._runtime_component_state.pop(target, None)
                changed = True
                continue
            page_name, instance_id, child_id = parts
            page = next((item for item in spec.get("pages") or [] if isinstance(item, dict) and str(item.get("name") or "") == page_name), None)
            instance = next((item for item in (page or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == instance_id), None)
            component = components.get(str((instance or {}).get("component") or ""))
            child = next((item for item in (component or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == child_id), None)
            if not isinstance(child, dict):
                self._runtime_component_state.pop(target, None)
                changed = True
                continue
            fields = self._runtime_component_state[target]
            for field in list(fields):
                if self._runtime_binding_for_target(target, field) is not None:
                    fields.pop(field, None)
                    changed = True
            if not fields:
                self._runtime_component_state.pop(target, None)
        if changed:
            self._bump_runtime_state_revision()

    def _invalidate_runtime_page_state(self, before: dict[str, Any], after: dict[str, Any]) -> None:
        """Drop only runtime fields whose design source actually changed."""
        if not self._runtime_page_state and not self._runtime_component_state:
            return
        old_pages = {
            str(page.get("name") or ""): page for page in before.get("pages") or []
            if isinstance(page, dict)
        }
        new_pages = {
            str(page.get("name") or ""): page for page in after.get("pages") or []
            if isinstance(page, dict)
        }
        changed = False
        for page_name in list(self._runtime_page_state):
            old_page, new_page = old_pages.get(page_name), new_pages.get(page_name)
            if old_page is None or new_page is None:
                self._runtime_page_state.pop(page_name, None)
                changed = True
                continue
            old_widgets = {
                str(widget.get("id") or ""): widget for widget in old_page.get("widgets") or []
                if isinstance(widget, dict) and widget.get("id")
            }
            new_widgets = {
                str(widget.get("id") or ""): widget for widget in new_page.get("widgets") or []
                if isinstance(widget, dict) and widget.get("id")
            }
            stored = self._runtime_page_state[page_name]
            for widget_id in list(stored):
                old_widget, new_widget = old_widgets.get(widget_id), new_widgets.get(widget_id)
                if old_widget is None or new_widget is None:
                    stored.pop(widget_id, None)
                    changed = True
                    continue
                for field in list(stored[widget_id]):
                    if old_widget.get(field) != new_widget.get(field):
                        stored[widget_id].pop(field, None)
                        changed = True
                if not stored[widget_id]:
                    stored.pop(widget_id, None)
            if not stored:
                self._runtime_page_state.pop(page_name, None)
        old_components = {
            str(item.get("name") or ""): item for item in before.get("components") or []
            if isinstance(item, dict)
        }
        new_components = {
            str(item.get("name") or ""): item for item in after.get("components") or []
            if isinstance(item, dict)
        }
        for target in list(self._runtime_component_state):
            page_name, instance_id, child_id = (target.split("/", 2) + [""])[:3]
            old_page = next((item for item in before.get("pages") or [] if isinstance(item, dict) and str(item.get("name") or "") == page_name), None)
            new_page = next((item for item in after.get("pages") or [] if isinstance(item, dict) and str(item.get("name") or "") == page_name), None)
            old_instance = next((item for item in (old_page or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == instance_id), None)
            new_instance = next((item for item in (new_page or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == instance_id), None)
            old_component = old_components.get(str((old_instance or {}).get("component") or ""))
            new_component = new_components.get(str((new_instance or {}).get("component") or ""))
            old_child = next((item for item in (old_component or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == child_id), None)
            new_child = next((item for item in (new_component or {}).get("widgets") or [] if isinstance(item, dict) and str(item.get("id") or "") == child_id), None)
            if not isinstance(new_child, dict):
                self._runtime_component_state.pop(target, None)
                changed = True
                continue
            fields = self._runtime_component_state[target]
            for field in list(fields):
                old_value = (old_child or {}).get(field)
                new_value = new_child.get(field)
                if old_value != new_value:
                    fields.pop(field, None)
                    changed = True
            if not fields:
                self._runtime_component_state.pop(target, None)
        if changed:
            self._bump_runtime_state_revision()

    def _runtime_project_view(self, spec: dict, *, mutable_page: str | None = None) -> dict:
        """Overlay retained run state on just the pages that need it.

        It is intentionally copy-on-write: untouched pages/widgets keep the
        published document objects, while the active page can be made mutable
        for an interaction without cloning a 2,000-control project.
        """
        if not is_project_spec(spec):
            return spec
        pages = spec.get("pages") or []
        active = str(mutable_page or "")
        copied_pages: list[Any] = []
        any_copy = False
        for page in pages:
            if not isinstance(page, dict):
                copied_pages.append(page)
                continue
            page_name = str(page.get("name") or "")
            state = self._runtime_page_state.get(page_name) or {}
            copy_page = bool(state) or page_name == active
            if not copy_page:
                copied_pages.append(page)
                continue
            next_page = dict(page)
            widgets: list[Any] = []
            for widget in page.get("widgets") or []:
                if not isinstance(widget, dict):
                    widgets.append(widget)
                    continue
                patch = state.get(str(widget.get("id") or "")) or {}
                # The mutable active page needs independent widget dictionaries
                # even before its first state field changes.
                if patch or page_name == active:
                    next_widget = dict(widget)
                    for key, value in patch.items():
                        if key == "style" and isinstance(value, dict):
                            next_widget["style"] = copy.deepcopy(value)
                        else:
                            next_widget[key] = copy.deepcopy(value)
                    widgets.append(next_widget)
                else:
                    widgets.append(widget)
            next_page["widgets"] = widgets
            copied_pages.append(next_page)
            any_copy = True
        if not any_copy:
            return spec
        view = dict(spec)
        view["pages"] = copied_pages
        return view

    def _remember_runtime_page_state(self, runtime_project: dict, page_name: str | None = None) -> bool:
        """Store the interaction delta of one mutable runtime page.

        Keeping only fields that differ from the immutable document makes the
        state inexpensive, makes save/generate naturally ignore it, and lets a
        design edit supersede an old runtime value by simply clearing the map.
        """
        name = str(page_name or self.current_page or "")
        if not name or not is_project_spec(runtime_project):
            return False
        source_page = next(
            (page for page in self._document.spec.get("pages") or []
             if isinstance(page, dict) and str(page.get("name") or "") == name),
            None,
        )
        runtime_page = next(
            (page for page in runtime_project.get("pages") or []
             if isinstance(page, dict) and str(page.get("name") or "") == name),
            None,
        )
        if not isinstance(source_page, dict) or not isinstance(runtime_page, dict):
            return False
        source_widgets = {
            str(widget.get("id") or ""): widget
            for widget in source_page.get("widgets") or []
            if isinstance(widget, dict) and widget.get("id")
        }
        page_state: dict[str, dict[str, Any]] = {}
        for widget in runtime_page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            widget_id = str(widget.get("id") or "")
            source = source_widgets.get(widget_id)
            if not source:
                continue
            patch: dict[str, Any] = {}
            for field in self._runtime_fields():
                # Bound values have a dedicated page-independent arbiter.
                # Snapshotting them here would let an old page display value
                # incorrectly outrank fresh device telemetry after navigation.
                if self._runtime_binding(widget, field) is not None:
                    continue
                current = widget.get(field)
                original = source.get(field)
                if current != original:
                    patch[field] = copy.deepcopy(current)
            if patch:
                page_state[widget_id] = patch
        previous = self._runtime_page_state.get(name)
        if page_state:
            if previous == page_state:
                return False
            self._runtime_page_state[name] = page_state
        else:
            if previous is None:
                return False
            self._runtime_page_state.pop(name, None)
        self._bump_runtime_state_revision()
        return True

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
        self._run_canvas_event(widget_id, "clicked")

    def _run_canvas_event(self, widget_id: str | None, event_name: str, value: Any = None, *,
                          click_source: str = "direct", render: bool = True) -> None:
        """Apply the LVGL event that actually fired and its configured DSL action."""
        if not widget_id or not event_name:
            return
        event_name = str(event_name)
        # Interactions belong to a copy-on-write run session, not the DSL.
        # In particular, a PreviewProgram rebuild or page navigation must not
        # reset a switch, slider, textarea or event-driven visibility change
        # back to its design-time initial value.
        project = self._runtime_project_view(
            self._document.spec,
            mutable_page=str(self.current_page or ""),
        )
        self._apply_runtime_data_to_project(project)
        widgets = self._runtime_page_widgets(project)
        widget, target_scope = self._runtime_target_widget(project, str(widget_id))
        if widget is not None and target_scope:
            widget["_runtime_target"] = target_scope
        source_scope = target_scope
        if widget is None:
            self.status.configure(text=f"运行态未找到控件: {widget_id}")
            return
        wtype = str(widget.get("type") or "")
        changed = False
        focus_before = self._run_focus_id

        if event_name == "focused" or (event_name == "clicked" and wtype == "textarea"):
            self._run_focus_id = widget_id
        elif event_name == "defocused" and self._run_focus_id == widget_id:
            self._run_focus_id = None
        if self._run_focus_id != focus_before:
            self._bump_runtime_state_revision()

        if event_name == "value_changed":
            if wtype in {"switch", "checkbox", "led"}:
                old_value = self._run_widget_is_on(widget)
                new_value = (not old_value) if value is None else bool(int(value))
                if new_value != old_value:
                    widget["checked"] = new_value
                    if wtype in {"switch", "led"} or "value" in widget:
                        widget["value"] = 1 if new_value else 0
                    changed = True
            elif wtype == "textarea" and isinstance(value, str):
                if widget.get("text") != value:
                    widget["text"] = value
                    changed = True
            elif value is not None and wtype in {"slider", "bar", "arc", "dropdown", "roller", "tabview", "tileview"}:
                try:
                    new_value = int(value)
                except (TypeError, ValueError):
                    new_value = None
                if new_value is not None and widget.get("value") != new_value:
                    widget["value"] = new_value
                    changed = True

        events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
        event = events.get(event_name) if isinstance(events, dict) else None
        event = event if isinstance(event, dict) else {}
        # LVGL changes switch/checkbox state on release before CLICKED; the
        # DOM toggle path also explicitly supplies VALUE_CHANGED first.
        # Direct clicks still need the fallback (including a native LED,
        # which is not checkable and does not emit VALUE_CHANGED on click).
        if event_name == "clicked" and not event:
            if (click_source == "direct" and value is None) or (wtype == "led" and click_source != "toggle"):
                changed = self._apply_run_toggle(widget) or changed
        action = str(event.get("action") or "")
        target_widget = None
        if action == "command":
            command_id = str(event.get("command") or "").strip()
            command_result = self._runtime_commands.invoke(command_id, copy.deepcopy(event.get("payload")))
            if command_result.get("ok"):
                self._bump_runtime_state_revision()
                self.status.configure(text=f"已发送命令：{command_id}")
            else:
                self.status.configure(text=f"命令发送失败：{command_result.get('error') or command_id}")
        if action == "navigate":
            target = str(event.get("page") or "").strip()
            page_names = [str(page.get("name")) for page in project.get("pages") or []]
            if target and target in page_names:
                if changed:
                    self._remember_runtime_page_state(project)
                self._runtime_history.append(self.current_page)
                self.current_page = target
                self._run_epoch += 1
                self._bump_runtime_state_revision()
                self.selected_widget = None
                self.selected_ids = []
                self.status.configure(text=f"已跳转到页面 {target}")
                if render:
                    self.render_preview()
            else:
                self.status.configure(text=f"跳转失败，页面不存在 {target or '(空)'}")
            return
        if action == "back":
            target = self._runtime_history.pop() if self._runtime_history else project.get("initial_page")
            if changed:
                self._remember_runtime_page_state(project)
            if target and target != self.current_page:
                self.current_page = target
                self._run_epoch += 1
                self._bump_runtime_state_revision()
                self.selected_widget = None
                self.selected_ids = []
                self.status.configure(text=f"已返回页面 {target}")
            if render:
                self.render_preview()
            return
        if action in {"toggle", "show", "hide", "set"}:
            target_id = str(event.get("target") or "").strip()
            target_widget, target_widget_scope = self._runtime_target_widget(project, target_id)
            if target_widget is not None and target_widget_scope:
                target_widget["_runtime_target"] = target_widget_scope
            if target_widget is None:
                self.status.configure(text=f"事件目标不存在: {target_id or '(空)'}")
            elif action == "toggle":
                if self._apply_run_toggle(target_widget):
                    changed = True
            elif action in {"show", "hide"}:
                visible = action == "show"
                if target_widget.get("visible", True) is not visible:
                    target_widget["visible"] = visible
                    changed = True
            else:
                prop = str(event.get("property") or "")
                raw_value = event.get("value")
                if prop in {"visible", "checked"}:
                    value_bool = str(raw_value).strip().lower() in {"1", "true", "yes", "on"} if isinstance(raw_value, str) else bool(raw_value)
                    if target_widget.get(prop) is not value_bool:
                        target_widget[prop] = value_bool
                        changed = True
                elif prop == "value":
                    try:
                        value_number = int(raw_value)
                    except (TypeError, ValueError):
                        value_number = None
                    if value_number is None:
                        self.status.configure(text="设置数值失败：值不是有效整数")
                    elif target_widget.get("value") != value_number:
                        target_widget["value"] = value_number
                        changed = True
                elif prop == "text":
                    value_text = str(raw_value if raw_value is not None else "")
                    if target_widget.get("text") != value_text:
                        target_widget["text"] = value_text
                        changed = True
                elif prop == "opa":
                    try:
                        value_opa = max(0, min(255, int(raw_value)))
                    except (TypeError, ValueError):
                        value_opa = None
                    style = dict(target_widget.get("style") or {})
                    if value_opa is None:
                        self.status.configure(text="设置透明度失败：值必须在 0–255 之间")
                    elif style.get("opa") != value_opa:
                        style["opa"] = value_opa
                        target_widget["style"] = style
                        changed = True
                else:
                    self.status.configure(text=f"设置属性失败：不支持字段 {prop or '(空)'}")
        elif action == "callback":
            name = str(event.get("name") or "").strip()
            self.status.configure(text=f"已触发用户回调 {name or '(未命名)'}；预览不会执行外部 C 代码")
        if changed:
            self._request_runtime_bound_widget_values(widget)
            if action in {"toggle", "show", "hide", "set"} and target_widget is not None:
                self._request_runtime_bound_widget_values(target_widget)
            if source_scope:
                self._remember_runtime_component_state(widget, source_scope)
            else:
                self._remember_runtime_page_state(project)
        if render and (changed or self._run_focus_id == widget_id or event_name == "defocused"):
            self.render_preview()

    def _run_canvas_press(self, event: Any, widget_id: str | None) -> None:
        if not self.run_mode or not widget_id:
            return
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        self._apply_runtime_data_to_project(spec)
        widget, target_scope = self._runtime_target_widget(spec, str(widget_id))
        if widget is None:
            return
        if target_scope:
            widget["_runtime_target"] = target_scope
        wtype = str(widget.get("type") or "")
        if wtype in {"slider", "arc"}:
            self._drag_state = {"id": widget_id, "mode": "run_value"}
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
