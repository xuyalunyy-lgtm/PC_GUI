#!/usr/bin/env python3
"""Widget capability registry — single source of truth for C + WASM preview."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable

from codegen.v3.enums import BindingKind, EventKind, PreviewOpcode, StylePart, WidgetKind


@dataclass(frozen=True)
class WidgetCapability:
    kind: WidgetKind
    creator: str
    value_setter: str | None = None
    text_setter: str | None = None
    supported_bindings: frozenset[BindingKind] = field(default_factory=frozenset)
    supported_parts: frozenset[StylePart] = field(default_factory=frozenset)
    supported_events: frozenset[EventKind] = field(default_factory=frozenset)
    preview_opcodes: frozenset[PreviewOpcode] = field(default_factory=frozenset)
    focusable_default: bool = False
    allows_children: bool = False
    supports_layout: bool = False
    needs_button_label: bool = False
    needs_arc_label: bool = False
    needs_visual_frame: bool = False
    editor_only_fields: frozenset[str] = field(default_factory=frozenset)


_DEFAULT_PREVIEW = frozenset({
    PreviewOpcode.CREATE, PreviewOpcode.ATTACH, PreviewOpcode.SET_GEOMETRY,
    PreviewOpcode.APPLY_STYLE, PreviewOpcode.REGISTER_EVENT,
    PreviewOpcode.SHOW, PreviewOpcode.HIDE, PreviewOpcode.DELETE, PreviewOpcode.COMMIT,
})

_BASIC_EVENTS = frozenset({EventKind.PRESSED, EventKind.RELEASED, EventKind.CLICKED})
_VALUE_EVENTS = _BASIC_EVENTS | frozenset({EventKind.VALUE_CHANGED})
_MAIN = frozenset({StylePart.MAIN})
_MAIN_IND = frozenset({StylePart.MAIN, StylePart.INDICATOR})
_SLIDER_PARTS = frozenset({StylePart.MAIN, StylePart.INDICATOR, StylePart.KNOB})


def _cap(**kwargs) -> WidgetCapability:
    opcodes = set(kwargs.pop("preview_opcodes", _DEFAULT_PREVIEW))
    if kwargs.get("value_setter"):
        opcodes.add(PreviewOpcode.SET_VALUE)
    if kwargs.get("text_setter"):
        opcodes.add(PreviewOpcode.SET_TEXT)
    if kwargs.get("supports_layout"):
        opcodes |= {PreviewOpcode.CONFIGURE_FLEX, PreviewOpcode.CONFIGURE_GRID}
    kwargs["preview_opcodes"] = frozenset(opcodes)
    return WidgetCapability(**kwargs)


def build_default_registry() -> dict[WidgetKind, WidgetCapability]:
    caps: list[WidgetCapability] = [
        _cap(kind=WidgetKind.SPINBOX, creator="lv_spinbox_create", value_setter="lv_spinbox_set_value",
             supported_bindings=frozenset({BindingKind.VALUE, BindingKind.VISIBLE}), supported_parts=_MAIN | {StylePart.CURSOR},
             supported_events=_VALUE_EVENTS, focusable_default=True),
        _cap(kind=WidgetKind.LINE, creator="lv_line_create", supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.SPANGROUP, creator="lv_spangroup_create", supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.LABEL, creator="lv_label_create", text_setter="lv_label_set_text",
             supported_bindings=frozenset({BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=frozenset({EventKind.CLICKED})),
        _cap(kind=WidgetKind.BUTTON, creator="lv_button_create",
             supported_bindings=frozenset({BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS,
             focusable_default=True, needs_button_label=True),
        _cap(kind=WidgetKind.SLIDER, creator="lv_slider_create", value_setter="lv_slider_set_value",
             supported_bindings=frozenset({BindingKind.VALUE, BindingKind.VISIBLE}),
             supported_parts=_SLIDER_PARTS, supported_events=_VALUE_EVENTS, focusable_default=True),
        _cap(kind=WidgetKind.BAR, creator="lv_bar_create", value_setter="lv_bar_set_value",
             supported_bindings=frozenset({BindingKind.VALUE, BindingKind.VISIBLE}),
             supported_parts=_MAIN_IND, supported_events=_VALUE_EVENTS),
        _cap(kind=WidgetKind.ARC, creator="lv_arc_create", value_setter="lv_arc_set_value",
             supported_bindings=frozenset({BindingKind.VALUE, BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN_IND | frozenset({StylePart.KNOB}),
             supported_events=_VALUE_EVENTS, needs_arc_label=True),
        _cap(kind=WidgetKind.SWITCH, creator="lv_switch_create",
             supported_bindings=frozenset({BindingKind.CHECKED, BindingKind.VISIBLE}),
             supported_parts=_MAIN_IND | frozenset({StylePart.KNOB}),
             supported_events=_VALUE_EVENTS, focusable_default=True),
        _cap(kind=WidgetKind.CHECKBOX, creator="lv_checkbox_create", text_setter="lv_checkbox_set_text",
             supported_bindings=frozenset({BindingKind.CHECKED, BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN_IND, supported_events=_VALUE_EVENTS, focusable_default=True),
        _cap(kind=WidgetKind.DROPDOWN, creator="lv_dropdown_create", text_setter="lv_dropdown_set_options",
             supported_bindings=frozenset({BindingKind.OPTIONS, BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.SELECTED}),
             supported_events=_VALUE_EVENTS, focusable_default=True,
             preview_opcodes=_DEFAULT_PREVIEW | frozenset({PreviewOpcode.SET_OPTIONS, PreviewOpcode.SET_TEXT})),
        _cap(kind=WidgetKind.ROLLER, creator="lv_roller_create", text_setter="lv_roller_set_options",
             supported_bindings=frozenset({BindingKind.OPTIONS, BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.SELECTED}),
             supported_events=_VALUE_EVENTS, focusable_default=True,
             preview_opcodes=_DEFAULT_PREVIEW | frozenset({PreviewOpcode.SET_OPTIONS, PreviewOpcode.SET_TEXT})),
        _cap(kind=WidgetKind.TEXTAREA, creator="lv_textarea_create", text_setter="lv_textarea_set_text",
             supported_bindings=frozenset({BindingKind.TEXT, BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.CURSOR, StylePart.SCROLLBAR}),
             supported_events=_VALUE_EVENTS | frozenset({EventKind.FOCUSED, EventKind.DEFOCUSED, EventKind.READY, EventKind.CANCEL}),
             focusable_default=True),
        _cap(kind=WidgetKind.KEYBOARD, creator="lv_keyboard_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.ITEMS}),
             supported_events=frozenset({EventKind.READY, EventKind.CANCEL, EventKind.VALUE_CHANGED}),
             focusable_default=True),
        _cap(kind=WidgetKind.IMAGE, creator="lv_image_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS,
             preview_opcodes=_DEFAULT_PREVIEW | frozenset({PreviewOpcode.LOAD_IMAGE})),
        _cap(kind=WidgetKind.CONTAINER, creator="lv_obj_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS,
             allows_children=True, supports_layout=True, needs_visual_frame=True),
        _cap(kind=WidgetKind.CUSTOM_CONTAINER, creator="lv_obj_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS,
             allows_children=True, supports_layout=True,
             editor_only_fields=frozenset({"agent_notes"})),
        _cap(kind=WidgetKind.COMPONENT, creator="/* component factory */",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.LIST, creator="lv_list_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.SCROLLBAR}),
             supported_events=_BASIC_EVENTS, allows_children=True, focusable_default=True),
        _cap(kind=WidgetKind.TABLE, creator="lv_table_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.ITEMS}),
             supported_events=_BASIC_EVENTS, allows_children=True, focusable_default=True),
        _cap(kind=WidgetKind.TABVIEW, creator="lv_tabview_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_VALUE_EVENTS,
             allows_children=True, focusable_default=True),
        _cap(kind=WidgetKind.TILEVIEW, creator="lv_tileview_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=_VALUE_EVENTS,
             allows_children=True, focusable_default=True),
        _cap(kind=WidgetKind.CHART, creator="lv_chart_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.ITEMS, StylePart.INDICATOR}),
             supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.SCALE, creator="lv_scale_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.INDICATOR, StylePart.ITEMS}),
             supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.METER, creator="lv_scale_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN | frozenset({StylePart.INDICATOR}),
             supported_events=_BASIC_EVENTS),
        _cap(kind=WidgetKind.SPINNER, creator="lv_spinner_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN_IND, supported_events=frozenset()),
        _cap(kind=WidgetKind.LED, creator="lv_led_create",
             supported_bindings=frozenset({BindingKind.VISIBLE}),
             supported_parts=_MAIN, supported_events=frozenset()),
    ]
    # These ports are deliberately orthogonal to layout/style bindings.  They
    # are safe scalar state endpoints that every visual control can expose;
    # image assets are the one type-specific exception.
    scalar_ports = frozenset({BindingKind.ENABLED, BindingKind.BG_COLOR, BindingKind.TEXT_COLOR})
    normalized: list[WidgetCapability] = []
    for cap in caps:
        supported = cap.supported_bindings | scalar_ports
        if cap.kind == WidgetKind.IMAGE:
            supported |= frozenset({BindingKind.ASSET})
        normalized.append(replace(cap, supported_bindings=supported))
    return {cap.kind: cap for cap in normalized}


class WidgetCapabilityRegistry:
    def __init__(self, caps: dict[WidgetKind, WidgetCapability] | None = None) -> None:
        self._caps = dict(caps or build_default_registry())

    def get(self, kind: WidgetKind) -> WidgetCapability:
        if kind not in self._caps:
            raise KeyError(f"widget kind not registered: {kind}")
        return self._caps[kind]

    def require(self, type_name: str, *, dsl_path: str = "") -> WidgetCapability:
        try:
            kind = WidgetKind(type_name)
        except ValueError as exc:
            raise ValueError(f"unsupported widget type '{type_name}' at {dsl_path}") from exc
        return self.get(kind)

    def kinds(self) -> Iterable[WidgetKind]:
        return tuple(sorted(self._caps, key=lambda item: item.value))

    def ensure_c_and_preview(self) -> None:
        """Every capability must declare both a C creator and preview opcodes."""
        for kind, cap in self._caps.items():
            if not cap.creator:
                raise ValueError(f"{kind.value}: missing C creator")
            if PreviewOpcode.CREATE not in cap.preview_opcodes and kind != WidgetKind.COMPONENT:
                raise ValueError(f"{kind.value}: missing PreviewOpcode.CREATE")


DEFAULT_REGISTRY = WidgetCapabilityRegistry()
DEFAULT_REGISTRY.ensure_c_and_preview()
