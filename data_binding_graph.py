"""Canonical data-to-UI binding graph and safe value transforms.

This module intentionally has no LVGL, WebView2 or Tk dependency.  It is the
single semantic boundary consumed by the editor projection and codegen.  The
graph uses a concrete instance path for component widgets so two instances of
the same component never accidentally share a visual/runtime target.
"""
from __future__ import annotations

from dataclasses import dataclass
import copy
import math
from typing import Any, Iterable


TRANSFORM_OPS = frozenset({"scale", "clamp", "round", "map", "format"})
SUBSCRIPTION_POLICIES = frozenset({"session", "active_page"})


def _finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        return False


def _safe_scalar(value: Any) -> bool:
    """Whether a map value is a finite portable scalar (never executable)."""
    if isinstance(value, bool) or isinstance(value, str):
        return True
    return _finite_number(value)


@dataclass(frozen=True)
class BindingRoute:
    page: str
    instance_path: str
    widget_id: str
    property: str
    target: str
    point: str | None
    port: str | None
    mode: str
    transform: dict[str, tuple[dict[str, Any], ...]]
    source: str
    component: str | None = None

    @property
    def route_id(self) -> str:
        # ``target`` already contains the page and, for component children,
        # the instance-qualified path.  Reusing it avoids the old
        # ``page/page/...`` duplication and gives all three runtimes the same
        # stable endpoint identifier.
        return self.target


def _as_pipeline(raw: Any, *, dsl_path: str = "") -> dict[str, tuple[dict[str, Any], ...]]:
    """Normalize the v2 transform shape and reject executable expressions."""
    if raw in (None, "", "identity"):
        return {"read": (), "write": ()}
    if isinstance(raw, list):
        raw = {"read": raw}
    if not isinstance(raw, dict):
        raise ValueError(f"transform must be an object at {dsl_path or 'transform'}")
    result: dict[str, tuple[dict[str, Any], ...]] = {}
    for direction in ("read", "write"):
        steps = raw.get(direction, [])
        if steps in (None, ""):
            steps = []
        if not isinstance(steps, list):
            raise ValueError(f"transform.{direction} must be an array at {dsl_path}")
        normalized: list[dict[str, Any]] = []
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                raise ValueError(f"transform step must be an object at {dsl_path}/{direction}/{index}")
            op = str(step.get("op") or "").strip().lower()
            if op not in TRANSFORM_OPS:
                raise ValueError(f"unsupported transform '{op}' at {dsl_path}/{direction}/{index}")
            if op == "format" and direction != "read":
                raise ValueError(f"format transform is read-only at {dsl_path}/{direction}/{index}")
            if "expression" in step or "script" in step or "code" in step:
                raise ValueError(f"executable transforms are not allowed at {dsl_path}/{direction}/{index}")
            item = {str(key): copy.deepcopy(value) for key, value in step.items()}
            item["op"] = op
            if op == "scale":
                factor = item.get("factor", 1)
                offset = item.get("offset", 0)
                if not _finite_number(factor):
                    raise ValueError(f"scale.factor must be finite at {dsl_path}/{direction}/{index}")
                if not _finite_number(offset):
                    raise ValueError(f"scale.offset must be finite at {dsl_path}/{direction}/{index}")
                if float(factor) == 0:
                    raise ValueError(f"scale.factor cannot be zero at {dsl_path}/{direction}/{index}")
                item["factor"], item["offset"] = factor, offset
            elif op == "clamp":
                low, high = item.get("min"), item.get("max")
                if (
                    not _safe_scalar(low) or isinstance(low, (bool, str))
                    or not _safe_scalar(high) or isinstance(high, (bool, str))
                    or float(low) > float(high)
                ):
                    raise ValueError(f"clamp requires min <= max at {dsl_path}/{direction}/{index}")
                item["min"], item["max"] = low, high
            elif op == "round":
                step_value = item.get("step", 1)
                if (
                    isinstance(step_value, bool)
                    or not isinstance(step_value, (int, float))
                    or not _finite_number(step_value)
                    or float(step_value) <= 0
                ):
                    raise ValueError(f"round.step must be positive at {dsl_path}/{direction}/{index}")
                item["step"] = step_value
            elif op == "map":
                entries = item.get("entries")
                if not isinstance(entries, list) or not entries:
                    raise ValueError(f"map.entries must be a non-empty array at {dsl_path}/{direction}/{index}")
                for entry in entries:
                    if (
                        not isinstance(entry, dict)
                        or "from" not in entry or "to" not in entry
                        or not _safe_scalar(entry.get("from"))
                        or not _safe_scalar(entry.get("to"))
                    ):
                        raise ValueError(f"map entries require from/to at {dsl_path}/{direction}/{index}")
                item["entries"] = copy.deepcopy(entries)
                item["on_missing"] = str(item.get("on_missing") or "error")
                if item["on_missing"] not in {"error", "keep", "default"}:
                    raise ValueError(f"map.on_missing is invalid at {dsl_path}/{direction}/{index}")
                if item["on_missing"] == "default" and not _safe_scalar(item.get("default")):
                    raise ValueError(f"map.default must be a scalar at {dsl_path}/{direction}/{index}")
            elif op == "format":
                template = str(item.get("template") or "")
                if (
                    template.count("{value}") != 1
                    or "{" in template.replace("{value}", "")
                    or "}" in template.replace("{value}", "")
                ):
                    raise ValueError(f"format.template must contain exactly one {{value}} at {dsl_path}/{direction}/{index}")
                try:
                    decimals = int(item.get("decimals", 0))
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(f"format.decimals must be an integer at {dsl_path}/{direction}/{index}") from exc
                if decimals < 0 or decimals > 6:
                    raise ValueError(f"format.decimals must be between 0 and 6 at {dsl_path}/{direction}/{index}")
                item["template"], item["decimals"] = template, decimals
            normalized.append(item)
        result[direction] = tuple(normalized)
    return result


