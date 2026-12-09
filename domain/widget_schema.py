"""Declarative widget schema registry — single source of truth across domain, codegen, and UI."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WidgetSchema:
    type_name: str
    creator_v9: str
    creator_v8: str
    lvgl_use_v9: tuple[str, ...]
    lvgl_use_v8: tuple[str, ...]
    is_container: bool = False
    allows_children: bool = False
    supports_layout: bool = False
    focusable_default: bool = False
    needs_label_feature: bool = False
    external_control_extra: tuple[str, ...] = ()


def _ws(
    type_name: str,
    creator_v9: str,
    *,
    creator_v8: str | None = None,
    lvgl_use_v9: tuple[str, ...] | None = None,
    lvgl_use_v8: tuple[str, ...] | None = None,
    is_container: bool = False,
    allows_children: bool = False,
    supports_layout: bool = False,
    focusable_default: bool = False,
    needs_label_feature: bool = False,
    external_control_extra: tuple[str, ...] = (),
) -> WidgetSchema:
    use_v9 = (type_name.upper(),) if lvgl_use_v9 is None else lvgl_use_v9
    use_v8 = use_v9 if lvgl_use_v8 is None else lvgl_use_v8
    return WidgetSchema(
        type_name=type_name,
        creator_v9=creator_v9,
        creator_v8=creator_v8 or creator_v9,
        lvgl_use_v9=use_v9,
        lvgl_use_v8=use_v8,
        is_container=is_container,
        allows_children=allows_children,
        supports_layout=supports_layout,
        focusable_default=focusable_default,
        needs_label_feature=needs_label_feature,
        external_control_extra=external_control_extra,
    )


_SCHEMAS: tuple[WidgetSchema, ...] = (
    _ws("label", "lv_label_create", external_control_extra=("text",)),
    _ws("button", "lv_button_create", creator_v8="lv_btn_create",
        lvgl_use_v9=("BUTTON",), lvgl_use_v8=("BTN",),
        focusable_default=True, external_control_extra=("text",)),
    _ws("slider", "lv_slider_create", lvgl_use_v9=("SLIDER", "BAR"),
        focusable_default=True, external_control_extra=("value",)),
    _ws("image", "lv_image_create", creator_v8="ui_image_box_create",
        lvgl_use_v9=("IMAGE",), lvgl_use_v8=("IMG",),
        needs_label_feature=True, external_control_extra=("asset",)),
    _ws("container", "lv_obj_create", lvgl_use_v9=(),
        is_container=True, allows_children=True, supports_layout=True),
    _ws("custom_container", "lv_obj_create", lvgl_use_v9=(),
        is_container=True, allows_children=True, supports_layout=True),
    _ws("component", "lv_obj_create", lvgl_use_v9=()),
    _ws("switch", "lv_switch_create", focusable_default=True, external_control_extra=("checked",)),
    _ws("checkbox", "lv_checkbox_create", focusable_default=True,
        external_control_extra=("text", "checked")),
    _ws("bar", "lv_bar_create", external_control_extra=("value",)),
    _ws("arc", "lv_arc_create", needs_label_feature=True, external_control_extra=("value",)),
    _ws("dropdown", "lv_dropdown_create", focusable_default=True,
        needs_label_feature=True, external_control_extra=("options",)),
    _ws("roller", "lv_roller_create", focusable_default=True,
        needs_label_feature=True, external_control_extra=("options",)),
    _ws("textarea", "lv_textarea_create", focusable_default=True,
        needs_label_feature=True, external_control_extra=("text",)),
    _ws("keyboard", "lv_keyboard_create",
        lvgl_use_v9=("KEYBOARD", "BUTTONMATRIX", "TEXTAREA", "LABEL"),
        lvgl_use_v8=("KEYBOARD", "BTNMATRIX", "TEXTAREA", "LABEL"),
        focusable_default=True),
    _ws("list", "lv_list_create",
        lvgl_use_v9=("LIST", "FLEX", "BUTTON", "LABEL"),
        lvgl_use_v8=("LIST", "FLEX", "BTN", "LABEL"),
        allows_children=True, focusable_default=True),
    _ws("table", "lv_table_create", allows_children=True,
        focusable_default=True, needs_label_feature=True),
    _ws("tabview", "lv_tabview_create",
        lvgl_use_v9=("TABVIEW", "FLEX", "BUTTON", "LABEL"),
        lvgl_use_v8=("TABVIEW", "FLEX", "BTNMATRIX"),
        allows_children=True, focusable_default=True),
    _ws("tileview", "lv_tileview_create", allows_children=True, focusable_default=True),
    _ws("chart", "lv_chart_create"),
    _ws("scale", "lv_scale_create"),
    _ws("meter", "lv_scale_create", creator_v8="ui_meter_create",
        lvgl_use_v9=("SCALE",), lvgl_use_v8=("METER",)),
    _ws("spinner", "lv_spinner_create", lvgl_use_v9=("SPINNER", "ARC")),
    _ws("led", "lv_led_create"),
    _ws("spinbox", "lv_spinbox_create", lvgl_use_v9=("SPINBOX", "TEXTAREA", "LABEL"),
        focusable_default=True, external_control_extra=("value",)),
    _ws("line", "lv_line_create"),
    _ws("spangroup", "lv_spangroup_create", lvgl_use_v9=("SPAN",)),
)

WIDGET_SCHEMAS: dict[str, WidgetSchema] = {item.type_name: item for item in _SCHEMAS}
ALL_WIDGET_TYPES: frozenset[str] = frozenset(WIDGET_SCHEMAS)
DEFAULT_FOCUSABLE_TYPES: frozenset[str] = frozenset(
    item.type_name for item in _SCHEMAS if item.focusable_default
)
LABEL_FEATURE_WIDGET_TYPES: frozenset[str] = frozenset(
    item.type_name for item in _SCHEMAS if item.needs_label_feature
)


def container_needs_visual_frame(widget: dict[str, Any], has_children: bool) -> bool:
    """Only allocate a companion __visual lv_obj when child coordinates need isolation."""
    if str(widget.get("type") or "") != "container":
        return False
    if not has_children:
        return False
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    if (
        style.get("border_width") == 0
        and style.get("pad_all") == 0
        and not widget.get("styles")
        and not widget.get("layout")
    ):
        return False
    return True
