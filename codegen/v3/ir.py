#!/usr/bin/env python3
"""Typed immutable Project IR for Generator API v3."""
from __future__ import annotations

from dataclasses import dataclass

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


@dataclass(frozen=True)
class ComponentIR:
    dsl_path: str
    name: str
    c_ident: str
    width: int
    height: int
    props: tuple[tuple[str, str], ...]
    widgets: tuple[WidgetIR, ...]


@dataclass(frozen=True)
class PageIR:
    dsl_path: str
    name: str
    c_ident: str
    widgets: tuple[WidgetIR, ...]
    callback_names: tuple[str, ...]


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
