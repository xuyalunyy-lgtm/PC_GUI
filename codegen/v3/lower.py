#!/usr/bin/env python3
"""Lower validated DSL into typed immutable Generator API v3 IR."""
from __future__ import annotations
from domain.component_props import visual_props

from domain.widget_content import widget_content
from domain.presentation import overlay_specs, palettes, theme_slots

import copy
from functools import lru_cache
from typing import Any

from domain.data_binding_graph import route_projection
from domain.data_contract import canonical_data_points, declared_commands, parse_binding

from codegen.names import CNameRegistry
from codegen.v3.page_cache import PageCache, fingerprint
from codegen.v3.capability import DEFAULT_REGISTRY, WidgetCapability, WidgetCapabilityRegistry
from codegen.v3.enums import (
    BindingKind,
    EventAction,
    EventKind,
    FlexAlign,
    FlexFlow,
    GridAlign,
    LayoutKind,
    StylePart,
    StyleState,
    ValueSource,
)
from codegen.v3.ir import ComponentIR, EventIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.types import (
    AutoSize,
    BindingRef,
    DataPointIR,
    Color,
    ContentSize,
    EventActionBack,
    EventActionCallback,
    EventActionCommand,
    EventActionNavigate,
    EventActionSet,
    EventActionShowHide,
    EventActionToggle,
    EventPayload,
    FlexLayout,
    GridCell,
    GridLayout,
    GridTrack,
    PercentSize,
    PixelSize,
    SizeExpr,
    StyleProp,
    frozen_map,
)
from domain.project import (
    normalize_project, ordered_widgets, project_default_font_size, project_named_fonts,
    selected_external_control_properties, widget_parent_id,
)
from domain.widget_schema import container_needs_visual_frame

_COLOR_STYLE_KEYS = frozenset({
    "bg_color", "text_color", "border_color", "outline_color", "shadow_color", "arc_color",
    "indicator_color", "knob_color", "bg_grad_color", "line_color",
})
_INT_STYLE_KEYS = frozenset({
    "border_width", "radius", "opa", "pad_all", "pad_top", "pad_bottom", "pad_left", "pad_right",
    "font_size", "text_letter_space", "text_line_space", "width", "height", "outline_width",
    "shadow_width", "shadow_ofs_x", "shadow_ofs_y", "shadow_spread",
})


def parse_size(value: Any, *, dsl_path: str = "") -> SizeExpr:
    if isinstance(value, bool):
        raise ValueError(f"size must not be a boolean at {dsl_path or 'size'}")
    if isinstance(value, (int, float)):
        return PixelSize(int(value))
    text = str(value or "").strip().lower()
    if text in {"content"}:
        return ContentSize()
    if text in {"auto", ""}:
        return AutoSize()
    if text.endswith("%"):
        try:
            return PercentSize(float(text[:-1]))
        except ValueError as exc:
            raise ValueError(f"invalid percent size at {dsl_path or 'size'}: {value!r}") from exc
    try:
        return PixelSize(int(float(text)))
    except ValueError as exc:
        raise ValueError(f"invalid size at {dsl_path or 'size'}: {value!r}") from exc


def _enum(enum_cls: type, raw: Any, *, dsl_path: str, default: Any | None = None):
    text = str(raw if raw is not None else (default.value if default is not None else "")).strip().lower()
    if not text and default is not None:
        return default
    try:
        return enum_cls(text)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_cls)
        raise ValueError(f"invalid {enum_cls.__name__} '{text}' at {dsl_path}; expected one of: {allowed}") from exc


def _style_value(name: str, raw: Any, *, dsl_path: str) -> int | str | Color | float:
    if name in _COLOR_STYLE_KEYS:
        if isinstance(raw, str) and raw.startswith("$"):
            return raw
        return Color.parse(str(raw), dsl_path=dsl_path)
    if name in _INT_STYLE_KEYS:
        try:
            return int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"style '{name}' expects int at {dsl_path}: {raw!r}") from exc
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, float)):
        return raw
    return str(raw)


