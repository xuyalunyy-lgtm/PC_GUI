"""New project choices & wizard builder. Each starter is an ordinary, editable LVGL project."""
from __future__ import annotations

import re
import uuid

from application.editor_core import empty_project
from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS
from domain.lvgl_themes import apply_theme_to_widget, build_composite_template, get_theme_preset
from domain.widget_content import DEFAULT_SAMPLES


STARTERS = {
    "industrial": ("工业仪表", 480, 320, "industrial_dark"),
    "control": ("家电中控", 800, 480, "automotive_navy"),
    "portable": ("便携设备", 320, 240, "minimal_gray"),
    "blank": ("空白画布", 320, 240, ""),
}


def starter_choices() -> list[dict]:
    return [
        {
            "id": key,
            "title": title,
            "width": width,
            "height": height,
            "theme": theme_id,
            "label": f"{title} · {width} × {height}",
        }
        for key, (title, width, height, theme_id) in STARTERS.items()
    ]


def _clamp_dim(value: int | float | str | None, fallback: int) -> int:
    if value is None or value == "":
        return fallback
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(64, min(4096, parsed))


def _clean_project_name(name: str | None) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff-]+", "_", raw).strip("_")
    return cleaned[:48]


def starter_project(
    key: str,
    *,
    project_name: str | None = None,
    width: int | float | str | None = None,
    height: int | float | str | None = None,
    lvgl_release: str | None = None,
) -> dict:
    if key not in STARTERS:
        raise ValueError(f"未知起始模板：{key}")
    spec = empty_project()
    spec["project_id"] = uuid.uuid4().hex[:16]
    title, default_w, default_h, theme_id = STARTERS[key]
    screen_w = _clamp_dim(width, default_w)
    screen_h = _clamp_dim(height, default_h)
    release = str(lvgl_release or DEFAULT_RELEASE).strip()
    if release not in TARGETS:
        release = DEFAULT_RELEASE
    spec["lvgl_release"] = release
    spec["lvgl_version"] = TARGETS[release].major
    spec["screen"]["width"] = screen_w
    spec["screen"]["height"] = screen_h

    custom_name = _clean_project_name(project_name)
    if key == "blank":
        if custom_name:
            spec["project"] = custom_name
        return spec

    theme = get_theme_preset(theme_id)
    spec.update(project=custom_name or key, theme=theme_id)
    spec["screen"].update(width=screen_w, height=screen_h, bg_color=theme.screen_bg)
    widgets = spec["pages"][0]["widgets"]
    widgets.append({
        "id": "title",
        "type": "label",
        "text": custom_name or title,
        "x": 16,
        "y": 12,
        "width": max(64, screen_w - 32),
        "height": 34,
        "style": {"font_size": 20, "text_color": theme.text},
    })
    if key == "industrial":
        chart_w = max(120, min(232, screen_w - 248)) if screen_w >= 380 else max(120, screen_w - 32)
        chart_x = 232 if screen_w >= 380 else 16
        chart_y = 56 if screen_w >= 380 else min(176, max(56, screen_h - 110))
        chart_h = max(80, min(140, screen_h - chart_y - 16))
        chart = {"id": "trend", "type": "chart", "x": chart_x, "y": chart_y, "width": chart_w,
                 "height": chart_h, "samples": list(DEFAULT_SAMPLES)}
        apply_theme_to_widget(chart, theme)
        widgets.append(chart)
        groups = [("data_card", 16, 56), ("switch_row", 16, min(216, max(120, screen_h - 64)))]
    elif key == "control":
        right_x = 260 if screen_w >= 480 else 16
        groups = [
            ("data_card", 24 if screen_w >= 480 else 16, 64),
            ("slider_row", right_x, 64 if screen_w >= 480 else 160),
            ("switch_row", right_x, 152 if screen_w >= 480 else 224),
        ]
    else:
        groups = [("data_card", 16, 52), ("switch_row", 16, min(168, max(116, screen_h - 60)))]
    for template, gx, gy in groups:
        _, group = build_composite_template(template, {w["id"] for w in widgets}, screen_w, screen_h, theme_id=theme_id)
        root_w = int(group[0].get("width") or 120)
        root_h = int(group[0].get("height") or 48)
        group[0].update(
            x=max(0, min(gx, max(0, screen_w - root_w))),
            y=max(0, min(gy, max(0, screen_h - root_h))),
        )
        widgets.extend(group)
    return spec
