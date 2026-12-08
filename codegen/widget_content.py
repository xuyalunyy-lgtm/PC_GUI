"""Emit the same LVGL content for page widgets and reusable components."""
from __future__ import annotations

from codegen.c_support import c_utf8_string
from codegen.cwriter import CWriter
from domain.widget_content import ChartSeries, TableCells, TabPages, WidgetContent, Spinbox, Polyline, RichText, led_is_on


def emit_initial_state(source: CWriter, obj: str, kind: str, checked: bool | None, value: int | None) -> None:
    if kind == "led":
        setter = "lv_led_on" if led_is_on(checked, value) else "lv_led_off"
        source.line(f"{setter}({obj});")
    elif kind in {"switch", "checkbox"} and checked:
        source.line(f"lv_obj_add_state({obj}, LV_STATE_CHECKED);")


def emit_scroll_policy(source, obj, entries):
    for key, val in entries:
        prefix = "LV_SCROLLBAR_MODE" if key == "scrollbar_mode" else "LV_SCROLL_SNAP"
        source.line(f"lv_obj_set_{key}({obj}, {prefix}_{val.upper()});")


def content_parent(obj: str, content: WidgetContent | None) -> str:
    if isinstance(content, TabPages):
        return f"lv_obj_get_child(lv_tabview_get_content({obj}), 0)"
    return obj


def emit_content(source: CWriter, obj: str, content: WidgetContent | None, *,
                 version: str, value: int | None, failure: str, embed_font: bool = False) -> None:
    if isinstance(content, Spinbox):
        source.line(f"lv_spinbox_set_digit_format({obj}, {content.digits}, {content.separator});")
        source.line(f"lv_spinbox_set_range({obj}, {content.minimum}, {content.maximum});")
        source.line(f"lv_spinbox_set_step({obj}, {content.step});")
        source.line(f"lv_spinbox_set_value({obj}, {content.value});")
    elif isinstance(content, Polyline):
        typ = "lv_point_t" if version == "8" else "lv_point_precise_t"
        source.line("{")
        source.line(f"    static const {typ} points[] = {{")
        for x, y in content.points:
            source.line(f"        {{ {x}, {y} }},")
        source.line("    };")
        source.line(f"    lv_line_set_points({obj}, points, {len(content.points)});")
        source.line("}")
    elif isinstance(content, RichText):
        source.line(f"lv_spangroup_set_mode({obj}, LV_SPAN_MODE_FIXED);")
        for text, color, size in content.spans:
            create = "lv_spangroup_new_span" if version == "8" else "lv_spangroup_add_span"
            style = "&span->style" if version == "8" else "lv_span_get_style(span)"
            source.line("{")
            source.line(f"    lv_span_t *span = {create}({obj});")
            source.line(f"    if (!span) {{ {failure} }}")
            source.line(f"    lv_span_set_text_static(span, {c_utf8_string(text)});")
            if color:
                source.line(f"    lv_style_set_text_color({style}, lv_color_hex(0x{color[1:]}));")
            if size:
                if not embed_font:
                    source.line(f"#if LV_FONT_MONTSERRAT_{size}")
                font = f"ui_project_font_{size}" if embed_font else f"lv_font_montserrat_{size}"
                source.line(f"    lv_style_set_text_font({style}, &{font});")
                if not embed_font:
                    source.line("#endif")
            source.line("}")
        refresh = "lv_spangroup_refr_mode" if version == "8" else "lv_spangroup_refresh"
        source.line(f"{refresh}({obj});")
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
        themed = isinstance(content.color, str)
        color = f"lv_obj_get_style_bg_color({obj}, LV_PART_INDICATOR)" if themed else f"lv_color_hex(0x{content.color:06X})"
        source.line(f"lv_chart_series_t *chart_series = lv_chart_add_series({obj}, {color}, LV_CHART_AXIS_PRIMARY_Y);")
        source.line(f"if (!chart_series) {{ {failure} }}")
        if themed:
            source.line("extern void ui_theme_bind_chart(lv_obj_t *, lv_chart_series_t *);")
            source.line(f"ui_theme_bind_chart({obj}, chart_series);")
        source.begin_block(f"for (uint32_t sample_index = 0; sample_index < {len(content.samples)}; ++sample_index)")
        source.line(f"lv_chart_set_next_value({obj}, chart_series, chart_samples[sample_index]);")
        source.end_block()
        source._indent -= 1
        source.line("}")