def _style_props(widget: dict[str, Any], dsl_path: str, cap: WidgetCapability) -> tuple[StyleProp, ...]:
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    rules = []
    for index, entry in enumerate(widget.get("styles") or ()):
        if not isinstance(entry, dict):
            raise ValueError(f"styles[{index}] must be an object at {dsl_path}/styles/{index}")
        values = entry.get("props") if isinstance(entry.get("props"), dict) else {}
        rules.append((entry.get("part", "main"), entry.get("state", "default"), tuple(values.items())))
    return _lower_style_rules(dsl_path, cap, tuple(style.items()), tuple(rules))


@lru_cache(maxsize=2048)
def _lower_style_rules(dsl_path, cap, style, rules) -> tuple[StyleProp, ...]:
    """Cache immutable declarations; the key includes values, order, source path and capability."""
    props: list[StyleProp] = []
    for name, raw in style:
        # 兼容旧 DSL 的快捷颜色字段，同时在 IR 中统一成标准 bg_color + part。
        part = StylePart.INDICATOR if name == "indicator_color" else StylePart.KNOB if name == "knob_color" else StylePart.MAIN
        normalized_name = "bg_color" if name in {"indicator_color", "knob_color"} else str(name)
        if part not in cap.supported_parts:
            raise ValueError(f"widget '{cap.kind.value}' does not support style part '{part.value}' at {dsl_path}/style")
        prop_path = f"{dsl_path}/style/{name}"
        value = _style_value(normalized_name, raw, dsl_path=prop_path)
        props.append(StyleProp(normalized_name, value, part, StyleState.DEFAULT, ValueSource.STYLE, prop_path))
    for index, (raw_part, raw_state, rule_props) in enumerate(rules):
        rule_path = f"{dsl_path}/styles/{index}"
        part = _enum(StylePart, raw_part, dsl_path=f"{rule_path}/part", default=StylePart.MAIN)
        state = _enum(StyleState, raw_state, dsl_path=f"{rule_path}/state", default=StyleState.DEFAULT)
        if part not in cap.supported_parts:
            raise ValueError(
                f"widget '{cap.kind.value}' does not support style part '{part.value}' at {rule_path}"
            )
        for name, raw in rule_props:
            prop_path = f"{rule_path}/props/{name}"
            value = _style_value(name, raw, dsl_path=prop_path)
            props.append(StyleProp(name, value, part, state, ValueSource.STYLES_RULE, prop_path))
    # A local literal would otherwise outrank a later token style on the WASM
    # object. Keep the effective declaration for each exact selector/property.
    if rules:
        effective = {(p.part, p.state, p.name): p for p in props}
        return tuple(p for p in props if effective[p.part, p.state, p.name] is p)
    return tuple(props)


def _flex_layout(layout: dict[str, Any], dsl_path: str) -> FlexLayout:
    return FlexLayout(
        flow=_enum(FlexFlow, layout.get("flow", "row"), dsl_path=f"{dsl_path}/flow", default=FlexFlow.ROW),
        main_place=_enum(FlexAlign, layout.get("main_place", "start"), dsl_path=f"{dsl_path}/main_place", default=FlexAlign.START),
        cross_place=_enum(FlexAlign, layout.get("cross_place", "start"), dsl_path=f"{dsl_path}/cross_place", default=FlexAlign.START),
        track_place=_enum(FlexAlign, layout.get("track_place", "start"), dsl_path=f"{dsl_path}/track_place", default=FlexAlign.START),
        row_gap=int(layout.get("row_gap", 0) or 0),
        column_gap=int(layout.get("column_gap", 0) or 0),
        dsl_path=dsl_path,
    )


