"""Emit compact, page-scoped runtime snapshots for generated LVGL routers.

Pages are deliberately destroyed while navigating so an application does not
keep every LVGL object tree resident.  These helpers retain the user-visible
state needed to reconstruct a page when Back returns to it, without coupling
the generated package to the desktop simulator.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from codegen.cwriter import CWriter


RUNTIME_TEXT_CAPACITY = 256


def runtime_state_type_name(page: Any) -> str:
    return f"ui_page_{page.name}_runtime_state_t"


def _kind(widget: Any) -> str:
    raw = getattr(widget, "type", None)
    if raw is None:
        raw = getattr(getattr(widget, "kind", None), "value", "")
    return str(raw or "")


def _tracks_checked(widget: Any) -> bool:
    return _kind(widget) in {"switch", "checkbox"}


def _tracks_value(widget: Any) -> bool:
    return _kind(widget) in {"slider", "bar", "arc", "dropdown", "roller"}


def _tracks_text(widget: Any) -> bool:
    return _kind(widget) in {"label", "textarea"} or bool(getattr(widget, "button_label_ident", None))


def emit_runtime_state_header(header: CWriter, page: Any) -> None:
    """Add page-local state storage and capture/restore function declarations."""
    state_type = runtime_state_type_name(page)
    header.blank()
    header.line("#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY")
    header.line(f"#define UI_PAGE_RUNTIME_TEXT_CAPACITY {RUNTIME_TEXT_CAPACITY}")
    header.line("#endif")
    header.begin_block("typedef struct")
    header.line("bool captured;")
    for widget in page.widgets:
        ident = widget.c_ident
        header.line(f"bool {ident}_visible;")
        if _tracks_checked(widget):
            header.line(f"bool {ident}_checked;")
        if _tracks_value(widget):
            header.line(f"int32_t {ident}_value;")
        if _tracks_text(widget):
            header.line(f"char {ident}_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];")
            header.line(f"bool {ident}_text_truncated;")
    header.end_block(f" {state_type};")


def emit_runtime_state_declarations(header: CWriter, page: Any, page_type: str) -> None:
    state_type = runtime_state_type_name(page)
    header.line(f"void ui_page_{page.name}_capture_runtime_state({page_type} *page, {state_type} *state);")
    header.line(f"void ui_page_{page.name}_restore_runtime_state({page_type} *page, const {state_type} *state);")


def emit_runtime_state_functions(
    source: CWriter,
    page: Any,
    page_type: str,
    *,
    widget_access: Callable[[Any], str],
    button_label_access: Callable[[Any], str | None],
    arc_label_access: Callable[[Any], str | None] | None = None,
    page_validity: str = "page->initialized",
) -> None:
    """Emit capture/restore functions using the caller's page field layout."""
    state_type = runtime_state_type_name(page)
    source.blank()
    if any(_tracks_text(widget) for widget in page.widgets):
        source.begin_block("static bool ui_capture_text(char *dest, size_t capacity, const char *value)")
        source.begin_block("if (!value)")
        source.line("dest[0] = '\\0';")
        source.line("return false;")
        source.end_block()
        source.line("size_t length = 0u;")
        source.line("while (length < capacity - 1u && value[length] != '\\0') length++;")
        source.line("bool truncated = value[length] != '\\0';")
        source.line("while (length > 0u && (((unsigned char)value[length] & 0xC0u) == 0x80u)) length--;")
        source.line("memcpy(dest, value, length);")
        source.line("dest[length] = '\\0';")
        source.line("return truncated;")
        source.end_block()
        source.blank()
    source.begin_block(f"void ui_page_{page.name}_capture_runtime_state({page_type} *page, {state_type} *state)")
    source.line(f"if (!page || !({page_validity}) || !state) return;")
    for widget in page.widgets:
        ident = widget.c_ident
        obj = widget_access(widget)
        source.line(f"if ({obj}) state->{ident}_visible = !lv_obj_has_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
        if _tracks_checked(widget):
            source.line(f"if ({obj}) state->{ident}_checked = lv_obj_has_state({obj}, LV_STATE_CHECKED);")
        kind = _kind(widget)
        if kind in {"slider", "bar", "arc"}:
            source.line(f"if ({obj}) state->{ident}_value = lv_{kind}_get_value({obj});")
        elif kind == "dropdown":
            source.line(f"if ({obj}) state->{ident}_value = (int32_t)lv_dropdown_get_selected({obj});")
        elif kind == "roller":
            source.line(f"if ({obj}) state->{ident}_value = (int32_t)lv_roller_get_selected({obj});")
        if _tracks_text(widget):
            text_obj = button_label_access(widget) or obj
            getter = "lv_textarea_get_text" if kind == "textarea" else "lv_label_get_text"
            source.line(f"if ({text_obj}) state->{ident}_text_truncated = ui_capture_text("
                        f"state->{ident}_text, sizeof(state->{ident}_text), {getter}({text_obj}));")
    source.line("state->captured = true;")
    source.end_block()

    source.blank()
    source.begin_block(f"void ui_page_{page.name}_restore_runtime_state({page_type} *page, const {state_type} *state)")
    source.line(f"if (!page || !({page_validity}) || !state || !state->captured) return;")
    source.line("page->restoring_runtime_state = true;")
    for widget in page.widgets:
        ident = widget.c_ident
        obj = widget_access(widget)
        source.line(f"if ({obj}) {{ if (state->{ident}_visible) lv_obj_remove_flag({obj}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN); }}")
        if _tracks_checked(widget):
            source.line(f"if ({obj}) {{ if (state->{ident}_checked) lv_obj_add_state({obj}, LV_STATE_CHECKED); else lv_obj_remove_state({obj}, LV_STATE_CHECKED); }}")
        kind = _kind(widget)
        if kind in {"slider", "bar"}:
            source.line(f"if ({obj}) lv_{kind}_set_value({obj}, state->{ident}_value, LV_ANIM_OFF);")
        elif kind == "arc":
            source.line(f"if ({obj}) lv_arc_set_value({obj}, state->{ident}_value);")
            label_obj = arc_label_access(widget) if arc_label_access else None
            if label_obj:
                source.line("{")
                source._indent += 1
                source.line("char buf[16];")
                source.line(f"lv_snprintf(buf, sizeof(buf), \"%d\", (int)state->{ident}_value);")
                source.line(f"if ({label_obj}) lv_label_set_text({label_obj}, buf);")
                source._indent -= 1
                source.line("}")
        elif kind == "dropdown":
            source.line(f"if ({obj}) lv_dropdown_set_selected({obj}, (uint32_t)state->{ident}_value);")
        elif kind == "roller":
            source.line(f"if ({obj}) lv_roller_set_selected({obj}, (uint32_t)state->{ident}_value, LV_ANIM_OFF);")
        if _tracks_text(widget):
            text_obj = button_label_access(widget) or obj
            setter = "lv_textarea_set_text" if kind == "textarea" else "lv_label_set_text"
            source.line(f"if ({text_obj}) {setter}({text_obj}, state->{ident}_text);")
    source.line("page->restoring_runtime_state = false;")
    source.end_block()
