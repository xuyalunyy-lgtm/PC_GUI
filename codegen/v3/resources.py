#!/usr/bin/env python3
"""Resource registry + v2→v3 migration report helpers for Generator API v3."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from codegen.v3.ir import ProjectIR, WidgetIR
from codegen.v3.enums import WidgetKind
from codegen.component_props import instance_assets
from domain.identifiers import image_symbol
from infrastructure.project_assets import normalize_asset_name


@dataclass(frozen=True)
class ResourceRecord:
    kind: str
    key: str
    source_path: str
    symbol: str
    digest: str
    users: tuple[str, ...]


# Value types whose data travels as text (anything else is a number, boolean or colour).
_SCALAR_TYPES = frozenset({"number", "boolean", "color"})
_WRITABLE_ACCESS = frozenset({"write", "read_write"})


@dataclass(frozen=True)
class DataBindingLayout:
    """Capacities of the generated ``ui_data_bindings_t``, sized by the data contract.

    Projects without points and commands omit all storage arrays. Otherwise,
    a queue or text buffer the project cannot use takes one element instead
    of the configured capacity: without commands nothing can be sent, without
    data points every push is rejected before it is queued, and without a
    text-valued point no string is ever stored. Only text points own text
    buffers (value and device copy; a writable one also previous, queued and
    failed), and queued events borrow one of ``text_event_queue`` text slots
    only when they carry a string.
    """

    points: int
    string_capacity: int     # UI_DATA_STRING_CAPACITY, as configured
    point_text: int          # bytes of each text buffer of a text point or queued text event
    event_queue: int
    command_queue: int
    command_name: int        # longest declared command id + 1
    command_payload: int     # text payload of a queued or pending command
    command_result: int      # text result an adapter acknowledges with
    text_points: int = 0         # points of type string: value and device text
    write_text_points: int = 0   # writable string points: previous, queued and failed text too
    text_event_queue: int = 1    # text slots shared by queued string values
    empty: bool = False          # the generated context contains only the scalar fields


def text_data_points(project: ProjectIR) -> list:
    """Points whose values are text, in contract order: each owns one text slot."""
    return [point for point in project.data_points if point.value_type not in _SCALAR_TYPES]


def writable_text_data_points(project: ProjectIR) -> list:
    return [point for point in text_data_points(project) if point.access in _WRITABLE_ACCESS]


def data_binding_layout(project: ProjectIR) -> DataBindingLayout:
    string_capacity = max(2, int(project.string_capacity or 256))
    commands = [str(c.get("id") or c.get("command") or "") for c in project.commands]
    commands = [name for name in commands if name]
    text_points = text_data_points(project)
    text_payloads = any(
        str(c.get("payload_type") or "none") not in _SCALAR_TYPES | {"none"} for c in project.commands
        if c.get("id") or c.get("command")
    )
    event_queue = max(2, int(project.event_queue_capacity or 32)) if project.data_points else 1
    return DataBindingLayout(
        points=len(project.data_points),
        string_capacity=string_capacity,
        point_text=string_capacity if text_points else 1,
        event_queue=event_queue,
        command_queue=max(2, int(project.command_queue_capacity or 8)) if commands else 1,
        command_name=max(2, max((len(name.encode("utf-8")) + 1 for name in commands), default=0)),
        command_payload=string_capacity if text_payloads else 1,
        # Only a command that may answer with text needs a result text buffer.
        command_result=string_capacity if any(
            str(c.get("result_type") or "text") == "text" for c in project.commands if c.get("id") or c.get("command")
        ) else 1,
        text_points=len(text_points),
        write_text_points=len(writable_text_data_points(project)),
        # A text point keeps one queued text change (newer ones replace it), a writable one may wait
        # for one acknowledgement too, and the event being processed holds its slot.
        text_event_queue=len(text_points) + len(writable_text_data_points(project)) + 1 if text_points else 1,
        empty=not project.data_points and not project.commands,
    )


def data_bindings_bytes(layout: DataBindingLayout) -> int:
    """Size of the generated ``ui_data_bindings_t`` on a 32-bit MCU.

    Fixed parts were measured on a 32-bit build (gcc -m32 with the LVGL 9.5
    headers); entries are rounded to 8 bytes as on Cortex-M, where 64-bit
    fields are 8-byte aligned. When one text point still gave every cached
    point and every queued event 256-byte text buffers, a gallery with ten
    numeric points and one text point measured 25,680 B; it measures 4,500 B.
    """
    if layout.empty:
        # Four 32-bit pointers, ten uint32_t, four uint16_t and four bools.
        return 68

    def entry(fixed: int, text: int) -> int:
        return -(-(fixed + text) // 8) * 8
    name, payload, text = layout.command_name, layout.command_payload, layout.point_text
    points = max(1, layout.points)
    return (76 + 4 * points
            + layout.event_queue * entry(60, 0) + max(1, layout.text_event_queue) * (text + 1)
            + points * entry(124, 0) + layout.text_points * 2 * text + layout.write_text_points * 3 * text
            + layout.command_queue * (entry(24, layout.command_result) + entry(44, name + payload)))


def _digest_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def collect_resources(project: ProjectIR) -> tuple[ResourceRecord, ...]:
    users: dict[tuple[str, str], list[str]] = {}
    meta: dict[tuple[str, str], tuple[str, str]] = {}

    def add(kind: str, key: str, source_path: str, symbol: str, user: str) -> None:
        item_key = (kind, key)
        users.setdefault(item_key, []).append(user)
        meta[item_key] = (source_path, symbol)

    for page in project.pages:
        for w, asset in instance_assets(project, page.widgets):
            add("image", asset, asset, image_symbol(asset), f"{page.name}/{w.object_id}")
        for widget in page.widgets:
            _collect_widget_resources(page.name, widget, add)
    for component in project.components:
        for prop in component.visual_props:
            if prop.kind == "asset":
                add("image", prop.default, prop.default, image_symbol(prop.default), f"component:{component.name}/{prop.widget}")
        for widget in component.widgets:
            _collect_widget_resources(f"component:{component.name}", widget, add)

    records: list[ResourceRecord] = []
    for (kind, key), user_list in sorted(users.items()):
        source_path, symbol = meta[(kind, key)]
        records.append(ResourceRecord(
            kind=kind,
            key=key,
            source_path=source_path,
            symbol=symbol,
            digest=_digest_text(f"{kind}:{key}:{source_path}:{symbol}"),
            users=tuple(sorted(set(user_list))),
        ))
    return tuple(records)


def _collect_widget_resources(owner: str, widget: WidgetIR, add) -> None:
    if widget.kind == WidgetKind.IMAGE and widget.asset:
        name = normalize_asset_name(widget.asset)
        add("image", name, name, image_symbol(name), f"{owner}/{widget.object_id}")


def estimate_context_bytes(project: ProjectIR) -> dict[str, Any]:
    """Rough MCU budget: pointer-sized fields only (architecture-agnostic count)."""
    ptr = 1  # count pointers, not bytes
    pages = {}
    for page in project.pages:
        widget_ptrs = len(page.widgets)
        internal_ptrs = sum(
            1 for w in page.widgets
            for ident in (w.visual_ident, w.button_label_ident, w.arc_label_ident)
            if ident
        )
        component_slots = sum(1 for w in page.widgets if w.kind == WidgetKind.COMPONENT)
        pages[page.name] = {
            "widget_ptrs": widget_ptrs,
            "internal_ptrs": internal_ptrs,
            "component_slots": component_slots,
            "pointer_fields": 1 + widget_ptrs + internal_ptrs + 3,  # root + widgets + internal + router/hooks/userdata
        }
    router = {
        "history_capacity": 16,
        "slots": 1,  # 2 with UI_ROUTER_KEEP_PAGE_DURING_SWITCH
        "page_unions": len(project.pages),
    }
    return {"pages": pages, "router": router, "pointer_unit": ptr}


def build_migration_report(
    project: ProjectIR,
    *,
    from_version: int = 2,
    resources_records: tuple[ResourceRecord, ...] | None = None,
    context_budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    breaking = [
        "Caller must provide ui_project_t storage; ui_router_create/calloc is removed in v3.",
        "Page widgets live under page->widgets.<id>; helpers under page->internal.*.",
        "Components embed under page->components.<id> and use ui_component_*_init.",
        "Page init no longer fires SHOW; the router calls show once the page is built.",
        "A page change deletes the current page before building the next (old hide/deinit hooks run "
        "before the new page's init); define UI_ROUTER_KEEP_PAGE_DURING_SWITCH=1 for the build-first order.",
        "Unsupported widget/event/binding types raise at lower time (no silent fallback).",
    ]
    manual = [
        "Rebind application startup from ui_router_create to ui_project_init.",
        "Move any direct page->widget field access to page->widgets.widget.",
        "Review user/ui_user_hooks.c; file is preserved but signatures stay page-typed.",
    ]
    records = resources_records if resources_records is not None else collect_resources(project)
    budget = context_budget if context_budget is not None else estimate_context_bytes(project)
    return {
        "from_generator_api_version": from_version,
        "to_generator_api_version": project.generator_api_version,
        "project": project.project,
        "breaking_changes": breaking,
        "manual_followups": manual,
        "warnings": list(project.warnings),
        "resources": [record.__dict__ for record in records],
        "context_budget": budget,
    }


def write_migration_report(
    path: Path,
    project: ProjectIR,
    *,
    resources_records: tuple[ResourceRecord, ...] | None = None,
    context_budget: dict[str, Any] | None = None,
) -> Path:
    from codegen.project_files import write_generated
    payload = build_migration_report(
        project,
        resources_records=resources_records,
        context_budget=context_budget,
    )
    return write_generated(Path(path), json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
