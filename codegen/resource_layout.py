"""MCU layout estimates for the generated router, contexts and saved state.

The page union and each snapshot follow their respective emitters. We assume
four-byte pointers, enums and int32_t, byte bools, and no packed structs.
"""
from __future__ import annotations

from codegen.i18n import has_locale_binding
from codegen.runtime_state import (
    _text_set_targets, _tracks_checked, _tracks_value, has_snapshot_text,
    mutable_route_widgets, runtime_text_tracked,
)
from codegen.v3.resources import DataBindingLayout, data_binding_layout, data_bindings_bytes


def _align(size: int) -> int:
    return (size + 3) & ~3


def _align8(size: int) -> int:
    return (size + 7) & ~7


def _bindings(layout: DataBindingLayout) -> int:
    """Layout of ui_data_bindings_t with 8-byte doubles and uint64_t alignment.

    v3.resources.data_bindings_bytes retains the original gcc -m32 estimate
    used by existing exports. Here ui_data_value_t is 16 bytes, yielding
    72-byte events and 152-byte cache entries (checked by target compilation).
    """
    if layout.empty:
        return data_bindings_bytes(layout)
    points = max(1, layout.points)
    size = _align8(56 + 4 * points) + 72 * layout.event_queue
    size += layout.text_event_queue * (layout.point_text + 1)
    size = _align8(_align(size) + 12)  # command head/tail and counters
    ack = _align8(26 + layout.command_result)
    pending = _align8(_align8(20 + layout.command_name) + 16 + _align(layout.command_payload) + 12)
    size += layout.command_queue * (ack + pending) + 152 * points
    return _align8(size + (2 * layout.text_points + 3 * layout.write_text_points) * layout.point_text)


def _handles(scope) -> int:
    return 4 * sum(bool(ident) for w in scope.widgets
                   for ident in (w.visual_ident, w.button_label_ident, w.arc_label_ident))


def _locale_flags(scope, localized) -> int:
    return sum(has_locale_binding(w) for w in scope.widgets) if localized else 0


def _page_sizes(ir, api: int) -> dict[str, int]:
    components = {}
    if api >= 3:
        for comp in ir.components:
            head = 8 if api >= 4 else 4
            fields = max(1, 4 * len(comp.widgets)) + max(1, _handles(comp))
            components[comp.name] = _align(head + fields + 1 + _locale_flags(comp, ir.translations))
    sizes = {}
    for page in ir.pages:
        # Root, widgets and visual/label handles, router, hooks and user data.
        size = 16 + 4 * len(page.widgets)
        if api >= 3:
            # The two empty nested structs each hold a uint8_t placeholder.
            children = sum(components.get(w.component_name, 0) for w in page.widgets)
            size += _align(max(1, _handles(page))) + children if children else _align(max(1, _handles(page)) + 1)
            size += 3
        else:
            size += _handles(page) + 4 + 2  # identity and flags
        sizes[page.name] = _align(size + _locale_flags(page, ir.translations))
    return sizes


def _fixed_snapshots(ir) -> dict[str, int]:
    # v3/v4 store a struct for each page, even pages never visited.
    sizes = {}
    offset = 0
    for page in ir.pages:
        start = offset
        value_fields = sum(_tracks_value(w) for w in page.widgets)
        has_text = has_snapshot_text(page)
        if value_fields or has_text:
            offset = _align(offset)
        offset += 4 * has_text + 1  # optional overflow pointer, then captured
        targets = _text_set_targets(page)
        for w in page.widgets:
            offset += 1 + int(_tracks_checked(w))
            if runtime_text_tracked(w, targets):
                offset += ir.control_text_capacity + 1
                if ir.translations and has_locale_binding(w):
                    offset += 1
        if value_fields or has_text:
            offset = _align(offset) + 4 * value_fields
        sizes[page.name] = offset - start
    return sizes