def normalize_transform(raw: Any, *, dsl_path: str = "") -> dict[str, tuple[dict[str, Any], ...]]:
    return _as_pipeline(raw, dsl_path=dsl_path)


def apply_transform(value: Any, transform: Any, *, direction: str = "read") -> Any:
    """Apply only the finite, deterministic transform vocabulary."""
    if isinstance(transform, dict) and all(isinstance(item, tuple) for item in transform.values()):
        pipeline = transform.get(direction, ())
    else:
        pipeline = _as_pipeline(transform).get(direction, ())
    current = copy.deepcopy(value)
    for step in pipeline:
        op = step["op"]
        if op == "scale":
            current = float(current) * float(step["factor"]) + float(step["offset"])
        elif op == "clamp":
            current = max(float(step["min"]), min(float(step["max"]), float(current)))
        elif op == "round":
            quantum = float(step["step"])
            scaled = float(current) / quantum
            # Match the generated C implementation (nearest step, halves
            # away from zero) rather than Python's banker rounding.
            current = (math.floor(scaled + 0.5) if scaled >= 0.0 else math.ceil(scaled - 0.5)) * quantum
        elif op == "map":
            found = False
            for entry in step["entries"]:
                if current == entry.get("from"):
                    current = copy.deepcopy(entry.get("to"))
                    found = True
                    break
            if not found:
                missing = step.get("on_missing", "error")
                if missing == "error":
                    raise ValueError("map transform has no matching entry")
                if missing == "default":
                    current = copy.deepcopy(step.get("default"))
        elif op == "format":
            decimals = int(step.get("decimals", 0))
            if isinstance(current, bool):
                # Keep the portable Python/WebView2 result byte-for-byte
                # aligned with the generated C runtime.
                rendered = "true" if current else "false"
            elif isinstance(current, (int, float)):
                rendered = f"{float(current):.{decimals}f}"
            else:
                rendered = str(current)
            current = str(step["template"]).replace("{value}", rendered)
    return current


def _component_map(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("name") or ""): item
        for item in project.get("components") or []
        if isinstance(item, dict) and item.get("name")
    }


