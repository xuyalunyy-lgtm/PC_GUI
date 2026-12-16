"""Shared LVGL widget configuration emitters used by both v2 and v3/v4 codegen."""
from __future__ import annotations

from typing import Any

from codegen.c_support import c_utf8_string
from codegen.cwriter import CWriter
from codegen.pipeline import center_in_parent


_TEXT_OPTION_SETTERS = {
    "checkbox": "lv_checkbox_set_text",
    "dropdown": "lv_dropdown_set_options",
    "roller": "lv_roller_set_options",
    "textarea": "lv_textarea_set_text",
}


def emit_range_widget(
    source: CWriter,
    widget_type: str,
    obj: str,
    *,
    min_value: int,
    max_value: int,
    value: int,
    arc_label_expr: str | None = None,
    arc_label_text: str | None = None,
    arc_label_fail: str | None = None,
) -> None:
    """Emit slider/bar/arc range, initial value, bar clickability, and optional arc center label."""
    source.line(f"lv_{widget_type}_set_range({obj}, {min_value}, {max_value});")
    if widget_type == "arc":
        source.line(f"lv_arc_set_value({obj}, {value});")
        if arc_label_expr:
            label_text = arc_label_text if arc_label_text is not None else str(value)
            if arc_label_fail:
                source.line("{")
                source._indent += 1
                source.line(f"{arc_label_expr} = lv_label_create({obj});")
                source.line(f"if (!{arc_label_expr}) {arc_label_fail}")
                source.line(f"lv_label_set_text_static({arc_label_expr}, {c_utf8_string(label_text)});")
                center_in_parent(source, arc_label_expr)
                source._indent -= 1
                source.line("}")
            else:
                source.line(f"{arc_label_expr} = lv_label_create({obj});")
                source.line(f"lv_label_set_text_static({arc_label_expr}, {c_utf8_string(label_text)});")
                center_in_parent(source, arc_label_expr)
    else:
        source.line(f"lv_{widget_type}_set_value({obj}, {value}, LV_ANIM_OFF);")
    if widget_type == "bar":
        source.line(f"lv_obj_remove_flag({obj}, LV_OBJ_FLAG_CLICKABLE);")


def emit_text_options_widget(
    source: CWriter,
    widget_type: str,
    obj: str,
    *,
    text: str | None = None,
    selected: Any = None,
) -> None:
    """Emit checkbox/dropdown/roller/textarea text/options and dropdown/roller initial selection."""
    if widget_type in _TEXT_OPTION_SETTERS and text is not None:
        extra = ", LV_ROLLER_MODE_NORMAL" if widget_type == "roller" else ""
        source.line(f"{_TEXT_OPTION_SETTERS[widget_type]}({obj}, {c_utf8_string(text)}{extra});")
    if widget_type == "dropdown" and selected is not None:
        source.line(f"lv_dropdown_set_selected({obj}, {max(0, int(selected))});")
    if widget_type == "roller" and selected is not None:
        source.line(f"lv_roller_set_selected({obj}, {max(0, int(selected))}, LV_ANIM_OFF);")


def emit_textarea_config(
    source: CWriter,
    obj: str,
    *,
    height_px: int,
    placeholder: str | None = None,
) -> None:
    """Emit textarea one-line heuristic (<= 56px) and optional placeholder."""
    if height_px and height_px <= 56:
        source.line(f"lv_textarea_set_one_line({obj}, true);")
    if placeholder:
        source.line(f"lv_textarea_set_placeholder_text({obj}, {c_utf8_string(placeholder)});")


def emit_keyboard_config(source: CWriter, obj: str, *, height_px: int) -> None:
    """Emit bottom-docked floating hidden keyboard layout."""
    kb_h = max(height_px or 120, 120)
    source.line(f"lv_obj_set_size({obj}, LV_PCT(100), {kb_h});")
    source.line(f"lv_obj_align({obj}, LV_ALIGN_BOTTOM_MID, 0, 0);")
    source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_FLOATING);")
    source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
