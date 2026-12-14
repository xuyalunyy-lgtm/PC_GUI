#!/usr/bin/env python3
"""Built-in LVGL theme presets, rich widget defaults, and composite UI templates.

All presets and templates compile purely to standard DSL fields (`page.style`,
`screen.bg_color`, widget `style` / `styles`) so DOM fallback, LVGL WASM preview,
and generated C code (LVGL 8.4 / 9.5) stay visually aligned.
"""
from __future__ import annotations

import copy
import re
from domain.focus import is_focusable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LvglThemePreset:
    id: str
    name: str
    summary: str
    mode: str  # "light" | "dark"
    screen_bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    primary: str
    on_primary: str
    accent: str
    track: str
    knob: str
    card_radius: int
    button_radius: int
    input_radius: int

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "mode": self.mode,
            "swatches": [self.screen_bg, self.surface, self.primary, self.accent],
            "screen_bg": self.screen_bg,
            "surface": self.surface,
            "primary": self.primary,
            "accent": self.accent,
            "text": self.text,
        }


LVGL_THEME_PRESETS: tuple[LvglThemePreset, ...] = (
    LvglThemePreset(
        id="lvgl9_light",
        name="LVGL 9 默认浅色",
        summary="清爽明亮蓝白，贴近官方 LVGL 9 观感",
        mode="light",
        screen_bg="#F4F6F9",
        surface="#FFFFFF",
        surface_alt="#EEF2F7",
        border="#D8E0EA",
        text="#1F2937",
        text_muted="#5B6778",
        primary="#2196F3",
        on_primary="#FFFFFF",
        accent="#0D9488",
        track="#DCE4EE",
        knob="#FFFFFF",
        card_radius=10,
        button_radius=8,
        input_radius=8,
    ),
    LvglThemePreset(
        id="industrial_dark",
        name="工业深色仪表",
        summary="深石板灰底 + 高对比工控青蓝与琥珀指示",
        mode="dark",
        screen_bg="#0F141B",
        surface="#18202B",
        surface_alt="#222C3A",
        border="#313E50",
        text="#E8EEF5",
        text_muted="#96A5B8",
        primary="#2F9DF4",
        on_primary="#FFFFFF",
        accent="#F59E0B",
        track="#2A3646",
        knob="#F1F5F9",
        card_radius=6,
        button_radius=6,
        input_radius=6,
    ),
    LvglThemePreset(
        id="minimal_gray",
        name="极简浅灰",
        summary="医疗/白电克制中性灰白与青绿强调",
        mode="light",
        screen_bg="#EEF1F4",
        surface="#FAFBFC",
        surface_alt="#E4E8EE",
        border="#CFD6DF",
        text="#1E242B",
        text_muted="#636E7B",
        primary="#0F766E",
        on_primary="#FFFFFF",
        accent="#2563EB",
        track="#D5DCE4",
        knob="#FFFFFF",
        card_radius=12,
        button_radius=10,
        input_radius=8,
    ),
    LvglThemePreset(
        id="automotive_navy",
        name="车载深蓝",
        summary="深海蓝座舱界面 + 冰蓝主操作与翡翠状态",
        mode="dark",
        screen_bg="#0B1220",
        surface="#131E33",
        surface_alt="#1C2A45",
        border="#2A3E63",
        text="#EDF4FF",
        text_muted="#8FA7CC",
        primary="#38BDF8",
        on_primary="#08111F",
        accent="#34D399",
        track="#223354",
        knob="#F0F9FF",
        card_radius=12,
        button_radius=10,
        input_radius=10,
    ),
)

THEME_BY_ID: dict[str, LvglThemePreset] = {preset.id: preset for preset in LVGL_THEME_PRESETS}


@dataclass(frozen=True)
class CompositeTemplateInfo:
    id: str
    name: str
    summary: str
    category: str
    icon: str
    keywords: tuple[str, ...]

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "category": self.category,
            "icon": self.icon,
            "keywords": list(self.keywords),
        }