def _grid_track(raw: Any, *, dsl_path: str) -> GridTrack:
    if isinstance(raw, (int, float)):
        return GridTrack(kind="px", value=int(raw))
    text = str(raw or "").strip().lower()
    if text in {"content", "auto"}:
        return GridTrack(kind="content", value=1)
    if text == "fr":
        return GridTrack(kind="fr", value=1)
    if text.endswith("fr"):
        try:
            return GridTrack(kind="fr", value=max(1, int(float(text[:-2]) or 1)))
        except ValueError as exc:
            raise ValueError(f"invalid grid track at {dsl_path}: {raw!r}") from exc
    try:
        return GridTrack(kind="px", value=int(float(text)))
    except ValueError as exc:
        raise ValueError(f"invalid grid track at {dsl_path}: {raw!r}") from exc


def _grid_layout(layout: dict[str, Any], dsl_path: str) -> GridLayout:
    cols = layout.get("columns") or layout.get("col_dsc") or []
    rows = layout.get("rows") or layout.get("row_dsc") or []
    if not isinstance(cols, list) or not isinstance(rows, list):
        raise ValueError(f"grid layout columns/rows must be arrays at {dsl_path}")
    return GridLayout(
        columns=tuple(_grid_track(item, dsl_path=f"{dsl_path}/columns/{i}") for i, item in enumerate(cols)),
        rows=tuple(_grid_track(item, dsl_path=f"{dsl_path}/rows/{i}") for i, item in enumerate(rows)),
        column_gap=int(layout.get("column_gap", 0) or 0),
        row_gap=int(layout.get("row_gap", 0) or 0),
        dsl_path=dsl_path,
    )


def _layout(widget: dict[str, Any], dsl_path: str, cap: WidgetCapability) -> tuple[FlexLayout | GridLayout | None, LayoutKind]:
    layout = widget.get("layout")
    if not isinstance(layout, dict):
        return None, LayoutKind.ABSOLUTE
    layout_path = f"{dsl_path}/layout"
    kind = _enum(LayoutKind, layout.get("type", "absolute"), dsl_path=f"{layout_path}/type", default=LayoutKind.ABSOLUTE)
    if kind == LayoutKind.ABSOLUTE:
        return None, LayoutKind.ABSOLUTE
    if not cap.supports_layout:
        raise ValueError(f"widget '{cap.kind.value}' does not support layout at {layout_path}")
    if kind == LayoutKind.FLEX:
        return _flex_layout(layout, layout_path), LayoutKind.FLEX
    if kind == LayoutKind.GRID:
        return _grid_layout(layout, layout_path), LayoutKind.GRID
    raise ValueError(f"unsupported layout type at {layout_path}")


def _grid_cell(widget: dict[str, Any], dsl_path: str) -> GridCell | None:
    grid = widget.get("grid")
    if not isinstance(grid, dict):
        return None
    cell_path = f"{dsl_path}/grid"
    return GridCell(
        column=int(grid.get("column", 0)),
        row=int(grid.get("row", 0)),
        column_span=int(grid.get("column_span", 1)),
        row_span=int(grid.get("row_span", 1)),
        x_align=_enum(GridAlign, grid.get("x_align", "start"), dsl_path=f"{cell_path}/x_align", default=GridAlign.START),
        y_align=_enum(GridAlign, grid.get("y_align", "start"), dsl_path=f"{cell_path}/y_align", default=GridAlign.START),
        dsl_path=cell_path,
    )


