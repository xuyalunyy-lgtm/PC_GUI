"""Content shared by the editor, preview program and LVGL exporters."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from domain.presentation import HEX, integer


DEFAULT_SAMPLES = (24, 38, 32, 56, 47, 72, 64, 81)
DEFAULT_TABLE = "参数|数值\n温度|24 °C\n转速|1200"


def valid_chart_sample(value: Any) -> bool:
    # LVGL 8.4 uses INT16_MAX for a missing point.
    return type(value) is int and -32768 <= value <= 32766


def led_is_on(checked: bool | None, value: int | None) -> bool:
    """An explicit checked flag takes precedence over the legacy numeric mirror."""
    return bool(checked) if checked is not None else bool(int(value or 0))


@dataclass(frozen=True)
class ChartSeries:
    samples: tuple[int, ...]
    color: int | str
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


@dataclass(frozen=True)
class Spinbox:
    digits: int
    separator: int
    step: int
    minimum: int
    maximum: int
    value: int


@dataclass(frozen=True)
class Polyline:
    points: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class RichText:
    spans: tuple[tuple[str, str | None, int | None], ...]


WidgetContent = ChartSeries | TabPages | TableCells | Spinbox | Polyline | RichText


def widget_content(widget: dict[str, Any]) -> WidgetContent | None:
    kind = widget.get("type")
    if kind == "spinbox":
        digits = integer(widget.get("digits", 4), 1, 10, "spinbox.digits")
        limit = min(10 ** digits - 1, 2147483647)
        minimum = integer(widget.get("min_value", 0), -limit, limit, "spinbox.min_value")
        maximum = integer(widget.get("max_value", min(100, limit)), minimum, limit, "spinbox.max_value")
        step = integer(widget.get("step", 1), 1, limit, "spinbox.step")
        if str(step).rstrip("0") != "1":
            raise ValueError("spinbox.step must select one decimal digit (1, 10, 100, ...)")
        return Spinbox(digits, integer(widget.get("separator", 0), 0, digits, "spinbox.separator"),
                       step, minimum, maximum, integer(widget.get("value", minimum), minimum, maximum, "spinbox.value"))
    if kind == "line":
        points = widget.get("points", [[0, 0], [60, 0]])
        if not isinstance(points, list) or not 2 <= len(points) <= 65535:
            raise ValueError("line.points: expected 2–65535 coordinate pairs")
        if any(not isinstance(p, (list, tuple)) or len(p) != 2 for p in points):
            raise ValueError("line.points: expected [x, y] coordinates")
        return Polyline(tuple(tuple(integer(v, -32768, 32767, "line.points") for v in p) for p in points))
    if kind == "spangroup":
        spans = widget.get("spans", [{"text": widget.get("text", "0")}, {"text": " %", "color": "#808080"}])
        if not isinstance(spans, list) or not spans:
            raise ValueError("spangroup.spans: expected at least one span")
        result = []
        for s in spans:
            if not isinstance(s, dict) or not isinstance(s.get("text"), str):
                raise ValueError("spangroup.spans: expected text")
            if "color" in s and (not isinstance(s["color"], str) or not HEX.fullmatch(s["color"])):
                raise ValueError("spangroup.spans.color: expected #RRGGBB")
            size = integer(s["font_size"], 8, 128, "spangroup.font_size") if "font_size" in s else None
            result.append((s["text"], s.get("color"), size))
        return RichText(tuple(result))
    if kind == "chart":
        samples = widget.get("samples", [])
        if (not isinstance(samples, list) or len(samples) == 1 or len(samples) > 65535
                or not all(map(valid_chart_sample, samples))):
            raise ValueError(f"{widget.get('id')}.samples：请输入 2–65535 个 -32768 至 32766 的整数，或留空")
        if not samples:
            return None
        color = (widget.get("style") or {}).get("indicator_color", "#2196F3")
        for rule in widget.get("styles") or ():
            if rule.get("part") == "indicator" and rule.get("state", "default") == "default":
                color = rule.get("props", {}).get("bg_color", color)
        return ChartSeries(tuple(samples), color if color.startswith("$") else int(color[1:], 16),
                           min(0, min(samples)), max(100, max(samples)))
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
