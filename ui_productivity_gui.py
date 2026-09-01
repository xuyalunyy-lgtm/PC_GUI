#!/usr/bin/env python3
"""Small Tkinter desktop front end for ui_productivity.py (stdlib only)."""
from __future__ import annotations

import copy
import ctypes
import difflib
import hashlib
import json
import logging
import mmap
import os
import re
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

from ui_productivity import CONTAINER_TYPES, descendant_ids, generate, is_project_spec, lvgl_code, normalize_project, ordered_widgets, validate_spec, verify_source, widget_abs_xy, widget_parent_id, widgets_by_id
from lvgl_simulator import LVGL9_SIMULATOR_TAG, SimulatorProject, application_directory, configure_and_build, create_project, find_embedded_runtime, find_executable, generate_project_font, prepare_embedded_runtime, preflight as simulator_preflight, runtime_profile_at, project_text
from lvgl_assets import convert_image_to_lvgl, image_symbol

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
    "滑块进度色": "Slider Fill", "滑块旋钮色": "Knob Color",

    "标准流程：": "Workflow:", "一键运行": "Build & Run", "仅构建": "Build Only", "停止": "Stop", "更多 ▾": "More ▾",
    "预检": "Preflight", "检查内置环境": "Check Runtime", "修复内置环境": "Repair Runtime", "配置模拟器": "Simulator Settings", "打开工程目录": "Open Project Folder", "查看视觉对比": "View Visual Diff",
    "属性": "Properties", "样式": "Style", "行为": "Behavior", "应用全部属性": "Apply All Properties",
    "预览与代码": "Preview & Code", "预览布局:": "Layout:", "放大预览": "Preview", "放大代码": "Code", "双窗口": "Split",
    "自动重建": "Auto Rebuild", "TK 编辑": "TK Edit", "等待 LVGL": "Waiting LVGL", "LVGL 同步中": "LVGL Syncing", "LVGL 实时": "LVGL Live",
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
    """Single source of truth for Tk/LVGL preview lifecycle.

    ``revision`` invalidates delayed Tk callbacks from older simulator runs or
    older edits, preventing a late screenshot from replacing a newer frame.
    """

    state: str = "tk"
    snapshot: object | None = None
    snapshot_key: str | None = None
    reference: object | None = None
    revision: int = 0
    reason: str = ""

    def reset(self, reason: str = "") -> int:
        self.revision += 1
        self.state = "tk"
        self.snapshot = None
        self.snapshot_key = None
        self.reference = None
        self.reason = reason
        return self.revision

    def begin_waiting(self, reference: object | None = None, reason: str = "启动模拟器") -> int:
        self.revision += 1
        self.state = "waiting"
        self.snapshot = None
        self.snapshot_key = None
        self.reference = reference
        self.reason = reason
        return self.revision

    def begin_sync(self, reason: str, reference: object | None = None) -> int:
        self.revision += 1
        self.state = "syncing" if self.snapshot is not None else "waiting"
        if reference is not None:
            self.reference = reference
        self.reason = reason
        return self.revision

    def accepts(self, revision: int) -> bool:
        return revision == self.revision and self.state in {"waiting", "syncing"}

    def accept(self, revision: int, snapshot: object, snapshot_key: str) -> bool:
        if not self.accepts(revision):
            return False
        self.snapshot = snapshot
        self.snapshot_key = snapshot_key
        self.reference = None
        self.state = "live"
        self.reason = ""
        return True

    def fail(self, revision: int, reason: str) -> bool:
        if not self.accepts(revision):
            return False
        self.reset(reason)
        return True

    def use_live_frame(self, snapshot_key: str, force_tk: bool = False) -> bool:
        if force_tk or self.snapshot is None or self.state not in {"live", "syncing"}:
            return False
        return self.snapshot_key == snapshot_key or self.state == "syncing"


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


LIVE_HOT_FIELDS = {"x", "y", "width", "height", "text", "style", "min_value", "max_value", "value"}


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


