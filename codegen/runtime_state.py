"""Emit compact, page-scoped runtime snapshots for generated LVGL routers.

Pages are deliberately destroyed while navigating so an application does not
keep every LVGL object tree resident.  These helpers retain the user-visible
state needed to reconstruct a page when Back returns to it, without coupling
the generated package to the desktop simulator.
"""
from __future__ import annotations

from collections.abc import Callable
from itertools import groupby
from typing import Any

from codegen.cwriter import CWriter
from codegen.i18n import has_locale_binding
from codegen.ir import ProjectIR, WidgetIR


RUNTIME_TEXT_CAPACITY = 256


def runtime_state_type_name(page: Any) -> str:
    return f"ui_page_{page.name}_runtime_state_t"


def _kind(widget: Any) -> str:
    raw = getattr(widget, "type", None)
    if raw is None:
        raw = getattr(getattr(widget, "kind", None), "value", "")
    return str(raw or "")


def _tracks_checked(widget: Any) -> bool:
    return _kind(widget) in {"switch", "checkbox"}


def _tracks_value(widget: Any) -> bool:
    return _kind(widget) in {"slider", "bar", "arc", "spinbox", "dropdown", "roller"}


_INTERACTIVE_ROUTE_KINDS = frozenset({
    "switch", "checkbox", "slider", "arc", "spinbox", "dropdown", "roller", "textarea",
})
_MUTATING_EVENT_ACTIONS = frozenset({"show", "hide", "toggle", "set"})


def _tracks_text(widget: Any) -> bool:
    return (
        _kind(widget) in {"label", "textarea"}
        or bool(getattr(widget, "button_label_ident", None))
        or bool(getattr(widget, "arc_label_ident", None))
    )


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _payload_field(payload: Any, name: str) -> str:
    raw = payload.get(name) if isinstance(payload, dict) else getattr(payload, name, None)
    return str(raw or "")


def _text_set_targets(page: Any) -> set[str]:
    """Widgets whose text a page event rewrites (action "set", property "text")."""
    targets: set[str] = set()
    for widget in getattr(page, "widgets", ()) or ():
        for event in getattr(widget, "events", ()) or ():
            payload = getattr(event, "payload", None)
            if _enum_value(getattr(event, "action", None)) == "set" and _payload_field(payload, "property") == "text":
                target = _payload_field(payload, "target")
                if target:
                    targets.add(target)
    return targets


def runtime_text_tracked(widget: Any, text_targets: set[str]) -> bool:
    """Whether a page snapshot must keep this widget's text.

    Static text is recreated identically by the page's create function, so it
    needs no RAM in the snapshot. Text can change after creation only for a
    textarea (user input), an arc's value label, a text/options binding or
    external control (setters and data routes), or a "set text" event target.
    Firmware that rewrites other labels through ``page->...`` directly must
    restore them itself after navigating back.
    """
    if not _tracks_text(widget):
        return False
    if _kind(widget) == "textarea" or getattr(widget, "arc_label_ident", None):
        return True
    for binding in getattr(widget, "bindings", ()) or ():
        kind = _enum_value(getattr(binding, "kind", None)) or str(getattr(binding, "prop", "") or "")
        if kind in {"text", "options"}:
            return True
    widget_id = str(getattr(widget, "object_id", "") or getattr(widget, "user_id", "") or "")
    return widget_id in text_targets


def has_snapshot_text(page: Any) -> bool:
    targets = _text_set_targets(page)
    return any(runtime_text_tracked(widget, targets) for widget in page.widgets)


def _page_event_targets(page: Any) -> set[str]:
    targets: set[str] = set()
    for widget in getattr(page, "widgets", ()) or ():
        for event in getattr(widget, "events", ()) or ():
            if getattr(event, "action", None) in _MUTATING_EVENT_ACTIONS:
                target = (getattr(event, "payload", None) or {}).get("target")
                if target:
                    targets.add(str(target))
    return targets


def mutable_route_widgets(page: Any) -> list[Any]:
    """Return only widgets whose runtime state can change after page creation."""
    targets = _page_event_targets(page)
    result: list[Any] = []
    for widget in getattr(page, "widgets", ()) or ():
        kind = _kind(widget)
        if (
            kind in _INTERACTIVE_ROUTE_KINDS
            or bool(getattr(widget, "bindings", None))
            or str(getattr(widget, "user_id", "") or "") in targets
        ):
            result.append(widget)
    return result


