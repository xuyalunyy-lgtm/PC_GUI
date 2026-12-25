#!/usr/bin/env python3
"""SSIM fixture 包：固定 DSL / 分辨率 / tick / 阈值（Native↔WASM）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program


@dataclass(frozen=True)
class SsimFixture:
    id: str
    title: str
    category: str  # normal | dark_cjk | layout | component | state | gif | failure
    threshold: float
    tick_ms: int
    screen: tuple[int, int]
    dsl: dict[str, Any]
    masks: tuple[tuple[int, int, int, int], ...] = ()  # x,y,w,h 排除区域；不得遮住未做内容校验的图片
    wasm_only: bool = False  # 失败路径等只做 WASM 行为断言
    notes: str = ""
    focused_widget: str = ""
    # Capture one frame at each checkpoint (ms since apply) instead of one tick_ms frame,
    # advancing time in tick_step_ms slices so LVGL timers fire as they would in real time.
    checkpoints_ms: tuple[int, ...] = ()
    tick_step_ms: int = 0
    # (image widget id, x,y,w,h on screen): the GIF frame shown there must follow the
    # asset's own frame timeline at every checkpoint, in both captures.
    gif_checks: tuple[tuple[str, tuple[int, int, int, int]], ...] = ()


def _base(project: str, width: int, height: int, widgets: list[dict], **extra: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "project": project,
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": width, "height": height, "bg_color": extra.pop("bg_color", "#F3F5F7")},
        "pages": [{"name": "main", "widgets": widgets}],
        "initial_page": "main",
    }
    if "components" in extra:
        spec["components"] = extra.pop("components")
    spec.update(extra)
    return spec


def fixture_dark_cjk() -> SsimFixture:
    w, h = 320, 160
    return SsimFixture(
        id="dark_cjk",
        title="深色主题与 CJK 文本",
        category="dark_cjk",
        threshold=0.97,
        tick_ms=32,
        screen=(w, h),
        dsl=_base(
            "fixture_dark_cjk",
            w,
            h,
            [
                {
                    "id": "title",
                    "type": "label",
                    "text": "深色预览·字体",
                    "x": 12,
                    "y": 16,
                    "width": 296,
                    "height": 32,
                    "style": {"text_color": "#E8EEF7", "font_size": 18, "bg_color": "#1B2430"},
                },
                {
                    "id": "body",
                    "type": "label",
                    "text": "控件与布局",
                    "x": 12,
                    "y": 64,
                    "width": 200,
                    "height": 28,
                    "style": {"text_color": "#9FB2C8", "font_size": 14},
                },
                {
                    "id": "go",
                    "type": "button",
                    "text": "确定",
                    "x": 220,
                    "y": 100,
                    "width": 80,
                    "height": 36,
                    "style": {"bg_color": "#2F6FED", "text_color": "#FFFFFF", "radius": 6},
                },
            ],
            bg_color="#121820",
        ),
        notes="CJK 阈值 0.97",
    )


def fixture_flex_grid() -> SsimFixture:
    w, h = 360, 240
    return SsimFixture(
        id="flex_grid",
        title="Flex / Grid / 百分比嵌套",
        category="layout",
        threshold=0.98,
        tick_ms=32,
        screen=(w, h),
        dsl=_base(
            "fixture_flex_grid",
            w,
            h,
            [
                {
                    "id": "row",
                    "type": "container",
                    "x": 8,
                    "y": 8,
                    "width": 344,
                    "height": 72,
                    "layout": {"type": "flex", "flow": "row", "main_place": "space_between", "cross_place": "center"},
                    "style": {"bg_color": "#E8EEF5", "pad_all": 8, "radius": 6},
                },
                {
                    "id": "a",
                    "type": "button",
                    "parent": "row",
                    "text": "A",
                    "width": 64,
                    "height": 40,
                },
                {
                    "id": "b",
                    "type": "button",
                    "parent": "row",
                    "text": "B",
                    "width": 64,
                    "height": 40,
                },
                {
                    "id": "grid",
                    "type": "container",
                    "x": 8,
                    "y": 96,
                    "width": 344,
                    "height": 128,
                    "layout": {
                        "type": "grid",
                        "columns": ["1fr", "1fr"],
                        "rows": ["content", "1fr"],
                        "column_gap": 8,
                        "row_gap": 8,
                    },
                    "style": {"bg_color": "#F7F2E8", "pad_all": 8},
                },
                {
                    "id": "g1",
                    "type": "label",
                    "parent": "grid",
                    "text": "50%",
                    "width": "100%",
                    "height": "content",
                    "grid": {"column": 0, "row": 0},
                },
                {
                    "id": "g2",
                    "type": "slider",
                    "parent": "grid",
                    "min_value": 0,
                    "max_value": 100,
                    "value": 55,
                    "width": "100%",
                    "height": 24,
                    "grid": {"column": 1, "row": 0},
                },
                {
                    "id": "g3",
                    "type": "bar",
                    "parent": "grid",
                    "min_value": 0,
                    "max_value": 100,
                    "value": 70,
                    "width": "100%",
                    "height": "100%",
                    "grid": {"column": 0, "row": 1, "column_span": 2},
                },
            ],
        ),
    )


def fixture_multi_component() -> SsimFixture:
    w, h = 320, 200
    return SsimFixture(
        id="multi_component",
        title="多组件实例与作用域隔离",
        category="component",
        threshold=0.98,
        tick_ms=32,
        screen=(w, h),
        dsl={
            "project": "fixture_multi_component",
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": w, "height": h, "bg_color": "#F3F5F7"},
            "components": [
                {
                    "name": "chip",
                    "width": 120,
                    "height": 40,
                    "widgets": [
                        {
                            "id": "label",
                            "type": "label",
                            "text": "chip",
                            "x": 8,
                            "y": 8,
                            "width": 104,
                            "height": 24,
                        }
                    ],
                }
            ],
            "pages": [
                {
                    "name": "main",
                    "widgets": [
                        {
                            "id": "c1",
                            "type": "component",
                            "component": "chip",
                            "x": 16,
                            "y": 24,
                            "width": 120,
                            "height": 40,
                            "values": {"title": "一"},
                        },
                        {
                            "id": "c2",
                            "type": "component",
                            "component": "chip",
                            "x": 160,
                            "y": 24,
                            "width": 120,
                            "height": 40,
                            "values": {"title": "二"},
                        },
                        {
                            "id": "hint",
                            "type": "label",
                            "text": "scope ok",
                            "x": 16,
                            "y": 90,
                            "width": 200,
                            "height": 24,
                        },
                    ],
                }
            ],
            "initial_page": "main",
        },
    )


def fixture_states() -> SsimFixture:
    w, h = 320, 180
    return SsimFixture(
        id="states",
        title="pressed / checked / disabled",
        category="state",
        threshold=0.98,
        tick_ms=32,
        screen=(w, h),
        dsl=_base(
            "fixture_states",
            w,
            h,
            [
                {
                    "id": "sw",
                    "type": "switch",
                    "x": 24,
                    "y": 24,
                    "width": 56,
                    "height": 32,
                    "checked": True,
                },
                {
                    "id": "cb",
                    "type": "checkbox",
                    "text": "选中",
                    "x": 100,
                    "y": 24,
                    "width": 120,
                    "height": 32,
                    "checked": True,
                },
                {
                    "id": "btn",
                    "type": "button",
                    "text": "按压",
                    "x": 24,
                    "y": 80,
                    "width": 96,
                    "height": 40,
                    "styles": [
                        {"part": "main", "state": "pressed", "props": {"bg_color": "#1F4B99"}},
                        {"part": "main", "state": "disabled", "props": {"opa": 120}},
                    ],
                },
                {
                    "id": "off",
                    "type": "button",
                    "text": "禁用",
                    "x": 140,
                    "y": 80,
                    "width": 96,
                    "height": 40,
                    "disabled": True,
                },
            ],
        ),
    )


def fixture_gif_animated() -> SsimFixture:
    """GIF 不加 mask：每个检查点的帧须与 demo.gif 时间轴一致，且 Native/WASM 一致。"""
    w, h = 240, 160
    return SsimFixture(
        id="gif_animated",
        title="GIF 逐帧检查点",
        category="gif",
        threshold=0.98,
        tick_ms=100,
        screen=(w, h),
        # demo.gif loops 3 frames of 180 ms: frame 0 at 100 ms, then 10 ms after each
        # change, frame 1 (180 ms), frame 2 (360 ms) and frame 0 again (540 ms). At
        # 1000 ms it shows frame 2 of the second loop, which one 450 ms tick would miss.
        checkpoints_ms=(100, 190, 370, 550, 1000),
        tick_step_ms=10,
        gif_checks=(("gif", (16, 16, 96, 96)),),
        dsl=_base(
            "fixture_gif_animated",
            w,
            h,
            [
                {
                    "id": "frame",
                    "type": "container",
                    "x": 8,
                    "y": 8,
                    "width": 224,
                    "height": 144,
                    "style": {"bg_color": "#DDE3EA", "radius": 4},
                },
                {
                    "id": "gif",
                    "type": "image",
                    "asset": "demo.gif",
                    "x": 16,
                    "y": 16,
                    "width": 96,
                    "height": 96,
                },
                {
                    "id": "cap",
                    "type": "label",
                    "text": "static",
                    "x": 130,
                    "y": 48,
                    "width": 90,
                    "height": 28,
                },
            ],
        ),
        notes="demo.gif 随包提供，缺失即失败",
    )


def fixture_failure_paths() -> SsimFixture:
    w, h = 200, 120
    return SsimFixture(
        id="failure_paths",
        title="缺图 / 旧 generation（WASM 行为）",
        category="failure",
        threshold=0.0,
        tick_ms=16,
        screen=(w, h),
        wasm_only=True,
        dsl=_base(
            "fixture_failure_paths",
            w,
            h,
            [
                {
                    "id": "missing",
                    "type": "image",
                    "asset": "__missing_fixture__.png",
                    "x": 20,
                    "y": 20,
                    "width": 64,
                    "height": 64,
                },
                {
                    "id": "ok",
                    "type": "label",
                    "text": "ok",
                    "x": 100,
                    "y": 40,
                    "width": 80,
                    "height": 24,
                },
            ],
        ),
        notes="不跑 Native SSIM；验证缺资源软失败与 stale generation",
    )


def all_fixtures() -> tuple[SsimFixture, ...]:
    return (
        fixture_dark_cjk(),
        fixture_flex_grid(),
        fixture_multi_component(),
        fixture_states(),
        SsimFixture("focused", "旋钮焦点外框", "state", .999, 160, (160, 72),
                    _base("focused", 160, 72, [
                        {"id": "first", "type": "button", "x": 8, "y": 12, "width": 56, "height": 36, "focus_order": 2},
                        {"id": "power", "type": "switch", "x": 88, "y": 12, "width": 56, "height": 32,
                         "focus_order": 1, "styles": [{"state": "focused", "part": "main",
                             "props": {"outline_color": "#FF00CC", "outline_width": 4, "outline_opa": 255}}]},
                    ]), focused_widget="power"),
        fixture_gif_animated(),
        fixture_failure_paths(),
    )


def build_program(fixture: SsimFixture, *, generation: int = 1, release: str = "9.5.0") -> dict[str, Any]:
    ir = lower_project({**fixture.dsl, "lvgl_version": release.split(".")[0]}, generator_api_version=3)
    program = emit_preview_program(ir, generation=generation, page_name="main")
    payload = program.to_dict()
    payload["lvgl_release"] = release
    payload["_fixture"] = {
        "id": fixture.id,
        "category": fixture.category,
        "threshold": fixture.threshold,
        "tick_ms": fixture.tick_ms,
        "masks": [list(item) for item in fixture.masks],
        "wasm_only": fixture.wasm_only,
        "notes": fixture.notes,
        "focused_widget": fixture.focused_widget,
        "checkpoints_ms": list(fixture.checkpoints_ms),
        "tick_step_ms": fixture.tick_step_ms,
    }
    return payload


__all__ = [
    "SsimFixture",
    "all_fixtures",
    "build_program",
    "fixture_dark_cjk",
    "fixture_flex_grid",
    "fixture_multi_component",
    "fixture_states",
    "fixture_gif_animated",
    "fixture_failure_paths",
]