def _dynamic_snapshots(ir) -> dict[str, int]:
    # v2 allocates snapshots lazily. Model one full navigation cycle using
    # initial UTF-8 text. Edited text and realloc peaks depend on user input.
    sizes = {}
    for page in ir.pages:
        tracked = mutable_route_widgets(page)
        targets = _text_set_targets(page)
        size = 4 + len(tracked) if tracked else 0
        for w in tracked:
            if _tracks_value(w):
                size += 4
            if runtime_text_tracked(w, targets):
                text = w.props.get("text")
                if text is None and w.arc_label_ident:
                    text = w.props.get("value", 0)
                size += len(str(text if text is not None else "").encode("utf-8")) + 1
        sizes[page.name] = size
    return sizes


def _snapshot_overflow(ir) -> dict[str, int]:
    """Heap storage for the full values of oversized v3/v4 design fields."""
    sizes = {}
    for page in ir.pages:
        targets = _text_set_targets(page)
        size = 0
        for w in page.widgets:
            if runtime_text_tracked(w, targets):
                n = len((w.text or "").encode("utf-8")) + 1
                if n > ir.control_text_capacity:
                    size += n
        sizes[page.name] = size
    return sizes


def _control_cache(ir) -> tuple[int, bool]:
    from codegen.generate_v2 import _project_external_controls

    controls = _project_external_controls(ir)
    checked_assets = ir.lvgl_version == "8" and any(b.prop == "asset" for _, _, b in controls)
    size = 0
    for _, _, binding in controls:
        size += 1  # pending / cached bits
        if binding.prop in ("text", "options"):
            size += ir.control_text_capacity
        elif binding.prop in ("checked", "visible", "enabled"):
            size += 1
        else:
            # The emitter places all pointers and 32-bit values before byte fields.
            size += 8 if binding.prop == "asset" and checked_assets else 4
    return _align(size), checked_assets


def resident_layout(ir, *, keep_page: bool) -> dict:
    """Return non-overlapping resident categories and per-page attribution."""
    api = ir.generator_api_version
    pages = _page_sizes(ir, api)
    snapshots = _fixed_snapshots(ir) if api >= 3 else _dynamic_snapshots(ir)
    slots = 2 if keep_page and api >= 3 else 1
    parts = {"page_slots": slots * max(pages.values(), default=0), "snapshots": sum(snapshots.values())}
    router = 4 * 4  # parent, hooks, user data, current page
    router += 4 * bool(ir.palettes) + 12 * len(ir.theme_slots)
    router += 36 * len(ir.overlays) + 4 * bool(ir.overlays)
    if api >= 3:
        router += 4 * (16 + 2)  # history, history_len and data_bindings pointer
        runtime = parts["snapshots"]
        if any(has_snapshot_text(page) or any(_tracks_value(w) for w in page.widgets) for page in ir.pages):
            runtime = _align(runtime)
        router += _align(runtime + 2) - parts["snapshots"]  # active_slot, has_page and padding
        if ir.translations:
            router += 4 * len(ir.pages)
        parts["hooks"] = 4 * sum(1 + len(p.callback_names) for p in ir.pages)
        layout = data_binding_layout(ir)
        parts["bindings"] = _bindings(layout)
        # Hook pointer, padding before data_bindings, timer and initialized flag.
        before = router + parts["snapshots"] + parts["page_slots"] + parts["hooks"]
        # With no cache or queues, the bindings contain no 8-byte members.
        align_bindings = _align if layout.empty else _align8
        router += align_bindings(before + 4) - before + 8
    else:
        from codegen.generate_v2 import history_entry_bytes

        router += 16 * history_entry_bytes(len(ir.pages))
        if parts["snapshots"]:
            router += len(ir.pages) * (8 if ir.translations else 4)
        parts["controls"], checked_assets = _control_cache(ir)
        flags = 3 + 2 * bool(parts["controls"]) + int(checked_assets)
        router += 4 + _align(flags)  # update depth, history length and flags
    parts["router"] = router
    return dict(parts=parts, pages=pages, snapshots=snapshots, slots=slots,
                snapshot_overflow=_snapshot_overflow(ir) if api >= 3 else {})
