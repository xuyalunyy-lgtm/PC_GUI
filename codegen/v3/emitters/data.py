"""Emission of the portable data-port boundary for Generator API v3."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.enums import BindingKind, WidgetKind
from codegen.v3.ir import ComponentIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.emitters._util import enum_token, fingerprint, page_prefix, page_type_name, widget_access


def _c_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _binding_point(binding: Any) -> str:
    """Device identity is separate from the stable UI endpoint key in v4."""
    return str(getattr(binding, "point", "") or "")


def _value_type_name(value_type: str) -> str:
    return {
        "number": "UI_DATA_VALUE_NUMBER",
        "boolean": "UI_DATA_VALUE_BOOLEAN",
        "string": "UI_DATA_VALUE_STRING",
        "color": "UI_DATA_VALUE_COLOR",
    }.get(value_type, "UI_DATA_VALUE_STRING")


def _ownership_token(ownership: str) -> str:
    return {
        "external": "UI_DATA_OWNERSHIP_EXTERNAL",
        "ui": "UI_DATA_OWNERSHIP_UI",
        "last_write_wins": "UI_DATA_OWNERSHIP_LAST_WRITE_WINS",
    }.get(str(ownership), "UI_DATA_OWNERSHIP_EXTERNAL")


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


def _route_value_type(property_name: str) -> str:
    return {
        "text": "UI_DATA_VALUE_STRING",
        "options": "UI_DATA_VALUE_STRING",
        "value": "UI_DATA_VALUE_NUMBER",
        "checked": "UI_DATA_VALUE_BOOLEAN",
        "visible": "UI_DATA_VALUE_BOOLEAN",
        "enabled": "UI_DATA_VALUE_BOOLEAN",
        "asset": "UI_DATA_VALUE_STRING",
        "bg_color": "UI_DATA_VALUE_COLOR",
        "text_color": "UI_DATA_VALUE_COLOR",
    }.get(str(property_name), "UI_DATA_VALUE_STRING")


def _setter_value_expr(property_name: str, value_ref: str = "value") -> str:
    """C union expression for the public UI property represented by value_ref."""
    prop = str(property_name)
    ref = value_ref if value_ref.startswith("(") else f"({value_ref})"
    if prop == "asset":
        return f"ui_data_bindings_resolve_asset(bindings, {ref}->as.string)"
    if prop in {"text", "options"}:
        return f"{ref}->as.string"
    if prop == "value":
        return f"(int32_t){ref}->as.number"
    if prop in {"bg_color", "text_color"}:
        return f"{ref}->as.color"
    return f"{ref}->as.boolean"


def _setter_kind(binding: Any) -> str:
    return "text" if binding.kind == BindingKind.OPTIONS else binding.kind.value


def _write_callback_name(page: PageIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_{page.name}_{widget.c_ident}_{binding.kind.value}"


def _write_component_callback_name(component: ComponentIR, widget: WidgetIR, binding: Any) -> str:
    return f"ui_data_write_component_{component.name}_{widget.c_ident}_{binding.kind.value}"


def _route_callback_name(page: PageIR, instance: WidgetIR, child: WidgetIR, property_name: str) -> str:
    return f"ui_data_write_route_{page.name}_{instance.c_ident}_{child.c_ident}_{property_name}"


def _c_value_type_for_raw(value: Any, expected_type: str | None = None) -> tuple[str, str, str] | None:
    """Return (C enum, union member, literal) for a finite map value."""
    if isinstance(value, bool):
        return "UI_DATA_VALUE_BOOLEAN", "boolean", "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "UI_DATA_VALUE_NUMBER", "number", repr(float(value))
    if isinstance(value, str):
        # A seven-character string is not inherently a color.  The contract
        # type supplies that meaning; without it, values such as "#FF0000"
        # must remain ordinary strings.
        if expected_type == "UI_DATA_VALUE_COLOR" and len(value) == 7 and value.startswith("#"):
            try:
                return "UI_DATA_VALUE_COLOR", "color", f"0x{int(value[1:], 16):06X}u"
            except ValueError:
                pass
        return "UI_DATA_VALUE_STRING", "string", _c_string(value)
    return None


def _transform_pipeline(raw: Any, direction: str) -> tuple[dict[str, Any], ...]:
    if not isinstance(raw, dict):
        return ()
    steps = raw.get(direction, ())
    return tuple(item for item in steps if isinstance(item, dict))


def _emit_transform_function(
    w: CWriter,
    name: str,
    pipeline: tuple[dict[str, Any], ...],
    input_type: str,
    output_type: str,
) -> None:
    """Emit a small deterministic transform function for one route.

    Keeping transforms in generated C (rather than in page/component code)
    makes the device package consume the same binding graph as Python and
    WebView2.  The vocabulary is deliberately finite; no expression or
    script is ever copied into the generated source.
    """
    if not pipeline:
        return
    w.blank()
    w.begin_block(f"static bool {name}(const ui_data_value_t *input, ui_data_value_t *output, char *text, size_t text_capacity)")
    w.line("if (!input || !output || !text || text_capacity == 0u) return false;")
    w.line(f"if (input->type != {input_type}) return false;")
    w.line("ui_data_value_t current = *input;")
    for index, step in enumerate(pipeline):
        op = str(step.get("op") or "")
        if op == "scale":
            factor = repr(float(step.get("factor", 1)))
            offset = repr(float(step.get("offset", 0)))
            w.line(f"if (current.type != UI_DATA_VALUE_NUMBER) return false; current.as.number = current.as.number * ({factor}) + ({offset});")
        elif op == "clamp":
            low = repr(float(step.get("min")))
            high = repr(float(step.get("max")))
            w.line(f"if (current.type != UI_DATA_VALUE_NUMBER) return false; if (current.as.number < ({low})) current.as.number = ({low}); if (current.as.number > ({high})) current.as.number = ({high});")
        elif op == "round":
            quantum = repr(float(step.get("step", 1)))
            # C casts truncate toward zero.  The signed branches implement
            # nearest-step rounding without requiring libm/-lm at link time.
            w.line(f"if (current.type != UI_DATA_VALUE_NUMBER) return false; {{ double q = ({quantum}); double scaled = current.as.number / q; scaled = scaled >= 0.0 ? (double)((long long)(scaled + 0.5)) : (double)((long long)(scaled - 0.5)); current.as.number = scaled * q; }}")
        elif op == "map":
            w.line("bool mapped = false;")
            for entry in step.get("entries", ()) if isinstance(step.get("entries"), list) else ():
                source = _c_value_type_for_raw(entry.get("from"), input_type) if isinstance(entry, dict) else None
                target = _c_value_type_for_raw(entry.get("to"), output_type) if isinstance(entry, dict) else None
                if source is None or target is None:
                    continue
                source_enum, source_member, source_literal = source
                target_enum, target_member, target_literal = target
                if source_enum == "UI_DATA_VALUE_STRING":
                    compare = f"strcmp(current.as.string ? current.as.string : \"\", {source_literal}) == 0"
                else:
                    compare = f"current.as.{source_member} == {source_literal}"
                w.begin_block(f"if (current.type == {source_enum} && {compare})")
                w.line(f"current.type = {target_enum};")
                if target_member == "string":
                    w.line(f"{{ int written = snprintf(text, text_capacity, \"%s\", {target_literal}); if (written < 0 || (size_t)written >= text_capacity) return false; }} current.as.string = text;")
                else:
                    w.line(f"current.as.{target_member} = {target_literal};")
                w.line("mapped = true;")
                w.end_block()
            on_missing = str(step.get("on_missing") or "error")
            w.begin_block("if (!mapped)")
            if on_missing == "error":
                w.line("return false;")
            elif on_missing == "default":
                default = _c_value_type_for_raw(step.get("default"), output_type)
                if default is None:
                    w.line("return false;")
                else:
                    enum_name, member, literal = default
                    w.line(f"current.type = {enum_name};")
                    if member == "string":
                        w.line(f"{{ int written = snprintf(text, text_capacity, \"%s\", {literal}); if (written < 0 || (size_t)written >= text_capacity) return false; }} current.as.string = text;")
                    else:
                        w.line(f"current.as.{member} = {literal};")
            w.end_block()
        elif op == "format":
            template = str(step.get("template") or "")
            prefix, suffix = template.split("{value}", 1)
            decimals = int(step.get("decimals", 0) or 0)
            rendered_name = f"rendered_{index}"
            w.line(f"char {rendered_name}[UI_DATA_STRING_CAPACITY];")
            w.begin_block("if (current.type == UI_DATA_VALUE_NUMBER)")
            w.line(f"{{ int written = snprintf({rendered_name}, sizeof({rendered_name}), \"%.*f\", {decimals}, current.as.number); if (written < 0 || (size_t)written >= sizeof({rendered_name})) return false; }}")
            w.end_block()
            w.begin_block("else if (current.type == UI_DATA_VALUE_BOOLEAN)")
            w.line(f"{{ int written = snprintf({rendered_name}, sizeof({rendered_name}), \"%s\", current.as.boolean ? \"true\" : \"false\"); if (written < 0 || (size_t)written >= sizeof({rendered_name})) return false; }}")
            w.end_block()
            w.begin_block("else if (current.type == UI_DATA_VALUE_COLOR)")
            w.line(f"{{ int written = snprintf({rendered_name}, sizeof({rendered_name}), \"#%06lX\", (unsigned long)(current.as.color & 0xFFFFFFu)); if (written < 0 || (size_t)written >= sizeof({rendered_name})) return false; }}")
            w.end_block()
            w.begin_block("else if (current.type == UI_DATA_VALUE_STRING)")
            w.line(f"{{ int written = snprintf({rendered_name}, sizeof({rendered_name}), \"%s\", current.as.string ? current.as.string : \"\"); if (written < 0 || (size_t)written >= sizeof({rendered_name})) return false; }}")
            w.end_block()
            w.line(f"{{ int written = snprintf(text, text_capacity, \"%s%s%s\", {_c_string(prefix)}, {rendered_name}, {_c_string(suffix)}); if (written < 0 || (size_t)written >= text_capacity) return false; }} current.type = UI_DATA_VALUE_STRING; current.as.string = text;")
        else:
            w.line(f"/* unsupported transform step {index} rejected by the contract validator */ return false;")
    w.line(f"if (current.type != {output_type}) return false;")
    w.line("*output = current;")
    w.line("return true;")
    w.end_block()


def _transform_catalog(project: ProjectIR) -> tuple[dict[tuple[str, str, str, str], str], list[tuple[str, tuple[dict[str, Any], ...], str, str]]]:
    """Collect unique read/write transform functions for generated routes."""
    points = {point.point_id: _value_type_name(point.value_type) for point in project.data_points}
    catalog: dict[tuple[str, str, str, str], str] = {}
    definitions: list[tuple[str, tuple[dict[str, Any], ...], str, str]] = []

    def add(point: str, property_name: str, transform: Any, direction: str) -> str | None:
        pipeline = _transform_pipeline(transform, direction)
        if not pipeline:
            return None
        input_type = points.get(str(point), _route_value_type(property_name) if direction == "write" else "UI_DATA_VALUE_STRING")
        output_type = _route_value_type(property_name) if direction == "read" else points.get(str(point), _route_value_type(property_name))
        key = (input_type, output_type, direction, repr(pipeline))
        if key not in catalog:
            name = f"ui_data_transform_{direction}_{fingerprint(key)}"
            catalog[key] = name
            definitions.append((name, pipeline, input_type, output_type))
        return catalog[key]

    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                point = _binding_point(binding)
                add(point, binding.kind.value, binding.transform, "read")
                add(point, binding.kind.value, binding.transform, "write")
    for component in project.components:
        for widget in component.widgets:
            for binding in widget.bindings:
                point = _binding_point(binding)
                add(point, binding.kind.value, binding.transform, "read")
                add(point, binding.kind.value, binding.transform, "write")
    for route in project.binding_routes:
        point = str(route.get("point") or "")
        prop = str(route.get("property") or "")
        transform = route.get("transform") or {}
        add(point, prop, transform, "read")
        add(point, prop, transform, "write")
    return catalog, definitions


def _transform_name(catalog: dict[tuple[str, str, str, str], str], project: ProjectIR, point: str, property_name: str, transform: Any, direction: str) -> str | None:
    pipeline = _transform_pipeline(transform, direction)
    if not pipeline:
        return None
    points = {item.point_id: _value_type_name(item.value_type) for item in project.data_points}
    input_type = points.get(str(point), _route_value_type(property_name) if direction == "write" else "UI_DATA_VALUE_STRING")
    output_type = _route_value_type(property_name) if direction == "read" else points.get(str(point), _route_value_type(property_name))
    return catalog.get((input_type, output_type, direction, repr(pipeline)))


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
    target = f"page->components.{instance.c_ident}.widgets.{child.c_ident}"
    w.begin_block(f"static void {callback}(lv_event_t *event)")
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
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


def emit_data_port_header(*, api_version: int = 3) -> str:
    w = CWriter()
    w.comment("Portable device data port. No simulator, OS or transport dependency.")
    w.line("#pragma once")
    w.include_sys("stdbool.h")
    w.include_sys("stdint.h")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_DATA_VALUE_NUMBER = 0,")
    w.line("UI_DATA_VALUE_BOOLEAN,")
    w.line("UI_DATA_VALUE_STRING,")
    w.line("UI_DATA_VALUE_COLOR")
    w.end_block(" ui_data_value_type_t;")
    w.blank()
    w.begin_block("typedef struct ui_data_value_t")
    w.line("ui_data_value_type_t type;")
    w.begin_block("union")
    w.line("double number;")
    w.line("bool boolean;")
    w.line("uint32_t color;")
    w.line("const char *string;")
    w.end_block(" as;")
    w.end_block(" ui_data_value_t;")
    w.blank()
    w.line(f"#define UI_DATA_PORT_VERSION {3 if api_version >= 4 else 2}u")
    w.comment("A v2 write carries ordering/context so a late device acknowledgement cannot overwrite a newer UI operation.")
    w.begin_block("typedef enum")
    w.line("UI_DATA_WRITE_ACCEPTED = 0,")
    w.line("UI_DATA_WRITE_REJECTED,")
    w.line("UI_DATA_WRITE_TIMEOUT")
    w.end_block(" ui_data_write_status_t;")
    w.begin_block("typedef struct ui_data_write_request_t")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("const char *point;")
    w.line("const ui_data_value_t *value;")
    w.end_block(" ui_data_write_request_t;")
    w.line("typedef void (*ui_data_write_ack_cb_t)(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value);")
    w.comment("One-shot commands are independent from state-point writes and are never coalesced or retried.")
    w.begin_block("typedef struct ui_data_command_request_t")
    w.line("uint32_t session_id;")
    w.line("uint32_t command_request_id;")
    w.comment("request_id is retained as a source-compatible alias for v2 adapters.")
    w.line("uint32_t request_id;")
    w.line("const char *command;")
    w.line("const ui_data_value_t *payload;")
    w.end_block(" ui_data_command_request_t;")
    w.line("typedef void (*ui_data_command_ack_cb_t)(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);")
    w.blank()
    w.comment("Call subscribe callbacks on the LVGL/UI thread and emit the current push snapshot after registration. For string values, keep as.string valid until a newer value for that point is supplied or the port is detached.")
    w.line("typedef void (*ui_data_change_cb_t)(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.begin_block("typedef enum")
    w.line("UI_DATA_QUALITY_UNKNOWN = 0,")
    w.line("UI_DATA_QUALITY_GOOD,")
    w.line("UI_DATA_QUALITY_STALE,")
    w.line("UI_DATA_QUALITY_BAD,")
    w.line("UI_DATA_QUALITY_OFFLINE")
    w.end_block(" ui_data_quality_t;")
    w.begin_block("typedef struct ui_data_sample_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("uint32_t device_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
    w.end_block(" ui_data_sample_t;")
    w.line("typedef void (*ui_data_sample_cb_t)(void *callback_context, const ui_data_sample_t *sample);")
    w.begin_block("typedef struct ui_data_port_t")
    w.line("void *context;")
    w.line("bool (*read)(void *context, const char *point, ui_data_value_t *out_value);")
    w.line("bool (*write)(void *context, const char *point, const ui_data_value_t *value);")
    w.comment("Optional v2 asynchronous write.  A NULL callback keeps the v1 synchronous write contract fully compatible.")
    w.line("bool (*write_async)(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context);")
    w.line("bool (*command_async)(void *context, const ui_data_command_request_t *request, ui_data_command_ack_cb_t callback, void *callback_context);")
    w.comment("Resolve a stable resource ID to an LVGL image source. Raw IDs are never passed to lv_image_set_src.")
    w.line("const void *(*resolve_asset)(void *context, const char *asset_id);")
    w.line("bool (*subscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);")
    w.line("void (*unsubscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);")
    w.line("bool (*subscribe_point)(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context);")
    w.line("void (*unsubscribe_point)(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context);")
    w.comment("Optional v3 metadata path. Legacy subscribe callbacks remain supported by the adapter.")
    w.line("bool (*subscribe_sample)(void *context, ui_data_sample_cb_t callback, void *callback_context);")
    w.line("void (*unsubscribe_sample)(void *context, ui_data_sample_cb_t callback, void *callback_context);")
    w.line("bool (*subscribe_sample_point)(void *context, const char *point, ui_data_sample_cb_t callback, void *callback_context);")
    w.line("void (*unsubscribe_sample_point)(void *context, const char *point, ui_data_sample_cb_t callback, void *callback_context);")
    w.end_block(" ui_data_port_t;")
    return w.text()


def emit_data_bindings_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data-to-widget routing API; backed by ui_data_port_t.")
    w.line("#pragma once")
    w.include_local("ui_data_port.h")
    w.include_sys("stdbool.h")
    w.include_sys("stdint.h")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_DATA_SOURCE_DESIGN = 0,")
    w.line("UI_DATA_SOURCE_PAGE,")
    w.line("UI_DATA_SOURCE_SESSION,")
    w.line("UI_DATA_SOURCE_DATA")
    w.end_block(" ui_data_state_source_t;")
    w.begin_block("typedef enum")
    w.line("UI_DATA_OWNERSHIP_EXTERNAL = 0,")
    w.line("UI_DATA_OWNERSHIP_UI,")
    w.line("UI_DATA_OWNERSHIP_LAST_WRITE_WINS")
    w.end_block(" ui_data_ownership_t;")
    w.blank()
    w.line("typedef struct ui_router_t ui_router_t;")
    cache_capacity = max(1, len(project.data_points))
    w.line(f"#define UI_DATA_BINDING_CACHE_CAPACITY {cache_capacity}")
    w.line(f"#define UI_DATA_STRING_CAPACITY {max(2, int(getattr(project, 'string_capacity', 256) or 256))}u")
    w.line(f"#define UI_DATA_EVENT_QUEUE_CAPACITY {max(2, int(getattr(project, 'event_queue_capacity', 32) or 32))}u")
    w.line(f"#define UI_DATA_COMMAND_QUEUE_CAPACITY {max(2, int(getattr(project, 'command_queue_capacity', 32) or 32))}u")
    w.line("#define UI_DATA_DEFAULT_WRITE_TIMEOUT_MS 3000u")
    w.begin_block("typedef struct ui_data_binding_cache_entry_t")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("char value_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t previous_value;")
    w.line("char previous_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t data_value;")
    w.line("char data_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t queued_value;")
    w.line("char queued_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t failed_value;")
    w.line("char failed_text[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_state_source_t source;")
    w.line("ui_data_state_source_t previous_source;")
    w.line("uint32_t sequence;")
    w.line("uint32_t data_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
    w.line("uint32_t pending_request_id;")
    w.line("uint32_t pending_point_sequence;")
    w.line("uint32_t pending_started_ms;")
    w.line("bool pending_local;")
    w.line("bool write_pending;")
    w.line("bool has_queued;")
    w.line("bool has_failed;")
    w.line("bool previous_pending;")
    w.line("bool has_previous;")
    w.line("bool has_data;")
    w.line("bool valid;")
    w.end_block(" ui_data_binding_cache_entry_t;")
    w.begin_block("typedef enum")
    w.line("UI_DATA_EVENT_CHANGE = 0,")
    w.line("UI_DATA_EVENT_WRITE_ACK")
    w.end_block(" ui_data_event_kind_t;")
    w.begin_block("typedef struct ui_data_event_t")
    w.line("ui_data_event_kind_t kind;")
    w.line("const char *point;")
    w.line("ui_data_value_t value;")
    w.line("char text[UI_DATA_STRING_CAPACITY];")
    w.line("uint32_t device_sequence;")
    w.line("uint64_t timestamp_ms;")
    w.line("ui_data_quality_t quality;")
    w.line("bool connected;")
    w.line("uint32_t session_id;")
    w.line("uint32_t point_sequence;")
    w.line("uint32_t request_id;")
    w.line("ui_data_write_status_t status;")
    w.line("bool has_value;")
    w.end_block(" ui_data_event_t;")
    w.begin_block("typedef struct ui_data_command_event_t")
    w.line("ui_data_command_request_t request;")
    w.line("char command[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t payload;")
    w.line("char payload_text[UI_DATA_STRING_CAPACITY];")
    w.line("bool has_payload;")
    w.line("ui_data_value_t result;")
    w.line("char result_text[UI_DATA_STRING_CAPACITY];")
    w.line("bool has_result;")
    w.line("bool accepted;")
    w.end_block(" ui_data_command_event_t;")
    w.begin_block("typedef struct ui_data_pending_command_t")
    w.line("ui_data_command_request_t request;")
    w.line("char command[UI_DATA_STRING_CAPACITY];")
    w.line("ui_data_value_t payload;")
    w.line("char payload_text[UI_DATA_STRING_CAPACITY];")
    w.line("uint32_t started_ms;")
    w.line("uint32_t timeout_ms;")
    w.line("bool has_payload;")
    w.line("bool requires_confirmation;")
    w.line("bool active;")
    w.end_block(" ui_data_pending_command_t;")
    w.begin_block("typedef struct ui_data_bindings_t")
    w.line("ui_router_t *router;")
    w.line("const ui_data_port_t *port;")
    w.line("bool subscribed;")
    w.line("bool applying;")
    w.line("uint32_t sequence;")
    w.line("uint32_t session_id;")
    w.line("uint32_t next_request_id;")
    w.line("uint32_t next_command_request_id;")
    w.line("ui_data_command_ack_cb_t command_ack;")
    w.line("void *command_ack_context;")
    w.line("uint32_t now_ms;")
    w.line("uint32_t poll_last_ms[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.line("uint32_t write_timeout_ms;")
    w.comment("SPSC queue: a host with multiple producer threads must serialize callbacks in its data adapter.")
    w.line("volatile uint16_t event_head;")
    w.line("volatile uint16_t event_tail;")
    w.line("uint32_t dropped_events;")
    w.line("ui_data_event_t events[UI_DATA_EVENT_QUEUE_CAPACITY];")
    w.line("volatile uint16_t command_head;")
    w.line("volatile uint16_t command_tail;")
    w.line("uint32_t dropped_commands;")
    w.line("ui_data_command_event_t command_events[UI_DATA_COMMAND_QUEUE_CAPACITY];")
    w.line("ui_data_pending_command_t pending_commands[UI_DATA_COMMAND_QUEUE_CAPACITY];")
    w.line("ui_data_binding_cache_entry_t cache[UI_DATA_BINDING_CACHE_CAPACITY];")
    w.end_block(" ui_data_bindings_t;")
    w.blank()
    w.line("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_deinit(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port);")
    w.line("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value);")
    w.line("void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample);")
    w.line("bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);")
    w.line("bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value);")
    w.line("bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point);")
    w.line("bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point);")
    w.line("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings);")
    w.line("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings);")
    w.comment("Call from the LVGL/UI thread. Device callbacks only enqueue owned copies.")
    w.line("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms);")
    w.line("void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms);")
    w.line("uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings);")
    w.line("uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings);")
    w.line("bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload);")
    w.line("void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context);")
    return w.text()


def _emit_apply_for_page(w: CWriter, project: ProjectIR, page: PageIR, transform_catalog: dict[tuple[str, str, str, str], str]) -> None:
    prefix = page_prefix(page)
    page_type = page_type_name(page)
    w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
    w._indent += 1
    w.line("{")
    w._indent += 1
    w.line(f"{page_type} *page = ui_router_page_{page.name}(bindings->router);")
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
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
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
    w.line("ui_data_bindings_t *bindings = lv_event_get_user_data(event);")
    w.line("if (!bindings || bindings->applying) return;")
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
    for widget in page.widgets:
        for binding in widget.bindings:
            if binding.mode not in {"write", "two_way"} or not _binding_point(binding):
                continue
            event_code = "LV_EVENT_READY" if binding.kind == BindingKind.TEXT else "LV_EVENT_VALUE_CHANGED"
            w.line(
                f"if ({widget_access(widget)}) lv_obj_add_event_cb({widget_access(widget)}, "
                f"{_write_callback_name(page, widget, binding)}, {event_code}, bindings);"
            )
    for instance, component in _component_instances(project, page):
        for widget in component.widgets:
            for binding in widget.bindings:
                if binding.mode not in {"write", "two_way"} or not _binding_point(binding):
                    continue
                event_code = "LV_EVENT_READY" if binding.kind == BindingKind.TEXT else "LV_EVENT_VALUE_CHANGED"
                target = f"page->components.{instance.c_ident}.widgets.{widget.c_ident}"
                w.line(
                    f"if ({target}) lv_obj_add_event_cb({target}, "
                    f"{_write_component_callback_name(component, widget, binding)}, {event_code}, bindings);"
                )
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
        if binding_kind in {BindingKind.OPTIONS, BindingKind.VISIBLE, BindingKind.ASSET}:
            event_code = "LV_EVENT_READY" if binding_kind == BindingKind.OPTIONS else "LV_EVENT_VALUE_CHANGED"
        else:
            event_code = "LV_EVENT_VALUE_CHANGED"
        target = f"page->components.{instance.c_ident}.widgets.{child.c_ident}"
        w.line(
            f"if ({target}) lv_obj_add_event_cb({target}, "
            f"{_route_callback_name(page, instance, child, str(route.get('property') or ''))}, {event_code}, bindings);"
        )
    w.line("break;")
    w._indent -= 1
    w.line("}")
    w._indent -= 1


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


def emit_data_bindings_source(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated data routing implementation; device data arrives through ui_data_port_t.")
    w.include_local("ui_data_bindings.h")
    w.include_local("ui_router.h")
    w.include_sys("stddef.h")
    w.include_sys("stdio.h")
    w.include_sys("string.h")
    w.blank()
    transform_catalog, transform_definitions = _transform_catalog(project)
    for name, pipeline, input_type, output_type in transform_definitions:
        _emit_transform_function(w, name, pipeline, input_type, output_type)
    if transform_definitions:
        w.blank()
    w.line("static uint32_t ui_data_bindings_next_session_id = 1u;")
    w.line("static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result);")
    w.blank()
    w.begin_block("static void ui_data_bindings_on_command_ack(void *callback_context, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("(void)ui_data_bindings_enqueue_command_ack(bindings, request, accepted, result);")
    w.end_block()
    w.blank()
    for page in project.pages:
        for widget in page.widgets:
            for binding in widget.bindings:
                if binding.mode in {"write", "two_way"}:
                    transform_name = _transform_name(transform_catalog, project, _binding_point(binding), binding.kind.value, binding.transform, "write")
                    _emit_write_callback(w, project, page, widget, binding, transform_name)
    for component in project.components:
        for widget in component.widgets:
            for binding in widget.bindings:
                # A v4 component definition exposes a port, not a device
                # point.  Its concrete write callback is emitted below from
                # the expanded instance route; only legacy direct bindings
                # have a point here.
                if binding.mode in {"write", "two_way"} and _binding_point(binding):
                    transform_name = _transform_name(transform_catalog, project, _binding_point(binding), binding.kind.value, binding.transform, "write")
                    _emit_component_write_callback(w, project, component, widget, binding, transform_name)
    component_by_name = {component.name: component for component in project.components}
    for page in project.pages:
        instance_widgets = {
            widget.object_id: widget
            for widget in page.widgets
            if widget.kind == WidgetKind.COMPONENT
        }
        for route in project.binding_routes:
            if str(route.get("page") or "") != page.name or route.get("source") != "component_instance":
                continue
            if str(route.get("mode") or "") not in {"write", "two_way"} or not route.get("point"):
                continue
            instance_id = str(route.get("instance_path") or "").rsplit("/", 1)[-1]
            instance = instance_widgets.get(instance_id)
            component = component_by_name.get(str(route.get("component") or "")) if instance else None
            if instance is None or component is None:
                continue
            child = next((item for item in component.widgets if item.object_id == str(route.get("widget_id") or "")), None)
            if child is not None:
                _emit_component_route_write_callback(
                    w, page, instance, component, child,
                    str(route.get("property") or ""), str(route.get("point") or ""),
                    _transform_name(transform_catalog, project, str(route.get("point") or ""), str(route.get("property") or ""), route.get("transform") or {}, "write"),
                )
    w.begin_block("static bool ui_data_bindings_is_known_point(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return true;")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static const void *ui_data_bindings_resolve_asset(const ui_data_bindings_t *bindings, const char *asset_id)")
    w.line("if (!bindings || !bindings->port || !bindings->port->resolve_asset || !asset_id) return NULL;")
    w.line("return bindings->port->resolve_asset(bindings->port->context, asset_id);")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_is_known_command(const char *command, const ui_data_value_t *payload)")
    w.line("if (!command) return false;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        payload_type = str(command.get("payload_type") or "none")
        if not command_id:
            continue
        if payload_type == "none":
            condition = "payload == NULL"
        else:
            token = _value_type_name(payload_type)
            condition = f"payload != NULL && payload->type == {token}"
        w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {condition};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_command_requires_confirmation(const char *command)")
    w.line("if (!command) return false;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        if command_id:
            w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {'true' if bool(command.get('requires_confirmation', True)) else 'false'};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static uint32_t ui_data_bindings_command_timeout(const char *command)")
    w.line("if (!command) return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    for command in project.commands:
        command_id = str(command.get("id") or command.get("command") or "")
        if command_id:
            timeout = max(0, int(command.get("timeout_ms", 3000) or 3000))
            w.line(f"if (strcmp(command, {_c_string(command_id)}) == 0) return {timeout}u;")
    w.line("return UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_pending_command_t *ui_data_bindings_find_pending_command(ui_data_bindings_t *bindings, uint32_t session_id, uint32_t request_id)")
    w.line("if (!bindings) return NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index)")
    w.line("ui_data_pending_command_t *pending = &bindings->pending_commands[index];")
    w.line("if (pending->active && pending->request.session_id == session_id && pending->request.command_request_id == request_id) return pending;")
    w.end_block()
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_can_read(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        can_read = point.access in {"read", "read_write"}
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {'true' if can_read else 'false'};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_can_write(const char *point)")
    w.line("if (!point) return false;")
    for point in project.data_points:
        can_write = point.access in {"write", "read_write"}
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {'true' if can_write else 'false'};")
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_ownership_t ui_data_bindings_ownership(const char *point)")
    w.line("if (!point) return UI_DATA_OWNERSHIP_EXTERNAL;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {_ownership_token(point.ownership)};")
    w.line("return UI_DATA_OWNERSHIP_EXTERNAL;")
    w.end_block()
    w.blank()
    w.begin_block("static ui_data_binding_cache_entry_t *ui_data_bindings_find(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("if (bindings->cache[index].valid && strcmp(bindings->cache[index].point, point) == 0) return &bindings->cache[index];")
    w.end_block()
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static const char *ui_data_bindings_canonical_point(const char *point)")
    w.line("if (!point) return NULL;")
    for point in project.data_points:
        w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return {_c_string(point.point_id)};")
    w.line("return NULL;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_accept_push(const ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return false;")
    for point in project.data_points:
        if point.subscription == "session":
            w.line(f"if (strcmp(point, {_c_string(point.point_id)}) == 0) return true;")
        elif point.subscription == "active_page":
            active_pages = [page for page in project.pages if point.point_id in _active_page_points(project, page)]
            w.begin_block(f"if (strcmp(point, {_c_string(point.point_id)}) == 0)")
            if active_pages:
                checks = " || ".join(f"ui_router_current_page(bindings->router) == UI_PAGE_ID_{page.name.upper()}" for page in active_pages)
                w.line(f"return bindings->router && ui_router_has_page(bindings->router) && ({checks});")
            else:
                w.line("return false;")
            w.end_block()
    w.line("return false;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_value_copy(ui_data_value_t *destination, char *text_storage, const ui_data_value_t *source)")
    w.line("if (!destination || !text_storage || !source) return false;")
    w.line("*destination = *source;")
    w.begin_block("if (source->type == UI_DATA_VALUE_STRING)")
    w.line("if (!source->as.string) return false;")
    w.line("size_t length = 0;")
    w.line("while (length < UI_DATA_STRING_CAPACITY && source->as.string[length] != '\\0') ++length;")
    w.line("if (length >= UI_DATA_STRING_CAPACITY) return false;")
    w.line("memcpy(text_storage, source->as.string, length + 1u);")
    w.line("destination->as.string = text_storage;")
    w.end_block()
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_enqueue(ui_data_bindings_t *bindings, ui_data_event_t *event)")
    w.line("if (!bindings || !event) return false;")
    w.line("uint16_t head = bindings->event_head;")
    w.line("uint16_t next = (uint16_t)((head + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);")
    w.begin_block("if (next == bindings->event_tail)")
    w.line("++bindings->dropped_events;")
    w.line("return false;")
    w.end_block()
    w.line("bindings->events[head] = *event;")
    w.begin_block("if (event->has_value && event->value.type == UI_DATA_VALUE_STRING)")
    w.line("bindings->events[head].value.as.string = bindings->events[head].text;")
    w.end_block()
    w.line("bindings->event_head = next;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_enqueue_command_ack(ui_data_bindings_t *bindings, const ui_data_command_request_t *request, bool accepted, const ui_data_value_t *result)")
    w.line("if (!bindings || !request || !request->command) return false;")
    w.line("uint16_t head = bindings->command_head;")
    w.line("uint16_t next = (uint16_t)((head + 1u) % UI_DATA_COMMAND_QUEUE_CAPACITY);")
    w.begin_block("if (next == bindings->command_tail)")
    w.line("++bindings->dropped_commands;")
    w.line("return false;")
    w.end_block()
    w.line("ui_data_command_event_t *event = &bindings->command_events[head];")
    w.line("memset(event, 0, sizeof(*event));")
    w.line("size_t command_length = 0u;")
    w.line("while (command_length < UI_DATA_STRING_CAPACITY && request->command[command_length] != '\\0') ++command_length;")
    w.line("if (command_length >= UI_DATA_STRING_CAPACITY) return false;")
    w.line("memcpy(event->command, request->command, command_length + 1u);")
    w.line("event->request = *request;")
    w.line("event->request.command = event->command;")
    w.begin_block("if (request->payload)")
    w.line("if (!ui_data_value_copy(&event->payload, event->payload_text, request->payload)) return false;")
    w.line("event->has_payload = true;")
    w.line("event->request.payload = &event->payload;")
    w.end_block()
    w.begin_block("if (result)")
    w.line("if (!ui_data_value_copy(&event->result, event->result_text, result)) return false;")
    w.line("event->has_result = true;")
    w.end_block()
    w.line("event->accepted = accepted;")
    w.line("bindings->command_head = next;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_remember(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("const char *canonical_point = ui_data_bindings_canonical_point(point);")
    w.line("if (!bindings || !canonical_point || !value) return false;")
    w.line("point = canonical_point;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry)")
    w.line("if (!ui_data_value_copy(&entry->data_value, entry->data_text, value)) return false;")
    w.line("entry->has_data = true;")
    w.end_block()
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.comment("Keep the latest device value even while UI ownership keeps the displayed override.")
    w.line("return true;")
    w.end_block()
    w.begin_block("if (!entry)")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.begin_block("if (!bindings->cache[index].valid)")
    w.line("entry = &bindings->cache[index];")
    w.line("break;")
    w.end_block()
    w.end_block()
    w.end_block()
    w.line("if (!entry) return false;")
    w.begin_block("if (entry->valid && source == UI_DATA_SOURCE_SESSION)")
    w.line("if (!ui_data_value_copy(&entry->previous_value, entry->previous_text, &entry->value)) return false;")
    w.line("entry->previous_source = entry->source;")
    w.line("entry->previous_pending = entry->pending_local;")
    w.line("entry->has_previous = true;")
    w.end_block()
    w.line("if (!ui_data_value_copy(&entry->value, entry->value_text, value)) return false;")
    w.line("entry->point = point;")
    w.line("entry->source = source;")
    w.line("entry->sequence = ++bindings->sequence;")
    w.line("entry->pending_local = source == UI_DATA_SOURCE_SESSION;")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA)")
    w.line("if (!ui_data_value_copy(&entry->data_value, entry->data_text, value)) return false;")
    w.line("entry->has_data = true;")
    w.end_block()
    w.line("entry->valid = true;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static bool ui_data_bindings_apply_internal(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value, ui_data_state_source_t source)")
    w.line("if (!bindings || !point || !value) return false;")
    w.line("if (!ui_data_bindings_is_known_point(point)) return false;")
    w.line("if (source == UI_DATA_SOURCE_DATA && !ui_data_bindings_can_read(point)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (source == UI_DATA_SOURCE_DATA && entry && entry->pending_local && ui_data_bindings_ownership(point) == UI_DATA_OWNERSHIP_UI)")
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("return false;")
    w.end_block()
    w.line("if (!ui_data_bindings_remember(bindings, point, value, source)) return false;")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry) return false;")
    w.line("value = &entry->value;")
    w.line("if (!bindings->router || !ui_router_has_page(bindings->router)) return false;")
    w.line("bool applied = false;")
    w.line("bindings->applying = true;")
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        _emit_apply_for_page(w, project, page, transform_catalog)
    w.line("default: break;")
    w.end_block()
    w.line("bindings->applying = false;")
    w.line("return applied;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_unsubscribe_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port) return;")
    w.begin_block("if (bindings->port->unsubscribe_sample)")
    w.line("bindings->port->unsubscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);")
    w.end_block()
    for point in project.data_points:
        if point.subscription in {"session", "active_page"}:
            w.line(f"if (bindings->port->unsubscribe_sample_point) bindings->port->unsubscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings);")
    w.begin_block("if (bindings->subscribed && bindings->port->unsubscribe)")
    w.line("bindings->port->unsubscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    w.end_block()
    for point in project.data_points:
        if point.subscription == "active_page":
            w.line(f"if (bindings->port->unsubscribe_point) bindings->port->unsubscribe_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_change, bindings);")
    w.line("bindings->subscribed = false;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_subscribe_if_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;")
    w.line("bool sample_subscribed = false;")
    w.begin_block("if (bindings->port && bindings->port->subscribe_sample_point)")
    for point in project.data_points:
        if point.subscription == "session":
            w.line(f"sample_subscribed = bindings->port->subscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings) || sample_subscribed;")
    if any(point.subscription == "active_page" for point in project.data_points):
        active_points_by_page = {page.name: _active_page_points(project, page) for page in project.pages}
        w.begin_block("switch (ui_router_current_page(bindings->router))")
        for page in project.pages:
            w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
            w._indent += 1
            for point in project.data_points:
                if point.subscription == "active_page" and point.point_id in active_points_by_page.get(page.name, set()):
                    w.line(f"sample_subscribed = bindings->port->subscribe_sample_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_sample, bindings) || sample_subscribed;")
            w.line("break;")
            w._indent -= 1
        w.line("default: break;")
        w.end_block()
    w.end_block()
    w.begin_block("if (bindings->port && bindings->port->subscribe_sample)")
    w.line("if (!sample_subscribed) sample_subscribed = bindings->port->subscribe_sample(bindings->port->context, ui_data_bindings_on_sample, bindings);")
    w.end_block()
    # A v3 adapter exposes the metadata callback as the authoritative stream;
    # do not also register the legacy callback or every sample would repaint
    # twice.  Legacy point subscriptions remain the fallback when the adapter
    # only implements the v1/v2 surface.
    w.begin_block("if (!sample_subscribed)")
    if any(point.subscription == "session" for point in project.data_points):
        w.line("if (bindings->port && bindings->port->subscribe)")
        w.line("    bindings->subscribed = bindings->port->subscribe(bindings->port->context, ui_data_bindings_on_change, bindings);")
    if any(point.subscription == "active_page" for point in project.data_points):
        active_points_by_page = {page.name: _active_page_points(project, page) for page in project.pages}
        w.begin_block("switch (ui_router_current_page(bindings->router))")
        for page in project.pages:
            w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
            w._indent += 1
            for point in project.data_points:
                if point.subscription == "active_page" and point.point_id in active_points_by_page.get(page.name, set()):
                    w.line(f"if (bindings->port && bindings->port->subscribe_point) (void)bindings->port->subscribe_point(bindings->port->context, {_c_string(point.point_id)}, ui_data_bindings_on_change, bindings);")
            w.line("break;")
            w._indent -= 1
        w.line("default: break;")
        w.end_block()
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_on_change(void *callback_context, const char *point, const ui_data_value_t *value)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("ui_data_event_t event = {0};")
    w.line("event.kind = UI_DATA_EVENT_CHANGE;")
    # The v1 callback has no quality/connection metadata.  The compatibility
    # contract treats a delivered sample as a good, connected value with an
    # unknown timestamp instead of accidentally presenting it as offline.
    w.line("event.quality = UI_DATA_QUALITY_GOOD;")
    w.line("event.connected = true;")
    w.line("event.point = ui_data_bindings_canonical_point(point);")
    w.line("if (!bindings || !event.point || !ui_data_bindings_accept_push(bindings, event.point) || !ui_data_value_copy(&event.value, event.text, value)) return;")
    w.line("event.has_value = true;")
    w.line("(void)ui_data_bindings_enqueue(bindings, &event);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_on_sample(void *callback_context, const ui_data_sample_t *sample)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("ui_data_event_t event = {0};")
    w.line("if (!bindings || !sample || !sample->point) return;")
    w.line("event.kind = UI_DATA_EVENT_CHANGE;")
    w.line("event.point = ui_data_bindings_canonical_point(sample->point);")
    w.line("if (!event.point || !ui_data_bindings_accept_push(bindings, event.point)) return;")
    w.line("event.device_sequence = sample->device_sequence;")
    w.line("event.timestamp_ms = sample->timestamp_ms;")
    w.line("event.quality = sample->quality == UI_DATA_QUALITY_UNKNOWN && sample->connected ? UI_DATA_QUALITY_GOOD : sample->quality;")
    w.line("event.connected = sample->connected;")
    w.begin_block("if (sample->connected)")
    w.line("if (!ui_data_value_copy(&event.value, event.text, &sample->value)) return;")
    w.line("event.has_value = true;")
    w.end_block()
    w.line("(void)ui_data_bindings_enqueue(bindings, &event);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_apply(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("return ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_apply_write_ack(ui_data_bindings_t *bindings, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value)")
    w.line("if (!bindings || !request || request->session_id != bindings->session_id) return;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, request->point);")
    w.line("if (!entry || !entry->write_pending || entry->pending_request_id != request->request_id) return;")
    w.line("entry->write_pending = false;")
    w.begin_block("if (status == UI_DATA_WRITE_ACCEPTED)")
    w.begin_block("if (ui_data_bindings_ownership(request->point) != UI_DATA_OWNERSHIP_UI)")
    w.line("entry->pending_local = false;")
    w.comment("A device push accepted after this write has already advanced the entry sequence. The old acknowledgement may close the request, but must never rewind the visible/device cache.")
    w.line("if (entry->sequence <= request->point_sequence) (void)ui_data_bindings_apply_internal(bindings, request->point, confirmed_value ? confirmed_value : &entry->value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.line("entry->has_failed = false;")
    w.end_block()
    w.begin_block("else")
    w.line("const ui_data_value_t *failed = entry->has_queued ? &entry->queued_value : &entry->value;")
    w.line("if (ui_data_value_copy(&entry->failed_value, entry->failed_text, failed)) entry->has_failed = true;")
    w.line("entry->has_queued = false;")
    w.line("entry->pending_local = false;")
    w.begin_block("if (entry->has_previous)")
    w.line("ui_data_value_t previous = entry->previous_value;")
    w.line("ui_data_state_source_t previous_source = entry->previous_source;")
    w.line("entry->has_previous = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, request->point, &previous, previous_source);")
    w.end_block()
    w.end_block()
    w.begin_block("if (status == UI_DATA_WRITE_ACCEPTED && entry->has_queued)")
    w.line("ui_data_value_t queued = {0};")
    w.line("char queued_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("if (!ui_data_value_copy(&queued, queued_text, &entry->queued_value)) return;")
    w.line("entry->has_queued = false;")
    w.line("(void)ui_data_bindings_write(bindings, request->point, &queued);")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_on_write_ack(void *callback_context, const ui_data_write_request_t *request, ui_data_write_status_t status, const ui_data_value_t *confirmed_value)")
    w.line("ui_data_bindings_t *bindings = (ui_data_bindings_t *)callback_context;")
    w.line("ui_data_event_t event = {0};")
    w.line("if (!bindings || !request || request->session_id != bindings->session_id) return;")
    w.line("event.kind = UI_DATA_EVENT_WRITE_ACK;")
    w.line("event.point = ui_data_bindings_canonical_point(request->point);")
    w.line("event.session_id = request->session_id;")
    w.line("event.point_sequence = request->point_sequence;")
    w.line("event.request_id = request->request_id;")
    w.line("event.status = status;")
    w.begin_block("if (confirmed_value)")
    w.line("if (!ui_data_value_copy(&event.value, event.text, confirmed_value)) return;")
    w.line("event.has_value = true;")
    w.end_block()
    w.line("(void)ui_data_bindings_enqueue(bindings, &event);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_process_pending(ui_data_bindings_t *bindings, uint32_t now_ms)")
    w.line("if (!bindings) return;")
    w.line("bindings->now_ms = now_ms;")
    w.line("ui_data_bindings_poll_active(bindings);")
    w.begin_block("while (bindings->event_tail != bindings->event_head)")
    w.line("uint16_t tail = bindings->event_tail;")
    w.line("ui_data_event_t event = bindings->events[tail];")
    w.begin_block("if (event.has_value && event.value.type == UI_DATA_VALUE_STRING)")
    w.line("event.value.as.string = bindings->events[tail].text;")
    w.end_block()
    w.begin_block("if (event.kind == UI_DATA_EVENT_CHANGE)")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, event.point);")
    w.begin_block("if (!event.connected)")
    w.begin_block("if (entry)")
    w.line("entry->timestamp_ms = event.timestamp_ms;")
    w.line("entry->quality = event.quality == UI_DATA_QUALITY_UNKNOWN ? UI_DATA_QUALITY_OFFLINE : event.quality;")
    w.line("entry->connected = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (!event.device_sequence || !entry || event.device_sequence > entry->data_sequence)")
    w.line("(void)ui_data_bindings_apply(bindings, event.point, &event.value);")
    w.line("entry = ui_data_bindings_find(bindings, event.point);")
    w.begin_block("if (entry && (event.device_sequence || event.quality != UI_DATA_QUALITY_UNKNOWN || event.connected))")
    w.line("if (event.device_sequence) entry->data_sequence = event.device_sequence;")
    w.line("entry->timestamp_ms = event.timestamp_ms;")
    w.line("entry->quality = event.quality;")
    w.line("entry->connected = event.connected;")
    w.end_block()
    w.end_block()
    w.end_block()
    w.begin_block("else")
    w.line("ui_data_write_request_t request = { event.session_id, event.point_sequence, event.request_id, event.point, NULL };")
    w.line("ui_data_bindings_apply_write_ack(bindings, &request, event.status, event.has_value ? &event.value : NULL);")
    w.end_block()
    w.line("bindings->event_tail = (uint16_t)((tail + 1u) % UI_DATA_EVENT_QUEUE_CAPACITY);")
    w.end_block()
    w.begin_block("while (bindings->command_tail != bindings->command_head)")
    w.line("uint16_t tail = bindings->command_tail;")
    w.line("ui_data_command_event_t *event = &bindings->command_events[tail];")
    w.begin_block("if (bindings->command_ack)")
    w.line("bindings->command_ack(bindings->command_ack_context, &event->request, event->accepted, event->has_result ? &event->result : NULL);")
    w.end_block()
    w.line("ui_data_pending_command_t *pending = ui_data_bindings_find_pending_command(bindings, event->request.session_id, event->request.command_request_id);")
    w.line("if (pending) memset(pending, 0, sizeof(*pending));")
    w.line("bindings->command_tail = (uint16_t)((tail + 1u) % UI_DATA_COMMAND_QUEUE_CAPACITY);")
    w.end_block()
    w.begin_block("for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index)")
    w.line("ui_data_pending_command_t *pending = &bindings->pending_commands[index];")
    w.begin_block("if (pending->active && pending->timeout_ms && (uint32_t)(now_ms - pending->started_ms) >= pending->timeout_ms)")
    w.begin_block("if (pending->requires_confirmation && bindings->command_ack)")
    w.line("bindings->command_ack(bindings->command_ack_context, &pending->request, false, NULL);")
    w.end_block()
    w.line("memset(pending, 0, sizeof(*pending));")
    w.end_block()
    w.end_block()
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("ui_data_binding_cache_entry_t *entry = &bindings->cache[index];")
    w.begin_block("if (entry->valid && entry->write_pending && bindings->write_timeout_ms && (uint32_t)(now_ms - entry->pending_started_ms) >= bindings->write_timeout_ms)")
    w.line("ui_data_write_request_t request = { bindings->session_id, entry->pending_point_sequence, entry->pending_request_id, entry->point, NULL };")
    w.line("ui_data_bindings_apply_write_ack(bindings, &request, UI_DATA_WRITE_TIMEOUT, NULL);")
    w.end_block()
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_write_timeout(ui_data_bindings_t *bindings, uint32_t timeout_ms)")
    w.line("if (bindings) bindings->write_timeout_ms = timeout_ms;")
    w.end_block()
    w.begin_block("uint32_t ui_data_bindings_dropped_events(const ui_data_bindings_t *bindings)")
    w.line("return bindings ? bindings->dropped_events : 0u;")
    w.end_block()
    w.begin_block("uint32_t ui_data_bindings_dropped_commands(const ui_data_bindings_t *bindings)")
    w.line("return bindings ? bindings->dropped_commands : 0u;")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_write(ui_data_bindings_t *bindings, const char *point, const ui_data_value_t *value)")
    w.line("if (!bindings || !point || !value || !ui_data_bindings_is_known_point(point) || !ui_data_bindings_can_write(point) || !bindings->port || (!bindings->port->write && !bindings->port->write_async)) return false;")
    w.line("ui_data_binding_cache_entry_t *before = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (before && before->write_pending && bindings->port->write_async)")
    w.line("if (!ui_data_value_copy(&before->queued_value, before->queued_text, value)) return false;")
    w.line("before->has_queued = true;")
    w.line("return true;")
    w.end_block()
    w.line("bool had_previous = before && before->valid;")
    w.line("ui_data_value_t previous_value = {0};")
    w.line("char previous_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("ui_data_state_source_t previous_source = UI_DATA_SOURCE_DESIGN;")
    w.line("bool previous_pending = false;")
    w.begin_block("if (had_previous)")
    w.line("if (!ui_data_value_copy(&previous_value, previous_text, &before->value)) return false;")
    w.line("previous_source = before->source;")
    w.line("previous_pending = before->pending_local;")
    w.end_block()
    w.line("if (!ui_data_bindings_remember(bindings, point, value, UI_DATA_SOURCE_SESSION)) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry) return false;")
    w.line("entry->has_failed = false;")
    w.begin_block("if (bindings->port->write_async)")
    w.line("ui_data_write_request_t request = {0};")
    w.line("entry->write_pending = true;")
    w.line("entry->pending_request_id = ++bindings->next_request_id;")
    w.line("entry->pending_point_sequence = entry->sequence;")
    w.line("entry->pending_started_ms = bindings->now_ms;")
    w.line("request.session_id = bindings->session_id;")
    w.line("request.point_sequence = entry->pending_point_sequence;")
    w.line("request.request_id = entry->pending_request_id;")
    w.line("request.point = entry->point;")
    w.line("request.value = &entry->value;")
    w.line("if (bindings->port->write_async(bindings->port->context, &request, ui_data_bindings_on_write_ack, bindings)) return true;")
    w.line("entry->write_pending = false;")
    w.end_block()
    w.line("bool ok = bindings->port->write ? bindings->port->write(bindings->port->context, point, value) : false;")
    w.begin_block("if (!ok)")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.begin_block("if (!had_previous)")
    w.begin_block("if (entry)")
    w.line("entry->valid = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (entry)")
    w.line("if (!ui_data_value_copy(&entry->value, entry->value_text, &previous_value)) return false;")
    w.line("entry->source = previous_source;")
    w.line("entry->pending_local = previous_pending;")
    w.line("entry->has_previous = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, point, &previous_value, previous_source);")
    w.line("entry->has_previous = false;")
    w.end_block()
    w.end_block()
    w.begin_block("else if (ui_data_bindings_ownership(point) != UI_DATA_OWNERSHIP_UI)")
    w.line("entry = ui_data_bindings_find(bindings, point);")
    w.line("if (entry) entry->pending_local = false;")
    w.line("(void)ui_data_bindings_apply_internal(bindings, point, value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.line("return ok;")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_retry_failed(ui_data_bindings_t *bindings, const char *point)")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry || !entry->has_failed || entry->write_pending) return false;")
    w.line("ui_data_value_t failed = {0};")
    w.line("char failed_text[UI_DATA_STRING_CAPACITY] = {0};")
    w.line("if (!ui_data_value_copy(&failed, failed_text, &entry->failed_value)) return false;")
    w.line("entry->has_failed = false;")
    w.line("return ui_data_bindings_write(bindings, point, &failed);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_reset_local(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !point) return false;")
    w.line("ui_data_binding_cache_entry_t *entry = ui_data_bindings_find(bindings, point);")
    w.line("if (!entry || !entry->pending_local) return false;")
    w.line("entry->pending_local = false;")
    w.begin_block("if (entry->has_data)")
    w.line("return ui_data_bindings_apply_internal(bindings, point, &entry->data_value, UI_DATA_SOURCE_DATA);")
    w.end_block()
    w.line("if (bindings->port && bindings->port->read) return ui_data_bindings_refresh_point(bindings, point);")
    w.begin_block("if (entry->has_previous)")
    w.line("ui_data_value_t previous = entry->previous_value;")
    w.line("ui_data_state_source_t previous_source = entry->previous_source;")
    w.line("entry->has_previous = false;")
    w.line("bool restored = ui_data_bindings_apply_internal(bindings, point, &previous, previous_source);")
    w.line("entry->has_previous = false;")
    w.line("return restored;")
    w.end_block()
    w.line("entry->valid = false;")
    w.line("return true;")
    w.end_block()
    w.blank()
    w.begin_block("static void ui_data_bindings_apply_cached_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_BINDING_CACHE_CAPACITY; ++index)")
    w.line("if (bindings->cache[index].valid) (void)ui_data_bindings_apply_internal(bindings, bindings->cache[index].point, &bindings->cache[index].value, bindings->cache[index].source);")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_bind_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router)) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        _emit_bind_for_page(w, project, page)
    w.line("default: break;")
    w.end_block()
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_refresh_point(ui_data_bindings_t *bindings, const char *point)")
    w.line("if (!bindings || !bindings->port || !bindings->port->read || !point || !ui_data_bindings_can_read(point)) return false;")
    w.line("ui_data_value_t value = {0};")
    w.line("if (!bindings->port->read(bindings->port->context, point, &value)) return false;")
    w.line("return ui_data_bindings_apply(bindings, point, &value);")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_refresh_active(ui_data_bindings_t *bindings)")
    w.line("/* page-show policy only; refresh the visible page, not the whole project. */")
    w.begin_block("if (!bindings || !bindings->router || !ui_router_has_page(bindings->router))")
    w.line("return;")
    w.end_block()
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        w._indent += 1
        for point, _value_type in _read_bindings_for_page(project, page, frozenset({"on_page_show"})):
            w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
        w.line("break;")
        w._indent -= 1
    w.line("default: break;")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_poll_active(ui_data_bindings_t *bindings)")
    w.line("if (!bindings || !bindings->port || !bindings->port->read) return;")
    poll_rows = _read_bindings(project, frozenset({"poll"}))
    poll_indices = {point: index for index, (point, _value_type) in enumerate(poll_rows)}
    w.begin_block("if (!bindings->router || !ui_router_has_page(bindings->router))")
    w.line("return;")
    w.end_block()
    w.begin_block("switch (ui_router_current_page(bindings->router))")
    for page in project.pages:
        w.line(f"case UI_PAGE_ID_{page.name.upper()}:")
        w._indent += 1
        for point, _value_type in _read_bindings_for_page(project, page, frozenset({"poll"})):
            index = poll_indices.get(point)
            if index is None:
                continue
            interval = next((item.interval_ms for item in project.data_points if item.point_id == point), 1000)
            w.begin_block(f"if ((uint32_t)(bindings->now_ms - bindings->poll_last_ms[{index}]) >= {max(50, int(interval))}u)")
            w.line(f"(void)ui_data_bindings_refresh_point(bindings, {_c_string(point)});")
            w.line(f"bindings->poll_last_ms[{index}] = bindings->now_ms;")
            w.end_block()
        w.line("break;")
        w._indent -= 1
    w.line("default: break;")
    w.end_block()
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_port(ui_data_bindings_t *bindings, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("bindings->port = port;")
    w.line("bindings->subscribed = false;")
    w.line("ui_data_bindings_subscribe_if_active(bindings);")
    w.line("ui_data_bindings_refresh_active(bindings);")
    w.line("ui_data_bindings_apply_cached_active(bindings);")
    w.end_block()
    w.blank()
    w.begin_block("bool ui_data_bindings_command(ui_data_bindings_t *bindings, const char *command, const ui_data_value_t *payload)")
    w.line("if (!bindings || !bindings->port || !bindings->port->command_async || !ui_data_bindings_is_known_command(command, payload)) return false;")
    w.line("ui_data_pending_command_t *pending = NULL;")
    w.begin_block("for (size_t index = 0; index < UI_DATA_COMMAND_QUEUE_CAPACITY; ++index)")
    w.line("if (!bindings->pending_commands[index].active) { pending = &bindings->pending_commands[index]; break; }")
    w.end_block()
    w.line("if (!pending) { ++bindings->dropped_commands; return false; }")
    w.line("memset(pending, 0, sizeof(*pending));")
    w.line("size_t command_length = strlen(command);")
    w.line("if (command_length >= UI_DATA_STRING_CAPACITY) return false;")
    w.line("memcpy(pending->command, command, command_length + 1u);")
    w.line("pending->request.session_id = bindings->session_id;")
    w.line("pending->request.command_request_id = bindings->next_command_request_id++;")
    w.line("if (pending->request.command_request_id == 0u) pending->request.command_request_id = bindings->next_command_request_id++;")
    w.line("pending->request.request_id = pending->request.command_request_id;")
    w.line("pending->request.command = pending->command;")
    w.begin_block("if (payload)")
    w.line("if (!ui_data_value_copy(&pending->payload, pending->payload_text, payload)) return false;")
    w.line("pending->has_payload = true;")
    w.line("pending->request.payload = &pending->payload;")
    w.end_block()
    w.line("pending->started_ms = bindings->now_ms;")
    w.line("pending->timeout_ms = ui_data_bindings_command_timeout(command);")
    w.line("pending->requires_confirmation = ui_data_bindings_command_requires_confirmation(command);")
    w.line("pending->active = true;")
    w.line("bool dispatched = bindings->port->command_async(bindings->port->context, &pending->request, pending->requires_confirmation ? ui_data_bindings_on_command_ack : NULL, bindings);")
    w.comment("No-confirm adapters must consume/copy the request before returning; there is deliberately no pending command afterward.")
    w.line("if (!dispatched || !pending->requires_confirmation) memset(pending, 0, sizeof(*pending));")
    w.line("return dispatched;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_init(ui_data_bindings_t *bindings, ui_router_t *router, const ui_data_port_t *port)")
    w.line("if (!bindings) return;")
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.line("bindings->router = router;")
    w.line("bindings->port = port;")
    w.line("bindings->session_id = ui_data_bindings_next_session_id++;")
    w.line("bindings->write_timeout_ms = UI_DATA_DEFAULT_WRITE_TIMEOUT_MS;")
    w.line("bindings->next_command_request_id = 1u;")
    w.line("if (bindings->session_id == 0u) bindings->session_id = ui_data_bindings_next_session_id++;")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_deinit(ui_data_bindings_t *bindings)")
    w.line("if (!bindings) return;")
    w.line("ui_data_bindings_unsubscribe_active(bindings);")
    w.line("memset(bindings, 0, sizeof(*bindings));")
    w.end_block()
    w.blank()
    w.begin_block("void ui_data_bindings_set_command_ack_handler(ui_data_bindings_t *bindings, ui_data_command_ack_cb_t callback, void *callback_context)")
    w.line("if (!bindings) return;")
    w.line("bindings->command_ack = callback;")
    w.line("bindings->command_ack_context = callback_context;")
    w.end_block()
    return w.text()


def emit_mock_data_port(project: ProjectIR) -> tuple[str, str]:
    """Emit a tiny test-only in-memory adapter; it is never linked by CMake."""
    entries = list(project.data_points)
    capacity = max(1, len(entries))
    header = CWriter()
    header.comment("Generated test-only MockDataPort. Keep this out of production firmware.")
    header.line("#pragma once")
    header.include_local("ui_data_port.h")
    header.include_sys("stddef.h")
    header.blank()
    header.line(f"#define UI_MOCK_DATA_STRING_CAPACITY {max(2, int(getattr(project, 'string_capacity', 256) or 256))}u")
    header.begin_block("typedef struct ui_mock_data_entry_t")
    header.line("const char *point;")
    header.line("ui_data_value_t value;")
    header.line("char text[UI_MOCK_DATA_STRING_CAPACITY];")
    header.end_block(" ui_mock_data_entry_t;")
    header.begin_block("typedef struct ui_mock_data_port_t")
    header.line(f"ui_mock_data_entry_t entries[{capacity}];")
    header.line("size_t count;")
    header.line("ui_data_change_cb_t callback;")
    header.line("void *callback_context;")
    header.line("ui_data_sample_cb_t sample_callback;")
    header.line("void *sample_callback_context;")
    header.line("uint32_t device_sequence;")
    header.line("uint64_t timestamp_ms;")
    header.line("ui_data_quality_t quality;")
    header.line("ui_data_write_ack_cb_t write_ack;")
    header.line("void *write_ack_context;")
    header.line("ui_data_write_request_t pending_request;")
    header.line("ui_data_value_t pending_value;")
    header.line("char pending_text[UI_MOCK_DATA_STRING_CAPACITY];")
    header.line("bool pending;")
    header.line("bool connected;")
    header.line("bool reject_writes;")
    header.line("bool delay_ack;")
    header.line("ui_data_command_request_t pending_command;")
    header.line("ui_data_command_ack_cb_t command_ack;")
    header.line("void *command_ack_context;")
    header.line("bool command_pending;")
    header.line("bool reject_commands;")
    header.line("bool delay_commands;")
    header.end_block(" ui_mock_data_port_t;")
    header.line("void ui_mock_data_port_init(ui_mock_data_port_t *mock);")
    header.line("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock);")
    header.line("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value);")
    header.line("void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected);")
    header.line("void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality);")
    header.line("void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack);")
    header.line("bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock);")
    header.line("void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands);")
    header.line("bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock);")

    source = CWriter()
    source.comment("Generated MockDataPort implementation; deterministic test fixture only.")
    source.include_local("ui_mock_data_port.h")
    source.include_sys("string.h")
    source.blank()
    source.begin_block("static bool ui_mock_value_copy(ui_data_value_t *destination, char *text, const ui_data_value_t *source)")
    source.line("if (!destination || !text || !source) return false;")
    source.line("*destination = *source;")
    source.begin_block("if (source->type == UI_DATA_VALUE_STRING)")
    source.line("if (!source->as.string) return false;")
    source.line("size_t length = 0;")
    source.line("while (length < UI_MOCK_DATA_STRING_CAPACITY && source->as.string[length] != '\\0') ++length;")
    source.line("if (length >= UI_MOCK_DATA_STRING_CAPACITY) return false;")
    source.line("memcpy(text, source->as.string, length + 1u);")
    source.line("destination->as.string = text;")
    source.end_block()
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_emit_sample(ui_mock_data_port_t *mock, ui_mock_data_entry_t *entry)")
    source.line("if (!mock || !entry || !mock->sample_callback) return;")
    source.line("ui_data_sample_t sample = {0};")
    source.line("sample.point = entry->point;")
    source.line("sample.value = entry->value;")
    source.line("sample.device_sequence = ++mock->device_sequence;")
    source.line("sample.timestamp_ms = mock->timestamp_ms;")
    source.line("sample.quality = mock->quality;")
    source.line("sample.connected = mock->connected;")
    source.line("mock->sample_callback(mock->sample_callback_context, &sample);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_read(void *context, const char *point, ui_data_value_t *out_value)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !point || !out_value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("if (strcmp(mock->entries[index].point, point) == 0) { *out_value = mock->entries[index].value; return true; }")
    source.end_block()
    source.line("return false;")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_write(void *context, const char *point, const ui_data_value_t *value)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("return mock && mock->connected && !mock->reject_writes && ui_mock_data_port_set(mock, point, value);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_write_async(void *context, const ui_data_write_request_t *request, ui_data_write_ack_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !request || !request->point || !request->value || !mock->connected || mock->pending) return false;")
    source.line("if (!ui_mock_value_copy(&mock->pending_value, mock->pending_text, request->value)) return false;")
    source.line("mock->pending_request = *request;")
    source.line("mock->pending_request.value = &mock->pending_value;")
    source.line("mock->write_ack = callback;")
    source.line("mock->write_ack_context = callback_context;")
    source.line("mock->pending = true;")
    source.line("return mock->delay_ack ? true : ui_mock_data_port_confirm_pending(mock);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_subscribe(void *context, ui_data_change_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock) return false;")
    source.line("mock->callback = callback;")
    source.line("mock->callback_context = callback_context;")
    source.begin_block("if (mock->callback)")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("mock->callback(mock->callback_context, mock->entries[index].point, &mock->entries[index].value);")
    source.end_block()
    source.end_block()
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe(void *context, ui_data_change_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (mock && mock->callback == callback && mock->callback_context == callback_context) { mock->callback = NULL; mock->callback_context = NULL; }")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_subscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock) return false;")
    source.line("mock->sample_callback = callback;")
    source.line("mock->sample_callback_context = callback_context;")
    source.begin_block("if (mock->sample_callback)")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.line("ui_mock_emit_sample(mock, &mock->entries[index]);")
    source.end_block()
    source.end_block()
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe_sample(void *context, ui_data_sample_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (mock && mock->sample_callback == callback && mock->sample_callback_context == callback_context) { mock->sample_callback = NULL; mock->sample_callback_context = NULL; }")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_subscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context)")
    source.line("(void)point;")
    source.line("return ui_mock_subscribe(context, callback, callback_context);")
    source.end_block()
    source.blank()
    source.begin_block("static void ui_mock_unsubscribe_point(void *context, const char *point, ui_data_change_cb_t callback, void *callback_context)")
    source.line("(void)point;")
    source.line("ui_mock_unsubscribe(context, callback, callback_context);")
    source.end_block()
    source.blank()
    source.begin_block("static bool ui_mock_command_async(void *context, const ui_data_command_request_t *request, ui_data_command_ack_cb_t callback, void *callback_context)")
    source.line("ui_mock_data_port_t *mock = (ui_mock_data_port_t *)context;")
    source.line("if (!mock || !request || !request->command || mock->command_pending) return false;")
    source.line("if (!callback) return !mock->reject_commands;")
    source.line("if (mock->delay_commands) { mock->pending_command = *request; mock->command_ack = callback; mock->command_ack_context = callback_context; mock->command_pending = true; return true; }")
    source.line("callback(callback_context, request, !mock->reject_commands, NULL);")
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_init(ui_mock_data_port_t *mock)")
    source.line("if (!mock) return;")
    source.line("memset(mock, 0, sizeof(*mock));")
    source.line("mock->connected = true;")
    source.line("mock->quality = UI_DATA_QUALITY_GOOD;")
    for index, point in enumerate(entries):
        source.line(f"mock->entries[{index}].point = {_c_string(point.point_id)};")
        source.line(f"mock->entries[{index}].value.type = {_value_type_name(point.value_type)};")
        if point.default is not None:
            member = {"number": "number", "boolean": "boolean", "string": "string", "color": "color"}[point.value_type]
            literal = _c_string(point.default) if isinstance(point.default, str) else ("true" if point.default is True else "false" if point.default is False else str(point.default))
            source.line(f"mock->entries[{index}].value.as.{member} = {literal};")
    source.line(f"mock->count = {len(entries)};")
    source.end_block()
    source.blank()
    source.begin_block("const ui_data_port_t *ui_mock_data_port_as_port(ui_mock_data_port_t *mock)")
    source.line("static ui_data_port_t port;")
    source.line("memset(&port, 0, sizeof(port));")
    source.line("port.context = mock;")
    source.line("port.read = ui_mock_read;")
    source.line("port.write = ui_mock_write;")
    source.line("port.write_async = ui_mock_write_async;")
    source.line("port.command_async = ui_mock_command_async;")
    source.line("port.subscribe = ui_mock_subscribe;")
    source.line("port.unsubscribe = ui_mock_unsubscribe;")
    source.line("port.subscribe_point = ui_mock_subscribe_point;")
    source.line("port.unsubscribe_point = ui_mock_unsubscribe_point;")
    source.line("port.subscribe_sample = ui_mock_subscribe_sample;")
    source.line("port.unsubscribe_sample = ui_mock_unsubscribe_sample;")
    source.line("return &port;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_set(ui_mock_data_port_t *mock, const char *point, const ui_data_value_t *value)")
    source.line("if (!mock || !point || !value) return false;")
    source.begin_block("for (size_t index = 0; index < mock->count; ++index)")
    source.begin_block("if (strcmp(mock->entries[index].point, point) == 0)")
    source.line("if (!ui_mock_value_copy(&mock->entries[index].value, mock->entries[index].text, value)) return false;")
    source.line("ui_mock_emit_sample(mock, &mock->entries[index]);")
    source.line("if (mock->callback) mock->callback(mock->callback_context, point, &mock->entries[index].value);")
    source.line("return true;")
    source.end_block()
    source.end_block()
    source.line("return false;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_connected(ui_mock_data_port_t *mock, bool connected)")
    source.line("if (mock) mock->connected = connected;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_sample_metadata(ui_mock_data_port_t *mock, uint64_t timestamp_ms, ui_data_quality_t quality)")
    source.line("if (!mock) return;")
    source.line("mock->timestamp_ms = timestamp_ms;")
    source.line("mock->quality = quality;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_write_behavior(ui_mock_data_port_t *mock, bool reject_writes, bool delay_ack)")
    source.line("if (!mock) return;")
    source.line("mock->reject_writes = reject_writes;")
    source.line("mock->delay_ack = delay_ack;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_confirm_pending(ui_mock_data_port_t *mock)")
    source.line("if (!mock || !mock->pending) return false;")
    source.line("ui_data_write_status_t status = mock->reject_writes ? UI_DATA_WRITE_REJECTED : UI_DATA_WRITE_ACCEPTED;")
    source.line("mock->pending = false;")
    source.line("if (status == UI_DATA_WRITE_ACCEPTED) (void)ui_mock_data_port_set(mock, mock->pending_request.point, &mock->pending_value);")
    source.line("if (mock->write_ack) mock->write_ack(mock->write_ack_context, &mock->pending_request, status, status == UI_DATA_WRITE_ACCEPTED ? &mock->pending_value : NULL);")
    source.line("return true;")
    source.end_block()
    source.blank()
    source.begin_block("void ui_mock_data_port_set_command_behavior(ui_mock_data_port_t *mock, bool reject_commands, bool delay_commands)")
    source.line("if (!mock) return;")
    source.line("mock->reject_commands = reject_commands;")
    source.line("mock->delay_commands = delay_commands;")
    source.end_block()
    source.blank()
    source.begin_block("bool ui_mock_data_port_confirm_command(ui_mock_data_port_t *mock)")
    source.line("if (!mock || !mock->command_pending) return false;")
    source.line("ui_data_command_request_t request = mock->pending_command;")
    source.line("mock->command_pending = false;")
    source.line("if (mock->command_ack) mock->command_ack(mock->command_ack_context, &request, !mock->reject_commands, NULL);")
    source.line("return true;")
    source.end_block()
    return header.text(), source.text()


def emit_device_port_stub() -> tuple[str, str]:
    """A preserved user integration seam for the board/application layer."""
    header = """#pragma once\n#include \"ui_data_port.h\"\n\n/*\n * Populate this port with your board, fieldbus, network or application model.\n * The generated UI never includes a simulator or transport implementation.\n */\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context);\n"""
    source = """#include \"ui_device_data_port.h\"\n#include <string.h>\n\nvoid ui_device_data_port_init(ui_data_port_t *port, void *device_context)\n{\n    if (!port) return;\n    memset(port, 0, sizeof(*port));\n    port->context = device_context;\n    /* v2 compatibility: add read/write/subscribe callbacks for a synchronous\n       port. A successful write() is treated as immediate acceptance. */\n    /* v3: prefer write_async, command_async, point subscriptions and the\n       metadata sample callback; acknowledgements carry independent request\n       ordering and never touch page internals. */\n}\n"""
    return header, source


