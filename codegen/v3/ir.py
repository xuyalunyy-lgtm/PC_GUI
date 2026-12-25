#!/usr/bin/env python3
"""Typed immutable Project IR for Generator API v3."""
from __future__ import annotations
from domain.component_props import VisualProp

from domain.widget_content import WidgetContent

from dataclasses import dataclass, field
from typing import Any

from codegen.v3.enums import (
    BindingKind,
    EventAction,
    EventKind,
    LayoutKind,
    StylePart,
    StyleState,
    WidgetKind,
)
from codegen.v3.types import (
    BindingRef,
    Color,
    DataPointIR,
    EventPayload,
    FlexLayout,
    GridCell,
    GridLayout,
    SizeExpr,
    StyleProp,
)


@dataclass(frozen=True)
class EventIR:
    kind: EventKind
    action: EventAction
    payload: EventPayload
    dsl_path: str
    object_id: str


@dataclass(frozen=True)
class WidgetIR:
    dsl_path: str
    object_id: str
    c_ident: str
    kind: WidgetKind
    parent_id: str | None
    sibling_index: int
    x: SizeExpr
    y: SizeExpr
    width: SizeExpr
    height: SizeExpr
    style_props: tuple[StyleProp, ...]
    layout: FlexLayout | GridLayout | None
    layout_kind: LayoutKind
    grid: GridCell | None
    events: tuple[EventIR, ...]
    bindings: tuple[BindingRef, ...]
    text: str | None
    value: int | None
    min_value: int | None
    max_value: int | None
    checked: bool | None
    asset: str | None
    image_align: str | None
    component_name: str | None
    component_props: tuple[tuple[str, str], ...]
    target: str | None
    placeholder: str | None
    scrollable: bool
    focusable: bool
    focus_order: int | None
    visual_ident: str | None
    button_label_ident: str | None
    arc_label_ident: str | None
    image_scale: int = 256
    content: WidgetContent | None = None
    entry: str = ""
    entry_ms: int = 250
    entry_delay_ms: int = 0
    entry_easing: str = "ease_out"
    value_ms: int = 0
    scroll_policy: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ComponentIR:
    dsl_path: str
    name: str
    c_ident: str
    width: int
    height: int
    props: tuple[tuple[str, str], ...]
    widgets: tuple[WidgetIR, ...]
    # Public component ports are metadata for the Binding Runtime.  Keeping
    # them on the typed IR lets emitters expose a stable port vocabulary while
    # device point IDs remain exclusively in the generated route table.
    data_ports: tuple[dict[str, Any], ...] = ()
    plain_root: bool = False
    visual_props: tuple[VisualProp, ...] = ()


@dataclass(frozen=True)
class PageIR:
    dsl_path: str
    name: str
    c_ident: str
    widgets: tuple[WidgetIR, ...]
    callback_names: tuple[str, ...]
    bg_color: Color | str | None = None
    timelines: tuple[dict, ...] = ()


@dataclass(frozen=True)
class ProjectIR:
    project: str
    framework: str
    lvgl_version: str
    screen_width: int
    screen_height: int
    initial_page: str
    pages: tuple[PageIR, ...]
    components: tuple[ComponentIR, ...]
    model: tuple[tuple[str, str], ...]
    translations: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]
    data_points: tuple[DataPointIR, ...]
    generator_api_version: int = 3
    warnings: tuple[str, ...] = ()
    # Stable, expanded data-to-UI routes.  Keeping this beside the typed IR
    # lets the C emitter route component instances without inspecting Router
    # slots or the original DSL at runtime.
    binding_routes: tuple[dict[str, Any], ...] = ()
    commands: tuple[dict[str, Any], ...] = ()
    # Generated queues stay bounded and can be tuned by a device project
    # without changing the portable runtime API.
    string_capacity: int = 256
    # Bytes kept per externally controlled text and per snapshotted label text.
    control_text_capacity: int = 256
    event_queue_capacity: int = 32
    command_queue_capacity: int = 8
    palettes: dict = field(default_factory=dict)
    theme_slots: tuple = ()
    overlays: tuple = ()
    # Inputs of domain.project.resolve_named_font, shared with font conversion.
    default_font_size: int = 14
    named_font_ids: tuple[str, ...] = ()
    image_format: str = "ARGB8888"
    image_formats: tuple[tuple[str, str], ...] = ()