def _event_payload(action: EventAction, event: dict[str, Any], *, dsl_path: str) -> EventPayload:
    if action == EventAction.NAVIGATE:
        page = str(event.get("page") or "").strip()
        if not page:
            raise ValueError(f"navigate event requires page at {dsl_path}")
        return EventActionNavigate(page=page, transition=event.get("transition", ""), duration_ms=event.get("duration_ms", 250))
    if action == EventAction.BACK:
        return EventActionBack()
    if action == EventAction.SET:
        target = str(event.get("target") or "").strip()
        # API v2 accepted an omitted property as an opacity update.  Preserve
        # that valid legacy DSL shape when lowering it into the typed v3 IR.
        prop = str(event.get("property") or "opa").strip()
        if not target or not prop:
            raise ValueError(f"set event requires target and property at {dsl_path}")
        return EventActionSet(target=target, property=prop, value=event.get("value"))
    if action == EventAction.TOGGLE:
        target = str(event.get("target") or "").strip()
        if not target:
            raise ValueError(f"toggle event requires target at {dsl_path}")
        return EventActionToggle(target=target)
    if action == EventAction.SHOW:
        target = str(event.get("target") or "").strip()
        if not target:
            raise ValueError(f"show event requires target at {dsl_path}")
        return EventActionShowHide(target=target, show=True)
    if action == EventAction.HIDE:
        target = str(event.get("target") or "").strip()
        if not target:
            raise ValueError(f"hide event requires target at {dsl_path}")
        return EventActionShowHide(target=target, show=False)
    if action == EventAction.CALLBACK:
        name = str(event.get("name") or "").strip()
        if not name:
            raise ValueError(f"callback event requires name at {dsl_path}")
        return EventActionCallback(name=name)
    if action == EventAction.COMMAND:
        command = str(event.get("command") or "").strip()
        if not command:
            raise ValueError(f"command event requires command at {dsl_path}")
        return EventActionCommand(command=command, payload=event.get("payload"))
    raise ValueError(f"unsupported event action at {dsl_path}")


def _events(widget: dict[str, Any], dsl_path: str, object_id: str, cap: WidgetCapability) -> tuple[EventIR, ...]:
    events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
    items: list[EventIR] = []
    for name, event in events.items():
        event_path = f"{dsl_path}/events/{name}"
        if not isinstance(event, dict):
            raise ValueError(f"event must be an object at {event_path}")
        kind = _enum(EventKind, name, dsl_path=event_path)
        if kind not in cap.supported_events:
            raise ValueError(
                f"widget '{cap.kind.value}' does not support event '{kind.value}' at {event_path}"
            )
        action = _enum(EventAction, event.get("action"), dsl_path=f"{event_path}/action")
        items.append(EventIR(
            kind=kind,
            action=action,
            payload=_event_payload(action, event, dsl_path=event_path),
            dsl_path=event_path,
            object_id=object_id,
        ))
    return tuple(items)


def _bindings(widget: dict[str, Any], dsl_path: str, cap: WidgetCapability, *, stable_keys: bool = False) -> tuple[BindingRef, ...]:
    binding = widget.get("binding") if isinstance(widget.get("binding"), dict) else {}
    items: list[BindingRef] = []
    for prop, raw_binding in binding.items():
        bind_path = f"{dsl_path}/binding/{prop}"
        kind = _enum(BindingKind, prop, dsl_path=bind_path)
        if kind not in cap.supported_bindings:
            raise ValueError(
                f"widget '{cap.kind.value}' does not support binding '{kind.value}' at {bind_path}"
            )
        parsed, issues = parse_binding(raw_binding, str(prop), dsl_path=bind_path)
        if parsed is None:
            message = issues[0].message if issues else f"invalid binding at {bind_path}"
            raise ValueError(message)
        # Component definitions expose a public port.  Use that port as the
        # stable setter key instead of leaking the child widget/property pair
        # into generated component APIs.  Direct page bindings retain the
        # endpoint key behaviour (API v4) and legacy API v3 output remains
        # unchanged.
        if parsed.port_id:
            endpoint_key = parsed.port_id
        else:
            endpoint_key = f"{str(widget.get('id') or '')}__{str(prop)}" if stable_keys else parsed.point_id
        items.append(BindingRef(
            kind=kind,
            key=endpoint_key,
            dsl_path=bind_path,
            mode=parsed.mode,
            transform=parsed.transform,
            legacy=parsed.legacy,
            point=parsed.point_id,
            port=parsed.port_id,
        ))
    external_properties = set(selected_external_control_properties(widget))
    if external_properties:
        existing = {item.kind for item in items}
        for kind in sorted(cap.supported_bindings, key=lambda item: item.value):
            if kind in existing or kind.value not in external_properties:
                continue
            items.append(BindingRef(
                kind=kind,
                key=str(widget.get("id") or ""),
                dsl_path=f"{dsl_path}/external_control/{kind.value}",
                mode="read",
                transform="identity",
            ))
    return tuple(items)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