COMPOSITE_TEMPLATES: tuple[CompositeTemplateInfo, ...] = (
    CompositeTemplateInfo(
        id="top_nav",
        name="顶部导航栏",
        summary="返回按钮 + 页面标题 + 操作按钮",
        category="layout",
        icon="container",
        keywords=("导航", "标题栏", "header", "navbar", "返回", "顶部"),
    ),
    CompositeTemplateInfo(
        id="data_card",
        name="数据卡片",
        summary="指标标题 + 大字读数 + 进度条 + 状态灯",
        category="data",
        icon="chart",
        keywords=("卡片", "数值", "传感器", "监控", "kpi", "仪表", "card"),
    ),
    CompositeTemplateInfo(
        id="slider_row",
        name="参数滑块行",
        summary="参数名称 + 数值读数 + 滑动条",
        category="input",
        icon="slider",
        keywords=("滑块", "亮度", "音量", "参数", "调节", "slider"),
    ),
    CompositeTemplateInfo(
        id="switch_row",
        name="开关设置行",
        summary="设置标题 + 说明副标题 + 开关",
        category="input",
        icon="switch",
        keywords=("开关", "设置", "选项", "列表项", "switch", "toggle"),
    ),
)

TEMPLATE_BY_ID: dict[str, CompositeTemplateInfo] = {item.id: item for item in COMPOSITE_TEMPLATES}


def theme_presets_catalog() -> list[dict[str, Any]]:
    return [preset.to_public_dict() for preset in LVGL_THEME_PRESETS]


def composite_templates_catalog() -> list[dict[str, Any]]:
    return [item.to_public_dict() for item in COMPOSITE_TEMPLATES]


def get_theme_preset(theme_id: str | None) -> LvglThemePreset | None:
    if not theme_id:
        return None
    return THEME_BY_ID.get(str(theme_id).strip())


def active_theme_id(spec: dict[str, Any], page_name: str | None = None) -> str:
    """Resolve the active theme preset id for a page (falling back to project)."""
    pages = spec.get("pages") if isinstance(spec.get("pages"), list) else []
    target_page = None
    if pages:
        wanted = str(page_name or spec.get("initial_page") or "")
        target_page = next((p for p in pages if isinstance(p, dict) and str(p.get("name") or "") == wanted), pages[0])
    if isinstance(target_page, dict):
        pid = str(target_page.get("theme") or "").strip()
        if pid in THEME_BY_ID:
            return pid
    project_id = str(spec.get("theme") or "").strip()
    if project_id in THEME_BY_ID:
        return project_id
    # Older projects may identify their palette by the project screen color.
    # A page backdrop is independently editable and does not select a theme.
    bg = str((spec.get("screen") or {}).get("bg_color") or "").upper()
    if bg:
        for preset in LVGL_THEME_PRESETS:
            if preset.screen_bg.upper() == bg:
                return preset.id
    return ""


def _upsert_style_rule(widget: dict[str, Any], part: str, state: str, props: dict[str, Any]) -> None:
    rules = list(widget.get("styles") or []) if isinstance(widget.get("styles"), list) else []
    for entry in rules:
        if isinstance(entry, dict) and str(entry.get("part", "main")) == part and str(entry.get("state", "default")) == state:
            merged = dict(entry.get("props") or {})
            merged.update(props)
            entry["props"] = merged
            widget["styles"] = rules
            return
    rules.append({"part": part, "state": state, "props": dict(props)})
    widget["styles"] = rules


def apply_focus_ring(widget, color):
    _upsert_style_rule(widget, "main", "focused", {"outline_width": 3, "outline_color": color, "outline_opa": 255})


