#!/usr/bin/env python3
"""Small Tkinter desktop front end for ui_productivity.py (stdlib only)."""
from __future__ import annotations

import copy
import ctypes
import difflib
import hashlib
import json
import logging
import math
import mmap
import os
import re
import queue
import struct
import unicodedata
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

from ui_productivity import CONTAINER_TYPES, descendant_ids, generate, is_project_spec, lvgl_code, normalize_project, ordered_widgets, project_font_sizes, resource_estimate, validate_spec, verify_source, widget_abs_xy, widget_parent_id, widgets_by_id
from lvgl_simulator import (
    DEFAULT_PREVIEW_BACKEND, LIVE_GEOMETRY_FIELDS, LVGL9_SIMULATOR_TAG, OperationCancelled, PREVIEW_BACKEND_SDL,
    PREVIEW_BACKEND_WINDOWS, SDL2_RUNTIME, SimulatorProject, application_directory, configure_and_build, create_project,
    dsl_ipc_fingerprint, find_embedded_runtime, find_executable, generate_project_font, live_hot_fields_for,
    lvgl_structure_key, normalize_preview_backend, prepare_embedded_runtime, prepare_sdl2_runtime,
    preflight as simulator_preflight, project_text, runtime_profile_at,
)
from lvgl_assets import convert_image_to_lvgl, image_symbol
from run_pipeline import RunController, RunRequest, RunStage
from canvas_bridge import CanvasBridge, CanvasState
from dsl_patch import apply_ops
from canvas_scene import build_scene
from webview2_embed import WebView2Host, repair_webview2

try:
    from PIL import Image, ImageChops, ImageDraw, ImageGrab, ImageSequence, ImageTk
except ImportError:  # Optional preview enhancement; generated code stays dependency-free.
    Image = None
    ImageChops = None
    ImageDraw = None
    ImageGrab = None
    ImageSequence = None
    ImageTk = None


EXAMPLE = Path(__file__).parent / "examples" / "dashboard.json"
CONTROL_GALLERY_EXAMPLE = Path(__file__).parent / "examples" / "lvgl_control_gallery.json"
IMAGE_DIR = Path(__file__).parent / "images"
LVGL_ASSET_DIR = Path(__file__).parent / "lvgl_assets"
LOG_PATH = Path(__file__).parent / "ui_productivity_gui.log"
SETTINGS_PATH = Path(__file__).parent / "ui_productivity_settings.json"
SESSION_PATH = Path(__file__).parent / ".ui_productivity_session.json"
COMPONENT_LIBRARY_PATH = Path(__file__).parent / "component_library.json"
EMBEDDED_FONT_PATH = application_directory() / "fonts" / "SourceHanSansSC-Regular.otf"

LANGUAGE_PAIRS = {
    "打开 DSL": "Open DSL", "打开": "Open", "添加图片": "Add Image", "重命名图片": "Rename Image", "加载示例": "Load Example",
    "校验": "Validate", "生成文件": "Generate", "保存 DSL": "Save DSL", "屏幕": "Screen", "渲染": "Render", "自动预览": "Auto Preview",
    "模式:": "Mode:", "语言:": "Language:", "版本:": "Version:", "设计模式": "Design", "运行模式": "Run",
    "DSL JSON": "DSL JSON", "原生代码预览": "Native Code Preview",
    "页面": "Pages", "控件": "Widgets", "提示": "Help", "功能提示": "Help", "页面管理": "Page Management",
    "新建": "New", "复制": "Duplicate", "重命名": "Rename", "删除": "Delete", "设为初始": "Set Initial",
    "添加控件:": "Add widget:", "文本": "Label", "按钮": "Button", "滑块": "Slider", "容器": "Container",
    "控件列表": "Widget List", "选中控件属性": "Selected Widget Properties", "点击动作": "Click Action",
    "目标页面": "Target Page", "无": "None", "跳转页面": "Navigate", "返回上一页": "Back",
    "应用属性": "Apply Properties", "屏幕渲染": "UI Preview",
    "原生代码": "Native Code", "运行日志": "Runtime Log", "就绪": "Ready", "(初始)": "(initial)",
    "生成结果": "Generation Results", "生成 Diff": "Generation Diff",
    "网格": "Grid", "交付": "Delivery", "导航": "Navigation", "资源": "Resources", "组件库": "Component Library", "问题": "Issues",
    "刷新结果": "Refresh Results", "打开目录": "Open Folder", "刷新导航图": "Refresh Navigation", "刷新资源": "Refresh Resources", "刷新问题": "Refresh Issues",
    "收藏已声明组件": "Save Declared Component", "加入项目": "Add to Project", "页面模板:": "Page Templates:",
    "文件": "File", "项目": "Project", "设计": "Design", "工程": "Project", "交付": "Delivery", "资源": "Resources", "诊断": "Diagnostics",
    "工作区": "Workspace", "高级": "Advanced", "保存": "Save", "打开": "Open", "日志": "Log",
    "添加": "Add", "属性": "Properties", "名称": "Name", "未保存": "Unsaved", "已保存": "Saved",
    "浏览…": "Browse…", "点击画布或左侧列表选择控件": "Click the canvas or widget list to select",
    "适应": "Fit", "实际大小": "100%", "1:1": "1:1", "运行": "Run", "编号": "ID", "类型": "Type",
    "父容器": "Parent", "（页面）": "(Page)", "置于顶层": "Bring to Front", "置于底层": "Send to Back",
    "可滚动": "Scrollable", "关闭": "Off", "开启": "On",
    "从顶栏点类型，再点画布放置": "Click a type in the toolbar, then click the canvas",
    "文字": "Text", "图片": "Image", "组件": "Component", "宽": "W", "高": "H", "对齐 ▾": "Align ▾",
    "相对": "Relative", "偏移": "Offset", "应用对齐": "Align",
    "左对齐": "Align Left", "右对齐": "Align Right", "顶对齐": "Align Top", "底对齐": "Align Bottom",
    "放到左侧": "Place Left", "放到右侧": "Place Right", "放到上方": "Place Above", "放到下方": "Place Below",
    "屏幕": "Screen",
    "最小值": "Min", "最大值": "Max", "当前值": "Value", "选中控件": "Selected", "缩放方式": "Scale",
    "包含": "Contain", "铺满": "Stretch", "裁切": "Cover", "居中": "Center",
    "背景色": "Fill", "文字色": "Text Color", "边框色": "Border Color", "边框宽度": "Border Width",
    "圆角半径": "Radius", "不透明度（0–255）": "Opacity (0–255)", "内边距": "Padding",
    "字号": "Font Size",
    "滑块进度色": "Slider Fill", "滑块旋钮色": "Knob Color",

    "标准流程：": "Workflow:", "验证 LVGL / 运行模拟器": "Validate LVGL / Run Simulator", "一键运行": "Build & Run", "仅构建": "Build Only", "停止": "Stop", "更多 ▾": "More ▾",
    "预检": "Preflight", "检查内置环境": "Check Runtime", "修复内置环境": "Repair Runtime", "修复 WebView2": "Repair WebView2", "配置模拟器": "Simulator Settings", "打开工程目录": "Open Project Folder", "查看差异检查": "View Diff Check",
    "属性": "Properties", "样式": "Style", "行为": "Behavior", "应用全部属性": "Apply All Properties",
    "预览与代码": "Preview & Code", "预览布局:": "Layout:", "放大预览": "Preview", "放大代码": "Code", "双窗口": "Split",
    "自动重建": "Auto Rebuild (LVGL only)", "布局辅助": "Layout Assist", "布局视图": "Layout View", "等待 LVGL": "Waiting LVGL", "LVGL 同步中": "LVGL Syncing", "LVGL 实时": "LVGL Live",
    "预览过期": "Preview Stale", "正在重建": "Rebuilding", "预览失败": "Preview Failed", "已停止": "Stopped",
    "即时预览就绪": "Instant Ready", "即时预览加载中": "Instant Loading", "即时预览内核不可用": "Instant Kernel Unavailable",
    "打开设备窗口": "Open Device Window", "重试当前版本": "Retry Current", "切换 Windows 兼容后端": "Switch Windows Backend",
    "LVGL Simulator": "LVGL Simulator", "差异检查": "Diff Check", "主预览": "Main Preview", "显示": "View", "即时画布": "Instant Canvas",
    "主预览：即时画布 ▾": "Main: Instant Canvas ▾", "主预览：LVGL Simulator ▾": "Main: LVGL Simulator ▾", "显示：布局视图 ▾": "View: Layout ▾", "显示：差异检查 ▾": "View: Diff Check ▾",
    "画布": "Canvas", "设备": "Device", "叠加对比": "Overlay",
    "主页": "Home", "设置": "Settings", "列表": "List", "弹窗": "Dialog", "对齐与分布": "Align & Distribute",
    "左": "Left", "右": "Right", "上": "Top", "下": "Bottom", "水平居中": "Center H", "垂直居中": "Center V", "水平等距": "Space H", "垂直等距": "Space V",
    "文本标签": "Text label", "按钮": "Button", "滑块": "Slider", "图片（需 asset）": "Image (needs asset)",
    "普通容器": "Container", "自定义代码防区": "Custom code zone", "已声明组件（需 component）": "Declared component (needs component)",
}

# Editable combobox presets: users can pick a common value or type any valid
# LVGL value directly. Chinese descriptions keep the property panel approachable
# without hiding the DSL field names used by generated code.
STYLE_PROPERTY_LABELS = {
    "bg_color": "背景色",
    "text_color": "文字色",
    "font_size": "字号",
    "border_color": "边框色",
    "border_width": "边框宽度",
    "radius": "圆角半径",
    "opa": "不透明度（0–255）",
    "pad_all": "内边距",
    "indicator_color": "滑块进度色",
    "knob_color": "滑块旋钮色",
}

PAGE_PARENT_LABEL = "（页面）"

PROPERTY_FIELD_LABELS = {
    "id": "编号",
    "type": "类型",
    "parent": "父容器",
    "x": "X",
    "y": "Y",
    "width": "宽",
    "height": "高",
    "text": "文字",
    "asset": "图片",
    "component": "组件",
    "min_value": "最小值",
    "max_value": "最大值",
    "value": "当前值",
    "image_align": "缩放方式",
    "scrollable": "可滚动",
}

WIDGET_TYPE_LABELS = {
    "label": "文本",
    "button": "按钮",
    "slider": "滑块",
    "image": "图片",
    "container": "容器",
    "custom_container": "自定义容器",
    "component": "组件",
    "switch": "开关", "checkbox": "复选框", "bar": "进度条", "arc": "圆弧",
    "dropdown": "下拉框", "roller": "滚轮", "textarea": "文本输入", "keyboard": "键盘",
    "list": "列表", "table": "表格", "tabview": "标签页", "tileview": "平铺页",
    "chart": "图表", "scale": "刻度", "meter": "仪表", "spinner": "加载", "led": "指示灯",
}

IMAGE_ALIGN_CHOICES = (("contain", "包含"), ("stretch", "铺满"), ("cover", "裁切"), ("center", "居中"))
SCROLLABLE_CHOICES = (("off", "关闭"), ("on", "开启"))
ALIGN_MODE_CHOICES = (
    ("outside_right", "放到右侧"),
    ("outside_left", "放到左侧"),
    ("outside_bottom", "放到下方"),
    ("outside_top", "放到上方"),
    ("left", "左对齐"),
    ("hcenter", "水平居中"),
    ("right", "右对齐"),
    ("top", "顶对齐"),
    ("vcenter", "垂直居中"),
    ("bottom", "底对齐"),
    ("hspace", "水平等距"),
    ("vspace", "垂直等距"),
)
COLOR_STYLE_KEYS = ("bg_color", "text_color", "border_color", "indicator_color", "knob_color")

STYLE_VALUE_PRESETS = {
    "bg_color": ("#FFFFFF", "#F3F5F7", "#3478C9", "#2196F3", "#20252B", "#000000"),
    "text_color": ("#20252B", "#303943", "#FFFFFF", "#3478C9", "#000000"),
    "font_size": ("12", "14", "16", "18", "20", "24", "28", "32"),
    "border_color": ("#D7DEE9", "#8B96A3", "#3478C9", "#303943", "#FFFFFF"),
    "border_width": ("0", "1", "2", "3", "4"),
    "radius": ("0", "4", "8", "12", "16", "999"),
    "opa": ("0", "64", "128", "192", "255"),
    "pad_all": ("0", "4", "8", "12", "16", "24"),
    "indicator_color": ("#3478C9", "#2196F3", "#52B788", "#F59E0B", "#E53935", "#D7DEE9"),
    "knob_color": ("#FFFFFF", "#3478C9", "#2196F3", "#20252B", "#D7DEE9"),
}


@dataclass
class PreviewSession:
    """Single source of truth for LVGL preview lifecycle.

    Device view always prefers the last valid real frame.  Layout wireframe is
    never an automatic fallback; it is only drawn in layout/compare modes.
    """

    state: str = "stopped"
    snapshot: object | None = None
    snapshot_key: str | None = None
    reference: object | None = None
    revision: int = 0
    reason: str = ""
    phase: str = ""
    dsl_stale: bool = False
    fingerprint: str = ""
    auto_retry_count: int = 0
    last_error: str = ""

    _ACTIVE = {"live", "stale", "rebuilding", "failed"}

    def _bump(self, state: str, reason: str = "", *, keep_frame: bool = True) -> int:
        self.revision += 1
        self.state = state
        self.reason = reason
        if not keep_frame:
            self.snapshot = None
            self.snapshot_key = None
        return self.revision

    def reset(self, reason: str = "") -> int:
        """Stop the session but keep the last valid frame for the device view."""
        self.dsl_stale = bool(self.snapshot is not None)
        self.phase = "stopped"
        return self._bump("stopped", reason, keep_frame=True)

    def begin_waiting(self, reference: object | None = None, reason: str = "启动模拟器") -> int:
        return self.begin_rebuild(reason, reference=reference)

    def begin_rebuild(self, reason: str, reference: object | None = None) -> int:
        if reference is not None:
            self.reference = reference
        self.dsl_stale = self.snapshot is not None
        self.phase = reason
        return self._bump("rebuilding", reason, keep_frame=True)

    def begin_sync(self, reason: str, reference: object | None = None) -> int:
        if reference is not None:
            self.reference = reference
        self.dsl_stale = True
        self.phase = reason
        state = "stale" if self.snapshot is not None else "rebuilding"
        return self._bump(state, reason, keep_frame=True)

    def mark_stale(self, reason: str) -> int:
        self.dsl_stale = True
        self.phase = reason
        if self.snapshot is None:
            return self._bump("rebuilding", reason, keep_frame=True)
        return self._bump("stale", reason, keep_frame=True)

    def accepts(self, revision: int) -> bool:
        return revision == self.revision and self.state in {"stale", "rebuilding"}

    def accept(self, revision: int, snapshot: object, snapshot_key: str) -> bool:
        if not self.accepts(revision):
            return False
        self.snapshot = snapshot
        self.snapshot_key = snapshot_key
        self.reference = None
        self.state = "live"
        self.reason = ""
        self.phase = ""
        self.dsl_stale = False
        self.last_error = ""
        return True

    def fail(self, revision: int, reason: str) -> bool:
        if revision != self.revision:
            return False
        self.last_error = reason
        self.phase = reason
        self.dsl_stale = True
        self._bump("failed", reason, keep_frame=True)
        return True

    def fail_current(self, reason: str) -> int:
        self.last_error = reason
        self.phase = reason
        self.dsl_stale = True
        return self._bump("failed", reason, keep_frame=True)

    def use_live_frame(self, snapshot_key: str, force_tk: bool = False) -> bool:
        if force_tk or self.snapshot is None:
            return False
        return self.state in self._ACTIVE | {"stopped"}

    def replace_live(self, snapshot: object) -> bool:
        if snapshot is None or self.state not in {"stale", "rebuilding", "live"}:
            return False
        self.snapshot = snapshot
        if self.state in {"stale", "rebuilding"}:
            self.state = "live"
            self.snapshot_key = self.snapshot_key or "lvgl-device"
            self.dsl_stale = False
            self.reason = ""
        return True

    def discard_blank_snapshot(self) -> bool:
        """Reject an empty capture without promoting the layout wireframe."""
        if self.snapshot is None:
            return False
        self.snapshot = None
        self.snapshot_key = None
        if self.state == "live":
            self.state = "rebuilding"
            self.phase = "等待有效画面"
        return True

    def note_fingerprint(self, fingerprint: str) -> None:
        if fingerprint != self.fingerprint:
            self.fingerprint = fingerprint
            self.auto_retry_count = 0

    def should_auto_retry(self, fingerprint: str) -> bool:
        """At most one automatic restart for the same DSL fingerprint."""
        if fingerprint != self.fingerprint:
            self.fingerprint = fingerprint
            self.auto_retry_count = 0
        if self.auto_retry_count >= 1:
            return False
        self.auto_retry_count += 1
        return True


def aligned_widget_xy(widget: dict, reference: dict, mode: str, offset_x: int = 0, offset_y: int = 0) -> tuple[int, int]:
    """Compute x/y as if calling lv_obj_align_to, then baking the result into absolute coords."""
    x, y = int(widget.get("x", 0)), int(widget.get("y", 0))
    width, height = int(widget.get("width", 0)), int(widget.get("height", 0))
    rx, ry = int(reference.get("x", 0)), int(reference.get("y", 0))
    rw, rh = int(reference.get("width", 0)), int(reference.get("height", 0))
    if mode == "left":
        x = rx
    elif mode == "hcenter":
        x = rx + (rw - width) // 2
    elif mode == "right":
        x = rx + rw - width
    elif mode == "top":
        y = ry
    elif mode == "vcenter":
        y = ry + (rh - height) // 2
    elif mode == "bottom":
        y = ry + rh - height
    elif mode == "outside_left":
        x = rx - width
    elif mode == "outside_right":
        x = rx + rw
    elif mode == "outside_top":
        y = ry - height
    elif mode == "outside_bottom":
        y = ry + rh
    return x + offset_x, y + offset_y


@dataclass
class ProjectDocument:
    """In-memory LVGL project. JSON text is a view, not the source of truth."""

    spec: dict
    json_error: str | None = None
    revision: int = 0

    def replace(self, spec: dict) -> dict:
        self.spec = spec
        self.json_error = None
        self.revision += 1
        return spec

    def apply_patch(self, operations: list[dict]) -> int:
        self.spec = apply_ops(self.spec, operations)
        self.json_error = None
        self.revision += 1
        return self.revision


def _empty_project() -> dict:
    return {
        "project": "project",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": []}],
    }


def localized_text(value: str, language: str) -> str:
    mapping = LANGUAGE_PAIRS if language == "English" else {english: chinese for chinese, english in LANGUAGE_PAIRS.items()}
    result = value
    for source, target in sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True):
        result = result.replace(source, target)
    return result


def load_embedded_preview_font(root: tk.Misc) -> str:
    """Register the bundled Source Han font privately for this GUI process."""
    fallback = "Microsoft YaHei UI"
    if os.name != "nt" or not EMBEDDED_FONT_PATH.is_file():
        return fallback
    try:
        # FR_PRIVATE keeps the font available only to this process and avoids
        # permanently installing anything on the user's Windows system.
        ctypes.windll.gdi32.AddFontResourceExW(str(EMBEDDED_FONT_PATH), 0x10, None)
        families = set(tkfont.families(root))
        for family in ("Source Han Sans SC", "Source Han Sans CN", "思源黑体"):
            if family in families:
                return family
    except (AttributeError, tk.TclError, OSError):
        pass
    return fallback


def configure_runtime_log() -> logging.Logger:
    """Start a fresh debug log for every GUI process."""
    logger = logging.getLogger("ui_productivity_gui")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    # Start each run cleanly.  Event de-duplication below protects the file
    # from high-frequency canvas/page notifications without Windows rename
    # races caused by a second development instance holding the old log.
    handler = logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    return logger


def english_asset_name(asset_name: str) -> str:
    """Return a deterministic ASCII filename while keeping its extension."""
    original = Path(asset_name).name
    suffix = Path(original).suffix.lower()
    stem = Path(original).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    ascii_stem = re.sub(r"[^A-Za-z0-9]+", "_", ascii_stem).strip("_").lower()
    if not ascii_stem:
        digest = hashlib.sha1(stem.encode("utf-8")).hexdigest()[:8]
        ascii_stem = f"image_{digest}"
    return ascii_stem + suffix


def add_image_widget(spec: dict, asset_name: str) -> dict:
    """Add a usable image widget to a spec without storing an absolute path."""
    stem = Path(asset_name).stem or "image"
    base_id = "image_" + "".join(char if char.isalnum() or char == "_" else "_" for char in stem)
    widget_id = base_id
    index = 2
    existing = {str(item.get("id")) for item in spec.get("widgets", [])}
    while widget_id in existing:
        widget_id = f"{base_id}_{index}"
        index += 1
    screen = spec.get("screen", {"width": 320, "height": 240})
    width, height = min(100, int(screen["width"])), min(80, int(screen["height"]))
    spec.setdefault("widgets", []).append({"id": widget_id, "type": "image", "asset": english_asset_name(asset_name), "x": 8, "y": 8, "width": width, "height": height})
    return spec


def rename_image_asset(spec: dict, old_asset: str, requested_name: str, image_dir: Path) -> str:
    """Rename an image file and update every matching DSL widget reference."""
    old_name = Path(old_asset).name
    requested = Path(requested_name).name
    if not requested:
        raise ValueError("新图片名称不能为空")
    if not Path(requested).suffix:
        requested += Path(old_name).suffix
    new_name = english_asset_name(requested)
    source = image_dir / old_name
    target = image_dir / new_name
    if not source.exists():
        raise FileNotFoundError(f"图片不存在: {source}")
    if source != target:
        if target.exists():
            raise FileExistsError(f"目标图片已存在: {target.name}")
        source.rename(target)
    for widget in spec.get("widgets", []):
        if widget.get("type") == "image" and Path(str(widget.get("asset", ""))).name == old_name:
            widget["asset"] = new_name
    return new_name


def analyze_project_issues(spec: dict, image_dir: Path = IMAGE_DIR) -> list[tuple[str, str]]:
    """Return non-destructive preflight findings as (level, message)."""
    findings: list[tuple[str, str]] = []
    try:
        validate_spec(spec)
    except ValueError as exc:
        return [("错误", str(exc))]
    project = normalize_project(spec)
    referenced_assets = set()
    connected_pages = {project["initial_page"]}
    def dimension(value: object, available: float) -> float | None:
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value.endswith("%"):
            try:
                return available * float(value[:-1]) / 100.0
            except ValueError:
                return None
        # LV_SIZE_CONTENT/auto is resolved by LVGL only after text and styles
        # are known; it cannot be meaningfully bounds-checked here.
        return None
    for page in project["pages"]:
        for widget in page.get("widgets", []):
            event = widget.get("events", {}).get("clicked", {})
            if isinstance(event, dict) and event.get("action") == "navigate":
                connected_pages.update({page["name"], event.get("page")})
            if widget.get("type") == "image":
                asset = str(widget.get("asset", ""))
                referenced_assets.add(Path(asset).name)
                if not (image_dir / Path(asset).name).exists():
                    findings.append(("警告", f"{page['name']}.{widget.get('id')}: 图片未在 images/ 中找到: {asset}"))
            screen_w, screen_h = float(project["screen"]["width"]), float(project["screen"]["height"])
            x, y = dimension(widget.get("x", 0), screen_w), dimension(widget.get("y", 0), screen_h)
            width, height = dimension(widget.get("width", 0), screen_w), dimension(widget.get("height", 0), screen_h)
            if x is not None and y is not None and width is not None and height is not None and (x < 0 or y < 0 or x + width > screen_w or y + height > screen_h):
                findings.append(("警告", f"{page['name']}.{widget.get('id')}: 控件超出屏幕边界"))
    for page in project["pages"]:
        if page["name"] not in connected_pages:
            findings.append(("提示", f"孤立页面: {page['name']}"))
    if image_dir.exists():
        for asset in sorted(path.name for path in image_dir.iterdir() if path.is_file()):
            if asset not in referenced_assets:
                findings.append(("提示", f"未使用资源: images/{asset}"))
    if not findings:
        findings.append(("通过", "未发现生成前问题"))
    return findings


