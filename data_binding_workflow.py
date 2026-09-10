"""Pure preflight/apply helpers for atomic data-binding edits."""
from __future__ import annotations

import copy
from typing import Any

from data_contract import (
    BINDING_MODES,
    DATA_ACCESS,
    DATA_TYPES,
    OWNERSHIP,
    bindable_properties,
    binding_property_type,
    collect_data_contract_issues,
    contract_projection,
    widget_can_write_binding,
)


def _widgets_for_scope(project: dict[str, Any], page: str, scope: str) -> list[dict[str, Any]]:
    if scope:
        name = scope.split(":", 1)[1] if scope.startswith("component:") else scope
        for component in project.get("components") or []:
            if isinstance(component, dict) and str(component.get("name") or "") == name:
                return [item for item in component.get("widgets") or [] if isinstance(item, dict)]
        return []
    for item in project.get("pages") or []:
        if isinstance(item, dict) and str(item.get("name") or "") == page:
            return [widget for widget in item.get("widgets") or [] if isinstance(widget, dict)]
    return []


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


def preflight_data_binding(
    project: dict[str, Any],
    *,
    revision: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Build a normalized binding plan without mutating ``project``."""
    operation = str(payload.get("operation") or "bind")
    if operation not in {"bind", "unbind", "set_ownership"}:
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
    new_point = copy.deepcopy(payload.get("new_point")) if isinstance(payload.get("new_point"), dict) else None
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not target_ids and operation != "set_ownership":
        errors.append({"code": "binding.targets", "message": "没有可应用的目标控件"})
    if operation in {"bind", "unbind"} and not binding_property_type(property_name):
        errors.append({"code": "binding.property", "message": f"属性 {property_name or '（空）'} 不支持数据绑定"})
    if operation == "bind" and mode not in BINDING_MODES:
        errors.append({"code": "binding.mode", "message": "同步方向无效"})
    if operation == "set_ownership" and ownership not in OWNERSHIP:
        errors.append({"code": "binding.ownership", "message": "数据归属策略无效"})

    candidate = copy.deepcopy(project)
    points = candidate.setdefault("data_contract", {"version": 1, "points": []}).setdefault("points", [])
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

    widgets = _widgets_for_scope(candidate, page, scope)
    by_id = {str(widget.get("id") or ""): widget for widget in widgets}
    targets: list[dict[str, Any]] = []
    for widget_id in target_ids:
        widget = by_id.get(widget_id)
        if widget is None:
            targets.append({"widget_id": widget_id, "status": "error", "reason": "目标已不存在"})
            errors.append({"code": "binding.target_missing", "widget_id": widget_id, "message": f"控件 {widget_id} 已不存在"})
            continue
        widget_type = str(widget.get("type") or "")
        old_bindings = widget.get("binding") if isinstance(widget.get("binding"), dict) else {}
        old = copy.deepcopy(old_bindings.get(property_name))
        if operation == "set_ownership":
            targets.append({"widget_id": widget_id, "type": widget_type, "status": "noop", "reason": "归属策略作用于数据点的全部绑定"})
            continue
        if property_name not in bindable_properties(widget_type):
            targets.append({"widget_id": widget_id, "type": widget_type, "status": "incompatible", "reason": "控件不支持该属性"})
            errors.append({"code": "binding.widget_property", "widget_id": widget_id, "message": f"{widget_id} 不支持绑定 {property_name}"})
            continue
        if operation == "bind" and mode in {"write", "two_way"} and not widget_can_write_binding(widget_type, property_name):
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
            replacement = {"point": point_id, "mode": mode, "transform": "identity"}
            status = "noop" if old == replacement else ("overwrite" if old is not None else "applicable")
            bindings[property_name] = replacement
        else:
            status = "noop"
        if operation in {"bind", "unbind"}:
            if bindings:
                widget["binding"] = bindings
            else:
                widget.pop("binding", None)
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
        "ownership": ownership, "new_point": new_point,
    }
    preview = {
        "design_value": next((by_id.get(item, {}).get(property_name) for item in target_ids if by_id.get(item)), None),
        "device_value": point.get("default") if isinstance(point, dict) else None,
        "user_value": "用户输入" if binding_property_type(property_name) == "string" else None,
        "priority": (point or {}).get("ownership", "external") if isinstance(point, dict) else "external",
    }
    return {
        "ok": not errors, "can_apply": not errors, "revision": int(revision),
        "plan": plan, "targets": targets, "affected_locations": affected,
        "errors": errors, "warnings": warnings, "preview": preview,
        "candidate": candidate,
    }
