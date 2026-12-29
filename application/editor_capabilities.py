#!/usr/bin/env python3
"""编辑器统一能力查询：WASM / Generator v2 / v3 支持矩阵。"""
from __future__ import annotations

from domain.generation import capability_backend

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import WidgetKind
from domain.project import EVENT_CODES, STYLE_PROPERTIES, WIDGET_TYPES


CAPABILITY_CATALOG_VERSION = 3

Backend = Literal["wasm", "v2", "v3"]
Support = Literal["supported", "unsupported", "editor_only", "partial"]


@dataclass(frozen=True)
class PropertyCapability:
    name: str
    value_type: str
    default: Any = None
    allowed: tuple[Any, ...] = ()
    wasm: Support = "supported"
    v2: Support = "supported"
    v3: Support = "supported"
    reason: str = ""

    def status_for(self, backend: Backend) -> Support:
        return getattr(self, backend)

    def editable_for(self, *backends: Backend) -> bool:
        return all(self.status_for(b) == "supported" for b in backends)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["allowed"] = list(self.allowed)
        return data


@dataclass(frozen=True)
class WidgetTypeCapability:
    type: str
    wasm: Support = "supported"
    v2: Support = "supported"
    v3: Support = "supported"
    properties: tuple[PropertyCapability, ...] = ()
    events: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    layout: tuple[str, ...] = ()
    style_parts: tuple[str, ...] = ()
    allows_children: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "wasm": self.wasm,
            "v2": self.v2,
            "v3": self.v3,
            "properties": [item.to_dict() for item in self.properties],
            "events": list(self.events),
            "actions": list(self.actions),
            "layout": list(self.layout),
            "style_parts": list(self.style_parts),
            "allows_children": self.allows_children,
        }


# 编辑器元数据：保留但不作为生成错误。
EDITOR_ONLY_FIELDS = frozenset({"locked", "agent_notes", "simulator_data"})

# 本轮属性面板覆盖的字段（与 WASM∩当前生成器共同支持的交集用于可编辑）。
_COMMON_GEOMETRY = (
    PropertyCapability("x", "number", 0),
    PropertyCapability("y", "number", 0),
    PropertyCapability("width", "size", 100),
    PropertyCapability("height", "size", 40),
)
_COMMON_STYLE = (
    PropertyCapability("bg_color", "color"),
    PropertyCapability("text_color", "color"),
    PropertyCapability("border_color", "color"),
    PropertyCapability("border_width", "number", 0),
    PropertyCapability("radius", "number", 0),
    PropertyCapability("opa", "number", 255),
    PropertyCapability("font_size", "number", 14),
    PropertyCapability("font_family", "enum", "cjk", ("cjk", "latin")),
    PropertyCapability("font_id", "string", ""),
)
_COMMON_FLAGS = (
    PropertyCapability("visible", "bool", True),
    PropertyCapability("locked", "bool", False, wasm="editor_only", v2="editor_only", v3="editor_only", reason="仅编辑器元数据"),
)

_TEXT_TYPES = frozenset({"label", "button", "checkbox", "dropdown", "roller", "textarea", "tabview", "table", "arc"})
_RANGE_TYPES = frozenset({"slider", "bar", "arc", "spinbox"})
_CHECKED_TYPES = frozenset({"switch", "checkbox", "led"})
_CONTAINER_TYPES = frozenset({"container", "custom_container", "list", "tabview", "tileview"})
_TEXT_STYLE_TYPES = _TEXT_TYPES | _CONTAINER_TYPES | {"keyboard", "table", "scale", "meter", "component", "spangroup", "spinbox"}

_V2_WIDGETS = frozenset(WIDGET_TYPES)
_ACTION_DEFAULT = ("navigate", "back", "toggle", "show", "hide", "set", "callback")


def _support_from_registry(type_name: str) -> tuple[Support, Support, Support, bool, tuple[str, ...], tuple[str, ...]]:
    try:
        kind = WidgetKind(type_name)
        cap = DEFAULT_REGISTRY.get(kind)
    except (ValueError, KeyError):
        return "unsupported", "unsupported", "unsupported", False, (), ()
    wasm: Support = "supported" if cap.preview_opcodes else "unsupported"
    v3: Support = "supported"
    v2: Support = "supported" if type_name in _V2_WIDGETS else "unsupported"
    parts = tuple(sorted(p.value for p in cap.supported_parts))
    events = tuple(sorted(e.value for e in cap.supported_events))
    return wasm, v2, v3, bool(cap.allows_children or cap.supports_layout), parts, events


