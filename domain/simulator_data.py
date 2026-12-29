"""Typed, per-widget display sequences used only by the native simulator."""
from __future__ import annotations

import re
from typing import Any

from domain.data_contract import bindable_properties, binding_property_type
from domain.widget_content import valid_chart_sample


def without_simulator_data(project: dict) -> dict:
    """Expose the firmware view, sharing untouched objects with the immutable input."""
    def strip_scope(scope: dict) -> dict:
        widgets = scope.get("widgets")
        if not isinstance(widgets, list) or not any(
            isinstance(w, dict) and "simulator_data" in w for w in widgets
        ):
            return scope
        return {**scope, "widgets": [
            {k: v for k, v in w.items() if k != "simulator_data"}
            if isinstance(w, dict) and "simulator_data" in w else w for w in widgets
        ]}

    result = strip_scope(project)  # Single-page documents.
    for collection in ("pages", "components"):
        scopes = project.get(collection)
        if isinstance(scopes, list):
            cleaned = [strip_scope(scope) if isinstance(scope, dict) else scope for scope in scopes]
            if any(left is not right for left, right in zip(scopes, cleaned)):
                result = {**result, collection: cleaned}
    return result


def supports_series(widget: dict, prop: str) -> bool:
    kind = widget.get("type")
    if prop == "display":
        return kind in {"list", "table", "chart"}
    return kind != "component" and prop != "asset" and prop in bindable_properties(kind)


def series_problem(widget: dict, prop: str, series: Any) -> str:
    """Validate untrusted wizard requests and saved series before emitting C."""
    if not supports_series(widget, prop):
        return "此控件属性不支持模拟数据"
    if not isinstance(series, dict) or set(series) != {"preset", "values", "interval_ms"}:
        return "模拟数据需要预设名称、分组值和轮播间隔"
    preset = series["preset"]
    if not isinstance(preset, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", preset):
        return "模拟数据预设名称无效"
    interval = series["interval_ms"]
    if type(interval) is not int or not 200 <= interval <= 3_600_000:
        return "轮播间隔须为 0.2 至 3600 秒，精确到毫秒"
    values = series["values"]
    if not isinstance(values, list) or not 2 <= len(values) <= 64:
        return "请提供 2 至 64 组模拟数据"
    data_type = binding_property_type(prop)
    for index, value in enumerate(values, 1):
        prefix = f"第 {index} 组"
        if prop == "display" and widget["type"] == "chart":
            if not isinstance(value, list) or not 2 <= len(value) <= 64 or not all(map(valid_chart_sample, value)):
                return prefix + "需要 2 至 64 个整数采样点，范围为 -32768 至 32766"
        elif data_type == "number":
            if type(value) is not int or not -32767 <= value <= 32767:
                return prefix + "需要 -32767 至 32767 之间的整数"
        elif data_type == "boolean":
            if not isinstance(value, bool):
                return prefix + "需要布尔值"
        elif data_type == "color":
            if not isinstance(value, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
                return prefix + "需要 #RRGGBB 格式的颜色"
        else:
            if (not isinstance(value, str) or not value.strip() or len(value) > 256
                    or re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", value)):
                return prefix + "需要 1 至 256 个有效文本字符"
            if prop == "display":
                rows = value.split("\n")
                columns = 2 if widget["type"] == "list" else 8
                if len(rows) > 32 or any(row.count("|") >= columns for row in rows):
                    return prefix + f"最多允许 32 行、{columns} 列"
    return ""


def valid_series(widget: dict, prop: str, series: Any) -> bool:
    return not series_problem(widget, prop, series)
