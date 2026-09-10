"""Portable UI data contract and binding validation.

The editor deliberately keeps this module independent of the canvas, the
desktop host and LVGL.  A project can therefore describe its data boundary
once, then use the same document for browser preview, a PC mock adapter and a
device build.

Existing projects used ``binding: {"text": "model.key"}``.  That compact form
remains valid and is treated as a legacy read binding.  New projects should
declare points in ``data_contract.points`` and use the object binding form so
the intended direction is explicit.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Iterable


DATA_CONTRACT_VERSION = 1
DATA_TYPES = frozenset({"number", "boolean", "string"})
DATA_ACCESS = frozenset({"read", "write", "read_write"})
DATA_UPDATES = frozenset({"push", "poll", "on_page_show", "manual"})
BINDING_MODES = frozenset({"read", "write", "two_way"})
OWNERSHIP = frozenset({"external", "ui", "last_write_wins"})
# Runtime state is deliberately layered.  The DSL/design value is the base,
# a page snapshot restores navigation state, session state covers the current
# interaction, and a bound data point may be authoritative at the edge.
STATE_LAYERS = ("design", "page", "session", "data")
STATE_LAYER_PRIORITY = {"design": 0, "page": 10, "session": 20, "data": 30}
OWNERSHIP_PRIORITY = {
    "external": "data",
    "ui": "session",
    "last_write_wins": "latest",
}

_POINT_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.:/-]*\Z")
_PROPERTY_TYPES = {
    "text": "string",
    "options": "string",
    "value": "number",
    "checked": "boolean",
    "visible": "boolean",
}
_WRITABLE_WIDGETS = {
    "value": frozenset({"slider", "bar", "arc"}),
    "checked": frozenset({"switch", "checkbox"}),
    "text": frozenset({"textarea"}),
}


def binding_property_type(property_name: str) -> str | None:
    """Return the portable data type required by a bindable property."""
    return _PROPERTY_TYPES.get(str(property_name))


def bindable_properties(widget_type: str) -> tuple[str, ...]:
    """Properties that can consume data for the given widget type.

    ``visible`` is deliberately universal.  The remaining capability mapping
    mirrors the Inspector and is kept here so preflight, UI and codegen do not
    slowly acquire different ideas of what can be bound.
    """
    widget_type = str(widget_type)
    result: list[str] = []
    if widget_type in {"label", "button", "checkbox", "dropdown", "roller", "textarea", "tabview"}:
        result.append("text")
    if widget_type in {"dropdown", "roller"}:
        result.append("options")
    if widget_type in {"slider", "bar", "arc"}:
        result.append("value")
    if widget_type in {"switch", "checkbox"}:
        result.append("checked")
    result.append("visible")
    return tuple(result)


def widget_can_write_binding(widget_type: str, property_name: str) -> bool:
    return str(widget_type) in _WRITABLE_WIDGETS.get(str(property_name), frozenset())


@dataclass(frozen=True)
class DataContractIssue:
    """A non-throwing validation finding used by diagnostics and tests."""

    level: str
    code: str
    message: str
    scope: str = ""
    widget_id: str = ""
    property: str = ""
    dsl_path: str = ""


@dataclass(frozen=True)
class DataPoint:
    point_id: str
    value_type: str
    access: str = "read"
    update: str = "push"
    ownership: str = "external"
    default: str | int | float | bool | None = None
    unit: str = ""
    description: str = ""
    declared: bool = True


@dataclass(frozen=True)
class DataBinding:
    point_id: str
    property: str
    mode: str
    transform: str
    legacy: bool


def ownership_priority(ownership: str) -> str:
    """Return the default winner for competing runtime layers."""
    return OWNERSHIP_PRIORITY.get(str(ownership), "data")


def binding_priority(binding: DataBinding, ownership: str) -> str:
    """Resolve a binding's effective priority without changing old DSLs."""
    if binding.mode == "read":
        return "data"
    if binding.mode == "write":
        return "session"
    return ownership_priority(ownership)


def _point_path(index: int, suffix: str = "") -> str:
    return f"/data_contract/points/{index}{suffix}"


def _binding_path(scope_path: str, prop: str) -> str:
    return f"{scope_path}/binding/{prop}"


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and (not isinstance(value, float) or math.isfinite(value))
    )


