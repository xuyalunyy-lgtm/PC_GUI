"""Typed transform functions shared by page and component routes."""
from __future__ import annotations

from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.emitters._util import fingerprint
from codegen.v3.emitters.data_port import _binding_point, _c_string, _value_type_name
from codegen.v3.ir import ProjectIR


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
            w.line("if (current.type != UI_DATA_VALUE_NUMBER) return false;")
            w.line(f"current.as.number = current.as.number * ({factor}) + ({offset});")
        elif op == "clamp":
            low = repr(float(step.get("min")))
            high = repr(float(step.get("max")))
            w.line("if (current.type != UI_DATA_VALUE_NUMBER) return false;")
            w.line(f"if (current.as.number < ({low})) current.as.number = ({low});")
            w.line(f"if (current.as.number > ({high})) current.as.number = ({high});")
        elif op == "round":
            quantum = repr(float(step.get("step", 1)))
            # C casts truncate toward zero.  The signed branches implement
            # nearest-step rounding without requiring libm/-lm at link time.
            # From 2^53 on every double is a whole number of steps already,
            # and a cast of a larger (or non-finite) value is undefined.
            w.line("if (current.type != UI_DATA_VALUE_NUMBER) return false;")
            w.line(f"{{ double q = ({quantum}); double scaled = current.as.number / q; if (scaled > -9007199254740992.0 && scaled < 9007199254740992.0) {{ scaled = scaled >= 0.0 ? (double)((long long)(scaled + 0.5)) : (double)((long long)(scaled - 0.5)); current.as.number = scaled * q; }} }}")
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
