"""Small mixed-content project shared by the two real WebView2 previews."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.benchmarks.bench_editor_scale import build_multi_page_spec


ASSET_NAME = "状态标识.png"


def daily_project() -> dict:
    project = build_multi_page_spec(200, 4)
    project.update(project="daily_controls", screen={"width": 480, "height": 320}, components=[
        {"name": "badge", "width": 86, "height": 24, "props": {"caption": "待机"}, "widgets": [
            {"id": "caption", "type": "label", "width": 86, "height": 24, "text": "{{caption}}"},
        ]},
        {"name": "panel", "width": 90, "height": 26, "widgets": [
            {"id": "nested", "type": "component", "component": "badge", "width": 86, "height": 24,
             "props": {"caption": "运行正常"}},
        ]},
    ])
    for index, page in enumerate(project["pages"]):
        widgets = page["widgets"]
        for i, widget in enumerate(widgets):
            widget.update(x=4 + i % 5 * 96, y=4 + i // 5 * 32, width=88, height=26, text=f"参数 {index + 1}-{i + 1}")
        widgets[42].update(style={"bg_color": "#2468AE"}, styles=[{"state": "pressed", "props": {"bg_color": "#19CC5A"}}])
        widgets[44:] = [
            {"id": "status", "type": "component", "component": "panel", "x": 388, "y": 260, "width": 90, "height": 26},
            {"id": "caption", "type": "component", "component": "badge", "props": {"caption": "已连接"},
             "x": 4, "y": 292, "width": 86, "height": 24},
            {"id": "level", "type": "slider", "value": 30, "x": 100, "y": 300, "width": 72, "height": 10},
            {"id": "power", "type": "switch", "checked": True, "x": 196, "y": 292, "width": 50, "height": 24},
            {"id": "title", "type": "label", "text": "运行状态", "x": 292, "y": 292, "width": 88, "height": 24},
            {"id": "picture", "type": "image", "asset": ASSET_NAME, "x": 388, "y": 292, "width": 24, "height": 24},
        ]
    return project


def stage_daily_project(directory: Path, project: dict) -> Path:
    """Only write under this invocation's unique, previously unused fixture folder."""
    from PIL import Image

    directory.mkdir(parents=True, exist_ok=False)
    images = directory / "images"
    images.mkdir()
    with Image.new("RGBA", (24, 24), (255, 0, 255, 0)) as image:
        image.paste((255, 0, 255, 255), (0, 0, 12, 24))
        image.save(images / ASSET_NAME)
    document = directory / "project.json"
    document.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    return document