def _point_from_raw(raw: Any, index: int) -> tuple[DataPoint | None, list[DataContractIssue]]:
    issues: list[DataContractIssue] = []
    if not isinstance(raw, dict):
        return None, [DataContractIssue("error", "data.point.invalid", "数据点必须是对象", dsl_path=_point_path(index))]
    point_id = raw.get("id")
    if not isinstance(point_id, str) or not _POINT_ID_RE.fullmatch(point_id):
        issues.append(DataContractIssue(
            "error", "data.point.id", "数据点 ID 必须以字母或下划线开头，只能包含字母、数字、._:/-",
            dsl_path=_point_path(index, "/id"),
        ))
        return None, issues
    value_type = raw.get("type", "string")
    if value_type not in DATA_TYPES:
        issues.append(DataContractIssue(
            "error", "data.point.type", f"数据点 {point_id} 的类型必须是 number、boolean 或 string",
            dsl_path=_point_path(index, "/type"),
        ))
        return None, issues
    access = raw.get("access", "read")
    if access not in DATA_ACCESS:
        issues.append(DataContractIssue(
            "error", "data.point.access", f"数据点 {point_id} 的访问方式无效",
            dsl_path=_point_path(index, "/access"),
        ))
    update = raw.get("update", "push")
    if update not in DATA_UPDATES:
        issues.append(DataContractIssue(
            "error", "data.point.update", f"数据点 {point_id} 的刷新方式无效",
            dsl_path=_point_path(index, "/update"),
        ))
    ownership = raw.get("ownership", "external")
    if ownership not in OWNERSHIP:
        issues.append(DataContractIssue(
            "error", "data.point.ownership", f"数据点 {point_id} 的写入归属无效",
            dsl_path=_point_path(index, "/ownership"),
        ))
    default = raw.get("default")
    if default is not None:
        valid_default = (
            (value_type == "number" and _is_number(default))
            or (value_type == "boolean" and isinstance(default, bool))
            or (value_type == "string" and isinstance(default, str))
        )
        if not valid_default:
            issues.append(DataContractIssue(
                "error", "data.point.default_type", f"数据点 {point_id} 的默认值与类型不匹配",
                dsl_path=_point_path(index, "/default"),
            ))
    for field in ("unit", "description"):
        if field in raw and not isinstance(raw[field], str):
            issues.append(DataContractIssue(
                "error", f"data.point.{field}", f"数据点 {point_id} 的 {field} 必须是字符串",
                dsl_path=_point_path(index, f"/{field}"),
            ))
    if issues:
        return None, issues
    return DataPoint(
        point_id=point_id,
        value_type=value_type,
        access=str(access),
        update=str(update),
        ownership=str(ownership),
        default=default,
        unit=str(raw.get("unit") or ""),
        description=str(raw.get("description") or ""),
    ), issues


def declared_data_points(project: dict[str, Any]) -> tuple[tuple[DataPoint, ...], list[DataContractIssue], bool]:
    """Return canonical declared points, structural findings and presence flag."""
    raw_contract = project.get("data_contract")
    if raw_contract is None:
        return (), [], False
    if not isinstance(raw_contract, dict):
        return (), [DataContractIssue("error", "data.contract.invalid", "data_contract 必须是对象", dsl_path="/data_contract")], True
    version = raw_contract.get("version", DATA_CONTRACT_VERSION)
    if version != DATA_CONTRACT_VERSION:
        return (), [DataContractIssue(
            "error", "data.contract.version", f"仅支持数据契约版本 {DATA_CONTRACT_VERSION}",
            dsl_path="/data_contract/version",
        )], True
    raw_points = raw_contract.get("points", [])
    if not isinstance(raw_points, list):
        return (), [DataContractIssue("error", "data.contract.points", "data_contract.points 必须是数组", dsl_path="/data_contract/points")], True
    points: list[DataPoint] = []
    issues: list[DataContractIssue] = []
    point_ids: set[str] = set()
    for index, raw in enumerate(raw_points):
        point, point_issues = _point_from_raw(raw, index)
        issues.extend(point_issues)
        if point is None:
            continue
        if point.point_id in point_ids:
            issues.append(DataContractIssue(
                "error", "data.point.duplicate", f"数据点 ID 重复：{point.point_id}",
                dsl_path=_point_path(index, "/id"),
            ))
            continue
        point_ids.add(point.point_id)
        points.append(point)
    return tuple(points), issues, True


