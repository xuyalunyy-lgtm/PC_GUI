"""Content shared by the editor, preview program and LVGL exporters."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


DEFAULT_SAMPLES = (24, 38, 32, 56, 47, 72, 64, 81)


@dataclass(frozen=True)
class ChartSeries:
    samples: tuple[int, ...]
    color: int
    minimum: int
    maximum: int


@dataclass(frozen=True)
class TabPages:
    titles: tuple[str, ...]


@dataclass(frozen=True)
class TableCells:
    rows: tuple[tuple[str, ...], ...]
    columns: int
    column_width: int


WidgetContent = ChartSeries | TabPages | TableCells


def widget_content(widget: dict[str, Any]) -> WidgetContent | None:
    kind = widget.get("type")
    if kind == "chart":
        samples = widget.get("samples", [])
        # v8 uses uint16_t for the count and reserves INT16_MAX for missing points.
        if (not isinstance(samples, list) or len(samples) == 1 or len(samples) > 65535
                or any(type(point) is not int or not -32768 <= point <= 32766 for point in samples)):
            raise ValueError(f"{widget.get('id')}.samples：请输入 2–65535 个 -32768 至 32766 的整数，或留空")
        if not samples:
            return None
        color = (widget.get("style") or {}).get("indicator_color", "#2196F3")
        return ChartSeries(tuple(samples), int(color[1:], 16), min(0, min(samples)), max(100, max(samples)))
    if kind not in {"tabview", "table"}:
        return None
    text = str(widget.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if kind == "tabview":
        return TabPages(tuple(lines))
    if not text:
        return None
    rows = tuple(tuple(line.split("\t" if "\t" in line else "|")) for line in lines)
    columns = max(map(len, rows))
    if len(rows) * columns > 65535:
        raise ValueError(f"{widget.get('id')}.text：表格不能超过 65535 个单元格")
    width = widget.get("width")
    column_width = max(1, int(width) // columns) if isinstance(width, (int, float)) and columns > 1 else 0
    return TableCells(rows, columns, column_width)
