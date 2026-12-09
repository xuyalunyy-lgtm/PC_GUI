"""New project choices. Each starter is an ordinary, editable LVGL project."""
import uuid
from application.editor_core import empty_project
from domain.lvgl_themes import apply_theme_to_widget, build_composite_template, get_theme_preset
from domain.widget_content import DEFAULT_SAMPLES


STARTERS = {
    "industrial": ("工业仪表", 480, 320, "industrial_dark"),
    "control": ("智能中控", 800, 480, "automotive_navy"),
    "portable": ("便携设备", 320, 240, "minimal_gray"),
    "blank": ("空白画布", 320, 240, ""),
}


def starter_choices() -> list[dict]:
    return [{"id": key, "label": f"{title} · {width} × {height}"}
            for key, (title, width, height, _) in STARTERS.items()]


def starter_project(key: str) -> dict:
    if key not in STARTERS:
        raise ValueError(f"未知工程模板：{key}")
    spec = empty_project()
    spec["project_id"] = uuid.uuid4().hex[:16]
    if key == "blank":
        return spec
    title, width, height, theme_id = STARTERS[key]
    theme = get_theme_preset(theme_id)
    spec.update(project=key, theme=theme_id)
    spec["screen"].update(width=width, height=height, bg_color=theme.screen_bg)
    widgets = spec["pages"][0]["widgets"]
    widgets.append({"id": "title", "type": "label", "text": title, "x": 16, "y": 12,
                    "width": width - 32, "height": 34, "style": {"font_size": 20, "text_color": theme.text}})
    if key == "industrial":
        chart = {"id": "trend", "type": "chart", "x": 232, "y": 56, "width": 232,
                 "height": 140, "samples": list(DEFAULT_SAMPLES)}
        apply_theme_to_widget(chart, theme)
        widgets.append(chart)
        groups = [("data_card", 16, 56), ("switch_row", 16, 216)]
    elif key == "control":
        groups = [("data_card", 24, 64), ("slider_row", 260, 64), ("switch_row", 260, 152)]
    else:
        groups = [("data_card", 16, 52), ("switch_row", 16, 168)]
    for template, x, y in groups:
        _, group = build_composite_template(template, {w["id"] for w in widgets}, width, height, theme_id=theme_id)
        group[0].update(x=x, y=y)
        widgets.extend(group)
    return spec