def lvgl_structure_key(page_spec: dict) -> str:
    """Fingerprint that ignores hot-updated fields (geometry, text, style, slider)."""
    widgets = []
    for widget in page_spec.get("widgets", []):
        widgets.append({key: widget.get(key) for key in widget if key not in LIVE_HOT_FIELDS})
    relevant = {
        "page": page_spec.get("page"),
        "screen": page_spec.get("screen"),
        "components": page_spec.get("components"),
        "widgets": widgets,
    }
    return hashlib.sha256(json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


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
            x, y = float(widget.get("x", 0)), float(widget.get("y", 0))
            width, height = float(widget.get("width", 0)), float(widget.get("height", 0))
            if x < 0 or y < 0 or x + width > float(project["screen"]["width"]) or y + height > float(project["screen"]["height"]):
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
        self._canvas_scale_mode = "fit"
        self._log_expanded = False
        self._force_tk_preview = False
        self._preview_display_mode = "design"  # design | device | compare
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
        self.auto_rebuild_var = tk.BooleanVar(value=bool(self._settings.get("auto_rebuild_simulator", True)))
        self._simulator_project: SimulatorProject | None = None
        self._simulator_process: subprocess.Popen[str] | None = None
        self._simulator_building = False
        self._run_after_build = False
        self._simulator_ipc_port: int | None = None
        self._last_live_update = 0.0
        self._ipc_sequence = 0
        self._frame_mapping = None
        self._frame_mapping_name: str | None = None
        self._frame_mapping_size = 0
        self._auto_rebuild_job: str | None = None
        self._auto_rebuild_output_dir: Path | None = None
        self._auto_rebuild_process: subprocess.Popen[str] | None = None
        self._comparison_dialog: tk.Toplevel | None = None
        self._comparison_images = []
        self._visual_report: dict = {"difference_percent": 0.0, "status": "unknown", "findings": []}
        self._runtime_init_job: str | None = None
        self._build()
        self.log(f"应用启动；预览字体: {self.preview_font_family}")
        if not self._restore_last_session():
            self._load_text(EXAMPLE.read_text(encoding="utf-8"))
        self._runtime_init_job = self.after(250, self.initialize_embedded_runtime)

    def _configure_visual_style(self) -> None:
        """Apply a compact, calm visual language without adding dependencies."""
        colors = {
            "shell": "#9aa4b4",
            "left": "#c5cedb",
            "rail": "#dfe4ec",
            "inspector": "#e8edf4",
            "chrome": "#f6f8fb",
            "surface": "#ffffff",
            "well": "#0c1018",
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
        # Cancel delayed callbacks before draining Tcl events so a pending
        # preview refresh cannot run against a half-destroyed window.
        for job_name in ("_preview_job", "_runtime_init_job", "_auto_rebuild_job", "_json_import_job", "_code_preview_job", "_diagnostics_job"):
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
        if self._simulator_process and self._simulator_process.poll() is None:
            self._simulator_process.terminate()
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
        self.bind_all("<Control-1>", lambda _event: self._set_preview_display_mode("design"))
        self.bind_all("<Control-2>", lambda _event: self._set_preview_display_mode("device"))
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
        palette = ttk.Frame(mainbar, style="Toolbar.TFrame")
        palette.pack(side="left", padx=(0, 10))
        self._palette_buttons = {}
        for label, widget_type in (("文本", "label"), ("按钮", "button"), ("滑块", "slider"), ("容器", "container")):
            button = self._register_design(ttk.Button(palette, text=label, command=lambda kind=widget_type: self._start_widget_placement(kind)))
            button.pack(side="left", padx=(0, 3))
            self._palette_buttons[widget_type] = button
        image_button = self._register_design(ttk.Button(palette, text="图片", command=self.add_image))
        image_button.pack(side="left")
        self._palette_buttons["image"] = image_button
        edit_menu = self._add_toolbar_menu(mainbar, "编辑 ▾", [
            ("组合为容器 (Ctrl+G)", self._group_selected), ("解除组合 (Ctrl+Shift+G)", self._ungroup_selected),
            ("复制 (Ctrl+C)", self._copy_selected), ("粘贴 (Ctrl+V)", self._paste_selected),
            ("锁定/解锁", self._toggle_selected_state), ("显示/隐藏", lambda: self._toggle_selected_state("hidden")),
        ])
        self._register_design(ttk.Button(mainbar, text="生成文件", command=self.generate_files, style="Accent.TButton")).pack(side="left", padx=(0, 3))
        ttk.Button(mainbar, text="一键运行", command=self.build_and_run_simulator, style="Run.TButton").pack(side="left", padx=(0, 3))
        ttk.Button(mainbar, text="停止", command=self.stop_simulator, style="Danger.TButton").pack(side="left")
        self.language_var = tk.StringVar(value="中文")
        self.language_combo = ttk.Combobox(mainbar, textvariable=self.language_var, values=("中文", "English"), state="readonly", width=9)
        self.language_combo.bind("<<ComboboxSelected>>", lambda _event: self._set_language())
        self._add_toolbar_menu(mainbar, "更多 ▾", [
            ("加载示例", lambda: self._load_text(EXAMPLE.read_text(encoding="utf-8"))),
            ("保留上次项目：" + ("开" if self._remember_session_enabled() else "关"), self._toggle_remember_session),
            ("重命名图片", self.rename_image),
            ("自动重建", self._toggle_auto_rebuild),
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
                               ("打开工程目录", self.open_simulator_project), ("查看视觉对比", self.compare_last_simulator)):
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
        self.style_vars = {key: tk.StringVar() for key in ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all", "indicator_color", "knob_color")}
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
        for key in ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all", "indicator_color", "knob_color"):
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
        preview_group = ttk.Frame(canvas_chrome, style="Chrome.TFrame")
        preview_group.pack(side="left", padx=(0, 8))
        ttk.Label(preview_group, text="预览", style="Chrome.TLabel").pack(side="left")
        self.preview_design_btn = ttk.Button(preview_group, text="画布", command=lambda: self._set_preview_display_mode("design"), style="SegmentOn.TButton")
        self.preview_design_btn.pack(side="left", padx=(4, 2))
        self.preview_device_btn = ttk.Button(preview_group, text="设备", command=lambda: self._set_preview_display_mode("device"), style="Segment.TButton")
        self.preview_device_btn.pack(side="left", padx=(0, 2))
        self.preview_compare_btn = ttk.Button(preview_group, text="叠加", command=lambda: self._set_preview_display_mode("compare"), style="Segment.TButton")
        self.preview_compare_btn.pack(side="left")
        ttk.Label(canvas_chrome, text="屏幕", style="Chrome.TLabel").pack(side="left")
        self.screen_width = self._register_design(ttk.Entry(canvas_chrome, width=5))
        self.screen_width.pack(side="left", padx=(4, 0))
        ttk.Label(canvas_chrome, text="×", style="Chrome.TLabel").pack(side="left", padx=2)
        self.screen_height = self._register_design(ttk.Entry(canvas_chrome, width=5))
        self.screen_height.pack(side="left")
        self._register_design(ttk.Checkbutton(canvas_chrome, text="网格", variable=self.grid_enabled, command=self._grid_changed, style="Chrome.TCheckbutton")).pack(side="left", padx=(10, 2))
        self._register_design(ttk.Entry(canvas_chrome, textvariable=self.grid_size_var, width=3)).pack(side="left")
        self.fit_scale_btn = ttk.Button(canvas_chrome, text="适应", command=lambda: self._set_canvas_scale_mode("fit"), style="SegmentOn.TButton")
        self.fit_scale_btn.pack(side="left", padx=(10, 2))
        self.actual_scale_btn = ttk.Button(canvas_chrome, text="1:1", command=lambda: self._set_canvas_scale_mode("actual"), style="Segment.TButton")
        self.actual_scale_btn.pack(side="left")
        self.preview_state_label = ttk.Label(canvas_chrome, text="TK 编辑", style="PreviewTk.TLabel")
        self.preview_state_label.pack(side="right")
        self.screen_width.bind("<KeyRelease>", self._schedule_auto_preview)
        self.screen_height.bind("<KeyRelease>", self._schedule_auto_preview)
        self.canvas_frame = ttk.Frame(canvas_column, style="Well.TFrame", padding=6)
        self.canvas_frame.pack(fill="both", expand=True)
        well = self.ui_colors.get("well", "#171b22")
        self.canvas = tk.Canvas(self.canvas_frame, background=well, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-1>", self._canvas_press)
        self.canvas.bind("<B1-Motion>", self._canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<Double-1>", self._canvas_double_click)
        self.canvas.bind("<Motion>", self._canvas_hover)
        self.canvas.bind("<Button-3>", self._canvas_right_click)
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
        self.status.configure(text="画布预览")

    def _set_preview_display_mode(self, mode: str) -> str:
        """Choose the canvas source independently of design/run interaction."""
        if mode not in {"design", "device", "compare"}:
            return "break"
        self._preview_display_mode = mode
        self._refresh_preview_mode_buttons()
        self._redraw_canvas()
        labels = {"design": "设计画布", "device": "真实 LVGL 设备画面", "compare": "设计与 LVGL 叠加对比"}
        self.status.configure(text=labels[mode] + "（Ctrl+1/2/3）")
        return "break"

    def _refresh_preview_mode_buttons(self) -> None:
        if not hasattr(self, "preview_design_btn"):
            return
        for mode, button in (("design", self.preview_design_btn), ("device", self.preview_device_btn), ("compare", self.preview_compare_btn)):
            try:
                button.configure(style="SegmentOn.TButton" if mode == self._preview_display_mode else "Segment.TButton")
            except tk.TclError:
                pass

    def _advanced_tab_changed(self) -> None:
        try:
            if str(self.advanced_tabs.select()) == str(self.code_tab):
                self._refresh_code_preview()
            elif str(self.advanced_tabs.select()) in {str(self.issues_tab), str(self.navigation_tab), str(self.resources_tab)}:
                self._refresh_diagnostics()
        except (tk.TclError, AttributeError):
            pass

    def _set_preview_badge(self, state: str) -> None:
        if not hasattr(self, "preview_state_label"):
            return
        labels = {
            "tk": ("TK 编辑", "PreviewTk.TLabel"),
            "waiting": ("等待 LVGL", "PreviewWait.TLabel"),
            "syncing": ("LVGL 同步中", "PreviewSync.TLabel"),
            "live": ("LVGL 实时", "PreviewLive.TLabel"),
        }
        text, style = labels.get(state, labels["tk"])
        language = self.language_var.get() if hasattr(self, "language_var") else "中文"
        label = localized_text(text, language)
        key = (label, style)
        if getattr(self, "_preview_badge_key", None) == key:
            return
        self._preview_badge_key = key
        self.preview_state_label.configure(text=label, style=style)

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
        if run:
            self.mode_var.set("Run" if english else "运行模式")
        else:
            self.mode_var.set("Design" if english else "设计模式")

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
        if not hasattr(self, "fit_scale_btn"):
            return
        actual = self._canvas_scale_mode == "actual"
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
            chars = project_text(project)
            font_lines = [f"当前 UI 字体清单：{len(chars)} 个字形", "（模拟器将根据清单生成项目字体）", ""]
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
            self._close_stale_simulator(self._project_page(spec))
            self._redraw_canvas(spec)
        except tk.TclError:
            pass
        except (ValueError, json.JSONDecodeError):
            pass

    def log(self, message: str, level: int = logging.INFO) -> None:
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
        box = (float(ax), float(ay), float(ax) + float(widget.get("width", 0)), float(ay) + float(widget.get("height", 0)))
        parent = widget_parent_id(widget)
        by_id = widgets_by_id(widgets)
        while parent:
            node = by_id.get(parent)
            if node is None:
                break
            px, py = widget_abs_xy(node, widgets)
            clipped = self._intersect_rect(box, (float(px), float(py), float(px) + float(node.get("width", 0)), float(py) + float(node.get("height", 0))))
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
        with self.page_list.syncing():
            self.page_list.delete(0, "end")
        for name in names:
            initial = name == project["initial_page"]
            suffix = "  (initial)" if initial and self.language_var.get() == "English" else ("  (初始)" if initial else "")
            self.page_list.insert("end", name + suffix, tags=("initial",) if initial else ())
        self.event_page_combo.configure(values=tuple(names))
        if self.current_page not in names:
            self.current_page = project["initial_page"]
        index = names.index(self.current_page)
        self.page_list.selection_set(index)
        self.page_list.see(index)

    def _page_list_selected(self, _event: tk.Event) -> None:
        if self.run_mode:
            self._refresh_page_list()
            self.status.configure(text="运行模式为只读，请通过预览中的控件导航")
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
        self.status.configure(text="运行模式：点击控件执行导航" if self.run_mode else "设计模式：可拖动和调整控件")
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
            variable.set("" if not widget or widget.get("type") != "slider" else str(widget.get(key, defaults[key])))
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
            "text": widget_type in {"label", "button"},
            "asset": widget_type == "image",
            "component": widget_type == "component",
            "min_value": widget_type == "slider",
            "max_value": widget_type == "slider",
            "value": widget_type == "slider",
            "indicator_color": widget_type == "slider",
            "knob_color": widget_type == "slider",
            "image_align": widget_type == "image",
            "scrollable": widget_type in CONTAINER_TYPES,
            "clicked": widget_type == "button",
            "target_page": widget_type == "button",
        }
        for key in ("bg_color", "text_color", "border_color", "border_width", "radius", "opa", "pad_all"):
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
                            style[key] = int(value) if key in {"border_width", "radius", "opa", "pad_all"} else value
                    if style:
                        target["style"] = style
                validate_spec(spec)
                self._write_spec_to_editor(spec)
                self.render_preview(spec)
                self.status.configure(text=f"已批量应用布局/样式到 {len(targets)} 个控件")
                return
            previous_widget = copy.deepcopy(widget)
            previous_style = copy.deepcopy(widget.get("style", {})) if isinstance(widget.get("style", {}), dict) else {}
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
                style[key] = int(value) if key in {"border_width", "radius", "opa", "pad_all"} else value
            if style:
                widget["style"] = style
            else:
                widget.pop("style", None)
            if widget.get("type") == "slider":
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
            live_supported = live_base_matches and changed_fields <= LIVE_HOT_FIELDS
            live_updated = False
            if live_supported:
                if changed_fields & {"x", "y", "width", "height"}:
                    live_updated = self._send_live_geometry_pair(widget) or live_updated
                if "style" in changed_fields:
                    live_updated = self._send_live_styles(widget, previous_style) or live_updated
                if "text" in changed_fields:
                    live_updated = self._send_live_text(widget) or live_updated
                if changed_fields & {"min_value", "max_value", "value"}:
                    live_updated = self._send_live_slider(widget) or live_updated
            if live_updated:
                self._schedule_live_snapshot_refresh(120, "应用控件属性")
            self.render_preview(spec)
            if simulator_was_running and not self._simulator_running():
                if self._auto_rebuild_job is not None or self._simulator_building:
                    self.status.configure(text=f"已应用 {self.selected_widget} 属性；正在自动重建模拟器")
                else:
                    self.status.configure(text=f"已应用 {self.selected_widget} 属性；模拟器已关闭，请重新构建运行")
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
        if not self._simulator_running() or self._preview_session.state not in {"live", "syncing"}:
            return False
        return self._simulator_structure_key == lvgl_structure_key(self._project_page(spec))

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
        widgets = {str(item.get("id")): item for item in widgets_list}
        primary = widgets.get(str(self.selected_widget)) if self.selected_widget else None
        for widget_id in selected_ids:
            item = widgets.get(str(widget_id))
            if not item:
                continue
            ax, ay = widget_abs_xy(item, widgets_list)
            left = ox + float(ax) * scale
            top = oy + float(ay) * scale
            right = left + float(item.get("width", 0)) * scale
            bottom = top + float(item.get("height", 0)) * scale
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

    def _draw_live_compare_overlay(self, page_spec: dict, ox: float, oy: float, scale: float, snapshot_key: str) -> None:
        """Lay the real device frame over the editable canvas without taking it over."""
        session = self._preview_session
        if Image is None or ImageTk is None or session.snapshot is None or session.state not in {"live", "syncing"}:
            return
        if self._simulator_structure_key != lvgl_structure_key(page_spec):
            return
        width, height = max(1, int(round(float(page_spec["screen"]["width"]) * scale))), max(1, int(round(float(page_spec["screen"]["height"]) * scale)))
        image = session.snapshot.resize((width, height), Image.Resampling.LANCZOS).convert("RGBA")
        image.putalpha(105)
        photo = ImageTk.PhotoImage(image)
        self._image_refs["lvgl_compare_overlay"] = photo
        self.canvas.create_image(ox, oy, anchor="nw", image=photo, tags=("lvgl_compare_overlay",))
        self.canvas.create_rectangle(ox, oy, ox + width, oy + height, outline="#f2bd4b", width=1, dash=(4, 3), tags=("lvgl_compare_overlay",))
        self.canvas.create_text(ox + 6, oy + 6, anchor="nw", text="LVGL 叠加 41%", fill="#7a5511", font=(self.preview_font_family, max(7, int(round(10 * scale)))), tags=("lvgl_compare_overlay",))
        # Restore selection handles above the translucent device frame.
        self._draw_design_overlay(page_spec, ox, oy, scale, show_grid=False)

    def _redraw_canvas(self, spec: dict | None = None) -> None:
        if not hasattr(self, "canvas") or self._redrawing:
            return
        self._redrawing = True
        try:
            spec = spec or self.read_spec()
            spec = self._project_page(spec)
            width, height = float(spec["screen"]["width"]), float(spec["screen"]["height"])
            available_w = max(self.canvas.winfo_width() - 24, 1)
            available_h = max(self.canvas.winfo_height() - 24, 1)
            if self._canvas_scale_mode == "actual":
                scale = 1.0
                ox, oy = 12.0, 12.0
            else:
                scale = min(available_w / width, available_h / height)
                ox, oy = (self.canvas.winfo_width() - width * scale) / 2, (self.canvas.winfo_height() - height * scale) / 2
            screen_w, screen_h = width * scale, height * scale
            self._canvas_transform = (scale, ox, oy)
            for job in self._gif_jobs.values():
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
            self._gif_jobs = {}
            self._gif_items = {}
            self.canvas.delete("all")
            self._image_refs = {}
            self.canvas.create_rectangle(ox, oy, ox + screen_w, oy + screen_h, fill="#f3f5f7", outline="#8b96a3", width=2)
            snapshot_key = self._lvgl_preview_key(spec)
            preview_session = self._preview_session
            structure_live = (
                not self._force_tk_preview
                and self._preview_display_mode == "device"
                and preview_session.snapshot is not None
                and ImageTk is not None
                and preview_session.state in {"live", "syncing"}
                and self._simulator_structure_key == lvgl_structure_key(spec)
            )
            snapshot_stale = preview_session.snapshot is not None and preview_session.snapshot_key != snapshot_key
            if self._preview_display_mode == "device" and (preview_session.use_live_frame(snapshot_key, self._force_tk_preview) or structure_live) and ImageTk is not None:
                self._set_preview_badge("syncing" if preview_session.state == "syncing" or snapshot_stale else preview_session.state)
                photo_key = (id(preview_session.snapshot), int(screen_w), int(screen_h))
                if self._live_photo_key != photo_key or self._live_photo is None:
                    image = preview_session.snapshot.resize((max(1, int(round(screen_w))), max(1, int(round(screen_h)))), Image.Resampling.LANCZOS)
                    self._live_photo = ImageTk.PhotoImage(image)
                    self._live_photo_key = photo_key
                photo = self._live_photo
                self._image_refs["lvgl_snapshot"] = photo
                self.canvas.create_image(ox, oy, anchor="nw", image=photo, tags=("lvgl_snapshot",))
                self._draw_design_overlay(spec, ox, oy, scale, show_grid=False)
                scale_percent = int(round(scale * 100))
                scale_text = "1:1" if scale_percent == 100 else f"适配 {scale_percent}%"
                state_text = "真实 LVGL · 同步中" if preview_session.state == "syncing" else "真实 LVGL"
                self.canvas.create_text(ox + 6, oy - 10, anchor="sw", text=f"{int(width)} × {int(height)} · {state_text} · {scale_text}", fill="#d9e1e8", font=(self.preview_font_family, max(7, int(round(10 * scale)))))
                return
            if self.grid_enabled.get():
                grid = self._grid_size() * scale
                if grid >= 3:
                    x = ox + grid
                    while x < ox + screen_w:
                        self.canvas.create_line(x, oy, x, oy + screen_h, fill="#dbe1e7")
                        x += grid
                    y = oy + grid
                    while y < oy + screen_h:
                        self.canvas.create_line(ox, y, ox + screen_w, y, fill="#dbe1e7")
                        y += grid
            scale_percent = int(round(scale * 100))
            scale_text = "1:1" if scale_percent == 100 else f"适配 {scale_percent}%"
            canvas_font_size = max(7, int(round(14 * scale)))
            if preview_session.state == "waiting":
                self._set_preview_badge("waiting")
                mode_text = "Tk 编辑预览 · 等待 LVGL"
            elif self._preview_display_mode == "design" and preview_session.snapshot is not None and self._simulator_running():
                self._set_preview_badge("syncing" if snapshot_stale or preview_session.state == "syncing" else "live")
                mode_text = "Tk 编辑预览 · LVGL 同步中" if snapshot_stale or preview_session.state == "syncing" else "Tk 编辑预览 · LVGL 已同步"
            elif snapshot_stale and self._simulator_process and self._simulator_process.poll() is None:
                self._set_preview_badge("tk")
                mode_text = "Tk 编辑预览 · 修改未同步"
            else:
                self._set_preview_badge("tk")
                mode_text = "Tk 编辑预览"
            self.canvas.create_text(ox + 6, oy - 10, anchor="sw", text=f"{int(width)} × {int(height)} · {mode_text} · {scale_text}", fill="#d9e1e8", font=(self.preview_font_family, max(7, int(round(10 * scale)))))
            colors = {"label": ("", "#20252b"), "button": ("#3478c9", "#ffffff"), "slider": ("#dbe4ed", "#3478c9"), "image": ("#d7dde4", "#303943"), "component": ("#eadcf8", "#5b3b78"), "custom_container": ("#e8e1cf", "#635734"), "container": ("#e4e8ec", "#303943")}
            for widget in ordered_widgets(spec.get("widgets", [])):
                if self._editor_state.get(str(widget.get("id")), {}).get("hidden"):
                    continue
                clip = self._widget_clip_rect(widget, spec.get("widgets", []))
                if clip is None:
                    continue
                x, y = widget_abs_xy(widget, spec.get("widgets", []))
                w, h = float(widget.get("width", 0)), float(widget.get("height", 0))
                left, top, right, bottom = ox + x * scale, oy + y * scale, ox + (x + w) * scale, oy + (y + h) * scale
                clip_left, clip_top, clip_right, clip_bottom = ox + clip[0] * scale, oy + clip[1] * scale, ox + clip[2] * scale, oy + clip[3] * scale
                left, top, right, bottom = max(left, clip_left), max(top, clip_top), min(right, clip_right), min(bottom, clip_bottom)
                # A withdrawn Tk window reports a 1px canvas during automated
                # checks.  Keep image resources alive even at that scale.
                if (right - left < 1 or bottom - top < 1) and widget.get("type") != "image":
                    continue
                fill, text_color = colors.get(widget.get("type"), colors["container"])
                style = widget.get("style", {}) if isinstance(widget.get("style", {}), dict) else {}
                fill = style.get("bg_color", fill)
                text_color = style.get("text_color", text_color)
                tag = f"widget:{widget.get('id')}"
                if widget.get("type") == "label":
                    # LVGL labels are empty unless the DSL explicitly provides
                    # text; an id is metadata, never display content.
                    label_text = str(widget.get("text", ""))
                    if label_text:
                        self.canvas.create_text(left, top + max(h * scale / 2, 8), anchor="w", text=label_text, fill=text_color, font=(self.preview_font_family, canvas_font_size), tags=(tag,))
                elif widget.get("type") == "image":
                    image_path = IMAGE_DIR / english_asset_name(str(widget.get("asset", "")))
                    try:
                        photo = None
                        if Image is not None and ImageTk is not None:
                            source_image = Image.open(image_path)
                            image = source_image
                            target_size = (max(1, int(w * scale)), max(1, int(h * scale)))
                            image_align = str(widget.get("image_align", "contain"))
                            if str(image_path).lower().endswith(".gif") and ImageSequence is not None and getattr(image, "n_frames", 1) > 1:
                                cache_key = (str(image_path), image_path.stat().st_mtime_ns, target_size, image_align)
                                cached = self._gif_cache.get(cache_key)
                                if cached is None:
                                    frames, durations = [], []
                                    for frame in ImageSequence.Iterator(image):
                                        rendered = frame.convert("RGBA")
                                        if image_align == "stretch":
                                            rendered = rendered.resize(target_size, Image.Resampling.LANCZOS)
                                        else:
                                            rendered.thumbnail(target_size, Image.Resampling.LANCZOS)
                                        frames.append(ImageTk.PhotoImage(rendered))
                                        durations.append(max(20, int(frame.info.get("duration", 100))))
                                    self._gif_cache[cache_key] = (frames, durations)
                                else:
                                    frames, durations = cached
                                self._image_refs[widget.get("id")] = frames
                                frame_width, frame_height = frames[0].width(), frames[0].height()
                                image_x = left + (target_size[0] - frame_width) / 2 if image_align == "contain" else left
                                image_y = top + (target_size[1] - frame_height) / 2 if image_align == "contain" else top
                                item = self.canvas.create_image(image_x, image_y, anchor="nw", image=frames[0], tags=(tag,))
                                self._gif_items[widget.get("id")] = [item, frames, durations, 0]
                                self._gif_jobs[widget.get("id")] = self.after(durations[0], lambda wid=widget.get("id"): self._animate_gif(wid))
                            else:
                                cache_key = (str(image_path), image_path.stat().st_mtime_ns, target_size, image_align)
                                photo = self._photo_cache.get(cache_key)
                                if photo is None:
                                    image = image.convert("RGBA")
                                    if image_align == "stretch":
                                        image = image.resize(target_size, Image.Resampling.LANCZOS)
                                    else:
                                        image.thumbnail(target_size, Image.Resampling.LANCZOS)
                                    photo = ImageTk.PhotoImage(image)
                                    self._photo_cache[cache_key] = photo
                            source_image.close()
                        else:
                            photo = tk.PhotoImage(file=str(image_path))
                        if photo is None:
                            pass
                        else:
                            self._image_refs[widget.get("id")] = photo
                            image_x = left + (target_size[0] - photo.width()) / 2 if image_align == "contain" else left
                            image_y = top + (target_size[1] - photo.height()) / 2 if image_align == "contain" else top
                            self.canvas.create_image(image_x, image_y, anchor="nw", image=photo, tags=(tag,))
                    except (OSError, tk.TclError, ValueError):
                        self.canvas.create_rectangle(left, top, right, bottom, fill=fill, outline=text_color, tags=(tag,))
                        self.canvas.create_text((left + right) / 2, (top + bottom) / 2, text="图片无法读取", fill=text_color, font=(self.preview_font_family, canvas_font_size), tags=(tag,))
                elif widget.get("type") == "slider":
                    border = style.get("border_color", "#3478c9")
                    track_top = top + max(2, (bottom - top) * 0.3)
                    track_bottom = bottom - max(2, (bottom - top) * 0.3)
                    self.canvas.create_rectangle(left, track_top, right, track_bottom, fill=fill, outline=border, tags=(tag,))
                    minimum, maximum = float(widget.get("min_value", 0)), float(widget.get("max_value", 100))
                    value = float(widget.get("value", minimum))
                    progress = 0 if maximum <= minimum else min(1, max(0, (value - minimum) / (maximum - minimum)))
                    knob_x = left + (right - left) * progress
                    indicator = style.get("indicator_color", "#3478c9")
                    self.canvas.create_rectangle(left, track_top, knob_x, track_bottom, fill=indicator, outline="", tags=(tag,))
                    radius = max(4, min((bottom - top) / 2, 10))
                    knob = style.get("knob_color", indicator)
                    self.canvas.create_oval(knob_x - radius, (top + bottom) / 2 - radius, knob_x + radius, (top + bottom) / 2 + radius, fill=knob, outline=knob, tags=(tag,))
                else:
                    self.canvas.create_rectangle(left, top, right, bottom, fill=fill, outline=text_color, tags=(tag,))
                    if widget.get("type") == "container" and int(style.get("pad_all", 0) or 0) > 0:
                        inset = float(style["pad_all"]) * scale
                        self.canvas.create_rectangle(left + inset, top + inset, right - inset, bottom - inset, outline="#8aa4bf", dash=(3, 2), tags=(tag, "container_padding"))
                    # Containers and declared components are structural LVGL
                    # objects.  They do not receive text in generated code, so
                    # never paint their id as a preview-only placeholder.
                    label = str(widget.get("text", "")) if widget.get("type") == "button" else ""
                    if label:
                        self.canvas.create_text((left + right) / 2, (top + bottom) / 2, text=label, fill=text_color, font=(self.preview_font_family, canvas_font_size), tags=(tag,))
                selected_ids = set(self.selected_ids or ([self.selected_widget] if self.selected_widget else []))
                if widget.get("id") in selected_ids:
                    if widget.get("id") == self.selected_widget:
                        self._draw_primary_selection(left, top, right, bottom, tag, widget, ox, oy)
                    else:
                        self.canvas.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#5b8def", width=1, tags=("selection", tag))
            if self._preview_display_mode == "compare" and not self._force_tk_preview:
                self._draw_live_compare_overlay(spec, ox, oy, scale, snapshot_key)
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
        """Resolve a widget by canvas tags or, for a LVGL snapshot, DSL geometry."""
        current = self.canvas.find_withtag("current")
        if current:
            for tag in self.canvas.gettags(current[0]):
                if tag.startswith("widget:"):
                    return tag.split(":", 1)[1]
        try:
            pointer_x = event.x if event is not None else self.canvas.winfo_pointerx() - self.canvas.winfo_rootx()
            pointer_y = event.y if event is not None else self.canvas.winfo_pointery() - self.canvas.winfo_rooty()
            scale, ox, oy = self._canvas_transform
            x, y = (pointer_x - ox) / max(scale, 0.001), (pointer_y - oy) / max(scale, 0.001)
            widgets = self._active_widgets(self.read_spec())
            for widget in reversed(ordered_widgets(widgets)):
                if self._editor_state.get(str(widget.get("id")), {}).get("hidden"):
                    continue
                clip = self._widget_clip_rect(widget, widgets)
                if clip and clip[0] <= x <= clip[2] and clip[1] <= y <= clip[3]:
                    return str(widget.get("id", ""))
        except (ValueError, TypeError, json.JSONDecodeError, tk.TclError):
            pass
        return None

    def _canvas_press(self, event: tk.Event) -> None:
        if self._place_tool and not self.run_mode:
            self._place_widget_from_event(event)
            return
        widget_id = self._canvas_widget_at_pointer(event)
        if self.run_mode:
            self._run_canvas_action(widget_id)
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
            right = ox + (float(ax) + float(widget.get("width", 0))) * scale
            bottom = oy + (float(ay) + float(widget.get("height", 0))) * scale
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
                                    "live_sync": self._live_preview_matches(spec), "last_dx": 0.0, "last_dy": 0.0}
            self.status.configure(text=f"已选中 {self.selected_widget}，拖动可移动，右下角可调整尺寸" if self.selected_widget else "未选中控件")
            self.log(f"选中控件: {self.selected_ids} ({mode})")
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            self._drag_state = None

    def _run_canvas_action(self, widget_id: str | None) -> None:
        if not widget_id:
            return
        now = time.monotonic()
        if now - self._last_runtime_click < 0.35:
            self.log("运行点击被防抖忽略", logging.DEBUG)
            return
        self._last_runtime_click = now
        try:
            project = normalize_project(self.read_spec())
            widget = next(item for item in self._active_widgets(project) if item.get("id") == widget_id)
            event = widget.get("events", {}).get("clicked", {})
            if event.get("action") == "navigate":
                target = event.get("page")
                if any(page.get("name") == target for page in project["pages"]):
                    self._runtime_history.append(self.current_page)
                    self.current_page = target
                    self._refresh_page_list(project)
                    self.render_preview()
                    self.log(f"运行导航: {self.current_page}")
            elif event.get("action") == "back":
                target = self._runtime_history.pop() if self._runtime_history else project.get("initial_page")
                if target and target != self.current_page:
                    self.current_page = target
                    self._refresh_page_list(project)
                    self.render_preview()
                    self.log(f"运行返回: {self.current_page}")
                else:
                    self.log("运行返回忽略: 没有可返回的页面", logging.WARNING)
            else:
                self.log(f"运行点击无动作: {widget_id}", logging.DEBUG)
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            self.log(f"运行事件无效: {widget_id}", logging.WARNING)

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
                if live:
                    self._send_live_geometry(widget)
            self._write_spec_to_editor(spec)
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
            self.status.configure(text=f"已更新 {state['id']} 的布局；点击“保存 DSL”写入磁盘")
            self.log(f"完成布局调整: {state['id']} ({state['mode']})")
            if state.get("live_sync") and self._simulator_running():
                self._schedule_live_snapshot_refresh(180, "调整控件布局")
            self._refresh_page_list(state["spec"])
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
            page_spec = self._project_page(spec)
            self._close_stale_simulator(page_spec)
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
        """Stop a simulator that can no longer represent the current DSL.

        A syncing session deliberately keeps its previous frame while an IPC
        update is in flight.  A live session with a different fingerprint,
        however, requires generated code changes and must not remain running
        behind a Tk fallback preview.
        """
        session = self._preview_session
        if not self._simulator_running() or session.state not in {"live", "syncing"}:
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
        session.reset("DSL 已改变，需要重新构建模拟器")
        self._simulator_structure_key = None
        self._live_photo = None
        if self.auto_rebuild_var.get() and rebuild_output is not None:
            self._auto_rebuild_output_dir = rebuild_output
            if self._auto_rebuild_job is not None:
                try:
                    self.after_cancel(self._auto_rebuild_job)
                except tk.TclError:
                    pass
            self._auto_rebuild_job = self.after(350, self._auto_rebuild_stale_simulator)
            self.status.configure(text="DSL 已改变；正在自动重建 LVGL 模拟器")
        else:
            self.status.configure(text="属性已应用；LVGL 模拟器已关闭，请重新构建运行")
        self.log("当前 DSL 无法实时同步，已关闭过期的 LVGL 模拟器", logging.INFO)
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
        self.build_simulator(run_when_ready=True, output_dir=output_dir)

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
        }
        if widget_type not in defaults:
            raise ValueError(f"未知控件类型: {widget_type}")
        prefix, text, width, height = defaults[widget_type]
        if widget_type == "image" and not asset:
            raise ValueError("图片控件需要 asset")
        return prefix, text, width, height

    def _widget_type_caption(self, widget_type: str) -> str:
        labels = {"label": "文本", "button": "按钮", "slider": "滑块", "container": "容器", "image": "图片"}
        return labels.get(widget_type, widget_type)

    def _start_widget_placement(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        if widget_type not in {"label", "button", "slider", "container", "image", "component"}:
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

    def _canvas_to_spec_xy(self, event: tk.Event) -> tuple[int, int]:
        scale, ox, oy = self._canvas_transform
        x = (event.x - ox) / max(scale, 0.001)
        y = (event.y - oy) / max(scale, 0.001)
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
        profile = profiles.setdefault("lvgl9_windows", {"version": "9", "backend": "windows", "lvgl_root": "", "assets_dir": "", "cmake": "cmake", "compiler": "", "ninja": ""})
        profile.setdefault("ninja", "")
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
            content += "LVGL、CMake、Ninja、clang 均已就绪。\n\n" + "\n".join(f"{key}: {value}" for key, value in active.items())
        elif self._simulator_building:
            content += "正在由应用自动准备运行环境，请稍候。"
        else:
            content += "环境缺失。应用会在启动时自动准备；也可点击“修复内置环境”立即重试。"
        self._set_readonly_text(self.simulator_view, content)
        self._select_workspace_panel(self.simulator_tab)

    def initialize_embedded_runtime(self) -> None:
        self._runtime_init_job = None
        if self._simulator_building:
            return
        bundled = find_embedded_runtime()
        cached = runtime_profile_at(self._runtime_cache_directory())
        if bundled or cached:
            self._apply_runtime_profile(bundled or cached, "发行包内置环境" if bundled else "本地自动缓存")
            return
        target = self._runtime_cache_directory()
        self._simulator_building = True
        self.log(f"开始自动准备内置模拟器环境: {target}")
        self.status.configure(text="正在自动准备内置 LVGL 模拟器环境")
        def worker():
            try:
                profile, result = prepare_embedded_runtime(target)
                self.after(0, lambda: self._embedded_runtime_complete(profile, result, None))
            except Exception as exc:
                self.after(0, lambda error=exc: self._embedded_runtime_complete({}, [], error))
        threading.Thread(target=worker, daemon=True).start()

    def _embedded_runtime_complete(self, values: dict[str, str], result: list[str], error: Exception | None) -> None:
        self._simulator_building = False
        if error:
            self.status.configure(text="内置模拟器环境准备失败")
            self.log(f"内置模拟器环境准备失败: {error}", logging.ERROR)
            return
        self._apply_runtime_profile(values, "本地自动准备环境")
        self.status.configure(text="内置 LVGL、CMake、Ninja 和 clang 已准备")
        self.log("内置模拟器环境准备完成: " + "; ".join(result))

    def configure_simulator(self) -> None:
        profile = self._simulator_profile()
        dialog = tk.Toplevel(self)
        dialog.title("LVGL 9 Windows 模拟器配置")
        dialog.transient(self)
        dialog.grab_set()
        values = {key: tk.StringVar(value=str(profile.get(key, ""))) for key in ("lvgl_root", "assets_dir", "cmake", "ninja", "compiler")}
        labels = {
            "lvgl_root": "LVGL 9 根目录（包含 lvgl.h）",
            "assets_dir": "已转换图片 C 文件目录（无图片可留空）",
            "cmake": "CMake 命令或路径",
            "ninja": "Ninja 命令或路径（可留空）",
            "compiler": "C/C++ 编译器（可留空，让 CMake 自动选择）",
        }
        for row, key in enumerate(values):
            ttk.Label(dialog, text=labels[key]).grid(row=row, column=0, sticky="w", padx=8, pady=5)
            ttk.Entry(dialog, textvariable=values[key], width=58).grid(row=row, column=1, padx=8, pady=5)
        def save():
            profile.update({key: value.get().strip() for key, value in values.items()})
            self._save_settings()
            dialog.destroy()
            self.status.configure(text="已保存 LVGL 9 Windows 模拟器配置")
        ttk.Button(dialog, text="保存", command=save).grid(row=len(values), column=1, sticky="e", padx=8, pady=8)

    def _simulator_output_dir(self) -> Path | None:
        if self.last_generated_dir and self.last_generated_dir.exists():
            return self.last_generated_dir
        folder = filedialog.askdirectory(title="选择模拟器输出目录")
        return Path(folder) if folder else None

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
        """Run the normal simulator workflow: preflight, build, then launch."""
        if self._simulator_process and self._simulator_process.poll() is None:
            self.status.configure(text="模拟器已在运行")
            return
        self.build_simulator(run_when_ready=True)

    def build_simulator(self, run_when_ready: bool = False, output_dir: Path | None = None) -> None:
        if self._simulator_building:
            self.status.configure(text="模拟器正在构建，请稍候")
            return
        self._run_after_build = False
        try:
            spec = self.read_spec()
            converted = self._convert_lvgl_resources(spec)
            profile = copy.deepcopy(self._simulator_profile())
            if not self.simulator_preflight():
                self.status.configure(text="模拟器预检失败")
                return
            output_dir = output_dir or self._simulator_output_dir()
            if output_dir is None:
                return
            self._simulator_project = create_project(spec, output_dir, profile)
            self._simulator_building = True
            self._run_after_build = run_when_ready
            width, height = spec["screen"]["width"], spec["screen"]["height"]
            self._set_readonly_text(self.simulator_view, f"正在构建 {width} × {height} 模拟器: {self._simulator_project.root}\n")
            self.log(f"模拟器屏幕尺寸已同步: {width} × {height}")
            if converted:
                self.log("模拟器构建前已同步图片资源: " + "; ".join(converted))
            def worker():
                code, output = configure_and_build(self._simulator_project, profile)
                self.after(0, lambda: self._simulator_build_complete(code, output))
            threading.Thread(target=worker, daemon=True).start()
        except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self._run_after_build = False
            self.status.configure(text=f"创建模拟器工程失败: {exc}")
            self.log(f"创建模拟器工程失败: {exc}", logging.ERROR)

    def _simulator_build_complete(self, code: int, output: str) -> None:
        self._simulator_building = False
        run_after_build = self._run_after_build
        self._run_after_build = False
        state = "构建成功" if code == 0 else f"构建失败（退出码 {code}）"
        self._set_readonly_text(self.simulator_view, state + "\n\n" + output[-16000:])
        self.status.configure(text=state)
        self.log(state, logging.INFO if code == 0 else logging.ERROR)
        if code == 0 and run_after_build:
            self.run_simulator()

    def _capture_canvas_preview(self) -> "Image.Image":
        """Capture only the rendered device area, normalized to DSL pixels."""
        if ImageGrab is None or Image is None:
            raise RuntimeError("缺少 Pillow ImageGrab，无法捕获 GUI 预览")
        spec = self.read_spec()
        width, height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
        selected, grid = self.selected_widget, self.grid_enabled.get()
        force_tk_preview = self._force_tk_preview
        try:
            # A visual comparison needs the editable Tk reference, not a cached
            # LVGL screenshot. This flag affects drawing only and never mutates
            # the live-preview session or invalidates asynchronous callbacks.
            self._force_tk_preview = True
            self.deiconify()
            self.lift()
            # Selection handles and the editor grid are design aids, not pixels
            # produced by LVGL, so hide them for a meaningful comparison.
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
                raise RuntimeError("无法捕获 GUI 预览窗口")
            return image.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
        finally:
            self.selected_widget = selected
            self.grid_enabled.set(grid)
            self._force_tk_preview = force_tk_preview
            self._redraw_canvas(spec)

    @staticmethod
    def _grab_window_region(hwnd: int, screen_box: tuple[int, int, int, int]) -> "Image.Image | None":
        """Capture a target HWND and crop a region expressed in screen coordinates.

        Pillow's ``window=`` path asks Windows to render that specific window,
        avoiding unrelated desktop pixels when another application overlaps it.
        """
        if not hwnd or ImageGrab is None:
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
        try:
            captured = ImageGrab.grab(window=hwnd, include_layered_windows=True).convert("RGB")
        except (OSError, TypeError):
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
            if image is None:
                return None
            return image.resize((width, height), Image.Resampling.LANCZOS)
        except (AttributeError, OSError, tk.TclError):
            return None

    def _visual_diff(self, preview: "Image.Image", actual: "Image.Image", spec: dict) -> tuple["Image.Image", int, int, list[dict]]:
        """Return a red heatmap and the count of meaningful differing pixels."""
        width, height = preview.size
        ignored = Image.new("1", (width, height), 0)
        drawer = ImageDraw.Draw(ignored)
        widgets = self._active_widgets(spec)
        for widget in widgets:
            if widget.get("type") == "image" and str(widget.get("asset", "")).lower().endswith(".gif"):
                x, y = widget_abs_xy(widget, widgets)
                drawer.rectangle((x, y, x + int(widget.get("width", 0)), y + int(widget.get("height", 0))), fill=1)
        output = actual.copy()
        output_pixels, preview_pixels, actual_pixels, ignored_pixels = output.load(), preview.load(), actual.load(), ignored.load()
        changed = 0
        tolerance = 18
        for y in range(height):
            for x in range(width):
                if ignored_pixels[x, y]:
                    continue
                delta = max(abs(preview_pixels[x, y][channel] - actual_pixels[x, y][channel]) for channel in range(3))
                if delta > tolerance:
                    changed += 1
                    red, green, blue = actual_pixels[x, y]
                    output_pixels[x, y] = (min(255, (red + 255) // 2), green // 3, blue // 3)
        findings = []
        for widget in widgets:
            wid = str(widget.get("id", ""))
            clip = self._widget_clip_rect(widget, widgets)
            if not wid or clip is None:
                continue
            left, top, right, bottom = (max(0, int(clip[0])), max(0, int(clip[1])), min(width, int(clip[2])), min(height, int(clip[3])))
            area = max(1, (right - left) * (bottom - top))
            local_changed = sum(1 for py in range(top, bottom) for px in range(left, right) if not ignored_pixels[px, py] and max(abs(preview_pixels[px, py][channel] - actual_pixels[px, py][channel]) for channel in range(3)) > tolerance)
            ratio = local_changed / area * 100
            if local_changed and ratio >= 8:
                kind = "图片" if widget.get("type") == "image" else "文本/原生样式" if widget.get("type") in {"label", "button"} else "布局/容器样式" if widget.get("type") in CONTAINER_TYPES else "控件样式"
                findings.append({"id": wid, "type": kind, "changed_pixels": local_changed, "difference_percent": round(ratio, 2)})
        return output, changed, width * height, sorted(findings, key=lambda item: item["changed_pixels"], reverse=True)

    def _show_visual_comparison(self, preview: "Image.Image", actual: "Image.Image", heatmap: "Image.Image", changed: int, total: int, output_dir: Path, findings: list[dict]) -> None:
        if ImageTk is None:
            return
        if self._comparison_dialog and self._comparison_dialog.winfo_exists():
            self._comparison_dialog.destroy()
        dialog = tk.Toplevel(self)
        self._comparison_dialog = dialog
        dialog.title("LVGL 视觉一致性对比")
        dialog.transient(self)
        dialog.geometry("1040x520")
        percent = changed / max(1, total) * 100
        state = "存在差异" if percent > 5 else "已同步"
        ttk.Label(dialog, text=f"{state} · 差异像素：{changed:,} / {total:,}（{percent:.2f}%）；GIF 动画区域已忽略", style="Status.TLabel").pack(fill="x", padx=10, pady=(10, 6))
        row = ttk.Frame(dialog, padding=(10, 0, 10, 10))
        row.pack(fill="both", expand=True)
        self._comparison_images = []
        for label, image in (("GUI 预览", preview), ("LVGL 模拟器", actual), ("差异热图（红色）", heatmap)):
            card = ttk.Labelframe(row, text=label, padding=6)
            card.pack(side="left", fill="both", expand=True, padx=4)
            photo = ImageTk.PhotoImage(image)
            self._comparison_images.append(photo)
            ttk.Label(card, image=photo).pack(expand=True)
        issues = ttk.Labelframe(dialog, text="问题控件（点击定位）", padding=6)
        issues.pack(fill="x", padx=10, pady=(0, 8))
        if findings:
            for item in findings[:8]:
                ttk.Button(issues, text=f"{item['id']} · {item['type']} · {item['difference_percent']:.1f}%", command=lambda wid=item["id"]: self._focus_visual_finding(wid), style="Quiet.TButton").pack(side="left", padx=(0, 5))
        else:
            ttk.Label(issues, text="未发现超过控件阈值的局部差异").pack(anchor="w")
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
            heatmap, changed, total, findings = self._visual_diff(preview, actual, spec)
            output_dir = self._simulator_project.root / "visual_compare"
            output_dir.mkdir(parents=True, exist_ok=True)
            preview.save(output_dir / "gui_preview.png")
            actual.save(output_dir / "lvgl_simulator.png")
            heatmap.save(output_dir / "difference_heatmap.png")
            difference_percent = round(changed / max(1, total) * 100, 3)
            self._visual_report = {"changed_pixels": changed, "total_pixels": total, "difference_percent": difference_percent,
                "status": "warning" if difference_percent > 5 else "synced", "findings": findings, "gif_regions_ignored": True}
            (output_dir / "summary.json").write_text(json.dumps(self._visual_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            snapshot_key = self._lvgl_preview_key(self._project_page(spec))
            if not self._preview_session.accept(revision, actual.copy(), snapshot_key):
                return
            self._redraw_canvas(spec)
            if show_dialog:
                self._show_visual_comparison(preview, actual, heatmap, changed, total, output_dir, findings)
            status = "存在差异" if difference_percent > 5 else "已同步"
            self.status.configure(text=f"LVGL 视觉{status}：{difference_percent:.2f}%")
            self.log(f"视觉对比完成：{changed}/{total} 像素不同；{status}；输出: {output_dir}")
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
        self._frame_mapping_name = f"Local\\UIProductivityFrame_{os.getpid()}_{time.monotonic_ns()}"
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

    def _send_live_command(self, command: str, wait_ack: bool = False) -> bool:
        """Send one revisioned command and optionally confirm simulator execution."""
        if not self._simulator_running() or not self._simulator_ipc_port:
            return False
        self._ipc_sequence += 1
        sequence = self._ipc_sequence
        operation, separator, arguments = command.partition(" ")
        wire = f"{operation} {sequence}{separator}{arguments}".encode("utf-8")
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                if wait_ack:
                    client.settimeout(0.35)
                client.sendto(wire, ("127.0.0.1", self._simulator_ipc_port))
                if not wait_ack:
                    return True
                while True:
                    reply = client.recv(96).decode("ascii", "replace").split()
                    if len(reply) >= 2 and reply[1] == str(sequence):
                        return reply[0] == "ACK"
        except (OSError, UnicodeEncodeError):
            return False

    def _capture_shared_frame(self) -> "Image.Image | None":
        """Request and read an LVGL ARGB8888 frame without screen capture."""
        if Image is None or self._frame_mapping is None or not self._send_live_command("FRAME", wait_ack=True):
            return None
        try:
            self._frame_mapping.seek(0)
            header = self._frame_mapping.read(24)
            magic, width, height, stride, sequence, data_size = struct.unpack("<6I", header)
            if magic != 0x55494652 or width <= 0 or height <= 0 or stride < width * 4 or data_size < stride * height:
                return None
            raw = self._frame_mapping.read(data_size)
            if len(raw) != data_size:
                return None
            return Image.frombytes("RGBA", (width, height), raw, "raw", "BGRA", stride, 1).convert("RGB")
        except (OSError, ValueError, struct.error):
            return None

    def _send_live_geometry(self, widget: dict, force: bool = False) -> bool:
        """Coalesce high-frequency drag updates for the simulator's LVGL thread."""
        process = self._simulator_process
        if not process or process.poll() is not None or not self._simulator_ipc_port:
            return False
        now = time.monotonic()
        if not force and now - self._last_live_update < 1 / 45:
            return False
        command = "SIZE" if self._drag_state and self._drag_state.get("mode") == "resize" else "MOVE"
        if command == "SIZE":
            first, second = int(widget.get("width", 0)), int(widget.get("height", 0))
        else:
            first, second = int(widget.get("x", 0)), int(widget.get("y", 0))
        try:
            identifiers = [str(widget.get("id"))]
            if widget.get("type") == "container":
                identifiers.append(f"{widget.get('id')}__visual")
            acknowledged = all(self._send_live_command(f"{command} {item} {first} {second}", wait_ack=force) for item in identifiers)
            self._last_live_update = now
            return acknowledged
        except OSError:
            return False

    def _send_live_geometry_pair(self, widget: dict) -> bool:
        """Apply position and size entered in the property panel as one update."""
        if not self._simulator_running() or not self._simulator_ipc_port:
            return False
        identifiers = [str(widget.get("id"))]
        if widget.get("type") == "container":
            identifiers.append(f"{widget.get('id')}__visual")
        commands = tuple(command for item in identifiers for command in (
            f"MOVE {item} {int(widget.get('x', 0))} {int(widget.get('y', 0))}",
            f"SIZE {item} {int(widget.get('width', 0))} {int(widget.get('height', 0))}",
        ))
        return all(self._send_live_command(command, wait_ack=True) for command in commands)

    def _send_live_styles(self, widget: dict, previous_style: dict | None = None) -> bool:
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
        return bool(commands) and all(self._send_live_command(command, wait_ack=True) for command in commands)

    def _send_live_text(self, widget: dict) -> bool:
        text = str(widget.get("text", "")).replace("\n", " ")
        return self._send_live_command(f"TEXT {widget.get('id')} {text}", wait_ack=True)

    def _send_live_slider(self, widget: dict) -> bool:
        minimum = int(widget.get("min_value", 0))
        maximum = int(widget.get("max_value", 100))
        value = int(widget.get("value", minimum))
        return self._send_live_command(f"SLIDER {widget.get('id')} {minimum} {maximum} {value}", wait_ack=True)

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
        """Discard the captured simulator frame and return to the Tk design preview."""
        changed = self._preview_session.state != "tk" or self._preview_session.snapshot is not None
        self._preview_session.reset("模拟器未运行")
        self._simulator_structure_key = None
        self._live_photo = None
        self._live_photo_key = None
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

    def run_simulator(self) -> None:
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
            reference = self._capture_canvas_preview()
            spec = self.read_spec()
            self._simulator_structure_key = lvgl_structure_key(self._project_page(spec))
            self._simulator_ipc_port = self._open_live_preview_port()
            frame_map_name = self._open_frame_mapping(int(spec["screen"]["width"]), int(spec["screen"]["height"]))
            log_path = self._simulator_project.root / "runtime.log"
            log_file = log_path.open("w", encoding="utf-8")
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            self._simulator_process = subprocess.Popen(
                [str(executable), "--ipc-port", str(self._simulator_ipc_port), "--frame-map", frame_map_name],
                cwd=self._simulator_project.root, stdout=log_file, stderr=subprocess.STDOUT,
                text=True, creationflags=flags,
            )
            revision = self._preview_session.begin_waiting(reference)
            self._redraw_canvas()
            self.status.configure(text="LVGL 模拟器运行中")
            self._set_readonly_text(self.simulator_view, f"运行中: {executable}\n日志: {log_path}")
            self.after(500, lambda process=self._simulator_process: self._poll_simulator(process))
            self.after(700, lambda rev=revision: self._capture_visual_regression(rev))
        except (OSError, RuntimeError, ValueError, tk.TclError) as exc:
            self._simulator_ipc_port = None
            self._close_frame_mapping()
            self._clear_live_preview(redraw=True)
            self.status.configure(text=f"启动模拟器失败: {exc}")

    def _poll_simulator(self, process: subprocess.Popen[str] | None = None) -> None:
        process = process or self._simulator_process
        if not process or process is not self._simulator_process:
            return
        code = process.poll()
        if code is None:
            self.after(500, lambda current=process: self._poll_simulator(current))
            return
        self._simulator_process = None
        self.status.configure(text=f"LVGL 模拟器已退出（{code}）")
        self._simulator_ipc_port = None
        self._close_frame_mapping()
        self._clear_live_preview(redraw=True)
        self.log(f"LVGL 模拟器退出: {code}", logging.WARNING if code else logging.INFO)

    def stop_simulator(self) -> None:
        process = self._simulator_process
        if not process or process.poll() is not None:
            self._clear_live_preview(redraw=True)
            self.status.configure(text="没有正在运行的模拟器")
            return
        process.terminate()
        self._simulator_ipc_port = None
        self._close_frame_mapping()
        self._clear_live_preview(redraw=True)
        self.status.configure(text="已请求停止 LVGL 模拟器")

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
