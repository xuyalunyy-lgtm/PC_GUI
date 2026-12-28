"""Route expansion and page-scoped LVGL read/write endpoints."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.emitters._data_transforms import _route_value_type, _transform_name
from codegen.v3.emitters._util import enum_token, page_prefix, page_type_name, widget_access
from codegen.v3.emitters.data_port import _binding_point, _c_string, _value_type_name
from codegen.v3.enums import BindingKind, WidgetKind
from codegen.v3.ir import ComponentIR, PageIR, ProjectIR, WidgetIR


def _binding_value_type(binding: Any) -> str:
    return {
        BindingKind.TEXT: "UI_DATA_VALUE_STRING",
        BindingKind.OPTIONS: "UI_DATA_VALUE_STRING",
        BindingKind.VALUE: "UI_DATA_VALUE_NUMBER",
        BindingKind.CHECKED: "UI_DATA_VALUE_BOOLEAN",
        BindingKind.VISIBLE: "UI_DATA_VALUE_BOOLEAN",
        BindingKind.ENABLED: "UI_DATA_VALUE_BOOLEAN",
        BindingKind.ASSET: "UI_DATA_VALUE_STRING",
        BindingKind.BG_COLOR: "UI_DATA_VALUE_COLOR",
        BindingKind.TEXT_COLOR: "UI_DATA_VALUE_COLOR",
    }[binding.kind]


def _setter_value_expr(property_name: str, value_ref: str = "value") -> str:
    """C union expression for the public UI property represented by value_ref."""
    prop = str(property_name)
    ref = value_ref if value_ref.startswith("(") else f"({value_ref})"
    if prop == "asset":
        return f"ui_data_bindings_resolve_asset(bindings, {ref}->as.string)"
    if prop in {"text", "options"}:
        return f"{ref}->as.string"
    if prop == "value":
        return f"ui_data_to_i32({ref}->as.number)"
    if prop in {"bg_color", "text_color"}:
        return f"{ref}->as.color"
    return f"{ref}->as.boolean"


def write_trigger(property_name: str, *, route: bool = False) -> str:
    """LVGL event on which a widget's value is written to its data point.

    A textarea's text is written when the user confirms it (READY). Component
    instance routes keep their historical mapping (only options on READY).
    """
    prop = str(property_name)
    if route:
        return "LV_EVENT_READY" if prop == BindingKind.OPTIONS.value else "LV_EVENT_VALUE_CHANGED"
    return "LV_EVENT_READY" if prop == BindingKind.TEXT.value else "LV_EVENT_VALUE_CHANGED"


def _emit_writer_prologue(w: CWriter, trigger: str) -> None:
    """Writers also run from ui_data_bindings_write_widget() (the private write event) for their own trigger."""
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
    w.begin_block("if (lv_event_get_code(event) == ui_data_bindings_write_event())")
    w.line("const lv_event_code_t *trigger = lv_event_get_param(event);")
    w.line(f"if (!trigger || *trigger != {trigger}) return;")
    w.end_block()


def _setter_kind(binding: Any) -> str:
    return "text" if binding.kind == BindingKind.OPTIONS else binding.kind.value


def _write_callback_name(page: PageIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_{page.name}_{widget.c_ident}_{binding.kind.value}"


def _write_component_callback_name(component: ComponentIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_component_{component.name}_{widget.c_ident}_{binding.kind.value}"


def _route_callback_name(page: PageIR, instance: WidgetIR, child: WidgetIR, property_name: str) -> str:
    return f"ui_data_write_route_{page.name}_{instance.c_ident}_{child.c_ident}_{property_name}"


def _emit_component_route_write_callback(
    w: CWriter,
    page: PageIR,
    instance: WidgetIR,
    component: ComponentIR,
    child: WidgetIR,
    property_name: str,
    point: str,
    transform_name: str | None = None,
) -> None:
    """Emit a write callback for a concrete component-instance route.

    Component definitions only know their public port.  The instance route is
    therefore the sole place where the device point is available and where a
    two-way callback can be safely bound without leaking that ID into the
    component module.
    """
    try:
        binding_kind = BindingKind(str(property_name))
    except ValueError:
        return
    callback = _route_callback_name(page, instance, child, property_name)
    value_type, expression = _read_expression(child, SimpleNamespace(kind=binding_kind))
    member = {
        "UI_DATA_VALUE_NUMBER": "number",
        "UI_DATA_VALUE_BOOLEAN": "boolean",
        "UI_DATA_VALUE_STRING": "string",
        "UI_DATA_VALUE_COLOR": "color",
    }.get(value_type)
    if member is None:
        return
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    _emit_writer_prologue(w, write_trigger(property_name, route=True))
    w.line(f"ui_data_value_t value = {{ .type = {value_type} }};")
    w.line(f"value.as.{member} = {expression};")
    if transform_name:
        w.line("ui_data_value_t transformed = {0};")
        w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
        w.line(f"if (!{transform_name}(&value, &transformed, transformed_text, sizeof(transformed_text))) return;")
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(point)}, &transformed);")
    else:
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(point)}, &value);")
    w.end_block()
    w.blank()


def _component_instances(project: ProjectIR, page: PageIR) -> list[tuple[WidgetIR, ComponentIR]]:
    components = {component.name: component for component in project.components}
    return [
        (widget, components[widget.component_name])
        for widget in page.widgets
        if widget.kind == WidgetKind.COMPONENT and widget.component_name in components
    ]


def _read_expression(widget: WidgetIR, binding: Any) -> tuple[str, str]:
    target = "lv_event_get_target(event)"
    if binding.kind == BindingKind.VALUE:
        getter = {
            WidgetKind.SLIDER: "lv_slider_get_value",
            WidgetKind.SPINBOX: "lv_spinbox_get_value",
            WidgetKind.BAR: "lv_bar_get_value",
            WidgetKind.ARC: "lv_arc_get_value",
        }.get(widget.kind)
        if getter:
            return "UI_DATA_VALUE_NUMBER", f"{getter}({target})"
    if binding.kind == BindingKind.CHECKED:
        return "UI_DATA_VALUE_BOOLEAN", f"lv_obj_has_state({target}, LV_STATE_CHECKED)"
    if binding.kind == BindingKind.TEXT and widget.kind == WidgetKind.TEXTAREA:
        return "UI_DATA_VALUE_STRING", f"lv_textarea_get_text({target})"
    if binding.kind == BindingKind.ENABLED:
        return "UI_DATA_VALUE_BOOLEAN", f"!lv_obj_has_state({target}, LV_STATE_DISABLED)"
    if binding.kind == BindingKind.BG_COLOR:
        return "UI_DATA_VALUE_COLOR", f"((uint32_t)lv_obj_get_style_bg_color({target}, LV_PART_MAIN).red << 16) | ((uint32_t)lv_obj_get_style_bg_color({target}, LV_PART_MAIN).green << 8) | (uint32_t)lv_obj_get_style_bg_color({target}, LV_PART_MAIN).blue"
    if binding.kind == BindingKind.TEXT_COLOR:
        return "UI_DATA_VALUE_COLOR", f"((uint32_t)lv_obj_get_style_text_color({target}, LV_PART_MAIN).red << 16) | ((uint32_t)lv_obj_get_style_text_color({target}, LV_PART_MAIN).green << 8) | (uint32_t)lv_obj_get_style_text_color({target}, LV_PART_MAIN).blue"
    # Validation rejects this branch, but keeping generated C safe makes an
    # imported, hand-edited DSL fail closed rather than dereference a widget.
    return "UI_DATA_VALUE_STRING", '""'


def _emit_apply_for_page(w: CWriter, project: ProjectIR, page: PageIR, transform_catalog: dict[tuple[str, str, str, str], str]) -> None:
    prefix = page_prefix(page)
    page_type = page_type_name(page)
    w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
    w._indent += 1
    w.line("{")
    w._indent += 1
    w.line(f"{page_type} *page = ui_router_page_{page.name}(bindings->router);")
    w.line("if (!page) break;")
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode not in {"read", "two_way"} or not _binding_point(binding):
                continue
            setter_kind = _setter_kind(binding)
            token = enum_token(f"{prefix}_{setter_kind.upper()}", binding.key)
            value_type = _binding_value_type(binding)
            input_value_type = next((
                _value_type_name(item.value_type)
                for item in project.data_points
                if item.point_id == _binding_point(binding)
            ), value_type)
            point_id = _binding_point(binding)
            value_expr = _setter_value_expr(binding.kind.value)
            condition = f"value->type == {input_value_type} && strcmp(point, {_c_string(point_id)}) == 0"
            transform_name = _transform_name(transform_catalog, project, point_id, binding.kind.value, binding.transform, "read")
            if transform_name:
                w.begin_block(f"if ({condition})")
                w.line("ui_data_value_t transformed = {0};")
                w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
                w.line(f"if ({transform_name}(value, &transformed, transformed_text, sizeof(transformed_text))) applied = ui_page_{page.name}_set_{setter_kind}(page, {token}, {_setter_value_expr(binding.kind.value, '(&transformed)')}) || applied;")
                w.end_block()
            else:
                w.line(f"if ({condition}) applied = ui_page_{page.name}_set_{setter_kind}(page, {token}, {value_expr}) || applied;")
    for instance, component in _component_instances(project, page):
        component_prefix = f"UI_COMPONENT_{component.name.upper()}"
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode not in {"read", "two_way"} or not _binding_point(binding):
                    continue
                setter_kind = _setter_kind(binding)
                token = enum_token(f"{component_prefix}_{setter_kind.upper()}", binding.key)
                value_type = _binding_value_type(binding)
                input_value_type = next((
                    _value_type_name(item.value_type)
                    for item in project.data_points
                    if item.point_id == _binding_point(binding)
                ), value_type)
                point_id = _binding_point(binding)
                value_expr = _setter_value_expr(binding.kind.value)
                condition = f"value->type == {input_value_type} && strcmp(point, {_c_string(point_id)}) == 0"
                transform_name = _transform_name(transform_catalog, project, point_id, binding.kind.value, binding.transform, "read")
                call_prefix = f"ui_component_{component.name}_set_{setter_kind}(&page->components.{instance.c_ident}, {token}, "
                if transform_name:
                    w.begin_block(f"if ({condition})")
                    w.line("ui_data_value_t transformed = {0};")
                    w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
                    w.line(f"if ({transform_name}(value, &transformed, transformed_text, sizeof(transformed_text))) applied = {call_prefix}{_setter_value_expr(binding.kind.value, '(&transformed)')}) || applied;")
                    w.end_block()
                else:
                    w.line(f"if ({condition}) applied = {call_prefix}{value_expr}) || applied;")
    # v4 component ports are expanded to concrete instance routes during
    # lowering.  The generated page code consumes that table and never asks
    # Router for its private slots or component-global point names.
    instances = {widget.object_id: (widget, component) for widget, component in _component_instances(project, page)}
    for route in project.binding_routes:
        if str(route.get("page") or "") != page.name or not route.get("point") or route.get("source") != "component_instance":
            continue
        if route.get("mode") not in {"read", "two_way"}:
            continue
        instance_id = str(route.get("instance_path") or "").rsplit("/", 1)[-1]
        instance_info = instances.get(instance_id)
        if instance_info is None:
            continue
        instance, component = instance_info
        child = next((item for item in component.widgets if item.object_id == str(route.get("widget_id") or "")), None)
        if child is None:
            continue
        try:
            binding_kind = BindingKind(str(route.get("property") or ""))
        except ValueError:
            continue
        setter_kind = "text" if binding_kind == BindingKind.OPTIONS else binding_kind.value
        # API v4 routes carry the public component port.  Falling back to the
        # child/property key keeps API v3/legacy routes source-compatible.
        port_key = str(route.get("port") or f"{child.object_id}__{str(route.get('property') or '')}")
        token = enum_token(f"UI_COMPONENT_{component.name.upper()}_{setter_kind.upper()}", port_key)
        value_type = _route_value_type(str(route.get("property") or ""))
        point_id = str(route.get("point") or "")
        value_expr = _setter_value_expr(str(route.get("property") or ""))
        input_value_type = next((
            _value_type_name(item.value_type)
            for item in project.data_points
            if item.point_id == point_id
        ), value_type)
        condition = f"value->type == {input_value_type} && strcmp(point, {_c_string(point_id)}) == 0"
        transform_name = _transform_name(transform_catalog, project, point_id, str(route.get("property") or ""), route.get("transform") or {}, "read")
        call_prefix = f"ui_component_{component.name}_set_{setter_kind}(&page->components.{instance.c_ident}, {token}, "
        if transform_name:
            w.begin_block(f"if ({condition})")
            w.line("ui_data_value_t transformed = {0};")
            w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
            w.line(f"if ({transform_name}(value, &transformed, transformed_text, sizeof(transformed_text))) applied = {call_prefix}{_setter_value_expr(str(route.get('property') or ''), '(&transformed)')}) || applied;")
            w.end_block()
        else:
            w.line(f"if ({condition}) applied = {call_prefix}{value_expr}) || applied;")
    w.line("break;")
    w._indent -= 1
    w.line("}")
    w._indent -= 1


def _emit_write_callback(w: CWriter, project: ProjectIR, page: PageIR, widget: WidgetIR, binding: Any, transform_name: str | None = None) -> None:
    callback = _write_callback_name(page, widget, binding)
    value_type, expression = _read_expression(widget, binding)
    member = {"UI_DATA_VALUE_NUMBER": "number", "UI_DATA_VALUE_BOOLEAN": "boolean", "UI_DATA_VALUE_STRING": "string", "UI_DATA_VALUE_COLOR": "color"}[value_type]
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    _emit_writer_prologue(w, write_trigger(binding.kind.value))
    w.line(f"ui_data_value_t value = {{ .type = {value_type} }};")
    w.line(f"value.as.{member} = {expression};")
    if transform_name:
        w.line("ui_data_value_t transformed = {0};")
        w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
        w.line(f"if (!{transform_name}(&value, &transformed, transformed_text, sizeof(transformed_text))) return;")
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(_binding_point(binding))}, &transformed);")
    else:
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(_binding_point(binding))}, &value);")
    w.end_block()
    w.blank()


def _emit_component_write_callback(w: CWriter, project: ProjectIR, component: ComponentIR, widget: WidgetIR, binding: Any, transform_name: str | None = None) -> None:
    callback = _write_component_callback_name(component, widget, binding)
    value_type, expression = _read_expression(widget, binding)
    member = {"UI_DATA_VALUE_NUMBER": "number", "UI_DATA_VALUE_BOOLEAN": "boolean", "UI_DATA_VALUE_STRING": "string", "UI_DATA_VALUE_COLOR": "color"}[value_type]
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    _emit_writer_prologue(w, write_trigger(binding.kind.value))
    w.line(f"ui_data_value_t value = {{ .type = {value_type} }};")
    w.line(f"value.as.{member} = {expression};")
    if transform_name:
        w.line("ui_data_value_t transformed = {0};")
        w.line("char transformed_text[UI_DATA_STRING_CAPACITY] = {0};")
        w.line(f"if (!{transform_name}(&value, &transformed, transformed_text, sizeof(transformed_text))) return;")
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(_binding_point(binding))}, &transformed);")
    else:
        w.line(f"(void)ui_data_bindings_write(bindings, {_c_string(_binding_point(binding))}, &value);")
    w.end_block()
    w.blank()


def _emit_bind_for_page(w: CWriter, project: ProjectIR, page: PageIR) -> None:
    w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
    w._indent += 1
    w.line("{")
    w._indent += 1
    page_type = page_type_name(page)
    w.line(f"{page_type} *page = ui_router_page_{page.name}(bindings->router);")
    w.line("if (!page) break;")
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode not in {"write", "two_way"} or not _binding_point(binding):
                continue
            _emit_writer_registration(w, widget_access(widget), _write_callback_name(page, widget, binding),
                                      write_trigger(binding.kind.value))
    for instance, component in _component_instances(project, page):
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode not in {"write", "two_way"} or not _binding_point(binding):
                    continue
                target = f"page->components.{instance.c_ident}.widgets.{widget.c_ident}"
                _emit_writer_registration(w, target, _write_component_callback_name(component, widget, binding),
                                          write_trigger(binding.kind.value))
    # Public component ports are wired per instance.  Attach their callback
    # to the concrete child object, never to a component-global data point.
    instances = {widget.object_id: (widget, component) for widget, component in _component_instances(project, page)}
    for route in project.binding_routes:
        if str(route.get("page") or "") != page.name or route.get("source") != "component_instance":
            continue
        if str(route.get("mode") or "") not in {"write", "two_way"} or not route.get("point"):
            continue
        instance_id = str(route.get("instance_path") or "").rsplit("/", 1)[-1]
        instance_info = instances.get(instance_id)
        if instance_info is None:
            continue
        instance, component = instance_info
        child = next((item for item in component.widgets if item.object_id == str(route.get("widget_id") or "")), None)
        if child is None:
            continue
        try:
            binding_kind = BindingKind(str(route.get("property") or ""))
        except ValueError:
            continue
        target = f"page->components.{instance.c_ident}.widgets.{child.c_ident}"
        _emit_writer_registration(w, target, _route_callback_name(page, instance, child, str(route.get("property") or "")),
                                  write_trigger(binding_kind.value, route=True))
    w.line("break;")
    w._indent -= 1
    w.line("}")
    w._indent -= 1


def _emit_writer_registration(w: CWriter, target: str, callback: str, trigger: str) -> None:
    w.begin_block(f"if ({target})")
    w.line(f"lv_obj_add_event_cb({target}, {callback}, {trigger}, bindings);")
    w.line(f"lv_obj_add_event_cb({target}, {callback}, ui_data_bindings_write_event(), bindings);")
    w.end_block()


def _read_bindings(project: ProjectIR, update_modes: frozenset[str]) -> list[tuple[str, str]]:
    """Unique pullable points for the requested refresh policy.

    ``push`` values are retained by the generated cache and arrive through the
    port subscription.  ``manual`` values are deliberately omitted here: the
    host calls ``ui_data_bindings_refresh_point`` when it has a suitable
    scheduling boundary.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    points = {point.point_id: point for point in project.data_points}

    def add(binding: Any) -> None:
        point = points.get(_binding_point(binding))
        if (
            binding.mode not in {"read", "two_way"}
            or _binding_point(binding) in seen
            or point is None
            or point.update not in update_modes
        ):
            return
        seen.add(_binding_point(binding))
        pairs.append((_binding_point(binding), _binding_value_type(binding)))

    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                add(binding)
        for _instance, component in _component_instances(project, page):
            for widget in component.widgets:
                for binding in widget.bindings:
                    add(binding)
    # API v4 expands component public ports to concrete instance routes.  The
    # route table is the only place where the device point is known, so poll
    # and page-show refresh must consume it instead of inspecting component
    # internals (which intentionally contain only port IDs).
    for route in project.binding_routes:
        point_id = str(route.get("point") or "")
        if not point_id or point_id in seen or str(route.get("mode") or "") not in {"read", "two_way"}:
            continue
        point = points.get(point_id)
        if point is None or point.update not in update_modes:
            continue
        seen.add(point_id)
        pairs.append((point_id, _route_value_type(str(route.get("property") or ""))))
    return pairs


