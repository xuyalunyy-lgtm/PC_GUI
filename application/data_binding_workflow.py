"""Pure preflight/apply helpers for atomic data-binding edits."""
from __future__ import annotations

import copy
from typing import Any

from domain.data_contract import (
    BINDING_MODES,
    DATA_ACCESS,
    DATA_TYPES,
    OWNERSHIP,
    bindable_properties,
    binding_property_type,
    collect_data_contract_issues,
    contract_projection,
    parse_binding,
    widget_can_write_binding,
)
from domain.data_binding_graph import component_ports, normalize_transform
from domain.project import widget_parent_id
from domain.simulator_data import series_problem, supports_series


def _scope(project: dict[str, Any], page: str, scope: str) -> tuple[str, int, dict[str, Any]] | None:
    collection = "components" if scope else "pages"
    name = scope.removeprefix("component:") if scope else page
    for index, item in enumerate(project.get(collection) or []):
        if isinstance(item, dict) and str(item.get("name") or "") == name:
            return collection, index, item
    return None


def _summary_candidate(project: dict[str, Any], location: tuple[str, int, dict] | None,
                       target_ids: list[str]) -> dict[str, Any]:
    """Copy only the binding targets and contract; this candidate never escapes."""
    candidate = dict(project)
    if isinstance(project.get("data_contract"), dict):
        candidate["data_contract"] = copy.deepcopy(project["data_contract"])
    if location is not None and target_ids:
        collection, index, item = location
        targets = set(target_ids)
        rows = list(project[collection])
        rows[index] = {**item, "widgets": [
            dict(widget) if isinstance(widget, dict) and str(widget.get("id") or "") in targets else widget
            for widget in item.get("widgets") or []
        ]}
        candidate[collection] = rows
    return candidate


def _issue_dict(issue: Any) -> dict[str, Any]:
    return {
        "level": issue.level,
        "code": issue.code,
        "message": issue.message,
        "scope": issue.scope,
        "widget_id": issue.widget_id,
        "property": issue.property,
        "dsl_path": issue.dsl_path,
    }


def _component_port(project: dict[str, Any], widget: dict[str, Any], port_id: str) -> dict[str, Any] | None:
    if str(widget.get("type") or "") != "component":
        return None
    name = str(widget.get("component") or "")
    component = next((item for item in project.get("components") or [] if isinstance(item, dict) and str(item.get("name") or "") == name), None)
    return component_ports(component).get(str(port_id)) if isinstance(component, dict) else None


def _simulate(candidate: dict, scope: dict, plan: dict, errors: list, include_candidate: bool) -> dict:
    """Edit preview metadata without creating points or changing the firmware API."""
    prop, series = plan["property"], plan["simulator_data"]
    widgets = {w["id"]: w for w in scope.get("widgets", []) if isinstance(w, dict) and "id" in w}
    occupied = {widget_parent_id(w) for w in widgets.values()}
    targets, warnings = [], []
    for wid in plan["target_ids"]:
        widget = widgets.get(wid)
        problem = ""
        if not widget:
            problem = "目标已不存在"
        elif not supports_series(widget, prop):
            problem = "此控件属性不支持模拟数据"
        elif series is not None:
            problem = series_problem(widget, prop, series)
            if prop == "display" and widget["type"] == "list" and wid in occupied:
                problem = "列表已有子控件，请在空列表上模拟内容"
        if problem:
            targets.append({"widget_id": wid, "status": "incompatible", "reason": problem})
            errors.append({"code": "binding.simulator_data", "widget_id": wid, "message": f"{wid} · {problem}"})
            continue

        settings = dict(widget.get("simulator_data") or {})
        old = settings.get(prop)
        if series is None:
            settings.pop(prop, None)
            status = "removed" if old else "noop"
        else:
            if widget["type"] in {"roller", "dropdown"} and prop in {"text", "options"}:
                other = "options" if prop == "text" else "text"
                if settings.pop(other, None):
                    warnings.append({"message": f"{wid} 的文字和选项共用显示内容，将替换原轮播。"})
            if prop in (widget.get("binding") or {}):
                warnings.append({"message": f"{wid} 已绑定设备数据。模拟值仅在原生验证中使用，保留原绑定。"})
            if prop == "value" and any(
                not widget.get("min_value", 0) <= n <= widget.get("max_value", 100) for n in series["values"]
            ):
                warnings.append({"message": f"{wid} 的部分模拟值超出控件范围，显示时会限制到边界值。"})
            status = "noop" if old == series else "updated" if old else "added"
            settings[prop] = copy.deepcopy(series)
        if settings:
            widget["simulator_data"] = settings
        else:
            widget.pop("simulator_data", None)
        targets.append({"widget_id": wid, "type": widget["type"], "status": status})

    first = next((widgets[wid] for wid in plan["target_ids"] if wid in widgets), {})
    key = ("samples" if first.get("type") == "chart" else "text") if prop == "display" else prop
    design = first.get(key, (first.get("style") or {}).get(key))
    return {
        "ok": not errors, "can_apply": not errors, "revision": plan["base_revision"],
        "plan": plan, "targets": targets, "errors": errors, "warnings": warnings,
        "preview": {"design_value": copy.deepcopy(design), "simulator_data": series},
        **({"candidate": candidate} if include_candidate else {}),
    }


