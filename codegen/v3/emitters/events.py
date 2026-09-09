#!/usr/bin/env python3
"""Event callback emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import EventAction, WidgetKind
from codegen.v3.ir import EventIR, PageIR, WidgetIR
from codegen.v3.types import (
    EventActionCallback,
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


def emit_event_callbacks(source: CWriter, page: PageIR) -> None:
    type_name = page_type_name(page)
    by_id = widgets_by_id(page)
    for widget in page.widgets:
        for event in widget.events:
            cb = _callback_name(widget, event)
            source.blank()
            source.begin_block(f"static void {cb}(lv_event_t *e)")
            source.line(f"{type_name} *page = ({type_name} *)lv_event_get_user_data(e);")
            source.line("if (!page || !page->initialized || page->restoring_runtime_state) return;")
            _emit_action(source, page, event, by_id)
            source.end_block()


def _emit_action(source: CWriter, page: PageIR, event: EventIR, by_id: dict[str, WidgetIR]) -> None:
    payload = event.payload
    if event.action == EventAction.NAVIGATE and isinstance(payload, EventActionNavigate):
        source.line(f"ui_router_navigate(page->router, UI_PAGE_ID_{payload.page.upper()});")
        return
    if event.action == EventAction.BACK:
        source.line("ui_router_back(page->router);")
        return
    if event.action == EventAction.SHOW and isinstance(payload, EventActionShowHide):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"show target '{payload.target}' not found at {event.dsl_path}")
        source.line(f"if ({widget_access(target)}) lv_obj_remove_flag({widget_access(target)}, LV_OBJ_FLAG_HIDDEN);")
        return
    if event.action == EventAction.HIDE and isinstance(payload, EventActionShowHide):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"hide target '{payload.target}' not found at {event.dsl_path}")
        source.line(f"if ({widget_access(target)}) lv_obj_add_flag({widget_access(target)}, LV_OBJ_FLAG_HIDDEN);")
        return
    if event.action == EventAction.TOGGLE and isinstance(payload, EventActionToggle):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"toggle target '{payload.target}' not found at {event.dsl_path}")
        obj = widget_access(target)
        source.begin_block(f"if ({obj})")
        source.line(f"if (lv_obj_has_state({obj}, LV_STATE_CHECKED)) lv_obj_remove_state({obj}, LV_STATE_CHECKED);")
        source.line(f"else lv_obj_add_state({obj}, LV_STATE_CHECKED);")
        source.end_block()
        return
    if event.action == EventAction.CALLBACK and isinstance(payload, EventActionCallback):
        source.line(f"if (page->hooks && page->hooks->{payload.name}) page->hooks->{payload.name}(page, e, page->user_data);")
        return
    if event.action == EventAction.SET and isinstance(payload, EventActionSet):
        target = by_id.get(payload.target)
        if target is None:
            raise ValueError(f"set target '{payload.target}' not found at {event.dsl_path}")
        prop = payload.property
        value = payload.value
        obj = widget_access(target)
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
            if target.kind == WidgetKind.ARC:
                source.line(f"{cap.value_setter}({obj}, {int(value)});")
            else:
                source.line(f"{cap.value_setter}({obj}, {int(value)}, LV_ANIM_OFF);")
            return
        if prop == "text":
            _emit_set_text(source, target, obj, str(value), event.dsl_path)
            return
        raise ValueError(f"unsupported set property '{prop}' at {event.dsl_path}")
    raise ValueError(f"unsupported event action '{event.action.value}' at {event.dsl_path}")


def _emit_set_text(source: CWriter, target: WidgetIR, obj: str, value: str, dsl_path: str) -> None:
    from ui_productivity import c_utf8_string

    lit = c_utf8_string(value)
    if target.kind == WidgetKind.LABEL:
        source.line(f"lv_label_set_text({obj}, {lit});")
    elif target.kind == WidgetKind.TEXTAREA:
        source.line(f"lv_textarea_set_text({obj}, {lit});")
    elif target.kind == WidgetKind.DROPDOWN:
        source.line(f"lv_dropdown_set_options({obj}, {lit});")
    elif target.kind == WidgetKind.ROLLER:
        source.line(f"lv_roller_set_options({obj}, {lit}, LV_ROLLER_MODE_NORMAL);")
    elif target.kind == WidgetKind.CHECKBOX:
        source.line(f"lv_checkbox_set_text({obj}, {lit});")
    elif target.kind == WidgetKind.BUTTON and target.button_label_ident:
        source.line(f"if (page->internal.{target.button_label_ident}) lv_label_set_text(page->internal.{target.button_label_ident}, {lit});")
    else:
        raise ValueError(f"set text unsupported for '{target.kind.value}' at {dsl_path}")


def emit_event_registrations(source: CWriter, page: PageIR) -> None:
    for widget in page.widgets:
        for event in widget.events:
            code = event_code(event.kind, dsl_path=event.dsl_path)
            source.line(
                f"lv_obj_add_event_cb({widget_access(widget)}, {_callback_name(widget, event)}, {code}, page);"
            )
