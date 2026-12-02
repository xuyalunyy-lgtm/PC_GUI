#!/usr/bin/env python3
"""Flex/Grid layout emission for Generator API v3."""
from __future__ import annotations

from codegen.cwriter import CWriter
from codegen.v3.enums import LayoutKind
from codegen.v3.ir import WidgetIR
from codegen.v3.types import FlexLayout, GridLayout, GridTrack
from codegen.v3.emitters._util import widget_access


def _track_c(track: GridTrack) -> str:
    if track.kind == "content":
        return "LV_GRID_CONTENT"
    if track.kind == "fr":
        return f"LV_GRID_FR({track.value})"
    if track.kind == "px":
        return str(track.value)
    raise ValueError(f"unsupported grid track kind '{track.kind}'")


def emit_layout(source: CWriter, widget: WidgetIR, obj: str | None = None) -> None:
    obj = obj or widget_access(widget)
    if widget.layout_kind == LayoutKind.FLEX and isinstance(widget.layout, FlexLayout):
        flow = widget.layout.flow.value.upper()
        source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_FLEX);")
        source.line(f"lv_obj_set_flex_flow({obj}, LV_FLEX_FLOW_{flow});")
        source.line(
            f"lv_obj_set_flex_align({obj}, "
            f"LV_FLEX_ALIGN_{widget.layout.main_place.value.upper()}, "
            f"LV_FLEX_ALIGN_{widget.layout.cross_place.value.upper()}, "
            f"LV_FLEX_ALIGN_{widget.layout.track_place.value.upper()});"
        )
        if widget.layout.row_gap or widget.layout.column_gap:
            source.line(f"lv_obj_set_style_pad_row({obj}, {widget.layout.row_gap}, LV_PART_MAIN);")
            source.line(f"lv_obj_set_style_pad_column({obj}, {widget.layout.column_gap}, LV_PART_MAIN);")
        return
    if widget.layout_kind == LayoutKind.GRID and isinstance(widget.layout, GridLayout):
        source.line(f"lv_obj_set_layout({obj}, LV_LAYOUT_GRID);")
        col_name = None
        row_name = None
        if widget.layout.columns:
            col_name = f"{widget.c_ident}_col_dsc"
            dsc = ", ".join(_track_c(t) for t in widget.layout.columns) + ", LV_GRID_TEMPLATE_LAST"
            source.line(f"static int32_t {col_name}[] = {{ {dsc} }};")
        if widget.layout.rows:
            row_name = f"{widget.c_ident}_row_dsc"
            dsc = ", ".join(_track_c(t) for t in widget.layout.rows) + ", LV_GRID_TEMPLATE_LAST"
            source.line(f"static int32_t {row_name}[] = {{ {dsc} }};")
        if col_name or row_name:
            source.line(
                f"lv_obj_set_grid_dsc_array({obj}, {col_name or 'NULL'}, {row_name or 'NULL'});"
            )
        if widget.layout.row_gap or widget.layout.column_gap:
            source.line(f"lv_obj_set_style_pad_row({obj}, {widget.layout.row_gap}, LV_PART_MAIN);")
            source.line(f"lv_obj_set_style_pad_column({obj}, {widget.layout.column_gap}, LV_PART_MAIN);")
        return
    if widget.layout is not None:
        raise ValueError(f"layout kind mismatch at {widget.dsl_path}")


def emit_grid_cell(source: CWriter, widget: WidgetIR) -> None:
    if widget.grid is None:
        return
    cell = widget.grid
    source.line(
        f"lv_obj_set_grid_cell({widget_access(widget)}, "
        f"LV_GRID_ALIGN_{cell.x_align.value.upper()}, {cell.column}, {cell.column_span}, "
        f"LV_GRID_ALIGN_{cell.y_align.value.upper()}, {cell.row}, {cell.row_span});"
    )
