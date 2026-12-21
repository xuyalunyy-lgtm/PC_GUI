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


# The LVGL 9 default theme gives these widgets its screen style, whose text_font
# (LV_FONT_DEFAULT) replaces the font their parent passes on. LVGL 8.4's theme
# sets no font on them, so there they inherit without help.
THEME_FONT_WIDGETS = frozenset({"tabview", "tileview", "keyboard"})

# LVGL 9 only. A style added after the theme's keeps the widget's font equal to
# its parent's while that changes (a component instance's font is set after the
# component is built; parents have state fonts). A font the application sets on
# the widget itself is a local style and still wins.
_FONT_FOLLOW_HELPERS = """\
/* Tabviews, tileviews and keyboards follow their parent's font past the LVGL 9 theme font. */
typedef struct {
    lv_style_t style;
    lv_obj_t *obj;
} ui_font_follow_t;

static void ui_font_follow_event(lv_event_t *e)
{
    ui_font_follow_t *follow = (ui_font_follow_t *)lv_event_get_user_data(e);
    if (lv_event_get_code(e) == LV_EVENT_DELETE) {
        lv_obj_remove_event_cb_with_user_data(follow->obj, ui_font_follow_event, follow);
        lv_obj_remove_style(follow->obj, &follow->style, LV_PART_MAIN);
        lv_style_reset(&follow->style);
        lv_free(follow);
        return;
    }
    lv_obj_t *parent = lv_obj_get_parent(follow->obj);
    if (!parent) return;
    const lv_font_t *font = lv_obj_get_style_text_font(parent, LV_PART_MAIN);
    lv_style_value_t current;
    if (lv_style_get_prop(&follow->style, LV_STYLE_TEXT_FONT, &current) == LV_STYLE_RES_FOUND && current.ptr == font) return;
    lv_style_set_text_font(&follow->style, font);
    lv_obj_report_style_change(&follow->style);
}

static void ui_font_follow_parent(lv_obj_t *obj)
{
    ui_font_follow_t *follow = obj ? (ui_font_follow_t *)lv_malloc(sizeof(*follow)) : NULL;
    if (!follow) return;
    lv_style_init(&follow->style);
    follow->obj = obj;
    lv_obj_add_style(obj, &follow->style, LV_PART_MAIN);
    lv_obj_add_event_cb(obj, ui_font_follow_event, LV_EVENT_STYLE_CHANGED, follow);
    lv_obj_add_event_cb(obj, ui_font_follow_event, LV_EVENT_DELETE, follow);
    lv_obj_send_event(obj, LV_EVENT_STYLE_CHANGED, NULL);
}
"""

_DROPDOWN_LIST_FONT_HELPER = """\
/* LVGL opens a dropdown's list on the screen, where it inherits nothing from the dropdown:
   give it the dropdown's font, in the state it opens in, each time it opens. */
static void ui_dropdown_list_font(lv_event_t *e)
{
    lv_obj_t *dropdown = (lv_obj_t *)lv_event_get_current_target(e);
    lv_obj_t *list = lv_dropdown_get_list(dropdown);
    if (list) lv_obj_set_style_text_font(list, lv_obj_get_style_text_font(dropdown, LV_PART_MAIN), LV_PART_MAIN);
}
"""


def emit_parent_font_follow(source: CWriter, obj: str) -> None:
    """LVGL 9: keep a theme-styled widget's font equal to its parent's."""
    source.line(f"ui_font_follow_parent({obj});")


def emit_dropdown_list_font(source: CWriter, obj: str) -> None:
    """Show the open list in the dropdown's font (LVGL sends LV_EVENT_READY as the list opens)."""
    source.line(f"lv_obj_add_event_cb({obj}, ui_dropdown_list_font, LV_EVENT_READY, NULL);")


def include_font_helpers(source: CWriter, at: int) -> None:
    """Define, at ``at``, the font helpers the code written since then calls."""
    helpers = [text for name, text in (("ui_font_follow_parent(", _FONT_FOLLOW_HELPERS),
                                       ("ui_dropdown_list_font,", _DROPDOWN_LIST_FONT_HELPER))
               if source.mentions(name, since=at)]
    for text in reversed(helpers):
        source.insert_line(at, text)
