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
import copy
import math
import re
from typing import Any, Iterable

from domain.data_binding_graph import component_ports, iter_binding_routes, normalize_transform, route_projection


DATA_CONTRACT_VERSION = 2
SUPPORTED_DATA_CONTRACT_VERSIONS = frozenset({1, 2})
DATA_TYPES = frozenset({"number", "boolean", "string", "color"})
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
    "enabled": "boolean",
    "asset": "string",
    "bg_color": "color",
    "text_color": "color",
}
_WRITABLE_WIDGETS = {
    "value": frozenset({"slider", "bar", "arc", "spinbox"}),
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
    if widget_type in {"label", "button", "checkbox", "dropdown", "roller", "textarea"}:
        result.append("text")
    if widget_type in {"dropdown", "roller"}:
        result.append("options")
    if widget_type in {"slider", "bar", "arc", "spinbox"}:
        result.append("value")
    if widget_type in {"switch", "checkbox"}:
        result.append("checked")
    result.append("enabled")
    if widget_type == "image":
        result.append("asset")
    # Color ports are visual scalar values and do not alter geometry/layout.
    result.extend(("bg_color", "text_color"))
    result.append("visible")
    return tuple(result)


def widget_can_write_binding(widget_type: str, property_name: str) -> bool:
    return str(widget_type) in _WRITABLE_WIDGETS.get(str(property_name), frozenset())


def _transform_type_compatible(point_type: str, property_type: str, binding: "DataBinding") -> bool:
    """Allow only explicit, deterministic type-changing transforms.

    Most ports remain strict scalar matches.  ``format`` is the documented
    read-only number/boolean-to-text bridge, while ``map`` is the only
    permitted arbitrary finite conversion (its entries are inspected by the
    wizard and never execute code).
    """
    if point_type == property_type:
        return True
    read_ops = {str(step.get("op") or "") for step in binding.transform.get("read", ())}
    write_ops = {str(step.get("op") or "") for step in binding.transform.get("write", ())}
    if property_type == "string" and "format" in read_ops and binding.mode == "read":
        return point_type in {"number", "boolean", "color", "string"}
    if "map" in read_ops:
        return binding.mode == "read" and property_type in {"string", "number", "boolean", "color"}
    if binding.mode in {"write", "two_way"} and "map" in write_ops:
        return property_type in {"string", "number", "boolean", "color"} and point_type in {"string", "number", "boolean", "color"}
    return False


def _transform_types_compatible(point_type: str, target_type: str, binding: "DataBinding") -> bool:
    """Apply the same safe conversion rules when the target is a component port.

    Instance wires name a port rather than a concrete widget property, so the
    normal property-type lookup cannot be used directly.  Keep this helper
    deliberately narrow: exact types are always valid; only read ``format``
    and finite ``map`` may bridge different scalar types.
    """
    if point_type == target_type:
        return True
    read_ops = {str(step.get("op") or "") for step in binding.transform.get("read", ())}
    write_ops = {str(step.get("op") or "") for step in binding.transform.get("write", ())}
    scalar = {"number", "boolean", "string", "color"}
    if target_type == "string" and "format" in read_ops and binding.mode == "read":
        return point_type in scalar
    if "map" in read_ops and binding.mode == "read":
        return point_type in scalar and target_type in scalar
    if "map" in write_ops and binding.mode in {"write", "two_way"}:
        return point_type in scalar and target_type in scalar
    return False


def _binding_object(raw: Any) -> dict[str, Any] | None:
    """Return the v2 object form without changing the caller's document."""
    if isinstance(raw, str) and raw:
        return {"point": raw, "mode": "read", "transform": "identity"}
    return copy.deepcopy(raw) if isinstance(raw, dict) else None


def migrate_project_to_v2(project: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a legacy document at the write boundary.

    Loading and preflight remain read-only and continue to accept v1.  The
    first successful data edit calls this helper, so the persisted document is
    single-write v2 while the old document can still be opened and generated.
    Component definitions are converted to public ports and every instance is
    wired to the old point, preserving the old visual/data behavior.
    """
    result = copy.deepcopy(project)
    contract = result.setdefault("data_contract", {})
    if not isinstance(contract, dict):
        contract = {"version": 2, "points": []}
        result["data_contract"] = contract
    raw_points = contract.get("points")
    if not isinstance(raw_points, list):
        raw_points = []
        contract["points"] = raw_points
    known = {str(item.get("id")) for item in raw_points if isinstance(item, dict) and item.get("id")}

    def ensure_point(point_id: str, prop: str, mode: str = "read") -> None:
        if not point_id or point_id in known:
            return
        value_type = _PROPERTY_TYPES.get(prop, "string")
        access = "read_write" if mode == "two_way" else ("write" if mode == "write" else "read")
        raw_points.append({"id": point_id, "type": value_type, "access": access,
                           "update": "push", "ownership": "external"})
        known.add(point_id)

    # Direct page bindings are merely made explicit; no semantic values are
    # changed.  The same normalization is applied to legacy component-local
    # bindings before they are exposed as ports below.
    for page in result.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            bindings = widget.get("binding")
            if not isinstance(bindings, dict):
                continue
            normalized: dict[str, Any] = {}
            for prop, raw in bindings.items():
                value = _binding_object(raw)
                normalized[str(prop)] = value if value is not None else raw
                if isinstance(value, dict) and value.get("point"):
                    ensure_point(str(value["point"]), str(prop), str(value.get("mode") or "read"))
            widget["binding"] = normalized

    components = [item for item in result.get("components") or [] if isinstance(item, dict)]
    legacy_component_points: dict[tuple[str, str, str], tuple[str, str]] = {}
    for component in components:
        ports = component_ports(component)
        port_rows = list(ports.values())
        for child in component.get("widgets") or []:
            if not isinstance(child, dict):
                continue
            bindings = child.get("binding")
            if not isinstance(bindings, dict):
                continue
            normalized: dict[str, Any] = {}
            for prop, raw in bindings.items():
                value = _binding_object(raw)
                if not isinstance(value, dict):
                    normalized[str(prop)] = raw
                    continue
                point_id = str(value.get("point") or "")
                if point_id:
                    legacy_component_points[(str(component.get("name") or ""), str(child.get("id") or ""), str(prop))] = (
                        point_id, str(value.get("mode") or "read")
                    )
                    ensure_point(point_id, str(prop), str(value.get("mode") or "read"))
                    # A stable widget/property port avoids collisions when a
                    # component exposes two labels or two value controls.
                    port_id = f"{str(child.get('id') or 'widget')}_{str(prop)}"
                    port = ports.get(port_id)
                    if port is None:
                        mode = str(value.get("mode") or "read")
                        direction = "inout" if mode == "two_way" else ("out" if mode == "write" else "in")
                        port = {"id": port_id, "kind": "state",
                                "type": _PROPERTY_TYPES.get(str(prop), "string"),
                                "direction": direction,
                                "default": copy.deepcopy(child.get(str(prop)))}
                        ports[port_id] = port
                        port_rows.append(port)
                    normalized[str(prop)] = {"port": port_id,
                                             "mode": value.get("mode", "read"),
                                             "transform": value.get("transform", "identity")}
                else:
                    normalized[str(prop)] = value
            child["binding"] = normalized
        if port_rows:
            component["data_ports"] = port_rows

    # Wire each legacy component instance to the point formerly referenced by
    # its definition.  Explicit v2 data_bindings always win.
    by_component = {str(item.get("name") or ""): item for item in components}
    for page in result.get("pages") or []:
        if not isinstance(page, dict):
            continue
        for instance in page.get("widgets") or []:
            if not isinstance(instance, dict) or str(instance.get("type") or "") != "component":
                continue
            component = by_component.get(str(instance.get("component") or ""))
            if not component:
                continue
            bindings = instance.setdefault("data_bindings", {})
            for child in component.get("widgets") or []:
                if not isinstance(child, dict):
                    continue
                for prop, raw in (child.get("binding") or {}).items() if isinstance(child.get("binding"), dict) else ():
                    if not isinstance(raw, dict) or not raw.get("port"):
                        continue
                    legacy = legacy_component_points.get((str(component.get("name") or ""), str(child.get("id") or ""), str(prop)))
                    if legacy and str(raw["port"]) not in bindings:
                        bindings[str(raw["port"])] = {"point": legacy[0], "mode": raw.get("mode", legacy[1]), "transform": raw.get("transform", "identity")}
            # Remove no temporary metadata if present; migration never leaks
            # editor-only keys into the DSL.

    contract["version"] = 2
    return result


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
    subscription: str = "session"
    interval_ms: int = 1000


@dataclass(frozen=True)
class DataBinding:
    point_id: str
    property: str
    mode: str
    transform: dict[str, tuple[dict[str, Any], ...]]
    legacy: bool
    port_id: str = ""


@dataclass(frozen=True)
class DataCommand:
    command_id: str
    payload_type: str = "none"
    requires_confirmation: bool = False
    timeout_ms: int = 3000
    description: str = ""
    # What an acknowledgement may carry back. "text" (the default, as before result
    # types existed) keeps a UI_DATA_STRING_CAPACITY result buffer on the device.
    result_type: str = "text"


COMMAND_PAYLOAD_TYPES = frozenset({"none", "number", "boolean", "string", "color"})
COMMAND_RESULT_TYPES = frozenset({"text", "none", "number", "boolean"})


def declared_commands(project: dict[str, Any]) -> tuple[tuple[DataCommand, ...], list[DataContractIssue]]:
    """Parse one-shot device commands independently from state points."""
    contract = project.get("data_contract")
    if not isinstance(contract, dict):
        return (), []
    raw_commands = contract.get("commands", [])
    if raw_commands in (None, []):
        return (), []
    if not isinstance(raw_commands, list):
        return (), [DataContractIssue("error", "data.commands.invalid", "data_contract.commands 必须是数组", dsl_path="/data_contract/commands")]
    commands: list[DataCommand] = []
    issues: list[DataContractIssue] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_commands):
        path = f"/data_contract/commands/{index}"
        if not isinstance(raw, dict):
            issues.append(DataContractIssue("error", "data.command.invalid", "命令必须是对象", dsl_path=path))
            continue
        command_id = raw.get("id", raw.get("command"))
        if not isinstance(command_id, str) or not _POINT_ID_RE.fullmatch(command_id):
            issues.append(DataContractIssue("error", "data.command.id", "命令 ID 无效", dsl_path=f"{path}/id"))
            continue
        if command_id in seen:
            issues.append(DataContractIssue("error", "data.command.duplicate", f"命令 ID 重复：{command_id}", dsl_path=f"{path}/id"))
            continue
        seen.add(command_id)
        payload_type = str(raw.get("payload_type", raw.get("type", "none")) or "none")
        if payload_type not in COMMAND_PAYLOAD_TYPES:
            issues.append(DataContractIssue("error", "data.command.payload_type", f"命令 {command_id} 的参数类型无效", dsl_path=f"{path}/payload_type"))
            continue
        try:
            timeout_ms = int(raw.get("timeout_ms", 3000) or 3000)
        except (TypeError, ValueError):
            timeout_ms = 0
        if timeout_ms < 100:
            issues.append(DataContractIssue("error", "data.command.timeout", f"命令 {command_id} 的超时至少为 100ms", dsl_path=f"{path}/timeout_ms"))
            continue
        result_type = str(raw.get("result_type") or "text")
        if result_type == "string":
            result_type = "text"
        if result_type not in COMMAND_RESULT_TYPES:
            issues.append(DataContractIssue("error", "data.command.result_type", f"命令 {command_id} 的结果类型无效（text、none、number 或 boolean）", dsl_path=f"{path}/result_type"))
            continue
        commands.append(DataCommand(
            command_id=command_id,
            payload_type=payload_type,
            requires_confirmation=bool(raw.get("requires_confirmation", raw.get("confirmation", False))),
            timeout_ms=timeout_ms,
            description=str(raw.get("description") or ""),
            result_type=result_type,
        ))
    return tuple(commands), issues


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
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        return False


def valid_point_value(kind, value):
    return ((kind == "number" and _is_number(value))
            or (kind == "boolean" and isinstance(value, bool))
            or (kind == "string" and isinstance(value, str))
            or (kind == "color" and isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value) is not None))


def validate_data_presets(project):
    presets = project["data_presets"]
    if not isinstance(presets, dict):
        raise ValueError("data_presets 必须是命名数据场景的映射")
    points = {p.point_id: p for p in canonical_data_points(project)}
    for name, values in presets.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(values, dict) or not values:
            raise ValueError("数据场景需要名称和至少一个数据点")
        for key, value in values.items():
            point = points.get(key)
            if not point or point.access == "write" or not valid_point_value(point.value_type, value):
                raise ValueError(f"数据场景 {name}：数据点 {key} 不可读或值与类型不匹配")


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
            "error", "data.point.type", f"数据点 {point_id} 的类型必须是 number、boolean、string 或 color",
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
    subscription = str(raw.get("subscription") or "session")
    if subscription not in {"session", "active_page"}:
        issues.append(DataContractIssue(
            "error", "data.point.subscription", f"数据点 {point_id} 的订阅策略无效",
            dsl_path=_point_path(index, "/subscription"),
        ))
    try:
        interval_ms = int(raw.get("interval_ms", 1000) or 1000)
    except (TypeError, ValueError):
        interval_ms = 0
    if update == "poll" and interval_ms < 50:
        issues.append(DataContractIssue(
            "error", "data.point.interval", f"轮询数据点 {point_id} 的 interval_ms 最小为 50",
            dsl_path=_point_path(index, "/interval_ms"),
        ))
    default = raw.get("default")
    if default is not None:
        if not valid_point_value(value_type, default):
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
        subscription=subscription,
        interval_ms=max(50, interval_ms),
    ), issues


def declared_data_points(project: dict[str, Any]) -> tuple[tuple[DataPoint, ...], list[DataContractIssue], bool]:
    """Return canonical declared points, structural findings and presence flag."""
    raw_contract = project.get("data_contract")
    if raw_contract is None:
        return (), [], False
    if not isinstance(raw_contract, dict):
        return (), [DataContractIssue("error", "data.contract.invalid", "data_contract 必须是对象", dsl_path="/data_contract")], True
    version = raw_contract.get("version", 1)
    if version not in SUPPORTED_DATA_CONTRACT_VERSIONS:
        return (), [DataContractIssue(
            "error", "data.contract.version", f"仅支持数据契约版本 1 或 {DATA_CONTRACT_VERSION}",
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
        return DataBinding(value, property_name, "read", {"read": (), "write": ()}, True), []
    if not isinstance(value, dict):
        return None, [DataContractIssue(
            "error", "data.binding.invalid", "数据绑定必须是数据点 ID 或对象", property=property_name, dsl_path=dsl_path,
        )]
    point_id = value.get("point")
    port_id = value.get("port")
    if port_id is not None and (not isinstance(port_id, str) or not _POINT_ID_RE.fullmatch(port_id)):
        return None, [DataContractIssue(
            "error", "data.binding.port", "组件数据端口 ID 无效", property=property_name, dsl_path=f"{dsl_path}/port",
        )]
    if port_id is None and (not isinstance(point_id, str) or not _POINT_ID_RE.fullmatch(point_id)):
        return None, [DataContractIssue(
            "error", "data.binding.point", "数据绑定缺少有效的数据点 ID", property=property_name, dsl_path=f"{dsl_path}/point",
        )]
    if port_id is not None and point_id is not None:
        return None, [DataContractIssue(
            "error", "data.binding.target", "binding cannot specify both point and component port", property=property_name, dsl_path=dsl_path,
        )]
    mode = value.get("mode", "read")
    if mode not in BINDING_MODES:
        return None, [DataContractIssue(
            "error", "data.binding.mode", "绑定方向必须是 read、write 或 two_way", property=property_name, dsl_path=f"{dsl_path}/mode",
        )]
    try:
        transform = normalize_transform(value.get("transform"), dsl_path=f"{dsl_path}/transform")
    except ValueError as exc:
        return None, [DataContractIssue(
            "error", "data.binding.transform", str(exc),
            property=property_name, dsl_path=f"{dsl_path}/transform",
        )]
    if mode == "two_way" and transform["read"] and not transform["write"]:
        return None, [DataContractIssue(
            "error", "data.binding.non_reversible", "双向绑定包含转换时必须显式提供 transform.write 管线",
            property=property_name, dsl_path=f"{dsl_path}/transform/write",
        )]
    return DataBinding(str(point_id or ""), property_name, str(mode), transform, False, str(port_id or "")), []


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


# Generated-runtime capacities a contract may set (data_contract.runtime), with their valid range.
RUNTIME_CAPACITY_LIMITS = (
    ("string_capacity", 2, 65535),
    ("event_queue_capacity", 2, 4096),
    ("command_queue_capacity", 2, 4096),
)


def runtime_capacities(project: dict[str, Any]) -> dict[str, Any]:
    """Configured runtime capacities (None when the generator default applies) and those defaults."""
    contract = project.get("data_contract") if isinstance(project.get("data_contract"), dict) else {}
    runtime = contract.get("runtime") if isinstance(contract.get("runtime"), dict) else {}
    configured: dict[str, Any] = {}
    for key, _minimum, _maximum in RUNTIME_CAPACITY_LIMITS:
        raw = runtime.get(key, contract.get(key))
        configured[key] = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
    configured["defaults"] = {
        "string_capacity": 256,
        # One snapshot event per point plus a free slot (codegen/v3/lower.py).
        "event_queue_capacity": max(32, min(4096, len(canonical_data_points(project)) + 1)),
        "command_queue_capacity": 8,
    }
    return configured


def collect_data_contract_issues(project: dict[str, Any]) -> list[DataContractIssue]:
    """Collect contract/binding correctness findings without mutating a project."""
    declared, issues, _has_contract = declared_data_points(project)
    _commands, command_issues = declared_commands(project)
    issues.extend(command_issues)
    contract = project.get("data_contract") if isinstance(project.get("data_contract"), dict) else {}
    runtime = contract.get("runtime") if isinstance(contract.get("runtime"), dict) else {}
    for key, minimum, maximum in RUNTIME_CAPACITY_LIMITS:
        if key not in runtime and key not in contract:
            continue
        raw = runtime.get(key, contract.get(key))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = None
        if value is None or value < minimum or value > maximum:
            issues.append(DataContractIssue(
                "error", "data.runtime.capacity",
                f"{key} must be an integer between {minimum} and {maximum}",
                dsl_path=f"/data_contract/runtime/{key}",
            ))
        elif key == "event_queue_capacity" and value < len(canonical_data_points(project)) + 1:
            # On subscription the adapter sends one value per point; the queue keeps capacity - 1.
            needed = len(canonical_data_points(project)) + 1
            issues.append(DataContractIssue(
                "warning", "data.runtime.event_queue_small",
                f"event_queue_capacity 为 {value}，小于数据点数 + 1（{needed}）：订阅时设备发送的初始数据放不下，部分控件会停留在设计值",
                dsl_path=f"/data_contract/runtime/{key}",
            ))
    command_by_id = {item.command_id: item for item in _commands}
    for scope_items, scope_name in ((project.get("pages") or [], "page"), (project.get("components") or [], "component")):
        for container in scope_items:
            if not isinstance(container, dict):
                continue
            container_name = str(container.get("name") or "")
            for widget in container.get("widgets") or []:
                if not isinstance(widget, dict) or not isinstance(widget.get("events"), dict):
                    continue
                for event_name, event in widget["events"].items():
                    if not isinstance(event, dict) or str(event.get("action") or "") != "command":
                        continue
                    command_id = str(event.get("command") or "")
                    if command_id not in command_by_id:
                        issues.append(DataContractIssue(
                            "error", "data.command.unknown", f"事件引用了未声明命令：{command_id}",
                            scope=container_name, widget_id=str(widget.get("id") or ""), dsl_path=f"/{scope_name}s/{container_name}/widgets/{widget.get('id')}/events/{event_name}",
                        ))
    # Validate command payloads independently from state-point bindings.  A
    # command is one-shot, so malformed payloads must be rejected before any
    # runtime request can be sent.
    for scope_items, scope_name in ((project.get("pages") or [], "page"), (project.get("components") or [], "component")):
        for container in scope_items:
            if not isinstance(container, dict):
                continue
            container_name = str(container.get("name") or "")
            for widget in container.get("widgets") or []:
                if not isinstance(widget, dict) or not isinstance(widget.get("events"), dict):
                    continue
                for event_name, event in widget["events"].items():
                    if not isinstance(event, dict) or str(event.get("action") or "") != "command":
                        continue
                    command = command_by_id.get(str(event.get("command") or ""))
                    if command is None:
                        continue
                    payload = event.get("payload")
                    payload_type = command.payload_type
                    valid_payload = (
                        (payload_type == "none" and payload is None)
                        or (payload_type == "number" and isinstance(payload, (int, float)) and not isinstance(payload, bool) and _is_number(payload))
                        or (payload_type == "boolean" and isinstance(payload, bool))
                        or (payload_type == "string" and isinstance(payload, str))
                        or (payload_type == "color" and isinstance(payload, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", payload) is not None)
                    )
                    if not valid_payload:
                        issues.append(DataContractIssue(
                            "error", "data.command.payload_type", f"command payload type mismatch: {payload_type}",
                            scope=container_name, widget_id=str(widget.get("id") or ""),
                            dsl_path=f"/{scope_name}s/{container_name}/widgets/{widget.get('id')}/events/{event_name}/payload",
                        ))
    by_id = {point.point_id: point for point in declared}
    writes: dict[str, list[tuple[str, str, str]]] = {}
    for scope, widget_id, _widget, path, binding, parse_issues in iter_widget_bindings(project):
        for issue in parse_issues:
            issues.append(DataContractIssue(
                issue.level, issue.code, issue.message, scope, widget_id, issue.property, issue.dsl_path,
            ))
        if binding is None:
            continue
        if binding.port_id:
            # Component-local bindings are checked after instance expansion;
            # a component definition has no device point by itself.
            if not scope.startswith("component:"):
                issues.append(DataContractIssue(
                    "error", "data.binding.port_scope",
                    "component ports may only be used inside a component definition",
                    scope, widget_id, binding.property, _binding_path(path, binding.property),
                ))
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
        if not _transform_type_compatible(point.value_type, expected_type, binding):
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
    # Component-local bindings are ports, not device points.  Validate the
    # public interface and each instance wire separately so a component can be
    # reused with different points without leaking global IDs into its page
    # implementation.
    components = {
        str(item.get("name") or ""): item
        for item in project.get("components") or []
        if isinstance(item, dict) and item.get("name")
    }
    for component_name, component in components.items():
        ports = component_ports(component)
        for child in component.get("widgets") or []:
            if not isinstance(child, dict):
                continue
            child_id = str(child.get("id") or "")
            for prop, raw in (child.get("binding") or {}).items() if isinstance(child.get("binding"), dict) else ():
                binding, parse_issues = parse_binding(raw, str(prop), dsl_path=f"/components/{component_name}/{child_id}/binding/{prop}")
                if binding is None or parse_issues or not binding.port_id:
                    continue
                port = ports.get(binding.port_id)
                if port is None:
                    issues.append(DataContractIssue(
                        "error", "data.component.port_missing", f"组件 {component_name} 未声明端口 {binding.port_id}",
                        scope=f"component:{component_name}", widget_id=child_id, property=str(prop),
                    ))
                    continue
                expected = binding_property_type(str(prop))
                if expected and str(port.get("type") or "string") != expected:
                    issues.append(DataContractIssue(
                        "error", "data.component.port_type", f"组件端口 {binding.port_id} 类型与 {prop} 不匹配",
                        scope=f"component:{component_name}", widget_id=child_id, property=str(prop),
                    ))
                direction = str(port.get("direction") or "inout")
                if binding.mode in {"read", "two_way"} and direction not in {"in", "inout"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.port_read_direction", f"组件端口 {binding.port_id} 不支持读入",
                        scope=f"component:{component_name}", widget_id=child_id, property=str(prop),
                    ))
                if binding.mode in {"write", "two_way"} and direction not in {"out", "inout"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.port_write_direction", f"组件端口 {binding.port_id} 不支持写出",
                        scope=f"component:{component_name}", widget_id=child_id, property=str(prop),
                    ))

    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_name = str(page.get("name") or "")
        for instance in page.get("widgets") or []:
            if not isinstance(instance, dict) or str(instance.get("type") or "") != "component":
                continue
            instance_id = str(instance.get("id") or "")
            component_name = str(instance.get("component") or "")
            component = components.get(component_name)
            if not component:
                continue
            ports = component_ports(component)
            wires = instance.get("data_bindings") if isinstance(instance.get("data_bindings"), dict) else {}
            for port_id, raw_wire in wires.items():
                port = ports.get(str(port_id))
                if port is None:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_port_missing", f"实例 {instance_id} 引用了未声明端口 {port_id}",
                        scope=page_name, widget_id=instance_id,
                    ))
                    continue
                wire, wire_issues = parse_binding(raw_wire, "value", dsl_path=f"/pages/{page_name}/widgets/{instance_id}/data_bindings/{port_id}")
                if wire is None or wire_issues:
                    issues.extend(wire_issues)
                    continue
                point = by_id.get(wire.point_id)
                if point is None:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_unknown_point", f"实例 {instance_id} 的端口 {port_id} 引用了未知数据点 {wire.point_id}",
                        scope=page_name, widget_id=instance_id,
                    ))
                    continue
                port_type = str(port.get("type") or "string")
                effective_transform = wire.transform
                # A transform declared on the component's public endpoint is
                # inherited by an instance wire unless the instance supplies
                # its own pipeline.
                if not any(effective_transform.values()):
                    for child in component.get("widgets") or []:
                        if not isinstance(child, dict):
                            continue
                        child_binding = next(
                            (candidate for candidate in (child.get("binding") or {}).values()
                             if isinstance(candidate, dict) and str(candidate.get("port") or "") == str(port_id)),
                            None,
                        ) if isinstance(child.get("binding"), dict) else None
                        if isinstance(child_binding, dict):
                            try:
                                effective_transform = normalize_transform(child_binding.get("transform"))
                            except ValueError:
                                effective_transform = wire.transform
                            break
                if not _transform_types_compatible(
                    point.value_type, port_type,
                    DataBinding(wire.point_id, "value", wire.mode, effective_transform, False, str(port_id)),
                ):
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_type", f"实例 {instance_id} 的端口 {port_id} 与数据点类型不匹配",
                        scope=page_name, widget_id=instance_id,
                    ))
                direction = str(port.get("direction") or "inout")
                if wire.mode in {"read", "two_way"} and direction not in {"in", "inout"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_read_direction", f"实例 {instance_id} 的端口 {port_id} 不支持读入",
                        scope=page_name, widget_id=instance_id,
                    ))
                if wire.mode in {"write", "two_way"} and direction not in {"out", "inout"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_write_direction", f"实例 {instance_id} 的端口 {port_id} 不支持写出",
                        scope=page_name, widget_id=instance_id,
                    ))
                if wire.mode in {"read", "two_way"} and point.access not in {"read", "read_write"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_read_access", f"实例 {instance_id} 的数据点 {wire.point_id} 不可读",
                        scope=page_name, widget_id=instance_id,
                    ))
                if wire.mode in {"write", "two_way"} and point.access not in {"write", "read_write"}:
                    issues.append(DataContractIssue(
                        "error", "data.component.instance_write_access", f"实例 {instance_id} 的数据点 {wire.point_id} 不可写",
                        scope=page_name, widget_id=instance_id,
                    ))
                if wire.mode in {"write", "two_way"}:
                    writes.setdefault(wire.point_id, []).append((page_name, instance_id, str(port_id)))
            for child in component.get("widgets") or []:
                if not isinstance(child, dict):
                    continue
                for prop, raw in (child.get("binding") or {}).items() if isinstance(child.get("binding"), dict) else ():
                    binding, parse_issues = parse_binding(raw, str(prop))
                    if binding is None or parse_issues or not binding.port_id:
                        continue
                    if binding.port_id not in wires:
                        issues.append(DataContractIssue(
                            "warning", "data.component.port_unconnected", f"实例 {instance_id} 的端口 {binding.port_id} 尚未连接，使用组件默认值",
                            scope=page_name, widget_id=instance_id, property=str(prop),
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
        if binding is None or not binding.point_id or binding.point_id in known:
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
    # Component instance wires live on ``data_bindings`` rather than a child
    # widget's local ``binding`` map, so include their concrete device points
    # in the same legacy-inference path.
    for route in iter_binding_routes(project):
        point_id = str(route.point or "")
        if not point_id or point_id in known:
            continue
        points.append(DataPoint(
            point_id=point_id,
            value_type=_PROPERTY_TYPES.get(route.property, "string"),
            access="read_write" if route.mode == "two_way" else ("write" if route.mode == "write" else "read"),
            update="push", ownership="external", declared=False,
        ))
        known.add(point_id)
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
                "port": binding.port_id or None,
                "transform": {key: [dict(item) for item in value] for key, value in binding.transform.items()},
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
    routes = route_projection(project)
    commands, _command_issues = declared_commands(project)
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
                "subscription": point.subscription,
                "interval_ms": point.interval_ms,
            }
            for point in points
        ],
        "bindings": bindings,
        "routes": routes,
        "commands": [
            {
                "id": command.command_id,
                "payload_type": command.payload_type,
                "requires_confirmation": command.requires_confirmation,
                "timeout_ms": command.timeout_ms,
                "description": command.description,
                "result_type": command.result_type,
            }
            for command in commands
        ],
        "runtime": runtime_capacities(project),
        "component_ports": [
            {
                "component": str(component.get("name") or ""),
                "ports": list(component_ports(component).values()),
            }
            for component in project.get("components") or []
            if isinstance(component, dict) and component.get("data_ports")
        ],
    }