def apply_theme_to_widget(
    widget: dict[str, Any],
    theme: LvglThemePreset,
    *,
    screen_width: int = 0,
) -> None:
    """Apply an LVGL theme preset onto a single widget using standard DSL fields."""
    wtype = str(widget.get("type") or "")
    if is_focusable(widget):
        apply_focus_ring(widget, theme.accent)
    if wtype in {"image", "component", "keyboard"}:
        return
    if wtype == "container" and widget.get("native_mp4"):
        return

    style = dict(widget.get("style") or {})
    if wtype == "label":
        style["text_color"] = theme.text
    elif wtype == "button":
        style["bg_color"] = theme.primary
        style["text_color"] = theme.on_primary
        style["radius"] = theme.button_radius
        style["border_width"] = 0
    elif wtype in {"container", "custom_container"}:
        is_full_bleed_header = (
            widget.get("parent") is None
            and widget.get("x") == 0
            and widget.get("y") == 0
            and screen_width > 0
            and isinstance(widget.get("width"), (int, float))
            and int(widget.get("width")) >= screen_width
        )
        style["bg_color"] = theme.surface
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = 0 if is_full_bleed_header else theme.card_radius
    elif wtype == "slider":
        style["bg_color"] = theme.track
        style["indicator_color"] = theme.primary
        style["knob_color"] = theme.knob
    elif wtype == "bar":
        style["bg_color"] = theme.track
        style["indicator_color"] = theme.primary
    elif wtype == "arc":
        style["bg_color"] = theme.track
        style["indicator_color"] = theme.primary
        style["knob_color"] = theme.primary
        style["text_color"] = theme.text
    elif wtype == "switch":
        style["bg_color"] = theme.track
        style["knob_color"] = theme.knob
        style.pop("indicator_color", None)
        _upsert_style_rule(widget, "indicator", "checked", {"bg_color": theme.primary})
    elif wtype == "checkbox":
        style["text_color"] = theme.text
        _upsert_style_rule(widget, "indicator", "default", {"bg_color": theme.surface, "border_color": theme.border})
        _upsert_style_rule(widget, "indicator", "checked", {"bg_color": theme.primary, "border_color": theme.primary})
    elif wtype in {"dropdown", "textarea"}:
        style["bg_color"] = theme.surface
        style["text_color"] = theme.text
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = theme.input_radius
    elif wtype == "roller":
        style["bg_color"] = theme.surface
        style["text_color"] = theme.text
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = theme.input_radius
        _upsert_style_rule(widget, "selected", "default", {"bg_color": theme.primary, "text_color": theme.on_primary})
    elif wtype == "chart":
        style["bg_color"] = theme.surface
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = theme.card_radius
        style["indicator_color"] = theme.primary
    elif wtype == "table":
        style["bg_color"] = theme.surface
        style["text_color"] = theme.text
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = theme.card_radius
        _upsert_style_rule(
            widget, "items", "default",
            {"bg_color": theme.surface, "text_color": theme.text, "border_color": theme.border},
        )
    elif wtype in {"list", "tabview", "tileview"}:
        style["bg_color"] = theme.surface
        style["text_color"] = theme.text
        style["border_color"] = theme.border
        style["border_width"] = 1
        style["radius"] = theme.card_radius
    elif wtype in {"scale", "meter"}:
        style["text_color"] = theme.text
        style["indicator_color"] = theme.primary
    elif wtype == "spinner":
        style["bg_color"] = theme.track
        style["indicator_color"] = theme.primary
    elif wtype == "led":
        style["bg_color"] = theme.accent
    else:
        return

    widget["style"] = style


_MISSING = object()


def _style_leaves(widget: dict[str, Any]) -> dict[tuple[str, ...], Any]:
    """Flatten a widget's base style and state/part rules into comparable leaves."""
    leaves: dict[tuple[str, ...], Any] = {}
    style = widget.get("style")
    if isinstance(style, dict):
        for key, value in style.items():
            leaves[("style", key)] = value
    rules = widget.get("styles")
    if isinstance(rules, list):
        for entry in rules:
            if isinstance(entry, dict) and isinstance(entry.get("props"), dict):
                part, state = str(entry.get("part", "main")), str(entry.get("state", "default"))
                for key, value in entry["props"].items():
                    leaves[("rule", part, state, key)] = value
    return leaves


def _themed_copy(widget: dict[str, Any], theme: LvglThemePreset, screen_width: int) -> dict[str, Any]:
    themed = copy.deepcopy(widget)
    apply_theme_to_widget(themed, theme, screen_width=screen_width)
    return themed