def preflight_data_binding(
    project: dict[str, Any],
    *,
    revision: int,
    payload: dict[str, Any],
    include_candidate: bool = True,
) -> dict[str, Any]:
    """Build a normalized binding plan, optionally returning an independent candidate."""
    operation = str(payload.get("operation") or "bind")
    if operation not in {"bind", "unbind", "set_ownership", "expose_port", "simulate"}:
        return {"ok": False, "can_apply": False, "errors": [{"message": "不支持的绑定操作"}]}
    page = str(payload.get("target_page") or "")
    scope = str(payload.get("target_scope") or "")
    target_ids = [str(item) for item in payload.get("target_ids") or [] if str(item)]
    excluded = {str(item) for item in payload.get("excluded_ids") or []}
    target_ids = [item for item in target_ids if item not in excluded]
    property_name = str(payload.get("property") or "")
    point_id = str(payload.get("point") or "")
    mode = str(payload.get("mode") or "read")
    ownership = str(payload.get("ownership") or "")
    transform = copy.deepcopy(payload.get("transform", "identity"))
    new_point = copy.deepcopy(payload.get("new_point")) if isinstance(payload.get("new_point"), dict) else None
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if operation == "expose_port":
        if not scope.startswith("component:"):
            errors.append({"code": "binding.port_scope", "message": "只有组件定义中的控件可以公开为端口"})
        if len(target_ids) != 1:
            errors.append({"code": "binding.port_target", "message": "一次只能公开一个组件控件属性"})
        if not property_name:
            errors.append({"code": "binding.port_property", "message": "请选择要公开的属性"})
    if not target_ids and operation not in {"set_ownership", "expose_port"}:
        errors.append({"code": "binding.targets", "message": "没有可应用的目标控件"})
    location = _scope(project, page, scope)
    target_scope = location[2] if location is not None else {}
    if operation == "simulate":
        if "simulator_data" not in payload:
            errors.append({"code": "binding.simulator_data", "message": "缺少模拟数据配置"})
        plan = {
            "operation": operation, "base_revision": revision, "target_page": page, "target_scope": scope,
            "target_ids": list(dict.fromkeys(target_ids)), "excluded_ids": sorted(excluded),
            "property": property_name, "simulator_data": copy.deepcopy(payload.get("simulator_data")),
        }
        candidate = copy.deepcopy(project) if include_candidate else _summary_candidate(project, location, target_ids)
        row = candidate[location[0]][location[1]] if location is not None else {}
        return _simulate(candidate, row, plan, errors, include_candidate)
    if operation in {"bind", "unbind"} and not binding_property_type(property_name) and not any(
        _component_port(project, widget, property_name)
        for widget in target_scope.get("widgets") or [] if isinstance(widget, dict)
    ):
        errors.append({"code": "binding.property", "message": f"属性 {property_name or '（空）'} 不支持数据绑定"})
    if operation == "bind" and mode not in BINDING_MODES:
        errors.append({"code": "binding.mode", "message": "同步方向无效"})
    if operation == "bind":
        try:
            normalized_transform = normalize_transform(transform, dsl_path="/data_binding/transform")
            transform = "identity" if not any(normalized_transform.values()) else {
                key: [copy.deepcopy(item) for item in steps]
                for key, steps in normalized_transform.items()
            }
        except ValueError as exc:
            errors.append({"code": "binding.transform", "message": str(exc)})
            transform = "identity"
    if operation == "set_ownership" and ownership not in OWNERSHIP:
        errors.append({"code": "binding.ownership", "message": "数据归属策略无效"})

    # Exposing a port may update every legacy instance, not only the selection.
    candidate = (copy.deepcopy(project) if include_candidate or operation == "expose_port"
                 else _summary_candidate(project, location, target_ids))
    raw_contract = candidate.get("data_contract")
    if raw_contract is None:
        contract = {"version": 1, "points": []}
        candidate["data_contract"] = contract
    elif isinstance(raw_contract, dict):
        contract = raw_contract
    else:
        # Keep preflight non-mutating and return a normal validation error
        # instead of raising AttributeError for malformed legacy documents.
        contract = {"version": 1, "points": []}
        candidate["data_contract"] = contract
        errors.append({"code": "binding.contract", "message": "data_contract must be an object"})
    points = contract.setdefault("points", [])
    if not isinstance(points, list):
        errors.append({"code": "binding.contract", "message": "data_contract.points 必须是数组"})
        points = []
    if new_point:
        point_id = str(new_point.get("id") or point_id)
        normalized_point = {
            "id": point_id,
            "type": str(new_point.get("type") or binding_property_type(property_name) or "string"),
            "access": str(new_point.get("access") or ("read_write" if mode == "two_way" else mode)),
            "update": str(new_point.get("update") or "push"),
            "ownership": str(new_point.get("ownership") or "external"),
            "default": new_point.get("default"),
        }
        if normalized_point["type"] not in DATA_TYPES or normalized_point["access"] not in DATA_ACCESS:
            errors.append({"code": "binding.new_point", "message": "新数据点的类型或访问权限无效"})
        elif any(isinstance(item, dict) and str(item.get("id") or "") == point_id for item in points):
            errors.append({"code": "binding.new_point_exists", "message": f"数据点 {point_id} 已存在"})
        else:
            points.append(normalized_point)

    point = next((item for item in points if isinstance(item, dict) and str(item.get("id") or "") == point_id), None)
    if operation in {"bind", "set_ownership"} and point is None:
        errors.append({"code": "binding.point", "message": f"数据点 {point_id or '（空）'} 不存在"})
    if operation == "set_ownership" and point is not None:
        point["ownership"] = ownership

    scope_row = candidate[location[0]][location[1]] if location is not None else {}
    by_id = {str(widget.get("id") or ""): widget for widget in scope_row.get("widgets") or []
             if isinstance(widget, dict)}
    targets: list[dict[str, Any]] = []
    if operation == "expose_port" and not errors:
        widget = by_id.get(target_ids[0])
        component_name = scope.split(":", 1)[1] if ":" in scope else ""
        component = next(
            (item for item in candidate.get("components") or []
             if isinstance(item, dict) and str(item.get("name") or "") == component_name),
            None,
        )
        raw_binding = (widget.get("binding") or {}).get(property_name) if isinstance(widget, dict) and isinstance(widget.get("binding"), dict) else None
        # Parse both v2 objects and legacy strings.  Exposing a v1 component
        # port is the first data edit, so its old point/mode/transform must be
        # copied into every existing instance wire instead of being lost
        # before the migration transaction runs.
        parsed_binding: dict[str, Any] = {}
        if raw_binding is not None:
            parsed, parsed_issues = parse_binding(
                raw_binding,
                property_name,
                dsl_path=f"/components/{component_name}/{target_ids[0]}/binding/{property_name}",
            )
            if parsed is not None and not any(issue.level == "error" for issue in parsed_issues):
                parsed_binding = {
                    "point": parsed.point_id,
                    "port": parsed.port_id,
                    "mode": parsed.mode,
                    "transform": {
                        key: [copy.deepcopy(item) for item in steps]
                        for key, steps in parsed.transform.items()
                    },
                }
        source_type = binding_property_type(property_name)
        if widget is None or component is None:
            errors.append({"code": "binding.port_target_missing", "message": "组件控件或组件定义已不存在"})
        elif not source_type:
            errors.append({"code": "binding.port_property", "message": f"属性 {property_name} 不能公开为端口"})
        else:
            ports = component_ports(component)
            requested_port = str(payload.get("port_id") or f"{target_ids[0]}_{property_name}").strip()
            if not requested_port:
                errors.append({"code": "binding.port_id", "message": "组件端口 ID 不能为空"})
            elif requested_port in ports:
                errors.append({"code": "binding.port_exists", "message": f"组件端口 {requested_port} 已存在"})
            else:
                expose_mode = str(payload.get("mode") or parsed_binding.get("mode") or "read")
                direction = "inout" if expose_mode == "two_way" else ("out" if expose_mode == "write" else "in")
                component.setdefault("data_ports", []).append({
                    "id": requested_port, "kind": "state", "type": source_type,
                    "direction": direction, "default": copy.deepcopy(widget.get(property_name)),
                })
                widget["binding"] = dict(widget.get("binding") or {})
                widget["binding"][property_name] = {
                    "port": requested_port, "mode": expose_mode,
                    "transform": copy.deepcopy(parsed_binding.get("transform", "identity")),
                }
                # Preserve legacy component behaviour where possible: every
                # existing instance that used the old definition-level point
                # receives an explicit wire.  New instances remain visibly
                # unconnected and can be wired in the Inspector later.
                legacy_point = str(parsed_binding.get("point") or "")
                legacy_mode = str(parsed_binding.get("mode") or expose_mode)
                preserved_instances = 0
                if legacy_point:
                    for page in candidate.get("pages") or []:
                        if not isinstance(page, dict):
                            continue
                        for instance in page.get("widgets") or []:
                            if not isinstance(instance, dict) or str(instance.get("type") or "") != "component":
                                continue
                            if str(instance.get("component") or "") != component_name:
                                continue
                            wires = instance.setdefault("data_bindings", {})
                            if requested_port not in wires:
                                wires[requested_port] = {
                                    "point": legacy_point, "mode": legacy_mode,
                                    "transform": copy.deepcopy(parsed_binding.get("transform", "identity")),
                                }
                                preserved_instances += 1
                targets.append({"widget_id": target_ids[0], "property": property_name, "port_id": requested_port, "status": "applicable"})
                if preserved_instances:
                    warnings.append({"code": "binding.port_instance_wiring", "message": f"已为 {preserved_instances} 个旧实例保留数据点接线"})
                else:
                    warnings.append({"code": "binding.port_instance_wiring", "message": "公开端口后，请在各组件实例上接线到工程数据点"})
        # The rest of the point-binding loop is intentionally skipped: an
        # exposed port edits the component definition, not a device point.
        before_keys = {(i.code, i.scope, i.widget_id, i.property, i.dsl_path) for i in collect_data_contract_issues(project)}
        for issue in collect_data_contract_issues(candidate):
            key = (issue.code, issue.scope, issue.widget_id, issue.property, issue.dsl_path)
            if key not in before_keys:
                (errors if issue.level == "error" else warnings).append(_issue_dict(issue))
        return {
            "ok": not errors, "can_apply": not errors, "revision": int(revision),
            "plan": {"operation": operation, "base_revision": int(revision), "target_page": page,
                      "target_scope": scope, "target_ids": target_ids, "excluded_ids": sorted(excluded),
                      "property": property_name, "point": "", "mode": str(payload.get("mode") or "read"),
                      "ownership": "", "port_id": str(payload.get("port_id") or f"{target_ids[0]}_{property_name}") if target_ids else ""},
            "targets": targets, "affected_locations": [], "errors": errors, "warnings": warnings,
            "preview": {"design_value": copy.deepcopy((by_id.get(target_ids[0]) or {}).get(property_name)) if target_ids else None,
                        "port_id": targets[0].get("port_id") if targets else None},
            **({"candidate": candidate} if include_candidate else {}),
        }
    for widget_id in target_ids:
        widget = by_id.get(widget_id)
        if widget is None:
            targets.append({"widget_id": widget_id, "status": "error", "reason": "目标已不存在"})
            errors.append({"code": "binding.target_missing", "widget_id": widget_id, "message": f"控件 {widget_id} 已不存在"})
            continue
        widget_type = str(widget.get("type") or "")
        component_port = _component_port(candidate, widget, property_name)
        binding_container = "data_bindings" if component_port is not None else "binding"
        old_bindings = widget.get(binding_container) if isinstance(widget.get(binding_container), dict) else {}
        old = copy.deepcopy(old_bindings.get(property_name))
        if operation == "set_ownership":
            targets.append({"widget_id": widget_id, "type": widget_type, "status": "noop", "reason": "归属策略作用于数据点的全部绑定"})
            continue
        can_bind_property = property_name in bindable_properties(widget_type) or component_port is not None
        if not can_bind_property:
            targets.append({"widget_id": widget_id, "type": widget_type, "status": "incompatible", "reason": "控件不支持该属性"})
            errors.append({"code": "binding.widget_property", "widget_id": widget_id, "message": f"{widget_id} 不支持绑定 {property_name}"})
            continue
        can_write = widget_can_write_binding(widget_type, property_name)
        if component_port is not None:
            direction = str(component_port.get("direction") or "inout")
            can_write = direction in {"out", "inout"}
        if operation == "bind" and mode in {"write", "two_way"} and not can_write:
            targets.append({"widget_id": widget_id, "type": widget_type, "status": "incompatible", "reason": "控件不支持写回"})
            errors.append({"code": "binding.write_capability", "widget_id": widget_id, "message": f"{widget_id} 不能从 {property_name} 写回设备"})
            continue
        bindings = copy.deepcopy(old_bindings)
        if operation == "unbind":
            if property_name not in bindings:
                status = "noop"
            else:
                bindings.pop(property_name, None)
                status = "applicable"
        elif operation == "bind":
            replacement = {"point": point_id, "mode": mode, "transform": copy.deepcopy(transform)}
            status = "noop" if old == replacement else ("overwrite" if old is not None else "applicable")
            bindings[property_name] = replacement
        else:
            status = "noop"
        if operation in {"bind", "unbind"}:
            if bindings:
                widget[binding_container] = bindings
            else:
                widget.pop(binding_container, None)
        targets.append({"widget_id": widget_id, "type": widget_type, "status": status, "previous": old})

    before_keys = {(i.code, i.scope, i.widget_id, i.property, i.dsl_path) for i in collect_data_contract_issues(project)}
    for issue in collect_data_contract_issues(candidate):
        key = (issue.code, issue.scope, issue.widget_id, issue.property, issue.dsl_path)
        if key not in before_keys:
            (errors if issue.level == "error" else warnings).append(_issue_dict(issue))
    affected = [row for row in contract_projection(candidate).get("bindings", []) if row.get("point") == point_id]
    plan = {
        "operation": operation, "base_revision": int(revision), "target_page": page,
        "target_scope": scope, "target_ids": target_ids, "excluded_ids": sorted(excluded),
        "property": property_name, "point": point_id, "mode": mode,
        "ownership": ownership, "new_point": new_point, "transform": copy.deepcopy(transform),
    }
    preview = {
        "design_value": copy.deepcopy(next((by_id[item].get(property_name) for item in target_ids if item in by_id), None)),
        "device_value": point.get("default") if isinstance(point, dict) else None,
        "user_value": "用户输入" if binding_property_type(property_name) == "string" else None,
        "priority": (point or {}).get("ownership", "external") if isinstance(point, dict) else "external",
    }
    return {
        "ok": not errors, "can_apply": not errors, "revision": int(revision),
        "plan": plan, "targets": targets, "affected_locations": affected,
        "errors": errors, "warnings": warnings, "preview": preview,
        **({"candidate": candidate} if include_candidate else {}),
    }
