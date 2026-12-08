#!/usr/bin/env python3
"""Style pooling and application for Generator API v3/v4 (ROM const styles)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from codegen.cwriter import CWriter
from codegen.motion import emit_entry
from codegen.pipeline import emit_const_style_tables, lvgl_style_prop_name
from codegen.v3.enums import StylePart, StyleState
from codegen.v3.ir import PageIR, WidgetIR
from codegen.v3.types import Color, StyleProp, StyleSelector
from codegen.v3.emitters._util import style_obj_target, widget_access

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


@dataclass(frozen=True)
class StylePoolPlan:
    pools: dict[str, tuple[StyleProp, ...]]
    widget_keys: dict[int, str]
    widget_pooled: dict[int, frozenset[StyleProp]]


def _selector(prop: StyleProp) -> str:
    return StyleSelector(part=prop.part, state=prop.state).lvgl_selector()


def _style_pool_key(ordered: tuple[StyleProp, ...]) -> str:
    """Fast deterministic 8-hex hash without per-widget json.dumps overhead."""
    parts: list[str] = []
    for prop in ordered:
        val = prop.value
        if isinstance(val, Color):
            val_str = val.as_hex_c()
        else:
            val_str = str(val)
        parts.append(f"{prop.name}={val_str}|{prop.part.value}|{prop.state.value}")
    raw = ";".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8]


def _style_set_call(style_var: str, prop: StyleProp, *, lvgl_version: str = "9") -> str:
    name = lvgl_style_prop_name(prop.name, lvgl_version)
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


def obj_set_call(obj: str, prop: StyleProp, *, lvgl_version: str = "9") -> str:
    sel = _selector(prop)
    name = lvgl_style_prop_name(prop.name, lvgl_version)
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


def _extract_pooled_props(widget: WidgetIR) -> tuple[StyleProp, ...]:
    group = [
        prop for prop in widget.style_props
        if prop.part == StylePart.MAIN
        and prop.state == StyleState.DEFAULT
        and prop.name in _POOLED_NAMES
    ]
    if not group:
        return ()
    if len(group) > 1:
        group.sort(key=lambda item: item.name)
    return tuple(group)


def build_style_pool_plan(page: PageIR) -> StylePoolPlan:
    """Collect deduplicated style pools and per-widget pool keys in a single pass."""
    pools: dict[str, tuple[StyleProp, ...]] = {}
    widget_keys: dict[int, str] = {}
    widget_pooled: dict[int, frozenset[StyleProp]] = {}
    for widget in page.widgets:
        if not widget.style_props:
            continue
        ordered = _extract_pooled_props(widget)
        if not ordered:
            continue
        key = _style_pool_key(ordered)
        if key not in pools:
            pools[key] = ordered
        wid = id(widget)
        widget_keys[wid] = key
        widget_pooled[wid] = frozenset(ordered)
    return StylePoolPlan(pools=pools, widget_keys=widget_keys, widget_pooled=widget_pooled)


def collect_style_pools(page: PageIR) -> dict[str, tuple[StyleProp, ...]]:
    return build_style_pool_plan(page).pools


def emit_style_statics(
    source: CWriter,
    pools: dict[str, tuple[StyleProp, ...]],
    *,
    lvgl_version: str = "9",
) -> None:
    """Emit pooled styles as Flash/ROM const LVGL styles (zero RAM / zero init)."""
    emit_const_style_tables(source, pools, lvgl_version=lvgl_version)


def emit_widget_styles(
    source: CWriter,
    widget: WidgetIR,
    pools: dict[str, tuple[StyleProp, ...]],
    *,
    embed_font: bool,
    obj: str | None = None,
    control: str | None = None,
    pool_plan: StylePoolPlan | None = None,
    lvgl_version: str = "9",
) -> None:
    obj = obj or style_obj_target(widget)
    control = control or widget_access(widget)
    if widget.value_ms:
        source.line(f"lv_obj_set_style_anim_duration({control}, {widget.value_ms}, LV_PART_MAIN);")

    if not widget.style_props:
        if embed_font and widget.kind.value != "keyboard":
            source.line(f"lv_obj_set_style_text_font({control}, &ui_project_font, LV_PART_MAIN);")
        emit_entry(source, control, widget.entry, widget.entry_ms, obj)
        return

    wid = id(widget)
    if pool_plan is not None:
        pool_name = pool_plan.widget_keys.get(wid)
        pooled_set = pool_plan.widget_pooled.get(wid, frozenset())
    else:
        ordered = _extract_pooled_props(widget)
        pool_name = _style_pool_key(ordered) if ordered else None
        pooled_set = frozenset(ordered)

    if pool_name is not None:
        if pool_name not in pools:
            raise RuntimeError(f"missing style pool {pool_name} for {widget.dsl_path}")
        source.line(f"lv_obj_add_style({obj}, &ui_style_{pool_name}, LV_PART_MAIN);")

    has_font_size = False
    for prop in widget.style_props:
        if prop.name == "font_size":
            has_font_size = True
        if prop in pooled_set:
            continue
        target = obj if prop.part == StylePart.MAIN else control
        if prop.name == "font_size" and not embed_font:
            size = int(prop.value)
            source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
            source.line(f"lv_obj_set_style_text_font({target}, &lv_font_montserrat_{size}, {_selector(prop)});")
            source.line("#endif")
            continue
        source.line(obj_set_call(target, prop, lvgl_version=lvgl_version))

    if embed_font and widget.kind.value != "keyboard" and not has_font_size:
        source.line(f"lv_obj_set_style_text_font({control}, &ui_project_font, LV_PART_MAIN);")
    emit_entry(source, control, widget.entry, widget.entry_ms, obj)