_widget_nodes = PageCache(4096)


def _lower_widgets(
    widgets: list[dict[str, Any]],
    path_prefix: str,
    registry: CNameRegistry,
    caps: WidgetCapabilityRegistry,
    warnings: list[str],
    *,
    stable_keys: bool = False,
) -> tuple[WidgetIR, ...]:
    ordered = ordered_widgets(list(widgets))
    # Public widget IDs take precedence over synthesized labels and frames,
    # regardless of which one appears first in the user's display order.
    parent_ids: set[str] = set()
    identifiers: dict[str, str] = {}
    for widget in ordered:
        wid = str(widget.get("id") or "").strip()
        if not wid:
            raise ValueError(f"widget missing id at {path_prefix}/widgets")
        if parent_id := widget_parent_id(widget):
            parent_ids.add(parent_id)
        identifiers[wid] = registry.must_register(wid, owner_id=wid, dsl_path=f"{path_prefix}/widgets/{wid}")
    sibling_counters: dict[str | None, int] = {}
    result: list[WidgetIR] = []
    for widget in ordered:
        wid = str(widget["id"]).strip()
        dsl_path = f"{path_prefix}/widgets/{wid}"
        type_name = str(widget.get("type") or "").strip()
        cap = caps.require(type_name, dsl_path=f"{dsl_path}/type")
        parent_raw = widget_parent_id(widget)
        parent = parent_raw or None
        sibling_index = sibling_counters.get(parent, 0)
        sibling_counters[parent] = sibling_index + 1
        c_ident = identifiers[wid]

        for field in sorted(cap.editor_only_fields):
            if field in widget:
                warnings.append(f"editor-only field '{field}' ignored at {dsl_path}/{field}")

        needs_visual = cap.needs_visual_frame and container_needs_visual_frame(widget, wid in parent_ids)
        visual = (
            registry.register(f"{wid}__visual", owner_id=f"visual:{wid}", dsl_path=f"{dsl_path}/visual")
            if needs_visual else None
        )
        button_label = (
            registry.register(f"{wid}_label", owner_id=f"button_label:{wid}", dsl_path=f"{dsl_path}/button_label")
            if cap.needs_button_label and "text" in widget else None
        )
        arc_label = (
            registry.register(f"{wid}_label", owner_id=f"arc_label:{wid}", dsl_path=f"{dsl_path}/arc_label")
            if cap.needs_arc_label else None
        )
        def build_node():
            return _lower_node(widget, cap, dsl_path, c_ident, parent, sibling_index, visual, button_label, arc_label, stable_keys)

        if caps is DEFAULT_REGISTRY:
            # Register every name before reuse: a sibling can change an internal C
            # identifier even when this widget's own JSON is unchanged.
            key = (dsl_path, stable_keys, sibling_index, c_ident, visual, button_label, arc_label,
                   fingerprint(widget))
            result.append(_widget_nodes.get_or_build(key, build_node))
        else:
            result.append(build_node())
    return tuple(result)


