#!/usr/bin/env python3
"""Full-pipeline component emission for Generator API v3."""
from __future__ import annotations

from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import BindingKind, LayoutKind, StylePart, StyleState, WidgetKind
from codegen.v3.ir import ComponentIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.emitters._util import collect_bindings, enum_token, fingerprint, size_expr, style_prop_payload
from codegen.v3.emitters.styles import collect_style_pools, emit_style_statics, obj_set_call
from codegen.c_support import BEGIN, END, c_utf8_string
from codegen.v3.emitters.widgets import emit_image_source
from domain.identifiers import image_symbol


def _comp_widget_access(widget: WidgetIR) -> str:
    return f"comp->widgets.{widget.c_ident}"


def _comp_internal_access(ident: str) -> str:
    return f"comp->internal.{ident}"


def _creator(widget: WidgetIR) -> str:
    if widget.kind == WidgetKind.COMPONENT:
        raise ValueError(f"nested components not supported yet at {widget.dsl_path}")
    if widget.kind == WidgetKind.IMAGE and widget.asset and widget.asset.lower().endswith(".gif"):
        return "lv_gif_create"
    return DEFAULT_REGISTRY.get(widget.kind).creator


def _component_binding_prefix(component: ComponentIR) -> str:
    return f"UI_COMPONENT_{component.name.upper()}"


