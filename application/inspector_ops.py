"""Read and apply Inspector properties on the editor's current selection."""
from __future__ import annotations

import copy
import json
import time
from typing import Any

from application.dsl_patch import diff_docs
from application.editor_capabilities import widget_capability
from application.editor_core import PAGE_PARENT_LABEL, WIDGET_TYPE_LABELS
from application.project_changes import apply_change, plan_prevalidated_change
from domain.data_binding_graph import apply_transform, iter_binding_routes
from domain.data_contract import migrate_project_to_v2, parse_binding
from domain.focus import is_focusable
from domain.layout_engine import resolve_page_layout
from domain.project import (
    CONTAINER_TYPES,
    STYLE_PROPERTIES, STYLE_STATES,
    _target_major,
    descendant_ids,
    validate_editable_widget_values,
    validate_spec,
    widget_parent_id,
    widgets_by_id,
)


_LAYOUT_MISSING = object()


class InspectorOps:
    @staticmethod
    def _build_ui_widget_row(widget: dict[str, Any]) -> dict[str, Any]:
        return {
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
        }

    def _active_collection_path(self, spec: dict[str, Any]) -> list[str | int] | None:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component_index, component in enumerate(spec.get("components") or []):
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    return ["components", component_index, "widgets"]
            return None
        for page_index, page in enumerate(spec.get("pages") or []):
            if isinstance(page, dict) and page.get("name") == self.current_page:
                return ["pages", page_index, "widgets"]
        return None

    def _commit_widget_cow_ops(
        self,
        operations: list[dict[str, Any]],
        *,
        affected_ids: list[str],
        affected_indices: list[int],
        record_history: bool,
        status_text: str | None = None,
        structural: bool = False,
        data_changed: bool = False,
    ) -> dict[str, Any]:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        page_label = (
            f"component:{scope.get('name')}"
            if scope and scope.get("kind") == "component"
            else str(self.current_page)
        )
        change_set = {
            "kinds": ["structure"] if structural else ["hot"],
            "pages": [page_label],
            "widget_ids": sorted(set(affected_ids)),
            "hot": not structural,
            "structural": bool(structural),
            "data_changed": bool(data_changed or structural),
        }
        before = self._document.spec
        old_active_widgets = self._active_widgets(before)
        old_rows_cache = getattr(self, "_ui_widget_rows", None)
        old_contract_cache = getattr(self, "_ui_contract_cache", None)
        proposal = plan_prevalidated_change(self._document, operations)
        if record_history:
            self._push_history()
        self._last_transaction = apply_change(self._document, proposal, change_set=change_set)
        self._last_change_set = change_set
        if structural:
            self._active_widget_cache_key = None
            self._definition_location_cache = None
        else:
            self._advance_widget_index(before, affected_indices)
        new_spec = self._document.spec
        if not structural and not data_changed and old_contract_cache is not None and old_contract_cache[0] is before:
            self._ui_contract_cache = (new_spec, old_contract_cache[1])
        if (
            not structural
            and old_rows_cache is not None
            and old_rows_cache[0] is old_active_widgets
            and affected_indices
        ):
            new_active_widgets = self._active_widgets(new_spec)
            if len(new_active_widgets) == len(old_rows_cache[1]):
                updated_rows = list(old_rows_cache[1])
                for idx in set(affected_indices):
                    if 0 <= idx < len(new_active_widgets):
                        updated_rows[idx] = self._build_ui_widget_row(new_active_widgets[idx])
                self._ui_widget_rows = (new_active_widgets, updated_rows)
        editor_view = getattr(self, "editor", None)
        if hasattr(editor_view, "invalidate"):
            editor_view.invalidate()
        self._invalidate_runtime_page_state(before, new_spec)
        self._dirty = True
        self._schedule_recovery_draft()
        if status_text is not None:
            self._set_status(status_text)
        self.render_preview(new_spec)
        return {"ok": True}

    def _apply_hot_widget_patch_cow(
        self,
        patch: dict[str, Any],
        targets: list[str],
        *,
        record_history: bool,
    ) -> dict[str, Any] | None:
        """Apply scalar/style/geometry edits directly as JSON Pointer COW ops.

        Returns ``None`` for structural/data patches (ID rename, reparenting,
        events, bindings, layout containers, selector styles) so those retain
        full-project validation.
        """
        allowed = {
            "x", "y", "width", "height", "text", "image_align",
            "min_value", "max_value", "value", "checked", "visible", "locked",
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all",
            "font_size", "font_family", "font_id", "indicator_color", "knob_color", "style",
            "animation", "samples", "focusable", "focus_order",
        }
        if not patch or any(key not in allowed for key in patch):
            return None
        if "style" in patch and not isinstance(patch.get("style"), dict):
            return None
        spec = self._document.spec
        widgets = self._active_widgets(spec)
        by_id = self._active_widget_by_id
        if not by_id:
            return {"ok": True, "skipped": True}

        collection_path = self._active_collection_path(spec)
        if collection_path is None:
            return None

        operations: list[dict[str, Any]] = []
        affected_ids: list[str] = []
        affected_indices: list[int] = []
        design_tokens = spec.get("design_tokens", {})
        major = _target_major(spec)
        for target_id in targets:
            widget = by_id.get(str(target_id))
            if widget is None:
                continue
            index = self._active_widget_indices[str(target_id)]
            parent_id = str(widget_parent_id(widget) or "")
            parent = by_id.get(parent_id)
            parent_layout = parent.get("layout") if parent and isinstance(parent.get("layout"), dict) else {}
            local_patch = dict(patch)
            if str(parent_layout.get("type") or "") in {"flex", "grid"}:
                local_patch.pop("x", None)
                local_patch.pop("y", None)
            candidate = copy.deepcopy(widget)
            self._apply_patch_to_widget(candidate, widgets, local_patch, multi=len(targets) > 1)
            validate_editable_widget_values(candidate, design_tokens=design_tokens, lvgl_major=major)
            changes = diff_docs(widget, candidate)
            if changes:
                affected_ids.append(str(target_id))
                affected_indices.append(index)
                prefix = "/" + "/".join(str(part) for part in [*collection_path, index])
                for change in changes:
                    change["path"] = prefix + change["path"]
                operations.extend(changes)
        if not operations:
            return {"ok": True, "skipped": True}
        status_msg = f"已应用 {len(affected_ids)} 个控件属性" if len(affected_ids) > 1 else f"已应用 {affected_ids[0]} 属性"
        return self._commit_widget_cow_ops(
            operations,
            affected_ids=affected_ids,
            affected_indices=affected_indices,
            record_history=record_history,
            status_text=status_msg,
        )

    def apply_widget_patch(
        self,
        patch: dict[str, Any],
        *,
        interaction_id: str = "",
        expected_open_revision: int | None = None,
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
        if expected_open_revision is not None and expected_open_revision != self._document_open_revision:
            return {"ok": False, "error": "属性提交已过期：工程已切换", "property_stale": True, "property_sequence": sequence}
        if expected_page and str(self.current_page or "") != str(expected_page):
            return {"ok": False, "error": "属性提交已过期：当前页面已切换", "property_stale": True, "property_sequence": sequence}
        active_scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        current_scope = str((active_scope or {}).get("name") or "")
        if expected_scope is not None and current_scope != str(expected_scope):
            return {"ok": False, "error": "属性提交已过期：编辑作用域已切换", "property_stale": True, "property_sequence": sequence}
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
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
        record_history = (not interaction_id or interaction_id != previous_interaction or now - previous_stamp > 1.0
                          or getattr(self, "_property_interaction_revision", None) != self._document.revision)
        fast_result = self._apply_hot_widget_patch_cow(patch, targets, record_history=record_history)
        if fast_result is not None:
            if not fast_result.get("skipped"):
                self._property_interaction_id = interaction_id
                self._property_interaction_stamp = now
                self._property_interaction_revision = self._document.revision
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
        renamed = None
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
                self._rewrite_widget_ids(spec, widgets, old, new)
                widget = next(item for item in widgets if item.get("id") == new)
                renamed = old, new
                by_id = widgets_by_id(widgets)
            self._apply_patch_to_widget(widget, widgets, local_patch, multi=len(targets) > 1)
        validate_spec(spec)
        self._write_project_page_widgets(spec, widgets)
        if spec == self._document.spec:
            return {"ok": True, "skipped": True, "property_sequence": sequence}
        if record_history:
            self._push_history()
        if renamed:
            old, new = renamed
            self.selected_widget = new
            self.selected_ids = [new if item == old else item for item in self.selected_ids]
            if self.selected_image_widget == old:
                self.selected_image_widget = new
        self._property_interaction_id = interaction_id
        self._property_interaction_stamp = now
        self._write_spec_to_editor(spec)
        self._property_interaction_revision = self._document.revision
        if len(targets) > 1:
            self._set_status(f"已应用 {len(targets)} 个控件属性")
        else:
            self._set_status(f"已应用 {self.selected_widget} 属性")
        self.render_preview(spec)
        return {"ok": True, "property_sequence": sequence}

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
        if "selector_style" in patch:
            edit = patch["selector_style"]
            part, state, key = edit["part"], edit["state"], edit["property"]
            if state not in STYLE_STATES or key not in STYLE_PROPERTIES or part not in widget_capability(widget["type"])["style_parts"]:
                raise ValueError("所选控件不支持该状态、部件或样式")
            rules = widget.get("styles", [])
            matches = [r for r in rules if r.get("part", "main") == part and r.get("state", "default") == state]
            value = edit["value"]
            if value is None:
                for rule in matches:
                    rule.get("props", {}).pop(key, None)
                    if not rule.get("props") and set(rule) <= {"part", "state", "props"}:
                        rules.remove(rule)
                if not rules:
                    widget.pop("styles", None)
            elif matches:
                matches[-1].setdefault("props", {})[key] = value
            elif (part, state) != ("main", "default"):
                widget.setdefault("styles", []).append({"part": part, "state": state, "props": {key: value}})
            if (part, state) == ("main", "default") and (not matches or value is None):
                patch = {**patch, "style": {key: value}}
        if "animation" in patch:
            if patch["animation"]:
                widget["animation"] = dict(patch["animation"])
            else:
                widget.pop("animation", None)
        for key in (
            "x", "y", "width", "height", "text", "samples", "asset", "component", "image_align",
            "min_value", "max_value", "value", "scrollable", "target", "checked", "visible", "locked",
            "focusable", "focus_order", "external_control",
        ):
            if key in patch:
                value = patch[key]
                if value in ("", None) and key in {"text", "asset", "component", "scrollable", "target", "image_align", "focusable", "focus_order"}:
                    widget.pop(key, None)
                elif key == "focus_order":
                    order_num = int(value)
                    if order_num < 0:
                        raise ValueError("焦点序号必须是非负整数")
                    widget[key] = order_num
                elif key == "focusable":
                    widget[key] = bool(value)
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
            "font_size", "font_family", "font_id", "indicator_color", "knob_color",
        )
        for key in style_keys:
            if key in patch:
                if key == "font_id" and not str(patch[key] or "").strip():
                    style.pop("font_id", None)
                else:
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
        widgets = self._active_widgets(spec)
        active = widgets is getattr(self, "_active_widget_cache", None)
        if active and not self._active_container_ids:
            return options
        candidates = (self._active_widget_by_id[wid] for wid in self._active_container_ids) if active else widgets
        blocked = {selected}
        if selected and (not active or selected in self._active_parent_ids):
            blocked = descendant_ids(selected, widgets)
        for widget in candidates:
            if widget.get("type") not in CONTAINER_TYPES:
                continue
            wid = str(widget.get("id") or "")
            if not wid or wid in blocked:
                continue
            options.append({"id": wid, "label": f"{wid} · {WIDGET_TYPE_LABELS.get(str(widget.get('type')), widget.get('type'))}"})
        return options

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
                self._set_status(message)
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
            self._set_status(str(exc))
            return {"ok": False, "error": str(exc)}
        return {"ok": True}

    def _property_sources_for(self, widget: dict[str, Any]) -> dict[str, str]:
        """标注属性值来源：默认 / DSL / style / 组件覆盖。"""
        style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
        props = widget.get("props") if isinstance(widget.get("props"), dict) else {}
        sources: dict[str, str] = {}
        style_keys = {
            "bg_color", "text_color", "border_color", "border_width", "radius", "opa",
            "pad_all", "font_size", "font_family", "font_id", "indicator_color", "knob_color",
        }
        dsl_keys = {
            "x", "y", "width", "height", "text", "value", "min_value", "max_value",
            "checked", "visible", "locked", "focusable", "focus_order", "asset", "parent", "target", "image_align", "samples",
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
            "border_width", "radius", "opa", "font_size", "font_family", "font_id", "parent",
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

    def _command_apply_focus_ring(self):
        from domain.lvgl_themes import active_theme_id, apply_focus_ring, get_theme_preset
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读"}
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        theme = get_theme_preset(active_theme_id(spec, self.current_page) or "lvgl9_light")
        for w in widgets:
            if is_focusable(w):
                apply_focus_ring(w, theme.accent if theme else "#2196F3")
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return self._command_get_focus_group()

    def _focus_group_items(self, spec: dict[str, Any]) -> list[dict[str, Any]]:
        widgets = self._active_widgets(spec)
        geometry = resolve_page_layout(spec, {"widgets": widgets}, copy_data=False).widgets
        source = {w["id"]: w for w in widgets}
        focusable_rows: list[tuple[bool, int, int, dict[str, Any]]] = []
        non_focusable_rows: list[tuple[int, dict[str, Any]]] = []
        # The snapshot is in LVGL creation order (parents, then their children).
        for idx, (wid, rect) in enumerate(geometry.items()):
            widget = source[wid]
            wtype = str(widget.get("type") or "")
            explicit = widget.get("focusable")
            focusable = is_focusable(widget)
            raw_order = widget.get("focus_order")
            order_val = int(raw_order) if isinstance(raw_order, int) and not isinstance(raw_order, bool) else None
            label = str(widget.get("text") or "").splitlines()[0][:24] if widget.get("text") else ""
            item = {
                "id": wid,
                "type": wtype,
                "label": label,
                "focusable": focusable,
                "explicit_focusable": explicit if isinstance(explicit, bool) else None,
                "focus_order": order_val,
                "x": rect.x,
                "y": rect.y,
            }
            if focusable:
                focusable_rows.append((order_val is None, order_val if order_val is not None else 0, idx, item))
            else:
                non_focusable_rows.append((idx, item))
        focusable_rows.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        result: list[dict[str, Any]] = []
        for rank, (_none, _ord, _idx, item) in enumerate(focusable_rows, start=1):
            item["group_index"] = rank
            result.append(item)
        for _idx, item in non_focusable_rows:
            item["group_index"] = None
            result.append(item)
        return result

    def _command_get_focus_group(self) -> dict[str, Any]:
        spec = self.read_spec()
        items = self._focus_group_items(spec)
        return {
            "ok": True,
            "revision": self._document.revision,
            "asset_context_token": self._resources.token,
            "page": self.current_page,
            "edit_scope": copy.deepcopy(self._edit_scope) if self._edit_scope else None,
            "items": items,
            "focusable_count": sum(1 for item in items if item["focusable"]),
        }

    def _command_set_widget_focusable(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        wid = str(payload.get("id") or "").strip()
        if not wid:
            return {"ok": False, "error": "缺少控件 ID"}
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        target = next((w for w in widgets if str(w.get("id") or "") == wid), None)
        if target is None:
            return {"ok": False, "error": f"未找到控件: {wid}"}
        raw_focusable = payload.get("focusable")
        if raw_focusable is None:
            target.pop("focusable", None)
        else:
            enabled = bool(raw_focusable)
            target["focusable"] = enabled
            if not enabled:
                target.pop("focus_order", None)
            elif "focus_order" not in target:
                existing_orders = [
                    int(w["focus_order"]) for w in widgets
                    if isinstance(w.get("focus_order"), int) and not isinstance(w.get("focus_order"), bool)
                ]
                if existing_orders:
                    target["focus_order"] = max(existing_orders) + 1
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        state_text = "已加入焦点组" if is_focusable(target) else "已移出焦点组"
        self._set_status(f"{wid} {state_text}（Encoder / Keypad lv_group）")
        return self._command_get_focus_group()

    def _command_set_focus_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            return {"ok": False, "error": "运行模式为只读，请切换到设计模式"}
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = {str(w.get("id") or ""): w for w in widgets if w.get("id")}
        start_rank = 1
        if payload.get("fill_missing"):
            items = [item for item in self._focus_group_items(spec) if item["focusable"]]
            ordered_ids = [item["id"] for item in items if item["focus_order"] is None]
            if not ordered_ids:
                return self._command_get_focus_group()
            start_rank = 1 + max((item["focus_order"] for item in items if item["focus_order"] is not None), default=0)
            action_label = "已按当前焦点顺序补齐缺失序号"
        elif payload.get("auto_layout"):
            focusable_items = [item for item in self._focus_group_items(spec) if item["focusable"]]
            # Group controls on nearly the same horizontal band (12px tolerance) then left-to-right.
            focusable_items.sort(key=lambda item: (item["y"] // 12, item["x"], item["id"]))
            ordered_ids = [item["id"] for item in focusable_items]
            action_label = "已按从上到下、从左到右自动重排焦点顺序"
        else:
            raw_order = payload.get("order")
            if not isinstance(raw_order, list) or not raw_order:
                return {"ok": False, "error": "请提供有效的焦点顺序列表"}
            ordered_ids = []
            seen: set[str] = set()
            for entry in raw_order:
                wid = str(entry or "").strip()
                if wid not in by_id:
                    return {"ok": False, "error": f"控件不存在: {wid}"}
                if wid not in seen:
                    seen.add(wid)
                    ordered_ids.append(wid)
            action_label = "已更新旋钮/按键焦点顺序"
        for rank, wid in enumerate(ordered_ids, start=start_rank):
            widget = by_id[wid]
            if widget.get("focusable") is False:
                widget["focusable"] = True
            widget["focus_order"] = rank
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"{action_label}（共 {len(ordered_ids)} 项）")
        return self._command_get_focus_group()
