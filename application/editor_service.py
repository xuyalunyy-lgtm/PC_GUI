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
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable

from application.design_review import DesignReview
from application.project_settings import ProjectSettings
from application.runtime_preview import RuntimePreview
from application.inspector_ops import InspectorOps
from application.project_io import ProjectIO
from application.resource_workbench import RESOURCE_QUERIES, ResourceWorkbench
from application.workspace_settings import WorkspaceSettingsMixin
from application.scenario_ops import ScenarioOpsMixin
from application.ui_projection import UiProjectionMixin
from application.document_editing import DocumentEditingMixin
from application.canvas_geometry_ops import CanvasGeometryOpsMixin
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
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
    ImageDraw = None


Outbound = Callable[[dict[str, Any]], None]
_RESULT_ONLY_COMMANDS = {"request_code", "preflight_export", "preview_design_review", "discard_design_review", "get_route_history",
                         "discard_offline_draft", "component_locations",
                         "get_translations", "export_translations", "resource_report", "preview_ai_patch", "preview_offline_draft", "get_focus_group"}


class EditorService(
    ResourceWorkbench,
    RuntimePreview,
    InspectorOps,
    ProjectIO,
    ProjectSettings,
    WorkspaceSettingsMixin,
    ScenarioOpsMixin,
    UiProjectionMixin,
    DocumentEditingMixin,
    CanvasGeometryOpsMixin,
):
    """In-memory editor used by the WebView sidecar and unit tests."""

    def __init__(self) -> None:
        self.logger = configure_runtime_log()
        # The HTTP fallback uses ThreadingHTTPServer, so commands and canvas
        # intents can arrive concurrently.  Serialize document/history/UI
        # mutations while retaining re-entrancy for command -> ui_state calls.
        self._command_lock = threading.RLock()
        self._init_workbench()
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
        self._active_widget_indices: dict[str, int] = {}
        self._active_parent_ids: set[str] = set()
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
        self._preflight_request = None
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
        self._ui_analysis_cache = None
        self._analysis_pool = None
        self._analysis_worker_enabled = False
        self._ui_analysis_running = False
        self._ui_contract_cache: tuple[dict, dict] | None = None
        self._ui_widget_rows: tuple[list, list[dict]] | None = None
        self._close_request_id: str | None = None
        self._close_snapshot: tuple[ProjectDocument, int] | None = None
        # One-time grant to install the SDK archive whose checksum file was missing.
        self._sdk_unverified_grant: tuple[str, Path, tuple[int, int] | None] | None = None
        self._preview_job = None
        self._preview_compile_lock = threading.Lock()
        self._preview_cache_lock = threading.RLock()
        self._preview_compile_state_lock = threading.Lock()
        # A document revision alone is not enough to identify a PreviewProgram:
        # Run mode changes controls without changing the DSL revision.
        self._preview_compile_pending = None
        self._previous_design_frame = None
        self._published_preview_base = None
        self._preview_compile_timer: threading.Timer | None = None
        self._preview_compile_thread: threading.Thread | None = None
        self._auto_rebuild_job = None
        self._nudge_group: tuple[tuple, int, float] | None = None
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
        self.preview_state_mode = "default"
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

    @staticmethod
    def _settings_path() -> Path:
        return SETTINGS_PATH

    @staticmethod
    def _codegen_generate(spec: dict[str, Any], out_dir: Path, **kwargs: Any) -> list[Path]:
        return generate(spec, out_dir, **kwargs)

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
            # The desktop host adds file choices only to "payload". A top-level
            # _picked_* key came from the page, and handle_command would read it
            # whenever the payload is missing or empty.
            message = {key: value for key, value in message.items() if not str(key).startswith("_picked_")}
            name = message.get("name")
            if name in {"open_file", "open_text", "generate", "regenerate_last"}:
                # Do not turn a page-supplied path into authority over a local
                # file. Native picker results arrive only in the nested payload.
                field = "path" if name in {"open_file", "open_text"} else "folder"
                message.pop(field, None)
                if isinstance(message.get("payload"), dict):
                    payload = dict(message["payload"])
                    payload.pop(field, None)
                    if name == "open_file":
                        payload["path"] = payload.pop("_picked_open_path", None)
                    elif name == "generate":
                        payload["folder"] = payload.pop("_picked_output_folder", None)
                    message["payload"] = payload
            if message.get("name") in RESOURCE_QUERIES:
                self._dispatch_resource_query(message, host)
                return
            if message.get("name") in {"preview_ai_patch", "preview_offline_draft"}:
                def generate_draft():
                    response = self.handle_command(message, for_host=True)
                    host.post_json({"type": "command_result", "result": response["result"]})
                threading.Thread(target=generate_draft, name="local-design-proposal", daemon=True).start()
                return
            if message.get("name") in {"request_code", "preflight_export", "cancel_preflight_export"}:
                result = self.handle_command(message, for_host=True)
                if not result.get("_defer_command_result"):
                    host.post_json({"type": "command_result", "result": result.get("result") or {}})
                return
            # Dispatch and enqueue the initial response before a fast export
            # worker can enqueue its terminal response for the same request.
            with self._timed_command_lock(f"host:{message.get('name') or ''}"), self._page_response(host, message):
                name = str(message.get("name") or "")
                if name == "select" and self._confirm_same_selection(message.get("payload") or message, command=True):
                    return
                result = self.handle_command(message, for_host=True)
                if name in _RESULT_ONLY_COMMANDS:
                    host.post_json({"type": "command_result", "result": result.get("result") or {}})
                    return
                state = result.get("state") or self.ui_state(include_scene=False, include_code=False)
                if "options" in state:
                    self._post_canvas_options(state["options"])
                cmd_result = result.get("result") or {}
                # A selection becomes usable once the inspector projection has
                # arrived. Never let a waiting client race a later UI envelope.
                if name == "select":
                    host.post_json(self.format_ui_message(state))
                if isinstance(cmd_result, dict) and cmd_result.get("request_id") is not None:
                    host.post_json({"type": "command_result", "result": cmd_result})
                if name != "select":
                    host.post_json(self.format_ui_message(state))
                if cmd_result.get("allow") and name in {"request_close", "confirm_close"}:
                    host.post_json({
                        "type": "host_control", "name": "allow_close",
                        "request_id": cmd_result["close_request_id"],
                    })
            return
        if kind in {"request_ui_sync", "ready", "request_full_sync"}:
            with self._timed_command_lock(f"host:{kind}"):
                if kind == "request_full_sync" and message.get("preview_only") is True:
                    if self._recover_preview_program(message):
                        return
                if kind != "request_ui_sync":
                    self._canvas_bridge.handle_web_message(message)
                if kind != "request_full_sync":
                    self.publish_ui_state()
            return
        self._canvas_bridge.handle_web_message(message)

    def _page_response(self, host: EditorHost, message: dict[str, Any]):
        # The scene, acknowledgement and inspector must become visible together.
        # Older transports still receive the individual messages in order.
        if message.get("name") == "set_page" and not self.run_mode:
            payload = message.get("payload") or message
            page = payload.get("page") if isinstance(payload, dict) else None
            batch = getattr(type(host), "page_response", None)
            if page and page != self.current_page and batch is not None:
                return batch(host)
        return nullcontext()

    def configure_launch_mode(self, mode: str) -> None:
        """Apply host-specific file-I/O restrictions before the UI connects."""
        if mode not in {"desktop", "browser_debug", "automation"}:
            raise ValueError(f"unsupported launch mode: {mode}")
        self._recovery.start_session()
        self._launch_mode = mode
        self._analysis_worker_enabled = True
        self._desktop_file_io = mode != "browser_debug"
        if not self._desktop_file_io:
            self._recovery_prompt = []
            self._set_status("浏览器调试模式：仅导入与下载 JSON，不会直接写入本地工程")

    _SLOW_LOCK_MS = 50.0
    _SLOW_LOCK_LOG_INTERVAL_S = 10.0

    @contextmanager
    def _timed_command_lock(self, label: str = "command"):
        """Hold the command lock; time only the outermost hold on this thread.

        The lock is re-entrant: host dispatch holds it around handle_command and
        the projection that follows. Timing nested acquisitions separately
        would report the inner part twice and miss the outer part.
        """
        local = self.__dict__.get("_lock_timing_local")
        if local is None:
            local = self.__dict__.setdefault("_lock_timing_local", threading.local())
        with self._command_lock:
            depth = getattr(local, "depth", 0)
            local.depth = depth + 1
            lock_started = time.perf_counter()
            try:
                yield
            finally:
                local.depth = depth
                if depth == 0:
                    hold_ms = (time.perf_counter() - lock_started) * 1000.0
                    self._record_runtime_metric("command_lock_ms", hold_ms)
                    if hold_ms > self._SLOW_LOCK_MS:
                        self._note_slow_lock(label, hold_ms)

    def _note_slow_lock(self, label: str, hold_ms: float) -> None:
        """Log a slow hold; repeats of the same command within 10 s are summarised in the next line."""
        stats = self.__dict__.setdefault("_slow_lock_stats", {})
        count, worst, last_logged = stats.get(label, (0, 0.0, None))
        count, worst = count + 1, max(worst, hold_ms)
        now = time.monotonic()
        if last_logged is None or now - last_logged >= self._SLOW_LOCK_LOG_INTERVAL_S:
            self.logger.warning("命令锁持有超过 50ms: %s (%.1f ms；本条前共 %d 次，最长 %.1f ms)",
                                label, hold_ms, count, worst)
            stats[label] = (0, 0.0, now)
        else:
            stats[label] = (count, worst, last_logged)

    def handle_command(self, command: dict[str, Any], *, for_host: bool = False) -> dict[str, Any]:
        if command.get("name") in {"preview_ai_patch", "preview_offline_draft"}:
            return self._preview_ai_patch(command.get("payload") or command)
        started = time.perf_counter()
        try:
            name = str(command.get("name") or command.get("type") or "")
            raw_payload = command.get("payload") if isinstance(command.get("payload"), dict) else command
            if name in RESOURCE_QUERIES:
                return self._resource_query(name, raw_payload)
            if name == "request_code":
                return self._handle_request_code_command(raw_payload, for_host=for_host)
            if name in {"preflight_export", "cancel_preflight_export"}:
                return self._handle_preflight_command(raw_payload, cancel=name == "cancel_preflight_export")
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
            "apply_resource_trial": lambda: self._apply_resource_trial(payload),
            "apply_ai_patch": lambda: self._apply_ai_patch(payload),
            "apply_offline_draft": lambda: self._apply_ai_patch(payload),
            "discard_offline_draft": lambda: self._discard_offline_draft(payload),
            "set_resource_budget": lambda: self._set_resource_budget(payload),
            "set_asset_settings": lambda: self._asset_settings(payload),
            "add_project_font": lambda: self._add_project_font(payload),
            "remove_project_font": lambda: self._remove_project_font(payload),
            "pack_project": lambda: self._project_archive(payload, unpack=False),
            "unpack_project": lambda: self._project_archive(payload, unpack=True),
            "install_native_sdk": lambda: self._install_native_sdk(payload),
            "set_page": lambda: self._select_page(str(payload.get("page") or "")),
            "select": lambda: self._command_select(payload),
            "apply_properties": lambda: self.apply_widget_patch(
                payload.get("patch") or {},
                interaction_id=str(payload.get("interaction_id") or ""),
                expected_open_revision=payload.get("document_open_revision"),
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
            "apply_custom_theme": lambda: self._command_apply_custom_theme(payload),
            "toggle_theme_polarity": lambda: self._command_toggle_theme_polarity(payload),
            "export_theme_json": lambda: self._command_export_theme_json(),
            "import_theme_json": lambda: self._command_import_theme_json(payload),
            "set_page_background": lambda: self._set_page_background(payload),
            "set_presentation": lambda: self._set_presentation(payload),
            "get_route_history": lambda: {"ok": True, "history": list(self._runtime_history) if self.run_mode else []},
            "insert_template": lambda: self._command_insert_template(payload),
            "add_widget": lambda: self._add_standard_widget(str(payload.get("widget_type") or "button"), x=payload.get("x"), y=payload.get("y")),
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
            "duplicate_page": lambda: self._duplicate_page(str(payload.get("page") or "")),
            "rename_page": lambda: self._rename_page(str(payload.get("page") or ""), str(payload.get("name") or "")),
            "delete_page": lambda: self._delete_page(str(payload.get("page") or "")),
            "reparent_widget": lambda: self._reparent_widget(
                str(payload.get("id") or ""),
                payload.get("parent"),
                before_id=payload.get("before_id"),
                after_id=payload.get("after_id"),
            ),
            "reorder_widget": lambda: self._reorder_widget(
                str(payload.get("id") or ""),
                str(payload.get("direction") or "forward"),
            ),
            "rename_widget": lambda: self._rename_widget(str(payload.get("id") or ""), str(payload.get("name") or "")),
            "set_initial_page": lambda: self._set_initial_page(str(payload.get("page") or "")),
            "set_screen": lambda: self._set_screen(payload),
            "set_display_target": lambda: self._set_display_target(payload),
            "save_component_definition": lambda: self._save_component_definition(payload),
            "insert_component": lambda: self._insert_component_definition(payload),
            "set_grid": lambda: self._set_grid(payload),
            "set_preview_state": lambda: self._set_preview_state(str(payload.get("state") or "default")),
            "set_layout_assist": lambda: self._set_layout_assist(bool(payload.get("enabled"))),
            "upsert_data_point": lambda: self._upsert_data_point(payload),
            "delete_data_point": lambda: self._delete_data_point(payload),
            "set_data_runtime": lambda: self._set_data_runtime(payload),
            "set_data_command_result": lambda: self._set_data_command_result(payload),
            "set_workspace_layout": lambda: self._set_workspace_layout(payload),
            "nudge": lambda: self.nudge(str(payload.get("keysym") or "Right"), int(payload.get("state") or 0)),
            "enter_component": lambda: self.enter_component_scope(str(payload.get("id") or "") or None),
            "component_locations": lambda: self._component_locations(payload),
            "exit_scope": lambda: self.exit_edit_scope(),
            "intent": lambda: self._on_canvas_intent(payload.get("intent") or payload),
            "repair_webview2": lambda: None,
            "start_simulator": lambda: self._command_simulator(payload, stop=False),
            "stop_simulator": lambda: self._command_simulator(payload, stop=True),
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
            # Opening already parsed and validated the document. Clear any
            # previous issues now, then run the deeper checks on its immutable
            # snapshot without delaying the first editable projection.
            analyze_after_open = (for_host and self._on_ui is not None and self._ui_analysis_cache is None
                                  and cmd_result and cmd_result.get("ok")
                                  and name in {"open_text", "open_file", "open_example"}
                                  and self._large_project(self._document.spec))
            if analyze_after_open:
                self._ui_analysis_cache = {}
            state = self.ui_state(
                include_scene=not fast and not for_host,
                include_analysis=analysis_now and not analyze_after_open,
                lean=fast,
                include_catalog=False,
                # Code generation is intentionally lazy.  Validation and
                # generation commands still compute it explicitly; ordinary
                # edits only refresh diagnostics and the lightweight
                # projection.
                include_code=name in {"validate", "generate"} and not deferred,
            )
            if analyze_after_open:
                state["issues"] = []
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

    def _command_place(self, payload: dict) -> None:
        self._start_widget_placement(str(payload.get("widget_type") or "button"), asset=payload.get("asset"))
        self._place_widget_at(float(payload.get("x", 8)), float(payload.get("y", 8)))

    def _matches_selection_context(self, payload: dict) -> bool:
        if "selection_context" not in payload:  # Legacy clients and internal commands.
            return True
        return payload["selection_context"] == {
            "page": self.current_page, "run_epoch": self._run_epoch,
            "asset_context_token": self._resources.token, "edit_scope": self._edit_scope,
        }

    def _command_select(self, payload: dict) -> dict | None:
        if not self._matches_selection_context(payload):
            return {"ok": False, "cancelled": True, "error": "编辑页面已切换"}
        self._select_ids(list(payload.get("ids") or []))
        return None

    def _confirm_same_selection(self, payload: dict, *, command: bool = False) -> bool:
        """Reuse only an inspector already published for this exact design context."""
        previous = self._last_ui_projection
        if (not previous or not self._on_ui or self.run_mode or self.preview_state_mode != "default"
                or self._last_command_result is not None or not isinstance(payload, dict)
                or not self._matches_selection_context(payload)
                or not self.selected_widget or self.selected_ids != [self.selected_widget]
                or payload.get("ids") != self.selected_ids or previous.get("selected_ids") != self.selected_ids
                or (previous.get("selected_widget") or {}).get("id") != self.selected_widget
                or previous.get("revision") != self._document.revision
                or previous.get("document_open_revision") != self._document_open_revision
                or previous.get("options") != self._published_canvas_options
                or previous.get("options") != self._canvas_options_payload()):
            return False
        # Preserve projection sequencing and per-request acknowledgements,
        # including for legacy clients that read the result from the delta.
        result = {"ok": True, "command": "select"} if command else None
        if command and payload.get("request_id") is not None:
            result["request_id"] = payload["request_id"]
        state = {"revision": self._document.revision, "command_result": result}
        if not command and payload.get("interaction_id"):
            state["selection_interaction_id"] = payload["interaction_id"]
        self._on_ui(self.format_ui_message(state))
        if result and "request_id" in result:
            self._on_ui({"type": "command_result", "result": result})
        return True

    def _select_ids(self, ids: list[str]) -> None:
        selection = [str(i) for i in ids if i]
        if selection != self.selected_ids:
            self._end_edit_group()
        self.selected_ids = selection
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
        self._end_edit_group()
        self._edit_scope = None
        self._definition_location_cache = None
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

        # Workspace sizing is browser chrome, not an LVGL scene change.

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