def apply_theme_keeping_edits(
    widget: dict[str, Any],
    theme: LvglThemePreset,
    known_themes: list[LvglThemePreset],
    *,
    screen_width: int = 0,
) -> bool:
    """Apply ``theme`` but keep the style values the user set by hand.

    A value is theme-owned when it is unset or equals what one of
    ``known_themes`` would write for this widget; such values follow the new
    theme. Anything else is a manual edit (a red alarm button, say) and
    survives. Returns True when at least one manual value was kept.
    """
    before = _style_leaves(widget)
    themed = _themed_copy(widget, theme, screen_width)
    wanted = _style_leaves(themed)
    changing = [leaf for leaf, value in before.items() if wanted.get(leaf, _MISSING) != value]
    kept = False
    if changing:
        owned: dict[tuple[str, ...], list[Any]] = {leaf: [] for leaf in changing}
        for known in known_themes:
            leaves = _style_leaves(_themed_copy(widget, known, screen_width))
            for leaf in changing:
                if leaf in leaves:
                    owned[leaf].append(leaves[leaf])
        for leaf in changing:
            if before[leaf] in owned[leaf]:
                continue
            kept = True
            if leaf[0] == "style":
                themed.setdefault("style", {})[leaf[1]] = before[leaf]
            else:
                _upsert_style_rule(themed, leaf[1], leaf[2], {leaf[3]: before[leaf]})
    widget.clear()
    widget.update(themed)
    return kept


def _known_themes(spec: dict[str, Any]) -> list[LvglThemePreset]:
    """Every theme whose values may currently be in the project: the presets and its custom theme."""
    return [*LVGL_THEME_PRESETS, resolve_project_theme(spec)]


def _restyle(widget, theme, known, keep_edits, kept, screen_width) -> None:
    if not keep_edits:
        apply_theme_to_widget(widget, theme, screen_width=screen_width)
    elif apply_theme_keeping_edits(widget, theme, known, screen_width=screen_width) and kept is not None:
        kept.append(str(widget.get("id") or ""))


def apply_theme_to_spec(
    spec: dict[str, Any],
    theme_id: str,
    *,
    scope: str = "page",
    page_name: str | None = None,
    keep_edits: bool = True,
    kept: list[str] | None = None,
) -> tuple[LvglThemePreset, int, int]:
    """Mutate a project spec in-place to apply a theme to the current page or all pages.

    With ``keep_edits`` manual style values survive (see ``apply_theme_keeping_edits``)
    and the ids of widgets that kept one are appended to ``kept``.
    Returns ``(theme, pages_updated, widgets_updated)``.
    """
    theme = get_theme_preset(theme_id)
    if theme is None:
        raise ValueError(f"未知 LVGL 主题预设: {theme_id}")
    if scope not in {"page", "project"}:
        raise ValueError(f"不支持的主题作用域: {scope}")
    screen = spec.setdefault("screen", {"width": 320, "height": 240})
    screen_width = int(screen.get("width") or 320)
    known = _known_themes(spec) if keep_edits else []  # before the spec's own theme changes
    pages = spec.get("pages") if isinstance(spec.get("pages"), list) else None
    pages_updated = 0
    widgets_updated = 0

    if pages is not None:
        wanted = str(page_name or spec.get("initial_page") or "")
        targets = pages if scope == "project" else [
            page for page in pages if isinstance(page, dict) and str(page.get("name") or "") == wanted
        ]
        if not targets and pages:
            targets = [pages[0]]
        if scope == "project":
            spec["theme"] = theme.id
            screen["bg_color"] = theme.screen_bg
        for page in targets:
            if not isinstance(page, dict):
                continue
            page["theme"] = theme.id
            page_style = dict(page.get("style") or {})
            page_style["bg_color"] = theme.screen_bg
            page["style"] = page_style
            pages_updated += 1
            for widget in page.get("widgets") or []:
                if isinstance(widget, dict):
                    _restyle(widget, theme, known, keep_edits, kept, screen_width)
                    widgets_updated += 1
    else:
        spec["theme"] = theme.id
        screen["bg_color"] = theme.screen_bg
        pages_updated = 1
        for widget in spec.get("widgets") or []:
            if isinstance(widget, dict):
                _restyle(widget, theme, known, keep_edits, kept, screen_width)
                widgets_updated += 1

    return theme, pages_updated, widgets_updated