def _lower_node(widget, cap, dsl_path, c_ident, parent, sibling_index, visual, button_label, arc_label, stable_keys):
    wid = str(widget["id"]).strip()
    layout, layout_kind = _layout(widget, dsl_path, cap)
    focus_order = _optional_int(widget.get("focus_order"))
    focusable = bool(widget["focusable"]) if "focusable" in widget else (cap.focusable_default or focus_order is not None)
    component_props = ()
    if cap.kind.value == "component":
        raw_props = widget.get("props") if isinstance(widget.get("props"), dict) else {}
        component_props = frozen_map({str(k): str(v) for k, v in raw_props.items()})
    return WidgetIR(
            dsl_path=dsl_path,
            object_id=wid,
            c_ident=c_ident,
            kind=cap.kind,
            parent_id=parent,
            sibling_index=sibling_index,
            x=parse_size(widget.get("x", 0), dsl_path=f"{dsl_path}/x"),
            y=parse_size(widget.get("y", 0), dsl_path=f"{dsl_path}/y"),
            width=parse_size(widget.get("width", 0), dsl_path=f"{dsl_path}/width"),
            height=parse_size(widget.get("height", 0), dsl_path=f"{dsl_path}/height"),
            style_props=_style_props(widget, dsl_path, cap),
            layout=layout,
            layout_kind=layout_kind,
            grid=_grid_cell(widget, dsl_path),
            events=_events(widget, dsl_path, wid, cap),
            bindings=_bindings(widget, dsl_path, cap, stable_keys=stable_keys),
            text=None if widget.get("text") is None else str(widget.get("text")),
            value=_optional_int(widget.get("value")),
            min_value=_optional_int(widget.get("min_value")),
            max_value=_optional_int(widget.get("max_value")),
            checked=None if "checked" not in widget else bool(widget.get("checked")),
            asset=None if widget.get("asset") is None else str(widget.get("asset")),
            image_align=None if widget.get("image_align") is None else str(widget.get("image_align")),
            image_scale=int(widget.get("image_scale", 256)),
            component_name=None if widget.get("component") is None else str(widget.get("component")),
            component_props=component_props,
            target=None if widget.get("target") is None else str(widget.get("target")),
            placeholder=None if widget.get("placeholder") is None else str(widget.get("placeholder")),
            scrollable=bool(widget.get("scrollable", False)),
            scroll_policy=tuple((k, widget[k]) for k in ("scroll_snap_x", "scroll_snap_y", "scrollbar_mode") if k in widget),
            focusable=focusable,
            focus_order=focus_order,
            visual_ident=visual,
            button_label_ident=button_label,
            arc_label_ident=arc_label,
            content=widget_content(widget),
            entry=(widget.get("animation") or {}).get("entry", ""),
            entry_ms=(widget.get("animation") or {}).get("duration_ms", 250),
            entry_delay_ms=int((widget.get("animation") or {}).get("delay_ms", 0)),
            entry_easing=str((widget.get("animation") or {}).get("easing", "ease_out")),
            value_ms=(widget.get("animation") or {}).get("value_ms", 0),
    )


def _runtime_limits(project: dict[str, Any], points: int = 0) -> tuple[int, int, int]:
    """Read bounded generated-runtime capacities from the data contract.

    Both the compact top-level form and ``data_contract.runtime`` are
    accepted so device projects can keep transport settings together without
    leaking them into page/component definitions.  Invalid values fall back
    to safe defaults; the DSL validator remains responsible for reporting
    contract errors elsewhere.

    The default event queue holds the snapshot an adapter sends when the UI
    subscribes, one event per data point (a ring of N slots holds N - 1).
    """
    contract = project.get("data_contract") if isinstance(project.get("data_contract"), dict) else {}
    runtime = contract.get("runtime") if isinstance(contract.get("runtime"), dict) else {}

    def read(name: str, default: int, lower: int, upper: int) -> int:
        raw = runtime.get(name, contract.get(name, default))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        return max(lower, min(upper, value))

    return (
        read("string_capacity", 256, 2, 65535),
        read("event_queue_capacity", max(32, min(4096, points + 1)), 2, 4096),
        # Commands in flight at once (confirmed ones wait for their acknowledgement).
        read("command_queue_capacity", 8, 2, 4096),
    )


def _control_text_capacity(project: dict[str, Any], string_capacity: int) -> int:
    """control_text_capacity, else the data contract's string capacity; 16..4096 bytes."""
    raw = project.get("control_text_capacity")
    if raw is None and isinstance(project.get("data_contract"), dict):
        raw = (project["data_contract"].get("runtime") or {}).get("string_capacity")
    try:
        return max(16, min(4096, int(raw))) if raw is not None else string_capacity
    except (TypeError, ValueError):
        return string_capacity