def emit_v2_compat_adapter() -> tuple[str, str]:
    """Emit an opt-in adapter for the previous synchronous device port."""
    header = """#pragma once
#include \"ui_data_port.h\"

/* Adapter for applications that still expose the v2 synchronous callbacks.
 * A successful legacy write() is treated as immediate acceptance.  Async
 * commands and metadata samples remain unavailable and return false/null so
 * the application can report a capability error explicitly. */
typedef struct ui_data_port_v2_t {
    void *context;
    bool (*read)(void *context, const char *point, ui_data_value_t *out_value);
    bool (*write)(void *context, const char *point, const ui_data_value_t *value);
    bool (*subscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
    void (*unsubscribe)(void *context, ui_data_change_cb_t callback, void *callback_context);
} ui_data_port_v2_t;

typedef struct ui_data_port_v2_adapter_t {
    ui_data_port_t port;
    ui_data_port_v2_t legacy;
} ui_data_port_v2_adapter_t;

void ui_data_port_v2_adapter_init(ui_data_port_v2_adapter_t *adapter, const ui_data_port_v2_t *legacy);
const ui_data_port_t *ui_data_port_v2_adapter_port(ui_data_port_v2_adapter_t *adapter);
"""
    source = """#include \"ui_data_port_v2_compat.h\"
#include <string.h>

static bool ui_v2_read(void *context, const char *point, ui_data_value_t *out_value)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.read && adapter->legacy.read(adapter->legacy.context, point, out_value); }
static bool ui_v2_write(void *context, const char *point, const ui_data_value_t *value)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.write && adapter->legacy.write(adapter->legacy.context, point, value); }
static bool ui_v2_subscribe(void *context, ui_data_change_cb_t callback, void *callback_context)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; return adapter && adapter->legacy.subscribe && adapter->legacy.subscribe(adapter->legacy.context, callback, callback_context); }
static void ui_v2_unsubscribe(void *context, ui_data_change_cb_t callback, void *callback_context)
{ ui_data_port_v2_adapter_t *adapter = (ui_data_port_v2_adapter_t *)context; if (adapter && adapter->legacy.unsubscribe) adapter->legacy.unsubscribe(adapter->legacy.context, callback, callback_context); }

void ui_data_port_v2_adapter_init(ui_data_port_v2_adapter_t *adapter, const ui_data_port_v2_t *legacy)
{
    if (!adapter) return;
    memset(adapter, 0, sizeof(*adapter));
    if (legacy) adapter->legacy = *legacy;
    adapter->port.context = adapter;
    adapter->port.read = ui_v2_read;
    adapter->port.write = ui_v2_write;
    adapter->port.subscribe = ui_v2_subscribe;
    adapter->port.unsubscribe = ui_v2_unsubscribe;
}

const ui_data_port_t *ui_data_port_v2_adapter_port(ui_data_port_v2_adapter_t *adapter)
{ return adapter ? &adapter->port : NULL; }
"""
    return header, source


