#!/usr/bin/env python3
"""Emit PreviewProgram opcode streams from typed ProjectIR (shared with WASM host)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from codegen.framed import sides_before_pad_all
from codegen.pipeline import TEXT_ALIGN_CODES
from domain.lvgl_targets import unsupported_widget_setting
from domain.project import resolve_named_font
from domain.widget_content import ChartSeries, TableCells, TabPages, Polyline, Spinbox, RichText, led_is_on
from codegen.v3.capability import DEFAULT_REGISTRY, WidgetCapabilityRegistry
from codegen.v3.enums import LayoutKind, PreviewOpcode, StylePart, StyleState, WidgetKind
from codegen.v3.ir import PageIR, ProjectIR, WidgetIR
from codegen.v3.types import (
    AutoSize,
    Color,
    ContentSize,
    EventActionBack,
    EventActionCallback,
    EventActionCommand,
    EventActionNavigate,
    EventActionSet,
    EventActionShowHide,
    EventActionToggle,
    FlexLayout,
    GridLayout,
    PercentSize,
    PixelSize,
    SizeExpr,
)

PREVIEW_PROGRAM_VERSION = 2

# 协议编号一经发布不可重排；字符串保留给日志，人机边界使用稳定数字编号。
PREVIEW_OPCODE_CODES = {
    "reset": 0, "begin_page": 1, "end_page": 2, "create": 3, "attach": 4,
    "set_geometry": 5, "set_text": 6, "set_value": 7, "set_options": 8,
    "set_state": 9, "apply_style": 10, "configure_flex": 11,
    "configure_grid": 12, "set_grid_cell": 13, "register_event": 14,
    "load_image": 15, "load_font": 16, "show": 17, "hide": 18,
    "delete": 19, "commit": 20, "set_placeholder": 21,
    "set_keyboard_target": 22, "set_scrollable": 23,
    "set_chart_series": 24, "set_tabs": 25, "set_table": 26,
    "set_spinbox": 27, "set_line": 28, "set_spans": 29, "set_scroll_policy": 30, "presentation": 31,
    "set_default_font": 32,
}
PREVIEW_WIDGET_CODES = {kind.value: index for index, kind in enumerate(WidgetKind)}
_PART_CODES = {part.value: index for index, part in enumerate(StylePart)}
_STATE_CODES = {state.value: index for index, state in enumerate(StyleState)}
PREVIEW_STYLE_CODES = {
    name: index for index, name in enumerate((
        "bg_color", "text_color", "border_color", "border_width", "radius", "opa",
        "pad_all", "pad_top", "pad_bottom", "pad_left", "pad_right", "text_align",
        "text_letter_space", "text_line_space", "shadow_width", "shadow_opa",
        "outline_width", "outline_opa", "transform_rotation", "transform_scale_x",
        "transform_scale_y", "font_size", "font_family", "indicator_color", "knob_color",
        "transform_scale", "outline_color", "shadow_color", "bg_grad_color", "bg_grad_dir", "line_color", "line_width",
    ))
}


def _set_wire_codes(op: dict[str, Any]) -> None:
    kind = op["op"]
    op["code"] = PREVIEW_OPCODE_CODES[kind]
    if kind == "create":
        op["kind_code"] = PREVIEW_WIDGET_CODES[op["kind"]]
    elif kind == "apply_style":
        op["style_code"] = PREVIEW_STYLE_CODES[op["name"]]
        op["part_code"] = _PART_CODES[op["part"]]
        op["state_code"] = _STATE_CODES[op["state"]]
        if op["name"] == "text_align":
            # lv_text_align_t from the table the device emitters use.
            op["value_code"] = TEXT_ALIGN_CODES[str(op["value"]).lower()]


@dataclass
class PreviewProgram:
    version: int
    generation: int
    screen: dict[str, int]
    initial_page: str
    pages: list[str]
    ops: list[dict[str, Any]] = field(default_factory=list)
    unsupported: list[dict[str, str]] = field(default_factory=list)
    handles: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "generation": self.generation,
            "screen": self.screen,
            "initial_page": self.initial_page,
            "pages": self.pages,
            "ops": self.ops,
            "unsupported": self.unsupported,
            "handles": self.handles,
        }

    def to_json(self) -> str:
        from codegen.pipeline import format_line_array_json
        return format_line_array_json(self.to_dict(), "ops")


def _size_payload(size: SizeExpr) -> dict[str, Any]:
    if isinstance(size, PixelSize):
        return {"kind": "px", "value": size.value}
    if isinstance(size, PercentSize):
        return {"kind": "pct", "value": size.value}
    if isinstance(size, ContentSize):
        return {"kind": "content"}
    if isinstance(size, AutoSize):
        return {"kind": "auto"}
    raise TypeError(f"unsupported size: {size!r}")


def _framed_overridden_sides(widget: WidgetIR) -> frozenset[int]:
    """Style props a container's content object must not get (codegen.framed.split_frame_props).

    The preview draws every container on a frame with a content object; ``pad_all``
    reaches only the frame, so per-side padding that a later ``pad_all`` of the same
    group replaces is left out, as the device's split leaves it off the content.
    """
    if widget.kind != WidgetKind.CONTAINER:
        return frozenset()
    groups: dict[str, list[int]] = {}
    for index, prop in enumerate(widget.style_props):
        if prop.part == StylePart.MAIN:
            groups.setdefault(prop.state.value, []).append(index)
    return frozenset(indexes[i] for indexes in groups.values()
                     for i in sides_before_pad_all([widget.style_props[n].name for n in indexes]))


def _style_value(value: Any) -> Any:
    if isinstance(value, Color):
        return {"kind": "color", "rgb": value.rgb}
    return value


def _event_payload(event) -> dict[str, Any]:
    payload = event.payload
    if isinstance(payload, EventActionNavigate):
        return {"action": "navigate", "page": payload.page,
                **({"transition": payload.transition, "duration_ms": payload.duration_ms} if payload.transition else {})}
    if isinstance(payload, EventActionBack):
        return {"action": "back"}
    if isinstance(payload, EventActionSet):
        return {
            "action": "set",
            "target": payload.target,
            "property": payload.property,
            "value": payload.value,
        }
    if isinstance(payload, EventActionToggle):
        return {"action": "toggle", "target": payload.target}
    if isinstance(payload, EventActionShowHide):
        return {"action": "show" if payload.show else "hide", "target": payload.target}
    if isinstance(payload, EventActionCallback):
        return {"action": "callback", "name": payload.name}
    if isinstance(payload, EventActionCommand):
        return {"action": "command", "command": payload.command, "payload": payload.payload}
    raise ValueError(f"unsupported event payload at {event.dsl_path}")


class PreviewProgramEmitter:
    def __init__(
        self,
        project: ProjectIR,
        *,
        generation: int = 1,
        page_name: str | None = None,
        registry: WidgetCapabilityRegistry | None = None,
        fonts: list[dict[str, Any]] | None = None,
    ) -> None:
        self.project = project
        self._image_formats = dict(project.image_formats)
        self.generation = int(generation)
        self.page_name = page_name
        self.registry = registry or DEFAULT_REGISTRY
        self.fonts = list(fonts or [])
        self._next_handle = 1
        self._handles: dict[str, int] = {}  # object_id -> handle (scoped per page rebuild)
        self._components = {component.name: component for component in project.components}
        # Keyboard targets are bound once the page exists, as the device code does:
        # a keyboard may come before its textarea in the widget list.
        self._keyboard_targets: list[tuple[int, str, str, str]] = []
        self.ops: list[dict[str, Any]] = []
        self.unsupported: list[dict[str, str]] = []

    def _alloc(self, object_id: str) -> int:
        handle = self._next_handle
        self._next_handle += 1
        self._handles[object_id] = handle
        return handle

    def _require_opcode(self, kind: WidgetKind, opcode: PreviewOpcode, dsl_path: str) -> None:
        cap = self.registry.get(kind)
        if opcode not in cap.preview_opcodes and kind != WidgetKind.COMPONENT:
            raise ValueError(
                f"capability for '{kind.value}' missing PreviewOpcode.{opcode.name} at {dsl_path}"
            )

    def _emit_named_font(self, widget: WidgetIR, handle: int) -> None:
        """Select a project font (font_id) on the base style, at the size the device code uses.

        The kernel keeps one font per object, so font_id in a state rule is
        not previewed; diagnostics say so.
        """
        base = {prop.name: prop.value for prop in widget.style_props
                if prop.part == StylePart.MAIN and prop.state == StyleState.DEFAULT
                and prop.name in {"font_id", "font_size"}}
        resolved = resolve_named_font(base, default_size=self.project.default_font_size,
                                      registered=frozenset(self.project.named_font_ids))
        if resolved is None:
            return
        font_id, size = resolved
        common = {"op": PreviewOpcode.APPLY_STYLE.value, "handle": handle,
                  "part": StylePart.MAIN.value, "state": StyleState.DEFAULT.value}
        if "font_size" not in base:
            self.ops.append({**common, "name": "font_size", "value": size,
                             "dsl_path": f"{widget.dsl_path}/style/font_size"})
        self.ops.append({**common, "name": "font_family", "value": f"font:{font_id}",
                         "dsl_path": f"{widget.dsl_path}/style/font_id"})

    def _emit_fonts(self) -> None:
        for item in self.fonts:
            size = int(item.get("size") or 14)
            asset = str(item.get("asset") or "").strip()
            if not asset:
                continue
            family = str(item.get("family") or "cjk")
            op: dict[str, Any] = {
                "op": PreviewOpcode.LOAD_FONT.value,
                "size": size,
                "asset": asset,
                "family": family,
            }
            digest = str(item.get("digest") or item.get("sha256") or "").strip()
            if digest:
                op["digest"] = digest
            if item.get("bpp") is not None:
                op["bpp"] = int(item["bpp"])
            self.ops.append(op)

    def emit(self) -> PreviewProgram:
        self.ops.append({
            "op": PreviewOpcode.RESET.value,
            "generation": self.generation,
            "screen_w": self.project.screen_width,
            "screen_h": self.project.screen_height,
        })
        self._emit_fonts()
        # The device sets the project font on the page root and every widget without
        # a font of its own inherits it (theme-font widgets follow their parent).
        self.ops.append({"op": "set_default_font", "size": self.project.default_font_size, "family": "cjk"})
        page_by_name = {page.name: page for page in self.project.pages}
        initial = page_by_name.get(self.page_name or self.project.initial_page) or self.project.pages[0]
        self._emit_page(initial)
        if self.project.overlays or self.project.palettes or initial.timelines:
            self.ops.append({"op": "presentation", "overlays": list(self.project.overlays),
                             "palettes": self.project.palettes, "default_theme": next(iter(self.project.palettes), None),
                             "slots": list(self.project.theme_slots), "timelines": list(initial.timelines)})
        self.ops.append({"op": PreviewOpcode.COMMIT.value})
        slots = {pair: i for i, pair in enumerate(self.project.theme_slots)}
        palette = next(iter(self.project.palettes.values()), {})
        for op in self.ops:
            if op["op"] == "apply_style" and isinstance(op["value"], str) and op["value"].startswith("$"):
                token = op["value"][1:]
                if token not in palette:
                    raise ValueError(f"unknown design token: ${token}")
                op.update(token_slot=slots[op["name"], token], value={"kind": "color", "rgb": int(palette[token][1:], 16)})
            _set_wire_codes(op)
        return PreviewProgram(
            version=PREVIEW_PROGRAM_VERSION,
            generation=self.generation,
            screen={"width": self.project.screen_width, "height": self.project.screen_height},
            initial_page=initial.name,
            pages=[page.name for page in self.project.pages],
            ops=list(self.ops),
            unsupported=list(self.unsupported),
            handles={key: int(value) for key, value in self._handles.items()},
        )

    def _emit_page_backdrop(self, page: PageIR) -> None:
        if page.bg_color is None:
            return
        handle = self._next_handle
        self._next_handle += 1
        dsl_path = f"{page.dsl_path}/style/bg_color"
        self.ops.append({
            "op": PreviewOpcode.CREATE.value,
            "handle": handle,
            "kind": WidgetKind.CUSTOM_CONTAINER.value,
            "object_id": "",
            "dsl_path": dsl_path,
        })
        self.ops.append({
            "op": PreviewOpcode.ATTACH.value,
            "handle": handle,
            "parent": 0,
            "dsl_path": dsl_path,
        })
        self.ops.append({
            "op": PreviewOpcode.SET_GEOMETRY.value,
            "handle": handle,
            "x": {"kind": "px", "value": 0},
            "y": {"kind": "px", "value": 0},
            "w": {"kind": "px", "value": self.project.screen_width},
            "h": {"kind": "px", "value": self.project.screen_height},
            "dsl_path": dsl_path,
        })
        self.ops.append({
            "op": "set_scrollable",
            "handle": handle,
            "scrollable": False,
            "dsl_path": dsl_path,
        })
        for name, value in (
            ("bg_color", _style_value(page.bg_color)),
            ("border_width", 0),
            ("radius", 0),
            ("pad_all", 0),
        ):
            self.ops.append({
                "op": PreviewOpcode.APPLY_STYLE.value,
                "handle": handle,
                "name": name,
                "value": value,
                "part": "main",
                "state": "default",
                "dsl_path": dsl_path,
            })

    def _emit_page(self, page: PageIR) -> None:
        self._handles.clear()
        self._keyboard_targets.clear()
        self.ops.append({
            "op": "begin_page",
            "page": page.name,
            "generation": self.generation,
        })
        self._emit_page_backdrop(page)
        for widget in page.widgets:
            self._emit_widget(widget, scope="", root_parent=0, component_values={})
        for handle, scope, target, dsl_path in self._keyboard_targets:
            target_key = f"{scope}{target}"
            if target_key not in self._handles:
                raise ValueError(f"keyboard target '{target}' not found for {dsl_path}")
            self.ops.append({
                "op": "set_keyboard_target",
                "handle": handle,
                "target": self._handles[target_key],
                "dsl_path": dsl_path,
            })
        self.ops.append({"op": "end_page", "page": page.name})

    def _emit_widget(
        self,
        widget: WidgetIR,
        *,
        scope: str,
        root_parent: int,
        component_values: dict[str, str],
    ) -> None:
        kind = widget.kind
        # LVGL 8 keeps its native meter opcode. Do not silently draw a 9.x scale
        # or stretch an image the selected device cannot reproduce.
        unsupported = unsupported_widget_setting(self.project.lvgl_version, {
            "type": kind.value, "image_align": widget.image_align,
        })
        if unsupported:
            field, reason = unsupported
            raise ValueError(f"{widget.dsl_path}/{field}: {reason}")
        scoped_id = f"{scope}{widget.object_id}"
        if kind == WidgetKind.COMPONENT:
            self._require_opcode(WidgetKind.CONTAINER, PreviewOpcode.CREATE, widget.dsl_path)
            handle = self._alloc(scoped_id)
            self.ops.append({
                "op": PreviewOpcode.CREATE.value,
                "handle": handle,
                # One object, like the device's component root: children sit inside its padding.
                "kind": WidgetKind.COMPONENT.value,
                "object_id": scoped_id,
                "component": widget.component_name,
                **({"plain_root": True} if self._components[widget.component_name].plain_root else {}),
                "dsl_path": widget.dsl_path,
            })
        else:
            self._require_opcode(kind, PreviewOpcode.CREATE, widget.dsl_path)
            handle = self._alloc(scoped_id)
            self.ops.append({
                "op": PreviewOpcode.CREATE.value,
                "handle": handle,
                "kind": kind.value,
                "object_id": scoped_id,
                "dsl_path": widget.dsl_path,
            })

        # The exported page group only registers objects from the page scope.
        self.ops[-1]["focusable"] = not scope and widget.focusable
        if widget.focus_order is not None:
            self.ops[-1]["focus_order"] = widget.focus_order
        if widget.entry:
            self.ops[-1].update(entry=widget.entry, duration_ms=widget.entry_ms)
        parent_handle = root_parent
        if widget.parent_id:
            parent_key = f"{scope}{widget.parent_id}"
            if parent_key not in self._handles:
                raise ValueError(f"parent '{widget.parent_id}' not created before {widget.dsl_path}")
            parent_handle = self._handles[parent_key]
        self.ops.append({
            "op": PreviewOpcode.ATTACH.value,
            "handle": handle,
            "parent": parent_handle,
            "dsl_path": widget.dsl_path,
        })
        self.ops.append({
            "op": PreviewOpcode.SET_GEOMETRY.value,
            "handle": handle,
            "x": _size_payload(widget.x),
            "y": _size_payload(widget.y),
            "w": _size_payload(widget.width),
            "h": _size_payload(widget.height),
            "dsl_path": widget.dsl_path,
        })

        text = widget.text
        if kind == WidgetKind.LABEL and text and text.startswith("{{") and text.endswith("}}"):
            text = component_values.get(text[2:-2], text)
        content = widget.content
        if isinstance(content, Spinbox):
            self.ops.append({"op": "set_spinbox", "handle": handle, "digits": content.digits, "step": content.step,
                             "separator": content.separator, "min": content.minimum, "max": content.maximum})
        elif isinstance(content, Polyline):
            self.ops.append({"op": "set_line", "handle": handle, "points": [list(p) for p in content.points]})
        elif isinstance(content, RichText):
            self.ops.append({"op": "set_spans", "handle": handle, "spans": [list(s) for s in content.spans]})
        elif isinstance(content, ChartSeries):
            self.ops.append({"op": PreviewOpcode.SET_CHART_SERIES.value, "handle": handle, "samples": list(content.samples),
                             **({"color_slot": self.project.theme_slots.index(("bg_color", content.color[1:]))}
                                if isinstance(content.color, str) else {"color": content.color}),
                             "min": content.minimum, "max": content.maximum,
                             "dsl_path": widget.dsl_path})
        elif isinstance(content, TabPages):
            self.ops.append({"op": PreviewOpcode.SET_TABS.value, "handle": handle, "titles": list(content.titles),
                             "dsl_path": widget.dsl_path})
        elif isinstance(content, TableCells):
            self.ops.append({"op": PreviewOpcode.SET_TABLE.value, "handle": handle, "rows": [list(row) for row in content.rows],
                             "columns": content.columns, "column_width": content.column_width,
                             "dsl_path": widget.dsl_path})
        elif kind == WidgetKind.ARC and text is None:
            # The device's arc label shows the value when the arc has no text.
            value = widget.value if widget.value is not None else (widget.min_value or 0)
            self.ops.append({"op": PreviewOpcode.SET_TEXT.value, "handle": handle, "text": str(int(value)),
                             "role": "arc_value", "dsl_path": widget.dsl_path})
        elif text is not None and kind not in {WidgetKind.TABLE, WidgetKind.CHART}:
            if kind in {WidgetKind.DROPDOWN, WidgetKind.ROLLER}:
                self.ops.append({
                    "op": PreviewOpcode.SET_OPTIONS.value,
                    "handle": handle,
                    "text": text,
                    "dsl_path": widget.dsl_path,
                })
            elif kind != WidgetKind.BUTTON:
                self.ops.append({
                    "op": PreviewOpcode.SET_TEXT.value,
                    "handle": handle,
                    "text": text,
                    "dsl_path": widget.dsl_path,
                })
            else:
                self.ops.append({
                    "op": PreviewOpcode.SET_TEXT.value,
                    "handle": handle,
                    "text": text,
                    "role": "button_label",
                    "dsl_path": widget.dsl_path,
                })

        checked = widget.checked
        if kind == WidgetKind.LED:
            checked = led_is_on(checked, widget.value)
        elif kind in {WidgetKind.SWITCH, WidgetKind.CHECKBOX}:
            # Run mode may also supply the numeric mirror of the checked state.
            if checked is None and widget.value is not None:
                checked = bool(widget.value)
        elif widget.value is not None or isinstance(content, Spinbox):
            self.ops.append({
                "op": PreviewOpcode.SET_VALUE.value,
                "handle": handle,
                "value": content.value if isinstance(content, Spinbox) else widget.value,
                **({"value_ms": widget.value_ms} if widget.value_ms else {}),
                "min": widget.min_value,
                "max": widget.max_value,
                "dsl_path": widget.dsl_path,
            })
        if checked is not None:
            self.ops.append({
                "op": PreviewOpcode.SET_STATE.value,
                "handle": handle,
                "checked": checked,
                "dsl_path": widget.dsl_path,
            })

        if widget.placeholder is not None:
            self.ops.append({
                "op": "set_placeholder",
                "handle": handle,
                "text": widget.placeholder,
                "dsl_path": widget.dsl_path,
            })
        if widget.target:
            self._keyboard_targets.append((handle, scope, widget.target, widget.dsl_path))
        if widget.kind in {WidgetKind.CONTAINER, WidgetKind.CUSTOM_CONTAINER}:
            self.ops.append({
                "op": "set_scrollable",
                "handle": handle,
                "scrollable": widget.scrollable,
                "dsl_path": widget.dsl_path,
            })
        if widget.scroll_policy:
            self.ops.append({"op": "set_scroll_policy", "handle": handle, **dict(widget.scroll_policy)})

        # Fonts are inherited from set_default_font unless the widget sets its own.
        overridden = _framed_overridden_sides(widget)
        for index, prop in enumerate(widget.style_props):
            if prop.name == "font_id" or index in overridden:
                continue
            self.ops.append({
                "op": PreviewOpcode.APPLY_STYLE.value,
                "handle": handle,
                "name": prop.name,
                "value": _style_value(prop.value),
                "part": prop.part.value,
                "state": prop.state.value,
                "dsl_path": prop.dsl_path,
            })
        self._emit_named_font(widget, handle)

        if widget.layout_kind == LayoutKind.FLEX and isinstance(widget.layout, FlexLayout):
            self.ops.append({
                "op": PreviewOpcode.CONFIGURE_FLEX.value,
                "handle": handle,
                "flow": widget.layout.flow.value,
                "main_place": widget.layout.main_place.value,
                "cross_place": widget.layout.cross_place.value,
                "track_place": widget.layout.track_place.value,
                "row_gap": widget.layout.row_gap,
                "column_gap": widget.layout.column_gap,
                "dsl_path": widget.layout.dsl_path,
            })
        if widget.layout_kind == LayoutKind.GRID and isinstance(widget.layout, GridLayout):
            self.ops.append({
                "op": PreviewOpcode.CONFIGURE_GRID.value,
                "handle": handle,
                "columns": [{"kind": t.kind, "value": t.value} for t in widget.layout.columns],
                "rows": [{"kind": t.kind, "value": t.value} for t in widget.layout.rows],
                "column_gap": widget.layout.column_gap,
                "row_gap": widget.layout.row_gap,
                "dsl_path": widget.layout.dsl_path,
            })
        if widget.grid is not None:
            self.ops.append({
                "op": "set_grid_cell",
                "handle": handle,
                "column": widget.grid.column,
                "row": widget.grid.row,
                "column_span": widget.grid.column_span,
                "row_span": widget.grid.row_span,
                "x_align": widget.grid.x_align.value,
                "y_align": widget.grid.y_align.value,
                "dsl_path": widget.grid.dsl_path,
            })

        if widget.asset and kind == WidgetKind.IMAGE:
            fmt = self._image_formats.get(widget.asset, self.project.image_format)
            use_565 = (self.project.lvgl_version == "9" and fmt in {"auto", "RGB565", "RGB565A8"}
                       and not widget.asset.lower().endswith(".gif"))
            self.ops.append({
                "op": PreviewOpcode.LOAD_IMAGE.value,
                "handle": handle,
                "asset": widget.asset,
                **({"pixel_format": fmt} if use_565 else {}),
                "align": widget.image_align or "contain",
                **({"image_scale": widget.image_scale} if widget.image_scale != 256 else {}),
                "dsl_path": widget.dsl_path,
            })

        for event in widget.events:
            self.ops.append({
                "op": PreviewOpcode.REGISTER_EVENT.value,
                "handle": handle,
                "event": event.kind.value,
                "payload": _event_payload(event),
                "dsl_path": event.dsl_path,
            })

        if widget.kind == WidgetKind.KEYBOARD:
            self.ops.append({"op": PreviewOpcode.HIDE.value, "handle": handle, "dsl_path": widget.dsl_path})
        else:
            self.ops.append({"op": PreviewOpcode.SHOW.value, "handle": handle, "dsl_path": widget.dsl_path})

        if kind == WidgetKind.COMPONENT:
            if not widget.component_name or widget.component_name not in self._components:
                raise ValueError(f"unknown component '{widget.component_name}' at {widget.dsl_path}")
            component = self._components[widget.component_name]
            values = dict(component.props)
            values.update(dict(widget.component_props))
            child_scope = f"{scoped_id}."
            for child in component.widgets:
                for prop in component.visual_props:
                    if prop.widget == child.object_id and prop.kind == "asset":
                        from dataclasses import replace
                        child = replace(child, asset=values[prop.key])
                self._emit_widget(child, scope=child_scope, root_parent=handle, component_values=values)
                for prop in component.visual_props:
                    if prop.widget == child.object_id and prop.kind == "color":
                        self.ops.append({"op": PreviewOpcode.APPLY_STYLE.value, "handle": self._handles[child_scope + child.object_id],
                                         "name": prop.field, "value": {"kind": "color", "rgb": int(values[prop.key][1:], 16)},
                                         "part": "main", "state": "default", "dsl_path": child.dsl_path})


def emit_preview_program(
    project: ProjectIR,
    *,
    generation: int = 1,
    page_name: str | None = None,
    fonts: list[dict[str, Any]] | None = None,
) -> PreviewProgram:
    return PreviewProgramEmitter(
        project, generation=generation, page_name=page_name, fonts=fonts
    ).emit()


def write_preview_program(
    path,
    project: ProjectIR,
    *,
    generation: int = 1,
    page_name: str | None = None,
    fonts: list[dict[str, Any]] | None = None,
):
    from pathlib import Path
    from codegen.project_files import write_generated
    program = emit_preview_program(
        project, generation=generation, page_name=page_name, fonts=fonts
    )
    path = write_generated(Path(path), program.to_json())
    return path, program