def _active_page_points(project: ProjectIR, page: PageIR) -> set[str]:
    """Return only points consumed by the visible page's read endpoints."""
    points: set[str] = set()
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode in {"read", "two_way"} and _binding_point(binding):
                points.add(_binding_point(binding))
    for route in project.binding_routes:
        if str(route.get("page") or "") == page.name and str(route.get("mode") or "") in {"read", "two_way"} and route.get("point"):
            points.add(str(route.get("point")))
    return points


def _read_bindings_for_page(
    project: ProjectIR,
    page: PageIR,
    update_modes: frozenset[str],
) -> list[tuple[str, str]]:
    """Return unique readable points consumed by one concrete page.

    The canonical route table includes direct page bindings and expanded
    component-instance routes.  Keeping refresh/ polling page-scoped avoids
    reading hidden pages while preserving one point-level timer for a point
    shared by several visible controls.
    """
    points = {item.point_id: item for item in project.data_points}
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for route in project.binding_routes:
        if str(route.get("page") or "") != page.name:
            continue
        point_id = str(route.get("point") or "")
        if not point_id or point_id in seen or str(route.get("mode") or "") not in {"read", "two_way"}:
            continue
        point = points.get(point_id)
        if point is None or point.update not in update_modes:
            continue
        seen.add(point_id)
        rows.append((point_id, _route_value_type(str(route.get("property") or ""))))
    return rows
