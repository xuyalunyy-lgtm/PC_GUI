#!/usr/bin/env python3
"""Full-pipeline component emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import LayoutKind, StylePart, StyleState, WidgetKind
from codegen.v3.ir import ComponentIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.emitters._util import fingerprint, size_expr, style_prop_payload
from codegen.v3.emitters.styles import collect_style_pools, emit_style_statics, obj_set_call
from ui_productivity import BEGIN, END, c_utf8_string


def _comp_widget_access(widget: WidgetIR) -> str:
    return f"comp->widgets.{widget.c_ident}"


def _comp_internal_access(ident: str) -> str:
    return f"comp->internal.{ident}"


def _creator(widget: WidgetIR) -> str:
    if widget.kind == WidgetKind.COMPONENT:
        raise ValueError(f"nested components not supported yet at {widget.dsl_path}")
    return DEFAULT_REGISTRY.get(widget.kind).creator


def emit_component_files(project: ProjectIR, component: ComponentIR) -> tuple[str, str]:
    name = component.name
    type_name = f"ui_component_{name}_t"
    props_type = f"ui_component_{name}_props_t"
    fake_page = PageIR(
        dsl_path=component.dsl_path,
        name=name,
        c_ident=component.c_ident,
        widgets=component.widgets,
        callback_names=(),
    )
    pools = collect_style_pools(fake_page)

    header = CWriter()
    header.comment(f"Generated component API v{project.generator_api_version}: {name}")
    header.line("#pragma once")
    header.include_local("lvgl.h")
    header.include_local("ui_common.h")
    header.blank()
    header.begin_block("typedef struct")
    if component.props:
        for key, _ in component.props:
            header.line(f"const char *{key};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(f" {props_type};")
    header.blank()
    header.begin_block(f"typedef struct {type_name}")
    header.line("lv_obj_t *root;")
    header.begin_block("struct")
    if component.widgets:
        for widget in component.widgets:
            header.line(f"lv_obj_t *{widget.c_ident};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(" widgets;")
    header.begin_block("struct")
    internals: list[str] = []
    for widget in component.widgets:
        if widget.visual_ident:
            internals.append(widget.visual_ident)
        if widget.button_label_ident:
            internals.append(widget.button_label_ident)
        if widget.arc_label_ident:
            internals.append(widget.arc_label_ident)
    if internals:
        for ident in internals:
            header.line(f"lv_obj_t *{ident};")
    else:
        header.line("uint8_t _unused;")
    header.end_block(" internal;")
    header.line("bool initialized;")
    header.end_block(f" {type_name};")
    header.blank()
    header.line(
        f"UI_API bool ui_component_{name}_init({type_name} *comp, lv_obj_t *parent, int w, int h, "
        f"const {props_type} *props);"
    )
    header.line(f"UI_API void ui_component_{name}_deinit({type_name} *comp);")
    header.line(f"UI_API bool ui_component_{name}_apply_props({type_name} *comp, const {props_type} *props);")
    header.line(f"UI_API lv_obj_t *ui_component_{name}_root(const {type_name} *comp);")

    source = CWriter()
    source.comment(f"Generated component source v{project.generator_api_version}: {name}")
    source.include_local(f"ui_component_{name}.h")
    source.include_sys("string.h")
    source.blank()
    source.line(BEGIN)
    emit_style_statics(source, pools)

    source.begin_block(
        f"UI_API bool ui_component_{name}_init({type_name} *comp, lv_obj_t *parent, int w, int h, "
        f"const {props_type} *props)"
    )
    source.line("if (!comp || !parent) return false;")
    source.line("if (comp->initialized) return false;")
    source.line("memset(comp, 0, sizeof(*comp));")
    if pools:
        source.line("ui_styles_init();")
    source.line("comp->root = lv_obj_create(parent);")
    source.line("if (!comp->root) return false;")
    source.line("lv_obj_set_size(comp->root, w, h);")
    source.line("lv_obj_remove_flag(comp->root, LV_OBJ_FLAG_SCROLLABLE);")

    parents: dict[str | None, str] = {None: "comp->root"}
    flex_parents = {w.object_id for w in component.widgets if w.layout_kind == LayoutKind.FLEX}
    prop_map = dict(component.props)

    for widget in component.widgets:
        source.source_marker(widget.dsl_path, entity="component_widget", object_id=widget.object_id)
        parent_c = parents.get(widget.parent_id, "comp->root")
        parent_is_flex = widget.parent_id in flex_parents
        skip_pos = parent_is_flex or widget.grid is not None
        obj = _comp_widget_access(widget)
        if widget.visual_ident:
            vis = _comp_internal_access(widget.visual_ident)
            source.line(f"{vis} = lv_obj_create({parent_c});")
            if not skip_pos:
                source.line(f"lv_obj_set_pos({vis}, {size_expr(widget.x)}, {size_expr(widget.y)});")
            source.line(f"lv_obj_set_size({vis}, {size_expr(widget.width)}, {size_expr(widget.height)});")
            source.line(f"{obj} = lv_obj_create({parent_c});")
            source.line(f"lv_obj_remove_style_all({obj});")
        else:
            source.line(f"{obj} = {_creator(widget)}({parent_c});")
        source.line(f"if (!{obj}) {{ ui_component_{name}_deinit(comp); return false; }}")
        if not skip_pos:
            source.line(f"lv_obj_set_pos({obj}, {size_expr(widget.x)}, {size_expr(widget.y)});")
        source.line(f"lv_obj_set_size({obj}, {size_expr(widget.width)}, {size_expr(widget.height)});")
        parents[widget.object_id] = obj
        _configure_component_widget(source, widget, obj)
        _emit_comp_layout(source, widget, obj)
        if widget.grid is not None:
            cell = widget.grid
            source.line(
                f"lv_obj_set_grid_cell({obj}, "
                f"LV_GRID_ALIGN_{cell.x_align.value.upper()}, {cell.column}, {cell.column_span}, "
                f"LV_GRID_ALIGN_{cell.y_align.value.upper()}, {cell.row}, {cell.row_span});"
            )
        _emit_comp_styles(source, widget, pools)

    source.line(
        f"if (!ui_component_{name}_apply_props(comp, props)) {{ "
        f"ui_component_{name}_deinit(comp); return false; }}"
    )
    source.line("comp->initialized = true;")
    source.line("return true;")
    source.end_block()

    source.blank()
    source.begin_block(f"UI_API void ui_component_{name}_deinit({type_name} *comp)")
    source.line("if (!comp) return;")
    source.line("if (comp->root) lv_obj_delete(comp->root);")
    source.line("memset(comp, 0, sizeof(*comp));")
    source.end_block()

    source.blank()
    source.begin_block(f"UI_API bool ui_component_{name}_apply_props({type_name} *comp, const {props_type} *props)")
    source.line("if (!comp) return false;")
    for widget in component.widgets:
        if widget.kind != WidgetKind.LABEL or widget.text is None:
            continue
        text = widget.text
        obj = _comp_widget_access(widget)
        if text.startswith("{{") and text.endswith("}}"):
            key = text[2:-2]
            default = c_utf8_string(prop_map.get(key, ""))
            source.line(
                f"if ({obj}) lv_label_set_text({obj}, (props && props->{key}) ? props->{key} : {default});"
            )
    source.line("return true;")
    source.end_block()

    source.blank()
    source.begin_block(f"UI_API lv_obj_t *ui_component_{name}_root(const {type_name} *comp)")
    source.line("return (comp && comp->initialized) ? comp->root : NULL;")
    source.end_block()
    source.line(END)
    return header.text(), source.text()


def _configure_component_widget(source: CWriter, widget: WidgetIR, obj: str) -> None:
    if widget.kind == WidgetKind.LABEL and widget.text is not None:
        text = widget.text
        if not (text.startswith("{{") and text.endswith("}}")):
            source.line(f"lv_label_set_text({obj}, {c_utf8_string(text)});")
    if widget.button_label_ident:
        label = _comp_internal_access(widget.button_label_ident)
        source.line(f"{label} = lv_label_create({obj});")
        source.line(f"lv_label_set_text({label}, {c_utf8_string(widget.text or '')});")
        source.line(f"lv_obj_center({label});")
    if widget.kind in {WidgetKind.SLIDER, WidgetKind.BAR, WidgetKind.ARC}:
        mn = widget.min_value if widget.min_value is not None else 0
        mx = widget.max_value if widget.max_value is not None else 100
        val = widget.value if widget.value is not None else mn
        source.line(f"lv_{widget.kind.value}_set_range({obj}, {mn}, {mx});")
        if widget.kind == WidgetKind.ARC:
            source.line(f"lv_arc_set_value({obj}, {val});")
        else:
            source.line(f"lv_{widget.kind.value}_set_value({obj}, {val}, LV_ANIM_OFF);")
    if widget.checked is True and widget.kind in {WidgetKind.SWITCH, WidgetKind.CHECKBOX}:
        source.line(f"lv_obj_add_state({obj}, LV_STATE_CHECKED);")


def _emit_comp_layout(source: CWriter, widget: WidgetIR, obj: str) -> None:
    if widget.layout_kind == LayoutKind.FLEX and widget.layout is not None:
        flow = widget.layout.flow.value.upper()
        source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_FLEX);")
        source.line(f"lv_obj_set_flex_flow({obj}, LV_FLEX_FLOW_{flow});")
    elif widget.layout_kind == LayoutKind.GRID and widget.layout is not None:
        source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_GRID);")


def _emit_comp_styles(source: CWriter, widget: WidgetIR, pools: dict) -> None:
    from codegen.v3.emitters.styles import obj_set_call

    obj = _comp_widget_access(widget)
    main_default = [
        prop for prop in widget.style_props
        if prop.part == StylePart.MAIN
        and prop.state == StyleState.DEFAULT
        and prop.name != "font_size"
    ]
    pooled: set = set()
    if main_default:
        ordered = tuple(sorted(main_default, key=lambda item: item.name))
        name = fingerprint([style_prop_payload(prop) for prop in ordered])
        if name in pools:
            source.line(f"lv_obj_add_style({obj}, &ui_style_{name}, LV_PART_MAIN);")
            pooled = set(main_default)
    for prop in widget.style_props:
        if prop in pooled:
            continue
        source.line(obj_set_call(obj, prop))
