#!/usr/bin/env python3
"""Binding setter emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.framed import frame_objects
from codegen.presentation import bound_update
from codegen.i18n import has_locale_binding
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import BindingKind, WidgetKind
from codegen.v3.ir import PageIR, WidgetIR
from codegen.v3.emitters._util import (
    collect_bindings,
    enum_token,
    page_prefix,
    page_type_name,
    visual_access,
    widget_access,
)


def emit_binding_setters(source: CWriter, page: PageIR, *, localized=False) -> None:
    type_name = page_type_name(page)
    prefix = page_prefix(page)
    bindings = collect_bindings(page)

    def emit_setter(kind: str, value_type: str, body) -> None:
        key_type = f"{prefix.lower()}_{kind}_key_t"
        source.blank()
        source.begin_block(f"bool ui_page_{page.name}_set_{kind}({type_name} *page, {key_type} key, {value_type} value)")
        source.line("if (!page || !page->initialized) return false;")
        if not bindings.get(kind):
            source.line("(void)value;")
        source.begin_block("switch (key)")
        seen: set[str] = set()
        for widget, binding in bindings.get(kind, []):
            token = enum_token(f"{prefix}_{kind.upper()}", binding.key)
            if token in seen:
                continue
            seen.add(token)
            source.line(f"case {token}:")
            source._indent += 1
            for other_widget, other_binding in bindings.get(kind, []):
                if other_binding.key != binding.key:
                    continue
                bound_update(source, page, other_widget, kind, widget_access(other_widget),
                             lambda: body(source, other_widget, other_binding))
            source.line("return true;")
            source._indent -= 1
        source.line("default: return false;")
        source.end_block()
        source.end_block()

    def text_body(w: CWriter, widget: WidgetIR, binding) -> None:
        if localized and has_locale_binding(widget):
            w.line(f"page->locale_overrides.{widget.c_ident} = true;")
        obj = widget_access(widget)
        if widget.kind == WidgetKind.BUTTON and widget.button_label_ident:
            w.line(f"if (page->internal.{widget.button_label_ident}) lv_label_set_text(page->internal.{widget.button_label_ident}, value);")
            return
        cap = DEFAULT_REGISTRY.get(widget.kind)
        if binding.kind == BindingKind.OPTIONS or widget.kind in {WidgetKind.DROPDOWN, WidgetKind.ROLLER}:
            if widget.kind not in {WidgetKind.DROPDOWN, WidgetKind.ROLLER}:
                raise ValueError(f"options binding unsupported for {widget.kind.value}")
            emit_options_update(w, widget.kind, obj)
            return
        if not cap.text_setter:
            raise ValueError(f"text binding unsupported for {widget.kind.value} at {binding.dsl_path}")
        extra = ", LV_ROLLER_MODE_NORMAL" if widget.kind == WidgetKind.ROLLER else ""
        w.line(f"if ({obj}) {cap.text_setter}({obj}, value{extra});")

    def value_body(w: CWriter, widget: WidgetIR, binding) -> None:
        obj = widget_access(widget)
        cap = DEFAULT_REGISTRY.get(widget.kind)
        if not cap.value_setter:
            raise ValueError(f"value binding unsupported for {widget.kind.value} at {binding.dsl_path}")
        if widget.kind in (WidgetKind.ARC, WidgetKind.SPINBOX):
            w.line(f"if ({obj}) {cap.value_setter}({obj}, value);")
            if widget.arc_label_ident:
                w.line("{")
                w._indent += 1
                w.line("char buf[16];")
                w.line("lv_snprintf(buf, sizeof(buf), \"%d\", (int)value);")
                w.line(f"if (page->internal.{widget.arc_label_ident}) lv_label_set_text(page->internal.{widget.arc_label_ident}, buf);")
                w._indent -= 1
                w.line("}")
        else:
            ease = "LV_ANIM_ON" if widget.value_ms else "LV_ANIM_OFF"
            w.line(f"if ({obj}) {cap.value_setter}({obj}, value, {ease});")

    def checked_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        obj = widget_access(widget)
        w.line(f"if ({obj}) {{ if (value) lv_obj_add_state({obj}, LV_STATE_CHECKED); else lv_obj_remove_state({obj}, LV_STATE_CHECKED); }}")

    def visible_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        for obj in frame_objects(widget_access(widget), visual_access(widget) if widget.visual_ident else None):
            w.line(f"if ({obj}) {{ if (value) lv_obj_remove_flag({obj}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN); }}")

    def enabled_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        obj = widget_access(widget)
        w.line(f"if ({obj}) {{ if (value) lv_obj_remove_state({obj}, LV_STATE_DISABLED); else lv_obj_add_state({obj}, LV_STATE_DISABLED); }}")

    def asset_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        obj = widget_access(widget)
        if widget.kind == WidgetKind.IMAGE:
            w.line(f"if ({obj}) lv_image_set_src({obj}, value);")

    def bg_color_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        obj = visual_access(widget)  # a framed container draws its background on the frame
        w.line(f"if ({obj}) lv_obj_set_style_bg_color({obj}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    def text_color_body(w: CWriter, widget: WidgetIR, _binding) -> None:
        obj = widget_access(widget)
        w.line(f"if ({obj}) lv_obj_set_style_text_color({obj}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    emit_setter("text", "const char *", text_body)
    emit_setter("value", "int32_t", value_body)
    emit_setter("checked", "bool", checked_body)
    emit_setter("visible", "bool", visible_body)
    emit_setter("enabled", "bool", enabled_body)
    emit_setter("asset", "const void *", asset_body)
    emit_setter("bg_color", "uint32_t", bg_color_body)
    emit_setter("text_color", "uint32_t", text_color_body)


def emit_options_update(w: CWriter, kind: WidgetKind, obj: str) -> None:
    """Replace dropdown/roller options from data, keeping the user's choice.

    LVGL selects the first option whenever options are set, so an identical
    push (a polled or re-sent snapshot) does nothing, and a real change keeps
    the selected index while it still exists (as ui_page_*_apply_locale does).
    """
    name = "dropdown" if kind == WidgetKind.DROPDOWN else "roller"
    mode = ", LV_ROLLER_MODE_NORMAL" if kind == WidgetKind.ROLLER else ""
    anim = ", LV_ANIM_OFF" if kind == WidgetKind.ROLLER else ""
    w.begin_block(f"if ({obj} && value)")
    w.line(f"const char *current = lv_{name}_get_options({obj});")
    w.begin_block("if (!current || strcmp(current, value) != 0)")
    w.line(f"uint32_t selected = lv_{name}_get_selected({obj});")
    w.line(f"lv_{name}_set_options({obj}, value{mode});")
    w.line(f"if (selected < lv_{name}_get_option_count({obj})) lv_{name}_set_selected({obj}, selected{anim});")
    w.end_block()
    w.end_block()


def data_options_widgets(page: PageIR) -> list[WidgetIR]:
    """Dropdowns and rollers whose options a data point may replace."""
    return [
        widget for widget in page.widgets
        if widget.kind in {WidgetKind.DROPDOWN, WidgetKind.ROLLER} and any(
            binding.kind in {BindingKind.OPTIONS, BindingKind.TEXT} and binding.mode in {"read", "two_way"}
            and getattr(binding, "point", None)
            for binding in widget.bindings
        )
    ]


def emit_external_control_declarations(header: CWriter, page: PageIR) -> None:
    type_name = page_type_name(page)
    value_types = {
        BindingKind.TEXT: "const char *", BindingKind.OPTIONS: "const char *",
        BindingKind.VALUE: "int32_t", BindingKind.CHECKED: "bool",
        BindingKind.VISIBLE: "bool", BindingKind.ENABLED: "bool",
        BindingKind.ASSET: "const void *", BindingKind.BG_COLOR: "uint32_t",
        BindingKind.TEXT_COLOR: "uint32_t",
    }
    for widget in page.widgets:
        for binding in widget.bindings:
            if "/external_control/" not in binding.dsl_path:
                continue
            value_type = value_types.get(binding.kind)
            if value_type:
                header.line(f"bool ui_page_{page.name}_{widget.c_ident}_set_{binding.kind.value}({type_name} *page, {value_type} value);")


def emit_external_control_wrappers(source: CWriter, page: PageIR) -> None:
    type_name = page_type_name(page)
    prefix = page_prefix(page)
    value_types = {
        BindingKind.TEXT: "const char *", BindingKind.OPTIONS: "const char *",
        BindingKind.VALUE: "int32_t", BindingKind.CHECKED: "bool",
        BindingKind.VISIBLE: "bool", BindingKind.ENABLED: "bool",
        BindingKind.ASSET: "const void *", BindingKind.BG_COLOR: "uint32_t",
        BindingKind.TEXT_COLOR: "uint32_t",
    }
    for widget in page.widgets:
        for binding in widget.bindings:
            if "/external_control/" not in binding.dsl_path:
                continue
            value_type = value_types.get(binding.kind)
            if not value_type:
                continue
            setter_kind = "text" if binding.kind == BindingKind.OPTIONS else binding.kind.value
            token = enum_token(f"{prefix}_{setter_kind.upper()}", binding.key)
            source.blank()
            source.begin_block(f"bool ui_page_{page.name}_{widget.c_ident}_set_{binding.kind.value}({type_name} *page, {value_type} value)")
            source.line(f"return ui_page_{page.name}_set_{setter_kind}(page, {token}, value);")
            source.end_block()