def _alloc_id(prefix: str, used: set[str]) -> str:
    candidate = prefix
    index = 1
    while candidate in used:
        index += 1
        candidate = f"{prefix}_{index}"
    used.add(candidate)
    return candidate


def build_composite_template(
    template_id: str,
    existing_ids: set[str],
    screen_width: int,
    screen_height: int,
    *,
    parent: str | None = None,
    parent_width: int | None = None,
    parent_height: int | None = None,
    theme_id: str | None = None,
    offset_index: int = 0,
) -> tuple[str, list[dict[str, Any]]]:
    """Build a ready-to-insert composite widget group with unique IDs and theme styling."""
    if template_id not in TEMPLATE_BY_ID:
        raise ValueError(f"未知组合模板: {template_id}")

    theme = get_theme_preset(theme_id) or THEME_BY_ID["lvgl9_light"]
    host_w = max(120, int(parent_width if parent and parent_width else screen_width))
    host_h = max(80, int(parent_height if parent and parent_height else screen_height))
    used = set(existing_ids)
    shift_x = (offset_index % 3) * 10
    shift_y = (offset_index % 4) * 14

    widgets: list[dict[str, Any]] = []

    if template_id == "top_nav":
        root_id = _alloc_id("top_nav", used)
        bar_w = host_w if not parent else max(160, host_w - 16)
        bar_h = 44
        x = 0 if not parent else 8
        y = 0 if not parent else 8
        btn_w = min(68, max(52, bar_w // 5))
        title_w = max(80, bar_w - btn_w * 2 - 28)
        root: dict[str, Any] = {
            "id": root_id, "type": "container",
            "x": x, "y": y, "width": bar_w, "height": bar_h,
            "style": {
                "bg_color": theme.surface,
                "border_color": theme.border,
                "border_width": 1,
                "radius": 0 if not parent else theme.card_radius,
            },
        }
        if parent:
            root["parent"] = parent
        back_id = _alloc_id(f"{root_id}_back", used)
        title_id = _alloc_id(f"{root_id}_title", used)
        action_id = _alloc_id(f"{root_id}_action", used)
        widgets = [
            root,
            {
                "id": back_id, "type": "button", "parent": root_id, "text": "返回",
                "x": 8, "y": 7, "width": btn_w, "height": 30,
                "style": {
                    "bg_color": theme.surface_alt,
                    "text_color": theme.text,
                    "border_color": theme.border,
                    "border_width": 1,
                    "radius": theme.button_radius,
                    "font_size": 12,
                },
            },
            {
                "id": title_id, "type": "label", "parent": root_id, "text": "系统总览",
                "x": btn_w + 14, "y": 11, "width": title_w, "height": 22,
                "style": {"text_color": theme.text, "font_size": 16, "text_align": "center"},
            },
            {
                "id": action_id, "type": "button", "parent": root_id, "text": "设置",
                "x": bar_w - btn_w - 8, "y": 7, "width": btn_w, "height": 30,
                "style": {
                    "bg_color": theme.primary,
                    "text_color": theme.on_primary,
                    "border_width": 0,
                    "radius": theme.button_radius,
                    "font_size": 12,
                },
            },
        ]
    elif template_id == "data_card":
        root_id = _alloc_id("data_card", used)
        card_w = min(200, max(156, host_w - 24))
        card_h = 104
        x = min(16 + shift_x, max(0, host_w - card_w))
        y = min(56 + shift_y, max(0, host_h - card_h))
        root = {
            "id": root_id, "type": "container",
            "x": x, "y": y, "width": card_w, "height": card_h,
            "style": {
                "bg_color": theme.surface,
                "border_color": theme.border,
                "border_width": 1,
                "radius": theme.card_radius,
            },
        }
        if parent:
            root["parent"] = parent
        title_id = _alloc_id(f"{root_id}_title", used)
        led_id = _alloc_id(f"{root_id}_status", used)
        value_id = _alloc_id(f"{root_id}_value", used)
        bar_id = _alloc_id(f"{root_id}_bar", used)
        widgets = [
            root,
            {
                "id": title_id, "type": "label", "parent": root_id, "text": "当前温度",
                "x": 14, "y": 12, "width": card_w - 48, "height": 18,
                "style": {"text_color": theme.text_muted, "font_size": 12},
            },
            {
                "id": led_id, "type": "led", "parent": root_id, "checked": True,
                "x": card_w - 28, "y": 13, "width": 14, "height": 14,
                "style": {"bg_color": theme.accent},
            },
            {
                "id": value_id, "type": "label", "parent": root_id, "text": "26.5 °C",
                "x": 14, "y": 36, "width": card_w - 28, "height": 30,
                "style": {"text_color": theme.text, "font_size": 24},
            },
            {
                "id": bar_id, "type": "bar", "parent": root_id,
                "x": 14, "y": 78, "width": card_w - 28, "height": 10,
                "min_value": 0, "max_value": 100, "value": 68,
                "style": {"bg_color": theme.track, "indicator_color": theme.primary, "radius": 5},
            },
        ]
    elif template_id == "slider_row":
        root_id = _alloc_id("slider_row", used)
        row_w = min(288, max(196, host_w - 24))
        row_h = 68
        x = min(16 + shift_x, max(0, host_w - row_w))
        y = min(56 + shift_y, max(0, host_h - row_h))
        root = {
            "id": root_id, "type": "container",
            "x": x, "y": y, "width": row_w, "height": row_h,
            "style": {
                "bg_color": theme.surface,
                "border_color": theme.border,
                "border_width": 1,
                "radius": theme.card_radius,
            },
        }
        if parent:
            root["parent"] = parent
        name_id = _alloc_id(f"{root_id}_label", used)
        val_id = _alloc_id(f"{root_id}_value", used)
        slider_id = _alloc_id(f"{root_id}_slider", used)
        widgets = [
            root,
            {
                "id": name_id, "type": "label", "parent": root_id, "text": "屏幕亮度",
                "x": 14, "y": 11, "width": row_w - 84, "height": 20,
                "style": {"text_color": theme.text, "font_size": 14},
            },
            {
                "id": val_id, "type": "label", "parent": root_id, "text": "72%",
                "x": row_w - 64, "y": 11, "width": 50, "height": 20,
                "style": {"text_color": theme.primary, "font_size": 14, "text_align": "right"},
            },
            {
                "id": slider_id, "type": "slider", "parent": root_id,
                "x": 16, "y": 42, "width": row_w - 32, "height": 10,
                "min_value": 0, "max_value": 100, "value": 72,
                "style": {"bg_color": theme.track, "indicator_color": theme.primary, "knob_color": theme.knob},
            },
        ]
    else:  # switch_row
        root_id = _alloc_id("switch_row", used)
        row_w = min(288, max(196, host_w - 24))
        row_h = 56
        x = min(16 + shift_x, max(0, host_w - row_w))
        y = min(56 + shift_y, max(0, host_h - row_h))
        root = {
            "id": root_id, "type": "container",
            "x": x, "y": y, "width": row_w, "height": row_h,
            "style": {
                "bg_color": theme.surface,
                "border_color": theme.border,
                "border_width": 1,
                "radius": theme.card_radius,
            },
        }
        if parent:
            root["parent"] = parent
        name_id = _alloc_id(f"{root_id}_label", used)
        sub_id = _alloc_id(f"{root_id}_desc", used)
        sw_id = _alloc_id(f"{root_id}_switch", used)
        widgets = [
            root,
            {
                "id": name_id, "type": "label", "parent": root_id, "text": "自动背光",
                "x": 14, "y": 9, "width": row_w - 86, "height": 20,
                "style": {"text_color": theme.text, "font_size": 14},
            },
            {
                "id": sub_id, "type": "label", "parent": root_id, "text": "按环境光自动调节",
                "x": 14, "y": 31, "width": row_w - 86, "height": 16,
                "style": {"text_color": theme.text_muted, "font_size": 12},
            },
            {
                "id": sw_id, "type": "switch", "parent": root_id, "checked": True,
                "x": row_w - 64, "y": 15, "width": 50, "height": 26,
                "style": {"bg_color": theme.track, "knob_color": theme.knob},
                "styles": [{"part": "indicator", "state": "checked", "props": {"bg_color": theme.primary}}],
            },
        ]

    return root_id, copy.deepcopy(widgets)


_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
CUSTOM_THEME_COLOR_FIELDS = (
    "screen_bg", "surface", "surface_alt", "border", "text", "text_muted",
    "primary", "on_primary", "accent", "track", "knob",
)
CUSTOM_THEME_RADIUS_FIELDS = ("card_radius", "button_radius", "input_radius")


def _valid_hex(value: Any, fallback: str) -> str:
    raw = str(value or "").strip()
    if _HEX_COLOR_RE.fullmatch(raw):
        return raw.upper()
    return fallback


def _valid_radius(value: Any, fallback: int) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(0, min(32, n))


def resolve_project_theme(spec: dict[str, Any]) -> LvglThemePreset:
    """Resolve the active theme preset for a project, including custom_theme overrides."""
    base_id = active_theme_id(spec) or "lvgl9_light"
    try:
        base = get_theme_preset(base_id)
    except ValueError:
        base = get_theme_preset("lvgl9_light")
    custom = spec.get("custom_theme")
    if isinstance(custom, dict) and custom:
        return build_custom_theme_preset(custom, base_theme_id=base.id)
    return base


def build_custom_theme_preset(tokens: dict[str, Any], *, base_theme_id: str | None = None) -> LvglThemePreset:
    """Construct a validated custom LvglThemePreset from partial or full token overrides."""
    base_key = str(base_theme_id or tokens.get("base_theme") or "lvgl9_light")
    try:
        base = get_theme_preset(base_key)
    except ValueError:
        base = get_theme_preset("lvgl9_light")
    mode = str(tokens.get("mode") or base.mode).strip().lower()
    if mode not in ("light", "dark"):
        mode = base.mode
    name = str(tokens.get("name") or "自定义品牌主题").strip()[:48] or "自定义品牌主题"
    return LvglThemePreset(
        id="custom",
        name=name,
        summary="用户自定义品牌色板与圆角阶梯",
        mode=mode,
        screen_bg=_valid_hex(tokens.get("screen_bg"), base.screen_bg),
        surface=_valid_hex(tokens.get("surface"), base.surface),
        surface_alt=_valid_hex(tokens.get("surface_alt"), base.surface_alt),
        border=_valid_hex(tokens.get("border"), base.border),
        text=_valid_hex(tokens.get("text"), base.text),
        text_muted=_valid_hex(tokens.get("text_muted"), base.text_muted),
        primary=_valid_hex(tokens.get("primary"), base.primary),
        on_primary=_valid_hex(tokens.get("on_primary"), base.on_primary),
        accent=_valid_hex(tokens.get("accent"), base.accent),
        track=_valid_hex(tokens.get("track"), base.track),
        knob=_valid_hex(tokens.get("knob"), base.knob),
        card_radius=_valid_radius(tokens.get("card_radius"), base.card_radius),
        button_radius=_valid_radius(tokens.get("button_radius"), base.button_radius),
        input_radius=_valid_radius(tokens.get("input_radius"), base.input_radius),
    )


def theme_tokens_dict(theme: LvglThemePreset) -> dict[str, Any]:
    return {
        "id": theme.id,
        "name": theme.name,
        "mode": theme.mode,
        "screen_bg": theme.screen_bg,
        "surface": theme.surface,
        "surface_alt": theme.surface_alt,
        "border": theme.border,
        "text": theme.text,
        "text_muted": theme.text_muted,
        "primary": theme.primary,
        "on_primary": theme.on_primary,
        "accent": theme.accent,
        "track": theme.track,
        "knob": theme.knob,
        "card_radius": theme.card_radius,
        "button_radius": theme.button_radius,
        "input_radius": theme.input_radius,
    }


def toggle_theme_polarity(spec: dict[str, Any]) -> LvglThemePreset:
    """Flip current theme between light and dark surfaces while preserving brand primary/accent & radii."""
    cur = resolve_project_theme(spec)
    target_mode = "light" if cur.mode == "dark" else "dark"
    if target_mode == "dark":
        return LvglThemePreset(
            id="custom",
            name=f"{cur.name.replace('（浅色）', '').replace('（深色）', '')}（深色）",
            summary="深色夜间皮肤（保留品牌主色与圆角）",
            mode="dark",
            screen_bg="#0F141B",
            surface="#18202B",
            surface_alt="#222C3A",
            border="#313E50",
            text="#E8EEF5",
            text_muted="#96A5B8",
            primary=cur.primary,
            on_primary="#FFFFFF",
            accent=cur.accent,
            track="#2A3646",
            knob="#F1F5F9",
            card_radius=cur.card_radius,
            button_radius=cur.button_radius,
            input_radius=cur.input_radius,
        )
    return LvglThemePreset(
        id="custom",
        name=f"{cur.name.replace('（浅色）', '').replace('（深色）', '')}（浅色）",
        summary="浅色日间皮肤（保留品牌主色与圆角）",
        mode="light",
        screen_bg="#F4F6F9",
        surface="#FFFFFF",
        surface_alt="#EEF2F7",
        border="#D8E0EA",
        text="#1F2937",
        text_muted="#5B6778",
        primary=cur.primary,
        on_primary="#FFFFFF",
        accent=cur.accent,
        track="#DCE4EE",
        knob="#FFFFFF",
        card_radius=cur.card_radius,
        button_radius=cur.button_radius,
        input_radius=cur.input_radius,
    )


def export_theme_document(spec: dict[str, Any]) -> dict[str, Any]:
    """Serialize the project's active theme into a portable .lvgltheme.json document."""
    theme = resolve_project_theme(spec)
    return {
        "schema": 1,
        "format": "lvgl-theme",
        "name": theme.name,
        "mode": theme.mode,
        "tokens": theme_tokens_dict(theme),
    }


def parse_theme_document(doc: dict[str, Any]) -> LvglThemePreset:
    """Validate and parse a .lvgltheme.json document into an LvglThemePreset."""
    if not isinstance(doc, dict):
        raise ValueError("主题文件格式无效：必须是 JSON 对象")
    if doc.get("format") not in (None, "lvgl-theme"):
        raise ValueError(f"不支持的主题文件格式：{doc.get('format')!r}")
    tokens = doc.get("tokens") if isinstance(doc.get("tokens"), dict) else doc
    merged = {**tokens}
    if doc.get("name") and not merged.get("name"):
        merged["name"] = doc["name"]
    if doc.get("mode") and not merged.get("mode"):
        merged["mode"] = doc["mode"]
    return build_custom_theme_preset(merged)


def apply_custom_theme_to_spec(
    spec: dict[str, Any],
    theme: LvglThemePreset,
    *,
    scope: str = "project",
    page_name: str | None = None,
    keep_edits: bool = True,
    kept: list[str] | None = None,
) -> tuple[LvglThemePreset, int, int]:
    """Apply a custom LvglThemePreset to current page or full project, persisting custom_theme.

    ``keep_edits`` and ``kept`` work as in ``apply_theme_to_spec``.
    """
    screen = spec.setdefault("screen", {"width": 320, "height": 240})
    screen_width = int(screen.get("width") or 320)
    known = _known_themes(spec) if keep_edits else []  # before custom_theme is replaced
    if scope == "project":
        screen["bg_color"] = theme.screen_bg
    spec["theme"] = theme.id
    spec["custom_theme"] = theme_tokens_dict(theme)
    pages_updated = 0
    widgets_updated = 0
    for page in spec.get("pages") or []:
        if not isinstance(page, dict):
            continue
        if scope != "project" and page_name and page.get("name") != page_name:
            continue
        pages_updated += 1
        page.setdefault("style", {})["bg_color"] = theme.screen_bg
        for widget in page.get("widgets") or []:
            if isinstance(widget, dict):
                _restyle(widget, theme, known, keep_edits, kept, screen_width)
                widgets_updated += 1
    if scope == "project":
        for component in spec.get("components") or []:
            if not isinstance(component, dict):
                continue
            for widget in component.get("widgets") or []:
                if isinstance(widget, dict):
                    _restyle(widget, theme, known, keep_edits, kept, screen_width)
                    widgets_updated += 1
    return theme, pages_updated, widgets_updated
