#!/usr/bin/env python3
"""Event callback emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.motion import emit_navigation
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import EventAction, WidgetKind
from codegen.v3.ir import ComponentIR, EventIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.types import (
    EventActionCallback,
    EventActionCommand,
    EventActionNavigate,
    EventActionSet,
    EventActionShowHide,
    EventActionToggle,
)
from codegen.v3.emitters._util import (
    event_code,
    page_type_name,
    widget_access,
    widgets_by_id,
)


def _callback_name(widget: WidgetIR, event: EventIR) -> str:
    return f"{widget.c_ident}_{event.kind.value}_event_cb"


def emit_event_callbacks(source: CWriter, page: PageIR, project: ProjectIR | None = None) -> None:
    type_name = page_type_name(page)
    by_id = widgets_by_id(page)
    for widget in page.widgets:
        for event in widget.events:
            cb = _callback_name(widget, event)
            source.blank()
            source.begin_block(f"static void {cb}(lv_event_t *e)")
            source.line(f"{type_name} *page = ({type_name} *)lv_event_get_user_data(e);")
            source.line("if (!page || !page->initialized || page->restoring_runtime_state) return;")
            _emit_action(source, page, event, by_id, project)
            source.end_block()


def _emit_action(source: CWriter, page: PageIR, event: EventIR, by_id: dict[str, WidgetIR], project: ProjectIR | None = None,
                 *, owner: str = "page", access=None) -> None:
    access = access or widget_access
    payload = event.payload
    if event.action == EventAction.NAVIGATE and isinstance(payload, EventActionNavigate):
        emit_navigation(source, owner, payload.page, payload.transition, payload.duration_ms)
        return
    if event.action == EventAction.BACK:
        source.line(f"ui_router_back({owner}->router);")
        return
    if event.action == EventAction.SHOW and isinstance(payload, EventActionShowHide):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"show target '{payload.target}' not found at {event.dsl_path}")
        source.line(f"if ({access(target)}) lv_obj_remove_flag({access(target)}, LV_OBJ_FLAG_HIDDEN);")
        return
    if event.action == EventAction.HIDE and isinstance(payload, EventActionShowHide):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"hide target '{payload.target}' not found at {event.dsl_path}")
        source.line(f"if ({access(target)}) lv_obj_add_flag({access(target)}, LV_OBJ_FLAG_HIDDEN);")
        return
    if event.action == EventAction.TOGGLE and isinstance(payload, EventActionToggle):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"toggle target '{payload.target}' not found at {event.dsl_path}")
        obj = access(target)
        source.begin_block(f"if ({obj})")
        source.line(f"if (lv_obj_has_state({obj}, LV_STATE_CHECKED)) lv_obj_remove_state({obj}, LV_STATE_CHECKED);")
        source.line(f"else lv_obj_add_state({obj}, LV_STATE_CHECKED);")
        source.end_block()
        return
    if event.action == EventAction.CALLBACK and isinstance(payload, EventActionCallback):
        if owner != "page":
            raise ValueError(f"component callback action requires a public component hook at {event.dsl_path}")
        source.line(f"if (page->hooks && page->hooks->{payload.name}) page->hooks->{payload.name}(page, e, page->user_data);")
        return
    if event.action == EventAction.COMMAND and isinstance(payload, EventActionCommand):
        payload_expr = "NULL"
        command_payload_type = next((
            str(item.get("payload_type") or "none")
            for item in (project.commands if project is not None else ())
            if isinstance(item, dict) and str(item.get("id") or "") == payload.command
        ), None)
        if payload.payload is not None:
            value = payload.payload
            if isinstance(value, bool):
                source.line("ui_data_value_t command_payload = { .type = UI_DATA_VALUE_BOOLEAN, .as.boolean = %s };" % ("true" if value else "false"))
                payload_expr = "&command_payload"
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                source.line("ui_data_value_t command_payload = { .type = UI_DATA_VALUE_NUMBER, .as.number = %s };" % repr(value))
                payload_expr = "&command_payload"
            elif isinstance(value, str):
                if command_payload_type == "color" and len(value) == 7 and value.startswith("#"):
                    try:
                        color_value = int(value[1:], 16)
                    except ValueError:
                        color_value = None
                    if color_value is not None:
                        source.line("ui_data_value_t command_payload = { .type = UI_DATA_VALUE_COLOR, .as.color = 0x%06Xu };" % color_value)
                        payload_expr = "&command_payload"
                    else:
                        source.line("ui_data_value_t command_payload = { .type = UI_DATA_VALUE_STRING, .as.string = %s };" % __import__('json').dumps(value, ensure_ascii=True))
                        payload_expr = "&command_payload"
                else:
                    source.line("ui_data_value_t command_payload = { .type = UI_DATA_VALUE_STRING, .as.string = %s };" % __import__('json').dumps(value, ensure_ascii=True))
                    payload_expr = "&command_payload"
        source.line(f"{{ ui_data_bindings_t *bindings = ui_router_data_bindings({owner}->router); if (bindings) (void)ui_data_bindings_command(bindings, {__import__('json').dumps(payload.command)}, {payload_expr}); }}")
        return
    if event.action == EventAction.SET and isinstance(payload, EventActionSet):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"set target '{payload.target}' not found at {event.dsl_path}")
        prop = payload.property
        value = payload.value
        obj = access(target)
        if prop == "visible":
            source.line(f"lv_obj_{'remove' if bool(value) else 'add'}_flag({obj}, LV_OBJ_FLAG_HIDDEN);")
            return
        if prop == "checked":
            source.line(f"lv_obj_{'add' if bool(value) else 'remove'}_state({obj}, LV_STATE_CHECKED);")
            return
        if prop == "opa":
            source.line(f"lv_obj_set_style_opa({obj}, {int(value)}, LV_PART_MAIN);")
            return
        if prop == "value":
            cap = DEFAULT_REGISTRY.get(target.kind)
            if not cap.value_setter:
                raise ValueError(f"set value unsupported for '{target.kind.value}' at {event.dsl_path}")
            if target.kind in (WidgetKind.ARC, WidgetKind.SPINBOX):
                source.line(f"{cap.value_setter}({obj}, {int(value)});")
            else:
                ease = "LV_ANIM_ON" if target.value_ms else "LV_ANIM_OFF"
                source.line(f"{cap.value_setter}({obj}, {int(value)}, {ease});")
            return
        if prop == "text":
            _emit_set_text(source, target, obj, str(value), event.dsl_path, owner=owner)
            return
        raise ValueError(f"unsupported set property '{prop}' at {event.dsl_path}")
    raise ValueError(f"unsupported event action '{event.action.value}' at {event.dsl_path}")


def _emit_set_text(source: CWriter, target: WidgetIR, obj: str, value: str, dsl_path: str, *, owner: str = "page") -> None:
    from codegen.c_support import c_utf8_string

    lit = c_utf8_string(value)
    if target.kind == WidgetKind.LABEL:
        source.line(f"lv_label_set_text_static({obj}, {lit});")
    elif target.kind == WidgetKind.TEXTAREA:
        source.line(f"lv_textarea_set_text({obj}, {lit});")
    elif target.kind == WidgetKind.DROPDOWN:
        source.line(f"lv_dropdown_set_options({obj}, {lit});")
    elif target.kind == WidgetKind.ROLLER:
        source.line(f"lv_roller_set_options({obj}, {lit}, LV_ROLLER_MODE_NORMAL);")
    elif target.kind == WidgetKind.CHECKBOX:
        source.line(f"lv_checkbox_set_text({obj}, {lit});")
    elif target.kind == WidgetKind.BUTTON and target.button_label_ident:
        source.line(f"if ({owner}->internal.{target.button_label_ident}) lv_label_set_text_static({owner}->internal.{target.button_label_ident}, {lit});")
    else:
        raise ValueError(f"set text unsupported for '{target.kind.value}' at {dsl_path}")


def emit_event_registrations(source: CWriter, page: PageIR) -> None:
    for widget in page.widgets:
        for event in widget.events:
            code = event_code(event.kind, dsl_path=event.dsl_path)
            source.line(
                f"lv_obj_add_event_cb({widget_access(widget)}, {_callback_name(widget, event)}, {code}, page);"
            )


def emit_component_event_callbacks(source: CWriter, component: ComponentIR, project: ProjectIR) -> None:
    """Emit component-local events against public router and local widget storage."""
    by_id = {widget.object_id: widget for widget in component.widgets}
    access = lambda widget: f"comp->widgets.{widget.c_ident}"
    fake_page = PageIR(component.dsl_path, component.name, component.c_ident, component.widgets, ())
    type_name = f"ui_component_{component.name}_t"
    for widget in component.widgets:
        for event in widget.events:
            cb = _callback_name(widget, event)
            source.blank()
            source.begin_block(f"static void {cb}(lv_event_t *e)")
            source.line(f"{type_name} *comp = ({type_name} *)lv_event_get_user_data(e);")
            source.line("if (!comp || !comp->initialized || !comp->router) return;")
            _emit_action(source, fake_page, event, by_id, project, owner="comp", access=access)
            source.end_block()


def emit_component_event_registrations(source: CWriter, component: ComponentIR) -> None:
    for widget in component.widgets:
        for event in widget.events:
            code = event_code(event.kind, dsl_path=event.dsl_path)
            source.line(f"lv_obj_add_event_cb(comp->widgets.{widget.c_ident}, {_callback_name(widget, event)}, {code}, comp);")
