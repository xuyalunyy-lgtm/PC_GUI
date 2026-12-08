#!/usr/bin/env python3
"""Widget create / configure emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.widget_content import content_parent, emit_content
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import WidgetKind
from codegen.v3.ir import PageIR, ProjectIR, WidgetIR
from codegen.v3.types import PixelSize
from codegen.v3.emitters._util import (
    flex_parent_ids,
    image_symbol,
    internal_access,
    size_expr,
    widget_access,
)
from codegen.v3.emitters.layout import emit_grid_cell, emit_layout
from codegen.v3.emitters.styles import StylePoolPlan, build_style_pool_plan, emit_widget_styles
from codegen.c_support import c_utf8_string


def _creator(widget: WidgetIR, project: ProjectIR) -> str:
    cap = DEFAULT_REGISTRY.get(widget.kind)
    if widget.kind == WidgetKind.IMAGE and widget.asset and str(widget.asset).lower().endswith(".gif"):
        return "lv_gif_create"
    if widget.kind == WidgetKind.COMPONENT:
        if not widget.component_name:
            raise ValueError(f"component widget missing component name at {widget.dsl_path}")
        return f"ui_component_{widget.component_name}_create"
    if project.lvgl_version == "8":
        if widget.kind == WidgetKind.BUTTON:
            return "lv_btn_create"
        if widget.kind == WidgetKind.IMAGE:
            return "lv_img_create"
    return cap.creator


def emit_widget_create(
    source: CWriter,
    page: PageIR,
    project: ProjectIR,
    widget: WidgetIR,
    parents: dict[str | None, str],
    flex_parents: set[str],
    pools: dict,
    *,
    embed_font: bool,
    live_preview: bool,
    pool_plan: StylePoolPlan | None = None,
) -> None:
    source.source_marker(widget.dsl_path, entity="widget", object_id=widget.object_id)
    parent_c = parents.get(widget.parent_id, "page->root")
    parent_is_flex = widget.parent_id in flex_parents
    skip_pos = parent_is_flex or widget.grid is not None or widget.kind == WidgetKind.KEYBOARD
    obj = widget_access(widget)

    if widget.visual_ident:
        vis = internal_access(widget.visual_ident)
        source.line(f"{vis} = lv_obj_create({parent_c});")
        if not skip_pos:
            source.line(f"lv_obj_set_pos({vis}, {size_expr(widget.x)}, {size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({vis}, {size_expr(widget.width)}, {size_expr(widget.height)});")
        source.line(f"lv_obj_remove_flag({vis}, LV_OBJ_FLAG_SCROLLABLE);")
        source.line(f"{obj} = lv_obj_create({parent_c});")
        source.line(f"lv_obj_remove_style_all({obj});")
        source.line(f"lv_obj_set_style_pad_all({obj}, 0, LV_PART_MAIN);")
    elif widget.kind == WidgetKind.COMPONENT:
        if not widget.component_name:
            raise ValueError(f"component widget missing component name at {widget.dsl_path}")
        comp_storage = f"page->components.{widget.c_ident}"
        router_arg = "page->router, " if project.generator_api_version >= 4 else ""
        if widget.component_props:
            fields = ", ".join(f".{key} = {c_utf8_string(value)}" for key, value in widget.component_props)
            source.line(f"ui_component_{widget.component_name}_props_t {widget.c_ident}_props = {{ {fields} }};")
            source.line(
                f"if (!ui_component_{widget.component_name}_init(&{comp_storage}, {router_arg}{parent_c}, "
                f"{size_expr(widget.width)}, {size_expr(widget.height)}, &{widget.c_ident}_props)) {{"
            )
        else:
            source.line(
                f"if (!ui_component_{widget.component_name}_init(&{comp_storage}, {router_arg}{parent_c}, "
                f"{size_expr(widget.width)}, {size_expr(widget.height)}, NULL)) {{"
            )
        source._indent += 1
        source.line(f"ui_page_{page.name}_deinit(page);")
        source.line("return false;")
        source._indent -= 1
        source.line("}")
        source.line(f"{obj} = ui_component_{widget.component_name}_root(&{comp_storage});")
    else:
        source.line(f"{obj} = {_creator(widget, project)}({parent_c});")

    source.line(f"if (!{obj}) {{ ui_page_{page.name}_deinit(page); return false; }}")
    if widget.kind != WidgetKind.KEYBOARD and widget.kind != WidgetKind.COMPONENT:
        if not skip_pos:
            source.line(f"lv_obj_set_pos({obj}, {size_expr(widget.x)}, {size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({obj}, {size_expr(widget.width)}, {size_expr(widget.height)});")
    elif widget.kind == WidgetKind.COMPONENT and not skip_pos:
        source.line(f"lv_obj_set_pos({obj}, {size_expr(widget.x)}, {size_expr(widget.y)});")
    parents[widget.object_id] = content_parent(obj, widget.content)

    if widget.kind in {WidgetKind.CONTAINER, WidgetKind.CUSTOM_CONTAINER} and not widget.visual_ident:
        if widget.scrollable:
            source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_SCROLLABLE);")
        else:
            source.line(f"lv_obj_remove_flag({obj}, LV_OBJ_FLAG_SCROLLABLE);")

    configure_widget(source, widget, obj)
    emit_content(source, obj, widget.content, version=project.lvgl_version, value=widget.value,
                 failure=f"ui_page_{page.name}_deinit(page); return false;")
    emit_layout(source, widget)
    emit_grid_cell(source, widget)
    emit_widget_styles(
        source,
        widget,
        pools,
        embed_font=embed_font,
        pool_plan=pool_plan,
        lvgl_version=project.lvgl_version,
    )

    if live_preview:
        source.line(f'ui_live_register("{widget.object_id}", {obj});')
        if widget.visual_ident:
            source.line(f'ui_live_register("{widget.object_id}__visual", {internal_access(widget.visual_ident)});')


def emit_image_source(source: CWriter, widget: WidgetIR, obj: str) -> None:
    assert widget.asset is not None
    symbol = image_symbol(widget.asset)
    if widget.asset.lower().endswith(".gif"):
        source.line(f"lv_gif_set_color_format({obj}, LV_COLOR_FORMAT_ARGB8888);")
        source.line(f"lv_gif_set_src({obj}, &{symbol});")
    else:
        source.line(f"lv_image_set_src({obj}, &{symbol});")
    align = {
        "contain": "LV_IMAGE_ALIGN_CONTAIN",
        "stretch": "LV_IMAGE_ALIGN_STRETCH",
        "cover": "LV_IMAGE_ALIGN_COVER",
        "center": "LV_IMAGE_ALIGN_CENTER",
    }.get(str(widget.image_align or "contain"), "LV_IMAGE_ALIGN_CONTAIN")
    source.line(f"lv_image_set_inner_align({obj}, {align});")
    if widget.image_scale != 256:
        source.line(f"lv_image_set_scale({obj}, {widget.image_scale});")


def configure_widget(source: CWriter, widget: WidgetIR, obj: str, *, internal=internal_access, prop_label=False) -> None:
    if widget.kind == WidgetKind.LABEL and widget.text is not None and not prop_label:
        source.line(f"lv_label_set_text({obj}, {c_utf8_string(widget.text)});")
    if widget.button_label_ident:
        label = internal(widget.button_label_ident)
        source.line(f"{label} = lv_label_create({obj});")
        source.line(f"lv_label_set_text({label}, {c_utf8_string(widget.text or '')});")
        source.line(f"lv_obj_center({label});")
    if widget.kind == WidgetKind.IMAGE and widget.asset:
        emit_image_source(source, widget, obj)
    if widget.kind in {WidgetKind.SLIDER, WidgetKind.BAR, WidgetKind.ARC}:
        mn = widget.min_value if widget.min_value is not None else 0
        mx = widget.max_value if widget.max_value is not None else 100
        val = widget.value if widget.value is not None else mn
        source.line(f"lv_{widget.kind.value}_set_range({obj}, {mn}, {mx});")
        if widget.kind == WidgetKind.ARC:
            source.line(f"lv_arc_set_value({obj}, {val});")
            if widget.arc_label_ident:
                label = internal(widget.arc_label_ident)
                label_text = widget.text if widget.text is not None else str(val)
                source.line(f"{label} = lv_label_create({obj});")
                source.line(f"lv_label_set_text({label}, {c_utf8_string(label_text)});")
                source.line(f"lv_obj_center({label});")
        else:
            source.line(f"lv_{widget.kind.value}_set_value({obj}, {val}, LV_ANIM_OFF);")
        if widget.kind == WidgetKind.BAR:
            source.line(f"lv_obj_remove_flag({obj}, LV_OBJ_FLAG_CLICKABLE);")
    if widget.kind in {WidgetKind.CHECKBOX, WidgetKind.DROPDOWN, WidgetKind.ROLLER, WidgetKind.TEXTAREA} and widget.text is not None:
        setters = {
            WidgetKind.CHECKBOX: "lv_checkbox_set_text",
            WidgetKind.DROPDOWN: "lv_dropdown_set_options",
            WidgetKind.ROLLER: "lv_roller_set_options",
            WidgetKind.TEXTAREA: "lv_textarea_set_text",
        }
        extra = ", LV_ROLLER_MODE_NORMAL" if widget.kind == WidgetKind.ROLLER else ""
        source.line(f"{setters[widget.kind]}({obj}, {c_utf8_string(widget.text)}{extra});")
    if widget.kind == WidgetKind.DROPDOWN and widget.value is not None:
        source.line(f"lv_dropdown_set_selected({obj}, {max(0, int(widget.value))});")
    if widget.kind == WidgetKind.ROLLER and widget.value is not None:
        source.line(f"lv_roller_set_selected({obj}, {max(0, int(widget.value))}, LV_ANIM_OFF);")
    if widget.kind == WidgetKind.TEXTAREA:
        height_px = widget.height.value if isinstance(widget.height, PixelSize) else 0
        if height_px and height_px <= 56:
            source.line(f"lv_textarea_set_one_line({obj}, true);")
        if widget.placeholder:
            source.line(f"lv_textarea_set_placeholder_text({obj}, {c_utf8_string(widget.placeholder)});")
    if widget.kind == WidgetKind.KEYBOARD:
        kb_h = max(widget.height.value if isinstance(widget.height, PixelSize) else 120, 120)
        source.line(f"lv_obj_set_size({obj}, LV_PCT(100), {kb_h});")
        source.line(f"lv_obj_align({obj}, LV_ALIGN_BOTTOM_MID, 0, 0);")
        source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_FLOATING);")
        source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
    if widget.checked is True and widget.kind in {WidgetKind.SWITCH, WidgetKind.CHECKBOX}:
        source.line(f"lv_obj_add_state({obj}, LV_STATE_CHECKED);")


def emit_all_widgets(
    source: CWriter,
    page: PageIR,
    project: ProjectIR,
    *,
    embed_font: bool,
    live_preview: bool,
    pool_plan: StylePoolPlan | None = None,
) -> dict:
    plan = pool_plan if pool_plan is not None else build_style_pool_plan(page)
    pools = plan.pools
    parents: dict[str | None, str] = {None: "page->root"}
    flex_parents = flex_parent_ids(page)
    for widget in page.widgets:
        emit_widget_create(
            source, page, project, widget, parents, flex_parents, pools,
            embed_font=embed_font, live_preview=live_preview, pool_plan=plan,
        )
    return pools