class SidebarList(ttk.Frame):
    """Treeview with Listbox-like methods so the side panel can look less dated."""

    def __init__(self, parent, *, columns: tuple[str, ...] = (), headings: tuple[str, ...] = (), height: int = 6, selectmode: str = "browse") -> None:
        super().__init__(parent, style="Sidebar.TFrame")
        self._columns = columns
        show = "tree headings" if columns else "tree"
        self._tree = ttk.Treeview(self, columns=columns, show=show, height=height, selectmode=selectmode, style="Sidebar.Treeview")
        if not columns:
            self._tree.heading("#0", text="")
            self._tree.column("#0", stretch=True, width=160, minwidth=80, anchor="w")
        else:
            self._tree.heading("#0", text=headings[0] if headings else "")
            self._tree.column("#0", stretch=True, width=100, minwidth=56, anchor="w")
            for column, heading in zip(columns, headings[1:]):
                self._tree.heading(column, text=heading, anchor="w")
                self._tree.column(column, width=100, minwidth=56, stretch=True, anchor="w")
            self._tree.bind("<Configure>", self._balance_columns, add="+")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True, padx=(8, 2), pady=(6, 6))
        scroll.pack(side="right", fill="y", pady=(6, 6), padx=(0, 6))
        self._sync_depth = 0
        self._select_handler = None
        self._column_width = 0

    def _balance_columns(self, _event=None) -> None:
        if not self._columns:
            return
        width = int(self._tree.winfo_width())
        if width <= 1:
            return
        half = max(56, width // 2)
        if half == self._column_width:
            return
        self._column_width = half
        self._tree.column("#0", width=half, stretch=True)
        for column in self._columns:
            self._tree.column(column, width=half, stretch=True)

    def syncing(self):
        list_widget = self

        class _Guard:
            def __enter__(self):
                list_widget._sync_depth += 1
                return list_widget

            def __exit__(self, *_exc):
                list_widget._sync_depth = max(0, list_widget._sync_depth - 1)

        return _Guard()

    def _flatten_iids(self) -> list[str]:
        result: list[str] = []

        def walk(parent: str) -> None:
            for iid in self._tree.get_children(parent):
                result.append(iid)
                walk(iid)

        walk("")
        return result

    def insert(self, _index, text: str, values: tuple = (), tags: tuple = (), parent: str = "") -> str:
        with self.syncing():
            item = self._tree.insert(parent or "", "end", iid=text, text=text, values=values, tags=tags)
            if parent:
                self._tree.item(parent, open=True)
            return item

    def delete(self, first, last=None) -> None:
        with self.syncing():
            if first == 0 and last in {"end", None}:
                for iid in self._tree.get_children():
                    self._tree.delete(iid)
                return
            children = self._flatten_iids()
            self._tree.delete(children[int(first)])

    def selection_set(self, index) -> None:
        self.selection_set_indexes((int(index),))

    def selection_set_indexes(self, indexes) -> None:
        children = self._flatten_iids()
        iids = [children[int(index)] for index in indexes if 0 <= int(index) < len(children)]
        current = tuple(self._tree.selection())
        if tuple(iids) == current and (not iids or self._tree.focus() == iids[-1]):
            return
        with self.syncing():
            if iids:
                self._tree.selection_set(iids)
                self._tree.focus(iids[-1])
            else:
                self._tree.selection_remove(*current)

    def curselection(self) -> tuple[int, ...]:
        children = self._flatten_iids()
        return tuple(children.index(iid) for iid in self._tree.selection() if iid in children)

    def see(self, index) -> None:
        children = self._flatten_iids()
        if 0 <= int(index) < len(children):
            self._tree.see(children[int(index)])

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<ListboxSelect>>":
            self._select_handler = func

            def _on_select(event, handler=func):
                if self._sync_depth or handler is None:
                    return
                return handler(event)

            return self._tree.bind("<<TreeviewSelect>>", _on_select, add)
        return self._tree.bind(sequence, func, add)

    def cget(self, key):
        if key == "state":
            return "disabled" if "disabled" in self._tree.state() else "normal"
        return self._tree.cget(key)

    def configure(self, cnf=None, **kwargs):
        options = dict(cnf or {}, **kwargs)
        if "state" in options:
            state = options.pop("state")
            self._tree.state(["disabled"] if str(state) == "disabled" else ["!disabled"])
        if options:
            return self._tree.configure(**options)
        return None

    config = configure

    def set_heading(self, column: str, text: str) -> None:
        self._tree.heading(column, text=text)

    def index_of(self, text: str) -> int | None:
        for index, iid in enumerate(self._flatten_iids()):
            if iid == text or self._tree.item(iid, "text") == text:
                return index
        return None

    def tag_configure(self, tag: str, **kwargs) -> None:
        self._tree.tag_configure(tag, **kwargs)


class UiProductivityApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self._last_log_message = ""
        self._last_log_at = 0.0
        self.logger = configure_runtime_log()
        self.title("UI 生产力工具")
        self.geometry("1180x720")
        self.minsize(960, 560)
        self.preview_font_family = load_embedded_preview_font(self)
        self._configure_visual_style()
        self.selected_widget = None
        self.selected_ids: list[str] = []
        self._clipboard_widgets: list[dict] = []
        # Kept outside the DSL deliberately: these flags only affect editing.
        self._editor_state: dict[str, dict[str, bool]] = {}
        self.selected_image_widget = None
        self._place_tool = None
        self._place_hover = None
        self._inline_edit = None
        self._drag_state = None
        self._canvas_transform = (1.0, 0.0, 0.0)
        self._redrawing = False
        self._canvas_alloc = (0, 0)
        self._canvas_configure_job = None
        self._image_refs = {}
        self._gif_cache = {}
        self._gif_items = {}
        self._gif_jobs = {}
        self._preview_session = PreviewSession()
        self._document = ProjectDocument(spec=_empty_project())
        self._json_sync_guard = False
        self._json_import_job = None
        self._code_preview_job = None
        self._diagnostics_job = None
        self._property_panel_lock = False
        self._photo_cache = {}
        self._live_photo = None
        self._live_photo_key = None
        self._simulator_structure_key = None
        self._frame_sequence = 0
        self._canvas_scale_mode = "fit"
        self._log_expanded = False
        self._force_tk_preview = False
        self._preview_display_mode = "instant"  # instant (Web) | design (layout assist) | compare (LVGL validation detail)
        self._layout_assist = False
        self._lvgl_pane_origin = None
        self._canvas_screen_px = (0.0, 0.0)
        self._history = []
        self._redo_history = []
        self._history_suspended = False
        self._nudge_stamp = None
        self.current_page = None
        self.run_mode = False
        self._runtime_history = []
        self._last_runtime_click = 0.0
        self._preview_job = None
        self._dirty = False
        self._design_widgets = []
        self.last_generated_paths: list[Path] = []
        self.last_generated_dir: Path | None = None
        self._settings = self._load_settings()
        self._editor_state = self._settings.get("editor_state", {}) if isinstance(self._settings.get("editor_state", {}), dict) else {}
        self.grid_enabled = tk.BooleanVar(value=bool(self._settings.get("grid_enabled", True)))
        self.grid_size_var = tk.StringVar(value=str(self._settings.get("grid_size", 8)))
        self.auto_rebuild_var = tk.BooleanVar(value=bool(self._settings.get("auto_rebuild_simulator", False)))
        self._validation_armed = False  # True only after user clicks Validate LVGL
        self._canvas_bridge = CanvasBridge()
        self._canvas_host: WebView2Host | None = None
        self._canvas_host_frame: tk.Frame | None = None
        self._instant_unavailable_frame: ttk.Frame | None = None
        self._simulator_project: SimulatorProject | None = None
        self._simulator_process: subprocess.Popen[str] | None = None
        self._pipeline_job: str | None = None
        self._pipeline_event_job: str | None = None
        self._pipeline_events: queue.SimpleQueue = queue.SimpleQueue()
        self._pipeline_worker_active = False
        self._run_controller = RunController(application_directory() / ".ui_simulator_output")
        self._simulator_ipc_port: int | None = None
        self._last_live_update = 0.0
        self._ipc_sequence = 0
        self._last_live_command = "无"
        self._frame_mapping = None
        self._frame_mapping_name: str | None = None
        self._frame_mapping_size = 0
        self._auto_rebuild_job: str | None = None
        self._auto_rebuild_output_dir: Path | None = None
        self._auto_rebuild_process: subprocess.Popen[str] | None = None
        self._user_stopped_preview = False
        self._comparison_dialog: tk.Toplevel | None = None
        self._comparison_images = []
        self._visual_report: dict = {"difference_percent": 0.0, "status": "unknown", "findings": []}
        self._runtime_init_job: str | None = None
        self._canvas_bridge.on_intent = self._on_canvas_intent
        self._canvas_bridge.on_state = self._on_canvas_state
        self._canvas_bridge.on_outbound = self._on_canvas_outbound
        self._build()
        self._refresh_pipeline_controls()
        self.log(f"应用启动；预览字体: {self.preview_font_family}")
        if not self._restore_last_session():
            self._load_text(EXAMPLE.read_text(encoding="utf-8"))
        self._pipeline_event_job = self.after(40, self._drain_pipeline_events)
        self.after(200, self._init_instant_canvas)
        # Preparing a runtime can download several large archives.  Do it only
        # after the user actually asks to run a preview.

    def _configure_visual_style(self) -> None:
        """Apply a compact, calm visual language without adding dependencies."""
        colors = {
            "shell": "#9aa4b4",
            "left": "#c5cedb",
            "rail": "#dfe4ec",
            "inspector": "#e8edf4",
            "chrome": "#f6f8fb",
            "surface": "#ffffff",
            "well": "#cfd6e2",
            "text": "#1a2230",
            "muted": "#5c6573",
            "accent": "#2f6fed",
            "accent_active": "#1f5bd6",
            "border": "#aeb8c8",
            "selection": "#d4e4ff",
            "navy": "#152033",
            "success": "#1f9d6c",
            "success_active": "#17825a",
            "danger_bg": "#f8e6e6",
            "danger_fg": "#9b2c2c",
            "status": "#8793a4",
        }
        colors["background"] = colors["shell"]
        self.ui_colors = colors
        self.configure(background=colors["shell"])
        family = self.preview_font_family
        self.option_add("*Font", (family, 9))
        self.option_add("*Listbox.background", colors["surface"])
        self.option_add("*Listbox.foreground", colors["text"])
        self.option_add("*Listbox.selectBackground", colors["selection"])
        self.option_add("*Listbox.selectForeground", colors["text"])
        self.option_add("*Listbox.relief", "flat")
        self.option_add("*Listbox.highlightThickness", 1)
        self.option_add("*Listbox.highlightBackground", colors["border"])
        self.option_add("*Listbox.highlightColor", colors["accent"])
        self.option_add("*Listbox.activestyle", "none")
        self.option_add("*Text.relief", "flat")
        self.option_add("*Text.highlightThickness", 1)
        self.option_add("*Text.highlightBackground", colors["border"])
        self.option_add("*Menu.background", colors["surface"])
        self.option_add("*Menu.foreground", colors["text"])
        self.option_add("*Menu.activeBackground", colors["accent"])
        self.option_add("*Menu.activeForeground", "#ffffff")
        self.option_add("*Menu.relief", "flat")
        self.option_add("*Menu.borderWidth", 1)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        def flatten(name: str, fill: str, border: str | None = None, **kwargs) -> None:
            edge = border or colors["border"]
            style.configure(name, background=fill, lightcolor=edge, darkcolor=edge, bordercolor=edge, **kwargs)

        flatten(".", colors["rail"], foreground=colors["text"], font=(family, 9), borderwidth=1)
        flatten("TFrame", colors["rail"])
        flatten("Rail.TFrame", colors["rail"])
        flatten("Left.TFrame", colors["left"])
        flatten("Inspector.TFrame", colors["inspector"])
        flatten("Card.TFrame", colors["surface"])
        flatten("Toolbar.TFrame", colors["chrome"])
        flatten("Chrome.TFrame", colors["chrome"])
        flatten("Status.TFrame", colors["status"])
        flatten("TPanedwindow", colors["shell"])
        style.configure("Sash", sashthickness=8, background=colors["shell"])
        flatten("TLabelframe", colors["inspector"], relief="solid")
        style.configure("TLabelframe.Label", background=colors["inspector"], foreground=colors["muted"], font=(family, 8, "bold"))
        flatten("Card.TLabelframe", colors["surface"], relief="solid")
        style.configure("Card.TLabelframe.Label", background=colors["surface"], foreground=colors["muted"], font=(family, 8, "bold"))
        flatten("Well.TFrame", colors["well"], colors["well"])
        flatten("Well.TLabelframe", colors["well"], colors["well"], relief="flat")
        style.configure("Well.TLabelframe.Label", background=colors["well"], foreground="#8b95a5", font=(family, 8, "bold"))
        style.configure("TLabel", background=colors["rail"], foreground=colors["text"])
        style.configure("Left.TLabel", background=colors["left"], foreground=colors["text"])
        style.configure("Chrome.TLabel", background=colors["chrome"], foreground=colors["text"])
        style.configure("Card.TLabel", background=colors["surface"], foreground=colors["text"])
        style.configure("Status.TLabel", background=colors["status"], foreground="#eef2f7", padding=(12, 6))
        flatten("TButton", colors["surface"], padding=(10, 5), relief="flat", focusthickness=0)
        style.map("TButton",
                  background=[("active", "#e4e9f2"), ("pressed", colors["selection"]), ("disabled", "#eef1f6")],
                  foreground=[("disabled", "#98a2b3")],
                  bordercolor=[("active", "#bcc4d0"), ("pressed", colors["accent"])])
        flatten("TMenubutton", colors["chrome"], padding=(8, 5), relief="flat")
        style.map("TMenubutton", background=[("active", "#e4e9f2"), ("pressed", colors["selection"])])
        flatten("Quiet.TMenubutton", colors["surface"], padding=(8, 3), relief="flat")
        style.map("Quiet.TMenubutton", background=[("active", "#e8edf5")])
        flatten("Accent.TButton", colors["accent"], colors["accent"], foreground="#ffffff", padding=(11, 5))
        style.map("Accent.TButton", background=[("active", colors["accent_active"]), ("pressed", "#184bb8"), ("disabled", "#a9c3f5")],
                  bordercolor=[("active", colors["accent_active"]), ("pressed", "#184bb8")])
        flatten("Run.TButton", colors["success"], colors["success"], foreground="#ffffff", padding=(11, 5))
        style.map("Run.TButton", background=[("active", colors["success_active"]), ("pressed", "#0f6a48")],
                  bordercolor=[("active", colors["success_active"]), ("pressed", "#0f6a48")])
        flatten("Danger.TButton", colors["danger_bg"], "#e4c7c7", foreground=colors["danger_fg"], padding=(10, 5))
        style.map("Danger.TButton", background=[("active", "#f3d4d4"), ("pressed", "#ebc4c4")])
        flatten("Segment.TButton", colors["chrome"], padding=(9, 4), relief="flat")
        style.map("Segment.TButton", background=[("active", "#e4e9f2")])
        flatten("SegmentOn.TButton", colors["selection"], colors["accent"], foreground=colors["accent"], padding=(9, 4))
        flatten("TEntry", colors["surface"], fieldbackground=colors["surface"], foreground=colors["text"], padding=(4, 3), insertcolor=colors["text"])
        flatten("TCombobox", colors["surface"], fieldbackground=colors["surface"], foreground=colors["text"], padding=(4, 3), arrowcolor=colors["muted"])
        style.map("TCombobox", fieldbackground=[("readonly", colors["surface"])], background=[("readonly", colors["surface"])])
        flatten("Quiet.TButton", colors["surface"], padding=(8, 3), relief="flat")
        style.map("Quiet.TButton", background=[("active", "#e8edf5")])
        flatten("Sidebar.TFrame", colors["surface"], colors["border"])
        style.configure("SidebarHead.TLabel", background=colors["left"], foreground=colors["muted"], font=(family, 8, "bold"))
        flatten("Vertical.TScrollbar", colors["left"], troughcolor=colors["shell"], arrowcolor=colors["muted"])
        flatten("Horizontal.TScrollbar", colors["left"], troughcolor=colors["shell"], arrowcolor=colors["muted"])
        style.configure("Sidebar.Treeview", background=colors["surface"], fieldbackground=colors["surface"], foreground=colors["text"],
                        borderwidth=0, relief="flat", rowheight=26, font=(family, 9), indent=12, padding=(4, 2))
        style.configure("Sidebar.Treeview.Heading", background="#eef1f6", foreground=colors["muted"], relief="flat",
                        font=(family, 8), padding=(10, 5))
        style.configure("Sidebar.Treeview.Item", padding=(10, 3))
        style.map("Sidebar.Treeview", background=[("selected", colors["selection"])], foreground=[("selected", colors["text"])])
        style.map("Sidebar.Treeview.Heading", background=[("active", "#eef1f6")])
        style.layout("Sidebar.Treeview.Item", [
            ("Treeitem.padding", {"sticky": "nswe", "children": [
                ("Treeitem.image", {"side": "left", "sticky": ""}),
                ("Treeitem.text", {"side": "left", "sticky": ""})
            ]})
        ])
        flatten("TCheckbutton", colors["left"], padding=(3, 1))
        flatten("Chrome.TCheckbutton", colors["chrome"], padding=(3, 1))
        flatten("TNotebook", colors["left"], colors["left"], borderwidth=0)
        style.configure("TNotebook.Tab", padding=(12, 6), background="#b4becc", foreground=colors["muted"],
                        lightcolor="#b4becc", darkcolor="#b4becc", bordercolor=colors["border"])
        style.map("TNotebook.Tab",
                  background=[("selected", colors["left"]), ("active", "#d2dae6")],
                  foreground=[("selected", colors["navy"]), ("active", colors["text"])],
                  lightcolor=[("selected", colors["left"])],
                  darkcolor=[("selected", colors["left"])])
        flatten("Status.TButton", colors["status"], colors["status"], foreground="#eef2f7", padding=(8, 3))
        style.map("Status.TButton", background=[("active", "#768294")], foreground=[("active", "#ffffff")])
        style.configure("Brand.TLabel", background=colors["chrome"], foreground=colors["navy"], font=(family, 11, "bold"), padding=(2, 2))
        style.configure("PreviewTk.TLabel", background="#e6ebf2", foreground="#5b6573", padding=(8, 3))
        style.configure("PreviewWait.TLabel", background="#f7edd6", foreground="#8a5a12", padding=(8, 3))
        style.configure("PreviewLive.TLabel", background="#d9f3e8", foreground="#146047", padding=(8, 3))
        style.configure("PreviewSync.TLabel", background="#d7eef4", foreground="#1b5f70", padding=(8, 3))
        style.configure("PreviewFail.TLabel", background="#f8e6e6", foreground="#9b2c2c", padding=(8, 3))
        # The stock clam theme draws a dotted focus rectangle inside tabs and
        # buttons.  It reads as a second, noisy selection state in a designer,
        # so use layouts with the focus element removed while retaining normal
        # selected/active colours and keyboard accessibility.
        style.layout("TNotebook.Tab", [
            ("Notebook.tab", {"sticky": "nswe", "children": [
                ("Notebook.padding", {"side": "top", "sticky": "nswe", "children": [
                    ("Notebook.label", {"side": "top", "sticky": ""})
                ]})
            ]})
        ])
        style.layout("TButton", [
            ("Button.border", {"sticky": "nswe", "border": "1", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})
                ]})
            ]})
        ])
        style.layout("TMenubutton", [
            ("Menubutton.border", {"sticky": "nswe", "children": [
                ("Menubutton.indicator", {"side": "right", "sticky": ""}),
                ("Menubutton.padding", {"sticky": "we", "children": [
                    ("Menubutton.label", {"side": "left", "sticky": ""})
                ]})
            ]})
        ])
        style.layout("TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("Checkbutton.indicator", {"side": "left", "sticky": ""}),
                ("Checkbutton.label", {"side": "left", "sticky": "w"})
            ]})
        ])

    def destroy(self) -> None:
        self._persist_last_session()
        self._run_controller.cancel()
        # Cancel delayed callbacks before draining Tcl events so a pending
        # preview refresh cannot run against a half-destroyed window.
        for job_name in ("_preview_job", "_runtime_init_job", "_pipeline_job", "_pipeline_event_job", "_auto_rebuild_job", "_json_import_job", "_code_preview_job", "_diagnostics_job"):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, job_name, None)
        try:
            pending = self.tk.call("after", "info")
            for ident in pending.split() if isinstance(pending, str) else list(pending):
                try:
                    self.after_cancel(ident)
                except tk.TclError:
                    pass
        except tk.TclError:
            pass
        try:
            self.update_idletasks()
        except tk.TclError:
            pass
        if self._simulator_process:
            try:
                if self._simulator_process.poll() is None:
                    self._simulator_process.terminate()
            except (AttributeError, OSError, ValueError):
                pass
            self._simulator_process = None
        self._close_frame_mapping()
        for job in self._gif_jobs.values():
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        self._gif_jobs = {}
        self._gif_items = {}
        self._image_refs = {}
        self._gif_cache = {}
        if self._canvas_host is not None:
            try:
                self._canvas_host.destroy()
            except Exception:
                pass
            self._canvas_host = None
        super().destroy()

    def _register_design(self, widget):
        """Track controls that are only meaningful while editing the DSL."""
        try:
            original_state = widget.cget("state")
        except (tk.TclError, AttributeError):
            original_state = "normal"
        self._design_widgets.append((widget, original_state))
        return widget

    def _load_settings(self) -> dict:
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_settings(self) -> None:
        try:
            SETTINGS_PATH.write_text(json.dumps(self._settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            self.log(f"保存工具设置失败: {exc}", logging.WARNING)

    def _remember_session_enabled(self) -> bool:
        return bool(self._settings.get("remember_last_project", False))

    def _toggle_remember_session(self) -> None:
        enabled = not self._remember_session_enabled()
        self._settings["remember_last_project"] = enabled
        if not enabled:
            try:
                SESSION_PATH.unlink(missing_ok=True)
            except OSError as exc:
                self.log(f"删除会话草稿失败: {exc}", logging.WARNING)
        else:
            self._persist_last_session()
        self._save_settings()
        self.status.configure(text="已开启：退出后恢复上次项目" if enabled else "已关闭：下次启动加载示例项目")

    def _persist_last_session(self) -> None:
        if not self._remember_session_enabled() or not hasattr(self, "editor"):
            return
        try:
            payload = {
                "spec": self.read_spec(),
                "current_page": self.current_page,
                "preview_display_mode": self._preview_display_mode,
            }
            SESSION_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError, TypeError, json.JSONDecodeError, tk.TclError) as exc:
            self.log(f"保存会话草稿失败: {exc}", logging.WARNING)

    def _restore_last_session(self) -> bool:
        if not self._remember_session_enabled():
            return False
        try:
            payload = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
            spec = payload.get("spec") if isinstance(payload, dict) else None
            if not isinstance(spec, dict):
                return False
            self._load_text(json.dumps(spec, ensure_ascii=False))
            page = payload.get("current_page")
            if isinstance(page, str) and any(item.get("name") == page for item in normalize_project(self.read_spec())["pages"]):
                self.current_page = page
            mode = payload.get("preview_display_mode")
            if mode in {"design", "device", "compare"}:
                self._preview_display_mode = mode
                self._refresh_preview_mode_buttons()
            self.render_preview()
            self.status.configure(text="已恢复上次项目草稿")
            self.log("已恢复上次项目草稿")
            return True
        except (OSError, ValueError, TypeError, json.JSONDecodeError, tk.TclError) as exc:
            self.log(f"恢复会话草稿失败，已加载示例: {exc}", logging.WARNING)
            return False

    def _update_mode_controls(self) -> None:
        state = "disabled" if self.run_mode else "normal"
        for widget, original_state in self._design_widgets:
            try:
                widget.configure(state=state if self.run_mode else original_state)
            except tk.TclError:
                pass
        if not self.run_mode and self.selected_widget:
            try:
                spec = self.read_spec()
                selected = next(item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget)
                self._update_property_panel(selected)
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass

    def _add_toolbar_menu(self, parent: tk.Widget, label: str, entries: list[tuple[str, object]], style: str | None = None) -> ttk.Menubutton:
        """Create a compact toolbar menu; menus keep secondary actions out of the main row."""
        options = {"text": label}
        if style:
            options["style"] = style
        button = self._register_design(ttk.Menubutton(parent, **options))
        menu = tk.Menu(button, tearoff=False)
        for text, command in entries:
            menu.add_command(label=text, command=command)
        button.configure(menu=menu)
        if not hasattr(self, "_toolbar_menus"):
            self._toolbar_menus = []
        self._toolbar_menus.append((menu, [text for text, _ in entries]))
        button.pack(side="left", padx=(0, 3))
        return button

    def _select_workspace_panel(self, panel: tk.Widget) -> None:
        """Reveal a workspace panel; design group has no nested notebook."""
        mapping = self._workspace_panels.get(str(panel))
        if mapping is None:
            return
        group, notebook = mapping
        self.left_notebook.select(group)
        if notebook is not None and notebook is not self.left_notebook:
            try:
                notebook.select(panel)
            except tk.TclError:
                pass

    def _build(self) -> None:
        self.bind_all("<Control-z>", self._undo_edit)
        self.bind_all("<Control-y>", self._redo_edit)
        self.bind_all("<Control-d>", self._duplicate_selected)
        self.bind_all("<Control-c>", self._copy_selected)
        self.bind_all("<Control-v>", self._paste_selected)
        self.bind_all("<Control-g>", self._group_selected)
        self.bind_all("<Control-Shift-G>", self._ungroup_selected)
        self.bind_all("<Control-1>", lambda _event: self._set_preview_display_mode("instant"))
        self.bind_all("<Control-2>", lambda _event: self._toggle_layout_assist())
        self.bind_all("<Control-3>", lambda _event: self._set_preview_display_mode("compare"))
        self.bind_all("<Delete>", self._delete_selected)
        self.bind_all("<Escape>", self._escape_pressed)
        for key in ("Left", "Right", "Up", "Down"):
            self.bind_all(f"<{key}>", self._nudge_selected)
            self.bind_all(f"<Shift-{key}>", self._nudge_selected)
        toolbar = ttk.Frame(self, padding=(12, 8), style="Toolbar.TFrame")
        toolbar.pack(fill="x")
        mainbar = ttk.Frame(toolbar, style="Toolbar.TFrame")
        mainbar.pack(fill="x", pady=(0, 3))
        self._register_design(ttk.Button(mainbar, text="打开", command=self.open_spec)).pack(side="left", padx=(0, 4))
        self._register_design(ttk.Button(mainbar, text="保存", command=self.save_spec)).pack(side="left", padx=(0, 10))
        # Keep the command bar focused on project flow.  Widgets are frequent
        # actions, but seven adjacent type buttons made the bar harder to scan
        # than the canvas; a single grouped palette still keeps them one click
        # away and scales as LVGL gains more controls.
        self._palette_buttons = {}
        add_entries = [(label, lambda kind=kind: self._start_widget_placement(kind)) for label, kind in (
            ("文本", "label"), ("按钮", "button"), ("滑块", "slider"), ("容器", "container"),
            ("开关", "switch"), ("复选框", "checkbox"), ("进度条", "bar"), ("圆弧", "arc"),
            ("下拉框", "dropdown"), ("滚轮", "roller"), ("输入框", "textarea"), ("键盘", "keyboard"),
            ("列表", "list"), ("表格", "table"), ("标签页", "tabview"), ("图表", "chart"),
            ("仪表", "meter"), ("指示灯", "led"),
        )]
        add_entries.append(("图片…", self.add_image))
        self._add_toolbar_menu(mainbar, "添加控件 ▾", add_entries).pack(side="left", padx=(0, 5))
        edit_menu = self._add_toolbar_menu(mainbar, "编辑 ▾", [
            ("组合为容器 (Ctrl+G)", self._group_selected), ("解除组合 (Ctrl+Shift+G)", self._ungroup_selected),
            ("复制 (Ctrl+C)", self._copy_selected), ("粘贴 (Ctrl+V)", self._paste_selected),
            ("锁定/解锁", self._toggle_selected_state), ("显示/隐藏", lambda: self._toggle_selected_state("hidden")),
        ])
        self._register_design(ttk.Button(mainbar, text="生成文件", command=self.generate_files, style="Accent.TButton")).pack(side="left", padx=(0, 3))
        self.run_pipeline_button = ttk.Button(mainbar, text="验证 LVGL / 运行模拟器", command=self.build_and_run_simulator, style="Run.TButton")
        self.run_pipeline_button.pack(side="left", padx=(0, 3))
        self.stop_pipeline_button = ttk.Button(mainbar, text="停止", command=self.stop_simulator, style="Danger.TButton")
        self.stop_pipeline_button.pack(side="left")
        self.language_var = tk.StringVar(value="中文")
        self.language_combo = None
        self._add_toolbar_menu(mainbar, "更多 ▾", [
            ("加载基础示例", lambda: self._load_text(EXAMPLE.read_text(encoding="utf-8"))),
            ("加载控件展厅", lambda: self._load_text(CONTROL_GALLERY_EXAMPLE.read_text(encoding="utf-8"))),
            ("保留上次项目：" + ("开" if self._remember_session_enabled() else "关"), self._toggle_remember_session),
            ("重命名图片", self.rename_image),
            ("自动重建", self._toggle_auto_rebuild),
            ("修复 WebView2", self._repair_webview2),
            ("中文", lambda: self._choose_language("中文")),
            ("English", lambda: self._choose_language("English")),
        ])
        self.framework_var = tk.StringVar(value="lvgl")
        self.target_version_var = tk.StringVar(value="LVGL 9")
        self.auto_preview_var = tk.BooleanVar(value=True)
        self.mode_var = tk.StringVar(value="设计模式")
        self.mode_combo = ttk.Combobox(mainbar, textvariable=self.mode_var, values=("设计模式", "运行模式"), state="readonly", width=9)
        self.mode_var.trace_add("write", lambda *_: self._mode_changed())

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=10, pady=(8, 8))
        left_notebook = ttk.Notebook(panes)
        canvas_column = ttk.Frame(panes, style="Well.TFrame")
        inspector_column = ttk.Frame(panes, style="Inspector.TFrame")
        self.panes = panes
        self.left_panel = left_notebook
        self.right_panel = canvas_column
        self.canvas_column = canvas_column
        self.inspector_column = inspector_column
        panes.add(left_notebook, weight=1)
        panes.add(canvas_column, weight=4)
        panes.add(inspector_column, weight=1)
        self.left_notebook = left_notebook
        design_group = ttk.Frame(left_notebook, padding=8, style="Left.TFrame")
        advanced_group = ttk.Frame(left_notebook, padding=4, style="Left.TFrame")
        left_notebook.add(design_group, text="设计")
        left_notebook.add(advanced_group, text="高级")
        advanced_tabs = ttk.Notebook(advanced_group); advanced_tabs.pack(fill="both", expand=True)
        dsl_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        code_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        navigation_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        delivery_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        simulator_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        resources_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        components_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        issues_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        help_tab = ttk.Frame(advanced_tabs, padding=6, style="Left.TFrame")
        advanced_tabs.add(dsl_tab, text="DSL JSON")
        advanced_tabs.add(code_tab, text="原生代码")
        advanced_tabs.add(delivery_tab, text="生成结果")
        advanced_tabs.add(simulator_tab, text="模拟器")
        advanced_tabs.add(navigation_tab, text="导航")
        advanced_tabs.add(resources_tab, text="图片资源")
        advanced_tabs.add(components_tab, text="组件库")
        advanced_tabs.add(issues_tab, text="问题")
        advanced_tabs.add(help_tab, text="提示")
        self.dsl_tab = dsl_tab
        self.page_tab = design_group
        self.widget_tab = design_group
        self.code_tab = code_tab
        self.delivery_tab = delivery_tab
        self.simulator_tab = simulator_tab
        self.navigation_tab = navigation_tab
        self.resources_tab = resources_tab
        self.components_tab = components_tab
        self.issues_tab = issues_tab
        self.advanced_tabs = advanced_tabs
        self._workspace_panels = {
            str(design_group): (design_group, left_notebook),
            str(dsl_tab): (advanced_group, advanced_tabs), str(code_tab): (advanced_group, advanced_tabs),
            str(navigation_tab): (advanced_group, advanced_tabs),
            str(delivery_tab): (advanced_group, advanced_tabs), str(simulator_tab): (advanced_group, advanced_tabs),
            str(resources_tab): (advanced_group, advanced_tabs), str(components_tab): (advanced_group, advanced_tabs),
            str(issues_tab): (advanced_group, advanced_tabs), str(help_tab): (advanced_group, advanced_tabs),
        }

        delivery_actions = ttk.Frame(delivery_tab, style="Left.TFrame")
        delivery_actions.pack(fill="x")
        ttk.Button(delivery_actions, text="刷新结果", command=self.show_generation_results).pack(side="left")
        ttk.Button(delivery_actions, text="打开目录", command=self.open_generated_folder).pack(side="left", padx=4)
        self.generation_view = tk.Text(delivery_tab, height=18, wrap="word", font=("Consolas", 9), state="disabled")
        self.generation_view.pack(fill="both", expand=True, pady=(6, 0))

        simulator_actions = ttk.Frame(simulator_tab, style="Left.TFrame")
        simulator_actions.pack(fill="x")
        ttk.Label(simulator_actions, text="标准流程：").pack(side="left")
        ttk.Button(simulator_actions, text="仅构建", command=self.build_simulator).pack(side="left", padx=(4, 3))
        simulator_more = ttk.Menubutton(simulator_actions, text="更多 ▾")
        simulator_menu = tk.Menu(simulator_more, tearoff=False)
        for label, command in (("预检", self.simulator_preflight), ("检查内置环境", self.show_embedded_runtime_status),
                               ("修复内置环境", self.initialize_embedded_runtime), ("配置模拟器", self.configure_simulator),
                               ("打开工程目录", self.open_simulator_project), ("查看差异检查", self.compare_last_simulator),
                               ("打开设备窗口", self.open_device_window), ("重试当前版本", self.retry_current_preview),
                               ("切换 Windows 兼容后端", self.switch_windows_legacy_backend)):
            simulator_menu.add_command(label=label, command=command)
        simulator_more.configure(menu=simulator_menu)
        simulator_more.pack(side="left")
        self.simulator_view = tk.Text(simulator_tab, height=18, wrap="word", font=("Consolas", 9), state="disabled")
        self.simulator_view.pack(fill="both", expand=True, pady=(6, 0))

        ttk.Button(navigation_tab, text="刷新导航图", command=self.refresh_navigation_graph).pack(fill="x")
        self.navigation_canvas = tk.Canvas(navigation_tab, background="#f3f5f7", height=260, highlightthickness=1, highlightbackground="#aab4bf")
        self.navigation_canvas.pack(fill="both", expand=True, pady=(6, 0))

        resource_actions = ttk.Frame(resources_tab, style="Left.TFrame")
        resource_actions.pack(fill="x")
        ttk.Button(resource_actions, text="刷新资源", command=self.refresh_resources).pack(side="left", fill="x", expand=True)
        self._register_design(ttk.Button(resource_actions, text="转换为 LVGL 资源", command=self.convert_lvgl_resources)).pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.gif_quality_var = tk.StringVar(value=str(self._settings.get("gif_quality", "平衡（320px）")))
        ttk.Label(resources_tab, text="GIF 质量:").pack(anchor="w", pady=(6, 0))
        self._register_design(ttk.Combobox(resources_tab, textvariable=self.gif_quality_var,
            values=("省内存（240px）", "平衡（320px）", "清晰（480px）"), state="readonly", width=18)).pack(anchor="w")
        self.resources_view = tk.Text(resources_tab, height=18, wrap="word", font=("Consolas", 9), state="disabled")
        self.resources_view.pack(fill="both", expand=True, pady=(6, 0))

        component_actions = ttk.Frame(components_tab, style="Left.TFrame")
        component_actions.pack(fill="x")
        self._register_design(ttk.Button(component_actions, text="收藏已声明组件", command=self.save_declared_component)).pack(side="left")
        self._register_design(ttk.Button(component_actions, text="加入项目", command=self.add_favorite_component)).pack(side="left", padx=4)
        self.component_list = tk.Listbox(components_tab, height=8, exportselection=False)
        self.component_filter_var = tk.StringVar()
        self.component_filter_var.trace_add("write", lambda *_: self._refresh_component_library())
        ttk.Entry(components_tab, textvariable=self.component_filter_var).pack(fill="x", pady=(6, 0))
        ttk.Label(components_tab, text="搜索组件；双击或“加入项目”后可在画布中选择组件放置", style="Card.TLabel", wraplength=220).pack(fill="x", pady=(4, 0))
        self.component_list.pack(fill="both", expand=True, pady=(6, 0))
        self.component_list.bind("<Double-1>", lambda _event: self.add_favorite_component(place=True))

        issue_actions = ttk.Frame(issues_tab, style="Left.TFrame")
        issue_actions.pack(fill="x")
        ttk.Button(issue_actions, text="刷新问题", command=self.refresh_issues).pack(side="left")
        self.issues_view = tk.Text(issues_tab, height=18, wrap="word", font=("Consolas", 9), state="disabled")
        self.issues_view.pack(fill="both", expand=True, pady=(6, 0))
        hint = ttk.Labelframe(help_tab, text="功能提示", padding=(6, 4), style="Card.TLabelframe")
        hint.pack(fill="x", pady=(0, 6))
        hint_text = (
            "type 类型:\n"
            "  label              文本标签\n"
            "  button             按钮\n"
            "  slider             滑块\n"
            "  image              图片（需 asset）\n"
            "  container          普通容器\n"
            "  custom_container   自定义代码防区\n"
            "  component          已声明组件（需 component）\n"
            "拖动中间画布上的控件可调整 x/y；拖右下角可调整 width/height。点顶栏类型后再点画布放置。"
        )
        ttk.Label(hint, text=hint_text, justify="left", anchor="w", style="Card.TLabel").pack(fill="x")
        page_head = ttk.Frame(design_group, style="Left.TFrame")
        page_head.pack(fill="x")
        ttk.Label(page_head, text="页面", style="SidebarHead.TLabel").pack(side="left")
        page_actions = ttk.Frame(page_head, style="Left.TFrame")
        page_actions.pack(side="right")
        self._register_design(ttk.Button(page_actions, text="新建", command=self._new_page, style="Quiet.TButton")).pack(side="left")
        self._register_design(ttk.Button(page_actions, text="复制", command=self._duplicate_page, style="Quiet.TButton")).pack(side="left", padx=(3, 0))
        self._register_design(ttk.Button(page_actions, text="删除", command=self._delete_page, style="Quiet.TButton")).pack(side="left", padx=(3, 0))
        page_more = self._add_toolbar_menu(page_actions, "更多 ▾", [
            ("重命名", self._rename_page),
            ("设为初始", self._set_initial_page),
            ("主页", lambda: self.create_page_template("home")),
            ("设置", lambda: self.create_page_template("settings")),
            ("列表", lambda: self.create_page_template("list")),
            ("弹窗", lambda: self.create_page_template("dialog")),
        ], style="Quiet.TMenubutton")
        page_more.pack_forget()
        page_more.pack(side="left", padx=(3, 0))
        self.page_list = self._register_design(SidebarList(design_group, height=4))
        self.page_list.pack(fill="x", pady=(6, 0))
        self.page_list.bind("<<ListboxSelect>>", self._page_list_selected)
        self.page_list.tag_configure("initial", foreground="#2f6fed")
        widget_head = ttk.Frame(design_group, style="Left.TFrame")
        widget_head.pack(fill="x", pady=(12, 0))
        ttk.Label(widget_head, text="控件", style="SidebarHead.TLabel").pack(side="left")
        self.widget_list_hint = ttk.Label(design_group, text="从顶栏点类型，再点画布放置", style="Card.TLabel", wraplength=220, justify="left")
        self.widget_list = self._register_design(SidebarList(design_group, columns=("kind",), headings=("名称", "类型"), height=14, selectmode="extended"))
        self.widget_list.pack(fill="both", expand=True, pady=(6, 0))
        self.widget_list.bind("<<ListboxSelect>>", self._widget_list_selected)
        for tag, color in (("label", "#5b6573"), ("button", "#1f5bd6"), ("slider", "#17825a"), ("image", "#8a5a12"), ("container", "#5b3b78"), ("custom_container", "#635734"), ("component", "#9b2c2c")):
            self.widget_list.tag_configure(tag, foreground=color)
        align_frame = ttk.Labelframe(inspector_column, text="对齐", padding=(8, 6), style="Card.TLabelframe")
        align_frame.pack(fill="x", padx=8, pady=(10, 0))
        align_row = ttk.Frame(align_frame, style="Card.TFrame")
        align_row.pack(fill="x")
        ttk.Label(align_row, text="相对", style="Card.TLabel").pack(side="left")
        self.align_target_var = tk.StringVar(value="屏幕")
        self.align_target_combo = self._register_design(ttk.Combobox(align_row, textvariable=self.align_target_var, values=("屏幕",), state="readonly", width=12))
        self.align_target_combo.pack(side="left", fill="x", expand=True, padx=(4, 0))
        align_row2 = ttk.Frame(align_frame, style="Card.TFrame")
        align_row2.pack(fill="x", pady=(4, 0))
        self.align_mode_var = tk.StringVar(value="放到右侧")
        self.align_mode_combo = self._register_design(ttk.Combobox(align_row2, textvariable=self.align_mode_var, values=tuple(label for _key, label in ALIGN_MODE_CHOICES), state="readonly", width=10))
        self.align_mode_combo.pack(side="left")
        ttk.Label(align_row2, text="X", style="Card.TLabel").pack(side="left", padx=(6, 2))
        self.align_offset_x = tk.StringVar(value="0")
        self._register_design(ttk.Entry(align_row2, textvariable=self.align_offset_x, width=4)).pack(side="left")
        ttk.Label(align_row2, text="Y", style="Card.TLabel").pack(side="left", padx=(4, 2))
        self.align_offset_y = tk.StringVar(value="0")
        self._register_design(ttk.Entry(align_row2, textvariable=self.align_offset_y, width=4)).pack(side="left")
        self._register_design(ttk.Button(align_row2, text="应用对齐", command=self.align_widgets)).pack(side="left", padx=(6, 0))
        inspector = ttk.Labelframe(inspector_column, text="属性", padding=(8, 6), style="Card.TLabelframe")
        inspector.pack(fill="both", expand=True, padx=8, pady=(8, 10))
        inspector.columnconfigure(1, weight=1)
        self.inspector_frame = inspector
        self._inspector_rows = {}
        self._color_swatches = {}
        self.property_labels = {}
        self.property_vars = {key: tk.StringVar() for key in ("id", "type", "x", "y", "width", "height", "text", "asset", "component")}
        self.property_entries = {}
        self.style_vars = {key: tk.StringVar() for key in ("bg_color", "text_color", "font_size", "border_color", "border_width", "radius", "opa", "pad_all", "indicator_color", "knob_color")}
        self.style_entries = {}
        self.slider_vars = {key: tk.StringVar() for key in ("min_value", "max_value", "value")}
        self.slider_entries = {}
        inspector_row = 0
        self.inspector_hint = ttk.Label(inspector, text="点击画布或左侧列表选择控件", style="Card.TLabel", wraplength=220, justify="left")
        self.inspector_hint.grid(row=0, column=0, columnspan=3, sticky="w", pady=(2, 8))

        def add_inspector_row(key: str, control: tk.Widget, extra: tk.Widget | None = None, label_text: str | None = None) -> None:
            nonlocal inspector_row
            label = ttk.Label(inspector, text=label_text or PROPERTY_FIELD_LABELS.get(key, STYLE_PROPERTY_LABELS.get(key, key)), width=8, style="Card.TLabel")
            label.grid(row=inspector_row, column=0, sticky="w")
            control.grid(row=inspector_row, column=1, sticky="ew", padx=(3, 0), pady=1)
            parts = [label, control]
            if extra is not None:
                extra.grid(row=inspector_row, column=2, padx=(4, 0))
                parts.append(extra)
            self._inspector_rows[key] = parts
            self.property_labels[key] = label
            inspector_row += 1

        inspector_row = 1
        for key in ("id", "type"):
            entry = self._register_design(ttk.Entry(inspector, textvariable=self.property_vars[key], width=18))
            self.property_entries[key] = entry
            entry.configure(state="readonly")
            add_inspector_row(key, entry)
        self.parent_var = tk.StringVar(value=PAGE_PARENT_LABEL)
        self.parent_combo = self._register_design(ttk.Combobox(inspector, textvariable=self.parent_var, values=(PAGE_PARENT_LABEL,), state="readonly", width=16))
        self.parent_combo.bind("<<ComboboxSelected>>", self._commit_properties)
        add_inspector_row("parent", self.parent_combo)
        geometry = ttk.Frame(inspector, style="Card.TFrame")
        geometry.columnconfigure(1, weight=1)
        geometry.columnconfigure(3, weight=1)
        geometry.grid(row=inspector_row, column=0, columnspan=3, sticky="ew", pady=(2, 4))
        self._inspector_rows["geometry"] = [geometry]
        inspector_row += 1
        for key, row, column in (("x", 0, 0), ("y", 0, 2), ("width", 1, 0), ("height", 1, 2)):
            label = ttk.Label(geometry, text=PROPERTY_FIELD_LABELS[key], width=4, style="Card.TLabel")
            label.grid(row=row, column=column, sticky="w")
            entry = self._register_design(ttk.Entry(geometry, textvariable=self.property_vars[key], width=8))
            self.property_entries[key] = entry
            self.property_labels[key] = label
            entry.bind("<Return>", self._commit_properties)
            entry.bind("<FocusOut>", self._commit_properties)
            entry.grid(row=row, column=column + 1, sticky="ew", padx=(3, 8), pady=1)
        for key in ("text", "asset", "component"):
            if key == "asset":
                entry = self._register_design(ttk.Combobox(inspector, textvariable=self.property_vars[key], values=self._image_asset_names(), width=16, state="normal"))
                entry.bind("<<ComboboxSelected>>", self._commit_properties)
                browse = self._register_design(ttk.Button(inspector, text="浏览…", command=self._browse_image_asset, style="Quiet.TButton"))
                extra = browse
            else:
                entry = self._register_design(ttk.Entry(inspector, textvariable=self.property_vars[key], width=18))
                extra = None
            self.property_entries[key] = entry
            entry.bind("<Return>", self._commit_properties)
            entry.bind("<FocusOut>", self._commit_properties)
            add_inspector_row(key, entry, extra)
        for key in ("bg_color", "text_color", "font_size", "border_color", "border_width", "radius", "opa", "pad_all", "indicator_color", "knob_color"):
            entry = self._register_design(ttk.Combobox(
                inspector,
                textvariable=self.style_vars[key],
                values=STYLE_VALUE_PRESETS[key],
                width=16,
                state="normal",
            ))
            self.style_entries[key] = entry
            entry.bind("<Return>", self._commit_properties)
            entry.bind("<FocusOut>", self._commit_properties)
            entry.bind("<<ComboboxSelected>>", self._commit_properties)
            swatch = None
            if key in COLOR_STYLE_KEYS:
                swatch = tk.Frame(inspector, width=16, height=16, background="#cccccc", relief="solid", bd=1, cursor="hand2")
                swatch.grid_propagate(False)
                swatch.bind("<Button-1>", lambda _event, style_key=key: self._pick_color(style_key))
                self._color_swatches[key] = swatch
            add_inspector_row(key, entry, swatch)
        for key in ("min_value", "max_value", "value"):
            entry = self._register_design(ttk.Entry(inspector, textvariable=self.slider_vars[key], width=18))
            self.slider_entries[key] = entry
            entry.bind("<Return>", self._commit_properties)
            entry.bind("<FocusOut>", self._commit_properties)
            add_inspector_row(key, entry)
        self.image_align_var = tk.StringVar(value="包含")
        self.image_align_combo = self._register_design(ttk.Combobox(inspector, textvariable=self.image_align_var, values=tuple(label for _value, label in IMAGE_ALIGN_CHOICES), state="readonly", width=16))
        self.image_align_combo.bind("<<ComboboxSelected>>", self._commit_properties)
        add_inspector_row("image_align", self.image_align_combo)
        self.scrollable_var = tk.StringVar(value="关闭")
        self.scrollable_combo = self._register_design(ttk.Combobox(inspector, textvariable=self.scrollable_var, values=tuple(label for _value, label in SCROLLABLE_CHOICES), state="readonly", width=16))
        self.scrollable_combo.bind("<<ComboboxSelected>>", self._commit_properties)
        add_inspector_row("scrollable", self.scrollable_combo)
        self.event_action_var = tk.StringVar(value="无")
        self.event_page_var = tk.StringVar()
        self.event_action_combo = self._register_design(ttk.Combobox(inspector, textvariable=self.event_action_var, values=("无", "跳转页面", "返回上一页"), state="readonly", width=16))
        self.event_page_combo = self._register_design(ttk.Combobox(inspector, textvariable=self.event_page_var, state="readonly", width=16))
        self.event_action_combo.bind("<<ComboboxSelected>>", self._commit_properties)
        self.event_page_combo.bind("<<ComboboxSelected>>", self._commit_properties)
        add_inspector_row("clicked", self.event_action_combo, label_text="点击动作")
        add_inspector_row("target_page", self.event_page_combo, label_text="目标页面")
        self.apply_properties_button = self._register_design(ttk.Button(inspector, text="应用属性", command=self._apply_properties))
        self.apply_properties_button.grid(row=inspector_row, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.editor = tk.Text(dsl_tab, undo=True, wrap="none", font=("Consolas", 10),
                              background="#f7f8fb", foreground="#1c2430", insertbackground="#1c2430",
                              selectbackground="#dce8ff", relief="flat", padx=8, pady=8)
        self.editor.pack(fill="both", expand=True)
        self.editor.bind("<KeyRelease>", self._schedule_json_import)
        canvas_chrome = ttk.Frame(canvas_column, style="Chrome.TFrame", padding=(8, 6))
        canvas_chrome.pack(fill="x")
        interaction_group = ttk.Frame(canvas_chrome, style="Chrome.TFrame")
        interaction_group.pack(side="left", padx=(0, 8))
        ttk.Label(interaction_group, text="交互", style="Chrome.TLabel").pack(side="left")
        self.design_mode_btn = ttk.Button(interaction_group, text="编辑", command=lambda: self._set_run_mode(False), style="SegmentOn.TButton")
        self.design_mode_btn.pack(side="left", padx=(4, 2))
        self.run_mode_btn = ttk.Button(interaction_group, text="运行", command=lambda: self._set_run_mode(True), style="Segment.TButton")
        self.run_mode_btn.pack(side="left")
        # Preview modes are mutually exclusive; present them as one selector
        # instead of three permanent buttons.
        self.preview_design_btn = None
        self.preview_device_btn = None
        self.preview_compare_btn = None
        self.preview_mode_menu = self._add_toolbar_menu(canvas_chrome, "主预览：即时画布 ▾", [
            ("即时画布", lambda: self._set_preview_display_mode("instant")),
            ("布局辅助", lambda: self._toggle_layout_assist()),
            ("LVGL 验证详情", lambda: self._set_preview_display_mode("compare")),
        ], style="Quiet.TMenubutton")
        self.preview_mode_menu.pack(side="left", padx=(0, 8))
        self.open_device_window_button = ttk.Button(canvas_chrome, text="打开设备窗口", command=self.open_device_window, style="Quiet.TButton")
        self.open_device_window_button.pack(side="left", padx=(0, 8))
        ttk.Label(canvas_chrome, text="屏幕", style="Chrome.TLabel").pack(side="left")
        self.screen_width = self._register_design(ttk.Entry(canvas_chrome, width=5))
        self.screen_width.pack(side="left", padx=(4, 0))
        ttk.Label(canvas_chrome, text="×", style="Chrome.TLabel").pack(side="left", padx=2)
        self.screen_height = self._register_design(ttk.Entry(canvas_chrome, width=5))
        self.screen_height.pack(side="left")
        self._register_design(ttk.Checkbutton(canvas_chrome, text="网格", variable=self.grid_enabled, command=self._grid_changed, style="Chrome.TCheckbutton")).pack(side="left", padx=(10, 2))
        self._register_design(ttk.Entry(canvas_chrome, textvariable=self.grid_size_var, width=3)).pack(side="left")
        self.fit_scale_btn = None
        self.actual_scale_btn = None
        self.scale_mode_menu = self._add_toolbar_menu(canvas_chrome, "缩放：适应 ▾", [
            ("适应", lambda: self._set_canvas_scale_mode("fit")),
            ("1:1", lambda: self._set_canvas_scale_mode("actual")),
        ], style="Quiet.TMenubutton")
        self.scale_mode_menu.pack(side="left", padx=(10, 0))
        self.preview_state_label = ttk.Label(canvas_chrome, text="即时预览加载中", style="PreviewWait.TLabel")
        self.preview_state_label.pack(side="right")
        self.screen_width.bind("<KeyRelease>", self._schedule_auto_preview)
        self.screen_height.bind("<KeyRelease>", self._schedule_auto_preview)
        self.canvas_frame = ttk.Frame(canvas_column, style="Well.TFrame", padding=6)
        self.canvas_frame.pack(fill="both", expand=True)
        well = self.ui_colors.get("well", "#171b22")
        # Tk scene canvas is the primary instant preview. WebView host is optional/secondary.
        self._canvas_host_frame = tk.Frame(self.canvas_frame, background=well, highlightthickness=0)
        self._instant_unavailable_frame = ttk.Frame(self.canvas_frame, style="Well.TFrame")
        self._instant_unavailable_label = ttk.Label(
            self._instant_unavailable_frame,
            text="即时预览内核不可用",
            style="PreviewFail.TLabel",
            justify="center",
        )
        self._instant_unavailable_label.pack(pady=(40, 8))
        self._instant_unavailable_detail = ttk.Label(self._instant_unavailable_frame, text="", style="Chrome.TLabel", wraplength=420, justify="center")
        self._instant_unavailable_detail.pack(pady=(0, 12))
        ttk.Button(self._instant_unavailable_frame, text="修复 WebView2", command=self._repair_webview2, style="Accent.TButton").pack()
        self.canvas = tk.Canvas(self.canvas_frame, background=well, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-1>", self._canvas_press)
        self.canvas.bind("<B1-Motion>", self._canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<Double-1>", self._canvas_double_click)
        self.canvas.bind("<Motion>", self._canvas_hover)
        self.canvas.bind("<Button-3>", self._canvas_right_click)
        # Keep run-mode clicks on the canvas even if a child item steals focus.
        self.canvas.bind("<Enter>", lambda _event: self.canvas.focus_set() if self.run_mode else None)
        self.preview = tk.Text(code_tab, wrap="none", font=("Consolas", 10), state="disabled",
                               background="#111827", foreground="#d7e1f3", insertbackground="#ffffff",
                               selectbackground="#315a9e", relief="flat", padx=8, pady=8)
        self.preview.pack(fill="both", expand=True)
        self.code_frame = code_tab
        self.right_split = None
        self.editor.tag_configure("json_selection", background="#ffe8a3", foreground="#20252b")
        self.advanced_tabs.bind("<<NotebookTabChanged>>", lambda _event: self._advanced_tab_changed())
        self.left_notebook.bind("<<NotebookTabChanged>>", lambda _event: self._advanced_tab_changed())
        self.log_frame = ttk.Labelframe(self, text="运行日志", padding=(6, 3), style="Card.TLabelframe")
        self.log_view = tk.Text(self.log_frame, height=8, wrap="none", font=("Consolas", 9), state="disabled",
                                background="#f7f8fb", foreground="#4a5568", relief="flat", padx=8, pady=6)
        self.log_view.pack(fill="x")
        status_bar = ttk.Frame(self, style="Status.TFrame")
        status_bar.pack(fill="x")
        self.status = ttk.Label(status_bar, text="就绪", anchor="w", style="Status.TLabel")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Button(status_bar, text="日志", command=self._toggle_log, style="Status.TButton").pack(side="right", padx=(0, 10), pady=3)
        self.chrome_summary = ttk.Label(status_bar, text="", anchor="e", style="Status.TLabel")
        self.chrome_summary.pack(side="right", padx=(0, 8))
        self._refresh_mode_buttons()
        self._refresh_preview_mode_buttons()
        self._refresh_scale_buttons()
        self._refresh_place_buttons()
        self._refresh_chrome_summary()
        self._update_property_panel()
        self.after_idle(self._layout_panes)

    def _layout_panes(self) -> None:
        if not hasattr(self, "panes"):
            return
        try:
            width = max(self.panes.winfo_width(), 960)
            self.panes.sashpos(0, 230)
            self.panes.sashpos(1, max(500, width - 280))
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event: tk.Event) -> None:
        # Redrawing the canvas (and preview badge) can change layout by a pixel
        # and fire Configure again.  Ignore those echoes so Tk update() cannot
        # spin on after_idle forever.
        if self._redrawing or event.widget is not self.canvas:
            return
        width, height = int(event.width), int(event.height)
        if width <= 1 or height <= 1:
            return
        prev_w, prev_h = self._canvas_alloc
        if abs(width - prev_w) <= 1 and abs(height - prev_h) <= 1:
            return
        self._canvas_alloc = (width, height)
        if self._canvas_configure_job is not None:
            try:
                self.after_cancel(self._canvas_configure_job)
            except tk.TclError:
                pass
        self._canvas_configure_job = self.after(16, self._redraw_canvas_after_configure)

    def _redraw_canvas_after_configure(self) -> None:
        self._canvas_configure_job = None
        self._redraw_canvas()

    def _set_subwindow_mode(self, mode: str) -> None:
        """Internal compatibility hook for opening the code workspace."""
        if mode == "code":
            self._select_workspace_panel(self.code_tab)
            self._refresh_code_preview()
            self.status.configure(text="已打开原生代码")
            return
        self._subwindow_mode = "canvas"
        self.status.configure(text="布局视图")

    def _preview_mode_title(self, mode: str) -> str:
        labels = {"instant": "即时画布", "device": "即时画布", "design": "布局辅助", "compare": "LVGL 验证详情"}
        return labels.get(mode, "即时画布")

    def _set_preview_display_mode(self, mode: str) -> str:
        """Choose the canvas source independently of design/run interaction."""
        if mode == "device":
            mode = "instant"
        if mode not in {"instant", "design", "compare"}:
            return "break"
        if mode == "design":
            return self._toggle_layout_assist()
        if mode == "compare":
            self._preview_display_mode = "compare"
            self._show_compare_surfaces(True)
            self._select_workspace_panel(self.simulator_tab)
            self._refresh_preview_mode_buttons()
            self._redraw_canvas()
            self.status.configure(text="LVGL 验证详情：在模拟器页查看真实帧与差异（Ctrl+3）")
            return "break"
        self._preview_display_mode = "instant"
        self._show_compare_surfaces(False)
        self._refresh_preview_mode_buttons()
        self._push_instant_canvas(force_full=False)
        self._redraw_canvas()
        self.status.configure(text="主预览：即时画布（所见即所得，Ctrl+1）")
        return "break"

    def _toggle_layout_assist(self) -> str:
        self._layout_assist = not self._layout_assist
        self._preview_display_mode = "instant"
        self._show_compare_surfaces(False)
        self._push_canvas_options()
        self._refresh_preview_mode_buttons()
        self._redraw_canvas()
        self.status.configure(text=("布局辅助：开" if self._layout_assist else "布局辅助：关") + "（Ctrl+2）")
        return "break"

    def _show_compare_surfaces(self, show_tk: bool) -> None:
        """Instant preview uses the Tk canvas (visual scene). Compare uses Tk too."""
        if self._canvas_host_frame is not None:
            self._canvas_host_frame.pack_forget()
        if self._instant_unavailable_frame is not None:
            self._instant_unavailable_frame.pack_forget()
        # Keep WebView host alive if present, but the visible surface is always Tk
        # so the editor never depends on an embedded browser window.
        self.canvas.pack(fill="both", expand=True)
        if show_tk is False and self._canvas_bridge.state == CanvasState.UNAVAILABLE:
            # Still show a quiet status strip via badge; canvas remains visible.
            pass

    def _refresh_preview_mode_buttons(self) -> None:
        if getattr(self, "preview_mode_menu", None) is not None:
            language = self.language_var.get() if hasattr(self, "language_var") else "中文"
            label = localized_text(self._preview_mode_title(self._preview_display_mode), language)
            if self._layout_assist and self._preview_display_mode == "instant":
                label = localized_text("布局辅助", language)
            prefix = localized_text("主预览", language)
            self.preview_mode_menu.configure(text=f"{prefix}：{label} ▾")
        for mode, button in (("design", getattr(self, "preview_design_btn", None)), ("device", getattr(self, "preview_device_btn", None)), ("compare", getattr(self, "preview_compare_btn", None))):
            if button is not None:
                try:
                    button.configure(style="SegmentOn.TButton" if mode == self._preview_display_mode else "Segment.TButton")
                except tk.TclError:
                    pass

    def _set_preview_badge(self, state: str) -> None:
        if not hasattr(self, "preview_state_label"):
            return
        labels = {
            "stopped": ("已停止", "PreviewTk.TLabel"),
            "waiting": ("即时预览加载中", "PreviewWait.TLabel"),
            "rebuilding": ("正在重建", "PreviewSync.TLabel"),
            "stale": ("预览过期", "PreviewWait.TLabel"),
            "syncing": ("正在重建", "PreviewSync.TLabel"),
            "live": ("即时预览就绪", "PreviewLive.TLabel"),
            "failed": ("预览失败", "PreviewFail.TLabel"),
            "tk": ("布局辅助", "PreviewTk.TLabel"),
            "ready": ("即时预览就绪", "PreviewLive.TLabel"),
            "loading": ("即时预览加载中", "PreviewWait.TLabel"),
            "unavailable": ("即时预览内核不可用", "PreviewFail.TLabel"),
        }
        # Main badge tracks the Tk scene. Do not remap ready/live/tk/failed via WebView state.
        if self._preview_display_mode != "compare" and state not in {"ready", "live", "tk", "failed", "loading", "unavailable"}:
            canvas_state = getattr(self._canvas_bridge, "state", CanvasState.LOADING)
            if canvas_state == CanvasState.READY:
                state = "ready"
        text, style = labels.get(state, labels["loading"])
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        label = localized_text(text, language)
        key = (label, style)
        if getattr(self, "_preview_badge_key", None) == key:
            return
        self._preview_badge_key = key
        self.preview_state_label.configure(text=label, style=style)

    def _advanced_tab_changed(self) -> None:
        try:
            if str(self.advanced_tabs.select()) == str(self.code_tab):
                self._refresh_code_preview()
            elif str(self.advanced_tabs.select()) in {str(self.issues_tab), str(self.navigation_tab), str(self.resources_tab)}:
                self._refresh_diagnostics()
        except (tk.TclError, AttributeError):
            pass

    def _init_instant_canvas(self) -> None:
        if self._canvas_host_frame is None:
            return
        # Optional WebView attach must not reset the main Tk preview badge.
        self._canvas_bridge.state = CanvasState.LOADING
        asset_root = self._project_images_dir()
        host = WebView2Host(
            self._canvas_host_frame,
            on_message=self._on_webview_message,
            on_state=self._on_webview_host_state,
            asset_root=asset_root,
        )
        self._canvas_host = host
        ok = host.initialize()
        if not ok:
            self._show_instant_unavailable(host.last_error or "即时预览内核不可用")
            return
        # Host reports ready asynchronously after Edge attaches.

    def _project_images_dir(self) -> Path:
        path = getattr(self, "spec_path", None)
        if isinstance(path, Path) and path.parent.is_dir():
            images = path.parent / "images"
            if images.is_dir():
                return images
        return IMAGE_DIR

    def _on_webview_host_state(self, state: str, detail: str) -> None:
        def apply() -> None:
            if state == "ready":
                self._canvas_bridge.mark_ready()
                self._show_compare_surfaces(False)
                self._push_instant_canvas(force_full=True)
                self._redraw_canvas()
                self._set_preview_badge("ready")
                self.status.configure(text="即时预览就绪")
            elif state == "unavailable":
                # Keep the Tk scene visible; WebView is optional.
                self._canvas_bridge.mark_unavailable(detail)
                self._show_compare_surfaces(False)
                self._redraw_canvas()
                self.log(f"WebView2 可选内核不可用（已使用 Tk 画布）: {detail}", logging.WARNING)
            else:
                self._canvas_bridge.mark_loading(detail)

        try:
            self.after(0, apply)
        except tk.TclError:
            pass

    def _show_instant_unavailable(self, detail: str) -> None:
        """WebView failed — fall back to Tk scene without blanking the main preview."""
        self._canvas_bridge.mark_unavailable(detail)
        if self._instant_unavailable_detail is not None:
            self._instant_unavailable_detail.configure(text=detail or "请点击「修复 WebView2」")
        self._show_compare_surfaces(False)
        self._redraw_canvas()
        self.status.configure(text="即时预览就绪（Tk 画布）")
        self.log(f"WebView2 可选内核不可用（已使用 Tk 画布）: {detail}", logging.WARNING)

    def _on_webview_message(self, raw: str) -> None:
        try:
            self.after(0, lambda: self._canvas_bridge.handle_web_message(raw))
        except tk.TclError:
            pass

    def _on_canvas_state(self, state: CanvasState, detail: str) -> None:
        # Tk scene owns the main badge; WebView LOADING/UNAVAILABLE must not clobber it.
        if state == CanvasState.READY:
            self._set_preview_badge("ready")

    def _on_canvas_outbound(self, message: dict) -> None:
        if self._canvas_host is not None and self._canvas_host.available:
            # Attach current editor options to load messages.
            if message.get("type") == "load":
                message = dict(message)
                message["options"] = self._canvas_options_payload()
            self._canvas_host.post_json(message)

    def _canvas_options_payload(self) -> dict:
        try:
            grid_size = max(1, int(self.grid_size_var.get()))
        except ValueError:
            grid_size = 8
        selected = list(getattr(self, "selected_ids", None) or [])
        if not selected and getattr(self, "selected_widget", None):
            selected = [self.selected_widget]
        return {
            "page": self.current_page,
            "selected_ids": selected,
            "layout_assist": bool(self._layout_assist),
            "grid_enabled": bool(self.grid_enabled.get()),
            "grid_size": grid_size,
        }

    def _push_canvas_options(self) -> None:
        if self._canvas_host is not None and self._canvas_host.available:
            self._canvas_host.post_json({"type": "options", "options": self._canvas_options_payload()})

    def _push_instant_canvas(self, *, force_full: bool = False) -> None:
        if self._canvas_bridge.state == CanvasState.UNAVAILABLE:
            return
        try:
            spec = self.read_spec()
        except (ValueError, json.JSONDecodeError, tk.TclError):
            return
        if self._canvas_host is not None:
            self._canvas_host.set_asset_root(self._project_images_dir())
        if force_full or self._canvas_bridge.revision == 0:
            self._canvas_bridge.load(spec, self._document.revision)
        else:
            self._canvas_bridge.sync_from_document(spec, self._document.revision)
        self._push_canvas_options()

    def _on_canvas_intent(self, intent: dict) -> None:
        if not isinstance(intent, dict):
            return
        kind = str(intent.get("type") or "")
        try:
            if kind == "select":
                ids = [str(item) for item in (intent.get("ids") or []) if item]
                self.selected_ids = ids
                self.selected_widget = ids[0] if ids else None
                self._update_property_panel()
                self._push_canvas_options()
                return
            if kind in {"move", "resize"}:
                self._apply_canvas_geometry_intent(intent)
                return
            if kind == "reparent":
                self._apply_canvas_reparent_intent(intent)
                return
        except (ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            self.status.configure(text=f"画布意图失败: {exc}")
            self.log(f"画布意图失败: {exc}", logging.ERROR)

    def _apply_canvas_geometry_intent(self, intent: dict) -> None:
        widget_id = str(intent.get("id") or "")
        if not widget_id:
            return
        self._push_history()
        spec = self.read_spec()
        page = self._project_page(spec)
        widgets = page.get("widgets", [])
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        if widget is None:
            return
        kind = str(intent.get("type"))
        if kind == "move":
            abs_x = int(intent.get("x", widget.get("x", 0)))
            abs_y = int(intent.get("y", widget.get("y", 0)))
            parent = widget_parent_id(widget)
            if parent and parent in by_id:
                px, py = widget_abs_xy(by_id[parent], widgets)
                abs_x -= px
                abs_y -= py
            if self.grid_enabled.get():
                abs_x = self._snap(abs_x)
                abs_y = self._snap(abs_y)
            widget["x"] = abs_x
            widget["y"] = abs_y
        else:
            width = max(1, int(intent.get("width", widget.get("width", 1))))
            height = max(1, int(intent.get("height", widget.get("height", 1))))
            if self.grid_enabled.get():
                width = max(1, self._snap(width))
                height = max(1, self._snap(height))
            widget["width"] = width
            widget["height"] = height
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self._push_instant_canvas()
        self._redraw_canvas(spec)
        self.status.configure(text=f"已更新 {widget_id}")

    def _apply_canvas_reparent_intent(self, intent: dict) -> None:
        widget_id = str(intent.get("id") or "")
        new_parent = str(intent.get("parent") or "")
        if not widget_id:
            return
        self._push_history()
        spec = self.read_spec()
        page = self._project_page(spec)
        widgets = page.get("widgets", [])
        by_id = widgets_by_id(widgets)
        widget = by_id.get(widget_id)
        if widget is None:
            return
        if new_parent and new_parent not in by_id:
            raise ValueError(f"未知父容器: {new_parent}")
        if new_parent:
            widget["parent"] = new_parent
        else:
            widget.pop("parent", None)
        self._write_project_page_widgets(spec, widgets)
        self._write_spec_to_editor(spec)
        self._push_instant_canvas()
        self._redraw_canvas(spec)

    def _write_project_page_widgets(self, spec: dict, widgets: list) -> None:
        if is_project_spec(spec):
            for page in spec.get("pages", []):
                if page.get("name") == self.current_page:
                    page["widgets"] = widgets
                    return
        spec["widgets"] = widgets

    def _repair_webview2(self) -> None:
        self.status.configure(text="正在修复 WebView2…")
        self.log("开始修复 WebView2")

        def worker() -> None:
            ok, status = repair_webview2(progress_callback=lambda m: self.after(0, lambda: self.status.configure(text=m)))
            def done() -> None:
                for line in status:
                    self.log(line)
                if ok:
                    if self._canvas_host is not None:
                        self._canvas_host.destroy()
                        self._canvas_host = None
                    self._init_instant_canvas()
                    self.status.configure(text="WebView2 修复完成，正在重新初始化即时预览")
                else:
                    self._show_instant_unavailable("；".join(status) or "修复失败")
            self.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    def _choose_language(self, language: str) -> None:
        self.language_var.set(language)
        self._set_language()

    def _set_language(self) -> None:
        language = self.language_var.get()
        for widget in self._walk_widgets(self):
            try:
                if widget in {self.language_combo, self.mode_combo, self.event_action_combo, self.event_page_combo, getattr(self, "image_align_combo", None), getattr(self, "scrollable_combo", None), getattr(self, "align_mode_combo", None), getattr(self, "align_target_combo", None), getattr(self, "parent_combo", None)}:
                    continue
                text = widget.cget("text")
            except (tk.TclError, AttributeError):
                continue
            if text:
                try:
                    widget.configure(text=localized_text(str(text), language))
                except tk.TclError:
                    pass
        for tab in self.left_notebook.tabs():
            current = self.left_notebook.tab(tab, "text")
            self.left_notebook.tab(tab, text=localized_text(current, language))
        seen_notebooks = set()
        for _group, notebook in self._workspace_panels.values():
            if str(notebook) in seen_notebooks:
                continue
            seen_notebooks.add(str(notebook))
            for tab in notebook.tabs():
                current = notebook.tab(tab, "text")
                notebook.tab(tab, text=localized_text(current, language))
        for menu, labels in getattr(self, "_toolbar_menus", []):
            for index, label in enumerate(labels):
                menu.entryconfigure(index, label=localized_text(label, language))
        if language == "English":
            self.mode_combo.configure(values=("Design", "Run"))
            if self.mode_var.get() in {"设计模式", "Design"}:
                self.mode_var.set("Design")
            else:
                self.mode_var.set("Run")
            self.event_action_combo.configure(values=("None", "Navigate", "Back"))
            action = self.event_action_var.get()
            self.event_action_var.set({"无": "None", "跳转页面": "Navigate", "返回上一页": "Back"}.get(action, action))
        else:
            self.mode_combo.configure(values=("设计模式", "运行模式"))
            self.mode_var.set({"Design": "设计模式", "Run": "运行模式"}.get(self.mode_var.get(), self.mode_var.get()))
            self.event_action_combo.configure(values=("无", "跳转页面", "返回上一页"))
            self.event_action_var.set({"None": "无", "Navigate": "跳转页面", "Back": "返回上一页"}.get(self.event_action_var.get(), self.event_action_var.get()))
        self._sync_image_align_combo()
        self._sync_scrollable_combo()
        self._sync_align_mode_combo()
        self._refresh_mode_buttons()
        self._refresh_preview_mode_buttons()
        self._refresh_page_list()

    def _set_readonly_text(self, widget: tk.Text, content: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")

    def _grid_changed(self) -> None:
        try:
            grid_size = max(1, int(self.grid_size_var.get()))
            self._settings.update(grid_enabled=self.grid_enabled.get(), grid_size=grid_size)
            self._save_settings()
            self._push_canvas_options()
            self._redraw_canvas()
        except ValueError:
            self.status.configure(text="网格大小必须是正整数")

    def _auto_rebuild_changed(self) -> None:
        self._settings["auto_rebuild_simulator"] = bool(self.auto_rebuild_var.get())
        self._save_settings()

    def _toggle_auto_rebuild(self) -> None:
        self.auto_rebuild_var.set(not self.auto_rebuild_var.get())
        self._auto_rebuild_changed()

    def _set_run_mode(self, run: bool) -> None:
        english = self.language_var.get() == "English"
        target = ("Run" if english else "运行模式") if run else ("Design" if english else "设计模式")
        if self.mode_var.get() == target:
            # Trace may not fire when the value is unchanged; still sync flags/UI.
            self._mode_changed()
            return
        self.mode_var.set(target)

    def _refresh_mode_buttons(self) -> None:
        if not hasattr(self, "design_mode_btn"):
            return
        running = self.mode_var.get() in {"运行模式", "Run"}
        try:
            self.design_mode_btn.configure(style="Segment.TButton" if running else "SegmentOn.TButton")
            self.run_mode_btn.configure(style="SegmentOn.TButton" if running else "Segment.TButton")
        except tk.TclError:
            pass

    def _set_canvas_scale_mode(self, mode: str) -> None:
        self._canvas_scale_mode = "actual" if mode == "actual" else "fit"
        self._refresh_scale_buttons()
        self._redraw_canvas()

    def _refresh_scale_buttons(self) -> None:
        actual = self._canvas_scale_mode == "actual"
        if getattr(self, "scale_mode_menu", None) is not None:
            self.scale_mode_menu.configure(text="缩放：1:1 ▾" if actual else "缩放：适应 ▾")
        if getattr(self, "fit_scale_btn", None) is not None:
            try:
                self.fit_scale_btn.configure(style="Segment.TButton" if actual else "SegmentOn.TButton")
                self.actual_scale_btn.configure(style="SegmentOn.TButton" if actual else "Segment.TButton")
            except tk.TclError:
                pass

    def _show_log(self) -> None:
        if self._log_expanded or not hasattr(self, "log_frame"):
            return
        self._log_expanded = True
        self.log_frame.pack(fill="x", padx=8, pady=(0, 4), before=self.status.master)

    def _hide_log(self) -> None:
        self._log_expanded = False
        if hasattr(self, "log_frame"):
            self.log_frame.pack_forget()

    def _toggle_log(self) -> None:
        if self._log_expanded:
            self._hide_log()
        else:
            self._show_log()

    def _pick_color(self, key: str) -> None:
        if self.run_mode:
            return
        current = self.style_vars[key].get().strip() or "#FFFFFF"
        _rgb, chosen = colorchooser.askcolor(color=current, parent=self, title=STYLE_PROPERTY_LABELS.get(key, key))
        if not chosen:
            return
        self.style_vars[key].set(str(chosen).upper())
        self._refresh_color_swatches()
        self._commit_properties()

    def _refresh_color_swatches(self) -> None:
        for key, swatch in getattr(self, "_color_swatches", {}).items():
            color = self.style_vars[key].get().strip() or "#cccccc"
            try:
                swatch.configure(background=color)
            except tk.TclError:
                try:
                    swatch.configure(background="#cccccc")
                except tk.TclError:
                    pass

    def _set_inspector_row_visible(self, key: str, visible: bool) -> None:
        for widget in self._inspector_rows.get(key, ()):
            if visible:
                widget.grid()
            else:
                widget.grid_remove()

    def _image_asset_names(self) -> tuple[str, ...]:
        if not IMAGE_DIR.exists():
            return ()
        suffixes = {".png", ".jpg", ".jpeg", ".gif", ".bmp"}
        return tuple(path.name for path in sorted(IMAGE_DIR.iterdir()) if path.is_file() and path.suffix.lower() in suffixes)

    def _refresh_asset_choices(self, current: str | None = None) -> None:
        if not hasattr(self, "property_entries") or "asset" not in self.property_entries:
            return
        names = self._image_asset_names()
        combo = self.property_entries["asset"]
        try:
            combo.configure(values=names)
        except tk.TclError:
            return
        if current:
            self.property_vars["asset"].set(current)

    def _browse_image_asset(self) -> None:
        if self.run_mode or not self.selected_widget:
            return
        path = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")])
        if not path:
            return
        try:
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            original_name = Path(path).name
            asset_name = english_asset_name(original_name)
            shutil.copy2(path, IMAGE_DIR / asset_name)
            self._refresh_asset_choices(asset_name)
            self._commit_properties()
            self.status.configure(text=f"已换图 images/{asset_name}")
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("换图失败", str(exc))

    def _refresh_place_buttons(self) -> None:
        active = self._place_tool.get("type") if self._place_tool else None
        for kind, button in getattr(self, "_palette_buttons", {}).items():
            try:
                button.configure(style="SegmentOn.TButton" if kind == active else "TButton")
            except tk.TclError:
                pass

    def _refresh_chrome_summary(self) -> None:
        if not hasattr(self, "chrome_summary"):
            return
        try:
            width = str(self.screen_width.get() or "?").strip() or "?"
            height = str(self.screen_height.get() or "?").strip() or "?"
        except (tk.TclError, AttributeError):
            width, height = "?", "?"
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        mode = localized_text("运行" if self.run_mode else "设计", language)
        dirty = localized_text("未保存" if self._dirty else "已保存", language)
        self.chrome_summary.configure(text=f"{width}×{height}  ·  {mode}  ·  {dirty}")

    def _image_align_label(self, value: str) -> str:
        mapping = {key: localized_text(label, self.language_var.get()) for key, label in IMAGE_ALIGN_CHOICES}
        return mapping.get(value, mapping["contain"])

    def _image_align_key(self, displayed: str) -> str:
        english = {localized_text(label, "English"): key for key, label in IMAGE_ALIGN_CHOICES}
        chinese = {label: key for key, label in IMAGE_ALIGN_CHOICES}
        if displayed in {"contain", "stretch", "cover", "center"}:
            return displayed
        return english.get(displayed) or chinese.get(displayed) or "contain"

    def _sync_image_align_combo(self) -> None:
        if not hasattr(self, "image_align_combo"):
            return
        labels = tuple(localized_text(label, self.language_var.get()) for _key, label in IMAGE_ALIGN_CHOICES)
        current = self._image_align_key(self.image_align_var.get())
        self.image_align_combo.configure(values=labels)
        self.image_align_var.set(self._image_align_label(current))

    def _scrollable_label(self, value: str) -> str:
        mapping = {key: localized_text(label, self.language_var.get()) for key, label in SCROLLABLE_CHOICES}
        return mapping.get(value, mapping["off"])

    def _scrollable_key(self, displayed: str) -> str:
        english = {localized_text(label, "English"): key for key, label in SCROLLABLE_CHOICES}
        chinese = {label: key for key, label in SCROLLABLE_CHOICES}
        if displayed in {"off", "on"}:
            return displayed
        return english.get(displayed) or chinese.get(displayed) or "off"

    def _sync_scrollable_combo(self) -> None:
        if not hasattr(self, "scrollable_combo"):
            return
        labels = tuple(localized_text(label, self.language_var.get()) for _key, label in SCROLLABLE_CHOICES)
        current = self._scrollable_key(self.scrollable_var.get())
        self.scrollable_combo.configure(values=labels)
        self.scrollable_var.set(self._scrollable_label(current))

    def _align_mode_label(self, value: str) -> str:
        mapping = {key: localized_text(label, self.language_var.get()) for key, label in ALIGN_MODE_CHOICES}
        return mapping.get(value, mapping["outside_right"])

    def _align_mode_key(self, displayed: str) -> str:
        english = {localized_text(label, "English"): key for key, label in ALIGN_MODE_CHOICES}
        chinese = {label: key for key, label in ALIGN_MODE_CHOICES}
        keys = {key for key, _label in ALIGN_MODE_CHOICES}
        if displayed in keys:
            return displayed
        return english.get(displayed) or chinese.get(displayed) or "outside_right"

    def _sync_align_mode_combo(self) -> None:
        if not hasattr(self, "align_mode_combo"):
            return
        labels = tuple(localized_text(label, self.language_var.get()) for _key, label in ALIGN_MODE_CHOICES)
        current = self._align_mode_key(self.align_mode_var.get())
        self.align_mode_combo.configure(values=labels)
        self.align_mode_var.set(self._align_mode_label(current))
        screen = localized_text("屏幕", self.language_var.get())
        if self.align_target_var.get() in {"屏幕", "Screen"}:
            self.align_target_var.set(screen)

    def _align_offset(self, variable: tk.StringVar) -> int:
        try:
            return int(str(variable.get()).strip() or "0")
        except (TypeError, ValueError, tk.TclError):
            return 0

    def _refresh_align_targets(self, spec: dict) -> None:
        if not hasattr(self, "align_target_combo"):
            return
        widgets = self._active_widgets(spec)
        ids = [str(widget.get("id", "")) for widget in ordered_widgets(widgets)]
        screen = localized_text("屏幕", self.language_var.get())
        values = (screen,) + tuple(ids)
        current = self.align_target_var.get()
        if current in {"屏幕", "Screen"}:
            current = screen
        parent = widget_parent_id(widgets_by_id(widgets).get(str(self.selected_widget or "")))
        if parent and current == screen and len(self.selected_ids or [self.selected_widget]) <= 1:
            current = parent
        self.align_target_combo.configure(values=values)
        self.align_target_var.set(current if current in values else screen)

    def _grid_size(self) -> int:
        try:
            return max(1, int(self.grid_size_var.get()))
        except (ValueError, tk.TclError):
            return 8

    def _snap(self, value: int) -> int:
        grid = self._grid_size()
        return int(round(value / grid) * grid) if self.grid_enabled.get() else value

    def _selected_widgets(self, spec: dict) -> list[dict]:
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        if self.selected_ids:
            found = [by_id[item] for item in self.selected_ids if item in by_id]
            if found:
                return found
        ordered = ordered_widgets(widgets)
        indexes = self.widget_list.curselection() if hasattr(self, "widget_list") else ()
        selected = [ordered[index] for index in indexes if index < len(ordered)]
        if selected:
            return selected
        return [widget for widget in widgets if widget.get("id") == self.selected_widget]

    def align_widgets(self, mode: str | None = None) -> None:
        if self.run_mode:
            return
        if mode is not None and not isinstance(mode, str):
            mode = None
        try:
            spec = self.read_spec()
            widgets = self._selected_widgets(spec)
            if not widgets:
                raise ValueError("请先在控件列表中选择一个或多个控件")
            mode = mode or self._align_mode_key(self.align_mode_var.get())
            ox = self._align_offset(self.align_offset_x) if hasattr(self, "align_offset_x") else 0
            oy = self._align_offset(self.align_offset_y) if hasattr(self, "align_offset_y") else 0
            self._push_history()
            if mode in {"hspace", "vspace"}:
                if len(widgets) < 3:
                    raise ValueError("等距分布至少需要选择三个控件")
                all_widgets = self._active_widgets(spec)
                axis, size = ("x", "width") if mode == "hspace" else ("y", "height")
                ordered = sorted(widgets, key=lambda item: widget_abs_xy(item, all_widgets)[0 if axis == "x" else 1])
                first, last = ordered[0], ordered[-1]
                first_abs = widget_abs_xy(first, all_widgets)
                last_abs = widget_abs_xy(last, all_widgets)
                start = (first_abs[0] if axis == "x" else first_abs[1]) + int(first.get(size, 0))
                end = last_abs[0] if axis == "x" else last_abs[1]
                gap = (end - start - sum(int(item.get(size, 0)) for item in ordered[1:-1])) / (len(ordered) - 1)
                cursor = start
                for widget in ordered[1:-1]:
                    cursor += gap
                    ax, ay = widget_abs_xy(widget, all_widgets)
                    if axis == "x":
                        self._set_abs_xy(widget, all_widgets, int(round(cursor)), ay)
                    else:
                        self._set_abs_xy(widget, all_widgets, ax, int(round(cursor)))
                    cursor += int(widget.get(size, 0))
            else:
                movers, reference = self._align_movers_and_reference(spec, widgets)
                horizontal = mode in {"left", "hcenter", "right", "outside_left", "outside_right"}
                vertical = mode in {"top", "vcenter", "bottom", "outside_top", "outside_bottom"}
                all_widgets = self._active_widgets(spec)
                for widget in movers:
                    ax, ay = widget_abs_xy(widget, all_widgets)
                    abs_widget = dict(widget)
                    abs_widget["x"], abs_widget["y"] = ax, ay
                    abs_ref = dict(reference)
                    if reference.get("id"):
                        rx, ry = widget_abs_xy(reference, all_widgets)
                        abs_ref["x"], abs_ref["y"] = rx, ry
                    nx, ny = aligned_widget_xy(abs_widget, abs_ref, mode, ox, oy)
                    if not (horizontal or ox):
                        nx = ax
                    if not (vertical or oy):
                        ny = ay
                    self._set_abs_xy(widget, all_widgets, nx, ny)
            # Alignment mutates geometry just like a drag or property edit.
            # Keep an already-running LVGL preview in sync instead of leaving
            # its shared frame at the pre-alignment position.
            live_updated = False
            if self._live_preview_matches(spec):
                for widget in widgets:
                    live_updated = self._send_live_geometry_pair(widget) or live_updated
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            if live_updated:
                self._schedule_live_snapshot_refresh(120, "应用对齐")
            current = next((item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget), None)
            if current is not None:
                self._update_property_panel(current)
            self.status.configure(text="已应用对齐")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"对齐失败: {exc}")

    def _align_movers_and_reference(self, spec: dict, widgets: list[dict]) -> tuple[list[dict], dict]:
        screen = spec["screen"]
        screen_box = {"x": 0, "y": 0, "width": int(screen["width"]), "height": int(screen["height"])}
        target = self.align_target_var.get() if hasattr(self, "align_target_var") else "屏幕"
        if target in {"屏幕", "Screen", localized_text("屏幕", self.language_var.get())}:
            return widgets, screen_box
        reference = next((item for item in self._active_widgets(spec) if str(item.get("id")) == target), None)
        if reference is None:
            raise ValueError("请选择对齐参照控件")
        movers = [item for item in widgets if item.get("id") != reference.get("id")]
        if not movers:
            raise ValueError("请另选一个控件作为要对齐的对象；参照物本身不会移动")
        return movers, reference

    def create_page_template(self, template: str) -> None:
        templates = {
            "home": [("title", "label", "主页", 16, 12, 180, 28), ("settings", "button", "设置", 16, 52, 120, 36)],
            "settings": [("title", "label", "设置", 16, 12, 180, 28), ("back", "button", "返回", 16, 52, 120, 36)],
            "list": [("title", "label", "列表", 16, 12, 180, 28), ("list_panel", "container", "", 16, 50, 240, 130)],
            "dialog": [("dialog", "container", "", 30, 40, 240, 140), ("title", "label", "提示", 48, 58, 160, 28), ("confirm", "button", "确认", 48, 130, 90, 32)],
        }
        if template not in templates:
            return
        def action(project):
            names = {page["name"] for page in project["pages"]}
            name, index = template, 2
            while name in names:
                name = f"{template}_{index}"
                index += 1
            widgets = []
            for wid, typ, text, x, y, width, height in templates[template]:
                item = {"id": wid, "type": typ, "x": x, "y": y, "width": width, "height": height}
                if text:
                    item["text"] = text
                widgets.append(item)
            if template == "home" and any(page["name"] == "settings" for page in project["pages"]):
                widgets[1]["events"] = {"clicked": {"action": "navigate", "page": "settings"}}
            if template == "settings":
                widgets[1]["events"] = {"clicked": {"action": "back"}}
            project["pages"].append({"name": name, "widgets": widgets})
            self.current_page = name
        self._page_mutation(action)

    def refresh_navigation_graph(self) -> None:
        canvas = self.navigation_canvas
        canvas.delete("all")
        try:
            project = normalize_project(self.read_spec())
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        pages = project["pages"]
        connected_pages = {project["initial_page"]}
        for page in pages:
            for widget in page.get("widgets", []):
                event = widget.get("events", {}).get("clicked", {})
                if event.get("action") == "navigate" and event.get("page") in {item["name"] for item in pages}:
                    connected_pages.update({page["name"], event["page"]})
        width = max(canvas.winfo_width(), 300)
        positions = {page["name"]: (40 + (index % 3) * max(105, (width - 80) // 3), 30 + (index // 3) * 90) for index, page in enumerate(pages)}
        for page in pages:
            for widget in page.get("widgets", []):
                event = widget.get("events", {}).get("clicked", {})
                if event.get("action") == "navigate" and event.get("page") in positions:
                    x1, y1 = positions[page["name"]]; x2, y2 = positions[event["page"]]
                    canvas.create_line(x1 + 70, y1 + 25, x2 + 70, y2 + 25, arrow="last", fill="#3478c9")
                elif event.get("action") == "back":
                    x1, y1 = positions[page["name"]]
                    canvas.create_text(x1 + 70, y1 + 62, text="← back", fill="#7a5b1c")
        for page in pages:
            x, y = positions[page["name"]]
            isolated = page["name"] not in connected_pages
            fill = "#d8ebff" if page["name"] == project["initial_page"] else ("#fff0d8" if isolated else "#ffffff")
            canvas.create_rectangle(x, y, x + 140, y + 50, fill=fill, outline="#c27a18" if isolated else "#3478c9")
            suffix = " (初始)" if page["name"] == project["initial_page"] else (" (孤立)" if isolated else "")
            canvas.create_text(x + 70, y + 25, text=page["name"] + suffix)

    def refresh_resources(self) -> None:
        try:
            spec = self.read_spec()
            project = normalize_project(spec)
            budget = resource_estimate(project, IMAGE_DIR)
            chars = project_text(project)
            font_lines = [f"资源预算：{budget['object_count']} 个 LVGL 对象（估算），{budget['asset_count']} 个图片资源，{budget['asset_bytes']:,} B 原始图片", f"当前 UI 字体清单：{len(chars)} 个字形", "（对象 RAM 由目标 LVGL 配置决定；模拟器将根据清单生成项目字体）", ""]
            font_lines.extend(f"U+{ord(char):04X}  {char if char != ' ' else '<space>'}" for char in chars)
            references = {}
            for page in project["pages"]:
                for widget in page.get("widgets", []):
                    if widget.get("type") == "image":
                        references.setdefault(Path(str(widget.get("asset", ""))).name, []).append(f"{page['name']}.{widget.get('id')}")
            lines = []
            for path in sorted(IMAGE_DIR.iterdir()) if IMAGE_DIR.exists() else []:
                if not path.is_file():
                    continue
                details = f"{path.name} | {path.suffix.lower()} | {path.stat().st_size} B"
                if Image is not None:
                    try:
                        with Image.open(path) as image:
                            details += f" | {image.width}×{image.height}" + (f" | {getattr(image, 'n_frames', 1)} 帧" if getattr(image, "n_frames", 1) > 1 else "")
                    except OSError:
                        details += " | 无法读取"
                uses = references.pop(path.name, [])
                resource_file = LVGL_ASSET_DIR / f"{image_symbol(path.name)}.c"
                conversion = "LVGL: 已转换" if resource_file.is_file() else "LVGL: 待转换"
                lines.append(details + (" | 引用: " + ", ".join(uses) if uses else " | 未使用") + f" | {conversion}")
            for asset, uses in references.items():
                lines.append(f"{asset} | 缺失文件 | 引用: {', '.join(uses)}")
            image_text = "\n".join(lines) if lines else "暂无图片资源"
            self._set_readonly_text(self.resources_view, "\n".join(font_lines) + "\n\n图片资源\n" + image_text)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._set_readonly_text(self.resources_view, f"无法读取资源: {exc}")

    def _convert_lvgl_resources(self, spec: dict) -> list[str]:
        """Convert referenced local images and bind the simulator profile to them."""
        project = normalize_project(spec)
        assets = sorted({Path(str(widget.get("asset", ""))).name for page in project["pages"] for widget in page.get("widgets", []) if widget.get("type") == "image" and widget.get("asset")})
        if not assets:
            return []
        gif_limits = {"省内存（240px）": 240, "平衡（320px）": 320, "清晰（480px）": 480}
        gif_max_width = gif_limits.get(self.gif_quality_var.get(), 320)
        self._settings["gif_quality"] = self.gif_quality_var.get()
        converted = []
        for asset in assets:
            result = convert_image_to_lvgl(IMAGE_DIR / asset, LVGL_ASSET_DIR, image_symbol(asset), gif_max_width)
            gif_note = (f"（GIF 动画已缩放为 {result.width}×{result.height}）" if result.animated_gif and result.gif_scaled
                        else "（保留 GIF 动画）" if result.animated_gif else "")
            converted.append(f"{asset} -> {result.output.name} {result.width}×{result.height}{gif_note}")
        profile = self._simulator_profile()
        profile["assets_dir"] = str(LVGL_ASSET_DIR)
        self._save_settings()
        return converted

    def convert_lvgl_resources(self) -> None:
        try:
            converted = self._convert_lvgl_resources(self.read_spec())
            self.refresh_resources()
            if converted:
                self.status.configure(text=f"已转换 {len(converted)} 个 LVGL 图片资源")
                self.log("LVGL 图片资源已转换: " + "; ".join(converted))
            else:
                self.status.configure(text="当前项目没有引用图片")
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"转换 LVGL 图片资源失败: {exc}")
            self.log(f"转换 LVGL 图片资源失败: {exc}", logging.ERROR)

    def refresh_issues(self) -> None:
        try:
            findings = analyze_project_issues(self.read_spec())
            self._set_readonly_text(self.issues_view, "\n".join(f"[{level}] {message}" for level, message in findings))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._set_readonly_text(self.issues_view, f"[错误] {exc}")

    def _load_component_library(self) -> list[dict]:
        try:
            data = json.loads(COMPONENT_LIBRARY_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _refresh_component_library(self) -> None:
        self.component_list.delete(0, "end")
        query = self.component_filter_var.get().strip().lower() if hasattr(self, "component_filter_var") else ""
        self._visible_library_components = [item for item in self._load_component_library() if not query or query in str(item.get("name", "")).lower()]
        try:
            project = self.read_spec()
            references = [str(w.get("component", "")) for w in self._active_widgets(project) if w.get("type") == "component"]
        except (ValueError, TypeError, json.JSONDecodeError):
            references = []
        for component in self._visible_library_components:
            name = str(component.get("name", "component"))
            self.component_list.insert("end", f"{name}  {component.get('width', 0)}×{component.get('height', 0)}  · 已引用 {references.count(name)}")

    def save_declared_component(self) -> None:
        try:
            components = self.read_spec().get("components", [])
            if not components:
                raise ValueError("当前项目没有已声明组件")
            name = simpledialog.askstring("收藏组件", "输入要收藏的组件名称：", initialvalue=str(components[0].get("name", "")), parent=self)
            component = next((item for item in components if item.get("name") == name), None)
            if component is None:
                raise ValueError("未找到该组件")
            library = [item for item in self._load_component_library() if item.get("name") != component["name"]]
            library.append(copy.deepcopy(component))
            COMPONENT_LIBRARY_PATH.write_text(json.dumps(library, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self._refresh_component_library()
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"收藏组件失败: {exc}")

    def add_favorite_component(self, place: bool = False) -> None:
        selection = self.component_list.curselection()
        if not selection:
            self.status.configure(text="请先选择收藏组件")
            return
        library = getattr(self, "_visible_library_components", self._load_component_library())
        component = copy.deepcopy(library[selection[0]])
        def action(project):
            if not any(item.get("name") == component.get("name") for item in project.get("components", [])):
                project.setdefault("components", []).append(component)
        self._page_mutation(action)
        if place:
            self._start_component_placement(str(component.get("name", "")))

    def _start_component_placement(self, name: str) -> None:
        if not name or self.run_mode:
            return
        self._place_tool = {"type": "component", "component": name}
        self.canvas.configure(cursor="crosshair")
        self._refresh_place_buttons()
        self.status.configure(text=f"在画布点击放置组件「{name}」")

    def _walk_widgets(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk_widgets(child)

    def _set_dirty(self, dirty: bool = True) -> None:
        self._dirty = dirty
        self.title(("* " if dirty else "") + "UI 生产力工具")
        self._refresh_chrome_summary()

    def _schedule_auto_preview(self, _event: tk.Event | None = None) -> None:
        if not self.auto_preview_var.get():
            self._set_dirty(True)
            return
        self._set_dirty(True)
        if self._preview_job is not None:
            try:
                self.after_cancel(self._preview_job)
            except tk.TclError:
                pass
        self._preview_job = self.after(200, self._auto_preview)

    def _schedule_json_import(self, _event: tk.Event | None = None) -> None:
        if self._json_sync_guard or self._history_suspended:
            return
        self._set_dirty(True)
        if self._json_import_job is not None:
            try:
                self.after_cancel(self._json_import_job)
            except tk.TclError:
                pass
        self._json_import_job = self.after(400, self._import_json_from_editor)

    def _import_json_from_editor(self) -> None:
        self._json_import_job = None
        try:
            previous = copy.deepcopy(self._document.spec)
            data = json.loads(self.editor.get("1.0", "end"))
            data["framework"] = "lvgl"
            data["lvgl_version"] = "9"
            data.pop("qt_version", None)
            try:
                data["screen"] = {"width": int(self.screen_width.get()), "height": int(self.screen_height.get())}
            except ValueError:
                pass
            validate_spec(data)
            self._document.replace(data)
            if is_project_spec(data):
                names = [page.get("name") for page in data["pages"]]
                if self.current_page not in names:
                    self.current_page = data.get("initial_page")
            # `styles` is a hot field too.  DSL edits bypass the property
            # inspector, so mirror supported part/state changes over IPC here.
            if self._live_preview_matches(data):
                old_widgets = {str(item.get("id")): item for item in self._active_widgets(previous)}
                for widget in self._active_widgets(data):
                    old = old_widgets.get(str(widget.get("id")))
                    if old and old.get("styles") != widget.get("styles"):
                        self._send_live_styles(widget,
                            old.get("style", {}) if isinstance(old.get("style"), dict) else {},
                            old.get("styles", []) if isinstance(old.get("styles"), list) else [])
            self.render_preview(data)
        except (ValueError, json.JSONDecodeError) as exc:
            self._document.json_error = str(exc)
            self.status.configure(text=f"JSON 未完成，画布保留上一份页面: {exc}")

    def _auto_preview(self) -> None:
        self._preview_job = None
        try:
            spec = self.read_spec()
            self._refresh_page_list(spec)
            self._refresh_widget_list(spec)
            # Editing must never start or supersede LVGL builds.
            if self._validation_armed and self._simulator_running():
                self._close_stale_simulator(spec)
            self._push_instant_canvas()
            self._redraw_canvas(spec)
        except tk.TclError:
            pass
        except (ValueError, json.JSONDecodeError):
            pass

    def log(self, message: str, level: int = logging.INFO) -> None:
        now = time.monotonic()
        # Tk can re-emit selection notifications after a programmatic refresh.
        # Suppress identical bursts; keep distinct diagnostics intact.
        if message == self._last_log_message and now - self._last_log_at < 0.5:
            return
        self._last_log_message, self._last_log_at = message, now
        self.logger.log(level, message)
        if hasattr(self, "log_view"):
            self.log_view.configure(state="normal")
            self.log_view.insert("end", message + "\n")
            line_count = int(float(self.log_view.index("end-1c")))
            if line_count > 2000:
                self.log_view.delete("1.0", "200.0")
            self.log_view.see("end")
            self.log_view.configure(state="disabled")
            if level >= logging.ERROR:
                self._show_log()

    def _load_text(self, content: str) -> None:
        self._history.clear()
        self._redo_history.clear()
        self._json_sync_guard = True
        try:
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", content)
        finally:
            self._json_sync_guard = False
        try:
            data = json.loads(content)
            data["framework"] = "lvgl"
            data["lvgl_version"] = "9"
            data.pop("qt_version", None)
            project = normalize_project(data)
            self.current_page = project["initial_page"]
            self.framework_var.set("lvgl")
            self.target_version_var.set("LVGL 9")
            screen = data.get("screen", {"width": 320, "height": 240})
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, str(screen.get("width", 320)))
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, str(screen.get("height", 240)))
            data["screen"] = {"width": int(screen.get("width", 320)), "height": int(screen.get("height", 240))}
            try:
                validate_spec(data)
            except ValueError:
                data["framework"] = "lvgl"
                data["lvgl_version"] = "9"
                validate_spec(data)
            self._document.replace(data)
        except (ValueError, json.JSONDecodeError) as exc:
            self._document.json_error = str(exc)
        self.log("已加载 DSL 内容")
        self.render_preview()
        self._set_dirty(False)

    def _project_page(self, project: dict) -> dict:
        if not is_project_spec(project):
            return project
        page = next(item for item in project["pages"] if item.get("name") == self.current_page)
        return {"page": f"page_{page['name']}", "framework": "lvgl", "lvgl_version": "9", "screen": copy.deepcopy(project["screen"]), "components": copy.deepcopy(project.get("components", [])), "widgets": page.get("widgets", [])}

    def _active_widgets(self, spec: dict) -> list:
        return self._project_page(spec).get("widgets", [])

    def _widget_abs_xy(self, widget: dict, widgets: list | None = None) -> tuple[int, int]:
        return widget_abs_xy(widget, widgets if widgets is not None else [widget])

    def _layout_dimension(self, value: object, available: float, *, content: float = 24.0) -> float:
        """Resolve the dimension forms accepted by the LVGL DSL for Tk wireframes."""
        if isinstance(value, (int, float)):
            return max(0.0, float(value))
        if isinstance(value, str):
            raw = value.strip().lower()
            if raw == "content":
                return max(1.0, content)
            if raw.endswith("%"):
                try:
                    return max(0.0, available * float(raw[:-1]) / 100.0)
                except ValueError:
                    return 1.0
            try:
                return max(0.0, float(raw))
            except ValueError:
                return 1.0
        return 1.0

    def _layout_widget_size(self, widget: dict, widgets: list, seen: set[str] | None = None) -> tuple[float, float]:
        """Approximate LVGL pixel/content/% sizing without making preview fragile."""
        seen = set() if seen is None else set(seen)
        widget_id = str(widget.get("id", ""))
        screen_w, screen_h = getattr(self, "_layout_screen_size", (320.0, 240.0))
        parent = widgets_by_id(widgets).get(widget_parent_id(widget))
        if parent is not None and str(parent.get("id", "")) not in seen:
            seen.add(widget_id)
            available_w, available_h = self._layout_widget_size(parent, widgets, seen)
        else:
            available_w, available_h = float(screen_w), float(screen_h)
        text = str(widget.get("text", ""))
        longest = max((len(line) for line in text.splitlines()), default=0)
        content_w = max(24.0, longest * 8.0 + 10.0)
        content_h = max(18.0, len(text.splitlines()) * 18.0 + 6.0)
        return (
            self._layout_dimension(widget.get("width", 0), available_w, content=content_w),
            self._layout_dimension(widget.get("height", 0), available_h, content=content_h),
        )

    @staticmethod
    def _intersect_rect(first: tuple[float, float, float, float], second: tuple[float, float, float, float]) -> tuple[float, float, float, float] | None:
        left = max(first[0], second[0])
        top = max(first[1], second[1])
        right = min(first[2], second[2])
        bottom = min(first[3], second[3])
        if left >= right or top >= bottom:
            return None
        return (left, top, right, bottom)

    def _widget_clip_rect(self, widget: dict, widgets: list) -> tuple[float, float, float, float] | None:
        ax, ay = widget_abs_xy(widget, widgets)
        width, height = self._layout_widget_size(widget, widgets)
        box = (float(ax), float(ay), float(ax) + width, float(ay) + height)
        parent = widget_parent_id(widget)
        by_id = widgets_by_id(widgets)
        while parent:
            node = by_id.get(parent)
            if node is None:
                break
            px, py = widget_abs_xy(node, widgets)
            parent_width, parent_height = self._layout_widget_size(node, widgets)
            clipped = self._intersect_rect(box, (float(px), float(py), float(px) + parent_width, float(py) + parent_height))
            if clipped is None:
                return None
            box = clipped
            parent = widget_parent_id(node)
        return box

    def _set_abs_xy(self, widget: dict, widgets: list, abs_x: float, abs_y: float) -> None:
        parent = widget_parent_id(widget)
        if parent:
            node = widgets_by_id(widgets).get(parent)
            px, py = widget_abs_xy(node, widgets) if node else (0, 0)
            widget["x"] = int(round(abs_x - px))
            widget["y"] = int(round(abs_y - py))
        else:
            widget["x"] = int(round(abs_x))
            widget["y"] = int(round(abs_y))

    def _set_parent_keeping_abs(self, widget: dict, widgets: list, parent_id: str | None) -> None:
        ax, ay = widget_abs_xy(widget, widgets)
        if parent_id:
            widget["parent"] = parent_id
        else:
            widget.pop("parent", None)
        self._set_abs_xy(widget, widgets, ax, ay)

    def _deepest_container_at(self, widgets: list, x: float, y: float, exclude: set[str] | None = None) -> dict | None:
        exclude = exclude or set()
        hit = None
        for widget in ordered_widgets(widgets):
            if widget.get("type") not in CONTAINER_TYPES:
                continue
            wid = str(widget.get("id", ""))
            if wid in exclude:
                continue
            clip = self._widget_clip_rect(widget, widgets)
            if clip and clip[0] <= x <= clip[2] and clip[1] <= y <= clip[3]:
                hit = widget
        return hit

    def _parent_bounds(self, widget: dict, spec: dict) -> tuple[int, int]:
        widgets = self._active_widgets(spec)
        parent = widgets_by_id(widgets).get(widget_parent_id(widget))
        if parent:
            return int(parent.get("width", 0)), int(parent.get("height", 0))
        screen = spec["screen"]
        return int(screen["width"]), int(screen["height"])

    def _page_parent_label(self) -> str:
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        return localized_text(PAGE_PARENT_LABEL, language)

    def _refresh_parent_choices(self, widget: dict | None, spec: dict | None = None) -> None:
        if not hasattr(self, "parent_combo"):
            return
        page_label = self._page_parent_label()
        if widget is None:
            self.parent_combo.configure(values=(page_label,))
            self.parent_var.set(page_label)
            return
        try:
            spec = spec or self.read_spec()
        except (ValueError, TypeError, json.JSONDecodeError):
            spec = None
        widgets = self._active_widgets(spec) if spec else []
        forbid = descendant_ids(str(widget.get("id", "")), widgets)
        choices = [page_label]
        for item in widgets:
            if item.get("type") in CONTAINER_TYPES and str(item.get("id", "")) not in forbid:
                choices.append(str(item.get("id")))
        self.parent_combo.configure(values=tuple(choices))
        parent = widget_parent_id(widget)
        self.parent_var.set(parent if parent in choices else page_label)

    def _show_widget_list_hint(self, empty: bool) -> None:
        if not hasattr(self, "widget_list_hint"):
            return
        if empty:
            self.widget_list_hint.pack(fill="x", pady=(4, 0), before=self.widget_list)
        else:
            self.widget_list_hint.pack_forget()

    def _refresh_page_list(self, spec: dict | None = None) -> None:
        if not hasattr(self, "page_list"):
            return
        try:
            spec = spec or self.read_spec()
            project = normalize_project(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        names = [str(page.get("name")) for page in project["pages"]]
        if self.current_page not in names:
            self.current_page = project["initial_page"]
        index = names.index(self.current_page)
        with self.page_list.syncing():
            self.page_list.delete(0, "end")
            for name in names:
                initial = name == project["initial_page"]
                suffix = "  (initial)" if initial and self.language_var.get() == "English" else ("  (初始)" if initial else "")
                self.page_list.insert("end", name + suffix, tags=("initial",) if initial else ())
            self.page_list.selection_set(index)
            self.page_list.see(index)
        self.event_page_combo.configure(values=tuple(names))

    def _page_list_selected(self, _event: tk.Event) -> None:
        if self.run_mode:
            # Never refresh here — it re-enters and freezes the UI (未响应).
            return
        if getattr(self.page_list, "_sync_depth", 0):
            return
        selection = self.page_list.curselection()
        if not selection:
            return
        try:
            project = normalize_project(self.read_spec())
            page_name = project["pages"][selection[0]]["name"]
            if page_name == self.current_page:
                return
            self.current_page = page_name
            self.selected_widget = None
            self.selected_ids = []
            self.selected_image_widget = None
            self._update_property_panel()
            self.render_preview()
            self.log(f"切换编辑页面: {self.current_page}")
        except (ValueError, TypeError, json.JSONDecodeError, IndexError):
            pass

    def _page_mutation(self, action) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        try:
            raw = self.read_spec()
            project = normalize_project(raw)
            self._push_history()
            action(project)
            validate_spec(project)
            self._write_spec_to_editor(project)
            self.render_preview(project)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"页面操作失败: {exc}")
            self.log(f"页面操作失败: {exc}", logging.ERROR)

    def _new_page(self) -> None:
        def action(project):
            names = {page["name"] for page in project["pages"]}
            name = "page_2"
            index = 2
            while name in names:
                index += 1
                name = f"page_{index}"
            project["pages"].append({"name": name, "widgets": []})
            self.current_page = name
        self._page_mutation(action)

    def _duplicate_page(self) -> None:
        if not self.current_page:
            return
        def action(project):
            source = next(page for page in project["pages"] if page["name"] == self.current_page)
            names = {page["name"] for page in project["pages"]}
            name = self.current_page + "_copy"
            index = 2
            while name in names:
                name = f"{self.current_page}_copy_{index}"
                index += 1
            duplicate = copy.deepcopy(source)
            duplicate["name"] = name
            project["pages"].append(duplicate)
            self.current_page = name
        self._page_mutation(action)

    def _delete_page(self) -> None:
        if not self.current_page:
            return
        def action(project):
            if len(project["pages"]) <= 1:
                raise ValueError("至少需要保留一个页面")
            deleted = self.current_page
            if any(event.get("action") == "navigate" and event.get("page") == deleted for page in project["pages"] for widget in page.get("widgets", []) for event in [widget.get("events", {}).get("clicked", {})] if isinstance(event, dict)):
                raise ValueError(f"页面仍被导航引用: {deleted}")
            project["pages"] = [page for page in project["pages"] if page["name"] != deleted]
            if project["initial_page"] == deleted:
                project["initial_page"] = project["pages"][0]["name"]
            self.current_page = project["initial_page"]
        self._page_mutation(action)

    def _rename_page(self) -> None:
        if not self.current_page:
            return
        requested = simpledialog.askstring("重命名页面", "输入新的页面名称：", initialvalue=self.current_page, parent=self)
        if requested is None:
            return
        requested = requested.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", requested):
            self.status.configure(text="页面名必须是合法标识符")
            return
        old_name = self.current_page
        if requested == old_name:
            return
        def action(project):
            if any(page.get("name") == requested for page in project["pages"]):
                raise ValueError(f"页面名已存在: {requested}")
            for page in project["pages"]:
                if page.get("name") == old_name:
                    page["name"] = requested
            if project["initial_page"] == old_name:
                project["initial_page"] = requested
            for page in project["pages"]:
                for widget in page.get("widgets", []):
                    event = widget.get("events", {}).get("clicked")
                    if isinstance(event, dict) and event.get("action") == "navigate" and event.get("page") == old_name:
                        event["page"] = requested
            self.current_page = requested
        self._page_mutation(action)

    def _set_initial_page(self) -> None:
        if not self.current_page:
            return
        self._page_mutation(lambda project: project.__setitem__("initial_page", self.current_page))

    def _mode_changed(self) -> None:
        self.run_mode = self.mode_var.get() in {"运行模式", "Run"}
        self._drag_state = None
        if not self.run_mode:
            self._runtime_history.clear()
        self._refresh_mode_buttons()
        self._update_mode_controls()
        if self.run_mode:
            self._cancel_widget_placement(silent=True)
            try:
                self.canvas.configure(cursor="hand2")
                self.canvas.focus_set()
            except tk.TclError:
                pass
        else:
            try:
                self.canvas.configure(cursor="")
            except tk.TclError:
                pass
        self.status.configure(
            text="运行模式：点画布上的按钮可跳转，开关/复选框可切换，滑块可拖动"
            if self.run_mode
            else "设计模式：可拖动和调整控件"
        )
        self._refresh_chrome_summary()
        self._redraw_canvas()

    def _refresh_widget_list(self, spec: dict | None = None) -> None:
        if not hasattr(self, "widget_list"):
            return
        try:
            spec = spec or self.read_spec()
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        widgets = self._active_widgets(spec)
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        with self.widget_list.syncing():
            self.widget_list.delete(0, "end")
            for widget in ordered_widgets(widgets):
                widget_id = str(widget.get("id", ""))
                type_name = WIDGET_TYPE_LABELS.get(str(widget.get("type", "")), str(widget.get("type", "")))
                kind = localized_text(type_name, language)
                self.widget_list.insert("end", widget_id, values=(kind,), tags=(str(widget.get("type", "")),), parent=widget_parent_id(widget))
        self._show_widget_list_hint(not widgets)
        ids = [str(widget.get("id", "")) for widget in ordered_widgets(widgets)]
        if hasattr(self.widget_list, "set_heading"):
            self.widget_list.set_heading("#0", localized_text("名称", language))
            self.widget_list.set_heading("kind", localized_text("类型", language))
        if self.selected_widget and self.selected_widget not in self.selected_ids:
            self.selected_ids = [self.selected_widget]
        keep = [widget_id for widget_id in self.selected_ids if widget_id in ids]
        if self.selected_widget in ids and self.selected_widget not in keep:
            keep.append(self.selected_widget)
        self.selected_ids = keep
        if self.selected_widget not in ids:
            self.selected_widget = keep[-1] if keep else None
        indexes = tuple(ids.index(widget_id) for widget_id in keep)
        if indexes:
            self.widget_list.selection_set_indexes(indexes)
            self.widget_list.see(indexes[-1])
        if self.selected_widget in ids:
            by_id = widgets_by_id(widgets)
            self._update_property_panel(by_id.get(self.selected_widget))
        self._refresh_align_targets(spec)

    def _update_property_panel(self, widget: dict | None = None) -> None:
        if not hasattr(self, "property_vars"):
            return
        self._property_panel_lock = True
        try:
            self._fill_property_panel(widget)
        finally:
            self._property_panel_lock = False

    def _fill_property_panel(self, widget: dict | None = None) -> None:
        try:
            selected = self._selected_widgets(self.read_spec()) if widget is not None else []
        except (ValueError, TypeError, json.JSONDecodeError):
            selected = []
        multi = len(selected) > 1
        for key, variable in self.property_vars.items():
            default = 0 if key in {"x", "y", "width", "height"} else ""
            values = [item.get(key, default) for item in selected] if multi else []
            value = "" if widget is None else (str(values[0]) if values and all(item == values[0] for item in values) else "" if values else str(widget.get(key, default)))
            if key == "type" and widget is not None:
                type_name = WIDGET_TYPE_LABELS.get(value, value)
                variable.set(localized_text(type_name, self.language_var.get()))
            else:
                variable.set(value)
        self._refresh_parent_choices(widget)
        style = widget.get("style", {}) if widget else {}
        for key, variable in self.style_vars.items():
            values = [item.get("style", {}).get(key, "") if isinstance(item.get("style", {}), dict) else "" for item in selected] if multi else []
            variable.set("" if not widget else (str(values[0]) if values and all(item == values[0] for item in values) else "" if values else str(style.get(key, ""))))
        for key, variable in self.slider_vars.items():
            defaults = {"min_value": 0, "max_value": 100, "value": 0}
            variable.set("" if not widget or widget.get("type") not in {"slider", "bar", "arc"} else str(widget.get(key, defaults[key])))
        align = "contain" if not widget or widget.get("type") != "image" else str(widget.get("image_align", "contain"))
        self.image_align_var.set(self._image_align_label(align))
        scrollable = "on" if widget and widget.get("type") in CONTAINER_TYPES and widget.get("scrollable") else "off"
        self.scrollable_var.set(self._scrollable_label(scrollable))
        events = widget.get("events", {}) if widget else {}
        action = events.get("clicked", {}) if isinstance(events, dict) else {}
        if action.get("action") == "navigate":
            self.event_action_var.set("Navigate" if self.language_var.get() == "English" else "跳转页面")
            self.event_page_var.set(str(action.get("page", "")))
        elif action.get("action") == "back":
            self.event_action_var.set("Back" if self.language_var.get() == "English" else "返回上一页")
            self.event_page_var.set("")
        else:
            self.event_action_var.set("None" if self.language_var.get() == "English" else "无")
            self.event_page_var.set("")
        widget_type = str(widget.get("type", "")) if widget else ""
        empty = widget is None
        if hasattr(self, "inspector_hint"):
            if empty:
                self.inspector_hint.grid()
            else:
                self.inspector_hint.grid_remove()
        if hasattr(self, "apply_properties_button"):
            if empty:
                self.apply_properties_button.grid_remove()
            else:
                self.apply_properties_button.grid()
        for key in ("id", "type", "geometry", "parent"):
            self._set_inspector_row_visible(key, not empty)
        def set_enabled(control: tk.Widget, enabled: bool, readonly: bool = False) -> None:
            try:
                control.configure(state=("readonly" if enabled and readonly else "normal" if enabled else "disabled"))
            except tk.TclError:
                pass
        visibility = {
            "text": widget_type in {"label", "button", "checkbox", "dropdown", "roller", "textarea"},
            "asset": widget_type == "image",
            "component": widget_type == "component",
            "min_value": widget_type in {"slider", "bar", "arc"},
            "max_value": widget_type in {"slider", "bar", "arc"},
            "value": widget_type in {"slider", "bar", "arc"},
            "indicator_color": widget_type in {"slider", "bar", "arc", "switch"},
            "knob_color": widget_type == "slider",
            "image_align": widget_type == "image",
            "scrollable": widget_type in CONTAINER_TYPES,
            "clicked": widget_type == "button",
            "target_page": widget_type == "button",
        }
        for key in ("bg_color", "text_color", "font_size", "border_color", "border_width", "radius", "opa", "pad_all"):
            visibility[key] = not empty
        for key, visible in visibility.items():
            self._set_inspector_row_visible(key, visible)
        if widget_type == "image":
            self._refresh_asset_choices(str(widget.get("asset", "")))
        for key in ("id", "type", "x", "y", "width", "height"):
            set_enabled(self.property_entries[key], not empty, readonly=key in {"id", "type"})
        set_enabled(self.parent_combo, not empty, readonly=True)
        for key in ("text", "asset", "component"):
            set_enabled(self.property_entries[key], bool(widget) and visibility.get(key, False))
        for key, entry in self.style_entries.items():
            set_enabled(entry, bool(widget) and (key not in {"indicator_color", "knob_color"} or widget_type == "slider"))
        for entry in self.slider_entries.values():
            set_enabled(entry, widget_type == "slider")
        set_enabled(self.image_align_combo, widget_type == "image", readonly=True)
        set_enabled(self.scrollable_combo, widget_type in CONTAINER_TYPES, readonly=True)
        set_enabled(self.event_action_combo, widget_type == "button", readonly=True)
        set_enabled(self.event_page_combo, widget_type == "button", readonly=True)
        self._refresh_color_swatches()

    def _widget_list_selected(self, _event: tk.Event) -> None:
        if self.run_mode or getattr(self.widget_list, "_sync_depth", 0):
            return
        selection = self.widget_list.curselection()
        if not selection:
            return
        try:
            spec = self.read_spec()
            widgets = self._active_widgets(spec)
            ordered = ordered_widgets(widgets)
            self.selected_ids = [str(ordered[index].get("id", "")) for index in selection if index < len(ordered)]
            widget = ordered[selection[-1]]
            self.selected_widget = widget.get("id")
            if widget.get("type") == "image":
                self.selected_image_widget = self.selected_widget
            else:
                self.selected_image_widget = None
            self._update_property_panel(widget)
            self._select_workspace_panel(self.widget_tab)
            self._select_widget_in_editor(self.selected_widget)
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError, IndexError):
            pass

    def _snapshot(self) -> tuple:
        return (copy.deepcopy(self._document.spec), self.screen_width.get(), self.screen_height.get(), self.current_page)

    def _restore_snapshot(self, snapshot: tuple) -> None:
        self._history_suspended = True
        try:
            spec, width, height, page = snapshot
            self.current_page = page
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, width)
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, height)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
        finally:
            self._history_suspended = False

    def _push_history(self) -> None:
        if not self._history_suspended:
            self._history.append(self._snapshot())
            self._history = self._history[-50:]
            self._redo_history.clear()

    def _undo_edit(self, event: tk.Event | None = None) -> str | None:
        if event is not None and event.widget is self.editor:
            try:
                self.editor.edit_undo()
            except tk.TclError:
                pass
            return "break"
        if not self._history:
            return None
        self._redo_history.append(self._snapshot())
        self._restore_snapshot(self._history.pop())
        self.status.configure(text="已撤销上一步操作")
        return "break"

    def _redo_edit(self, event: tk.Event | None = None) -> str | None:
        if event is not None and event.widget is self.editor:
            try:
                self.editor.edit_redo()
            except tk.TclError:
                pass
            return "break"
        if not self._redo_history:
            return None
        self._history.append(self._snapshot())
        self._restore_snapshot(self._redo_history.pop())
        self.status.configure(text="已重做操作")
        return "break"

    def _commit_properties(self, _event: tk.Event | None = None) -> None:
        if self._property_panel_lock or self.run_mode or not self.selected_widget:
            return
        self._apply_properties()

    def _apply_properties(self) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        if not self.selected_widget:
            self.status.configure(text="请先选择一个控件")
            return
        simulator_was_running = self._simulator_running()
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget)
            targets = self._selected_widgets(spec)
            if len(targets) > 1:
                self._push_history()
                for key in ("x", "y", "width", "height"):
                    value = self.property_vars[key].get().strip()
                    if value:
                        for target in targets:
                            target[key] = int(value)
                style_values = {key: variable.get().strip() for key, variable in self.style_vars.items()}
                for target in targets:
                    style = copy.deepcopy(target.get("style", {})) if isinstance(target.get("style", {}), dict) else {}
                    for key, value in style_values.items():
                        if value:
                            style[key] = int(value) if key in {"border_width", "radius", "opa", "pad_all", "font_size"} else value
                    if style:
                        target["style"] = style
                validate_spec(spec)
                self._write_spec_to_editor(spec)
                self.render_preview(spec)
                self.status.configure(text=f"已批量应用布局/样式到 {len(targets)} 个控件")
                return
            previous_widget = copy.deepcopy(widget)
            previous_style = copy.deepcopy(widget.get("style", {})) if isinstance(widget.get("style", {}), dict) else {}
            previous_styles = copy.deepcopy(widget.get("styles", [])) if isinstance(widget.get("styles", []), list) else []
            live_base_matches = self._live_preview_matches(spec)
            self._push_history()
            page_label = self._page_parent_label()
            chosen = self.parent_var.get() if hasattr(self, "parent_var") else page_label
            new_parent = None if chosen in {page_label, PAGE_PARENT_LABEL, "(Page)", ""} else chosen
            if widget_parent_id(widget) != (new_parent or ""):
                self._set_parent_keeping_abs(widget, self._active_widgets(spec), new_parent)
            for key in ("x", "y", "width", "height"):
                widget[key] = int(self.property_vars[key].get())
            for key in ("text", "asset", "component"):
                value = self.property_vars[key].get()
                if value:
                    widget[key] = value
                elif key in widget:
                    widget.pop(key)
            style = {}
            for key, variable in self.style_vars.items():
                value = variable.get().strip()
                if not value:
                    continue
                style[key] = int(value) if key in {"border_width", "radius", "opa", "pad_all", "font_size"} else value
            if style:
                widget["style"] = style
            else:
                widget.pop("style", None)
            if widget.get("type") in {"slider", "bar", "arc"}:
                for key, variable in self.slider_vars.items():
                    value = variable.get().strip()
                    if value:
                        widget[key] = int(value)
                    else:
                        widget.pop(key, None)
            if widget.get("type") == "image":
                widget["image_align"] = self._image_align_key(self.image_align_var.get())
            if widget.get("type") in CONTAINER_TYPES:
                if self._scrollable_key(self.scrollable_var.get()) == "on":
                    widget["scrollable"] = True
                else:
                    widget.pop("scrollable", None)
            action_name = self.event_action_var.get()
            if action_name not in {"无", "None"}:
                if not is_project_spec(spec):
                    raise ValueError("点击跳转需要使用多页面项目 DSL")
                if widget.get("type") != "button":
                    raise ValueError("点击动作目前只支持按钮控件")
                if action_name in {"跳转页面", "Navigate"}:
                    target = self.event_page_var.get().strip()
                    if not target:
                        raise ValueError("请选择目标页面")
                    widget.setdefault("events", {})["clicked"] = {"action": "navigate", "page": target}
                else:
                    widget.setdefault("events", {})["clicked"] = {"action": "back"}
            elif "events" in widget:
                widget["events"].pop("clicked", None)
                if not widget["events"]:
                    widget.pop("events")
            validate_spec(spec)
            self._write_spec_to_editor(spec)
            changed_fields = {key for key in set(previous_widget) | set(widget) if previous_widget.get(key) != widget.get(key)}
            live_supported = live_base_matches and changed_fields <= live_hot_fields_for(widget)
            live_updated = False
            ipc_failed = False
            if live_supported:
                if changed_fields & {"x", "y", "width", "height"}:
                    ok = self._send_live_geometry_pair(widget)
                    live_updated = ok or live_updated
                    ipc_failed = ipc_failed or not ok
                if "style" in changed_fields:
                    ok = self._send_live_styles(widget, previous_style, previous_styles)
                    live_updated = ok or live_updated
                    ipc_failed = ipc_failed or not ok
                if "styles" in changed_fields:
                    ok = self._send_live_styles(widget, previous_style, previous_styles)
                    live_updated = ok or live_updated
                    ipc_failed = ipc_failed or not ok
                if "text" in changed_fields:
                    ok = self._send_live_text(widget)
                    live_updated = ok or live_updated
                    ipc_failed = ipc_failed or not ok
                if changed_fields & {"min_value", "max_value", "value"}:
                    ok = self._send_live_slider(widget)
                    live_updated = ok or live_updated
                    ipc_failed = ipc_failed or not ok
            if ipc_failed:
                self._mark_ipc_stale_and_rebuild("IPC 未能确认热更新")
                live_updated = False
            if live_updated:
                self._schedule_live_snapshot_refresh(120, "应用控件属性")
            self.render_preview(spec)
            if simulator_was_running and not self._simulator_running():
                if self._auto_rebuild_job is not None or self._run_controller.busy:
                    self.status.configure(text=f"已应用 {self.selected_widget} 属性；正在自动重建模拟器")
                else:
                    self.status.configure(text=f"已应用 {self.selected_widget} 属性；模拟器已关闭，请重新构建运行")
            elif live_updated:
                self.status.configure(text=f"已应用 {self.selected_widget} 属性")
            elif ipc_failed:
                self.status.configure(text=f"已应用 {self.selected_widget} 属性；预览已过期，正在重建")
            else:
                self.status.configure(text=f"已应用 {self.selected_widget} 属性")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"属性应用失败: {exc}")
            self.log(f"属性应用失败: {exc}", logging.ERROR)

    def read_spec(self) -> dict:
        spec = copy.deepcopy(self._document.spec)
        spec["framework"] = "lvgl"
        spec["lvgl_version"] = "9"
        spec.pop("qt_version", None)
        try:
            spec["screen"] = {"width": int(self.screen_width.get()), "height": int(self.screen_height.get())}
            self._document.spec["screen"] = spec["screen"]
        except (ValueError, tk.TclError):
            spec["screen"] = copy.deepcopy(self._document.spec.get("screen", {"width": 320, "height": 240}))
        validate_spec(spec)
        return spec

    @staticmethod
    def _lvgl_preview_key(page_spec: dict) -> str:
        """Fingerprint the exact page data represented by a simulator frame."""
        relevant = {key: page_spec.get(key) for key in ("page", "screen", "components", "widgets")}
        return hashlib.sha256(json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def _live_preview_matches(self, spec: dict) -> bool:
        """Return whether the running simulator can accept hot IPC for this page."""
        if not self._simulator_running() or self._preview_session.state not in {"live", "stale", "rebuilding"}:
            return False
        return self._simulator_structure_key == lvgl_structure_key(spec)

    def _fit_screen_scale(self, width: float, height: float, columns: int = 1, gap: float = 20.0) -> tuple[float, float, float]:
        available_w = max(self.canvas.winfo_width() - 24, 1)
        available_h = max(self.canvas.winfo_height() - 24, 1)
        if self._canvas_scale_mode == "actual":
            return 1.0, 12.0, 12.0
        usable_w = max(1.0, available_w - (columns - 1) * gap)
        scale = min(usable_w / max(1.0, columns * width), available_h / max(1.0, height))
        total_w = columns * width * scale + (columns - 1) * gap
        ox = (self.canvas.winfo_width() - total_w) / 2
        oy = (self.canvas.winfo_height() - height * scale) / 2
        return scale, ox, oy

    def _draw_screen_bezel(self, ox: float, oy: float, screen_w: float, screen_h: float, fill: str = "#eef1f4") -> None:
        self.canvas.create_rectangle(ox, oy, ox + screen_w, oy + screen_h, fill=fill, outline="#8b96a3", width=2)

    def _draw_pane_caption(self, ox: float, oy: float, scale: float, text: str) -> None:
        self.canvas.create_text(ox + 6, oy - 10, anchor="sw", text=text, fill="#3d4a5c", font=(self.preview_font_family, max(7, int(round(10 * scale)))))

    def _draw_layout_grid(self, ox: float, oy: float, screen_w: float, screen_h: float, scale: float, color: str = "#d4dbe3") -> None:
        if not self.grid_enabled.get():
            return
        grid = self._grid_size() * scale
        if grid < 3:
            return
        x = ox + grid
        while x < ox + screen_w:
            self.canvas.create_line(x, oy, x, oy + screen_h, fill=color)
            x += grid
        y = oy + grid
        while y < oy + screen_h:
            self.canvas.create_line(ox, y, ox + screen_w, y, fill=color)
            y += grid

    def _draw_layout_wireframe(self, page_spec: dict, ox: float, oy: float, scale: float, show_grid: bool = True, interactive: bool = True) -> None:
        """Schematic boxes for selection and layout. This is not the product look."""
        width, height = float(page_spec["screen"]["width"]), float(page_spec["screen"]["height"])
        self._layout_screen_size = (width, height)
        screen_w, screen_h = width * scale, height * scale
        self._draw_screen_bezel(ox, oy, screen_w, screen_h)
        if show_grid:
            self._draw_layout_grid(ox, oy, screen_w, screen_h, scale)
        font_size = max(7, int(round(9 * scale)))
        widgets_list = page_spec.get("widgets", [])
        selected_ids = set(self.selected_ids or ([self.selected_widget] if self.selected_widget else []))
        for widget in ordered_widgets(widgets_list):
            if self._editor_state.get(str(widget.get("id")), {}).get("hidden"):
                continue
            clip = self._widget_clip_rect(widget, widgets_list)
            if clip is None:
                continue
            x, y = widget_abs_xy(widget, widgets_list)
            w, h = self._layout_widget_size(widget, widgets_list)
            left, top = ox + x * scale, oy + y * scale
            right, bottom = ox + (x + w) * scale, oy + (y + h) * scale
            clip_left, clip_top = ox + clip[0] * scale, oy + clip[1] * scale
            clip_right, clip_bottom = ox + clip[2] * scale, oy + clip[3] * scale
            left, top = max(left, clip_left), max(top, clip_top)
            right, bottom = min(right, clip_right), min(bottom, clip_bottom)
            if right <= left:
                right = left + 1
            if bottom <= top:
                bottom = top + 1
            wid = str(widget.get("id", ""))
            tag = f"widget:{wid}"
            kind = str(widget.get("type", "widget"))
            container = kind in CONTAINER_TYPES
            box = {
                "fill": "#e8edf2" if container else "#f7f9fb",
                "outline": "#6a7a8c",
                "width": 1,
                "tags": (tag, "layout_wire"),
            }
            if container:
                box["dash"] = (4, 3)
            self.canvas.create_rectangle(left, top, right, bottom, **box)
            label = f"{kind}  {wid}" if wid else kind
            text = str(widget.get("text", "")).replace("\n", " ").strip()
            if text:
                label = f"{label}  {text[:18]}"
            self.canvas.create_text(
                left + 4, top + 3, anchor="nw", text=label, fill="#5a6878",
                font=(self.preview_font_family, font_size), tags=(tag, "layout_wire"),
            )
            if interactive and wid in selected_ids:
                if wid == self.selected_widget:
                    self._draw_primary_selection(left, top, right, bottom, tag, widget, ox, oy)
                else:
                    self.canvas.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#5b8def", width=1, tags=("selection", tag))

    def _draw_layout_bounds(self, page_spec: dict, ox: float, oy: float, scale: float) -> None:
        """Dashed DSL boxes over LVGL, for generator/layout checks only."""
        widgets_list = page_spec.get("widgets", [])
        for widget in ordered_widgets(widgets_list):
            if self._editor_state.get(str(widget.get("id")), {}).get("hidden"):
                continue
            clip = self._widget_clip_rect(widget, widgets_list)
            if clip is None:
                continue
            left, top = ox + clip[0] * scale, oy + clip[1] * scale
            right, bottom = ox + clip[2] * scale, oy + clip[3] * scale
            if right - left < 1 or bottom - top < 1:
                right = max(right, left + 1)
                bottom = max(bottom, top + 1)
            self.canvas.create_rectangle(left, top, right, bottom, outline="#f2bd4b", dash=(4, 3), tags=("layout_bounds",))

    def _lvgl_frame_ready(self, page_spec: dict, snapshot_key: str) -> bool:
        session = self._preview_session
        if self._force_tk_preview or ImageTk is None or session.snapshot is None:
            return False
        if not self._image_has_visible_pixels(session.snapshot):
            return False
        return session.use_live_frame(snapshot_key, False)

    def _draw_lvgl_pane(self, page_spec: dict, ox: float, oy: float, scale: float, snapshot_key: str, overlay_selection: bool = False) -> bool:
        width, height = float(page_spec["screen"]["width"]), float(page_spec["screen"]["height"])
        screen_w, screen_h = width * scale, height * scale
        self._draw_screen_bezel(ox, oy, screen_w, screen_h, fill="#eef1f4")
        session = self._preview_session
        if not self._lvgl_frame_ready(page_spec, snapshot_key):
            self.canvas.create_text(
                ox + screen_w / 2, oy + screen_h / 2, text="等待 LVGL Simulator", fill="#8b96a3",
                font=(self.preview_font_family, max(9, int(round(12 * scale)))),
            )
            return False
        photo_key = (id(session.snapshot), int(screen_w), int(screen_h), "lvgl")
        if self._live_photo_key != photo_key or self._live_photo is None:
            image = session.snapshot.resize((max(1, int(round(screen_w))), max(1, int(round(screen_h)))), Image.Resampling.LANCZOS)
            self._live_photo = ImageTk.PhotoImage(image, master=self.canvas)
            self._live_photo_key = photo_key
        photo = self._live_photo
        self._image_refs["lvgl_snapshot"] = photo
        self.canvas.create_image(ox, oy, anchor="nw", image=photo, tags=("lvgl_snapshot",))
        self._draw_preview_status_overlay(page_spec, ox, oy, scale)
        if overlay_selection:
            self._draw_design_overlay(page_spec, ox, oy, scale, show_grid=False)
        return True

    def _draw_preview_status_overlay(self, page_spec: dict, ox: float, oy: float, scale: float) -> None:
        session = self._preview_session
        if session.state not in {"stale", "rebuilding", "failed"}:
            return
        width = float(page_spec["screen"]["width"]) * scale
        lines = []
        if session.dsl_stale:
            lines.append("DSL 已过期，画面为上一有效帧")
        if session.state == "rebuilding":
            lines.append(f"阶段: {session.phase or '正在重建'}")
        elif session.state == "stale":
            lines.append(f"阶段: {session.phase or '等待重建'}")
        elif session.state == "failed":
            lines.append(f"失败: {session.last_error or session.reason or '模拟器异常'}")
            lines.append("点击此处重试")
        if not lines:
            return
        bar_h = 22 + 14 * max(0, len(lines) - 1)
        self.canvas.create_rectangle(ox, oy, ox + width, oy + bar_h, fill="#7a1f1f" if session.state == "failed" else "#3d4a5c", stipple="gray50", outline="", tags=("preview_status", "preview_retry"))
        self.canvas.create_text(ox + 8, oy + 4, anchor="nw", text="  |  ".join(lines), fill="#fff6e8", font=(self.preview_font_family, 8), tags=("preview_status", "preview_retry"), width=max(40, width - 16))
        self.canvas.tag_bind("preview_retry", "<Button-1>", lambda _event: self.retry_current_preview())

    def _draw_design_overlay(self, page_spec: dict, ox: float, oy: float, scale: float, show_grid: bool = True) -> None:
        """Draw editor-only grid and selection over a real LVGL frame."""
        width, height = float(page_spec["screen"]["width"]), float(page_spec["screen"]["height"])
        if show_grid and self.grid_enabled.get():
            grid = self._grid_size() * scale
            if grid >= 3:
                x = ox + grid
                while x < ox + width * scale:
                    self.canvas.create_line(x, oy, x, oy + height * scale, fill="#8ea3ba", tags=("design_overlay",))
                    x += grid
                y = oy + grid
                while y < oy + height * scale:
                    self.canvas.create_line(ox, y, ox + width * scale, y, fill="#8ea3ba", tags=("design_overlay",))
                    y += grid
        selected_ids = self.selected_ids or ([self.selected_widget] if self.selected_widget else [])
        widgets_list = page_spec.get("widgets", [])
        self._layout_screen_size = (width, height)
        widgets = {str(item.get("id")): item for item in widgets_list}
        primary = widgets.get(str(self.selected_widget)) if self.selected_widget else None
        for widget_id in selected_ids:
            item = widgets.get(str(widget_id))
            if not item:
                continue
            ax, ay = widget_abs_xy(item, widgets_list)
            left = ox + float(ax) * scale
            top = oy + float(ay) * scale
            item_width, item_height = self._layout_widget_size(item, widgets_list)
            right = left + item_width * scale
            bottom = top + item_height * scale
            tag = f"widget:{item.get('id')}"
            if item is primary:
                self._draw_primary_selection(left, top, right, bottom, tag, item, ox, oy)
            else:
                self.canvas.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#5b8def", width=1, tags=("selection", tag))

    def _draw_primary_selection(self, left, top, right, bottom, tag, selected, ox, oy) -> None:
        self.canvas.create_rectangle(left - 3, top - 3, right + 3, bottom + 3, outline="#1f3b5b", width=2, tags=("selection", tag))
        self.canvas.create_line(left - 2, bottom + 2, right + 2, bottom + 2, fill="#8aa4bf", width=2, tags=("selection", tag))
        self.canvas.create_line(right + 2, top - 2, right + 2, bottom + 2, fill="#8aa4bf", width=2, tags=("selection", tag))
        self.canvas.create_line(left - 2, top - 2, right + 1, top - 2, fill="#ffffff", width=1, tags=("selection", tag))
        self.canvas.create_line(left - 2, top - 2, left - 2, bottom + 1, fill="#ffffff", width=1, tags=("selection", tag))
        self.canvas.create_rectangle(right - 5, bottom - 5, right + 5, bottom + 5, fill="#d7e7f7", outline="#1f3b5b", width=1, tags=("selection", tag))
        self.canvas.create_line(right - 4, bottom + 4, right + 4, bottom + 4, fill="#7893ad", tags=("selection", tag))
        caption = f"{int(selected.get('x', 0))},{int(selected.get('y', 0))}  {int(selected.get('width', 0))}×{int(selected.get('height', 0))}"
        self.canvas.create_text(left, max(oy + 4, top - 8), anchor="sw", text=caption, fill="#ffe08a", font=(self.preview_font_family, 9), tags=("selection", "geometry_readout", tag))

    def _draw_instant_scene(self, project: dict, ox: float, oy: float, scale: float) -> None:
        """Paint a full visual preview from the DSL scene graph onto the Tk canvas."""
        selected = list(getattr(self, "selected_ids", None) or [])
        if not selected and getattr(self, "selected_widget", None):
            selected = [self.selected_widget]
        try:
            grid_size = max(1, int(self.grid_size_var.get()))
        except ValueError:
            grid_size = 8
        images_dir = self._project_images_dir()

        def asset_url(name: str) -> str | None:
            path = images_dir / Path(name).name
            return str(path) if path.is_file() else None

        scene = build_scene(
            project,
            page_name=self.current_page,
            selected_ids=selected,
            layout_assist=bool(self._layout_assist),
            grid_enabled=bool(self.grid_enabled.get()),
            grid_size=grid_size,
            asset_url_for=asset_url,
        )
        screen = scene["screen"]
        screen_w = float(screen["width"]) * scale
        screen_h = float(screen["height"]) * scale
        bg = str(screen.get("bg_color") or "#f3f5f7")
        self._draw_screen_bezel(ox, oy, screen_w, screen_h, fill=bg)
        if scene.get("layout_assist") and scene.get("grid", {}).get("enabled"):
            self._draw_layout_grid(ox, oy, screen_w, screen_h, scale, color="#c5d4ea")
        for node in scene.get("nodes") or []:
            self._draw_instant_node(node, ox, oy, scale)
        if self.run_mode:
            return
        for node in scene.get("nodes") or []:
            if not (node.get("selected") or node.get("id") in selected):
                continue
            left = ox + float(node["x"]) * scale
            top = oy + float(node["y"]) * scale
            right = left + float(node["w"]) * scale
            bottom = top + float(node["h"]) * scale
            tag = f"widget:{node['id']}"
            self.canvas.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#3b82f6", width=2, tags=("selection", tag))
            self.canvas.create_rectangle(right - 5, bottom - 5, right + 5, bottom + 5, fill="#ffffff", outline="#3b82f6", width=1, tags=("selection", tag))

    def _draw_instant_node(self, node: dict, ox: float, oy: float, scale: float) -> None:
        left = ox + float(node["x"]) * scale
        top = oy + float(node["y"]) * scale
        width = max(1.0, float(node["w"]) * scale)
        height = max(1.0, float(node["h"]) * scale)
        right, bottom = left + width, top + height
        style = node.get("style") or {}
        tag = f"widget:{node.get('id')}"
        wtype = str(node.get("type") or "label")
        bg = style.get("bg_color")
        text_color = str(style.get("text_color") or "#20252B")
        border = style.get("border_color")
        border_w = max(0, int(style.get("border_width") or 0))
        radius = max(0, int(round(float(style.get("radius") or 0) * scale)))
        opa = float(style.get("opa") if style.get("opa") is not None else 1.0)
        font_size = max(7, int(round(float(style.get("font_size") or 14) * scale)))
        # Always plant a hittable pad first. Tk skips fill="" items during picking.
        pad = str(bg or "#e8edf4")
        if wtype == "label" and not bg:
            pad = "#f3f5f7"
        self.canvas.create_rectangle(left, top, right, bottom, fill=pad, outline="", width=0, tags=("widget", "hit", tag))

        def fill_for(default: str) -> str:
            color = str(bg or default)
            if opa < 0.98 and Image is not None and ImageDraw is not None:
                # Approximate translucency by blending toward page white.
                try:
                    r = int(color[1:3], 16); g = int(color[3:5], 16); b = int(color[5:7], 16)
                    r = int(r * opa + 243 * (1 - opa)); g = int(g * opa + 245 * (1 - opa)); b = int(b * opa + 247 * (1 - opa))
                    return f"#{r:02x}{g:02x}{b:02x}"
                except Exception:
                    return color
            return color

        if wtype in {"slider", "bar"}:
            track = fill_for("#d7dee9")
            self.canvas.create_rectangle(left, top + height * 0.35, right, bottom - height * 0.35, fill=track, outline="", tags=("widget", tag))
            try:
                min_v = float(node.get("min_value") or 0)
                max_v = float(node.get("max_value") or 100)
                value = float(node.get("value") if node.get("value") is not None else min_v)
                ratio = 0.0 if max_v == min_v else max(0.0, min(1.0, (value - min_v) / (max_v - min_v)))
            except (TypeError, ValueError):
                ratio = 0.0
            ind = str(style.get("indicator_color") or "#3478C9")
            self.canvas.create_rectangle(left, top + height * 0.35, left + width * ratio, bottom - height * 0.35, fill=ind, outline="", tags=("widget", tag))
            if wtype == "slider":
                cx = left + width * ratio
                cy = top + height / 2
                knob = str(style.get("knob_color") or "#FFFFFF")
                self.canvas.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill=knob, outline="#8b96a3", tags=("widget", tag))
            return
        if wtype == "switch":
            on = bool(node.get("checked")) or float(node.get("value") or 0) >= 1
            track = str(style.get("indicator_color") or "#3478C9") if on else "#c5cedb"
            self.canvas.create_oval(left, top, left + height, bottom, fill=track, outline="", tags=("widget", tag))
            self.canvas.create_oval(right - height, top, right, bottom, fill=track, outline="", tags=("widget", tag))
            self.canvas.create_rectangle(left + height / 2, top, right - height / 2, bottom, fill=track, outline="", tags=("widget", tag))
            kx = right - height / 2 if on else left + height / 2
            self.canvas.create_oval(kx - height / 2 + 3, top + 3, kx + height / 2 - 3, bottom - 3, fill="#ffffff", outline="", tags=("widget", tag))
            return
        if wtype == "arc":
            self.canvas.create_oval(left, top, right, bottom, outline="#d7dee9", width=max(2, int(6 * scale)), tags=("widget", tag))
            try:
                min_v = float(node.get("min_value") or 0)
                max_v = float(node.get("max_value") or 100)
                value = float(node.get("value") if node.get("value") is not None else min_v)
                extent = 0 if max_v == min_v else -270 * max(0.0, min(1.0, (value - min_v) / (max_v - min_v)))
            except (TypeError, ValueError):
                extent = 0
            self.canvas.create_arc(left, top, right, bottom, start=225, extent=extent, style="arc", outline=str(style.get("indicator_color") or "#3478C9"), width=max(2, int(6 * scale)), tags=("widget", tag))
            self.canvas.create_text((left + right) / 2, (top + bottom) / 2, text=str(node.get("value") or ""), fill=text_color, font=(self.preview_font_family, font_size), tags=("widget", tag))
            return
        if wtype == "image" and node.get("asset_url") and Image is not None and ImageTk is not None:
            try:
                frames, durations = self._load_preview_image_frames(node["asset_url"], int(width), int(height))
                if not frames:
                    raise OSError("empty image")
                item = self.canvas.create_image(left, top, anchor="nw", image=frames[0], tags=("widget", tag))
                widget_id = str(node.get("id"))
                self._image_refs[widget_id] = frames
                if len(frames) > 1:
                    self._gif_items[widget_id] = [item, frames, durations, 0]
                    self._gif_jobs[widget_id] = self.after(
                        durations[0],
                        lambda wid=widget_id: self._animate_gif(wid),
                    )
                return
            except OSError:
                pass
        if wtype == "button" and not bg:
            bg = "#3478C9"
            if style.get("text_color") is None:
                text_color = "#FFFFFF"
        if wtype in {"container", "custom_container", "list", "table", "tabview", "tileview"} and not bg:
            bg = "#ffffff"
            border = border or "#c5cedb"
            border_w = max(border_w, 1)
        if wtype == "led":
            color = fill_for("#e53935" if node.get("checked") or float(node.get("value") or 0) else "#8b96a3")
            self.canvas.create_oval(left, top, right, bottom, fill=color, outline="", tags=("widget", tag))
            return
        fill = fill_for("#00000000") if bg is None and wtype == "label" else fill_for(bg or "#e8edf4")
        if bg is None and wtype == "label":
            # Transparent labels: skip fill (hit pad already covers picking).
            pass
        else:
            if radius > 0 and Image is not None and ImageDraw is not None and ImageTk is not None:
                try:
                    img = Image.new("RGBA", (max(1, int(width)), max(1, int(height))), (0, 0, 0, 0))
                    draw = ImageDraw.Draw(img)
                    draw.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=radius, fill=fill, outline=border if border_w else None, width=max(1, border_w) if border_w else 0)
                    photo = ImageTk.PhotoImage(img, master=self.canvas)
                    self._image_refs[f"bg:{node.get('id')}"] = photo
                    self.canvas.create_image(left, top, anchor="nw", image=photo, tags=("widget", tag))
                except Exception:
                    self.canvas.create_rectangle(left, top, right, bottom, fill=fill, outline=border or "", width=border_w, tags=("widget", tag))
            else:
                self.canvas.create_rectangle(left, top, right, bottom, fill=fill if bg or wtype != "label" else "", outline=border or "", width=border_w, tags=("widget", tag))
        text = str(node.get("text") or "")
        if wtype == "checkbox":
            text = ("☑ " if node.get("checked") else "☐ ") + text
        if text:
            self.canvas.create_text(
                left + 4 * scale if wtype in {"label", "checkbox", "textarea"} else (left + right) / 2,
                (top + bottom) / 2,
                anchor="w" if wtype in {"label", "checkbox", "textarea"} else "center",
                text=text,
                fill=text_color,
                font=(self.preview_font_family, font_size),
                tags=("widget", tag),
            )

    def _render_scene_image(self, project: dict | None = None) -> "Image.Image | None":
        """Rasterize the instant scene for LVGL validation diffs without screen capture."""
        if Image is None or ImageDraw is None:
            return None
        try:
            project = project or self.read_spec()
            scene = build_scene(project, page_name=self.current_page)
            width = int(scene["screen"]["width"])
            height = int(scene["screen"]["height"])
            image = Image.new("RGB", (max(1, width), max(1, height)), str(scene["screen"].get("bg_color") or "#f3f5f7"))
            draw = ImageDraw.Draw(image)
            for node in scene.get("nodes") or []:
                x, y, w, h = int(node["x"]), int(node["y"]), max(1, int(node["w"])), max(1, int(node["h"]))
                style = node.get("style") or {}
                fill = style.get("bg_color") or "#d7dee9"
                if node.get("type") == "label" and not style.get("bg_color"):
                    pass
                else:
                    draw.rectangle((x, y, x + w, y + h), fill=str(fill), outline=str(style.get("border_color") or fill))
                text = str(node.get("text") or "")
                if text:
                    draw.text((x + 4, y + max(0, h // 2 - 6)), text[:40], fill=str(style.get("text_color") or "#20252B"))
            return image
        except Exception:
            return None

    def _redraw_canvas(self, spec: dict | None = None) -> None:
        if not hasattr(self, "canvas") or self._redrawing:
            return
        self._redrawing = True
        try:
            full_spec = spec or self.read_spec()
            page_spec = self._project_page(full_spec)
            spec = page_spec
            width, height = float(spec["screen"]["width"]), float(spec["screen"]["height"])
            self._layout_screen_size = (width, height)
            compare_live = self._preview_display_mode == "compare" and not self._force_tk_preview
            compare_layout_only = self._preview_display_mode == "compare" and self._force_tk_preview
            gap = 20.0
            scale, ox, oy = self._fit_screen_scale(width, height, columns=2 if compare_live else 1, gap=gap)
            screen_w, screen_h = width * scale, height * scale
            self._canvas_transform = (scale, ox, oy)
            self._canvas_screen_px = (screen_w, screen_h)
            self._lvgl_pane_origin = (ox + screen_w + gap, oy) if compare_live else None
            for job in self._gif_jobs.values():
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
            self._gif_jobs = {}
            self._gif_items = {}
            self.canvas.delete("all")
            self._image_refs = {}
            snapshot_key = self._lvgl_preview_key(spec)
            preview_session = self._preview_session
            snapshot_stale = preview_session.snapshot is not None and preview_session.snapshot_key != snapshot_key
            scale_percent = int(round(scale * 100))
            scale_text = "1:1" if scale_percent == 100 else f"适配 {scale_percent}%"
            if compare_live:
                self._draw_layout_wireframe(spec, ox, oy, scale, show_grid=True, interactive=True)
                self._draw_pane_caption(ox, oy, scale, f"{int(width)} × {int(height)} · 布局参考 · {scale_text}")
                lvgl_ox, lvgl_oy = self._lvgl_pane_origin
                live = self._draw_lvgl_pane(spec, lvgl_ox, lvgl_oy, scale, snapshot_key, overlay_selection=False)
                self._draw_layout_bounds(spec, lvgl_ox, lvgl_oy, scale)
                if preview_session.state in {"rebuilding", "stale"} or snapshot_stale:
                    lvgl_label = "LVGL 验证 · 重建中"
                elif preview_session.state == "failed":
                    lvgl_label = "LVGL 验证 · 失败"
                elif not live:
                    lvgl_label = "LVGL 验证 · 等待运行"
                else:
                    lvgl_label = "LVGL 验证"
                self._draw_pane_caption(lvgl_ox, lvgl_oy, scale, f"{lvgl_label} · {scale_text}")
                return
            if compare_layout_only:
                # Diff / capture path: wireframe only, never embed image bitmaps.
                self._draw_layout_wireframe(spec, ox, oy, scale, show_grid=False, interactive=False)
                self._draw_pane_caption(ox, oy, scale, f"{int(width)} × {int(height)} · 布局参考 · {scale_text}")
                return
            # Instant WYSIWYG canvas: paint the visual scene on Tk (always available).
            if self._preview_display_mode in {"instant", "device"}:
                self._draw_instant_scene(full_spec, ox, oy, scale)
                self._set_preview_badge("ready")
                self._draw_pane_caption(ox, oy, scale, f"{int(width)} × {int(height)} · 即时画布 · {scale_text}")
                return
            self._draw_layout_wireframe(spec, ox, oy, scale, show_grid=True, interactive=True)
            self._set_preview_badge("tk")
            self._draw_pane_caption(ox, oy, scale, f"{int(width)} × {int(height)} · 布局辅助 · {scale_text}")
        except (ValueError, TypeError, json.JSONDecodeError):
            self.canvas.delete("all")
            self._set_preview_badge("tk")
        finally:
            self._draw_place_ghost()
            try:
                self._canvas_alloc = (int(self.canvas.winfo_width()), int(self.canvas.winfo_height()))
            except tk.TclError:
                pass
            self._redrawing = False

    def _load_preview_image_frames(self, path: str, width: int, height: int) -> tuple[list, list[int]]:
        """Decode a still image or animated GIF into Tk PhotoImages for the instant canvas."""
        width = max(1, int(width))
        height = max(1, int(height))
        source = Path(path)
        try:
            stamp = source.stat().st_mtime_ns
        except OSError:
            stamp = 0
        cache_key = (str(source), width, height, stamp)
        cached = self._gif_cache.get(cache_key)
        if cached:
            return cached
        frames: list = []
        durations: list[int] = []
        with Image.open(source) as opened:
            nframes = int(getattr(opened, "n_frames", 1) or 1)
            animated = bool(getattr(opened, "is_animated", False)) and nframes > 1 and ImageSequence is not None
            if not animated:
                image = opened.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
                frames = [ImageTk.PhotoImage(image, master=self.canvas)]
                durations = [100]
            else:
                canvas = Image.new("RGBA", opened.size)
                for frame in ImageSequence.Iterator(opened):
                    duration = max(40, int(frame.info.get("duration") or 100))
                    current = frame.convert("RGBA")
                    if current.size != canvas.size:
                        canvas = current.copy()
                    else:
                        canvas.paste(current, (0, 0), current)
                    resized = canvas.resize((width, height), Image.Resampling.LANCZOS)
                    frames.append(ImageTk.PhotoImage(resized, master=self.canvas))
                    durations.append(duration)
                    if frame.info.get("disposal") == 2:
                        canvas = Image.new("RGBA", opened.size)
        if len(self._gif_cache) > 12:
            self._gif_cache.pop(next(iter(self._gif_cache)))
        self._gif_cache[cache_key] = (frames, durations)
        return frames, durations

    def _animate_gif(self, widget_id: str) -> None:
        state = self._gif_items.get(widget_id)
        if not state:
            return
        item, frames, durations, index = state
        index = (index + 1) % len(frames)
        state[3] = index
        try:
            self.canvas.itemconfigure(item, image=frames[index])
            self._gif_jobs[widget_id] = self.after(durations[index], lambda: self._animate_gif(widget_id))
        except tk.TclError:
            self._gif_items.pop(widget_id, None)
            self._gif_jobs.pop(widget_id, None)

    def _canvas_widget_at_pointer(self, event: tk.Event | None = None) -> str | None:
        """Resolve the topmost widget under the pointer (tags first, then geometry)."""
        try:
            pointer_x = event.x if event is not None else self.canvas.winfo_pointerx() - self.canvas.winfo_rootx()
            pointer_y = event.y if event is not None else self.canvas.winfo_pointery() - self.canvas.winfo_rooty()
        except (tk.TclError, AttributeError):
            return None
        # Prefer overlapping canvas items (bottom→top). Last match is topmost.
        try:
            items = self.canvas.find_overlapping(pointer_x - 1, pointer_y - 1, pointer_x + 1, pointer_y + 1)
            for item in reversed(items):
                for tag in self.canvas.gettags(item):
                    if tag.startswith("widget:"):
                        return tag.split(":", 1)[1]
        except tk.TclError:
            pass
        current = self.canvas.find_withtag("current")
        if current:
            for tag in self.canvas.gettags(current[0]):
                if tag.startswith("widget:"):
                    return tag.split(":", 1)[1]
        try:
            pointer_x, pointer_y = self._map_canvas_pointer(pointer_x, pointer_y)
            scale, ox, oy = self._canvas_transform
            x, y = (pointer_x - ox) / max(scale, 0.001), (pointer_y - oy) / max(scale, 0.001)
            widgets = self._active_widgets(self.read_spec())
            hit_id = None
            for widget in ordered_widgets(widgets):
                if self._editor_state.get(str(widget.get("id")), {}).get("hidden"):
                    continue
                clip = self._widget_clip_rect(widget, widgets)
                if clip and clip[0] <= x <= clip[2] and clip[1] <= y <= clip[3]:
                    # Keep walking so later/deeper siblings win over earlier ones.
                    hit_id = str(widget.get("id", ""))
            return hit_id
        except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
            return None

    def _canvas_press(self, event: tk.Event) -> None:
        if self._place_tool and not self.run_mode:
            self._place_widget_from_event(event)
            return
        widget_id = self._canvas_widget_at_pointer(event)
        if self.run_mode:
            self._run_canvas_press(event, widget_id)
            return
        if widget_id is None:
            self.selected_widget = None
            self.selected_ids = []
            self.selected_image_widget = None
            self._drag_state = None
            self._close_inline_text_edit(commit=False)
            if hasattr(self.widget_list, "selection_set_indexes"):
                self.widget_list.selection_set_indexes(())
            self._update_property_panel()
            self._redraw_canvas()
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
            if self._editor_state.get(widget_id, {}).get("locked"):
                self.status.configure(text=f"控件 {widget_id} 已锁定")
                return
            scale, ox, oy = self._canvas_transform
            ax, ay = widget_abs_xy(widget, self._active_widgets(spec))
            ww, wh = self._layout_widget_size(widget, self._active_widgets(spec))
            right = ox + (float(ax) + float(ww)) * scale
            bottom = oy + (float(ay) + float(wh)) * scale
            mode = "resize" if abs(event.x - right) <= 10 and abs(event.y - bottom) <= 10 else "move"
            shift = bool(int(getattr(event, "state", 0)) & 0x0001)
            if shift:
                current = list(self.selected_ids or ([self.selected_widget] if self.selected_widget else []))
                if widget_id in current:
                    current = [item for item in current if item != widget_id]
                else:
                    current.append(widget_id)
                self.selected_ids = current
                self.selected_widget = current[-1] if current else None
                self._drag_state = None
            else:
                self.selected_widget = widget_id
                self.selected_ids = [widget_id]
            primary = next((item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget), widget)
            self.selected_image_widget = self.selected_widget if primary.get("type") == "image" else None
            self._update_property_panel(primary if self.selected_widget else None)
            self._select_workspace_panel(self.widget_tab)
            indexes = []
            for item_id in self.selected_ids:
                index = self.widget_list.index_of(item_id) if hasattr(self.widget_list, "index_of") else None
                if index is not None:
                    indexes.append(index)
            if hasattr(self.widget_list, "selection_set_indexes"):
                self.widget_list.selection_set_indexes(indexes)
            elif indexes:
                self.widget_list.selection_set(indexes[-1])
            if not shift and self.selected_widget:
                self._drag_state = {"id": widget_id, "mode": mode, "start_x": event.x, "start_y": event.y, "original": dict(widget), "spec": spec,
                                    "live_sync": self._live_preview_matches(spec) and LIVE_GEOMETRY_FIELDS <= live_hot_fields_for(widget), "last_dx": 0.0, "last_dy": 0.0}
            self.status.configure(text=f"已选中 {self.selected_widget}，拖动可移动，右下角可调整尺寸" if self.selected_widget else "未选中控件")
            self.log(f"选中控件: {self.selected_ids} ({mode})")
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            self._drag_state = None

    def _run_canvas_press(self, event: tk.Event, widget_id: str | None) -> None:
        if not self.run_mode:
            self.status.configure(text="请先点击顶部「运行」再交互")
            return
        if not widget_id:
            self.status.configure(text="运行：未点中可交互控件（请点按钮/开关/滑块）")
            self.log("运行点击未命中控件", logging.INFO)
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            self.status.configure(text=f"运行：找不到控件 {widget_id}")
            return
        wtype = str(widget.get("type") or "")
        if wtype in {"slider", "bar", "arc"}:
            self._push_history()
            self._drag_state = {"id": widget_id, "mode": "run_value", "spec": spec, "history_saved": True}
            self._apply_run_value_at(event, commit=False)
            return
        self._run_canvas_action(widget_id)

    def _run_widget_is_on(self, widget: dict) -> bool:
        if "checked" in widget:
            return bool(widget.get("checked"))
        try:
            return float(widget.get("value") or 0) >= 1
        except (TypeError, ValueError):
            return False

    def _apply_run_toggle(self, widget: dict) -> bool:
        wtype = str(widget.get("type") or "")
        if wtype not in {"switch", "checkbox", "led"}:
            return False
        on = not self._run_widget_is_on(widget)
        widget["checked"] = on
        if wtype in {"switch", "led"} or "value" in widget:
            widget["value"] = 1 if on else 0
        return True

    def _apply_run_value_at(self, event: tk.Event, *, commit: bool) -> None:
        state = self._drag_state
        if not state or state.get("mode") != "run_value":
            return
        try:
            spec = state["spec"]
            widgets = self._active_widgets(spec)
            widget = next(item for item in widgets if item.get("id") == state["id"])
            scale, ox, oy = self._canvas_transform
            ax, ay = widget_abs_xy(widget, widgets)
            width, height = self._layout_widget_size(widget, widgets)
            local_x = (event.x - ox) / max(scale, 0.001) - ax
            local_y = (event.y - oy) / max(scale, 0.001) - ay
            min_v = float(widget.get("min_value") or 0)
            max_v = float(widget.get("max_value") or 100)
            wtype = str(widget.get("type") or "")
            if wtype == "arc" and width > 0 and height > 0:
                cx, cy = width / 2.0, height / 2.0
                angle = math.atan2(cy - local_y, local_x - cx)
                # Map a 270° sweep starting near bottom-left (matches drawn arc start≈225°).
                start = math.radians(225)
                sweep = math.radians(270)
                delta = (start - angle) % (2 * math.pi)
                ratio = max(0.0, min(1.0, delta / sweep))
            else:
                ratio = max(0.0, min(1.0, local_x / max(float(width), 1.0)))
            value = int(round(min_v + ratio * (max_v - min_v)))
            if widget.get("value") == value and not commit:
                return
            widget["value"] = value
            if self._simulator_running():
                self._send_live_slider(widget)
            self._write_spec_to_editor(spec)
            self._push_instant_canvas()
            self._redraw_canvas(spec)
            self.status.configure(text=f"运行：{widget.get('id')} = {value}")
            if commit:
                self.log(f"运行调整数值: {widget.get('id')}={value}")
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration, ZeroDivisionError):
            pass

    def _run_canvas_action(self, widget_id: str | None) -> None:
        if not widget_id:
            return
        now = time.monotonic()
        last_id = getattr(self, "_last_runtime_click_id", None)
        if widget_id == last_id and now - self._last_runtime_click < 0.2:
            self.log("运行点击被防抖忽略", logging.DEBUG)
            return
        self._last_runtime_click = now
        self._last_runtime_click_id = widget_id
        try:
            project = normalize_project(self.read_spec())
            widget = next(item for item in self._active_widgets(project) if item.get("id") == widget_id)
            if str(widget.get("type") or "") in {"switch", "checkbox", "led"}:
                self._push_history()
                project = normalize_project(self.read_spec())
                widget = next(item for item in self._active_widgets(project) if item.get("id") == widget_id)
                self._apply_run_toggle(widget)
                self._write_spec_to_editor(project)
                if self._simulator_running():
                    self._send_live_slider(widget)
                self._push_instant_canvas()
                self._redraw_canvas(project)
                state = "开" if self._run_widget_is_on(widget) else "关"
                self.status.configure(text=f"运行：已切换 {widget_id} → {state}")
                self.log(f"运行切换: {widget_id}={state}")
                return
            event = widget.get("events", {}).get("clicked", {}) if isinstance(widget.get("events"), dict) else {}
            if not isinstance(event, dict):
                event = {}
            if event.get("action") == "navigate":
                target = str(event.get("page") or "").strip()
                page_names = [str(page.get("name")) for page in project.get("pages") or []]
                if target and target in page_names:
                    self._runtime_history.append(self.current_page)
                    self.current_page = target
                    self.selected_widget = None
                    self.selected_ids = []
                    self.selected_image_widget = None
                    self._drag_state = None
                    self._refresh_page_list(project)
                    self._update_property_panel(None)
                    self.render_preview(project)
                    self._refresh_chrome_summary()
                    try:
                        self.canvas.focus_set()
                    except tk.TclError:
                        pass
                    self.status.configure(text=f"运行：已跳转到页面「{self.current_page}」")
                    self.log(f"运行导航: {self.current_page}")
                    return
                self.status.configure(text=f"运行：跳转失败，目标页不存在：{target or '(空)'}")
                self.log(f"运行导航失败: 目标页 {target!r} 不在 {page_names}", logging.WARNING)
                return
            if event.get("action") == "back":
                target = self._runtime_history.pop() if self._runtime_history else project.get("initial_page")
                if target and target != self.current_page:
                    self.current_page = target
                    self.selected_widget = None
                    self.selected_ids = []
                    self.selected_image_widget = None
                    self._drag_state = None
                    self._refresh_page_list(project)
                    self._update_property_panel(None)
                    self.render_preview(project)
                    self.status.configure(text=f"运行：已返回 {self.current_page}")
                    self.log(f"运行返回: {self.current_page}")
                    return
                self.log("运行返回忽略: 没有可返回的页面", logging.WARNING)
                self.status.configure(text="运行：没有可返回的页面")
                return
            if str(widget.get("type") or "") == "button":
                self.status.configure(text=f"运行：点击了 {widget_id}（无跳转事件，请在属性里设置点击动作并应用）")
                self.log(f"运行点击按钮无导航: {widget_id}", logging.DEBUG)
                return
            self.status.configure(text=f"运行：{widget_id} 暂无交互动作")
            self.log(f"运行点击无动作: {widget_id}", logging.DEBUG)
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration) as exc:
            self.log(f"运行事件无效: {widget_id}: {exc}", logging.WARNING)
            self.status.configure(text=f"运行事件无效: {exc}")

    def _nudge_selected(self, event: tk.Event | None = None) -> str | None:
        if self.run_mode:
            return "break"
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry", "TCombobox", "Combobox"}:
            return None
        if event is None or not self.selected_widget:
            return None
        delta = {
            "Left": (-1, 0),
            "Right": (1, 0),
            "Up": (0, -1),
            "Down": (0, 1),
        }.get(event.keysym)
        if delta is None:
            return None
        step = self._grid_size() if self.grid_enabled.get() else 1
        if int(getattr(event, "state", 0)) & 0x0001:
            step *= 10
        dx, dy = delta[0] * step, delta[1] * step
        try:
            spec = self.read_spec()
            movers = self._selected_widgets(spec)
            if not movers:
                return None
            now = time.monotonic()
            stamp = getattr(self, "_nudge_stamp", None)
            if stamp is None or now - stamp[0] > 0.4 or stamp[1] != event.keysym:
                self._push_history()
            self._nudge_stamp = (now, event.keysym)
            live = self._live_preview_matches(spec)
            widgets = self._active_widgets(spec)
            for widget in movers:
                bound_w, bound_h = self._parent_bounds(widget, spec)
                widget["x"] = max(0, min(bound_w - int(widget.get("width", 0)), self._snap(int(widget.get("x", 0)) + dx)))
                widget["y"] = max(0, min(bound_h - int(widget.get("height", 0)), self._snap(int(widget.get("y", 0)) + dy)))
                if live and LIVE_GEOMETRY_FIELDS <= live_hot_fields_for(widget):
                    self._send_live_geometry(widget)
            self._write_spec_to_editor(spec)
            self._close_stale_simulator(spec)
            self._push_instant_canvas()
            self._redraw_canvas(spec)
            current = next((item for item in movers if item.get("id") == self.selected_widget), movers[0])
            self._update_property_panel(current)
            self.status.configure(text=f"已微调 {current.get('id')} → {current.get('x')},{current.get('y')}")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError):
            return None

    def _nudge_widget_on_canvas(self, state: dict, widget: dict) -> None:
        """Move existing canvas items instead of wiping the design surface."""
        scale, ox, oy = self._canvas_transform
        original = state["original"]
        dx = (float(widget.get("x", 0)) - float(original.get("x", 0))) * scale
        dy = (float(widget.get("y", 0)) - float(original.get("y", 0))) * scale
        step_x = dx - state.get("last_dx", 0.0)
        step_y = dy - state.get("last_dy", 0.0)
        widgets = self._active_widgets(state["spec"])
        for wid in descendant_ids(str(state["id"]), widgets):
            self.canvas.move(f"widget:{wid}", step_x, step_y)
        state["last_dx"] = dx
        state["last_dy"] = dy
        self.canvas.delete("selection")
        page_spec = self._project_page(state["spec"])
        self._draw_design_overlay(page_spec, ox, oy, scale, show_grid=False)

    def _canvas_drag(self, event: tk.Event) -> None:
        if not self._drag_state:
            return
        if self._drag_state.get("mode") == "run_value":
            self._apply_run_value_at(event, commit=False)
            return
        state = self._drag_state
        scale, _, _ = self._canvas_transform
        dx = (event.x - state["start_x"]) / max(scale, 0.001)
        dy = (event.y - state["start_y"]) / max(scale, 0.001)
        try:
            if not state.get("history_saved"):
                self._push_history()
                state["history_saved"] = True
            spec = copy.deepcopy(state["spec"])
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == state["id"])
            original = state["original"]
            if state["mode"] == "resize":
                widget["width"] = max(4, self._snap(int(round(float(original.get("width", 0)) + dx))))
                widget["height"] = max(4, self._snap(int(round(float(original.get("height", 0)) + dy))))
            else:
                widget["x"] = self._snap(int(round(float(original.get("x", 0)) + dx)))
                widget["y"] = self._snap(int(round(float(original.get("y", 0)) + dy)))
            if state.get("live_sync"):
                self._send_live_geometry(widget)
            state["spec"] = spec
            if state["mode"] == "move":
                self._nudge_widget_on_canvas(state, widget)
            else:
                self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            pass

    def _canvas_release(self, _event: tk.Event) -> None:
        if self._drag_state and self._drag_state.get("mode") == "run_value":
            state = self._drag_state
            try:
                self._write_spec_to_editor(state["spec"])
                self._push_instant_canvas()
                self._redraw_canvas(state["spec"])
                widget = next(item for item in self._active_widgets(state["spec"]) if item.get("id") == state["id"])
                self.log(f"运行调整数值: {widget.get('id')}={widget.get('value')}")
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass
            self._drag_state = None
            return
        if self._drag_state:
            state = self._drag_state
            widget = None
            try:
                widgets = self._active_widgets(state["spec"])
                widget = next(item for item in widgets if item.get("id") == state["id"])
                if state.get("mode") == "move":
                    ax, ay = widget_abs_xy(widget, widgets)
                    cx = ax + float(widget.get("width", 0)) / 2
                    cy = ay + float(widget.get("height", 0)) / 2
                    exclude = descendant_ids(str(widget.get("id")), widgets)
                    host = self._deepest_container_at(widgets, cx, cy, exclude)
                    new_parent = str(host.get("id")) if host else None
                    if (new_parent or "") != widget_parent_id(widget):
                        self._set_parent_keeping_abs(widget, widgets, new_parent)
                if state.get("live_sync"):
                    self._send_live_geometry(widget, force=True)
            except (ValueError, TypeError, StopIteration):
                pass
            self._write_spec_to_editor(state["spec"])
            self._close_stale_simulator(state["spec"])
            self.status.configure(text=f"已更新 {state['id']} 的布局；点击“保存 DSL”写入磁盘")
            self.log(f"完成布局调整: {state['id']} ({state['mode']})")
            if state.get("live_sync") and self._simulator_running():
                self._schedule_live_snapshot_refresh(180, "调整控件布局")
            self._refresh_page_list(state["spec"])
            self._push_instant_canvas()
            self._redraw_canvas(state["spec"])
            if widget is not None:
                self._update_property_panel(widget)
        self._drag_state = None

    def _canvas_double_click(self, event: tk.Event) -> str:
        if self.run_mode:
            return "break"
        widget_id = self._canvas_widget_at_pointer(event) if event is not None else None
        if not widget_id:
            return "break"
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            return "break"
        self.selected_widget = widget_id
        self.selected_ids = [widget_id]
        self.selected_image_widget = widget_id if widget.get("type") == "image" else None
        self._update_property_panel(widget)
        if widget.get("type") in {"label", "button"}:
            self._begin_inline_text_edit(widget)
            return "break"
        if "text" in self.property_entries:
            try:
                self.property_entries["text"].focus_set()
            except tk.TclError:
                pass
        self.status.configure(text=f"已选中 {widget_id}")
        self._redraw_canvas()
        return "break"

    def _begin_inline_text_edit(self, widget: dict) -> None:
        self._close_inline_text_edit(commit=False)
        scale, ox, oy = self._canvas_transform
        try:
            widgets = self._active_widgets(self.read_spec())
        except (ValueError, TypeError, json.JSONDecodeError):
            widgets = [widget]
        ax, ay = widget_abs_xy(widget, widgets)
        left = ox + float(ax) * scale
        top = oy + float(ay) * scale
        width = max(48, float(widget.get("width", 80)) * scale)
        entry = ttk.Entry(self.canvas)
        entry.insert(0, str(widget.get("text", "")))
        entry.select_range(0, "end")
        window = self.canvas.create_window(left, top, window=entry, anchor="nw", width=width, height=max(22, float(widget.get("height", 24)) * scale))
        self._inline_edit = {"id": str(widget.get("id")), "entry": entry, "window": window}
        entry.bind("<Return>", lambda _event: self._close_inline_text_edit(commit=True))
        entry.bind("<Escape>", lambda _event: self._close_inline_text_edit(commit=False))
        entry.bind("<FocusOut>", lambda _event: self._close_inline_text_edit(commit=True))
        entry.focus_set()
        self.status.configure(text="编辑文字，回车确认，Esc 取消")

    def _close_inline_text_edit(self, commit: bool = False) -> None:
        edit = self._inline_edit
        if not edit:
            return
        widget_id = edit.get("id")
        text = ""
        try:
            text = edit["entry"].get()
        except (tk.TclError, KeyError):
            pass
        self._inline_edit = None
        try:
            edit["entry"].destroy()
        except (tk.TclError, KeyError):
            pass
        if not commit or not widget_id:
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
            if str(widget.get("text", "")) == text:
                return
            self._push_history()
            widget["text"] = text
            self._write_spec_to_editor(spec)
            self._send_live_text(widget)
            self._update_property_panel(widget)
            self._redraw_canvas(spec)
            self.status.configure(text=f"已更新 {widget_id} 文字")
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            pass

    def _delete_selected(self, event: tk.Event | None = None) -> str | None:
        if self.run_mode:
            return "break"
        # Text/Entry controls must keep Delete for normal text editing.  A
        # Listbox selection, however, is a widget selection in the designer;
        # blocking it here made Delete appear to do nothing after selecting
        # an item from the widget list.
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry"}:
            return None
        if not self.selected_widget:
            return None
        try:
            spec = self.read_spec()
            self._push_history()
            drop = descendant_ids(str(self.selected_widget), self._active_widgets(spec))
            if is_project_spec(spec):
                page = next(item for item in spec["pages"] if item.get("name") == self.current_page)
                page["widgets"] = [item for item in page.get("widgets", []) if str(item.get("id")) not in drop]
            else:
                spec["widgets"] = [item for item in spec["widgets"] if str(item.get("id")) not in drop]
            deleted = self.selected_widget
            self.selected_widget = None
            self.selected_ids = []
            self.selected_image_widget = None
            self._update_property_panel()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"已删除控件 {deleted}")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError):
            return None

    def _duplicate_selected(self, event: tk.Event | None = None) -> str | None:
        if self.run_mode:
            return "break"
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry", "Listbox", "Combobox"}:
            return None
        if not self.selected_widget:
            return None
        try:
            spec = self.read_spec()
            widgets = self._active_widgets(spec)
            source = next(item for item in widgets if item.get("id") == self.selected_widget)
            self._push_history()
            tree_ids = descendant_ids(str(source.get("id")), widgets)
            existing = {str(item.get("id")) for item in widgets}
            mapping: dict[str, str] = {}
            for old_id in tree_ids:
                base_id = old_id + "_copy"
                new_id = base_id
                index = 2
                while new_id in existing or new_id in mapping.values():
                    new_id = f"{base_id}_{index}"
                    index += 1
                mapping[old_id] = new_id
            copies = []
            for item in widgets:
                wid = str(item.get("id"))
                if wid not in tree_ids:
                    continue
                duplicate = copy.deepcopy(item)
                duplicate["id"] = mapping[wid]
                parent = widget_parent_id(duplicate)
                if parent in mapping:
                    duplicate["parent"] = mapping[parent]
                if wid == str(source.get("id")):
                    bound_w, bound_h = self._parent_bounds(duplicate, spec)
                    duplicate["x"] = max(0, min(bound_w - int(duplicate.get("width", 0)), int(duplicate.get("x", 0)) + 8))
                    duplicate["y"] = max(0, min(bound_h - int(duplicate.get("height", 0)), int(duplicate.get("y", 0)) + 8))
                copies.append(duplicate)
            widgets.extend(copies)
            new_id = mapping[str(source.get("id"))]
            self.selected_widget = new_id
            self.selected_ids = [new_id]
            if source.get("type") == "image":
                self.selected_image_widget = new_id
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"已复制控件为 {new_id}")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            return None

    def _copy_selected(self, event: tk.Event | None = None) -> str | None:
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry", "TCombobox"}:
            return None
        try:
            spec = self.read_spec()
            selected = self._selected_widgets(spec)
            if not selected:
                return None
            widgets = self._active_widgets(spec)
            roots = [item for item in selected if widget_parent_id(item) not in {str(node.get("id")) for node in selected}]
            ids: set[str] = set()
            for root in roots:
                ids.update(descendant_ids(str(root.get("id")), widgets))
            self._clipboard_widgets = [copy.deepcopy(item) for item in widgets if str(item.get("id")) in ids]
            self.status.configure(text=f"已复制 {len(roots)} 个控件")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError):
            return None

    def _paste_selected(self, event: tk.Event | None = None) -> str | None:
        if self.run_mode or not self._clipboard_widgets:
            return None
        try:
            spec = self.read_spec(); widgets = self._active_widgets(spec)
            self._push_history()
            existing = {str(item.get("id")) for item in widgets}; mapping: dict[str, str] = {}
            for item in self._clipboard_widgets:
                old = str(item["id"]); candidate = old + "_copy"; n = 2
                while candidate in existing or candidate in mapping.values():
                    candidate = f"{old}_copy_{n}"; n += 1
                mapping[old] = candidate
            copies = []
            for item in self._clipboard_widgets:
                duplicate = copy.deepcopy(item); old = str(duplicate["id"]); duplicate["id"] = mapping[old]
                parent = widget_parent_id(duplicate)
                if parent in mapping: duplicate["parent"] = mapping[parent]
                elif parent: duplicate.pop("parent", None)
                if parent not in mapping:
                    duplicate["x"] = int(duplicate.get("x", 0)) + 8; duplicate["y"] = int(duplicate.get("y", 0)) + 8
                copies.append(duplicate)
            widgets.extend(copies); validate_spec(spec)
            self.selected_ids = [mapping[str(item["id"])] for item in self._clipboard_widgets if widget_parent_id(item) not in mapping]
            self.selected_widget = self.selected_ids[-1] if self.selected_ids else None
            self._write_spec_to_editor(spec); self.render_preview(spec)
            self.status.configure(text=f"已粘贴 {len(self.selected_ids)} 个控件")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError):
            return None

    def _group_selected(self, _event: tk.Event | None = None) -> str | None:
        if self.run_mode:
            return "break"
        try:
            spec = self.read_spec(); widgets = self._selected_widgets(spec)
            if len(widgets) < 2: raise ValueError("组合至少需要选择两个控件")
            all_widgets = self._active_widgets(spec)
            # Do not group both a parent and its descendant: the parent already owns it.
            roots = [item for item in widgets if not any(str(item.get("id")) in descendant_ids(str(other.get("id")), all_widgets) - {str(other.get("id"))} for other in widgets)]
            parent_ids = {widget_parent_id(item) for item in roots}
            if len(parent_ids) != 1: raise ValueError("组合的控件必须位于同一父容器")
            bounds = [(widget_abs_xy(item, all_widgets), int(item.get("width", 0)), int(item.get("height", 0))) for item in roots]
            left, top = min(x for (x, _y), _w, _h in bounds), min(y for (_x, y), _w, _h in bounds)
            right, bottom = max(x + w for (x, _y), w, _h in bounds), max(y + h for (_x, y), _w, h in bounds)
            existing = {str(item.get("id")) for item in all_widgets}; index = 1; group_id = "group"
            while group_id in existing: index += 1; group_id = f"group_{index}"
            self._push_history()
            group = {"id": group_id, "type": "container", "x": left, "y": top, "width": right-left, "height": bottom-top}
            parent = parent_ids.pop()
            if parent: group["parent"] = parent
            all_widgets.append(group)
            for item in roots: self._set_parent_keeping_abs(item, all_widgets, group_id)
            validate_spec(spec); self.selected_widget = group_id; self.selected_ids = [group_id]
            self._write_spec_to_editor(spec); self.render_preview(spec); self.status.configure(text=f"已组合为容器 {group_id}")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"组合失败: {exc}"); return "break"

    def _match_selected_size(self) -> None:
        try:
            spec = self.read_spec(); items = self._selected_widgets(spec)
            if len(items) < 2: raise ValueError("请至少选择两个控件")
            reference = next(item for item in items if item.get("id") == self.selected_widget) or items[-1]
            self._push_history()
            for item in items:
                if item is not reference:
                    item["width"], item["height"] = int(reference.get("width", 0)), int(reference.get("height", 0))
            validate_spec(spec); self._write_spec_to_editor(spec); self.render_preview(spec)
            self.status.configure(text="已统一选中控件尺寸")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"统一尺寸失败: {exc}")

    def _ungroup_selected(self, _event: tk.Event | None = None) -> str | None:
        try:
            spec = self.read_spec(); all_widgets = self._active_widgets(spec)
            group = next(item for item in all_widgets if item.get("id") == self.selected_widget)
            if group.get("type") != "container": raise ValueError("请选择容器")
            children = [item for item in all_widgets if widget_parent_id(item) == str(group.get("id"))]
            if not children: raise ValueError("该容器没有直接子控件")
            self._push_history(); parent = widget_parent_id(group) or None
            for child in children: self._set_parent_keeping_abs(child, all_widgets, parent)
            all_widgets.remove(group); validate_spec(spec)
            self.selected_ids = [str(item["id"]) for item in children]; self.selected_widget = self.selected_ids[-1]
            self._write_spec_to_editor(spec); self.render_preview(spec); self.status.configure(text="已解除组合")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration) as exc:
            self.status.configure(text=f"解除组合失败: {exc}"); return "break"

    def _toggle_selected_state(self, field: str = "locked") -> None:
        ids = list(self.selected_ids or ([self.selected_widget] if self.selected_widget else []))
        if not ids: return
        turn_on = not all(self._editor_state.get(item, {}).get(field, False) for item in ids)
        for item in ids: self._editor_state.setdefault(item, {})[field] = turn_on
        self._settings["editor_state"] = self._editor_state; self._save_settings(); self._redraw_canvas()
        action = ("隐藏" if turn_on else "显示") if field == "hidden" else ("锁定" if turn_on else "解锁")
        self.status.configure(text=f"已{action} {len(ids)} 个控件")

    def _reorder_sibling(self, to_front: bool) -> None:
        if self.run_mode or not self.selected_widget:
            return
        try:
            spec = self.read_spec()
            widgets = self._active_widgets(spec)
            widget = next(item for item in widgets if item.get("id") == self.selected_widget)
            parent = widget_parent_id(widget)
            self._push_history()
            widgets.remove(widget)
            indexes = [index for index, item in enumerate(widgets) if widget_parent_id(item) == parent]
            insert_at = (indexes[-1] + 1 if indexes else len(widgets)) if to_front else (indexes[0] if indexes else 0)
            widgets.insert(insert_at, widget)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"{'已置于顶层' if to_front else '已置于底层'}: {widget.get('id')}")
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            pass

    def _select_widget_in_editor(self, widget_id: str) -> None:
        """Highlight the widget object in the JSON view without leaving design."""
        self.editor.tag_remove("json_selection", "1.0", "end")
        needle = f'"id": "{widget_id}"'
        match = self.editor.search(needle, "1.0", "end")
        if not match:
            return
        start_offset = len(self.editor.get("1.0", match))
        content = self.editor.get("1.0", "end")
        object_start = content.rfind("{", 0, start_offset)
        object_end = content.find("}", start_offset)
        if object_start < 0 or object_end < 0:
            return
        start = self.editor.index(f"1.0 + {object_start} chars")
        end = self.editor.index(f"1.0 + {object_end + 1} chars")
        self.editor.tag_add("json_selection", start, end)
        self.editor.mark_set("insert", start)
        self.editor.see(start)
        self.editor.focus_set()

    def _write_spec_to_editor(self, spec: dict) -> None:
        spec = copy.deepcopy(spec)
        spec["framework"] = "lvgl"
        spec["lvgl_version"] = "9"
        spec.pop("qt_version", None)
        self._document.replace(spec)
        self._json_sync_guard = True
        try:
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        finally:
            self._json_sync_guard = False
        self._set_dirty(True)

    def validate(self) -> None:
        try:
            self.read_spec()
            self.status.configure(text="DSL 校验通过")
            self.log("DSL 校验通过")
        except (ValueError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"校验失败: {exc}")
            self.log(f"DSL 校验失败: {exc}", logging.ERROR)

    def render_preview(self, spec: dict | None = None) -> None:
        try:
            spec = spec or self.read_spec()
            self._refresh_page_list(spec)
            self._refresh_widget_list(spec)
            if self._validation_armed and self._simulator_running():
                self._close_stale_simulator(spec)
            self._push_instant_canvas()
            self._redraw_canvas(spec)
            self._schedule_code_preview()
            self._schedule_diagnostics()
            self._refresh_chrome_summary()
        except (ValueError, json.JSONDecodeError) as exc:
            self.log(f"预览失败: {exc}", logging.ERROR)
            self.status.configure(text=f"预览失败: {exc}")

    def _schedule_code_preview(self) -> None:
        if self._code_preview_job is not None:
            try:
                self.after_cancel(self._code_preview_job)
            except tk.TclError:
                pass
        delay = 0 if self._code_tab_visible() else 1000
        self._code_preview_job = self.after(delay, self._refresh_code_preview)

    def _code_tab_visible(self) -> bool:
        try:
            return str(self.left_notebook.select()) == str(self.left_notebook.nametowidget(self.left_notebook.tabs()[1])) and str(self.advanced_tabs.select()) == str(self.code_tab)
        except (tk.TclError, IndexError, AttributeError):
            return False

    def _refresh_code_preview(self) -> None:
        self._code_preview_job = None
        if not self.winfo_exists() or not hasattr(self, "preview"):
            return
        try:
            spec = self.read_spec()
            header, source = lvgl_code(self._project_page(spec))
            content = header + "\n" + source
        except (ValueError, json.JSONDecodeError, tk.TclError) as exc:
            content = f"无法预览：{exc}"
        if hasattr(self, "preview"):
            self._set_readonly_text(self.preview, content)

    def _schedule_diagnostics(self) -> None:
        if self._diagnostics_job is not None:
            try:
                self.after_cancel(self._diagnostics_job)
            except tk.TclError:
                pass
        self._diagnostics_job = self.after(800, self._refresh_diagnostics)

    def _refresh_diagnostics(self) -> None:
        self._diagnostics_job = None
        try:
            self.refresh_navigation_graph()
            self.refresh_resources()
            self.refresh_issues()
            self._refresh_component_library()
        except (tk.TclError, ValueError, TypeError, json.JSONDecodeError):
            pass

    def _close_stale_simulator(self, page_spec: dict) -> bool:
        """Rebuild LVGL validation session when structure changes — never touches instant canvas."""
        if not self._validation_armed:
            return False
        session = self._preview_session
        if not self._simulator_running() or session.state not in {"live", "stale", "rebuilding"}:
            return False
        if self._simulator_structure_key == lvgl_structure_key(page_spec):
            return False
        rebuild_output = self._simulator_project.root.parent if self._simulator_project else None
        process = self._simulator_process
        if process and process.poll() is None:
            process.terminate()
            self._auto_rebuild_process = process
        self._simulator_process = None
        self._simulator_ipc_port = None
        self._close_frame_mapping()
        session.begin_rebuild("DSL 结构已改变，正在后台重建")
        self._simulator_structure_key = None
        if self.auto_rebuild_var.get() and rebuild_output is not None:
            self._auto_rebuild_output_dir = rebuild_output
            if self._auto_rebuild_job is not None:
                try:
                    self.after_cancel(self._auto_rebuild_job)
                except tk.TclError:
                    pass
            self._auto_rebuild_job = self.after(500, self._auto_rebuild_stale_simulator)
            self.status.configure(text="验证会话：DSL 已改变，自动重建模拟器")
            self._set_readonly_text(self.simulator_view, self._run_status_text("验证会话结构已改变，正在重建"))
        else:
            session.fail_current("结构已改变，自动重建已关闭")
            self.status.configure(text="验证会话结构已改变；请手动重新验证 LVGL")
            self._set_readonly_text(self.simulator_view, self._run_status_text("结构已改变，自动重建已关闭"))
        return True

    def _auto_rebuild_stale_simulator(self) -> None:
        self._auto_rebuild_job = None
        if self._auto_rebuild_process is not None and self._auto_rebuild_process.poll() is None:
            self._auto_rebuild_job = self.after(100, self._auto_rebuild_stale_simulator)
            return
        self._auto_rebuild_process = None
        output_dir = self._auto_rebuild_output_dir
        self._auto_rebuild_output_dir = None
        if output_dir is None or self._simulator_running():
            return
        self.log("开始自动重建并重启 LVGL 模拟器")
        self._request_preview_run(run_after_build=True, reason="rebuild")

    def open_spec(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("JSON DSL", "*.json"), ("All files", "*.*")])
        if path:
            self._load_text(Path(path).read_text(encoding="utf-8"))
            self.log(f"已打开 DSL: {path}")

    def add_image(self) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        path = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")])
        if not path:
            return
        try:
            spec = self.read_spec()
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            original_name = Path(path).name
            asset_name = english_asset_name(original_name)
            shutil.copy2(path, IMAGE_DIR / asset_name)
            self._start_widget_placement("image", asset=asset_name)
            converted = self._convert_lvgl_resources(spec)
            rename_note = f"（原名 {original_name}）" if original_name != asset_name else ""
            self.status.configure(text=f"图片已加入 images/{asset_name}{rename_note}，点击画布放置")
            self.log(f"已添加图片: {original_name} -> images/{asset_name}；等待在画布上放置")
            if converted:
                self.log("已自动生成 LVGL 资源: " + "; ".join(converted))
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("添加图片失败", str(exc))
            self.log(f"添加图片失败: {exc}", logging.ERROR)

    def _add_standard_widget(self, widget_type: str) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        try:
            spec = self.read_spec()
            widgets = self._active_widgets(spec)
            screen = spec["screen"]
            _prefix, _text, width, height = self._widget_place_defaults(widget_type, spec)
            x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
            y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
            self._insert_placed_widget(widget_type, x, y)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"添加控件失败: {exc}")
            self.log(f"添加控件失败: {exc}", logging.ERROR)

    def _widget_place_defaults(self, widget_type: str, spec: dict, asset: str | None = None) -> tuple[str, str, int, int]:
        screen = spec.get("screen", {"width": 320, "height": 240})
        defaults = {
            "label": ("label", "新文本", 120, 28),
            "button": ("button", "按钮", 120, 36),
            "slider": ("slider", "", 160, 24),
            "container": ("container", "", 160, 60),
            "image": ("image", "", min(100, int(screen["width"])), min(80, int(screen["height"]))),
            "component": ("component", "", 120, 48),
            "switch": ("switch", "", 56, 32), "checkbox": ("checkbox", "选项", 110, 28),
            "bar": ("bar", "", 160, 16), "arc": ("arc", "", 72, 72),
            "dropdown": ("dropdown", "选项\n项目 2", 120, 36), "roller": ("roller", "项目 1\n项目 2", 100, 80),
            "textarea": ("textarea", "输入文本", 160, 56), "keyboard": ("keyboard", "", 240, 90),
            "list": ("list", "", 180, 120), "table": ("table", "", 180, 100), "tabview": ("tabview", "", 220, 140),
            "tileview": ("tileview", "", 220, 140), "chart": ("chart", "", 180, 110), "scale": ("scale", "", 160, 40),
            "meter": ("meter", "", 120, 120), "spinner": ("spinner", "", 40, 40), "led": ("led", "", 24, 24),
        }
        if widget_type not in defaults:
            raise ValueError(f"未知控件类型: {widget_type}")
        prefix, text, width, height = defaults[widget_type]
        if widget_type == "image" and not asset:
            raise ValueError("图片控件需要 asset")
        return prefix, text, width, height

    def _widget_type_caption(self, widget_type: str) -> str:
        labels = WIDGET_TYPE_LABELS
        return labels.get(widget_type, widget_type)

    def _start_widget_placement(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        if widget_type not in WIDGET_TYPE_LABELS:
            return
        if self._place_tool and self._place_tool.get("type") == widget_type and self._place_tool.get("asset") == asset:
            self._cancel_widget_placement()
            return
        self._place_tool = {"type": widget_type, "asset": asset}
        self._place_hover = None
        try:
            self.canvas.configure(cursor="crosshair")
            self.canvas.focus_set()
        except tk.TclError:
            pass
        caption = self._widget_type_caption(widget_type)
        self._refresh_place_buttons()
        self.status.configure(text=f"在画布上点击放置「{caption}」，Esc 或右键取消")

    def _cancel_widget_placement(self, silent: bool = False) -> None:
        if not self._place_tool:
            return
        self._place_tool = None
        self._place_hover = None
        try:
            self.canvas.configure(cursor="")
            self.canvas.delete("place_ghost")
        except tk.TclError:
            pass
        if not silent:
            self.status.configure(text="已取消放置")
        self._refresh_place_buttons()

    def _escape_pressed(self, _event: tk.Event | None = None) -> str | None:
        if self._inline_edit:
            self._close_inline_text_edit(commit=False)
            return "break"
        if self._place_tool:
            self._cancel_widget_placement()
            return "break"
        return None

    def _canvas_right_click(self, event: tk.Event) -> str | None:
        if self._place_tool:
            self._cancel_widget_placement()
            return "break"
        if self.run_mode:
            return "break"
        widget_id = self._canvas_widget_at_pointer(event)
        if widget_id:
            try:
                spec = self.read_spec()
                widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                return "break"
            self.selected_widget = widget_id
            self.selected_ids = [widget_id]
            self.selected_image_widget = widget_id if widget.get("type") == "image" else None
            self._update_property_panel(widget)
            index = self.widget_list.index_of(widget_id) if hasattr(self, "widget_list") else None
            if index is not None and hasattr(self.widget_list, "selection_set_indexes"):
                self.widget_list.selection_set_indexes((index,))
            self._redraw_canvas(spec)
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        menu = tk.Menu(self, tearoff=False)
        if widget_id:
            menu.add_command(label=localized_text("置于顶层", language), command=lambda: self._reorder_sibling(True))
            menu.add_command(label=localized_text("置于底层", language), command=lambda: self._reorder_sibling(False))
            menu.add_separator()
            menu.add_command(label=localized_text("复制", language), command=self._duplicate_selected)
            menu.add_command(label=localized_text("删除", language), command=self._delete_selected)
        else:
            return "break"
        try:
            menu.tk_popup(int(getattr(event, "x_root", 0)), int(getattr(event, "y_root", 0)))
        finally:
            menu.grab_release()
        return "break"

    def _map_canvas_pointer(self, pointer_x: float, pointer_y: float) -> tuple[float, float]:
        """Map a click on the LVGL pane onto the layout pane in diff-check mode."""
        origin = getattr(self, "_lvgl_pane_origin", None)
        if origin is None:
            return pointer_x, pointer_y
        screen_w, screen_h = self._canvas_screen_px
        lvgl_ox, lvgl_oy = origin
        if lvgl_ox <= pointer_x <= lvgl_ox + screen_w and lvgl_oy <= pointer_y <= lvgl_oy + screen_h:
            scale, ox, oy = self._canvas_transform
            return ox + (pointer_x - lvgl_ox), oy + (pointer_y - lvgl_oy)
        return pointer_x, pointer_y

    def _canvas_to_spec_xy(self, event: tk.Event) -> tuple[int, int]:
        pointer_x, pointer_y = self._map_canvas_pointer(event.x, event.y)
        scale, ox, oy = self._canvas_transform
        x = (pointer_x - ox) / max(scale, 0.001)
        y = (pointer_y - oy) / max(scale, 0.001)
        return x, y

    def _canvas_hover(self, event: tk.Event) -> None:
        if not self._place_tool or self.run_mode:
            return
        self._place_hover = self._canvas_to_spec_xy(event)
        self._draw_place_ghost()

    def _resolve_place_parent(self, spec: dict, x: float, y: float, width: int, height: int) -> tuple[str | None, int, int, int, int]:
        widgets = self._active_widgets(spec)
        host = self._deepest_container_at(widgets, x, y)
        if host:
            px, py = widget_abs_xy(host, widgets)
            rel_x = self._snap(int(round(x - px)))
            rel_y = self._snap(int(round(y - py)))
            return str(host.get("id")), rel_x, rel_y, px + rel_x, py + rel_y
        placed_x, placed_y = self._clamped_place_xy(spec, width, height, x, y)
        return None, placed_x, placed_y, placed_x, placed_y

    def _clamped_place_xy(self, spec: dict, width: int, height: int, x: float, y: float) -> tuple[int, int]:
        screen = spec["screen"]
        placed_x = max(0, min(int(screen["width"]) - width, self._snap(int(round(x)))))
        placed_y = max(0, min(int(screen["height"]) - height, self._snap(int(round(y)))))
        return placed_x, placed_y

    def _draw_place_ghost(self) -> None:
        if not hasattr(self, "canvas"):
            return
        try:
            self.canvas.delete("place_ghost")
        except tk.TclError:
            return
        if not self._place_tool or self._place_hover is None or self.run_mode:
            return
        try:
            spec = self.read_spec()
            _prefix, _text, width, height = self._widget_place_defaults(self._place_tool["type"], spec, self._place_tool.get("asset"))
            _parent, _rel_x, _rel_y, x, y = self._resolve_place_parent(spec, *self._place_hover, width, height)
            scale, ox, oy = self._canvas_transform
            left, top = ox + x * scale, oy + y * scale
            self.canvas.create_rectangle(left, top, left + width * scale, top + height * scale, outline="#f5c542", width=2, dash=(4, 3), tags=("place_ghost",))
            self.canvas.create_text(left + 6, top + 8, anchor="nw", text=self._widget_type_caption(self._place_tool["type"]), fill="#f5c542", font=(self.preview_font_family, 9), tags=("place_ghost",))
        except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
            pass

    def _place_widget_from_event(self, event: tk.Event) -> None:
        x, y = self._canvas_to_spec_xy(event)
        self._place_widget_at(x, y)

    def _place_widget_at(self, x: float, y: float) -> None:
        tool = self._place_tool
        if not tool:
            return
        try:
            spec = self.read_spec()
            _prefix, _text, width, height = self._widget_place_defaults(tool["type"], spec, tool.get("asset"))
            if tool["type"] == "component":
                component = next((item for item in spec.get("components", []) if item.get("name") == tool.get("component")), None)
                if component is None:
                    raise ValueError("组件不在当前项目中")
                width, height = int(component.get("width", width)), int(component.get("height", height))
            parent, placed_x, placed_y, _abs_x, _abs_y = self._resolve_place_parent(spec, x, y, width, height)
            self._insert_placed_widget(tool["type"], placed_x, placed_y, asset=tool.get("asset"), parent=parent, component=tool.get("component"))
            self._cancel_widget_placement(silent=True)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"添加控件失败: {exc}")
            self.log(f"添加控件失败: {exc}", logging.ERROR)

    def _insert_placed_widget(self, widget_type: str, x: int, y: int, asset: str | None = None, parent: str | None = None, component: str | None = None) -> None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        self._push_history()
        prefix, text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        existing = {str(item.get("id")) for item in widgets}
        index = 1
        widget_id = prefix
        while widget_id in existing:
            index += 1
            widget_id = f"{prefix}_{index}"
        widget = {"id": widget_id, "type": widget_type, "x": x, "y": y, "width": width, "height": height}
        if parent:
            widget["parent"] = parent
        if text:
            widget["text"] = text
        if widget_type == "image":
            widget["asset"] = english_asset_name(asset or "")
        if widget_type == "component":
            widget["component"] = component or ""
        widgets.append(widget)
        validate_spec(spec)
        self.selected_widget = widget_id
        self.selected_ids = [widget_id]
        self.selected_image_widget = widget_id if widget_type == "image" else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self.status.configure(text=f"已添加{self._widget_type_caption(widget_type)}: {widget_id}")
        self.log(f"已添加标准控件: {widget_id} ({widget_type})")

    def rename_image(self) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        try:
            spec = self.read_spec()
            image_id = self.selected_image_widget
            widgets = [item for page in spec["pages"] for item in page.get("widgets", [])] if is_project_spec(spec) else spec["widgets"]
            widget = next((item for item in widgets if item.get("id") == image_id and item.get("type") == "image"), None)
            if widget is None and self.selected_widget:
                widget = next((item for item in widgets if item.get("id") == self.selected_widget and item.get("type") == "image"), None)
            if widget is None:
                self.status.configure(text="请先在屏幕渲染中选中一个图片控件")
                self.log("重命名图片失败: 没有可用的图片选择", logging.WARNING)
                return
            self.selected_image_widget = widget.get("id")
            old_asset = Path(str(widget.get("asset", ""))).name
            requested = simpledialog.askstring("重命名图片", "输入新的图片名称：", initialvalue=old_asset, parent=self)
            if requested is None:
                return
            new_asset = rename_image_asset({"widgets": widgets}, old_asset, requested, IMAGE_DIR)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"图片已重命名: {old_asset} → {new_asset}")
            self.log(f"图片重命名: {old_asset} -> {new_asset}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("重命名图片失败", str(exc))
            self.log(f"重命名图片失败: {exc}", logging.ERROR)

    def save_spec(self) -> None:
        try:
            spec = self.read_spec()
            path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON DSL", "*.json")])
            if path:
                Path(path).write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                self._set_dirty(False)
                self.status.configure(text=f"已保存: {path}")
                self.log(f"已保存 DSL: {path}")
        except (ValueError, json.JSONDecodeError) as exc:
            messagebox.showerror("DSL 错误", str(exc))
            self.log(f"保存 DSL 失败: {exc}", logging.ERROR)

    def _record_generation_results(self, paths: list[Path]) -> list[tuple[Path, str]]:
        results = []
        for path in paths:
            if not path.exists() or path.stat().st_size == 0:
                results.append((path, "缺失或为空"))
            elif path.suffix.lower() not in {".c", ".h", ".cpp", ".hpp"}:
                results.append((path, "资源已生成"))
            else:
                results.append((path, "静态校验通过" if verify_source(path) == 0 else "静态校验失败"))
        self.last_generated_paths = paths
        self.last_generated_dir = paths[0].parent if paths else None
        return results

    def show_generation_results(self) -> None:
        if not self.last_generated_paths:
            self._set_readonly_text(self.generation_view, "尚未在本次会话生成文件。")
            return
        lines = [f"输出目录: {self.last_generated_dir}", ""]
        for path, state in self._record_generation_results(self.last_generated_paths):
            lines.append(f"[{state}] {path.name} ({path.stat().st_size if path.exists() else 0} B)")
        self._set_readonly_text(self.generation_view, "\n".join(lines))
        self._select_workspace_panel(self.delivery_tab)

    def open_generated_folder(self) -> None:
        if not self.last_generated_dir or not self.last_generated_dir.exists():
            self.status.configure(text="没有可打开的生成目录")
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(self.last_generated_dir))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(self.last_generated_dir)])
        except OSError as exc:
            self.status.configure(text=f"打开目录失败: {exc}")

    def _simulator_profile(self) -> dict:
        profiles = self._settings.setdefault("simulator_profiles", {})
        profile = profiles.setdefault("lvgl9_preview", {"version": "9", "backend": DEFAULT_PREVIEW_BACKEND, "lvgl_root": "", "assets_dir": "", "cmake": "cmake", "compiler": "", "ninja": ""})
        legacy = profiles.get("lvgl9_windows")
        if legacy and not profile.get("lvgl_root"):
            profile.update({key: legacy.get(key, profile.get(key, "")) for key in ("lvgl_root", "assets_dir", "cmake", "compiler", "ninja")})
        profile.setdefault("ninja", "")
        profile.setdefault("backend", DEFAULT_PREVIEW_BACKEND)
        profile["backend"] = normalize_preview_backend(str(profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
        return profile

    def _runtime_cache_directory(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(os.environ.get("LOCALAPPDATA", str(application_directory()))) / "UIProductivityTool" / "runtime"
        return application_directory() / ".ui_dependencies"

    def _apply_runtime_profile(self, values: dict[str, str], source: str) -> None:
        profile = self._simulator_profile()
        profile.update(values)
        self._save_settings()
        self.log(f"已使用{source}: {values['lvgl_root']}")

    def show_embedded_runtime_status(self) -> None:
        bundled = find_embedded_runtime()
        cached = runtime_profile_at(self._runtime_cache_directory())
        active = bundled or cached
        location = "发行包 runtime/" if bundled else ("本地自动缓存" if cached else "未准备")
        content = "内置模拟器环境状态\n\n"
        content += f"来源: {location}\n"
        if active:
            content += "LVGL、CMake、Ninja、clang 均已就绪。\n"
            if "sdl_dll" in active:
                content += f"SDL2 {active.get('sdl_version', SDL2_RUNTIME['version'])} 已就绪。\n"
            else:
                content += "SDL2 将在首次 SDL 预览时自动准备。\n"
            content += "\n" + "\n".join(f"{key}: {value}" for key, value in active.items())
        elif self._run_controller.busy:
            content += "正在由应用自动准备运行环境，请稍候。"
        else:
            content += "环境缺失。应用会在启动时自动准备；也可点击“修复内置环境”立即重试。"
        self._set_readonly_text(self.simulator_view, content)
        self._select_workspace_panel(self.simulator_tab)

    def initialize_embedded_runtime(self) -> None:
        """Repair the runtime through the same cancellable pipeline."""
        self._request_preview_run(run_after_build=False, reason="repair")

    def configure_simulator(self) -> None:
        profile = self._simulator_profile()
        dialog = tk.Toplevel(self)
        dialog.title("LVGL 预览后端")
        dialog.transient(self)
        ttk.Label(dialog, text=f"当前后端: {profile.get('backend')}（默认 SDL2 {SDL2_RUNTIME['version']}）").pack(anchor="w", padx=8, pady=8)
        ttk.Button(dialog, text="使用 SDL2（默认）", command=lambda: self._set_preview_backend(PREVIEW_BACKEND_SDL, dialog)).pack(fill="x", padx=8, pady=4)
        ttk.Button(dialog, text="使用 Windows Driver 兼容模式", command=lambda: self._set_preview_backend(PREVIEW_BACKEND_WINDOWS, dialog)).pack(fill="x", padx=8, pady=4)

    def _set_preview_backend(self, backend: str, dialog: tk.Toplevel | None = None) -> None:
        profile = self._simulator_profile()
        profile["backend"] = normalize_preview_backend(backend)
        self._save_settings()
        if dialog is not None:
            dialog.destroy()
        self.status.configure(text=f"已选择预览后端: {profile['backend']}")
        self._show_run_diagnostics()

    def _simulator_output_dir(self) -> Path | None:
        return self._run_controller.output_dir

    def simulator_preflight(self) -> bool:
        try:
            findings = simulator_preflight(self.read_spec(), self._simulator_profile())
            content = "\n".join(f"[{item.level}] {item.message}" for item in findings)
            self._set_readonly_text(self.simulator_view, content)
            self._select_workspace_panel(self.simulator_tab)
            return not any(item.level == "错误" for item in findings)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._set_readonly_text(self.simulator_view, f"[错误] {exc}")
            return False

    def build_and_run_simulator(self) -> None:
        self._validation_armed = True
        self._select_workspace_panel(self.simulator_tab)
        self._set_readonly_text(self.simulator_view, "正在验证 LVGL…\n主画布保持即时编辑，不受影响。")
        self._request_preview_run(run_after_build=True, reason="manual")

    def build_simulator(self, run_when_ready: bool = False, output_dir: Path | None = None) -> None:
        self._validation_armed = True
        self._select_workspace_panel(self.simulator_tab)
        self._request_preview_run(run_after_build=run_when_ready, reason="manual")

    def _request_preview_run(self, *, run_after_build: bool, reason: str = "manual") -> None:
        """Queue LVGL validation. Editing never calls this with reason=auto unless validation is armed."""
        if reason in {"auto", "rebuild"} and not self._validation_armed:
            return
        try:
            spec = copy.deepcopy(self.read_spec())
            self._user_stopped_preview = False
            self._preview_session.note_fingerprint(lvgl_structure_key(spec))
            if self._preview_session.snapshot is not None:
                self._preview_session.begin_rebuild(reason)
            request = self._run_controller.request(spec, run_after_build=run_after_build, reason=reason)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._pipeline_failed(None, "预检", str(exc))
            return
        if self._pipeline_job is not None:
            self.after_cancel(self._pipeline_job)
        delay = 500 if reason in {"auto", "rebuild"} else 0
        self._pipeline_job = self.after(delay, lambda req=request: self._start_preview_pipeline(req))
        self._refresh_pipeline_controls()
        self.status.configure(text="LVGL 验证请求已更新" if delay else "正在准备 LVGL 验证")
        self._set_readonly_text(self.simulator_view, self._run_status_text("正在准备 LVGL 验证流程"))

    def _refresh_pipeline_controls(self) -> None:
        if not hasattr(self, "stop_pipeline_button"):
            return
        try:
            active = self._pipeline_worker_active or self._run_controller.busy or self._simulator_running()
            self.stop_pipeline_button.configure(state="normal" if active else "disabled")
        except tk.TclError:
            pass

    def _enqueue_pipeline_event(self, callback) -> None:
        """Workers never invoke Tk directly; the UI thread drains this queue."""
        self._pipeline_events.put(callback)

    def _drain_pipeline_events(self) -> None:
        self._pipeline_event_job = None
        try:
            while True:
                self._pipeline_events.get_nowait()()
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if self.winfo_exists():
            self._pipeline_event_job = self.after(40, self._drain_pipeline_events)

    def _pipeline_progress(self, request: RunRequest, message: str) -> None:
        self._enqueue_pipeline_event(lambda: self.status.configure(text=message) if self._run_controller.is_current(request) else None)

    def _start_preview_pipeline(self, request: RunRequest) -> None:
        self._pipeline_job = None
        if not self._run_controller.is_current(request):
            return
        if self._pipeline_worker_active:
            self._pipeline_job = self.after(80, lambda req=request: self._start_preview_pipeline(req))
            return
        self._pipeline_worker_active = True
        profile = copy.deepcopy(self._simulator_profile())
        gif_limits = {"省内存（240px）": 240, "平衡（320px）": 320, "清晰（480px）": 480}
        gif_width = gif_limits.get(self.gif_quality_var.get(), 320)
        threading.Thread(target=self._preview_pipeline_worker, args=(request, profile, gif_width), daemon=True).start()

    def _preview_pipeline_worker(self, request: RunRequest, profile: dict, gif_width: int) -> None:
        output = ""
        try:
            cancel_event = self._run_controller.cancel_event_for(request)
            if cancel_event is None:
                return
            bundled = find_embedded_runtime()
            cached = runtime_profile_at(self._runtime_cache_directory())
            if not (bundled or cached):
                self._run_controller.advance(request, RunStage.PREPARING_RUNTIME)
                values, result = prepare_embedded_runtime(self._runtime_cache_directory(), cancel_event=cancel_event,
                    progress_callback=lambda message: self._pipeline_progress(request, message))
                profile.update(values)
                output += "环境准备完成\n" + "; ".join(result) + "\n"
            else:
                values = bundled or cached
                profile.update(values)
            profile["backend"] = normalize_preview_backend(str(profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
            if profile["backend"] == PREVIEW_BACKEND_SDL and not Path(str(profile.get("sdl_dll", ""))).is_file():
                self._run_controller.advance(request, RunStage.PREPARING_RUNTIME)
                sdl_values, sdl_status = prepare_sdl2_runtime(self._runtime_cache_directory(), cancel_event=cancel_event,
                    progress_callback=lambda message: self._pipeline_progress(request, message))
                profile.update(sdl_values)
                output += "SDL2 准备完成\n" + "; ".join(sdl_status) + "\n"
            if not self._run_controller.advance(request, RunStage.PREFLIGHT):
                return
            findings = analyze_project_issues(request.spec)
            errors = [message for level, message in findings if level == "错误"]
            if errors:
                raise ValueError("\n".join(errors))
            if cancel_event.is_set():
                raise OperationCancelled("操作已取消")
            self._run_controller.advance(request, RunStage.PREPARING_PROJECT)
            self._pipeline_progress(request, "正在转换资源并生成预览工程")
            project_spec = normalize_project(request.spec)
            assets = sorted({Path(str(widget.get("asset", ""))).name for page in project_spec["pages"] for widget in page.get("widgets", []) if widget.get("type") == "image" and widget.get("asset")})
            converted = []
            for asset in assets:
                if cancel_event.is_set():
                    raise OperationCancelled("操作已取消")
                result = convert_image_to_lvgl(IMAGE_DIR / asset, LVGL_ASSET_DIR, image_symbol(asset), gif_width)
                converted.append(f"{asset} -> {result.output.name} {result.width}×{result.height}")
            profile["assets_dir"] = str(LVGL_ASSET_DIR)
            preflight = simulator_preflight(request.spec, profile)
            errors = [item.message for item in preflight if item.level == "错误"]
            if errors:
                raise ValueError("\n".join(errors))
            project = create_project(request.spec, request.output_dir, profile)
            self._run_controller.advance(request, RunStage.BUILDING)
            # #region agent log
            try:
                import json as _dbg_json, time as _dbg_time
                from pathlib import Path as _DbgPath
                with (_DbgPath(__file__).resolve().parent / "debug-6e9b57.log").open("a", encoding="utf-8") as _dbg_f:
                    _dbg_f.write(_dbg_json.dumps({"sessionId": "6e9b57", "runId": "post-fix", "hypothesisId": "E", "location": "ui_productivity_gui.py:_pipeline_worker", "message": "entering configure_and_build", "data": {"request_id": request.request_id, "stage": str(self._run_controller.stage), "cancel": cancel_event.is_set() if cancel_event else None, "busy": self._pipeline_worker_active}, "timestamp": int(_dbg_time.time() * 1000)}, ensure_ascii=False) + "\n")
            except OSError:
                pass
            # #endregion
            code, build_output = configure_and_build(project, profile, cancel_event=cancel_event,
                progress_callback=lambda message: self._pipeline_progress(request, message))
            output += ("资源转换: " + "; ".join(converted) + "\n" if converted else "") + build_output
            if code:
                if cancel_event.is_set() or code == -1:
                    raise OperationCancelled("操作已取消")
                raise RuntimeError(f"构建失败（退出码 {code}）")
            self._enqueue_pipeline_event(lambda: self._pipeline_succeeded(request, project, output, values))
        except OperationCancelled:
            pass
        except Exception as exc:
            self._enqueue_pipeline_event(lambda error=str(exc), detail=output: self._pipeline_failed(request, "运行流程", error, detail))
        finally:
            self._enqueue_pipeline_event(lambda: self._pipeline_worker_finished(request))

    def _pipeline_worker_finished(self, request: RunRequest) -> None:
        self._pipeline_worker_active = False
        self._refresh_pipeline_controls()
        if self._run_controller.current is not None and self._run_controller.current.request_id != request.request_id and self._pipeline_job is None:
            self._pipeline_job = self.after(0, lambda req=self._run_controller.current: self._start_preview_pipeline(req))

    def _pipeline_succeeded(self, request: RunRequest, project: SimulatorProject, output: str, runtime_values: dict) -> None:
        if not self._run_controller.is_current(request):
            return
        self._simulator_project = project
        self._apply_runtime_profile(runtime_values, "发行包内置环境" if find_embedded_runtime() else "本地自动准备环境")
        self._set_readonly_text(self.simulator_view, "构建成功\n\n" + output[-16000:])
        if request.run_after_build:
            self._run_controller.advance(request, RunStage.STARTING)
            self.run_simulator(request=request)
        else:
            self._run_controller.complete(request)
            self.status.configure(text="构建成功")
            self._refresh_pipeline_controls()

    def _pipeline_failed(self, request: RunRequest | None, stage: str, error: str, detail: str = "") -> None:
        if request is not None and not self._run_controller.fail(request):
            return
        self._preview_session.fail_current(f"{stage}失败：{error}")
        self._show_run_diagnostics(f"{stage}失败：{error}\n\n{detail[-16000:]}")
        self.status.configure(text=f"LVGL 验证{stage}失败：{error}")
        self._refresh_pipeline_controls()
        self.log(f"{stage}失败: {error}", logging.ERROR)
        # Keep the instant canvas editable; only refresh compare surfaces if visible.
        if self._preview_display_mode == "compare":
            self._redraw_canvas()

    def _capture_canvas_preview(self) -> "Image.Image":
        """Capture a layout reference image for LVGL validation diffs."""
        rendered = self._render_scene_image()
        if rendered is not None:
            return rendered
        if ImageGrab is None or Image is None:
            raise RuntimeError("缺少 Pillow，无法生成布局参考图")
        spec = self.read_spec()
        width, height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
        selected, grid = self.selected_widget, self.grid_enabled.get()
        force_tk_preview = self._force_tk_preview
        previous_mode = self._preview_display_mode
        try:
            self._force_tk_preview = True
            self._preview_display_mode = "instant"
            self._show_compare_surfaces(True)
            self.deiconify()
            self.lift()
            self.selected_widget = None
            self.grid_enabled.set(False)
            self._redraw_canvas(spec)
            self.update_idletasks()
            scale, ox, oy = self._canvas_transform
            left = int(round(self.canvas.winfo_rootx() + ox))
            top = int(round(self.canvas.winfo_rooty() + oy))
            right = int(round(left + width * scale))
            bottom = int(round(top + height * scale))
            hwnd = ctypes.windll.user32.GetAncestor(self.winfo_id(), 2)  # GA_ROOT
            image = self._grab_window_region(hwnd, (left, top, right, bottom))
            if image is None:
                raise RuntimeError("无法捕获布局视图")
            return image.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
        finally:
            self.selected_widget = selected
            self.grid_enabled.set(grid)
            self._force_tk_preview = force_tk_preview
            self._preview_display_mode = previous_mode
            self._show_compare_surfaces(previous_mode == "compare")
            self._redraw_canvas(spec)

    @staticmethod
    def _image_has_visible_pixels(image: object) -> bool:
        """Reject an all-black capture without discarding legitimate dark themes."""
        if Image is None or image is None:
            return False
        gray = image.convert("L")
        data = gray.tobytes()
        if not data:
            return False
        step = max(1, len(data) // 400)
        samples = data[::step]
        if len(samples) < 8:
            return False
        # DWM failure frames are uniformly black.  A valid dark UI can have a
        # low average (e.g. #101010), so brightness is not a reliable signal.
        # Keep any frame with non-black content or visible tonal variation.
        average = sum(samples) / len(samples)
        non_black = sum(1 for value in samples if value > 4)
        return average > 4 or non_black >= max(4, len(samples) // 40)

    @staticmethod
    def _capture_hwnd_gdi(hwnd: int) -> "Image.Image | None":
        """BitBlt/PrintWindow the HWND client area; works when ImageGrab returns black."""
        if Image is None or not hwnd:
            return None
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        rect = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        width, height = int(rect.right), int(rect.bottom)
        if width <= 0 or height <= 0:
            return None
        hdc = user32.GetDC(hwnd)
        if not hdc:
            return None
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
            ]
        try:
            memdc = gdi32.CreateCompatibleDC(hdc)
            hbmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
            previous = gdi32.SelectObject(memdc, hbmp)
            painted = user32.PrintWindow(hwnd, memdc, 3)  # PW_CLIENTONLY | PW_RENDERFULLCONTENT
            if not painted:
                painted = gdi32.BitBlt(memdc, 0, 0, width, height, hdc, 0, 0, 0x00CC0020)
            header = BITMAPINFOHEADER()
            header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            header.biWidth = width
            header.biHeight = -height
            header.biPlanes = 1
            header.biBitCount = 32
            header.biCompression = 0
            buffer = (ctypes.c_ubyte * (width * height * 4))()
            gdi32.GetDIBits(memdc, hbmp, 0, height, buffer, ctypes.byref(header), 0)
            gdi32.SelectObject(memdc, previous)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(memdc)
            if not painted:
                return None
            return Image.frombytes("RGBA", (width, height), bytes(buffer), "raw", "BGRA").convert("RGB")
        finally:
            user32.ReleaseDC(hwnd, hdc)

    @staticmethod
    def _grab_window_region(hwnd: int, screen_box: tuple[int, int, int, int]) -> "Image.Image | None":
        """Capture a target HWND and crop a region expressed in screen coordinates.

        Pillow's ``window=`` path asks Windows to render that specific window,
        avoiding unrelated desktop pixels when another application overlaps it.
        """
        if not hwnd:
            return None
        user32 = ctypes.windll.user32
        window_rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(window_rect)):
            return None
        client_rect = wintypes.RECT()
        client_origin = wintypes.POINT(0, 0)
        has_client = bool(
            user32.GetClientRect(hwnd, ctypes.byref(client_rect))
            and user32.ClientToScreen(hwnd, ctypes.byref(client_origin))
        )
        captured = None
        if ImageGrab is not None:
            try:
                captured = ImageGrab.grab(window=hwnd, include_layered_windows=True).convert("RGB")
            except (OSError, TypeError):
                captured = None
        if captured is None or not UiProductivityApp._image_has_visible_pixels(captured):
            captured = UiProductivityApp._capture_hwnd_gdi(hwnd)
        if captured is None or not UiProductivityApp._image_has_visible_pixels(captured):
            return None
        window_width = max(1, window_rect.right - window_rect.left)
        window_height = max(1, window_rect.bottom - window_rect.top)
        client_width = max(1, client_rect.right - client_rect.left)
        client_height = max(1, client_rect.bottom - client_rect.top)
        # Pillow 12 captures an HWND's client area on Windows.  Retain a
        # window-area fallback for older Pillow builds and non-standard HWNDs.
        client_capture = has_client and abs(captured.width / client_width - captured.height / client_height) < 0.02
        if client_capture:
            origin_x, origin_y = client_origin.x, client_origin.y
            reference_width, reference_height = client_width, client_height
        else:
            origin_x, origin_y = window_rect.left, window_rect.top
            reference_width, reference_height = window_width, window_height
        scale_x = captured.width / reference_width
        scale_y = captured.height / reference_height
        left, top, right, bottom = screen_box
        crop = (
            max(0, int(round((left - origin_x) * scale_x))),
            max(0, int(round((top - origin_y) * scale_y))),
            min(captured.width, int(round((right - origin_x) * scale_x))),
            min(captured.height, int(round((bottom - origin_y) * scale_y))),
        )
        if crop[2] <= crop[0] or crop[3] <= crop[1]:
            return None
        return captured.crop(crop)

    def _capture_simulator_client(self, activate_only: bool = False) -> "Image.Image | None":
        if Image is None or not self._simulator_project:
            return None
        try:
            spec = self.read_spec()
            if not activate_only:
                shared_frame = self._capture_shared_frame()
                if shared_frame is not None:
                    width, height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
                    return shared_frame.resize((width, height), Image.Resampling.LANCZOS)
            title = f"UI Productivity LVGL Simulator ({int(spec['screen']['width'])}x{int(spec['screen']['height'])})"
            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW(None, title)
            if not hwnd:
                return None
            if activate_only:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                return None
            rect = wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
                return None
            point = wintypes.POINT(0, 0)
            if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
                return None
            width, height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
            image = self._grab_window_region(hwnd, (point.x, point.y, point.x + rect.right - rect.left, point.y + rect.bottom - rect.top))
            if image is None or not self._image_has_visible_pixels(image):
                return None
            return image.resize((width, height), Image.Resampling.LANCZOS)
        except (AttributeError, OSError, tk.TclError):
            return None

    def _layout_alignment_report(self, actual: "Image.Image", spec: dict) -> tuple[list[dict], dict]:
        """Compare DSL boxes to the LVGL framebuffer. Style/theme differences are not mismatches."""
        image = actual.convert("RGB")
        width, height = image.size
        pixels = image.load()
        widgets = self._active_widgets(spec)

        def box_of(widget: dict) -> tuple[int, int, int, int] | None:
            clip = self._widget_clip_rect(widget, widgets)
            if clip is None:
                return None
            return (max(0, int(clip[0])), max(0, int(clip[1])), min(width, int(clip[2])), min(height, int(clip[3])))

        boxes = {str(item.get("id", "")): box_of(item) for item in widgets}
        samples = []
        step = max(1, min(width, height) // 20)
        for y in range(0, height, step):
            for x in range(0, width, step):
                if not any(box and box[0] <= x < box[2] and box[1] <= y < box[3] for box in boxes.values()):
                    samples.append(pixels[x, y])
        if not samples:
            samples = [pixels[0, 0], pixels[width - 1, 0], pixels[0, height - 1], pixels[width - 1, height - 1]]
        background = tuple(sum(sample[channel] for sample in samples) // len(samples) for channel in range(3))

        def is_content(pixel: tuple) -> bool:
            return max(abs(pixel[channel] - background[channel]) for channel in range(3)) > 28

        knob_types = {"slider", "bar", "switch", "arc", "spinner", "led", "scale"}
        findings = []
        matched = 0
        checked = 0
        for widget in widgets:
            wid = str(widget.get("id", ""))
            box = boxes.get(wid)
            if not wid or box is None:
                continue
            if widget.get("type") == "image" and str(widget.get("asset", "")).lower().endswith(".gif"):
                continue
            checked += 1
            left, top, right, bottom = box
            if widget.get("type") in knob_types:
                interior = sum(1 for y in range(top, max(top + 1, bottom)) for x in range(left, max(left + 1, right)) if is_content(pixels[x, y]))
                if interior < 6:
                    findings.append({"id": wid, "type": "画面缺失", "containment": 0.0, "difference_percent": 100.0})
                else:
                    matched += 1
                continue
            pad = 18
            x0, y0 = max(0, left - pad), max(0, top - pad)
            x1, y1 = min(width, right + pad), min(height, bottom + pad)
            inside = 0
            neighborhood = 0
            others = [other for key, other in boxes.items() if key != wid and other]
            for y in range(y0, y1):
                for x in range(x0, x1):
                    if any(other[0] <= x < other[2] and other[1] <= y < other[3] for other in others):
                        continue
                    if not is_content(pixels[x, y]):
                        continue
                    neighborhood += 1
                    if left <= x < right and top <= y < bottom:
                        inside += 1
            if neighborhood < 8:
                findings.append({"id": wid, "type": "画面缺失", "containment": 0.0, "difference_percent": 100.0})
                continue
            containment = inside / neighborhood
            if containment < 0.62:
                findings.append({"id": wid, "type": "布局偏移", "containment": round(containment * 100, 1), "difference_percent": round((1 - containment) * 100, 1)})
            else:
                matched += 1
        summary = {"matched": matched, "checked": checked, "status": "ok" if not findings else "offset"}
        return sorted(findings, key=lambda item: item["difference_percent"], reverse=True), summary

    def _layout_overlay_on_lvgl(self, actual: "Image.Image", spec: dict, findings: list[dict] | None = None) -> "Image.Image":
        overlay = actual.convert("RGB").copy()
        if ImageDraw is None:
            return overlay
        drawer = ImageDraw.Draw(overlay)
        flagged = {item["id"] for item in findings or []}
        widgets = self._active_widgets(spec)
        for widget in ordered_widgets(widgets):
            clip = self._widget_clip_rect(widget, widgets)
            if clip is None:
                continue
            wid = str(widget.get("id", ""))
            color = "#e5533d" if wid in flagged else "#f2bd4b"
            drawer.rectangle((int(clip[0]), int(clip[1]), max(int(clip[0]), int(clip[2]) - 1), max(int(clip[1]), int(clip[3]) - 1)), outline=color)
        return overlay

    def _show_visual_comparison(self, preview: "Image.Image", actual: "Image.Image", overlay: "Image.Image", summary: dict, output_dir: Path, findings: list[dict]) -> None:
        if ImageTk is None:
            return
        if self._comparison_dialog and self._comparison_dialog.winfo_exists():
            self._comparison_dialog.destroy()
        dialog = tk.Toplevel(self)
        self._comparison_dialog = dialog
        dialog.title("差异检查（DSL 几何 ↔ LVGL）")
        dialog.transient(self)
        dialog.geometry("1040x560")
        checked = int(summary.get("checked") or 0)
        if findings:
            headline = f"疑似布局问题 {len(findings)} / {checked}。黄色框=吻合，红色框=偏移。Tk 线框不是最终效果。"
        else:
            headline = f"DSL 几何与 LVGL 画面吻合（{checked} 个控件）。Tk 线框不是最终效果，也不计入还原度。"
        ttk.Label(dialog, text=headline, style="Status.TLabel").pack(fill="x", padx=10, pady=(10, 6))
        row = ttk.Frame(dialog, padding=(10, 0, 10, 10))
        row.pack(fill="both", expand=True)
        self._comparison_images = []
        for label, image in (("布局视图", preview), ("LVGL Simulator", actual), ("布局框叠加", overlay)):
            card = ttk.Labelframe(row, text=label, padding=6)
            card.pack(side="left", fill="both", expand=True, padx=4)
            photo = ImageTk.PhotoImage(image, master=dialog)
            self._comparison_images.append(photo)
            ttk.Label(card, image=photo).pack(expand=True)
        issues = ttk.Labelframe(dialog, text="问题控件（点击定位）", padding=6)
        issues.pack(fill="x", padx=10, pady=(0, 8))
        if findings:
            for item in findings[:8]:
                ttk.Button(issues, text=f"{item['id']} · {item['type']} · {item['difference_percent']:.1f}%", command=lambda wid=item["id"]: self._focus_visual_finding(wid), style="Quiet.TButton").pack(side="left", padx=(0, 5))
        else:
            ttk.Label(issues, text="未发现 DSL 几何偏移；控件外观由 LVGL 主题决定，不与线框比像素").pack(anchor="w")
        ttk.Label(dialog, text=f"输出目录：{output_dir}", foreground="#667085").pack(anchor="w", padx=12, pady=(0, 8))

    def _focus_visual_finding(self, widget_id: str) -> None:
        try:
            spec = self.read_spec(); widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
            self.selected_widget, self.selected_ids = widget_id, [widget_id]
            self._update_property_panel(widget); self._select_workspace_panel(self.widget_tab); self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            return

    def _simulator_running(self) -> bool:
        return bool(self._simulator_process and self._simulator_process.poll() is None)

    def _capture_visual_regression(self, revision: int, attempts: int = 0, show_dialog: bool = True) -> None:
        """Capture one simulator session; callbacks from older revisions are ignored."""
        if not self._preview_session.accepts(revision):
            return
        if not self._simulator_running():
            if self._preview_session.fail(revision, "模拟器已退出"):
                self._redraw_canvas()
            return
        actual = self._capture_simulator_client()
        if actual is None:
            if attempts < 12:
                self.after(200, lambda rev=revision, retry=attempts + 1: self._capture_visual_regression(rev, retry, show_dialog))
            else:
                self._preview_session.fail(revision, "无法捕获模拟器窗口")
                self._redraw_canvas()
                self.log("视觉对比跳过：无法找到模拟器窗口", logging.WARNING)
            return
        try:
            preview = self._preview_session.reference or self._capture_canvas_preview()
            spec = self.read_spec()
            findings, summary = self._layout_alignment_report(actual, spec)
            overlay = self._layout_overlay_on_lvgl(actual, spec, findings)
            output_dir = self._simulator_project.root / "visual_compare"
            output_dir.mkdir(parents=True, exist_ok=True)
            preview.save(output_dir / "layout_view.png")
            actual.save(output_dir / "lvgl_simulator.png")
            overlay.save(output_dir / "layout_overlay.png")
            self._visual_report = {**summary, "findings": findings, "gif_regions_ignored": True}
            (output_dir / "summary.json").write_text(json.dumps(self._visual_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            snapshot_key = self._lvgl_preview_key(self._project_page(spec))
            if not self._preview_session.accept(revision, actual.copy(), snapshot_key):
                return
            self._redraw_canvas(spec)
            if show_dialog:
                self._show_visual_comparison(preview, actual, overlay, summary, output_dir, findings)
            if findings:
                self.status.configure(text=f"差异检查：{len(findings)} 个控件疑似布局偏移")
            else:
                self.status.configure(text=f"差异检查：DSL 几何与 LVGL 画面吻合（{summary.get('checked', 0)} 个控件）")
            self.log(f"差异检查完成：布局吻合 {summary.get('matched', 0)}/{summary.get('checked', 0)}；输出: {output_dir}")
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError, tk.TclError) as exc:
            self._preview_session.fail(revision, str(exc))
            self._redraw_canvas()
            self.log(f"视觉对比失败: {exc}", logging.WARNING)

    def _open_live_preview_port(self) -> int:
        """Reserve a loopback UDP port for the short-lived simulator session."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    def _open_frame_mapping(self, width: int, height: int) -> str:
        """Create a per-run shared-memory surface for direct LVGL frames."""
        self._close_frame_mapping()
        self._frame_mapping_name = f"UIProductivityFrame_{os.getpid()}_{time.monotonic_ns()}"
        self._frame_mapping_size = 24 + int(width) * int(height) * 4
        self._frame_mapping = mmap.mmap(-1, self._frame_mapping_size, tagname=self._frame_mapping_name, access=mmap.ACCESS_WRITE)
        self._frame_mapping.seek(0)
        self._frame_mapping.write(b"\0" * 24)
        return self._frame_mapping_name

    def _close_frame_mapping(self) -> None:
        mapping = getattr(self, "_frame_mapping", None)
        self._frame_mapping = None
        self._frame_mapping_name = None
        self._frame_mapping_size = 0
        if mapping is not None:
            try:
                mapping.close()
            except (BufferError, OSError):
                pass

    def _send_live_command(self, command: str, wait_ack: bool = False, timeout: float = 0.35) -> bool:
        """Send one revisioned command and optionally confirm simulator execution."""
        if not self._simulator_running() or not self._simulator_ipc_port:
            return False
        self._ipc_sequence += 1
        sequence = self._ipc_sequence
        fingerprint = (self._simulator_structure_key or dsl_ipc_fingerprint(self._document.spec))[:16]
        operation, separator, arguments = command.partition(" ")
        wire = f"{sequence} {fingerprint} 0 {operation}{separator}{arguments}".encode("utf-8")
        if operation != "FRAME":
            self._last_live_command = f"#{sequence} {command}"
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                if wait_ack:
                    client.settimeout(timeout)
                client.sendto(wire, ("127.0.0.1", self._simulator_ipc_port))
                if not wait_ack:
                    return True
                while True:
                    reply = client.recv(96).decode("ascii", "replace").split()
                    if len(reply) >= 2 and reply[1] == str(sequence):
                        return reply[0] == "ACK"
        except (OSError, UnicodeEncodeError):
            return False

    def _mark_ipc_stale_and_rebuild(self, reason: str) -> None:
        self._preview_session.mark_stale(reason)
        if self._validation_armed and self.auto_rebuild_var.get():
            self._request_preview_run(run_after_build=True, reason="rebuild")
        self._set_readonly_text(self.simulator_view, self._run_status_text(f"IPC 过期: {reason}"))

    def _read_shared_frame(self, min_sequence: int | None = None) -> "Image.Image | None":
        """Read the latest published LVGL frame from shared memory."""
        if Image is None or self._frame_mapping is None:
            return None
        try:
            self._frame_mapping.seek(0)
            header = self._frame_mapping.read(24)
            magic, width, height, stride, sequence, data_size = struct.unpack("<6I", header)
            if magic != 0x55494652 or width <= 0 or height <= 0 or stride < width * 4 or data_size < stride * height:
                return None
            if min_sequence is not None and sequence <= min_sequence:
                return None
            raw = self._frame_mapping.read(data_size)
            if len(raw) != data_size:
                return None
            image = Image.frombytes("RGBA", (width, height), raw, "raw", "BGRA", stride, 1).convert("RGB")
            if not self._image_has_visible_pixels(image):
                return None
            self._frame_sequence = sequence
            return image
        except (OSError, ValueError, struct.error):
            return None

    def _capture_shared_frame(self) -> "Image.Image | None":
        """Request and read an LVGL ARGB8888 frame without screen capture."""
        image = self._read_shared_frame()
        if image is not None:
            return image
        if Image is None or self._frame_mapping is None or not self._send_live_command("FRAME", wait_ack=True, timeout=1.0):
            return None
        return self._read_shared_frame()

    def _send_live_geometry(self, widget: dict, force: bool = False) -> bool:
        """Coalesce high-frequency drag updates for the simulator's LVGL thread."""
        if not LIVE_GEOMETRY_FIELDS <= live_hot_fields_for(widget):
            return False
        process = self._simulator_process
        if not process or process.poll() is not None or not self._simulator_ipc_port:
            return False
        now = time.monotonic()
        if not force and now - self._last_live_update < 1 / 45:
            return False
        command = f"GEOMETRY {widget.get('id')} {int(widget.get('x', 0))} {int(widget.get('y', 0))} {int(widget.get('width', 0))} {int(widget.get('height', 0))}"
        try:
            acknowledged = self._send_live_command(command, wait_ack=force)
            self._last_live_update = now
            if force and not acknowledged:
                self._mark_ipc_stale_and_rebuild("GEOMETRY 未确认")
            return acknowledged
        except OSError:
            return False

    def _send_live_geometry_pair(self, widget: dict) -> bool:
        """Apply position and size entered in the property panel as one update."""
        if not LIVE_GEOMETRY_FIELDS <= live_hot_fields_for(widget):
            return False
        if not self._simulator_running() or not self._simulator_ipc_port:
            return False
        command = f"GEOMETRY {widget.get('id')} {int(widget.get('x', 0))} {int(widget.get('y', 0))} {int(widget.get('width', 0))} {int(widget.get('height', 0))}"
        return self._send_live_command(command, wait_ack=True)

    def _send_live_styles(self, widget: dict, previous_style: dict | None = None, previous_styles: list | None = None) -> bool:
        """Apply or clear supported styles in the running LVGL simulator via IPC."""
        process = self._simulator_process
        if not process or process.poll() is not None or not self._simulator_ipc_port:
            return False
        style = widget.get("style", {})
        if not isinstance(style, dict):
            return False
        commands = []
        target_id = f"{widget.get('id')}__visual" if widget.get("type") == "container" else widget.get("id")
        for key in STYLE_PROPERTY_LABELS:
            value = style.get(key)
            if value in (None, ""):
                if previous_style and previous_style.get(key) not in (None, ""):
                    commands.append(f"STYLE_CLEAR {target_id} {key}")
                continue
            commands.append(f"STYLE {target_id} {key} {value}")
        def flatten(entries: list | None) -> dict[str, object]:
            result = {}
            for entry in entries or []:
                if not isinstance(entry, dict):
                    continue
                part, state = entry.get("part", "main"), entry.get("state", "default")
                for key, value in (entry.get("props", {}) or {}).items():
                    result[f"{key}:{part}:{state}"] = value
            return result
        old_modern, new_modern = flatten(previous_styles), flatten(widget.get("styles") if isinstance(widget.get("styles"), list) else [])
        for key in old_modern.keys() - new_modern.keys():
            commands.append(f"STYLE_CLEAR {target_id} {key}")
        for key, value in new_modern.items():
            if old_modern.get(key) != value:
                commands.append(f"STYLE {target_id} {key} {value}")
        return bool(commands) and all(self._send_live_command(command, wait_ack=True) for command in commands)

    def _send_live_text(self, widget: dict) -> bool:
        text = str(widget.get("text", "")).replace("\n", " ")
        return self._send_live_command(f"TEXT {widget.get('id')} {text}", wait_ack=True)

    def _send_live_slider(self, widget: dict) -> bool:
        minimum = int(widget.get("min_value", 0))
        maximum = int(widget.get("max_value", 100))
        value = int(widget.get("value", minimum))
        op = "ARC" if widget.get("type") == "arc" else "SLIDER"
        if widget.get("type") == "bar":
            op = "VALUE"
        return self._send_live_command(f"{op} {widget.get('id')} {minimum} {maximum} {value}", wait_ack=True)

    def _poll_live_preview_frame(self) -> None:
        """Keep the editor preview on the running simulator, not the first freeze-frame."""
        if not self._simulator_running():
            return
        try:
            image = self._read_shared_frame(min_sequence=self._frame_sequence)
            if image is not None and self._preview_session.replace_live(image):
                if self._preview_display_mode in {"device", "compare"} and not self._force_tk_preview:
                    self._redraw_canvas()
            elif (
                self._preview_session.snapshot is not None
                and not self._image_has_visible_pixels(self._preview_session.snapshot)
                and self._preview_session.discard_blank_snapshot()
            ):
                if self._preview_display_mode in {"device", "compare"} and not self._force_tk_preview:
                    self._redraw_canvas()
        except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
            pass
        if self._simulator_running():
            self.after(90, self._poll_live_preview_frame)

    def _schedule_live_snapshot_refresh(self, delay_ms: int, reason: str) -> None:
        """Coalesce edits into a revisioned LVGL screenshot refresh."""
        if not self._simulator_running():
            return
        revision = self._preview_session.begin_sync(reason)
        self.after(delay_ms, lambda rev=revision: self._refresh_live_snapshot(rev))

    def _refresh_live_snapshot(self, revision: int, attempts: int = 0) -> None:
        """Replace the editor base image only if this is still the newest edit."""
        if not self._preview_session.accepts(revision):
            return
        if not self._simulator_running():
            self._clear_live_preview(redraw=True)
            return
        image = self._capture_simulator_client()
        if image is None:
            if attempts < 6:
                self.after(120, lambda rev=revision, retry=attempts + 1: self._refresh_live_snapshot(rev, retry))
            else:
                self._preview_session.fail(revision, "实时画面捕获失败")
                self._redraw_canvas()
            return
        try:
            spec = self.read_spec()
            snapshot_key = self._lvgl_preview_key(self._project_page(spec))
            sync_reason = self._preview_session.reason
            if self._preview_session.accept(revision, image, snapshot_key):
                self._redraw_canvas(spec)
                self.log(f"LVGL 实时画面已同步: {sync_reason or '完成'}", logging.DEBUG)
        except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
            self._preview_session.fail(revision, "DSL 状态无效")

    def _clear_live_preview(self, redraw: bool = False) -> None:
        """Stop using a live session; keep the last valid frame on the device view."""
        changed = self._preview_session.state != "stopped" or self._preview_session.snapshot is not None
        self._preview_session.reset("模拟器未运行")
        self._simulator_structure_key = None
        if redraw and changed:
            try:
                self._redraw_canvas()
            except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
                pass

    def compare_last_simulator(self) -> None:
        """Manually refresh a comparison while the simulator is running."""
        if not self._simulator_process or self._simulator_process.poll() is not None:
            self.status.configure(text="请先运行 LVGL 模拟器，再执行视觉对比")
            return
        try:
            reference = self._capture_canvas_preview()
            revision = self._preview_session.begin_sync("手动视觉对比", reference)
            self._capture_visual_regression(revision)
        except (OSError, RuntimeError, ValueError, tk.TclError) as exc:
            self.status.configure(text=f"视觉对比不可用: {exc}")

    def run_simulator(self, request: RunRequest | None = None) -> None:
        if self._simulator_process and self._simulator_process.poll() is None:
            self.status.configure(text="模拟器已在运行")
            return
        if not self._simulator_project:
            self.status.configure(text="请先构建模拟器")
            return
        executable = find_executable(self._simulator_project)
        if executable is None:
            self.status.configure(text="未找到模拟器可执行文件；请先成功构建")
            return
        try:
            reference = self._render_scene_image()
            if reference is None:
                try:
                    reference = self._capture_canvas_preview()
                except (OSError, RuntimeError, ValueError, tk.TclError):
                    reference = None
            spec = self.read_spec()
            self._simulator_structure_key = lvgl_structure_key(spec)
            self._preview_session.note_fingerprint(self._simulator_structure_key)
            self._simulator_ipc_port = self._open_live_preview_port()
            frame_map_name = self._open_frame_mapping(int(spec["screen"]["width"]), int(spec["screen"]["height"]))
            self._frame_sequence = 0
            self._last_live_command = "无"
            log_path = self._simulator_project.root / "runtime.log"
            log_file = log_path.open("w", encoding="utf-8")
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            self._simulator_process = subprocess.Popen(
                [str(executable), "--ipc-port", str(self._simulator_ipc_port), "--frame-map", frame_map_name],
                cwd=self._simulator_project.root, stdout=log_file, stderr=subprocess.STDOUT,
                text=True, creationflags=flags,
            )
            revision = self._preview_session.begin_waiting(reference)
            if self._preview_display_mode == "compare":
                self._redraw_canvas()
            self.status.configure(text="LVGL 验证模拟器运行中")
            if request is not None:
                self._run_controller.complete(request, running=True)
            self._refresh_pipeline_controls()
            self._set_readonly_text(self.simulator_view, self._run_status_text(f"运行中: {executable}\n日志: {log_path}"))
            self.after(500, lambda process=self._simulator_process: self._poll_simulator(process))
            self.after(90, self._poll_live_preview_frame)
            self.after(700, lambda rev=revision: self._capture_visual_regression(rev, show_dialog=False))
        except (OSError, RuntimeError, ValueError, tk.TclError) as exc:
            self._simulator_ipc_port = None
            self._close_frame_mapping()
            self._clear_live_preview(redraw=True)
            self.status.configure(text=f"启动模拟器失败: {exc}")
            self.log(f"启动模拟器失败: {exc}", logging.ERROR)
            if request is not None:
                self._pipeline_failed(request, "启动模拟器", str(exc))

    def _poll_simulator(self, process: subprocess.Popen[str] | None = None) -> None:
        process = process or self._simulator_process
        if not process or process is not self._simulator_process:
            return
        code = process.poll()
        if code is None:
            self.after(500, lambda current=process: self._poll_simulator(current))
            return
        self._simulator_process = None
        if self._run_controller.stage == RunStage.RUNNING:
            self._run_controller.cancel()
        self._refresh_pipeline_controls()
        exit_detail = f"{code} (0x{code & 0xFFFFFFFF:08X})" if code else "0"
        self._simulator_ipc_port = None
        self._close_frame_mapping()
        if self._user_stopped_preview:
            self._preview_session.reset("用户停止")
            if self._preview_display_mode == "compare":
                self._redraw_canvas()
            self.status.configure(text=f"LVGL 模拟器已停止（{exit_detail}）")
            return
        fingerprint = self._simulator_structure_key or lvgl_structure_key(self._document.spec)
        if code:
            crash = self._read_crash_report()
            self._show_run_diagnostics(self._format_crash_diagnostics(exit_detail, crash))
            # No automatic retry — user must click Validate LVGL again.
            self._preview_session.fail_current(f"模拟器异常退出 {exit_detail}")
            if self._preview_display_mode == "compare":
                self._redraw_canvas()
            self.status.configure(text=f"LVGL 模拟器异常退出（{exit_detail}）")
            self.log(f"LVGL 模拟器异常退出: {exit_detail}", logging.WARNING)
            return
        self._preview_session.reset("模拟器退出")
        if self._preview_display_mode == "compare":
            self._redraw_canvas()
        self.status.configure(text="LVGL 模拟器已退出")
        self.log("LVGL 模拟器已正常退出", logging.INFO)

    def stop_simulator(self) -> None:
        self._user_stopped_preview = True
        self._validation_armed = False
        if self._auto_rebuild_job is not None:
            try:
                self.after_cancel(self._auto_rebuild_job)
            except tk.TclError:
                pass
            self._auto_rebuild_job = None
        self._auto_rebuild_output_dir = None
        self._run_controller.cancel()
        self._refresh_pipeline_controls()
        if self._pipeline_job is not None:
            try:
                self.after_cancel(self._pipeline_job)
            except tk.TclError:
                pass
            self._pipeline_job = None
        process = self._simulator_process
        if not process or process.poll() is not None:
            self._preview_session.reset("用户停止")
            if self._preview_display_mode == "compare":
                self._redraw_canvas()
            self.status.configure(text="已取消 LVGL 验证" if self._pipeline_worker_active else "没有正在运行的模拟器")
            return
        process.terminate()
        self._simulator_ipc_port = None
        self._close_frame_mapping()
        self._preview_session.reset("用户停止")
        if self._preview_display_mode == "compare":
            self._redraw_canvas()
        self.status.configure(text="已取消 LVGL 验证并请求停止模拟器")

    def open_device_window(self) -> None:
        if not self._simulator_running():
            self.status.configure(text="请先运行 LVGL 模拟器")
            return
        if self._send_live_command("WINDOW show", wait_ack=True, timeout=0.8):
            self.status.configure(text="已打开 SDL 设备窗口")
        else:
            self._mark_ipc_stale_and_rebuild("打开设备窗口失败")
            self.status.configure(text="无法显示设备窗口；预览已标记过期")

    def retry_current_preview(self) -> None:
        self._preview_session.auto_retry_count = 0
        self._request_preview_run(run_after_build=True, reason="manual")
        self.status.configure(text="正在重试当前 DSL 版本")

    def switch_windows_legacy_backend(self) -> None:
        self._set_preview_backend(PREVIEW_BACKEND_WINDOWS)
        self._preview_session.auto_retry_count = 0
        self._request_preview_run(run_after_build=True, reason="manual")
        self.status.configure(text="已切换 Windows Driver 兼容后端并重新运行")

    def _run_status_text(self, extra: str = "") -> str:
        profile = self._simulator_profile()
        backend = profile.get("backend", DEFAULT_PREVIEW_BACKEND)
        version = profile.get("sdl_version") or SDL2_RUNTIME["version"]
        lines = [
            f"预览后端: {backend}",
            f"SDL2: {version}" if backend == PREVIEW_BACKEND_SDL else "Windows Driver 兼容模式",
            f"LVGL: {LVGL9_SIMULATOR_TAG}",
            f"最后命令: {self._last_live_command}",
            "可在“更多”中切换 SDL / Windows 兼容后端。",
        ]
        if extra:
            lines.extend(["", extra])
        return "\n".join(lines)

    def _read_crash_report(self) -> dict:
        if not self._simulator_project:
            return {}
        path = self._simulator_project.root / "crash.json"
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _format_crash_diagnostics(self, exit_detail: str, crash: dict) -> str:
        log_path = self._simulator_project.root / "runtime.log" if self._simulator_project else Path("runtime.log")
        build_log = ""
        if self._simulator_project:
            ninja = self._simulator_project.build_dir / ".ninja_log"
            if ninja.is_file():
                build_log = ninja.read_text(encoding="utf-8", errors="replace")[-2000:]
        runtime = ""
        if log_path.is_file():
            runtime = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        return "\n".join([
            f"退出码: {exit_detail}",
            f"后端: {crash.get('backend') or self._simulator_profile().get('backend')}",
            f"最后命令: {crash.get('last_command') or self._last_live_command}",
            f"页面: {crash.get('page') or ''}",
            f"帧序号: {crash.get('frame', '')}",
            "崩溃报告: " + (json.dumps(crash, ensure_ascii=False) if crash else "无 crash.json"),
            "",
            "运行日志:",
            runtime or "（空）",
            "",
            "构建日志片段:",
            build_log or "（无）",
            "",
            "操作: 重试当前版本，或切换 Windows 兼容后端。",
        ])

    def _show_run_diagnostics(self, extra: str = "") -> None:
        self._set_readonly_text(self.simulator_view, self._run_status_text(extra))
        self._select_workspace_panel(self.simulator_tab)

    def open_simulator_project(self) -> None:
        if not self._simulator_project:
            self.status.configure(text="尚未创建模拟器工程")
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(self._simulator_project.root))
        except OSError as exc:
            self.status.configure(text=f"打开模拟器工程失败: {exc}")

    def preview_generation_diff(self) -> None:
        try:
            spec = self.read_spec()
            folder = filedialog.askdirectory(title="选择要比较的输出目录")
            if not folder:
                return
            with tempfile.TemporaryDirectory() as temp_folder:
                planned = generate(spec, Path(temp_folder))
                diffs = []
                for planned_path in planned:
                    existing = Path(folder) / planned_path.name
                    old = existing.read_text(encoding="utf-8").splitlines() if existing.exists() else []
                    new = planned_path.read_text(encoding="utf-8").splitlines()
                    diff = list(difflib.unified_diff(old, new, fromfile=f"当前/{planned_path.name}", tofile=f"生成后/{planned_path.name}", lineterm=""))
                    if diff:
                        diffs.extend(diff)
                self._set_readonly_text(self.generation_view, "\n".join(diffs) if diffs else "生成结果与当前目录中的文件一致。")
                self._select_workspace_panel(self.delivery_tab)
                self.status.configure(text="已生成 Diff 预览；未写入输出目录")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"生成 Diff 失败: {exc}")
            self.log(f"生成 Diff 失败: {exc}", logging.ERROR)

    def generate_files(self) -> None:
        try:
            spec = self.read_spec()
            findings = analyze_project_issues(spec)
            self.refresh_issues()
            if any(level == "错误" for level, _ in findings):
                self._select_workspace_panel(self.issues_tab)
                self.status.configure(text="生成已阻止：请先处理问题面板中的错误")
                return
            folder = filedialog.askdirectory(title="选择输出目录")
            if folder:
                output_dir = Path(folder)
                embed_font = spec.get("framework") == "lvgl"
                paths = generate(spec, output_dir, embed_lvgl_font=embed_font)
                if embed_font:
                    profile = find_embedded_runtime() or runtime_profile_at(self._runtime_cache_directory())
                    if not profile:
                        raise ValueError("内置 LVGL 字体转换环境未准备完成，请稍后重试")
                    font_source = generate_project_font(spec, output_dir, profile)
                    font_dir = output_dir / "dependencies" / "fonts"
                    paths.extend(path for path in (font_source, font_dir / "ui_project_font.h", font_dir / "ui_project_font.chars.txt") if path and path.exists())
                results = self._record_generation_results(paths)
                self.last_generated_dir = Path(folder)
                failed = [path.name for path, state in results if state != "静态校验通过"]
                self.refresh_issues()
                self.show_generation_results()
                if failed:
                    self.status.configure(text="生成完成，但校验失败: " + ", ".join(failed))
                    self.log("生成后校验失败: " + ", ".join(failed), logging.ERROR)
                else:
                    self.status.configure(text="已生成并通过静态校验: " + ", ".join(path.name for path in paths))
                    self.log("已生成文件: " + ", ".join(str(p) for p in paths))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            messagebox.showerror("生成失败", str(exc))
            self.log(f"生成失败: {exc}", logging.ERROR)


if __name__ == "__main__":
    UiProductivityApp().mainloop()
