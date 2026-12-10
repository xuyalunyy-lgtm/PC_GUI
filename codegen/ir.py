#!/usr/bin/env python3
"""Immutable intermediate representation for LVGL code generation."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Literal

from domain.component_props import VisualProp
from domain.widget_content import WidgetContent


@dataclass(frozen=True)
class PixelSize:
    value: int


@dataclass(frozen=True)
class PercentSize:
    value: float


@dataclass(frozen=True)
class ContentSize:
    pass


@dataclass(frozen=True)
class AutoSize:
    pass


SizeExpr = PixelSize | PercentSize | ContentSize | AutoSize


@dataclass(frozen=True)
class StyleRuleIR:
    part: str
    state: str
    props: dict[str, Any]
    dsl_path: str


@dataclass(frozen=True)
class StyleIR:
    props: dict[str, Any]
    rules: tuple[StyleRuleIR, ...]
    dsl_path: str


@dataclass(frozen=True)
class LayoutIR:
    type: Literal["flex", "grid"]
    props: dict[str, Any]
    dsl_path: str


@dataclass(frozen=True)
class GridCellIR:
    column: int
    row: int
    column_span: int
    row_span: int
    x_align: str
    y_align: str
    dsl_path: str


@dataclass(frozen=True)
class EventIR:
    name: str
    action: str
    payload: dict[str, Any]
    dsl_path: str


@dataclass(frozen=True)
class BindingIR:
    prop: str
    key: str
    dsl_path: str


@dataclass(frozen=True)
class AssetIR:
    path: str
    symbol: str
    dsl_path: str


@dataclass(frozen=True)
class WidgetIR:
    dsl_path: str
    user_id: str
    c_ident: str
    type: str
    parent_id: str | None
    sibling_index: int
    x: SizeExpr
    y: SizeExpr
    width: SizeExpr
    height: SizeExpr
    style: StyleIR | None
    layout: LayoutIR | None
    grid: GridCellIR | None
    events: tuple[EventIR, ...]
    bindings: tuple[BindingIR, ...]
    props: dict[str, Any]
    needs_visual_frame: bool = False
    needs_button_label: bool = False
    needs_arc_label: bool = False
    visual_ident: str | None = None
    button_label_ident: str | None = None
    arc_label_ident: str | None = None
    content: WidgetContent | None = None


@dataclass(frozen=True)
class ComponentIR:
    dsl_path: str
    name: str
    c_ident: str
    width: int
    height: int
    props: dict[str, str]
    widgets: tuple[WidgetIR, ...]
    plain_root: bool = False
    visual_props: tuple[VisualProp, ...] = ()


@dataclass(frozen=True)
class PageIR:
    dsl_path: str
    name: str
    c_ident: str
    widgets: tuple[WidgetIR, ...]
    callback_names: tuple[str, ...]
    bg_color: str | None = None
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
    model: dict[str, Any] = field(default_factory=dict)
    translations: dict[str, dict[str, str]] = field(default_factory=dict)
    generator_api_version: int = 2
    palettes: dict = field(default_factory=dict)
    theme_slots: tuple = ()
    overlays: tuple = ()
    # Inputs of domain.project.resolve_named_font, shared with font conversion.
    default_font_size: int = 14
    named_font_ids: tuple[str, ...] = ()
    control_text_capacity: int = 256
