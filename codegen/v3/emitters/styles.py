#!/usr/bin/env python3
"""Style pooling and application for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.motion import emit_entry
from codegen.v3.enums import StylePart, StyleState
from codegen.v3.ir import PageIR, WidgetIR
from codegen.v3.types import Color, StyleProp, StyleSelector
from codegen.v3.emitters._util import fingerprint, style_obj_target, style_prop_payload, widget_access

_TEXT_ALIGN = {
    "left": "LV_TEXT_ALIGN_LEFT",
    "center": "LV_TEXT_ALIGN_CENTER",
    "right": "LV_TEXT_ALIGN_RIGHT",
    "auto": "LV_TEXT_ALIGN_AUTO",
}

_POOLED_NAMES = frozenset({
    "bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all",
    "pad_top", "pad_bottom", "pad_left", "pad_right", "outline_width", "outline_color",
    "shadow_width", "shadow_ofs_x", "shadow_ofs_y", "shadow_spread", "shadow_color",
})


def _selector(prop: StyleProp) -> str:
    return StyleSelector(part=prop.part, state=prop.state).lvgl_selector()


def _style_set_call(style_var: str, prop: StyleProp) -> str:
    name = prop.name
    if name.endswith("_color"):
        if not isinstance(prop.value, Color):
            raise ValueError(f"color style '{name}' expects Color at {prop.dsl_path}")
        return f"lv_style_set_{name}(&{style_var}, lv_color_hex({prop.value.as_hex_c()}));"
    if name == "text_align":
        token = _TEXT_ALIGN.get(str(prop.value).lower())
        if not token:
            raise ValueError(f"unsupported text_align '{prop.value}' at {prop.dsl_path}")
        return f"lv_style_set_text_align(&{style_var}, {token});"
    if isinstance(prop.value, (int, float)):
        return f"lv_style_set_{name}(&{style_var}, {int(prop.value)});"
    raise ValueError(f"unsupported pooled style '{name}'={prop.value!r} at {prop.dsl_path}")


def obj_set_call(obj: str, prop: StyleProp) -> str:
    sel = _selector(prop)
    name = prop.name
    if name == "font_size":
        return f"lv_obj_set_style_text_font({obj}, &ui_project_font_{int(prop.value)}, {sel});"
    if name.endswith("_color"):
        if not isinstance(prop.value, Color):
            raise ValueError(f"color style '{name}' expects Color at {prop.dsl_path}")
        return f"lv_obj_set_style_{name}({obj}, lv_color_hex({prop.value.as_hex_c()}), {sel});"
    if name == "text_align":
        token = _TEXT_ALIGN.get(str(prop.value).lower())
        if not token:
            raise ValueError(f"unsupported text_align '{prop.value}' at {prop.dsl_path}")
        return f"lv_obj_set_style_text_align({obj}, {token}, {sel});"
    if name == "text_letter_space":
        return f"lv_obj_set_style_text_letter_space({obj}, {int(prop.value)}, {sel});"
    if name == "text_line_space":
        return f"lv_obj_set_style_text_line_space({obj}, {int(prop.value)}, {sel});"
    if isinstance(prop.value, (int, float)):
        return f"lv_obj_set_style_{name}({obj}, {int(prop.value)}, {sel});"
    raise ValueError(f"unsupported style property '{name}' at {prop.dsl_path}")


def collect_style_pools(page: PageIR) -> dict[str, tuple[StyleProp, ...]]:
    pools: dict[str, tuple[StyleProp, ...]] = {}
    for widget in page.widgets:
        group = [
            prop for prop in widget.style_props
            if prop.part == StylePart.MAIN
            and prop.state == StyleState.DEFAULT
            and prop.name in _POOLED_NAMES
            and prop.name != "font_size"
        ]
        if not group:
            continue
        ordered = tuple(sorted(group, key=lambda item: item.name))
        payload = [style_prop_payload(prop) for prop in ordered]
        pools[fingerprint(payload)] = ordered
    return pools


def emit_style_statics(source: CWriter, pools: dict[str, tuple[StyleProp, ...]]) -> None:
    if not pools:
        return
    for name in pools:
        source.line(f"static lv_style_t ui_style_{name};")
    source.blank()
    source.line("static bool ui_styles_initialized;")
    source.begin_block("static void ui_styles_init(void)")
    source.line("if (ui_styles_initialized) return;")
    source.line("ui_styles_initialized = true;")
    for name, props in pools.items():
        source.line(f"lv_style_init(&ui_style_{name});")
        for prop in props:
            source.line(_style_set_call(f"ui_style_{name}", prop))
    source.end_block()
    source.blank()


def emit_widget_styles(
    source: CWriter,
    widget: WidgetIR,
    pools: dict[str, tuple[StyleProp, ...]],
    *,
    embed_font: bool,
    obj: str | None = None,
    control: str | None = None,
) -> None:
    obj = obj or style_obj_target(widget)
    control = control or widget_access(widget)
    if widget.value_ms:
        source.line(f"lv_obj_set_style_anim_duration({control}, {widget.value_ms}, LV_PART_MAIN);")
    main_default = [
        prop for prop in widget.style_props
        if prop.part == StylePart.MAIN
        and prop.state == StyleState.DEFAULT
        and prop.name in _POOLED_NAMES
        and prop.name != "font_size"
    ]
    if main_default:
        ordered = tuple(sorted(main_default, key=lambda item: item.name))
        name = fingerprint([style_prop_payload(prop) for prop in ordered])
        if name not in pools:
            raise RuntimeError(f"missing style pool {name} for {widget.dsl_path}")
        source.line(f"lv_obj_add_style({obj}, &ui_style_{name}, LV_PART_MAIN);")

    pooled_set = set(main_default)
    for prop in widget.style_props:
        if prop in pooled_set:
            continue
        target = obj if prop.part == StylePart.MAIN else control
        if prop.name == "font_size" and not embed_font:
            size = int(prop.value)
            source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
            source.line(f"lv_obj_set_style_text_font({target}, &lv_font_montserrat_{size}, {_selector(prop)});")
            source.line("#endif")
            continue
        source.line(obj_set_call(target, prop))

    if embed_font and widget.kind.value != "keyboard" and not any(p.name == "font_size" for p in widget.style_props):
        source.line(f"lv_obj_set_style_text_font({control}, &ui_project_font, LV_PART_MAIN);")
    emit_entry(source, control, widget.entry, widget.entry_ms, obj)