_widget_scopes = PageCache()


def _lower_scope(scope, path, caps, warnings, stable_keys):
    raw = scope.get("widgets") or []
    # Only data binding endpoint keys differ between v3 preview and v4 firmware.
    stable_keys = stable_keys and any(w.get("binding") for w in raw)
    if caps is not DEFAULT_REGISTRY:
        return _lower_widgets(raw, path, CNameRegistry(), caps, warnings, stable_keys=stable_keys)

    def build():
        local_warnings = []
        widgets = _lower_widgets(raw, path, CNameRegistry(), caps, local_warnings, stable_keys=stable_keys)
        return widgets, tuple(local_warnings)

    widgets, messages = _widget_scopes.get_or_build((path, stable_keys, fingerprint(raw)), build)
    warnings.extend(messages)
    return widgets


def lower_project(
    spec: dict[str, Any],
    *,
    generator_api_version: int = 3,
    registry: WidgetCapabilityRegistry | None = None,
    preview_page: str | None = None,
) -> ProjectIR:
    """Lower DSL into typed IR; a preview can omit inactive pages' widget trees."""
    if generator_api_version not in {3, 4}:
        raise ValueError(f"codegen.v3.lower_project only supports generator_api_version=3 or 4, got {generator_api_version}")
    project = normalize_project(spec, copy_data=False)
    caps = registry or DEFAULT_REGISTRY
    warnings: list[str] = []
    name_registry = CNameRegistry()
    # Page enum names and generated filenames are case-insensitive. Reject
    # conflicts before writing any page sources, including through the v2 adapter.
    for key, label in (("pages", "页面"), ("components", "组件")):
        seen: dict[str, str] = {}
        for scope in project.get(key, ()):
            name = str(scope.get("name"))
            previous = seen.setdefault(name.upper(), name)
            if previous != name:
                token = "UI_PAGE_ID_" if key == "pages" else "UI_COMPONENT_"
                raise ValueError(f"{label}名折叠后冲突：{previous!r} 与 {name!r} 均生成 {token}{name.upper()}")
    screen_dict = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    project_style = project.get("style") if isinstance(project.get("style"), dict) else {}
    pages: list[PageIR] = []
    for page_index, page in enumerate(project.get("pages") or []):
        name = str(page.get("name"))
        dsl_path = f"/pages/{page_index}"
        page_ident = name_registry.must_register(f"page_{name}", owner_id=f"page:{name}", dsl_path=dsl_path)
        widgets = ()
        if preview_page is None or name == preview_page:
            widgets = _lower_scope(page, dsl_path, caps, warnings, generator_api_version >= 4)
        callbacks = sorted({
            event.payload.name
            for widget in widgets
            for event in widget.events
            if event.action == EventAction.CALLBACK and isinstance(event.payload, EventActionCallback)
        })
        page_style = page.get("style") if isinstance(page.get("style"), dict) else {}
        raw_bg = page_style.get("bg_color") or project_style.get("bg_color") or screen_dict.get("bg_color")
        bg_color = _style_value("bg_color", raw_bg, dsl_path=f"{dsl_path}/style/bg_color") if raw_bg else None
        pages.append(PageIR(
            dsl_path=dsl_path,
            name=name,
            c_ident=page_ident,
            widgets=widgets,
            callback_names=tuple(callbacks),
            bg_color=bg_color,
            timelines=tuple(page.get("timelines", ())),
        ))
    components: list[ComponentIR] = []
    for comp_index, component in enumerate(project.get("components") or []):
        name = str(component.get("name"))
        dsl_path = f"/components/{comp_index}"
        c_ident = name_registry.must_register(f"comp_{name}", owner_id=f"comp:{name}", dsl_path=dsl_path)
        props = component.get("props") if isinstance(component.get("props"), dict) else {}
        raw_ports = component.get("data_ports") if isinstance(component.get("data_ports"), list) else []
        data_ports = tuple(
            {
                **{str(key): copy.deepcopy(value) for key, value in item.items()
                   if str(key) in {"id", "name", "kind", "type", "direction", "default"}},
                "id": str(item.get("id") or ""),
                "type": str(item.get("type") or "string"),
                "direction": str(item.get("direction") or "inout"),
                "kind": str(item.get("kind") or "state"),
            }
            for item in raw_ports if isinstance(item, dict) and item.get("id")
        )
        components.append(ComponentIR(
            dsl_path=dsl_path,
            name=name,
            c_ident=c_ident,
            width=int(component.get("width") or 0),
            height=int(component.get("height") or 0),
            props=frozen_map({str(k): str(v) for k, v in props.items()}),
            widgets=_lower_scope(component, dsl_path, caps, warnings, generator_api_version >= 4),
            data_ports=data_ports,
            plain_root=bool(component.get("plain_root")),
            visual_props=visual_props(component),
        ))
    if not pages:
        raise ValueError("project requires at least one page")
    screen = project.get("screen") if isinstance(project.get("screen"), dict) else {}
    translations_raw = project.get("translations") or {}
    translations = tuple(
        (str(locale), frozen_map(entries if isinstance(entries, dict) else {}))
        for locale, entries in translations_raw.items()
    )
    commands, command_issues = declared_commands(project)
    if command_issues:
        raise ValueError(command_issues[0].message)
    # Both contract views walk the complete widget graph. Projects without
    # bindings still carry their declared points, but need no route expansion.
    binding_project = project
    if not any(w.get("binding") for scope in (*project["pages"], *project.get("components", ()))
               for w in scope.get("widgets", ())):
        binding_project = {**project, "pages": [], "components": []}
    data_points = canonical_data_points(binding_project)
    string_capacity, event_queue_capacity, command_queue_capacity = _runtime_limits(project, len(data_points))
    return ProjectIR(
        image_format=project.get("image_format", "ARGB8888"),
        image_formats=frozen_map(project.get("image_formats") or {}),
        default_font_size=project_default_font_size(project),
        named_font_ids=tuple(sorted(project_named_fonts(project))),
        palettes=palettes(project), theme_slots=tuple(theme_slots(project)) if project.get("design_tokens") else (),
        overlays=overlay_specs(project) if project.get("overlays") else (),
        project=str(project.get("project") or project.get("initial_page") or "ui_project"),
        framework=str(project.get("framework") or "lvgl"),
        lvgl_version=str(project.get("lvgl_version") or "9"),
        screen_width=int(screen.get("width") or 320),
        screen_height=int(screen.get("height") or 240),
        initial_page=str(project.get("initial_page") or pages[0].name),
        pages=tuple(pages),
        components=tuple(components),
        model=frozen_map({str(k): str(v) for k, v in (project.get("model") or {}).items()}),
        translations=translations,
        data_points=tuple(
            DataPointIR(
                point_id=point.point_id,
                value_type=point.value_type,
                access=point.access,
                update=point.update,
                ownership=point.ownership,
                default=point.default,
                unit=point.unit,
                description=point.description,
                declared=point.declared,
                subscription=point.subscription,
                interval_ms=point.interval_ms,
            )
            for point in data_points
        ),
        generator_api_version=generator_api_version,
        warnings=tuple(warnings),
        binding_routes=tuple(route_projection(binding_project)),
        commands=tuple({
            "id": item.command_id,
            "payload_type": item.payload_type,
            "requires_confirmation": item.requires_confirmation,
            "timeout_ms": item.timeout_ms,
            "description": item.description,
            "result_type": item.result_type,
        } for item in commands),
        string_capacity=string_capacity,
        control_text_capacity=_control_text_capacity(project, string_capacity),
        event_queue_capacity=event_queue_capacity,
        command_queue_capacity=command_queue_capacity,
    )