def parse_binding(value: Any, property_name: str, *, dsl_path: str = "") -> tuple[DataBinding | None, list[DataContractIssue]]:
    """Parse one property binding, accepting the legacy string representation."""
    expected = _PROPERTY_TYPES.get(property_name)
    if expected is None:
        return None, [DataContractIssue(
            "error", "data.binding.property", f"不支持将数据绑定到属性 {property_name}",
            property=property_name, dsl_path=dsl_path,
        )]
    if isinstance(value, str):
        if not value or not _POINT_ID_RE.fullmatch(value):
            return None, [DataContractIssue(
                "error", "data.binding.point", "绑定的数据点 ID 无效", property=property_name, dsl_path=dsl_path,
            )]
        return DataBinding(value, property_name, "read", "identity", True), []
    if not isinstance(value, dict):
        return None, [DataContractIssue(
            "error", "data.binding.invalid", "数据绑定必须是数据点 ID 或对象", property=property_name, dsl_path=dsl_path,
        )]
    point_id = value.get("point")
    if not isinstance(point_id, str) or not _POINT_ID_RE.fullmatch(point_id):
        return None, [DataContractIssue(
            "error", "data.binding.point", "数据绑定缺少有效的数据点 ID", property=property_name, dsl_path=f"{dsl_path}/point",
        )]
    mode = value.get("mode", "read")
    if mode not in BINDING_MODES:
        return None, [DataContractIssue(
            "error", "data.binding.mode", "绑定方向必须是 read、write 或 two_way", property=property_name, dsl_path=f"{dsl_path}/mode",
        )]
    transform = value.get("transform", "identity")
    if isinstance(transform, dict):
        transform = transform.get("kind", "identity")
    if transform != "identity":
        return None, [DataContractIssue(
            "error", "data.binding.transform", "当前仅支持 identity 数据转换；请在设备数据端口完成单位或格式转换",
            property=property_name, dsl_path=f"{dsl_path}/transform",
        )]
    return DataBinding(point_id, property_name, str(mode), "identity", False), []


def iter_widget_bindings(project: dict[str, Any]) -> Iterable[tuple[str, str, dict[str, Any], str, DataBinding, list[DataContractIssue]]]:
    """Yield ``scope, widget id, widget, path, binding, parse findings``."""
    groups: list[tuple[str, list[Any], str]] = []
    for page_index, page in enumerate(project.get("pages") or []):
        if isinstance(page, dict):
            groups.append((str(page.get("name") or ""), list(page.get("widgets") or []), f"/pages/{page_index}"))
    for component_index, component in enumerate(project.get("components") or []):
        if isinstance(component, dict):
            groups.append((f"component:{component.get('name') or ''}", list(component.get("widgets") or []), f"/components/{component_index}"))
    for scope, widgets, base_path in groups:
        for widget_index, widget in enumerate(widgets):
            if not isinstance(widget, dict):
                continue
            binding_map = widget.get("binding")
            if not isinstance(binding_map, dict):
                continue
            widget_id = str(widget.get("id") or "")
            path = f"{base_path}/widgets/{widget_index}"
            for prop, raw in binding_map.items():
                prop_name = str(prop)
                binding, issues = parse_binding(raw, prop_name, dsl_path=_binding_path(path, prop_name))
                yield scope, widget_id, widget, path, binding, issues


def collect_data_contract_issues(project: dict[str, Any]) -> list[DataContractIssue]:
    """Collect contract/binding correctness findings without mutating a project."""
    declared, issues, _has_contract = declared_data_points(project)
    by_id = {point.point_id: point for point in declared}
    writes: dict[str, list[tuple[str, str, str]]] = {}
    for scope, widget_id, _widget, path, binding, parse_issues in iter_widget_bindings(project):
        for issue in parse_issues:
            issues.append(DataContractIssue(
                issue.level, issue.code, issue.message, scope, widget_id, issue.property, issue.dsl_path,
            ))
        if binding is None:
            continue
        point = by_id.get(binding.point_id)
        bind_path = _binding_path(path, binding.property)
        if point is None:
            # Legacy strings remain compatible even after a project starts
            # declaring v1 points.  This is what lets an existing project
            # migrate one binding at a time.  Object bindings are deliberate
            # contract work and therefore must never silently accept a typo.
            if not binding.legacy:
                issues.append(DataContractIssue(
                    "error", "data.binding.unknown_point", f"绑定引用了未声明的数据点：{binding.point_id}",
                    scope, widget_id, binding.property, f"{bind_path}/point",
                ))
            continue
        expected_type = _PROPERTY_TYPES[binding.property]
        if point.value_type != expected_type:
            issues.append(DataContractIssue(
                "error", "data.binding.type", f"数据点 {point.point_id} 为 {point.value_type}，不能绑定到 {binding.property}（需要 {expected_type}）",
                scope, widget_id, binding.property, bind_path,
            ))
        needs_read = binding.mode in {"read", "two_way"}
        needs_write = binding.mode in {"write", "two_way"}
        if needs_read and point.access not in {"read", "read_write"}:
            issues.append(DataContractIssue(
                "error", "data.binding.read_access", f"数据点 {point.point_id} 未声明为可读，不能更新控件",
                scope, widget_id, binding.property, bind_path,
            ))
        if needs_write:
            supported_widgets = _WRITABLE_WIDGETS.get(binding.property, frozenset())
            if str(_widget.get("type") or "") not in supported_widgets:
                issues.append(DataContractIssue(
                    "error", "data.binding.write_unsupported",
                    f"{binding.property} 目前不能从 {str(_widget.get('type') or '')} 写回数据端口",
                    scope, widget_id, binding.property, bind_path,
                ))
            writes.setdefault(point.point_id, []).append((scope, widget_id, binding.property))
            if point.access not in {"write", "read_write"}:
                issues.append(DataContractIssue(
                    "error", "data.binding.write_access", f"数据点 {point.point_id} 未声明为可写，不能接收控件输入",
                    scope, widget_id, binding.property, bind_path,
                ))
    for point_id, destinations in writes.items():
        point = by_id.get(point_id)
        if point and len(destinations) > 1 and point.ownership != "last_write_wins":
            readable = "、".join(f"{scope}.{widget_id}.{prop}" for scope, widget_id, prop in destinations)
            issues.append(DataContractIssue(
                "error", "data.binding.write_conflict",
                f"数据点 {point_id} 被多个控件写入（{readable}）；请设置 ownership 为 last_write_wins 或拆分数据点",
                dsl_path="/data_contract/points",
            ))
    return issues