def data_test_vectors(project: ProjectIR) -> dict[str, Any]:
    routes: list[dict[str, Any]] = []
    if project.binding_routes:
        routes.extend({
            "page": str(route.get("page") or ""),
            "instance_path": str(route.get("instance_path") or ""),
            "widget": str(route.get("widget_id") or ""),
            "property": str(route.get("property") or ""),
            "point": route.get("point"),
            "port": route.get("port"),
            "mode": str(route.get("mode") or "read"),
            "transform": route.get("transform") or {"read": [], "write": []},
        } for route in project.binding_routes)
    else:
        for page in project.pages:
            for widget in page.widgets:
                for binding in widget.bindings:
                    routes.append({
                        "page": page.name, "widget": widget.object_id,
                        "property": binding.kind.value, "point": _binding_point(binding),
                        "mode": binding.mode, "port": binding.port or None,
                        "transform": {key: list(value) for key, value in binding.transform.items()} if isinstance(binding.transform, dict) else binding.transform,
                    })
    return {
        "version": 2,
        "runtime": {
            "string_capacity": getattr(project, "string_capacity", 256),
            "event_queue_capacity": getattr(project, "event_queue_capacity", 32),
            "command_queue_capacity": getattr(project, "command_queue_capacity", 32),
        },
        "points": [
            {
                "id": point.point_id,
                "type": point.value_type,
                "access": point.access,
                "update": point.update,
                "ownership": point.ownership,
                "default": point.default,
            }
            for point in project.data_points
        ],
        "routes": routes,
        "state_vectors": [
            {
                "id": "external_confirm",
                "ownership": "external",
                "steps": ["device(10,#10)", "write(20,#11)", "device(30,#12)", "ack(20,#11)"],
                "expected": {"display": "device:30", "late_ack": "discard_value"},
            },
            {
                "id": "ui_release",
                "ownership": "ui",
                "steps": ["device(10,#10)", "write(20,#11)", "device(30,#12)", "ack(20,#11)", "release"],
                "expected": {"before_release": "ui:20", "after_release": "device:30"},
            },
            {
                "id": "last_write_wins",
                "ownership": "last_write_wins",
                "steps": ["device(1,#1)", "write(2,#2)", "device(3,#3)", "ack(2,#2)"],
                "expected": {"display": "device:3", "late_ack": "discard_value"},
            },
            {
                "id": "write_rejected",
                "ownership": "external",
                "steps": ["device(10,#1)", "write(20,#2)", "reject(#2)"],
                "expected": {"display": "device:10", "retry": "available"},
            },
        ],
        "notes": [
            "Replay points through ui_data_port_t; no PC simulator is required.",
            "v2 writes carry session_id, point_sequence and request_id; v1 write() is a synchronous acceptance adapter.",
            "Strings are copied into a 256-byte generated cache and overlong input is rejected.",
        ],
    }