def _emit_component_binding_declarations(header: CWriter, component: ComponentIR, fake_page: PageIR, type_name: str) -> None:
    bindings = collect_bindings(fake_page)
    prefix = _component_binding_prefix(component)
    # Public ports are intentionally separate from per-child setter keys.  A
    # page instance wires these names in the binding table; component code can
    # therefore be reused without knowing any device point IDs.
    header.blank()
    header.comment("Public component data ports; device point wiring lives in the Binding Runtime.")
    header.begin_block("typedef enum")
    header.line(f"{prefix}_PORT_NONE = 0,")
    for port in component.data_ports:
        port_id = str(port.get("id") or "") if isinstance(port, dict) else ""
        if port_id:
            header.line(f"{enum_token(prefix + '_PORT', port_id)},")
    header.end_block(f" {prefix.lower()}_port_key_t;")
    header.line(f"#define {prefix}_PORT_COUNT {len(component.data_ports)}u")
    for kind in ("text", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"):
        seen: set[str] = set()
        keys: list[str] = []
        for _widget, binding in bindings.get(kind, []):
            token = enum_token(f"{prefix}_{kind.upper()}", binding.key)
            if token not in seen:
                seen.add(token)
                keys.append(token)
        header.blank()
        header.begin_block("typedef enum")
        header.line(f"{prefix}_{kind.upper()}_NONE = 0,")
        for token in keys:
            header.line(f"{token},")
        header.end_block(f" {prefix.lower()}_{kind}_key_t;")
    header.blank()
    header.line(f"bool ui_component_{component.name}_set_text({type_name} *comp, {prefix.lower()}_text_key_t key, const char *value);")
    header.line(f"bool ui_component_{component.name}_set_value({type_name} *comp, {prefix.lower()}_value_key_t key, int32_t value);")
    header.line(f"bool ui_component_{component.name}_set_checked({type_name} *comp, {prefix.lower()}_checked_key_t key, bool checked);")
    header.line(f"bool ui_component_{component.name}_set_visible({type_name} *comp, {prefix.lower()}_visible_key_t key, bool visible);")
    header.line(f"bool ui_component_{component.name}_set_enabled({type_name} *comp, {prefix.lower()}_enabled_key_t key, bool enabled);")
    header.line(f"bool ui_component_{component.name}_set_asset({type_name} *comp, {prefix.lower()}_asset_key_t key, const void *asset);")
    header.line(f"bool ui_component_{component.name}_set_bg_color({type_name} *comp, {prefix.lower()}_bg_color_key_t key, uint32_t color);")
    header.line(f"bool ui_component_{component.name}_set_text_color({type_name} *comp, {prefix.lower()}_text_color_key_t key, uint32_t color);")
    value_types = {
        BindingKind.TEXT: "const char *", BindingKind.OPTIONS: "const char *",
        BindingKind.VALUE: "int32_t", BindingKind.CHECKED: "bool",
        BindingKind.VISIBLE: "bool", BindingKind.ENABLED: "bool",
        BindingKind.ASSET: "const void *", BindingKind.BG_COLOR: "uint32_t",
        BindingKind.TEXT_COLOR: "uint32_t",
    }
    for widget in component.widgets:
        for binding in widget.bindings:
            if "/external_control/" in binding.dsl_path and binding.kind in value_types:
                header.line(f"bool ui_component_{component.name}_{widget.c_ident}_set_{binding.kind.value}({type_name} *comp, {value_types[binding.kind]} value);")


def _emit_component_binding_setters(source: CWriter, component: ComponentIR, fake_page: PageIR, type_name: str) -> None:
    bindings = collect_bindings(fake_page)
    prefix = _component_binding_prefix(component)

    def emit_setter(kind: str, value_type: str, body) -> None:
        source.blank()
        source.begin_block(f"bool ui_component_{component.name}_set_{kind}({type_name} *comp, {prefix.lower()}_{kind}_key_t key, {value_type} value)")
        source.line("if (!comp || !comp->initialized) return false;")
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
                if other_binding.key == binding.key:
                    body(other_widget, other_binding)
            source.line("return true;")
            source._indent -= 1
        source.line("default: return false;")
        source.end_block()
        source.end_block()

    def text_body(widget: WidgetIR, binding: Any) -> None:
        obj = _comp_widget_access(widget)
        if widget.kind == WidgetKind.BUTTON and widget.button_label_ident:
            source.line(f"if (comp->internal.{widget.button_label_ident}) lv_label_set_text(comp->internal.{widget.button_label_ident}, value);")
            return
        cap = DEFAULT_REGISTRY.get(widget.kind)
        if binding.kind == BindingKind.OPTIONS or widget.kind in {WidgetKind.DROPDOWN, WidgetKind.ROLLER}:
            if widget.kind == WidgetKind.ROLLER:
                source.line(f"if ({obj}) lv_roller_set_options({obj}, value, LV_ROLLER_MODE_NORMAL);")
            elif widget.kind == WidgetKind.DROPDOWN:
                source.line(f"if ({obj}) lv_dropdown_set_options({obj}, value);")
            return
        if cap.text_setter:
            source.line(f"if ({obj}) {cap.text_setter}({obj}, value);")

    def value_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        cap = DEFAULT_REGISTRY.get(widget.kind)
        if not cap.value_setter:
            return
        if widget.kind == WidgetKind.ARC:
            source.line(f"if ({obj}) {cap.value_setter}({obj}, value);")
            if widget.arc_label_ident:
                source.line("{ char buf[16]; lv_snprintf(buf, sizeof(buf), \"%d\", (int)value);")
                source.line(f"  if (comp->internal.{widget.arc_label_ident}) lv_label_set_text(comp->internal.{widget.arc_label_ident}, buf); }}")
        else:
            source.line(f"if ({obj}) {cap.value_setter}({obj}, value, LV_ANIM_OFF);")

    def checked_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        source.line(f"if ({obj}) {{ if (value) lv_obj_add_state({obj}, LV_STATE_CHECKED); else lv_obj_remove_state({obj}, LV_STATE_CHECKED); }}")

    def visible_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        source.line(f"if ({obj}) {{ if (value) lv_obj_remove_flag({obj}, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag({obj}, LV_OBJ_FLAG_HIDDEN); }}")

    def enabled_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        source.line(f"if ({obj}) {{ if (value) lv_obj_remove_state({obj}, LV_STATE_DISABLED); else lv_obj_add_state({obj}, LV_STATE_DISABLED); }}")

    def asset_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        if widget.kind == WidgetKind.IMAGE:
            source.line(f"if ({obj}) lv_image_set_src({obj}, value);")

    def bg_color_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        source.line(f"if ({obj}) lv_obj_set_style_bg_color({obj}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    def text_color_body(widget: WidgetIR, _binding: Any) -> None:
        obj = _comp_widget_access(widget)
        source.line(f"if ({obj}) lv_obj_set_style_text_color({obj}, lv_color_hex(value), LV_PART_MAIN | LV_STATE_DEFAULT);")

    emit_setter("text", "const char *", text_body)
    emit_setter("value", "int32_t", value_body)
    emit_setter("checked", "bool", checked_body)
    emit_setter("visible", "bool", visible_body)
    emit_setter("enabled", "bool", enabled_body)
    emit_setter("asset", "const void *", asset_body)
    emit_setter("bg_color", "uint32_t", bg_color_body)
    emit_setter("text_color", "uint32_t", text_color_body)
    value_types = {
        BindingKind.TEXT: "const char *", BindingKind.OPTIONS: "const char *",
        BindingKind.VALUE: "int32_t", BindingKind.CHECKED: "bool",
        BindingKind.VISIBLE: "bool", BindingKind.ENABLED: "bool",
        BindingKind.ASSET: "const void *", BindingKind.BG_COLOR: "uint32_t",
        BindingKind.TEXT_COLOR: "uint32_t",
    }
    for widget in component.widgets:
        for binding in widget.bindings:
            if "/external_control/" not in binding.dsl_path or binding.kind not in value_types:
                continue
            setter_kind = "text" if binding.kind == BindingKind.OPTIONS else binding.kind.value
            token = enum_token(f"{prefix}_{setter_kind.upper()}", binding.key)
            source.blank()
            source.begin_block(f"bool ui_component_{component.name}_{widget.c_ident}_set_{binding.kind.value}({type_name} *comp, {value_types[binding.kind]} value)")
            source.line(f"return ui_component_{component.name}_set_{setter_kind}(comp, {token}, value);")
            source.end_block()


def emit_component_files(project: ProjectIR, component: ComponentIR) -> tuple[str, str]:
    from codegen.v3.emitters.events import emit_component_event_callbacks, emit_component_event_registrations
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
    if project.generator_api_version >= 4:
        header.line("typedef struct ui_router_t ui_router_t;")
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
    if project.generator_api_version >= 4:
        header.line("ui_router_t *router;")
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
    router_arg = "ui_router_t *router, " if project.generator_api_version >= 4 else ""
    header.line(f"UI_API bool ui_component_{name}_init({type_name} *comp, {router_arg}lv_obj_t *parent, int w, int h, const {props_type} *props);")
    header.line(f"UI_API void ui_component_{name}_deinit({type_name} *comp);")
    header.line(f"UI_API bool ui_component_{name}_apply_props({type_name} *comp, const {props_type} *props);")
    header.line(f"UI_API lv_obj_t *ui_component_{name}_root(const {type_name} *comp);")
    _emit_component_binding_declarations(header, component, fake_page, type_name)

    source = CWriter()
    source.comment(f"Generated component source v{project.generator_api_version}: {name}")
    source.include_local(f"ui_component_{name}.h")
    if project.generator_api_version >= 4:
        source.include_local("ui_router.h")
    source.include_sys("string.h")
    for symbol in sorted({image_symbol(widget.asset) for widget in component.widgets
                          if widget.kind == WidgetKind.IMAGE and widget.asset}):
        source.line(f"LV_IMAGE_DECLARE({symbol});")
    source.blank()
    source.line(BEGIN)
    emit_style_statics(source, pools)
    if project.generator_api_version >= 4:
        emit_component_event_callbacks(source, component, project)

    source.begin_block(
        f"UI_API bool ui_component_{name}_init({type_name} *comp, {router_arg}lv_obj_t *parent, int w, int h, "
        f"const {props_type} *props)"
    )
    source.line("if (!comp || !parent) return false;")
    source.line("if (comp->initialized) return false;")
    source.line("memset(comp, 0, sizeof(*comp));")
    if project.generator_api_version >= 4:
        source.line("comp->router = router;")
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
    if project.generator_api_version >= 4:
        emit_component_event_registrations(source, component)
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

    _emit_component_binding_setters(source, component, fake_page, type_name)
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
    if widget.kind == WidgetKind.IMAGE and widget.asset:
        emit_image_source(source, widget, obj)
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
        if prop.name == "font_size":
            size = int(prop.value)
            source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
            source.line(f"lv_obj_set_style_text_font({obj}, &lv_font_montserrat_{size}, LV_PART_MAIN | LV_STATE_DEFAULT);")
            source.line("#endif")
            continue
        source.line(obj_set_call(obj, prop))
