"""Project string keys, preview projection and lossless workbench interchange."""
from __future__ import annotations

import copy
import csv
import io
import json
from collections.abc import Iterator


def _fields(project: dict) -> Iterator[tuple[str, dict, str]]:
    """Yield the actual text slots, before component prop interpolation."""
    visual = {c["name"]: c.get("prop_bindings", {}) for c in project.get("components", [])}
    for collection in ("pages", "components"):
        for scope in project.get(collection) or []:
            prefix = f"{collection}.{scope['name']}"
            defaults = scope.get("props") or {}
            for name, value in defaults.items():
                if isinstance(value, str) and name not in scope.get("prop_bindings", {}):
                    yield f"{prefix}.props.{name}", defaults, name
            for widget in scope.get("widgets") or []:
                path = f"{prefix}.{widget['id']}"
                for field in ("text", "placeholder", "title", "hint"):
                    if isinstance(widget.get(field), str) or (field == "text" and widget.get("text_key")):
                        text = widget.get(field, "")
                        if field == "text" and isinstance(text, str) and text.startswith("{{") and text.endswith("}}") and text[2:-2] in defaults:
                            continue
                        key = widget.get("text_key") if field == "text" else None
                        yield key or f"{path}.{field}", widget, field
                props = widget.get("props") or {}
                for name, value in props.items():
                    if isinstance(value, str) and name not in visual.get(widget.get("component"), {}):
                        yield f"{path}.props.{name}", props, name
                for trigger, event in (widget.get("events") or {}).items():
                    if event.get("action") == "set" and event.get("property") == "text":
                        yield f"{path}.events.{trigger}.value", event, "value"


def string_catalog(project: dict) -> dict[str, str]:
    rows = {}
    for key, owner, field in _fields(project):
        rows.setdefault(key, str(owner.get(field, "")))
    for strings in (project.get("translations") or {}).values():
        for key in strings:
            rows.setdefault(key, "")
    return rows


def translated_project(project: dict, locale: str) -> dict:
    strings = (project.get("translations") or {}).get(locale)
    if not locale or not strings:
        return project
    view = copy.deepcopy(project)
    for key, owner, field in _fields(view):
        if key in strings:
            owner[field] = strings[key]
    return view


def validate_translations(value: object) -> None:
    if not isinstance(value, dict) or not all(
        isinstance(locale, str) and bool(locale.strip()) and isinstance(strings, dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in strings.items())
        for locale, strings in value.items()
    ):
        raise ValueError("translations must map language codes to string maps")


def export_strings(project: dict, fmt: str) -> str:
    translations = project.get("translations") or {}
    if fmt == "json":
        return json.dumps(translations, ensure_ascii=False, indent=2) + "\n"
    if fmt != "csv":
        raise ValueError("请选择 CSV 或 JSON")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["key", "source", *translations])
    for key, source in string_catalog(project).items():
        cells = []
        for strings in translations.values():
            value = strings.get(key)
            # Blank = untranslated. Preserve deliberately empty translations
            # and literal escape prefixes across Excel/CSV round trips.
            if value == "":
                value = r"\0"
            elif value and value.startswith("\\"):
                value = "\\" + value
            cells.append(value)
        writer.writerow([key, source, *cells])
    return stream.getvalue()


def import_strings(text: str, fmt: str) -> dict[str, dict[str, str]]:
    text = text.removeprefix("\ufeff")
    if fmt == "json":
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("翻译 JSON 含重复键")
            return obj
        result = json.loads(text, object_pairs_hook=unique)
        validate_translations(result)
        return result
    if fmt != "csv":
        raise ValueError("请选择 CSV 或 JSON")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = next(reader, [])
    locales = header[2:]
    if header[:2] != ["key", "source"] or len(set(locales)) != len(locales) or any(not s.strip() for s in locales):
        raise ValueError("CSV 表头应为 key,source,语种…，语种不能重复")
    result = {locale: {} for locale in locales}
    seen = set()
    for row in reader:
        if not row:
            continue
        if len(row) != len(header) or row[0] in seen:
            raise ValueError(f"CSV 第 {reader.line_num} 行列数不匹配或键重复")
        seen.add(row[0])
        for locale, value in zip(locales, row[2:]):
            if value:
                result[locale][row[0]] = "" if value == r"\0" else value.removeprefix("\\") if value.startswith("\\\\") else value
    return result