def _properties_for(type_name: str, style_parts: tuple[str, ...]) -> tuple[PropertyCapability, ...]:
    props: list[PropertyCapability] = [
        PropertyCapability("id", "string"),
        PropertyCapability("type", "string"),
        PropertyCapability("parent", "string", ""),
        *_COMMON_GEOMETRY,
        *_COMMON_STYLE,
        *_COMMON_FLAGS,
        PropertyCapability("bg_grad_color", "color"),
        PropertyCapability("bg_grad_dir", "enum", "none", ("none", "ver", "hor")),
        PropertyCapability("scroll_snap_x", "enum", "none", ("none", "start", "end", "center")),
        PropertyCapability("scroll_snap_y", "enum", "none", ("none", "start", "end", "center")),
        PropertyCapability("scrollbar_mode", "enum", "auto", ("off", "on", "active", "auto")),
    ]
    if type_name == "spinbox":
        props.extend(PropertyCapability(k, "number", v) for k, v in (("digits", 4), ("separator", 0), ("step", 1)))
    if type_name == "line":
        props.extend((PropertyCapability("points", "array"), PropertyCapability("line_color", "color"),
                      PropertyCapability("line_width", "number")))
    if type_name == "spangroup":
        props.append(PropertyCapability("spans", "array"))
    for part in ("indicator", "knob"):
        if part in style_parts:
            props.append(PropertyCapability(f"{part}_color", "color"))
    if type_name in _TEXT_TYPES:
        props.append(PropertyCapability("text", "string", ""))
    if type_name == "chart":
        props.append(PropertyCapability("samples", "array"))
    if type_name in _RANGE_TYPES:
        props.extend((
            PropertyCapability("min_value", "number", 0),
            PropertyCapability("max_value", "number", 100),
            PropertyCapability("value", "number", 0),
        ))
    if type_name in _CHECKED_TYPES:
        props.append(PropertyCapability("checked", "bool", False))
    if type_name == "image":
        props.extend((
            PropertyCapability("asset", "string", ""),
            PropertyCapability("image_align", "enum", "contain", ("contain", "stretch", "cover", "center")),
        ))
    if type_name == "keyboard":
        props.append(PropertyCapability("target", "string", ""))
    if type_name == "component":
        props.append(PropertyCapability("component", "string", ""))
    if type_name in _CONTAINER_TYPES or type_name == "custom_container":
        props.append(PropertyCapability("layout", "object", None))
    return tuple(props)


def build_widget_capability(type_name: str) -> WidgetTypeCapability:
    wasm, v2, v3, allows_children, style_parts, registry_events = _support_from_registry(type_name)
    layout = ("absolute", "flex", "grid") if allows_children or type_name in _CONTAINER_TYPES else ("absolute",)
    events = registry_events
    if type_name in {"spinner", "led"}:
        events = ()
    elif not events and type_name in _V2_WIDGETS:
        # 注册表无事件定义时不回退到虚假全集。
        events = ()
    return WidgetTypeCapability(
        type=type_name,
        wasm=wasm,
        v2=v2,
        v3=v3,
        properties=_properties_for(type_name, style_parts),
        events=events,
        actions=_ACTION_DEFAULT if events else (),
        layout=layout,
        style_parts=style_parts or ("main",),
        allows_children=allows_children,
    )


def build_capability_catalog() -> dict[str, Any]:
    widgets = {name: build_widget_capability(name).to_dict() for name in sorted(WIDGET_TYPES)}
    return {
        "version": CAPABILITY_CATALOG_VERSION,
        "style_properties": sorted(STYLE_PROPERTIES),
        "event_codes": sorted(EVENT_CODES),
        "editor_only_fields": sorted(EDITOR_ONLY_FIELDS),
        "widgets": widgets,
    }


