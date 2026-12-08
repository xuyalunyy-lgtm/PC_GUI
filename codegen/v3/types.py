#!/usr/bin/env python3
"""Typed immutable value objects for Generator API v3 IR."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Generic, Mapping, TypeVar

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

T = TypeVar("T")


_COLOR_PARSE_CACHE: dict[str, "Color"] = {}


@dataclass(frozen=True, slots=True)
class Color:
    rgb: int  # 0xRRGGBB

    @staticmethod
    def parse(text: str, *, dsl_path: str = "") -> "Color":
        if isinstance(text, str):
            cached = _COLOR_PARSE_CACHE.get(text)
            if cached is not None:
                return cached
        raw = str(text or "").strip()
        if raw.startswith("#"):
            raw = raw[1:]
        if len(raw) != 6:
            raise ValueError(f"invalid color at {dsl_path or 'color'}: {text!r}")
        color = Color(int(raw, 16))
        if isinstance(text, str) and len(_COLOR_PARSE_CACHE) < 1024:
            _COLOR_PARSE_CACHE[text] = color
        return color

    def as_hex_c(self) -> str:
        return f"0x{self.rgb:06X}"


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
class Sourced(Generic[T]):
    value: T
    source: ValueSource
    dsl_path: str


@dataclass(frozen=True, slots=True)
class StyleProp:
    name: str
    value: int | str | Color | float
    part: StylePart
    state: StyleState
    source: ValueSource
    dsl_path: str


@dataclass(frozen=True)
class StyleSelector:
    part: StylePart
    state: StyleState

    def lvgl_selector(self) -> str:
        part = {
            StylePart.MAIN: "LV_PART_MAIN",
            StylePart.INDICATOR: "LV_PART_INDICATOR",
            StylePart.KNOB: "LV_PART_KNOB",
            StylePart.ITEMS: "LV_PART_ITEMS",
            StylePart.SELECTED: "LV_PART_SELECTED",
            StylePart.CURSOR: "LV_PART_CURSOR",
            StylePart.SCROLLBAR: "LV_PART_SCROLLBAR",
        }[self.part]
        state = {
            StyleState.DEFAULT: "LV_STATE_DEFAULT",
            StyleState.PRESSED: "LV_STATE_PRESSED",
            StyleState.FOCUSED: "LV_STATE_FOCUSED",
            StyleState.CHECKED: "LV_STATE_CHECKED",
            StyleState.DISABLED: "LV_STATE_DISABLED",
            StyleState.EDITED: "LV_STATE_EDITED",
        }[self.state]
        if self.state == StyleState.DEFAULT:
            return part
        return f"({part} | {state})"


@dataclass(frozen=True)
class FlexLayout:
    flow: FlexFlow
    main_place: FlexAlign
    cross_place: FlexAlign
    track_place: FlexAlign
    row_gap: int
    column_gap: int
    dsl_path: str


@dataclass(frozen=True)
class GridTrack:
    """One track descriptor: fixed px, FR units, or content."""
    kind: str  # "px" | "fr" | "content"
    value: int = 1


@dataclass(frozen=True)
class GridLayout:
    columns: tuple[GridTrack, ...]
    rows: tuple[GridTrack, ...]
    column_gap: int
    row_gap: int
    dsl_path: str


@dataclass(frozen=True)
class GridCell:
    column: int
    row: int
    column_span: int
    row_span: int
    x_align: GridAlign
    y_align: GridAlign
    dsl_path: str


@dataclass(frozen=True)
class EventActionNavigate:
    page: str
    transition: str = ""
    duration_ms: int = 250


@dataclass(frozen=True)
class EventActionBack:
    pass


@dataclass(frozen=True)
class EventActionSet:
    target: str
    property: str
    value: int | str | bool


@dataclass(frozen=True)
class EventActionToggle:
    target: str


@dataclass(frozen=True)
class EventActionShowHide:
    target: str
    show: bool


@dataclass(frozen=True)
class EventActionCallback:
    name: str


@dataclass(frozen=True)
class EventActionCommand:
    command: str
    payload: Any = None


EventPayload = (
    EventActionNavigate | EventActionBack | EventActionSet | EventActionToggle
    | EventActionShowHide | EventActionCallback | EventActionCommand
)


@dataclass(frozen=True)
class BindingRef:
    kind: BindingKind
    key: str
    dsl_path: str
    mode: str = "read"
    transform: Any = "identity"
    legacy: bool = False
    point: str = ""
    port: str = ""


@dataclass(frozen=True)
class DataPointIR:
    """One device-facing data point, independent of any preview runtime."""

    point_id: str
    value_type: str
    access: str
    update: str
    ownership: str
    default: str | int | float | bool | None
    unit: str
    description: str
    declared: bool
    subscription: str = "session"
    interval_ms: int = 1000


def frozen_map(data: Mapping[str, str] | None) -> tuple[tuple[str, str], ...]:
    if not data:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in data.items()))
