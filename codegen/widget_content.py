"""Emit the same LVGL content for page widgets and reusable components."""
from __future__ import annotations

from codegen.c_support import c_utf8_string
from codegen.cwriter import CWriter
from domain.widget_content import ChartSeries, TableCells, TabPages, WidgetContent


def content_parent(obj: str, content: WidgetContent | None) -> str:
    if isinstance(content, TabPages):
        return f"lv_obj_get_child(lv_tabview_get_content({obj}), 0)"
    return obj


def emit_content(source: CWriter, obj: str, content: WidgetContent | None, *,
                 version: str, value: int | None, failure: str) -> None:
    if isinstance(content, TabPages):
        for title in content.titles:
            source.line(f"if (!lv_tabview_add_tab({obj}, {c_utf8_string(title)})) {{ {failure} }}")
        if value is not None and 0 < value < len(content.titles):
            setter = "lv_tabview_set_act" if version == "8" else "lv_tabview_set_active"
            source.line(f"{setter}({obj}, {value}, LV_ANIM_OFF);")
    elif isinstance(content, TableCells):
        col = "col" if version == "8" else "column"
        count = "cnt" if version == "8" else "count"
        source.line(f"lv_table_set_{col}_{count}({obj}, {content.columns});")
        source.line(f"lv_table_set_row_{count}({obj}, {len(content.rows)});")
        if content.column_width:
            for index in range(content.columns):
                source.line(f"lv_table_set_{col}_width({obj}, {index}, {content.column_width});")
        for row, cells in enumerate(content.rows):
            for column, cell in enumerate(cells):
                source.line(f"lv_table_set_cell_value({obj}, {row}, {column}, {c_utf8_string(cell)});")
    elif isinstance(content, ChartSeries):
        setter = "lv_chart_set_range" if version == "8" else "lv_chart_set_axis_range"
        source.line(f"lv_chart_set_type({obj}, LV_CHART_TYPE_LINE);")
        source.line(f"lv_chart_set_point_count({obj}, {len(content.samples)});")
        source.line(f"{setter}({obj}, LV_CHART_AXIS_PRIMARY_Y, {content.minimum}, {content.maximum});")
        source.line("{")
        source._indent += 1
        source.line("static const int16_t chart_samples[] = {")
        for start in range(0, len(content.samples), 16):
            source.line("    " + ", ".join(map(str, content.samples[start:start + 16])) + ",")
        source.line("};")
        source.line(f"lv_chart_series_t *chart_series = lv_chart_add_series({obj}, "
                    f"lv_color_hex(0x{content.color:06X}), LV_CHART_AXIS_PRIMARY_Y);")
        source.line(f"if (!chart_series) {{ {failure} }}")
        source.begin_block(f"for (uint32_t sample_index = 0; sample_index < {len(content.samples)}; ++sample_index)")
        source.line(f"lv_chart_set_next_value({obj}, chart_series, chart_samples[sample_index]);")
        source.end_block()
        source._indent -= 1
        source.line("}")