_CATALOG_CACHE: dict[str, Any] | None = None
_PROP_SUPPORT_CACHE: dict[tuple[int, str, str, str], dict[str, Any]] = {}
_EDITABLE_NAMES_CACHE: dict[tuple[int, str, str], frozenset[str]] = {}
_KNOWN_PROPS_CACHE: dict[tuple[int, str], frozenset[str]] = {}


def get_capability_catalog() -> dict[str, Any]:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None or int((_CATALOG_CACHE or {}).get("version") or 0) != CAPABILITY_CATALOG_VERSION:
        _CATALOG_CACHE = build_capability_catalog()
        _PROP_SUPPORT_CACHE.clear()
        _EDITABLE_NAMES_CACHE.clear()
        _KNOWN_PROPS_CACHE.clear()
    return _CATALOG_CACHE


def widget_capability(type_name: str) -> dict[str, Any]:
    catalog = get_capability_catalog()
    widgets = catalog["widgets"]
    if type_name in widgets:
        return widgets[type_name]
    return build_widget_capability(type_name).to_dict()


def known_property_names(type_name: str) -> frozenset[str]:
    get_capability_catalog()
    key = (CAPABILITY_CATALOG_VERSION, type_name)
    cached = _KNOWN_PROPS_CACHE.get(key)
    if cached is not None:
        return cached
    cap = widget_capability(type_name)
    names = frozenset(str(p.get("name")) for p in (cap.get("properties") or []))
    _KNOWN_PROPS_CACHE[key] = names
    return names


def editable_property_names(type_name: str, *, generator: str = "v2") -> set[str]:
    """WASM 与当前生成器共同支持的可编辑属性（含编辑器元数据）。"""
    get_capability_catalog()
    backend: Backend = capability_backend(generator)
    key = (CAPABILITY_CATALOG_VERSION, type_name, backend)
    cached = _EDITABLE_NAMES_CACHE.get(key)
    if cached is not None:
        return set(cached)
    cap = widget_capability(type_name)
    names: set[str] = set()
    for prop in cap.get("properties") or []:
        wasm = prop.get("wasm")
        gen = prop.get(backend)
        if gen == "editor_only" or (wasm == "supported" and gen == "supported"):
            names.add(str(prop["name"]))
    if type_name not in _TEXT_STYLE_TYPES:
        names.difference_update({"text_color", "font_size", "font_family", "font_id"})
    frozen = frozenset(names)
    _EDITABLE_NAMES_CACHE[key] = frozen
    return set(frozen)


def property_support(
    type_name: str,
    prop_name: str,
    *,
    generator: str = "v2",
    backend: Backend | None = None,
) -> dict[str, Any]:
    get_capability_catalog()
    resolved_backend: Backend = backend if backend is not None else capability_backend(generator)
    key = (CAPABILITY_CATALOG_VERSION, type_name, prop_name, resolved_backend)
    cached = _PROP_SUPPORT_CACHE.get(key)
    if cached is not None:
        return cached
    for prop in widget_capability(type_name).get("properties") or []:
        if prop.get("name") == prop_name:
            editor_only = prop.get(resolved_backend) == "editor_only" or prop_name in EDITOR_ONLY_FIELDS
            supported = prop.get("wasm") == "supported" and prop.get(resolved_backend) == "supported"
            result = {
                "name": prop_name,
                "wasm": prop.get("wasm"),
                "generator": prop.get(resolved_backend),
                "editable": supported or editor_only,
                "editor_only": editor_only,
                "reason": prop.get("reason") or "",
            }
            _PROP_SUPPORT_CACHE[key] = result
            return result
    if prop_name in EDITOR_ONLY_FIELDS:
        result = {
            "name": prop_name,
            "wasm": "editor_only",
            "generator": "editor_only",
            "editable": True,
            "editor_only": True,
            "reason": "仅编辑器元数据",
        }
        _PROP_SUPPORT_CACHE[key] = result
        return result
    result = {
        "name": prop_name,
        "wasm": "unsupported",
        "generator": "unsupported",
        "editable": False,
        "editor_only": False,
        "reason": f"当前能力目录未声明属性 {prop_name}",
    }
    _PROP_SUPPORT_CACHE[key] = result
    return result