def component_ports(component: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = component.get("data_ports") if isinstance(component, dict) else None
    if isinstance(raw, dict):
        raw = [{"id": key, **(value if isinstance(value, dict) else {})} for key, value in raw.items()]
    return {
        str(item.get("id") or ""): copy.deepcopy(item)
        for item in (raw or [])
        if isinstance(item, dict) and item.get("id")
    }


def _binding_route(page: str, instance_path: str, widget: dict[str, Any], property_name: str, raw: Any, *, source: str, component: str | None = None, point_override: str | None = None) -> BindingRoute | None:
    if not isinstance(raw, dict):
        if isinstance(raw, str):
            target_scope = instance_path or page
            return BindingRoute(page, instance_path, str(widget.get("id") or ""), property_name, f"{target_scope}/{widget.get('id')}/{property_name}", raw, None, "read", {"read": (), "write": ()}, source, component)
        return None
    point = point_override or (str(raw.get("point") or "") or None)
    port = str(raw.get("port") or "") or None
    if not point and not port:
        return None
    mode = str(raw.get("mode") or "read")
    return BindingRoute(
        page=page,
        instance_path=instance_path,
        widget_id=str(widget.get("id") or ""),
        property=property_name,
        target=f"{instance_path or page}/{widget.get('id')}/{property_name}",
        point=point,
        port=port,
        mode=mode,
        transform=_as_pipeline(raw.get("transform"), dsl_path=f"binding/{property_name}/transform"),
        source=source,
        component=component,
    )


def iter_binding_routes(project: dict[str, Any], *, page_name: str | None = None) -> Iterable[BindingRoute]:
    """Yield direct page routes and component-instance-expanded routes."""
    components = _component_map(project)
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_id = str(page.get("name") or "")
        if page_name and page_id != page_name:
            continue
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            widget_id = str(widget.get("id") or "")
            for property_name, raw in (widget.get("binding") or {}).items() if isinstance(widget.get("binding"), dict) else ():
                route = _binding_route(page_id, "", widget, str(property_name), raw, source="page")
                if route:
                    yield route
            if str(widget.get("type") or "") != "component":
                continue
            component_name = str(widget.get("component") or "")
            component = components.get(component_name)
            if not component:
                continue
            instance_path = f"{page_id}/{widget_id}"
            instance_bindings = widget.get("data_bindings") if isinstance(widget.get("data_bindings"), dict) else {}
            ports = component_ports(component)
            for child in component.get("widgets") or []:
                if not isinstance(child, dict):
                    continue
                bindings = child.get("binding") if isinstance(child.get("binding"), dict) else {}
                for property_name, raw in bindings.items():
                    if not isinstance(raw, dict):
                        continue
                    port_id = str(raw.get("port") or "")
                    instance = instance_bindings.get(port_id) if port_id else None
                    # v1 components bound directly to a global point. Keep
                    # that behavior while migrated projects move to ports.
                    if not port_id and raw.get("point"):
                        route = _binding_route(page_id, instance_path, child, str(property_name), raw, source="component_legacy", component=component_name)
                    else:
                        point = str(instance.get("point") or "") if isinstance(instance, dict) else ""
                        mode = str(instance.get("mode") or raw.get("mode") or "read") if isinstance(instance, dict) else str(raw.get("mode") or "read")
                        transform = instance.get("transform") if isinstance(instance, dict) and "transform" in instance else raw.get("transform")
                        route = _binding_route(page_id, instance_path, child, str(property_name), {"point": point, "port": port_id, "mode": mode, "transform": transform}, source="component_instance", component=component_name)
                    if route:
                        yield route


def route_projection(project: dict[str, Any], *, page_name: str | None = None) -> list[dict[str, Any]]:
    rows = []
    for route in iter_binding_routes(project, page_name=page_name):
        rows.append({
            "route_id": route.route_id,
            "page": route.page,
            "instance_path": route.instance_path,
            "widget_id": route.widget_id,
            "effective_widget_id": (
                f"{route.instance_path.rsplit('/', 1)[-1]}/{route.widget_id}"
                if route.instance_path else route.widget_id
            ),
            "property": route.property,
            "target": route.target,
            "point": route.point,
            "port": route.port,
            "mode": route.mode,
            "transform": {key: [copy.deepcopy(item) for item in value] for key, value in route.transform.items()},
            "source": route.source,
            "component": route.component,
        })
    return rows