def has_mutable_route_widgets(project: ProjectIR) -> bool:
    return any(mutable_route_widgets(page) for page in project.pages)


def emit_runtime_state_header(header: CWriter, page: Any, *, localized: bool = False,
                              text_capacity: int = RUNTIME_TEXT_CAPACITY) -> None:
    """Add page-local state storage and capture/restore function declarations."""
    state_type = runtime_state_type_name(page)
    text_targets = _text_set_targets(page)
    header.blank()
    header.line("#ifndef UI_PAGE_RUNTIME_TEXT_CAPACITY")
    header.line(f"#define UI_PAGE_RUNTIME_TEXT_CAPACITY {int(text_capacity)}")
    header.line("#endif")
    header.begin_block("typedef struct")
    if has_snapshot_text(page):
        header.line("#if UI_PAGE_RUNTIME_TEXT_CAPACITY < 1")
        header.line('#error "UI_PAGE_RUNTIME_TEXT_CAPACITY must include space for NUL"')
        header.line("#endif")
        header.comment("Only owned capture uses overflow storage. Never shallow-copy an owning snapshot.")
        header.line("char *text_overflow;")
    header.line("bool captured;")
    for widget in page.widgets:
        ident = widget.c_ident
        header.line(f"bool {ident}_visible;")
        if _tracks_checked(widget):
            header.line(f"bool {ident}_checked;")
        if runtime_text_tracked(widget, text_targets):
            header.line(f"char {ident}_text[UI_PAGE_RUNTIME_TEXT_CAPACITY];")
            header.line(f"bool {ident}_text_truncated;")
            if localized and has_locale_binding(widget):
                header.line(f"bool {ident}_text_override;")
    # Align the numeric fields once per page instead of after every flag.
    for widget in page.widgets:
        if _tracks_value(widget):
            header.line(f"int32_t {widget.c_ident}_value;")
    header.end_block(f" {state_type};")


def emit_runtime_state_declarations(header: CWriter, page: Any, page_type: str) -> None:
    state_type = runtime_state_type_name(page)
    if has_snapshot_text(page):
        header.comment("Inline capture is write-only. On overflow it returns false and clears captured.")
    header.line(f"bool ui_page_{page.name}_capture_runtime_state({page_type} *page, {state_type} *state);")
    if has_snapshot_text(page):
        header.comment("Owned capture: zero-initialize once, reuse on this path only, then release.")
        header.line(f"bool ui_page_{page.name}_capture_owned_runtime_state({page_type} *page, {state_type} *state);")
        header.line(f"void ui_page_{page.name}_release_runtime_state({state_type} *state);")
    header.line(f"void ui_page_{page.name}_restore_runtime_state({page_type} *page, const {state_type} *state);")


def _emit_text_length(source: CWriter) -> None:
    source.begin_block("static size_t ui_snapshot_text_length(const char *value, size_t capacity)")
    source.line("if (!value) return 0u;")
    source.line("size_t length = 0u;")
    source.line("while (length < capacity - 1u && value[length] != '\\0') length++;")
    source.line("while (length > 0u && (((unsigned char)value[length] & 0xC0u) == 0x80u)) length--;")
    source.line("return length;")
    source.end_block()


def _emit_capture_fields(source: CWriter, widget: Any, obj: str) -> None:
    ident, kind = widget.c_ident, _kind(widget)
    values = [("visible", f"!lv_obj_has_flag({obj}, LV_OBJ_FLAG_HIDDEN)")]
    if _tracks_checked(widget):
        values.append(("checked", f"lv_obj_has_state({obj}, LV_STATE_CHECKED)"))
    if kind in {"slider", "bar", "arc", "spinbox"}:
        values.append(("value", f"lv_{kind}_get_value({obj})"))
    elif kind in {"dropdown", "roller"}:
        values.append(("value", f"(int32_t)lv_{kind}_get_selected({obj})"))
    for field, value in values:
        source.line(f"if ({obj}) state->{ident}_{field} = {value};")


