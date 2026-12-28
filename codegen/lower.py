#!/usr/bin/env python3
"""Lower validated DSL into ProjectIR via the unified typed v3 IR lowerer.

v2 preserves its public C API surface (``ui_page_<name>_t``, ``ui_router_t``,
``ui_controls.h``) while delegating all widget, style, layout, event, binding,
and presentation lowering to ``codegen.v3.lower.lower_project`` so there is a
single source of truth for IR normalization across v2/v3/v4.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from codegen.i18n import has_locale_binding
from codegen.ir import (
    AutoSize,
    BindingIR,
    ComponentIR,
    ContentSize,
    EventIR,
    GridCellIR,
    LayoutIR,
    PageIR,
    PercentSize,
    PixelSize,
    ProjectIR,
    SizeExpr,
    StyleIR,
    StyleRuleIR,
    WidgetIR,
)
from codegen.v3.enums import EventAction, LayoutKind, StylePart, StyleState
from codegen.v3.ir import (
    ComponentIR as V3ComponentIR,
    EventIR as V3EventIR,
    PageIR as V3PageIR,
    ProjectIR as V3ProjectIR,
    WidgetIR as V3WidgetIR,
)
from codegen.v3.lower import lower_project as lower_v3_project, parse_size as _v3_parse_size
from codegen.v3.types import (
    AutoSize as V3AutoSize,
    Color as V3Color,
    ContentSize as V3ContentSize,
    EventActionCallback,
    EventActionCommand,
    EventActionNavigate,
    EventActionSet,
    EventActionShowHide,
    EventActionToggle,
    FlexLayout as V3FlexLayout,
    GridCell as V3GridCell,
    GridLayout as V3GridLayout,
    GridTrack as V3GridTrack,
    PercentSize as V3PercentSize,
    PixelSize as V3PixelSize,
    SizeExpr as V3SizeExpr,
    StyleProp as V3StyleProp,
)
from domain.identifiers import image_safe_identifiers


def _adapt_size(size: V3SizeExpr) -> SizeExpr:
    if isinstance(size, V3PixelSize):
        return PixelSize(size.value)
    if isinstance(size, V3PercentSize):
        return PercentSize(size.value)
    if isinstance(size, V3ContentSize):
        return ContentSize()
    return AutoSize()


def parse_size(value: Any) -> SizeExpr:
    return _adapt_size(_v3_parse_size(value))


def _style_value(prop: V3StyleProp) -> Any:
    if isinstance(prop.value, V3Color):
        return f"#{prop.value.rgb:06X}"
    return prop.value


def _adapt_style(style_props: tuple[V3StyleProp, ...], dsl_path: str) -> StyleIR | None:
    if not style_props:
        return None
    default_props: dict[str, Any] = {}
    rule_order: list[tuple[str, str]] = []
    rule_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for prop in style_props:
        if prop.part == StylePart.MAIN and prop.state == StyleState.DEFAULT:
            default_props[prop.name] = _style_value(prop)
        else:
            key = (prop.part.value, prop.state.value)
            if key not in rule_buckets:
                rule_order.append(key)
                rule_buckets[key] = {}
            rule_buckets[key][prop.name] = _style_value(prop)
    rules = tuple(
        StyleRuleIR(
            part=part,
            state=state,
            props=rule_buckets[(part, state)],
            dsl_path=f"{dsl_path}/styles/{index}",
        )
        for index, (part, state) in enumerate(rule_order)
    )
    return StyleIR(props=default_props, rules=rules, dsl_path=f"{dsl_path}/style")


def _format_grid_track(track: V3GridTrack) -> str:
    if track.kind == "content":
        return "content"
    if track.kind == "fr":
        return f"{track.value}fr"
    return str(track.value)


def _adapt_layout(widget: V3WidgetIR) -> LayoutIR | None:
    if widget.layout is None or widget.layout_kind == LayoutKind.ABSOLUTE:
        return None
    if isinstance(widget.layout, V3FlexLayout):
        props: dict[str, Any] = {
            "type": "flex",
            "flow": widget.layout.flow.value,
            "main_place": widget.layout.main_place.value,
            "cross_place": widget.layout.cross_place.value,
            "track_place": widget.layout.track_place.value,
        }
        if widget.layout.row_gap:
            props["row_gap"] = widget.layout.row_gap
        if widget.layout.column_gap:
            props["column_gap"] = widget.layout.column_gap
        return LayoutIR(type="flex", props=props, dsl_path=widget.layout.dsl_path)
    if isinstance(widget.layout, V3GridLayout):
        props = {
            "type": "grid",
            "columns": [_format_grid_track(t) for t in widget.layout.columns],
            "rows": [_format_grid_track(t) for t in widget.layout.rows],
        }
        if widget.layout.row_gap:
            props["row_gap"] = widget.layout.row_gap
        if widget.layout.column_gap:
            props["column_gap"] = widget.layout.column_gap
        return LayoutIR(type="grid", props=props, dsl_path=widget.layout.dsl_path)
    return None


def _adapt_grid_cell(cell: V3GridCell | None) -> GridCellIR | None:
    if cell is None:
        return None
    return GridCellIR(
        column=cell.column,
        row=cell.row,
        column_span=cell.column_span,
        row_span=cell.row_span,
        x_align=cell.x_align.value,
        y_align=cell.y_align.value,
        dsl_path=cell.dsl_path,
    )


def _adapt_event(event: V3EventIR) -> EventIR:
    payload: dict[str, Any] = {}
    ep = event.payload
    if isinstance(ep, EventActionNavigate):
        payload["page"] = ep.page
        if ep.transition:
            payload["transition"] = ep.transition
        if ep.duration_ms != 250:
            payload["duration_ms"] = ep.duration_ms
    elif isinstance(ep, EventActionSet):
        payload["target"] = ep.target
        payload["property"] = ep.property
        if ep.value is not None:
            payload["value"] = ep.value
    elif isinstance(ep, EventActionToggle):
        payload["target"] = ep.target
    elif isinstance(ep, EventActionShowHide):
        payload["target"] = ep.target
    elif isinstance(ep, EventActionCallback):
        payload["name"] = ep.name
    elif isinstance(ep, EventActionCommand):
        payload["command"] = ep.command
        if ep.payload is not None:
            payload["payload"] = ep.payload
    return EventIR(
        name=event.kind.value,
        action=event.action.value,
        payload=payload,
        dsl_path=event.dsl_path,
    )


def _adapt_widget(w: V3WidgetIR) -> WidgetIR:
    props: dict[str, Any] = {}
    if w.text is not None:
        props["text"] = w.text
    if w.value is not None:
        props["value"] = w.value
    if w.min_value is not None:
        props["min_value"] = w.min_value
    if w.max_value is not None:
        props["max_value"] = w.max_value
    if w.checked is not None:
        props["checked"] = w.checked
    if w.asset is not None:
        props["asset"] = w.asset
    if w.image_align is not None:
        props["image_align"] = w.image_align
    if w.image_scale != 256:
        props["image_scale"] = w.image_scale
    if w.component_name is not None:
        props["component"] = w.component_name
    if w.component_props:
        props["props"] = dict(w.component_props)
    if w.target is not None:
        props["target"] = w.target
    if w.placeholder is not None:
        props["placeholder"] = w.placeholder
    if w.scrollable:
        props["scrollable"] = True
    props["focusable"] = w.focusable
    if w.focus_order is not None:
        props["focus_order"] = w.focus_order
    if w.entry or w.value_ms:
        anim: dict[str, Any] = {}
        if w.entry:
            anim["entry"] = w.entry
            anim["duration_ms"] = w.entry_ms
            if w.entry_delay_ms:
                anim["delay_ms"] = w.entry_delay_ms
            if w.entry_easing and w.entry_easing != "ease_out":
                anim["easing"] = w.entry_easing
        if w.value_ms:
            anim["value_ms"] = w.value_ms
        props["animation"] = anim
    for policy_key, policy_val in w.scroll_policy:
        props[policy_key] = policy_val

    bindings = tuple(
        BindingIR(prop=b.kind.value, key=b.key, dsl_path=b.dsl_path)
        for b in w.bindings
    )
    return WidgetIR(
        dsl_path=w.dsl_path,
        user_id=w.object_id,
        c_ident=w.c_ident,
        type=w.kind.value,
        parent_id=w.parent_id,
        sibling_index=w.sibling_index,
        x=_adapt_size(w.x),
        y=_adapt_size(w.y),
        width=_adapt_size(w.width),
        height=_adapt_size(w.height),
        style=_adapt_style(w.style_props, w.dsl_path),
        layout=_adapt_layout(w),
        grid=_adapt_grid_cell(w.grid),
        events=tuple(_adapt_event(e) for e in w.events),
        bindings=bindings,
        props=props,
        needs_visual_frame=w.visual_ident is not None,
        needs_button_label=w.button_label_ident is not None,
        needs_arc_label=w.arc_label_ident is not None,
        visual_ident=w.visual_ident,
        button_label_ident=w.button_label_ident,
        arc_label_ident=w.arc_label_ident,
        content=w.content,
    )


def _adapt_page(page: V3PageIR, *, localized: bool) -> PageIR:
    bg = f"#{page.bg_color.rgb:06X}" if isinstance(page.bg_color, V3Color) else (str(page.bg_color) if page.bg_color else None)
    widgets = tuple(_adapt_widget(w) for w in page.widgets)
    # Only v2 puts widget pointers beside page metadata. Do not rename valid
    # component fields or the separate widgets struct in v3/v4.
    reserved = {"identity", "initialized", "restoring_runtime_state"}
    if localized and any(has_locale_binding(w) for w in widgets):
        reserved.add("locale_overrides")
    if any(w.c_ident in reserved for w in widgets):
        names = (name for w in widgets for name in (
            w.c_ident, w.visual_ident, w.button_label_ident, w.arc_label_ident
        ) if name)
        aliases = image_safe_identifiers(names, (), reserved=reserved)
        widgets = tuple(replace(w, c_ident=aliases[w.c_ident]) if w.c_ident in aliases else w for w in widgets)
    return PageIR(
        dsl_path=page.dsl_path,
        name=page.name,
        c_ident=page.c_ident,
        widgets=widgets,
        callback_names=page.callback_names,
        bg_color=bg,
        timelines=page.timelines,
    )


def _adapt_component(comp: V3ComponentIR) -> ComponentIR:
    return ComponentIR(
        dsl_path=comp.dsl_path,
        name=comp.name,
        c_ident=comp.c_ident,
        width=comp.width,
        height=comp.height,
        props=dict(comp.props),
        widgets=tuple(_adapt_widget(w) for w in comp.widgets),
        plain_root=comp.plain_root,
        visual_props=comp.visual_props,
    )


def lower_project(spec: dict[str, Any], *, generator_api_version: int = 2) -> ProjectIR:
    v3: V3ProjectIR = lower_v3_project(spec, generator_api_version=3)
    text_cap = v3.control_text_capacity
    return ProjectIR(
        project=v3.project,
        framework=v3.framework,
        lvgl_version=v3.lvgl_version,
        screen_width=v3.screen_width,
        screen_height=v3.screen_height,
        initial_page=v3.initial_page,
        pages=tuple(_adapt_page(p, localized=bool(v3.translations)) for p in v3.pages),
        components=tuple(_adapt_component(c) for c in v3.components),
        model=dict(v3.model),
        translations={lang: dict(entries) for lang, entries in v3.translations},
        generator_api_version=generator_api_version,
        palettes=v3.palettes,
        theme_slots=v3.theme_slots,
        overlays=v3.overlays,
        control_text_capacity=text_cap,
        default_font_size=v3.default_font_size,
        named_font_ids=v3.named_font_ids,
    )