def validate_data_contract(project: dict[str, Any]) -> None:
    """Raise the first data-contract error for the regular DSL validator."""
    for issue in collect_data_contract_issues(project):
        if issue.level == "error":
            raise ValueError(issue.message)


def canonical_data_points(project: dict[str, Any]) -> tuple[DataPoint, ...]:
    """Declared points plus inferred read-only points for legacy bindings.

    Inference is intentionally only for existing string bindings.  The emitted
    manifest labels those entries as legacy so teams can migrate incrementally
    without hiding undocumented device protocol fields.
    """
    declared, _issues, _present = declared_data_points(project)
    points = list(declared)
    known = {point.point_id for point in points}
    for _scope, _widget_id, _widget, _path, binding, _parse_issues in iter_widget_bindings(project):
        if binding is None or binding.point_id in known:
            continue
        points.append(DataPoint(
            point_id=binding.point_id,
            value_type=_PROPERTY_TYPES.get(binding.property, "string"),
            access="read",
            update="push",
            ownership="external",
            declared=False,
        ))
        known.add(binding.point_id)
    return tuple(points)


def contract_projection(project: dict[str, Any]) -> dict[str, Any]:
    """Small UI/manifest projection; never returns the entire DSL document."""
    points = canonical_data_points(project)
    points_by_id = {point.point_id: point for point in points}
    bindings: list[dict[str, Any]] = []
    for scope, widget_id, _widget, path, binding, _issues in iter_widget_bindings(project):
        if binding is not None:
            point = points_by_id.get(binding.point_id)
            bindings.append({
                "scope": scope,
                "widget_id": widget_id,
                "property": binding.property,
                "point": binding.point_id,
                "mode": binding.mode,
                "priority": binding_priority(binding, point.ownership if point else "external"),
                "legacy": binding.legacy,
                "dsl_path": _binding_path(path, binding.property),
            })
    # Expand component-definition bindings into their concrete page instance
    # locations for the data center.  The DSL remains definition-based; these
    # rows are a read-only navigation projection.
    component_rows: dict[str, list[dict[str, Any]]] = {}
    for row in bindings:
        scope = str(row.get("scope") or "")
        if scope.startswith("component:"):
            component_rows.setdefault(scope.split(":", 1)[1], []).append(row)
    instance_bindings: list[dict[str, Any]] = []
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_name = str(page.get("name") or "")
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict) or str(widget.get("type") or "") != "component":
                continue
            instance_id = str(widget.get("id") or "")
            component_name = str(widget.get("component") or "")
            for definition in component_rows.get(component_name, []):
                expanded = dict(definition)
                expanded.update({
                    "scope": page_name,
                    "page": page_name,
                    "instance_path": instance_id,
                    "component": component_name,
                    "definition_scope": f"component:{component_name}",
                    "effective_widget_id": f"{instance_id}/{definition['widget_id']}",
                    "projection_only": True,
                })
                instance_bindings.append(expanded)
    bindings.extend(instance_bindings)
    return {
        "version": DATA_CONTRACT_VERSION,
        "points": [
            {
                "id": point.point_id,
                "type": point.value_type,
                "access": point.access,
                "update": point.update,
                "ownership": point.ownership,
                "priority": ownership_priority(point.ownership),
                "default": point.default,
                "unit": point.unit,
                "description": point.description,
                "declared": point.declared,
            }
            for point in points
        ],
        "bindings": bindings,
    }
