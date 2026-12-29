"""Compile and deliver preview scenes, manage native validation and process runtime inputs."""
from __future__ import annotations

import os

import copy
import logging
import threading
from typing import Any, Callable

from application.canvas_bridge import CanvasState
from application.canvas_scene import build_scene, build_widget_node
from application.preview_compiler import PreviewCompiler
from application.run_pipeline import RunStage
from domain.data_binding_graph import apply_transform, iter_binding_routes
from domain.data_contract import parse_binding
from domain.display_profile import project_for_display
from domain.lvgl_targets import project_target
from domain.presentation import palettes
from domain.project import (
    CONTAINER_TYPES,
    is_project_spec,
    textarea_for_keyboard,
    widget_abs_xy,
    widget_parent_id,
)
from infrastructure.native_sdk import NativeSdkMissing
from infrastructure.project_assets import ProjectAssets


class RuntimePreview(PreviewCompiler):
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

    def _localized_view(self, spec: dict) -> dict:
        locale = self._canvas_locale
        if not locale or locale not in (spec.get("translations") or {}):
            return spec
        from domain.translations import translated_project
        cached = self._locale_cache
        if cached is None or cached[0] is not spec or cached[1] != locale:
            cached = self._locale_cache = (spec, locale, translated_project(spec, locale))
        return cached[2]

    def _state_preview_view(self, spec: dict[str, Any], page_name: str) -> dict[str, Any]:
        """Return an ephemeral view applying previewed state styles onto selected widgets without mutating the document."""
        mode = str(getattr(self, "preview_state_mode", "default") or "default").strip().lower()
        if mode == "default" or mode not in {"pressed", "focused", "checked", "disabled", "edited"}:
            return spec
        selected = set(self.selected_ids or ())
        pages = spec.get("pages") or []
        target_idx = next((i for i, p in enumerate(pages) if isinstance(p, dict) and p.get("name") == page_name), None)
        if target_idx is None:
            return spec
        target_page = pages[target_idx]
        widgets = target_page.get("widgets") or []
        mutated = False
        new_widgets = []
        for w in widgets:
            if not isinstance(w, dict):
                new_widgets.append(w)
                continue
            wid = str(w.get("id") or "")
            main_override: dict[str, Any] = {}
            ind_override: dict[str, Any] = {}
            knob_override: dict[str, Any] = {}
            raw_styles = w.get("styles")
            if isinstance(raw_styles, list):
                for rule in raw_styles:
                    if not isinstance(rule, dict) or rule.get("state") != mode:
                        continue
                    part = str(rule.get("part") or "main")
                    rprops = rule.get("props") if isinstance(rule.get("props"), dict) else {}
                    if part == "main":
                        main_override.update(rprops)
                    elif part == "indicator":
                        ind_override.update(rprops)
                    elif part == "knob":
                        knob_override.update(rprops)
            elif isinstance(raw_styles, dict):
                if isinstance((raw_styles.get("main") or {}).get(mode), dict):
                    main_override.update(raw_styles["main"][mode])
                if isinstance((raw_styles.get("indicator") or {}).get(mode), dict):
                    ind_override.update(raw_styles["indicator"][mode])
                if isinstance((raw_styles.get("knob") or {}).get(mode), dict):
                    knob_override.update(raw_styles["knob"][mode])
            should_apply = (not selected or wid in selected) and bool(main_override or ind_override or knob_override or mode == "checked")
            if not should_apply:
                new_widgets.append(w)
                continue
            cloned = copy.deepcopy(w)
            st = cloned.setdefault("style", {})
            if isinstance(main_override, dict):
                st.update(main_override)
            if isinstance(ind_override, dict) and "bg_color" in ind_override:
                st["indicator_color"] = ind_override["bg_color"]
            if isinstance(knob_override, dict) and "bg_color" in knob_override:
                st["knob_color"] = knob_override["bg_color"]
            if mode == "checked" and cloned.get("type") in {"switch", "checkbox", "led"}:
                cloned["checked"] = True
            mutated = True
            new_widgets.append(cloned)
        if not mutated:
            return spec
        cloned_pages = list(pages)
        cloned_pages[target_idx] = {**target_page, "widgets": new_widgets}
        return {**spec, "pages": cloned_pages}

    def _set_preview_state(self, state_name: str) -> dict[str, Any]:
        valid = {"default", "pressed", "focused", "checked", "disabled", "edited"}
        mode = str(state_name or "default").strip().lower()
        if mode not in valid:
            raise ValueError(f"不支持的状态预览模式：{mode}")
        if self.preview_state_mode != mode:
            self._bump_runtime_state_revision()
        self.preview_state_mode = mode
        self.render_preview()
        label_map = {"default": "默认（关闭状态预览）", "pressed": "按下态", "focused": "聚焦态", "checked": "选中态", "disabled": "禁用态", "edited": "编辑态"}
        self._set_status(f"画布状态预览：{label_map[mode]}")
        return {"ok": True, "preview_state_mode": mode}

    def _preview_source(self, spec: dict, page: str | None, run_mode: bool) -> dict:
        """Share the same ephemeral view between the overlay and asynchronous LVGL renderer."""
        spec = self._localized_view(spec)
        if not run_mode:
            return self._state_preview_view(spec, str(page or ""))
        view = self._runtime_project_view(spec, mutable_page=str(page or ""))
        self._apply_runtime_data_to_project(view)
        return project_for_display(view)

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
        font_design = spec
        preview_source = self._preview_source(spec, selected_page, selected_run_mode)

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
        with self._preview_compile_lock:
            scene.update(self._build_preview_program(preview_source, selected_page, resources,
                         **({"font_design": project_for_display(font_design) if selected_run_mode else font_design}
                            if font_design.get("project_font") else {})))
        return scene

    def _recover_preview_program(self, request: dict[str, Any]) -> bool:
        """Recover a missing indexed-edit base without reloading the document and scene."""
        revision = request.get("document_revision")
        if (type(revision) is not int or self._canvas_bridge.revision != self._document.revision
                or self.run_mode or self._edit_scope or self.preview_state_mode != "default"):
            return False
        release = project_target(self._document.spec).release
        scope = self._resources.token
        if (request.get("page") != self.current_page or request.get("resource_scope") != scope
                or request.get("lvgl_release") != release):
            return False
        if revision < self._document.revision:
            # The ordered document stream has advanced. The next preview
            # carries its own generation and can request recovery if needed.
            return True
        context = (self.current_page, scope, self._runtime_state_revision, self._run_epoch, release)
        frame = self._previous_design_frame
        if (revision != self._document.revision or not frame or frame[:2] != (context, revision)
                or not frame[2] or frame[2]["generation"] != request.get("preview_generation")):
            return False
        # The compiler replaces this immutable frame as a unit. Send it
        # inline, so subsequent edits cannot overtake another ticket fetch.
        self._canvas_host.post_json({
            "type": "preview_program", "protocol": 2, "lvgl_release": release,
            "document_revision": revision, "runtime_revision": self._runtime_state_revision,
            "run_input_sequence": self._run_input_sequence, "page": self.current_page,
            "preview_generation": frame[2]["generation"], "program": frame[2],
        })
        return True

    def _on_bridge_outbound(self, message: dict[str, Any]) -> None:
        if message.get("type") in {"load", "patch"}:
            try:
                message = dict(message)
                snapshot = message.get("snapshot") or self._document.spec
                message.setdefault("protocol", 2)
                if message.get("type") == "patch":
                    message["change_set"] = message.get("change_set") or self._classify_patch_operations(message.get("operations") or [])
                previous = self._last_bridge_scene
                fast_scene = None
                if (
                    message["type"] == "patch"
                    and message["change_set"].get("hot")
                    and not message["change_set"].get("structural")
                    and previous
                    and previous.get("document_revision") == message["base_revision"]
                ):
                    fast_scene = self._try_incremental_hot_scene(
                        previous,
                        snapshot,
                        message["change_set"],
                        int(message["revision"]),
                    )
                if fast_scene is not None:
                    built_scene, delta = fast_scene
                    message["scene_delta"] = delta
                else:
                    self._bridge_node_indices = None
                    built_scene = self.build_preview_scene(snapshot, include_program=False)
                    built_scene["document_revision"] = message["revision"]
                    # Hot edits still need an authoritative correction. If the
                    # previous scene is for another page or scope, send the scene.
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
                # A document load may immediately replace the startup design.
                # Reserve the zero-delay page path for an existing document.
                self._schedule_preview_compile(self._document.spec, int(message["revision"]), operations=message.get("operations", ()))

    def _try_incremental_hot_scene(
        self,
        previous: dict[str, Any],
        snapshot: dict[str, Any],
        change_set: dict[str, Any],
        revision: int,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Update only touched leaf widget nodes in O(k) instead of rebuilding the whole page."""
        if self.run_mode or self._canvas_locale or self.preview_state_mode != "default":
            return None
        affected_ids = [str(wid) for wid in (change_set.get("widget_ids") or []) if wid]
        if not affected_ids or len(affected_ids) > 32:
            return None
        expected_page = (
            f"component:{self._edit_scope.get('name')}"
            if isinstance(self._edit_scope, dict) and self._edit_scope.get("kind") == "component"
            else str(self.current_page or "")
        )
        if previous.get("page") != expected_page:
            return None
        if change_set.get("pages") and set(change_set["pages"]) != {expected_page}:
            return None  # A different scope may reuse the same local object ID.
        if previous.get("edit_scope") != (self._edit_scope if isinstance(self._edit_scope, dict) else None):
            return None
        if int(previous.get("runtime_revision", -1)) != int(self._runtime_state_revision):
            return None
        if list(self.selected_ids) != list(previous.get("selected_ids") or []):
            return None
        prev_grid = previous.get("grid") if isinstance(previous.get("grid"), dict) else {}
        if bool(self.grid_enabled.get()) != bool(prev_grid.get("enabled")):
            return None
        if self._grid_size() != prev_grid.get("size"):
            return None
        if bool(self._layout_assist or self._preview_display_mode == "compare") != bool(previous.get("layout_assist")):
            return None

        if snapshot is not self._document.spec:
            return None
        self._active_widgets(snapshot)
        if not self._active_parent_ids.isdisjoint(affected_ids):
            return None  # Moving a parent can also invalidate its descendants.
        by_id = self._active_widget_by_id
        prev_nodes = previous.get("nodes") or []
        # Expanded components make node positions different from widget positions.
        # Only leaf replacement preserves this ordering. A full scene resets it.
        node_index_by_id = getattr(self, "_bridge_node_indices", None)
        if node_index_by_id is None or previous is not self._last_bridge_scene:
            node_index_by_id = {node["id"]: i for i, node in enumerate(prev_nodes) if node.get("id")}
            if previous is self._last_bridge_scene:
                self._bridge_node_indices = node_index_by_id

        palette = next(iter(palettes(snapshot).values()), {}) if snapshot.get("design_tokens") else {}
        selected_set = set(self.selected_ids)
        asset_url_for = self._resources.url
        new_nodes = list(prev_nodes)
        upsert_nodes: list[dict[str, Any]] = []

        for wid in affected_ids:
            widget = by_id.get(wid)
            node_idx = node_index_by_id.get(wid)
            if widget is None or node_idx is None:
                return None
            wtype = str(widget.get("type") or "")
            if wtype in CONTAINER_TYPES or wtype == "component":
                return None
            # Only fast-path plain integer geometry; percentage / content sizing uses layout_engine.
            raw_x = widget.get("x", 0)
            raw_y = widget.get("y", 0)
            raw_w = widget.get("width")
            raw_h = widget.get("height")
            if not (isinstance(raw_x, int) and not isinstance(raw_x, bool) and isinstance(raw_y, int) and not isinstance(raw_y, bool)):
                return None
            if raw_w is not None and not (isinstance(raw_w, int) and not isinstance(raw_w, bool)):
                return None
            if raw_h is not None and not (isinstance(raw_h, int) and not isinstance(raw_h, bool)):
                return None
            parent_id = widget_parent_id(widget)
            if parent_id:
                parent_widget = by_id.get(parent_id)
                parent_layout = (parent_widget.get("layout") if isinstance(parent_widget, dict) else None) or {}
                if isinstance(parent_layout, dict) and str(parent_layout.get("type") or "absolute") in {"flex", "grid"}:
                    return None
                parent_idx = node_index_by_id.get(parent_id)
                if parent_idx is None:
                    return None
                parent_node = prev_nodes[parent_idx]
                px, py = int(parent_node["x"]), int(parent_node["y"])
            else:
                px, py = 0, 0
            old_node = prev_nodes[node_idx]
            geom = {
                "x": px + raw_x,
                "y": py + raw_y,
                "w": raw_w if raw_w is not None else int(old_node["w"]),
                "h": raw_h if raw_h is not None else int(old_node["h"]),
            }
            asset_url = asset_url_for(str(widget.get("asset"))) if widget.get("asset") else None
            updated = build_widget_node(
                widget,
                geom,
                selected=wid in selected_set,
                asset_url=asset_url,
                palette=palette,
            )
            updated["parent_layout"] = "absolute"
            updated["grid_cell"] = copy.deepcopy(widget.get("grid")) if isinstance(widget.get("grid"), dict) else None
            new_nodes[node_idx] = updated
            if updated != old_node:
                upsert_nodes.append(updated)

        built_scene = {
            **previous,
            "nodes": new_nodes,
            "document_revision": revision,
        }
        delta = {
            "kind": "incremental",
            "leaf_only": True,
            "upsert_nodes": upsert_nodes,
            "remove_ids": [],
            "selected_ids": list(built_scene.get("selected_ids") or []),
            "screen": built_scene.get("screen"),
            "runtime_revision": built_scene.get("runtime_revision"),
        }
        return built_scene, delta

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
        target = project_target(self._document.spec)
        selected = list(self.selected_ids or [])
        if not selected and self.selected_widget:
            selected = [self.selected_widget]
        return {
            "page": self.current_page,
            "asset_context_token": self._resources.token,
            "selected_ids": selected,
            "wasm_preview": target.wasm_preview,
            "default_preview_state": self.preview_state_mode == "default",
            "lvgl_release": target.release,
            "layout_assist": bool(self._layout_assist) or self._preview_display_mode == "compare",
            "grid_enabled": bool(self.grid_enabled.get()),
            "grid_size": self._grid_size(),
            "run_mode": bool(self.run_mode),
            "run_epoch": self._run_epoch,
            "presentation_session": getattr(self, "_presentation_session", 0),
            "transition": self._route_motion if self._route_motion and self._route_motion["epoch"] == self._run_epoch else None,
            "run_input_sequence": self._run_input_sequence,
            "place_tool": self._place_tool,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
        }

    def _post_canvas_options(self, options: dict[str, Any] | None = None) -> None:
        if self._canvas_host is None:
            return
        options = options if options is not None else self._canvas_options_payload()
        if options != self._published_canvas_options:
            if (not self.run_mode and self.preview_state_mode != "default" and self._published_canvas_options
                    and options["selected_ids"] != self._published_canvas_options.get("selected_ids")):
                self._bump_runtime_state_revision()
                self._push_instant_canvas()
                return
            self._published_canvas_options = options
            self._canvas_host.post_json({"type": "options", "options": options})

    def _push_instant_canvas(self, *, force_full: bool = False) -> None:
        # ProjectDocument publishes immutable revisions; bridge/load performs
        # its own defensive copy only for a full sync.
        spec = self._document.spec
        # A different document has no useful patch base. Diffing and then
        # applying a replacement of every widget clones the new tree twice.
        opening = (self._document_open_revision == self._document.revision
                   and self._canvas_bridge.revision != self._document.revision)
        if force_full or self._canvas_bridge.revision == 0 or opening:
            emitted = self._canvas_bridge.load(spec, self._document.revision, published=True)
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
            self._bridge_node_indices = None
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
            and intent.get("lvgl_release", "9.5.0") == project_target(self._document.spec).release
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
            if row.get("event") == "overlay_route":
                target = row.get("page")
                if any(b.get("page") == target for o in self._document.spec.get("overlays", ()) for b in o.get("buttons", ())) and target:
                    self._runtime_history.append(self.current_page)
                    self._select_page(target)
                    self._route_motion = None
                break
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
                if self.run_mode or not self._matches_selection_context(intent) or self._confirm_same_selection(intent):
                    return
                self._select_ids(intent.get("ids") or [])
                self._emit_ui(include_scene=False, include_analysis=False,
                              selection_interaction_id=intent.get("interaction_id"))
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
            self._set_status(f"画布意图失败: {exc}")

    def _set_run_mode(self, run: bool) -> None:
        english = str(self.language_var.get()) == "English"
        wanted = ("Run" if english else "运行模式") if run else ("Design" if english else "设计模式")
        already = bool(self.run_mode) == bool(run) and str(self.mode_var.get()) == wanted
        self.mode_var.set(wanted)
        if already:
            self.run_mode = bool(run)
        else:
            self._mode_changed()
        self._set_status((
            ("Interactive preview enabled" if run else "Edit mode enabled") if english else
            ("交互预览已开启，可操作画布控件" if run else "已返回编辑，可选择和调整控件")
        ))

    def _mode_changed(self) -> None:
        was_run_mode = bool(self.run_mode)
        self.run_mode = str(self.mode_var.get()) in {"运行模式", "Run"}
        if was_run_mode != self.run_mode:
            self._run_epoch += 1
            self._presentation_session = self._run_epoch
            self._bump_runtime_state_revision()
        if not self.run_mode:
            if self._run_focus_id is not None:
                self._bump_runtime_state_revision()
            self._run_focus_id = None
        state = "disabled" if self.run_mode else "normal"
        self._set_screen_editable(not self.run_mode)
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
        self._sync_screen_state(spec)

    def render_preview(self, spec: dict | None = None) -> None:
        spec = spec or self._document.spec
        self._push_instant_canvas()
        self._redraw_canvas(spec)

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
            self._set_status(message)
            self._log(message)
            self._emit_ui()

        check_cancelled()
        dest = bundled_runtime_directory()
        target = project_target(spec)
        profile = find_embedded_runtime(target.release)
        status: list[str] = []
        if not profile:
            from infrastructure.native_sdk import (
                NATIVE_SDK_ZIP_NAME,
                SDK_MANIFEST_NAME,
                inspect_native_sdk,
                is_frozen_base_edition,
                read_package_manifest,
            )
            from infrastructure.paths import runtime_search_roots

            base_edition = is_frozen_base_edition()
            has_sdk_manifest = any((root / SDK_MANIFEST_NAME).is_file() for root in runtime_search_roots())
            if base_edition or has_sdk_manifest:
                pkg_manifest = read_package_manifest() or {}
                sdk_info = inspect_native_sdk(
                    releases=(target.release,),
                    expected_compat_id=pkg_manifest.get("expected_sdk_compat_id"),
                    verify_all_files=False,
                )
                if sdk_info["state"] in ("version_mismatch", "corrupted"):
                    raise RuntimeError(sdk_info["message"])
                if base_edition and os.environ.get("AGENT_GUI_ALLOW_ONLINE_SDK") != "1":
                    raise NativeSdkMissing(
                        f"当前基础版未安装配套 Windows Native SDK，不能执行原生验证。"
                        f"请在功能搜索中执行“安装 Native SDK 离线包”并选择 {NATIVE_SDK_ZIP_NAME}；"
                        f"也可以运行 LVGLGui.exe install-sdk <压缩包路径>。"
                    )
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

    def _command_simulator(self, payload: dict, *, stop: bool) -> dict | None:
        # Edit flushing can outlive the project or the simulator it targeted.
        # A retry may only replace that specific build or running process.
        replace = payload.get("revalidate") is True
        if ((replace and "simulator_sequence" not in payload)
                or payload.get("document_open_revision", self._document_open_revision) != self._document_open_revision
                or payload.get("simulator_sequence", self._run_controller.sequence) != self._run_controller.sequence):
            return {"ok": False, "cancelled": True, "error": "工程或原生验证已切换，请重新操作"}
        if stop:
            self.stop_lvgl_validation()
        else:
            self.start_lvgl_validation(replace=replace, demo_data=payload.get("demo_data") is not False)

    def start_lvgl_validation(self, *, replace: bool = False, demo_data: bool = True) -> None:
        import subprocess
        import threading

        from infrastructure.lvgl_simulator import OperationCancelled, configure_and_build, create_project, find_executable

        with self._command_lock:
            if not replace and self._simulator_running():
                self.stop_lvgl_validation()
                return
            if not replace and self._run_controller.busy:
                return
            spec = self.read_spec()
            release = project_target(spec).release
            if replace and self._run_controller.current is not None:
                self._reset_lvgl_validation()
            resources = self._resources
            document_dir = resources.project_dir
            self._validation_armed = True
            self._native_sdk_missing = False
            request = self._run_controller.request(
                spec, run_after_build=True, reason="validate",
                revision=getattr(getattr(self, "_document", None), "revision", 0),
                document_open_revision=getattr(self, "_document_open_revision", 0), lvgl_release=release,
            )
            # Capture this request's token before a later stop/retry replaces it.
            cancel_event = self._run_controller.cancel_event_for(request)
            self._preview_session.begin_rebuild("验证 LVGL")
            self._set_status("正在准备 LVGL 模拟器…")
            self._emit_ui()

        def progress(message: str) -> None:
            with self._command_lock:
                if not self._run_controller.is_current(request):
                    return
                self._set_status(message)
                self._log(message)
                self._emit_ui()

        def failed(exc: Exception) -> None:
            with self._command_lock:
                if not self._run_controller.fail(request):
                    return
                self._validation_armed = False
                self._log(f"验证 LVGL 失败: {exc}", logging.ERROR)
                self._native_sdk_missing = isinstance(exc, NativeSdkMissing)
                self._preview_session.fail_current(str(exc))
                self._set_status(f"验证 LVGL 失败: {exc}")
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
                        self._set_status("正在构建 LVGL 模拟器…")
                        self._emit_ui()
                    output = request.output_dir
                    output.mkdir(parents=True, exist_ok=True)
                    project = create_project(spec, output, profile, resources=resources, document_dir=document_dir,
                                             demo_data=demo_data)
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
                            self._validation_armed = False
                            self._set_status("LVGL 模拟器构建失败，见运行日志")
                            self._emit_ui()
                            return
                        exe = find_executable(project)
                        if exe is None or not exe.is_file():
                            self._preview_session.fail_current("未找到模拟器可执行文件")
                            self._run_controller.fail(request)
                            self._validation_armed = False
                            self._set_status("未找到 ui_lvgl_simulator.exe")
                            self._emit_ui()
                            return
                        from infrastructure.processes import consoleless_process_options

                        self._simulator_process = subprocess.Popen(
                            [str(exe)], cwd=str(exe.parent), **consoleless_process_options(),
                        )
                        self._run_controller.complete(request, running=True)
                        self._preview_session.state = "live"
                        version = f"LVGL {request.lvgl_release} · 验证稿 r{request.revision}"
                        if project.demo_data:
                            version += " · 模拟数据每 3 秒切换"
                        self._set_status(f"模拟器已启动 · {version}")
                        self._log(f"已启动模拟器 · {version} · {exe}")
                        self._watch_simulator_process(self._simulator_process)
                        if self._canvas_host is not None:
                            self._canvas_host.post_json({"type": "host_control", "name": "show_simulator",
                                                         "pid": self._simulator_process.pid})
                        self._emit_ui()
            except OperationCancelled:
                # Stop/retry normally invalidates the token first. A tool can
                # also abort independently, in which case it still owns the UI.
                with self._command_lock:
                    if self._run_controller.is_current(request):
                        self.stop_lvgl_validation()
            except Exception as exc:  # noqa: BLE001
                failed(exc)

        try:
            threading.Thread(target=worker, daemon=True, name="lvgl-simulator").start()
        except RuntimeError as exc:
            failed(exc)
            raise

    def _reset_lvgl_validation(self) -> None:
        """Invalidate late callbacks under the command lock, without publishing an interim UI."""
        proc = self._simulator_process
        self._simulator_process = None
        self._run_controller.cancel()
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        self._validation_armed = False
        self._native_sdk_missing = False
        self._preview_session.reset("stopped")

    def stop_lvgl_validation(self) -> None:
        with self._command_lock:
            self._reset_lvgl_validation()
            self._set_status("已停止 LVGL 模拟器")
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
            self._run_controller.cancel()
        self._preview_session.reset("stopped")
        if code in (0, None):
            self._set_status("LVGL 模拟器窗口已关闭")
        else:
            self._set_status(f"LVGL 模拟器已退出 ({code})")
        self._log(self._status_text())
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

    def _run_widget_is_on(self, widget: dict) -> bool:
        if "checked" in widget:
            return bool(widget.get("checked"))
        try:
            return float(widget.get("value") or 0) >= 1
        except (TypeError, ValueError):
            return False

    def _apply_run_key(self, keyboard_id: str, key: str) -> None:
        spec = self._interaction_view()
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
        spec = self._interaction_view()
        widget = next(item for item in self._runtime_page_widgets(spec) if item.get("id") == widget_id)
        widget["value"] = value
        self._remember_runtime_page_state(spec)
        self.render_preview()

    def _apply_run_value_at(self, event: Any, *, commit: bool) -> None:
        state = self._drag_state
        if not state or state.get("mode") != "run_value":
            return
        spec = self._interaction_view()
        self._apply_runtime_data_to_project(spec)
        widgets = self._runtime_page_widgets(spec)
        widget, target_scope = self._runtime_target_widget(spec, str(state["id"]))
        if widget is None:
            return
        if target_scope:
            widget["_runtime_target"] = target_scope
        scale, ox, oy = self._canvas_transform
        ax, ay = widget_abs_xy(widget, widgets, spec["screen"])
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
            (item for item in self._localized_view(self._document.spec).get("components") or []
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
            self._set_status(str(exc))
            return
        self._bump_runtime_state_revision()
        request_id = str(result.get("request_id") or "")
        self._set_status((f"等待设备确认：{point_id}" if request_id else f"已合并待发送值：{point_id}"))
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
            self._set_status(message)
        elif expired_commands:
            self._set_status("runtime command timeout: " + str(len(expired_commands)))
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
            if delay is None or self._closing:
                return

            def expire() -> None:
                with self._command_lock:
                    # cancel() cannot stop a callback already waiting on the
                    # command lock during shutdown or a project replacement.
                    if self._closing or self._runtime_timeout_timer is not timer:
                        return
                    expired = self._runtime_data.tick()
                    expired_commands = self._runtime_commands.tick()
                    if expired or expired_commands:
                        self._bump_runtime_state_revision()
                        if expired_commands and not expired:
                            self._set_status("runtime command timeout: " + str(len(expired_commands)))
                        elif expired:
                            self._set_status("设备写入确认超时：" + "、".join(expired))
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
        if layer in {"session", "all"}:
            self._presentation_session = self._run_epoch
        self._bump_runtime_state_revision()
        self._set_status(f"已重置运行态：{layer}")
        self.render_preview()
        return {"ok": True, "layer": layer}

    def _bump_runtime_state_revision(self) -> None:
        """Invalidate asynchronous PreviewProgram work for the old run frame."""
        self._runtime_state_revision = int(self._runtime_state_revision) + 1

    def _clear_runtime_page_state(self) -> None:
        """Opening another document or switching kernels starts a fresh interaction session."""
        self._runtime_page_state.clear()
        self._runtime_component_state.clear()
        self._runtime_history.clear()
        self._run_focus_id = None
        self._run_input_sequence = 0
        self._run_epoch += 1
        self._presentation_session = self._run_epoch
        self.preview_state_mode = "default"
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
        if project_target(before).release != project_target(after).release:
            self._runtime_data.reset_overrides()
            self._clear_runtime_page_state()
            return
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

    def _interaction_view(self) -> dict:
        return self._runtime_project_view(self._localized_view(self._document.spec), mutable_page=str(self.current_page or ""))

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
            (page for page in self._localized_view(self._document.spec).get("pages") or []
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
        project = self._interaction_view()
        self._apply_runtime_data_to_project(project)
        widgets = self._runtime_page_widgets(project)
        widget, target_scope = self._runtime_target_widget(project, str(widget_id))
        if widget is not None and target_scope:
            widget["_runtime_target"] = target_scope
        source_scope = target_scope
        if widget is None:
            self._set_status(f"运行态未找到控件: {widget_id}")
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
            elif value is not None and wtype in {"slider", "bar", "arc", "spinbox", "dropdown", "roller", "tabview", "tileview"}:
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
                self._set_status(f"已发送命令：{command_id}")
            else:
                self._set_status(f"命令发送失败：{command_result.get('error') or command_id}")
        if action == "navigate":
            target = str(event.get("page") or "").strip()
            page_names = [str(page.get("name")) for page in project.get("pages") or []]
            if target and target in page_names:
                if changed:
                    self._remember_runtime_page_state(project)
                self._runtime_history.append(self.current_page)
                self.current_page = target
                self._run_epoch += 1
                self._route_motion = ({"type": event["transition"], "duration_ms": event.get("duration_ms", 250),
                                       "epoch": self._run_epoch} if event.get("transition") else None)
                self._bump_runtime_state_revision()
                self.selected_widget = None
                self.selected_ids = []
                self._set_status(f"已跳转到页面 {target}")
                if render:
                    self.render_preview()
            else:
                self._set_status(f"跳转失败，页面不存在 {target or '(空)'}")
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
                self._set_status(f"已返回页面 {target}")
            if render:
                self.render_preview()
            return
        if action in {"toggle", "show", "hide", "set"}:
            target_id = str(event.get("target") or "").strip()
            target_widget, target_widget_scope = self._runtime_target_widget(project, target_id)
            if target_widget is not None and target_widget_scope:
                target_widget["_runtime_target"] = target_widget_scope
            if target_widget is None:
                self._set_status(f"事件目标不存在: {target_id or '(空)'}")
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
                        self._set_status("设置数值失败：值不是有效整数")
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
                        self._set_status("设置透明度失败：值必须在 0–255 之间")
                    elif style.get("opa") != value_opa:
                        style["opa"] = value_opa
                        target_widget["style"] = style
                        changed = True
                else:
                    self._set_status(f"设置属性失败：不支持字段 {prop or '(空)'}")
        elif action == "callback":
            name = str(event.get("name") or "").strip()
            self._set_status(f"已触发用户回调 {name or '(未命名)'}；预览不会执行外部 C 代码")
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
        spec = self._interaction_view()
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
