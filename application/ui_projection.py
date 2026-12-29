"""UI state projection, delta diffing, background analysis, async code preview, and data contract CRUD."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import time
from functools import cached_property
from pathlib import Path
from typing import Any

from application.canvas_scene import page_background
from application.data_binding_workflow import preflight_data_binding
from application.editor_capabilities import (
    CAPABILITY_CATALOG_VERSION,
    editable_property_names,
    get_capability_catalog,
    property_support,
    widget_capability,
)
from application.editor_core import WIDGET_TYPE_GROUPS, WIDGET_TYPE_LABELS
from application.project_assets import legacy_candidates
from application.project_diagnostics import diagnose_project, diagnose_project_incremental, issues_to_ui
from application.project_starters import starter_choices
from codegen.api import lvgl_code
from codegen.names import CNameRegistry
from domain.data_contract import (
    COMMAND_RESULT_TYPES,
    RUNTIME_CAPACITY_LIMITS,
    bindable_properties,
    contract_projection,
    migrate_project_to_v2,
)
from domain.lvgl_targets import TARGETS, project_target
from domain.lvgl_themes import active_theme_id, composite_templates_catalog, resolve_project_theme, theme_presets_catalog, theme_tokens_dict
from domain.project import external_control_properties, widget_parent_id
from domain.generation import resolve_generation_target
from domain.project import validate_spec
from infrastructure.project_assets import ProjectAssets


class UiProjectionMixin:
    @cached_property
    def _editor_edition(self) -> str:
        if not getattr(sys, "frozen", False):
            return "source"
        from infrastructure.native_sdk import is_frozen_base_edition
        return "base" if is_frozen_base_edition() else "full"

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
        selection_interaction_id: str | None = None,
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
        if selection_interaction_id:
            state["selection_interaction_id"] = selection_interaction_id
        self._on_ui(self.format_ui_message(state))

    def _generator_api_version(self, spec: dict[str, Any] | None = None) -> str:
        data = spec or self._document.spec
        return f"v{resolve_generation_target(data)}"

    @staticmethod
    def _large_project(spec: dict[str, Any]) -> bool:
        return sum(len(page.get("widgets") or ()) for page in spec.get("pages", ())) >= 1000

    def _compute_ui_analysis(
        self,
        spec: dict[str, Any],
        key: int,
        *,
        include_code: bool = True,
        change_set: dict[str, Any] | None = None,
        resources: ProjectAssets | None = None,
        background: bool = False,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        resources = resources or self._resources
        generator = self._generator_api_version(spec)
        try:
            previous = getattr(self, "_ui_analysis_cache", None)
            previous_issues = previous.get("issue_objects") if isinstance(previous, dict) else None
            previous_key = previous.get("key") if isinstance(previous, dict) else None
            previous_spec = getattr(self, "_ui_analysis_spec", None)
            check = diagnose_project
            kwargs = dict(resources=resources, generator=generator, revision=key, include_pass=False)
            if previous_key == key - 1 and isinstance(previous_spec, dict) and isinstance(previous_issues, list):
                check = diagnose_project_incremental
                kwargs.update(previous_spec=previous_spec, previous_issues=previous_issues, change_set=change_set)
            diagnosed = None
            if background and self._analysis_worker_enabled and self._large_project(spec):
                # CPU-heavy validation in another Python thread still stalls
                # the command pipe. Spawn lazily, with at most one snapshot in
                # flight. Only this session can publish the resulting issues.
                try:
                    from concurrent.futures import ProcessPoolExecutor
                    from multiprocessing import get_context
                    with self._command_lock:
                        if not self._closing and self._analysis_pool is None:
                            self._analysis_pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
                        pool = self._analysis_pool
                    if pool is not None:
                        diagnosed = pool.submit(check, spec, **kwargs).result()
                except Exception:  # A restricted host may disallow child processes.
                    if not self._closing:
                        self.logger.exception("后台诊断进程不可用，切回编辑器内诊断")
                        self._analysis_worker_enabled = False
            if diagnosed is None:
                diagnosed = check(spec, **kwargs)
            issues = issues_to_ui(diagnosed)
        except Exception as exc:  # noqa: BLE001
            issues = [{
                "level": "error",
                "level_zh": "错误",
                "stage": "diagnose",
                "code": "diagnose.failed",
                "message": str(exc),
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
        if self._closing or self._on_ui is None or self._ui_analysis_running:
            return
        now = time.monotonic()
        # Let a page switch and its first inspector update finish before
        # competing with preview compilation. Same-page selection never
        # extends the quiet period, and the original one-second cap still applies.
        context = (self._document.revision, self.current_page)
        if self._ui_analysis_timer is None or self._ui_analysis_context != context:
            self._ui_analysis_context = context
            self._ui_analysis_changed_at = now
        if self._ui_analysis_timer is not None:
            return

        def schedule(delay: float) -> None:
            timer = threading.Timer(delay, finish)
            timer.daemon = True
            self._ui_analysis_timer = timer
            timer.start()

        def finish() -> None:
            with self._command_lock:
                self._ui_analysis_timer = None
                snapshot = self._document.spec
                revision = self._document.revision
                resources = self._resources
                cached = getattr(self, "_ui_analysis_cache", None)
                if self._closing or (cached is not None and cached.get("key") == revision):
                    return
                delay = min(self._ui_analysis_changed_at + 0.20, now + 1.0) - time.monotonic()
                if delay > 0.001:
                    schedule(delay)
                    return
                change_set = self._last_change_set
                self._ui_analysis_running = True
            result = None
            try:
                result = self._compute_ui_analysis(snapshot, revision, resources=resources,
                                                   include_code=False, change_set=change_set, background=True)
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

        schedule(0.20)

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
            # Clearing the selection on a page switch also clears this map.
            # Clients using editable_properties can skip resending every
            # property's support details on the first click of each page.
            if not self._canvas_bridge.omit_property_capabilities:
                field_names = set(editable_props) | set(selected.keys()) | {
                    "text", "asset", "image_align", "target", "checked", "visible", "locked",
                    "min_value", "max_value", "value", "bg_color", "text_color", "border_color",
                    "border_width", "radius", "opa", "font_size", "font_family", "font_id",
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
            "component_impact": dict(self._definition_locations().summary) if self._edit_scope else None,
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
            "board_target": spec.get("board_target") or "generic_cmake",
            "language": self.language_var.get(),
            "canvas_locale": self._canvas_locale if self._canvas_locale in (spec.get("translations") or {}) else "",
            "canvas_locales": list(spec.get("translations") or {}),
            # Property edits use lean projections too. The snapshot warning
            # must follow every committed revision without waiting for analysis.
            "simulator_running": self._simulator_running(),
            "simulator_stage": getattr(self._run_controller.stage, "value", str(self._run_controller.stage)),
            "simulator_sequence": self._run_controller.sequence,
            "simulator_snapshot": self._run_controller.snapshot(self._document.revision, self._document_open_revision),
            "native_sdk_missing": bool(getattr(self, "_native_sdk_missing", False)),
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
            "editor_edition": self._editor_edition,
            "project_fonts": list(spec.get("project_fonts") or []),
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
            "active_theme_tokens": theme_tokens_dict(resolve_project_theme(spec)),
            "preview_state_mode": str(getattr(self, "preview_state_mode", "default") or "default"),
            "page_animations": [
                {
                    "id": str(w.get("id") or ""),
                    "type": str(w.get("type") or ""),
                    "animation": dict(w.get("animation") or {}),
                }
                for w in self._active_widgets(spec)
                if isinstance(w, dict) and w.get("animation")
            ],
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
            "workspace_layout": dict(self._workspace_layout),
            "recovery_sessions": list(self._recovery_prompt or []),
        })
        # DSL 文本仅在含场景的全量刷新时序列化，避免选中/诊断推送重复 dumps。
        if include_scene:
            state["dsl"] = json.dumps(spec, ensure_ascii=False, indent=2)
        return state

    def _generate_code_files_snapshot(self, snapshot: dict[str, Any], revision: int, resources: ProjectAssets) -> dict[str, Any]:
        # ``snapshot`` is a published document root, which edits never mutate
        # (they replace the root). Copy it here, outside the command lock, so
        # the generator cannot touch the document whatever it does to its input.
        snapshot = copy.deepcopy(snapshot)
        with tempfile.TemporaryDirectory(prefix="agent-gui-code-") as folder:
            root = Path(folder)
            paths = self._codegen_generate(snapshot, root, resources=resources)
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
        result = self._generate_code_files_snapshot(self._document.spec, revision, self._resources)
        if self._document.revision == revision:
            self._code_files_cache = result
        return dict(result)

    @staticmethod
    def _code_view(result: dict[str, Any], payload: Any) -> dict[str, Any]:
        """The part of a generated-code result the caller asked for.

        A caller that names a ``file`` (the code panel) gets every file name and
        that one file's text: the full set is often megabytes of image and font
        arrays the panel never shows at once. Without ``file`` the whole result
        is returned, as before.
        """
        if not (isinstance(payload, dict) and "file" in payload) or result.get("ok") is False:
            return dict(result)
        files = result.get("files") or {}
        wanted = str(payload.get("file") or "")
        view = {key: value for key, value in result.items() if key not in {"files", "code"}}
        view["names"] = list(files)
        view["files"] = {wanted: files[wanted]} if wanted in files else {}
        return view

    def _handle_request_code_command(self, payload: dict[str, Any], *, for_host: bool) -> dict[str, Any]:
        request_id = payload.get("request_id") if isinstance(payload, dict) else None
        with self._timed_command_lock("request_code"):
            revision = self._document.revision
            cached = getattr(self, "_code_files_cache", None)
            if cached and cached["revision"] == revision:
                cmd_result = {**self._code_view(cached, payload), "command": "request_code"}
                if request_id is not None:
                    cmd_result["request_id"] = request_id
                self._last_command_result = cmd_result
                return {"ok": True, "result": cmd_result}
            snapshot = self._document.spec  # copied by the worker, not under the lock
            resources = self._resources
            on_ui = self._on_ui
            if on_ui is not None:
                self._code_request_seq += 1
                seq = self._code_request_seq
                worker = threading.Thread(
                    target=self._run_request_code_async,
                    args=(request_id, seq, snapshot, revision, resources, payload),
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
            cmd_result = {**self._code_view(generated, payload), "command": "request_code"}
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
        payload: Any = None,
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
            payload_res = {**self._code_view(result, payload), "command": "request_code"}
            if request_id is not None:
                payload_res["request_id"] = request_id
            if seq == self._code_request_seq:
                self._last_command_result = payload_res
            self._on_ui({"type": "command_result", "result": payload_res})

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

    def _set_data_runtime(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Set or clear (None/"") the generated data runtime's capacities in data_contract.runtime."""
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        requested = payload.get("runtime")
        if not isinstance(requested, dict):
            raise ValueError("运行时容量需要一个对象")
        spec = self.read_spec()
        if not isinstance(spec.get("data_contract"), dict):
            return {"ok": False, "error": "请先添加数据点或命令，再设置运行时容量"}
        contract = copy.deepcopy(spec["data_contract"])
        runtime = dict(contract.get("runtime") or {}) if isinstance(contract.get("runtime"), dict) else {}
        labels = {"string_capacity": "文本上限", "event_queue_capacity": "事件队列", "command_queue_capacity": "命令队列"}
        for key, minimum, maximum in RUNTIME_CAPACITY_LIMITS:
            if key not in requested:
                continue
            value = requested[key]
            contract.pop(key, None)  # the compact top-level form moves into runtime
            if value is None or value == "":
                runtime.pop(key, None)
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or (isinstance(value, float) and not value.is_integer()) or not minimum <= value <= maximum:
                raise ValueError(f"{labels[key]}必须是 {minimum}–{maximum} 的整数")
            runtime[key] = int(value)
        if runtime:
            contract["runtime"] = runtime
        else:
            contract.pop("runtime", None)
        spec["data_contract"] = contract
        validate_spec(spec)
        resolve_generation_target(spec)
        self._push_history()
        self._write_spec_to_editor(spec, change_set={
            "kinds": ["data"], "pages": [], "widget_ids": [], "hot": False, "structural": False,
        })
        self._set_status("已保存运行时容量")
        self.render_preview(spec)
        return {"ok": True, "runtime": runtime}

    def _set_data_command_result(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Declare what a command's acknowledgement may carry back (data_contract.commands[].result_type)."""
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        command_id = str(payload.get("id") or "").strip()
        result_type = str(payload.get("result_type") or "text")
        if result_type not in COMMAND_RESULT_TYPES:
            raise ValueError("命令结果类型只能是 text、none、number 或 boolean")
        spec = self.read_spec()
        contract = copy.deepcopy(spec.get("data_contract")) if isinstance(spec.get("data_contract"), dict) else {}
        commands = contract.get("commands") if isinstance(contract.get("commands"), list) else []
        command = next((item for item in commands if isinstance(item, dict)
                        and str(item.get("id", item.get("command")) or "") == command_id), None)
        if command is None:
            return {"ok": False, "error": f"未找到命令：{command_id or '(空)'}"}
        if result_type == "text":
            command.pop("result_type", None)  # the default
        else:
            command["result_type"] = result_type
        spec["data_contract"] = contract
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec, change_set={
            "kinds": ["data"], "pages": [], "widget_ids": [], "hot": False, "structural": False,
        })
        self._set_status(f"已保存命令结果类型：{command_id}")
        self.render_preview(spec)
        return {"ok": True, "id": command_id, "result_type": result_type}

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
        if target.max_generator_api < 3 and (payload or {}).get("operation") != "simulate":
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
        simulate = plan.get("operation") == "simulate"
        if simulate and all(row["status"] == "noop" for row in checked["targets"]):
            return {**checked, "skipped": True}
        raw_contract = candidate.get("data_contract") if isinstance(candidate.get("data_contract"), dict) else {}
        if not simulate and int(raw_contract.get("version", 1) or 1) < 2:
            candidate = migrate_project_to_v2(candidate)
        validate_spec(candidate)
        resolve_generation_target(candidate)
        self._push_history()
        self._write_spec_to_editor(
            candidate,
            change_set={
                "kinds": ["simulator_data" if simulate else "binding"],
                "data_changed": not simulate,
                "pages": [str(plan.get("target_scope") or plan.get("target_page") or self.current_page or "")],
                "widget_ids": checked["plan"]["target_ids"],
                "structural": str(plan.get("operation") or "") == "expose_port",
            },
            sync_editor=False,
        )
        if simulate:
            action = "已移除模拟数据" if plan["simulator_data"] is None else "已设置模拟数据"
            self._set_status(f"{action}，下次原生验证时生效")
        else:
            self._set_status(f"已应用数据绑定（{len(checked.get('targets') or [])} 个控件）")
        self.render_preview(candidate)
        checked.update(ok=True, revision=int(self._document.revision))
        return checked
