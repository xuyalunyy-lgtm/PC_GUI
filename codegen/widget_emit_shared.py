"""Shared LVGL widget configuration emitters used by both v2 and v3/v4 codegen."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from codegen.c_support import c_utf8_string
from codegen.cwriter import CWriter
from codegen.pipeline import center_in_parent
from domain.project import validate_widget_range


_LITERAL_SETTERS = {
    "UI_CHECKBOX_SET_LITERAL": "lv_checkbox_set_text",
    "UI_DROPDOWN_SET_LITERAL_OPTIONS": "lv_dropdown_set_options",
}

_TEXT_OPTION_SETTERS = {
    "checkbox": "UI_CHECKBOX_SET_LITERAL",
    "dropdown": "UI_DROPDOWN_SET_LITERAL_OPTIONS",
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
    lvgl_version: str = "9",
    arc_label_expr: str | None = None,
    arc_label_text: str | None = None,
    arc_label_fail: str | None = None,
) -> None:
    """Emit slider/bar/arc range, initial value, bar clickability, and optional arc center label.

    An arc without its own text shows its value in the centre label, which then
    follows the user's drags (LV_EVENT_VALUE_CHANGED; see ui_arc_show_value).
    """
    validate_widget_range({"id": obj, "type": widget_type, "min_value": min_value,
                           "max_value": max_value, "value": value}, lvgl_version)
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
            if arc_label_text is None:
                source.line(f"lv_obj_add_event_cb({obj}, ui_arc_value_event, LV_EVENT_VALUE_CHANGED, NULL);")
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
    """Emit design literals and initial selection. Runtime setters must copy their input."""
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


def detach_keyboard(source: CWriter, keyboard: str, textareas: Iterable[str]) -> None:
    """Remove both directions before LVGL starts deleting the page's children.

    Group removal can focus another textarea during destruction. It must not
    move or address an already deleted keyboard, regardless of the layer order.
    """
    for field in textareas:
        source.line(f"if ({field}) lv_obj_remove_event_cb({field}, ui_keyboard_bind_event);")
    source.line(f"if ({keyboard}) lv_keyboard_set_textarea({keyboard}, NULL);")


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


_ARC_VALUE_HELPER = """\
/* An arc without its own text shows its value in its centre label, its first child. */
static void ui_arc_show_value(lv_obj_t *arc)
{
    lv_obj_t *label = arc ? lv_obj_get_child(arc, 0) : NULL;
    if (!label || !lv_obj_check_type(label, &lv_label_class)) return;
    char text[16];
    lv_snprintf(text, sizeof(text), "%d", (int)lv_arc_get_value(arc));
    lv_label_set_text(label, text);
}
"""

_ARC_VALUE_EVENT_HELPER = """\
static void ui_arc_value_event(lv_event_t *e)
{
    ui_arc_show_value((lv_obj_t *)lv_event_get_current_target(e));
}
"""

_ARC_TRACK_HELPER = """\
static void ui_track_arc_value(void *obj, int32_t n)
{
    lv_arc_set_value((lv_obj_t *)obj, n);
    ui_arc_show_value((lv_obj_t *)obj);
}
"""

_TIMELINE_SHOW_DATA_HELPER = """\
/* When a timeline that animated a data-bound value ends, the value shows its data point again: */
/* the data stays the source of truth and the timeline writes nothing. */
static void ui_timeline_show_data(lv_anim_t *a)
{
    ui_data_bindings_t *bindings = ui_router_data_bindings((ui_router_t *)a->var);
    if (bindings) (void)ui_data_bindings_show_cached(bindings, (const char *)lv_anim_get_user_data(a));
}
"""


def emit_parent_font_follow(source: CWriter, obj: str) -> None:
    """LVGL 9: keep a theme-styled widget's font equal to its parent's."""
    source.line(f"ui_font_follow_parent({obj});")


def emit_dropdown_list_font(source: CWriter, obj: str) -> None:
    """Show the open list in the dropdown's font (LVGL sends LV_EVENT_READY as the list opens)."""
    source.line(f"lv_obj_add_event_cb({obj}, ui_dropdown_list_font, LV_EVENT_READY, NULL);")


def include_font_helpers(source: CWriter, at: int) -> None:
    """Define, at ``at``, the font and widget helpers the code written since then calls."""
    arc_event = source.mentions("ui_arc_value_event,", since=at)
    arc_track = source.mentions("ui_track_arc_value", since=at)
    arc_value = arc_event or arc_track or source.mentions("ui_arc_show_value(", since=at)
    helpers = [text for used, text in ((source.mentions("ui_font_follow_parent(", since=at), _FONT_FOLLOW_HELPERS),
                                       (source.mentions("ui_dropdown_list_font,", since=at), _DROPDOWN_LIST_FONT_HELPER),
                                       (arc_value, _ARC_VALUE_HELPER),
                                       (arc_event, _ARC_VALUE_EVENT_HELPER),
                                       (arc_track, _ARC_TRACK_HELPER),
                                       (source.mentions("ui_timeline_show_data)", since=at), _TIMELINE_SHOW_DATA_HELPER))
               if used]
    for text in reversed(helpers):
        source.insert_line(at, text)
    # Only the copying setters shape Arabic/Persian. Select them once per
    # translation unit, keeping the option lists themselves out of the macros.
    literals = [(macro, setter) for macro, setter in _LITERAL_SETTERS.items()
                if source.mentions(macro + "(", since=at)]
    if literals:
        source.insert_line(at, "\n".join([
            "/* Keep design literals in ROM unless LVGL needs a writable copy for shaping. */",
            "#if LV_USE_ARABIC_PERSIAN_CHARS",
            *(f"#define {macro}(obj, text) {setter}(obj, text)" for macro, setter in literals),
            "#else",
            *(f"#define {macro}(obj, text) {setter}_static(obj, text)" for macro, setter in literals),
            "#endif",
            "",
        ]))