def _emit_restore_fields(source: CWriter, widget: Any, obj: str, arc_label: str | None, frame: str | None = None) -> None:
    ident, kind = widget.c_ident, _kind(widget)
    source.line(f"ui_restore_visible({obj}, state->{ident}_visible);")
    if frame:
        source.line(f"ui_restore_visible({frame}, state->{ident}_visible);")
    if _tracks_checked(widget):
        source.line(f"ui_restore_checked({obj}, state->{ident}_checked);")
    if kind in {"slider", "bar"}:
        source.line(f"if ({obj}) lv_{kind}_set_value({obj}, state->{ident}_value, LV_ANIM_OFF);")
    elif kind in {"arc", "spinbox"}:
        source.line(f"if ({obj}) lv_{kind}_set_value({obj}, state->{ident}_value);")
        _ = arc_label
    elif kind == "dropdown":
        source.line(f"if ({obj}) lv_dropdown_set_selected({obj}, (uint32_t)state->{ident}_value);")
    elif kind == "roller":
        source.line(f"if ({obj}) lv_roller_set_selected({obj}, (uint32_t)state->{ident}_value, LV_ANIM_OFF);")


def _visibility_runs(widgets, text_widgets):
    """Batch adjacent visibility-only widgets without moving other state changes."""
    def simple(w):
        return not (w.visual_ident or _tracks_checked(w) or _tracks_value(w) or w.c_ident in text_widgets)

    for eligible, items in groupby(widgets, key=simple):
        group = list(items)
        # A table plus two loops costs more than a few direct calls.
        if eligible and len(group) >= 8:
            yield group


def _emit_visibility_loop(source: CWriter, table: str, *, capture: bool) -> None:
    with source.block(f"for (size_t i = 0; i < sizeof({table}) / sizeof({table}[0]); ++i)"):
        source.line(f"lv_obj_t *obj = *(lv_obj_t *const *)((const unsigned char *)page + {table}[i].object);")
        if capture:
            source.line(f"bool *visible = (bool *)((unsigned char *)state + {table}[i].visible);")
            source.line("if (obj) *visible = !lv_obj_has_flag(obj, LV_OBJ_FLAG_HIDDEN);")
        else:
            source.line(f"const bool *visible = (const bool *)((const unsigned char *)state + {table}[i].visible);")
            source.line("ui_restore_visible(obj, *visible);")


