"""Common binding keys and C setter bodies for the LVGL generators."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from codegen.cwriter import CWriter
from codegen.names import enum_token


_KINDS = ("text", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color")


def binding_keys(prefix: str, bindings: dict, owner: str) -> dict[str, dict[str, str]]:
    """Map DSL keys to public C names in declaration order for both .h and manifest."""
    result = {}
    for kind in _KINDS:
        base = f"{prefix}_{kind.upper()}"
        seen: dict[str, str] = {}
        for _, binding in bindings.get(kind, ()):
            token = enum_token(base, binding.key)
            previous = seen.setdefault(token, binding.key)
            if previous != binding.key:
                raise ValueError(
                    f"{owner} 的 {kind} 绑定键名折叠后冲突："
                    f"{previous!r} 与 {binding.key!r} 均生成枚举 {token}"
                )
        result[kind] = {key: token for token, key in seen.items()}
    return result


def emit_binding_enums(header: CWriter, prefix: str, bindings: dict, owner: str, *, skip_empty: bool = False) -> None:
    for kind, keys in binding_keys(prefix, bindings, owner).items():
        if skip_empty and not keys:
            continue
        header.blank()
        with header.block("typedef enum", suffix=f" {prefix.lower()}_{kind}_key_t;"):
            header.line(f"{prefix}_{kind.upper()}_NONE = 0,")
            for token in keys.values():
                header.line(f"{token},")


def group_targets(entries: Iterable[tuple[Any, Any]]) -> dict[str, list[tuple[Any, Any]]]:
    """Collect a key's targets once, in DSL order, including shared keys."""
    groups = {}
    for widget, binding in entries:
        groups.setdefault(binding.key, []).append((widget, binding))
    return groups


def emit_setter_body(source: CWriter, prefix: str, kind: str, entries: list, context: str,
                     update: Callable[[Any, Any], None]) -> None:
    """Keep v3/v4 public symbols even for unbound properties."""
    if not entries:
        source.line(f"(void){context};")
        source.line("(void)key;")
        source.line("(void)value;")
        source.line("return false;")
        return
    guard = f"!{context} || !{context}->initialized"
    if kind == "text":
        guard += " || !value"
    source.line(f"if ({guard}) return false;")
    base = f"{prefix}_{kind.upper()}"
    with source.block("switch (key)"):
        for key, targets in group_targets(entries).items():
            source.line(f"case {enum_token(base, key)}:")
            source._indent += 1
            for widget, binding in targets:
                update(widget, binding)
            source.line("return true;")
            source._indent -= 1
        source.line("default: return false;")


def emit_options_update(source: CWriter, kind: str, obj: str, *, version: str) -> None:
    """Update a non-null dropdown or roller, preserving a still valid index."""
    mode = ", LV_ROLLER_MODE_NORMAL" if kind == "roller" else ""
    anim = ", LV_ANIM_OFF" if kind == "roller" else ""
    count = "get_option_cnt" if version == "8" else "get_option_count"
    index_type = "uint16_t" if version == "8" else "uint32_t"
    source.line(f"const char *current = lv_{kind}_get_options({obj});")
    with source.block("if (!current || strcmp(current, value) != 0)"):
        source.line(f"{index_type} selected = lv_{kind}_get_selected({obj});")
        source.line(f"lv_{kind}_set_options({obj}, value{mode});")
        source.line(f"if (selected < lv_{kind}_{count}({obj})) lv_{kind}_set_selected({obj}, selected{anim});")
