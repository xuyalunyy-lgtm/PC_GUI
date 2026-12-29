#!/usr/bin/env python3
"""Widget create / configure emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.preview_hooks import LivePreview, emit_demo_call
from codegen.component_props import instance_fields
from codegen.widget_content import content_parent, emit_content, emit_initial_state, emit_scroll_policy
from codegen.widget_emit_shared import (
    emit_keyboard_config,
    emit_range_widget,
    emit_text_options_widget,
    emit_textarea_config,
)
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
from codegen.framed import emit_follow_state_callback, follow_state_registration
from codegen.v3.emitters.styles import StylePoolPlan, emit_widget_styles, frame_follows_state, sets_main_font
from codegen.c_support import c_utf8_string
from codegen.pipeline import center_in_parent, emit_gif_source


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
    pool_plan: StylePoolPlan,
    *,
    embed_font: bool,
    live_preview: LivePreview,
) -> None:
    source.source_marker(widget.dsl_path, entity="widget", object_id=widget.object_id)
    parent_c = parents.get(widget.parent_id, "page->root")
    parent_is_flex = widget.parent_id in flex_parents
    skip_pos = parent_is_flex or widget.grid is not None or widget.kind == WidgetKind.KEYBOARD
    obj = widget_access(widget)

    failure = f"{{ ui_page_{page.name}_deinit(page); return false; }}"
    if widget.visual_ident:
        # The frame draws the card; the style-less content object holds the children
        # at the container's outer origin (codegen.framed).
        vis = internal_access(widget.visual_ident)
        source.line(f"{vis} = lv_obj_create({parent_c});")
        source.line(f"if (!{vis}) {failure}")
        if not skip_pos:
            source.line(f"lv_obj_set_pos({vis}, {size_expr(widget.x)}, {size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({vis}, {size_expr(widget.width)}, {size_expr(widget.height)});")
        source.line(f"lv_obj_remove_flag({vis}, LV_OBJ_FLAG_SCROLLABLE);")
        source.line(f"{obj} = lv_obj_create({parent_c});")
        source.line(f"if (!{obj}) {failure}")
        source.line(f"lv_obj_remove_style_all({obj});")
    elif widget.kind == WidgetKind.COMPONENT:
        if not widget.component_name:
            raise ValueError(f"component widget missing component name at {widget.dsl_path}")
        comp_storage = f"page->components.{widget.c_ident}"
        router_arg = "page->router, " if project.generator_api_version >= 4 else ""
        if widget.component_props:
            component = next(c for c in project.components if c.name == widget.component_name)
            fields = instance_fields(component, widget.component_props)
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

    if not widget.visual_ident:
        source.line(f"if (!{obj}) {failure}")
    if widget.kind != WidgetKind.KEYBOARD and widget.kind != WidgetKind.COMPONENT:
        if not skip_pos:
            source.line(f"lv_obj_set_pos({obj}, {size_expr(widget.x)}, {size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({obj}, {size_expr(widget.width)}, {size_expr(widget.height)});")
    elif widget.kind == WidgetKind.COMPONENT and not skip_pos:
        source.line(f"lv_obj_set_pos({obj}, {size_expr(widget.x)}, {size_expr(widget.y)});")
    parents[widget.object_id] = content_parent(obj, widget.content)

    if widget.kind in {WidgetKind.CONTAINER, WidgetKind.CUSTOM_CONTAINER}:
        if widget.scrollable:
            source.line(f"lv_obj_add_flag({obj}, LV_OBJ_FLAG_SCROLLABLE);")
        else:
            source.line(f"lv_obj_remove_flag({obj}, LV_OBJ_FLAG_SCROLLABLE);")

    configure_widget(source, widget, obj, failure=f"ui_page_{page.name}_deinit(page); return false;")
    emit_content(source, obj, widget.content, version=project.lvgl_version, value=widget.value, embed_font=embed_font,
                 failure=f"ui_page_{page.name}_deinit(page); return false;")
    emit_layout(source, widget)
    emit_grid_cell(source, widget)
    emit_widget_styles(
        source,
        widget,
        pool_plan,
        embed_font=embed_font,
    )
    if frame_follows_state(pool_plan, widget):
        source.line(follow_state_registration(obj, internal_access(widget.visual_ident), project.lvgl_version))
    if embed_font and widget.kind == WidgetKind.COMPONENT and sets_main_font(pool_plan, widget):
        # The component root sets the project font as a local style (for instances
        # the firmware creates itself), and a local style outranks the instance's.
        source.line(f"lv_obj_remove_local_style_prop({obj}, LV_STYLE_TEXT_FONT, LV_PART_MAIN);")

    if live_preview:
        source.line(f"ui_sim_widget_created({obj});")
        if widget.visual_ident:
            source.line(f"ui_sim_widget_created({internal_access(widget.visual_ident)});")
        emit_demo_call(source, live_preview, "pages", page.name, widget.object_id, obj)


def emit_image_source(source: CWriter, widget: WidgetIR, obj: str) -> None:
    assert widget.asset is not None
    symbol = image_symbol(widget.asset)
    if widget.asset.lower().endswith(".gif"):
        emit_gif_source(source, obj, symbol)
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


def configure_widget(source: CWriter, widget: WidgetIR, obj: str, *, internal=internal_access, prop_label=False,
                     failure: str | None = None) -> None:
    emit_scroll_policy(source, obj, widget.scroll_policy)
    if widget.kind == WidgetKind.LABEL and widget.text is not None and not prop_label:
        source.line(f"lv_label_set_text_static({obj}, {c_utf8_string(widget.text)});")
    if widget.button_label_ident:
        label = internal(widget.button_label_ident)
        source.line(f"{label} = lv_label_create({obj});")
        if failure:
            # lv_label_create returns NULL when LVGL is out of memory; using it would halt in an assert.
            source.line(f"if (!{label}) {{ {failure} }}")
        source.line(f"lv_label_set_text_static({label}, {c_utf8_string(widget.text or '')});")
        center_in_parent(source, label)
    if widget.kind == WidgetKind.IMAGE and widget.asset:
        emit_image_source(source, widget, obj)
    if widget.kind in {WidgetKind.SLIDER, WidgetKind.BAR, WidgetKind.ARC}:
        mn = widget.min_value if widget.min_value is not None else 0
        mx = widget.max_value if widget.max_value is not None else 100
        val = widget.value if widget.value is not None else mn
        emit_range_widget(
            source, widget.kind.value, obj,
            min_value=mn, max_value=mx, value=val,
            arc_label_expr=internal(widget.arc_label_ident) if widget.arc_label_ident else None,
            arc_label_text=widget.text,
            arc_label_fail=f"{{ {failure} }}" if failure else None,
        )
    emit_text_options_widget(source, widget.kind.value, obj, text=widget.text, selected=widget.value)
    if widget.kind == WidgetKind.TEXTAREA:
        height_px = widget.height.value if isinstance(widget.height, PixelSize) else 0
        emit_textarea_config(source, obj, height_px=height_px, placeholder=widget.placeholder)
    if widget.kind == WidgetKind.KEYBOARD:
        emit_keyboard_config(source, obj, height_px=widget.height.value if isinstance(widget.height, PixelSize) else 120)
    emit_initial_state(source, obj, widget.kind.value, widget.checked, widget.value)


def emit_all_widgets(
    source: CWriter,
    page: PageIR,
    project: ProjectIR,
    *,
    embed_font: bool,
    live_preview: LivePreview,
    pool_plan: StylePoolPlan,
) -> None:
    parents: dict[str | None, str] = {None: "page->root"}
    flex_parents = flex_parent_ids(page)
    for widget in page.widgets:
        emit_widget_create(
            source, page, project, widget, parents, flex_parents, pool_plan,
            embed_font=embed_font, live_preview=live_preview,
        )


def emit_frame_state_callback(source: CWriter, widgets, pool_plan: StylePoolPlan, lvgl_version: str) -> None:
    """Define the frame state callback once per source file that registers it."""
    if any(frame_follows_state(pool_plan, widget) for widget in widgets):
        emit_follow_state_callback(source, lvgl_version)