def emit_runtime_state_functions(
    source: CWriter,
    page: Any,
    page_type: str,
    *,
    widget_access: Callable[[Any], str],
    button_label_access: Callable[[Any], str | None],
    arc_label_access: Callable[[Any], str | None] | None = None,
    page_validity: str = "page->initialized",
    localized: bool = False,
    frame_access: Callable[[Any], str | None] | None = None,
) -> None:
    """Emit capture/restore functions using the caller's page field layout."""
    state_type = runtime_state_type_name(page)
    text_targets = _text_set_targets(page)
    text_widgets = {
        widget.c_ident: (
            button_label_access(widget)
            or (arc_label_access(widget) if arc_label_access else None)
            or widget_access(widget),
            f"lv_{'textarea' if _kind(widget) == 'textarea' else 'label'}_get_text",
            f"lv_{'textarea' if _kind(widget) == 'textarea' else 'label'}_set_text",
        ) for widget in page.widgets if runtime_text_tracked(widget, text_targets)
    }
    source.blank()
    tables = {}
    batched = set()
    for index, run in enumerate(_visibility_runs(page.widgets, text_widgets)):
        name = f"ui_visibility_{index}"
        tables[run[0].c_ident] = name
        batched.update(w.c_ident for w in run)
        if not index:
            source.line("typedef struct { size_t object; size_t visible; } ui_visibility_field_t;")
        with source.block(f"static const ui_visibility_field_t {name}[] =", suffix=";"):
            for w in run:
                source.line(f"{{offsetof({page_type}, widgets.{w.c_ident}), offsetof({state_type}, {w.c_ident}_visible)}},")
        source.blank()
    if text_widgets:
        _emit_text_length(source)
        source.blank()
        source.begin_block("static bool ui_measure_overflow(const char *value, size_t *bytes)")
        source.line("size_t n = value ? strlen(value) : 0;")
        source.line("if (n < UI_PAGE_RUNTIME_TEXT_CAPACITY) return true;")
        source.line("if (n >= SIZE_MAX - *bytes) return false;")
        source.line("*bytes += n + 1u;")
        source.line("return true;")
        source.end_block()
        source.blank()
        source.begin_block("static bool ui_capture_text(char *dest, size_t capacity, const char *value, char **overflow)")
        source.line("size_t length = ui_snapshot_text_length(value, capacity);")
        source.line("if (length) memcpy(dest, value, length);")
        source.line("dest[length] = '\\0';")
        source.line("if (!value || !value[length]) return false;")
        source.line("size_t bytes = strlen(value) + 1u;")
        source.line("memcpy(*overflow, value, bytes);")
        source.line("*overflow += bytes;")
        source.line("return true;")
        source.end_block()
        source.blank()
        source.begin_block(f"void ui_page_{page.name}_release_runtime_state({state_type} *state)")
        source.line("if (!state) return;")
        source.line("if (state->text_overflow) lv_free(state->text_overflow);")
        source.line("state->text_overflow = NULL;")
        source.line("state->captured = false;")
        source.end_block()
        source.blank()
    if text_widgets:
        source.begin_block(f"static bool ui_capture_snapshot({page_type} *page, {state_type} *state, bool owned)")
    else:
        source.begin_block(f"bool ui_page_{page.name}_capture_runtime_state({page_type} *page, {state_type} *state)")
        source.line("if (state) state->captured = false;")
    source.line(f"if (!page || !({page_validity}) || !state) return false;")
    if text_widgets:
        source.comment("One allocation for all oversized fields. Failure leaves the previous snapshot intact.")
        source.line("size_t bytes = 0;")
        for obj, getter, _setter in text_widgets.values():
            source.line(f"if ({obj} && !ui_measure_overflow({getter}({obj}), &bytes)) return false;")
        source.line("if (bytes && !owned) return false;")
        source.line("char *overflow = bytes ? lv_malloc(bytes) : NULL;")
        source.line("if (bytes && !overflow) return false;")
        source.line(f"if (owned) ui_page_{page.name}_release_runtime_state(state);")
        source.line("state->text_overflow = overflow;")
    for widget in page.widgets:
        ident = widget.c_ident
        if ident in batched:
            if ident in tables:
                _emit_visibility_loop(source, tables[ident], capture=True)
            continue
        obj = widget_access(widget)
        _emit_capture_fields(source, widget, obj)
        if text := text_widgets.get(ident):
            text_obj, getter, _setter = text
            if localized and has_locale_binding(widget):
                source.line(f"state->{ident}_text_override = page->locale_overrides.{ident};")
            source.line(f"state->{ident}_text_truncated = ui_capture_text("
                        f"state->{ident}_text, sizeof(state->{ident}_text), {text_obj} ? {getter}({text_obj}) : NULL, &overflow);")
    source.line("state->captured = true;")
    source.line("return true;")
    source.end_block()
    if text_widgets:
        source.blank()
        source.begin_block(f"bool ui_page_{page.name}_capture_runtime_state({page_type} *page, {state_type} *state)")
        source.line("if (!state) return false;")
        source.line("memset(state, 0, sizeof(*state));")
        source.line("return ui_capture_snapshot(page, state, false);")
        source.end_block()
        source.blank()
        source.begin_block(f"bool ui_page_{page.name}_capture_owned_runtime_state({page_type} *page, {state_type} *state)")
        source.line("return ui_capture_snapshot(page, state, true);")
        source.end_block()

    source.blank()
    if page.widgets:
        source.begin_block("static void ui_restore_visible(lv_obj_t *obj, bool visible)")
        source.line("if (!obj) return;")
        source.line("if (visible) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);")
        source.line("else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);")
        source.end_block()
    if any(_tracks_checked(w) for w in page.widgets):
        source.begin_block("static void ui_restore_checked(lv_obj_t *obj, bool checked)")
        source.line("if (!obj) return;")
        source.line("if (checked) lv_obj_add_state(obj, LV_STATE_CHECKED);")
        source.line("else lv_obj_remove_state(obj, LV_STATE_CHECKED);")
        source.end_block()
    source.begin_block(f"void ui_page_{page.name}_restore_runtime_state({page_type} *page, const {state_type} *state)")
    source.line(f"if (!page || !({page_validity}) || !state || !state->captured) return;")
    source.line("page->restoring_runtime_state = true;")
    if text_widgets:
        source.line("const char *overflow = state->text_overflow;")
    for widget in page.widgets:
        ident = widget.c_ident
        if ident in batched:
            if ident in tables:
                _emit_visibility_loop(source, tables[ident], capture=False)
            continue
        obj = widget_access(widget)
        _emit_restore_fields(source, widget, obj, arc_label_access(widget) if arc_label_access else None,
                             frame_access(widget) if frame_access else None)
        if text := text_widgets.get(ident):
            text_obj, _getter, setter = text
            if localized and has_locale_binding(widget):
                source.line(f"page->locale_overrides.{ident} = state->{ident}_text_override;")
            source.line(f"if ({text_obj}) {setter}({text_obj}, state->{ident}_text_truncated ? overflow : state->{ident}_text);")
            source.line(f"if (state->{ident}_text_truncated) overflow += strlen(overflow) + 1u;")
    source.line("page->restoring_runtime_state = false;")
    source.end_block()


def _route_kind(widget: WidgetIR, text_targets: set[str]) -> str:
    if _tracks_value(widget):
        return widget.type
    if runtime_text_tracked(widget, text_targets):
        return "textarea" if widget.type == "textarea" else "label"
    if _tracks_checked(widget):
        return "checked"
    if getattr(widget, "visual_ident", None):
        return "framed"  # label_offset holds the frame, which follows the container's visibility
    return "plain"


def _emit_route_offset_type(source: CWriter, project: ProjectIR, page_widgets: dict[str, list]) -> bool:
    """Use target byte offsets, counting even untracked handles before a tracked one."""
    # A v2 page starts with the root pointer, followed by one pointer for each
    # object, frame and auxiliary label. Never size this table from host Python.
    handles = max(
        sum(1 + bool(w.visual_ident) + bool(w.button_label_ident) + bool(w.arc_label_ident)
            for w in page.widgets)
        for page in project.pages if page_widgets[page.name]
    )
    if handles > 65535 // 4:
        source.line("typedef size_t ui_route_offset_t;")
        return False
    source.comment("Offsets use the target ABI. Keep size_t on unknown or larger targets.")
    if handles <= 255 // 4:
        source.line("#if UINTPTR_MAX == UINT32_MAX" + (" || UINTPTR_MAX == UINT64_MAX" if handles <= 255 // 8 else ""))
        source.line("typedef uint8_t ui_route_offset_t;")
        if handles > 255 // 8:
            source.line("#elif UINTPTR_MAX == UINT64_MAX")
            source.line("typedef uint16_t ui_route_offset_t;")
    else:
        source.line("#if UINTPTR_MAX == UINT32_MAX" + (" || UINTPTR_MAX == UINT64_MAX" if handles <= 65535 // 8 else ""))
        source.line("typedef uint16_t ui_route_offset_t;")
    source.line("#else")
    source.line("typedef size_t ui_route_offset_t;")
    source.line("#endif")
    return True


def emit_route_snapshots(source: CWriter, project: ProjectIR) -> None:
    """Emit the v2 router's private state codec and constant page layouts."""
    page_widgets = {page.name: mutable_route_widgets(page) for page in project.pages}
    widgets = [widget for page in project.pages for widget in page_widgets[page.name]]
    if not widgets:
        return
    text_targets = {page.name: _text_set_targets(page) for page in project.pages}
    kinds = {_route_kind(widget, text_targets[name]) for name, items in page_widgets.items() for widget in items}
    value_kinds = sorted({widget.type for widget in widgets if _tracks_value(widget)})
    text_kinds = sorted(kinds & {"label", "textarea"})
    arc_labels = any(widget.type == "arc" and widget.arc_label_ident for widget in widgets)
    button_labels = any(widget.button_label_ident and runtime_text_tracked(widget, text_targets[name])
                        for name, items in page_widgets.items() for widget in items)
    secondary_text = arc_labels or button_labels
    secondary_object = secondary_text or "framed" in kinds
    has_label_text = "label" in text_kinds or arc_labels
    has_text_stream = bool(text_kinds) or arc_labels
    check_offsets = _emit_route_offset_type(source, project, page_widgets)
    source.begin_block("enum")
    for kind in sorted(kinds):
        source.line(f"UI_ROUTE_{kind.upper()},")
    source.end_block(";")
    source.begin_block("typedef struct")
    source.line("ui_route_offset_t object_offset;")
    if secondary_object:
        source.line("ui_route_offset_t label_offset;")
    source.line("uint8_t kind;")
    source.end_block(" ui_route_widget_t;")
    source.begin_block("typedef struct")
    source.line("const ui_route_widget_t *widgets;")
    source.line("size_t count;")
    source.line("size_t value_count;")
    source.line("size_t restoring_offset;")
    source.end_block(" ui_route_layout_t;")
    source.begin_block("typedef struct")
    source.line("size_t capacity;")
    source.comment("Aligned values, then one byte of visibility/checked flags per widget, then NUL-terminated text.")
    source.line("int32_t values[];")
    source.end_block(" ui_route_snapshot_t;")
    source.line("enum { UI_ROUTE_VISIBLE = 1u, UI_ROUTE_IS_CHECKED = 2u };")
    for page in project.pages:
        tracked = page_widgets[page.name]
        if not tracked:
            continue
        page_type = f"ui_page_{page.name}_t"
        source.blank()
        if check_offsets:
            # C99 check on the actual target, including any nonstandard padding.
            source.line(f"typedef char ui_route_offsets_fit_{page.name}[(offsetof({page_type}, router) - 1u <= (ui_route_offset_t)-1) ? 1 : -1];")
        source.begin_block(f"static const ui_route_widget_t ui_route_widgets_{page.name}[] =")
        for widget in tracked:
            fields = [f"offsetof({page_type}, {widget.c_ident})"]
            if secondary_object:
                label = widget.button_label_ident or widget.arc_label_ident or widget.visual_ident
                fields.append(f"offsetof({page_type}, {label})" if label else "0u")
            fields.append(f"UI_ROUTE_{_route_kind(widget, text_targets[page.name]).upper()}")
            source.line("{" + ", ".join(fields) + "},")
        source.end_block(";")
    source.blank()
    source.begin_block(f"static const ui_route_layout_t ui_route_layouts[{len(project.pages)}] =")
    for page in project.pages:
        tracked = page_widgets[page.name]
        if tracked:
            count = sum(_tracks_value(widget) for widget in tracked)
            source.line(f"[UI_PAGE_ID_{page.name.upper()}] = {{ui_route_widgets_{page.name}, {len(tracked)}u, {count}u, "
                        f"offsetof(ui_page_{page.name}_t, restoring_runtime_state)}},")
    source.end_block(";")
    source.blank()
    source.begin_block("static lv_obj_t *ui_route_object(const void *page, size_t offset)")
    source.line("return *(lv_obj_t *const *)((const unsigned char *)page + offset);")
    source.end_block()
    if has_text_stream:
        source.blank()
        mixed_text = "textarea" in text_kinds and has_label_text
        params = ("const void *page, " if secondary_text else "")
        args = "page, " if secondary_text else ""
        if secondary_text or mixed_text:
            params += "const ui_route_widget_t *widget, "
            args += "widget, "
        source.begin_block(f"static const char *ui_route_text({params}lv_obj_t *obj)")
        if secondary_text:
            source.line("if (widget->label_offset) obj = ui_route_object(page, widget->label_offset);")
        source.line("if (!obj) return NULL;")
        if mixed_text:
            source.line("if (widget->kind == UI_ROUTE_TEXTAREA) return lv_textarea_get_text(obj);")
            source.line("return lv_label_get_text(obj);")
        elif "textarea" in text_kinds:
            source.line("return lv_textarea_get_text(obj);")
        else:
            source.line("return lv_label_get_text(obj);")
        source.end_block()

    source.blank()
    source.begin_block("static bool ui_route_capture(const void *page, const ui_route_layout_t *layout, ui_route_snapshot_t **saved)")
    source.line("if (!layout->count) return true;")
    source.line("size_t bytes = sizeof(ui_route_snapshot_t) + layout->value_count * sizeof(int32_t) + layout->count;")
    if has_text_stream:
        source.comment("Size first so a failed allocation leaves the active page and snapshot untouched.")
        source.begin_block("for (size_t i = 0; i < layout->count; ++i)")
        source.line("const ui_route_widget_t *widget = &layout->widgets[i];")
        text_conds = [f"widget->kind == UI_ROUTE_{kind.upper()}" for kind in text_kinds]
        if arc_labels:
            text_conds.append("(widget->kind == UI_ROUTE_ARC && widget->label_offset != 0u)")
        source.line(f"if (!({' || '.join(text_conds)})) continue;")
        source.line(f"const char *value = ui_route_text({args}ui_route_object(page, widget->object_offset));")
        source.line("size_t length = value ? strlen(value) : 0u;")
        source.line("if (length >= SIZE_MAX - bytes) return false;")
        source.line("bytes += length + 1u;")
        source.end_block()
    source.line("ui_route_snapshot_t *state = *saved;")
    source.begin_block("if (!state || state->capacity < bytes)")
    source.line("ui_route_snapshot_t *next = lv_malloc(bytes);")
    source.line("if (!next) return false;")
    source.line("lv_free(state);")
    source.line("*saved = state = next;")
    source.line("state->capacity = bytes;")
    source.end_block()
    if value_kinds:
        source.line("int32_t *value_slot = state->values;")
    source.line("unsigned char *flags = (unsigned char *)state + offsetof(ui_route_snapshot_t, values) + layout->value_count * sizeof(int32_t);")
    if has_text_stream:
        source.line("char *text = (char *)(flags + layout->count);")
    source.begin_block("for (size_t i = 0; i < layout->count; ++i)")
    source.line("const ui_route_widget_t *widget = &layout->widgets[i];")
    source.line("lv_obj_t *obj = ui_route_object(page, widget->object_offset);")
    source.line("unsigned char bits = obj && !lv_obj_has_flag(obj, LV_OBJ_FLAG_HIDDEN) ? UI_ROUTE_VISIBLE : 0u;")
    if kinds != {"plain"}:
        source.begin_block("switch (widget->kind)")
        if "checked" in kinds:
            source.line("case UI_ROUTE_CHECKED:")
            source.line("    if (obj && lv_obj_has_state(obj, LV_STATE_CHECKED)) bits |= UI_ROUTE_IS_CHECKED;")
            source.line("    break;")
        for kind in value_kinds:
            prop = "selected" if kind in {"dropdown", "roller"} else "value"
            if kind == "arc" and arc_labels:
                source.begin_block("case UI_ROUTE_ARC:")
                source.line("*value_slot++ = obj ? (int32_t)lv_arc_get_value(obj) : 0;")
                source.begin_block("if (widget->label_offset)")
                source.line(f"const char *value = ui_route_text({args}obj);")
                source.line("size_t length = value ? strlen(value) : 0u;")
                source.line("if (length) memcpy(text, value, length);")
                source.line("text[length] = '\\0';")
                source.line("text += length + 1u;")
                source.end_block()
                source.line("break;")
                source.end_block()
            else:
                source.line(f"case UI_ROUTE_{kind.upper()}:")
                source.line(f"    *value_slot++ = obj ? (int32_t)lv_{kind}_get_{prop}(obj) : 0;")
                source.line("    break;")
        for kind in text_kinds[:-1]:
            source.line(f"case UI_ROUTE_{kind.upper()}:")
        if text_kinds:
            source.begin_block(f"case UI_ROUTE_{text_kinds[-1].upper()}:")
            source.line(f"const char *value = ui_route_text({args}obj);")
            source.line("size_t length = value ? strlen(value) : 0u;")
            source.line("if (length) memcpy(text, value, length);")
            source.line("text[length] = '\\0';")
            source.line("text += length + 1u;")
            source.line("break;")
            source.end_block()
        if "framed" in kinds:
            source.line("case UI_ROUTE_FRAMED: break;")
        if "plain" in kinds:
            source.line("case UI_ROUTE_PLAIN: break;")
        source.end_block()
    source.line("flags[i] = bits;")
    source.end_block()
    source.line("return true;")
    source.end_block()

    source.blank()
    source.begin_block("static void ui_route_restore(void *page, const ui_route_layout_t *layout, const ui_route_snapshot_t *state)")
    source.line("if (!state) return;")
    source.line("bool *restoring = (bool *)((unsigned char *)page + layout->restoring_offset);")
    source.line("*restoring = true;")
    if value_kinds:
        source.line("const int32_t *value_slot = state->values;")
    source.line("const unsigned char *flags = (const unsigned char *)state + offsetof(ui_route_snapshot_t, values) + layout->value_count * sizeof(int32_t);")
    if has_text_stream:
        source.line("const char *text = (const char *)(flags + layout->count);")
    source.begin_block("for (size_t i = 0; i < layout->count; ++i)")
    source.line("const ui_route_widget_t *widget = &layout->widgets[i];")
    source.line("lv_obj_t *obj = ui_route_object(page, widget->object_offset);")
    source.line("if (obj) { if (flags[i] & UI_ROUTE_VISIBLE) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN); }")
    if kinds != {"plain"}:
        source.begin_block("switch (widget->kind)")
        if "checked" in kinds:
            source.line("case UI_ROUTE_CHECKED:")
            source.line("    if (obj) { if (flags[i] & UI_ROUTE_IS_CHECKED) lv_obj_add_state(obj, LV_STATE_CHECKED); else lv_obj_remove_state(obj, LV_STATE_CHECKED); }")
            source.line("    break;")
        for kind in value_kinds:
            source.line(f"case UI_ROUTE_{kind.upper()}:")
            prop = "selected" if kind in {"dropdown", "roller"} else "value"
            value = "(uint32_t)*value_slot" if prop == "selected" else "*value_slot"
            anim = ", LV_ANIM_OFF" if kind in {"slider", "bar", "roller"} else ""
            source.line(f"    if (obj) lv_{kind}_set_{prop}(obj, {value}{anim});")
            if kind == "arc" and arc_labels:
                source.begin_block("    if (widget->label_offset)")
                source.line("lv_obj_t *label = ui_route_object(page, widget->label_offset);")
                source.begin_block("if (label)")
                source.line("#if !LV_USE_TRANSLATION && !LV_USE_ARABIC_PERSIAN_CHARS")
                source.line("const char *current = lv_label_get_text(label);")
                source.line("if (!current || strcmp(current, text) != 0 || lv_label_get_long_mode(label) == LV_LABEL_LONG_DOT)")
                source.line("#endif")
                source.line("    lv_label_set_text(label, text);")
                source.end_block()
                source.line("text += strlen(text) + 1u;")
                source.end_block()
            source.line("    value_slot++;")
            source.line("    break;")
        if "label" in text_kinds:
            source.begin_block("case UI_ROUTE_LABEL:")
            if button_labels:
                source.line("if (widget->label_offset) obj = ui_route_object(page, widget->label_offset);")
            source.begin_block("if (obj)")
            source.line("#if !LV_USE_TRANSLATION && !LV_USE_ARABIC_PERSIAN_CHARS")
            source.line("const char *current = lv_label_get_text(obj);")
            source.line("if (!current || strcmp(current, text) != 0 || lv_label_get_long_mode(obj) == LV_LABEL_LONG_DOT)")
            source.line("#endif")
            source.line("    lv_label_set_text(obj, text);")
            source.end_block()
            source.line("text += strlen(text) + 1u;")
            source.line("break;")
            source.end_block()
        if "textarea" in text_kinds:
            source.line("case UI_ROUTE_TEXTAREA:")
            source.line("    if (obj) lv_textarea_set_text(obj, text);")
            source.line("    text += strlen(text) + 1u;")
            source.line("    break;")
        if "framed" in kinds:
            source.begin_block("case UI_ROUTE_FRAMED:")
            source.line("obj = ui_route_object(page, widget->label_offset);")
            source.line("if (obj) { if (flags[i] & UI_ROUTE_VISIBLE) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN); }")
            source.line("break;")
            source.end_block()
        if "plain" in kinds:
            source.line("case UI_ROUTE_PLAIN: break;")
        source.end_block()
    source.end_block()
    source.line("*restoring = false;")
    source.end_block()
    source.blank()
