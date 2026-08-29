#!/usr/bin/env python3
"""Small Tkinter desktop front end for ui_productivity.py (stdlib only)."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import unicodedata
import shutil
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from ui_productivity import generate, is_project_spec, normalize_project, qt_code, lvgl_code, set_property, validate_spec

try:
    from PIL import Image, ImageSequence, ImageTk
except ImportError:  # Optional preview enhancement; generated code stays dependency-free.
    Image = None
    ImageSequence = None
    ImageTk = None


EXAMPLE = Path(__file__).parent / "examples" / "dashboard.json"
IMAGE_DIR = Path(__file__).parent / "images"
LOG_PATH = Path(__file__).parent / "ui_productivity_gui.log"

LANGUAGE_PAIRS = {
    "打开 DSL": "Open DSL", "添加图片": "Add Image", "重命名图片": "Rename Image", "加载示例": "Load Example",
    "校验": "Validate", "生成文件": "Generate", "保存 DSL": "Save DSL", "屏幕": "Screen", "渲染": "Render", "自动预览": "Auto Preview",
    "微调 WIDGET.PROPERTY=VALUE:": "Tune WIDGET.PROPERTY=VALUE:", "预览微调": "Preview Tune", "应用微调": "Apply Tune",
    "模式:": "Mode:", "语言:": "Language:", "版本:": "Version:", "设计模式": "Design", "运行模式": "Run", "最小化": "Minimize", "最大化/还原": "Maximize/Restore",
    "隐藏左侧": "Hide Left", "显示左侧": "Show Left", "DSL JSON": "DSL JSON", "原生代码预览": "Native Code Preview",
    "页面": "Pages", "控件": "Widgets", "提示": "Help", "功能提示": "Help", "页面管理": "Page Management",
    "新建": "New", "复制": "Duplicate", "重命名": "Rename", "删除": "Delete", "设为初始": "Set Initial",
    "添加控件:": "Add widget:", "文本": "Label", "按钮": "Button", "滑块": "Slider", "容器": "Container",
    "控件列表": "Widget List", "选中控件属性": "Selected Widget Properties", "点击动作": "Click Action",
    "目标页面": "Target Page", "无": "None", "跳转页面": "Navigate", "返回上一页": "Back",
    "应用属性": "Apply Properties", "子窗口:": "Panels:", "UI 预览最大化": "Maximize UI Preview",
    "代码预览最大化": "Maximize Code Preview", "恢复双窗口": "Restore Split View", "屏幕渲染": "UI Preview",
    "原生代码": "Native Code", "运行日志": "Runtime Log", "就绪": "Ready", "(初始)": "(initial)",
    "文本标签": "Text label", "按钮": "Button", "滑块": "Slider", "图片（需 asset）": "Image (needs asset)",
    "普通容器": "Container", "自定义代码防区": "Custom code zone", "已声明组件（需 component）": "Declared component (needs component)",
}


def localized_text(value: str, language: str) -> str:
    mapping = LANGUAGE_PAIRS if language == "English" else {english: chinese for chinese, english in LANGUAGE_PAIRS.items()}
    result = value
    for source, target in sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True):
        result = result.replace(source, target)
    return result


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


class UiProductivityApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.logger = configure_runtime_log()
        self.title("UI 生产力工具")
        self.geometry("1100x700")
        self.minsize(820, 520)
        self.selected_widget = None
        self.selected_image_widget = None
        self._drag_state = None
        self._canvas_transform = (1.0, 0.0, 0.0)
        self._redrawing = False
        self._image_refs = {}
        self._gif_cache = {}
        self._gif_items = {}
        self._gif_jobs = {}
        self._history = []
        self._redo_history = []
        self._history_suspended = False
        self.current_page = None
        self.run_mode = False
        self._runtime_history = []
        self._last_runtime_click = 0.0
        self._preview_job = None
        self._dirty = False
        self._design_widgets = []
        self._build()
        self.log("应用启动")
        self._load_text(EXAMPLE.read_text(encoding="utf-8"))

    def destroy(self) -> None:
        # Let ttk finish its pending theme notifications before the Tcl
        # interpreter disappears.  This keeps repeated GUI test sessions from
        # emitting "application has been destroyed" callbacks on teardown.
        try:
            self.update_idletasks()
        except tk.TclError:
            pass
        if self._preview_job is not None:
            try:
                self.after_cancel(self._preview_job)
            except tk.TclError:
                pass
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

    def _update_mode_controls(self) -> None:
        state = "disabled" if self.run_mode else "normal"
        for widget, original_state in self._design_widgets:
            try:
                widget.configure(state=state if self.run_mode else original_state)
            except tk.TclError:
                pass

    def _build(self) -> None:
        self.bind_all("<Control-z>", self._undo_edit)
        self.bind_all("<Control-y>", self._redo_edit)
        self.bind_all("<Control-d>", self._duplicate_selected)
        self.bind_all("<Delete>", self._delete_selected)
        toolbar = ttk.Frame(self, padding=8)
        toolbar.pack(fill="x")
        mainbar = ttk.Frame(toolbar)
        mainbar.pack(fill="x", pady=(0, 3))
        self._register_design(ttk.Button(mainbar, text="打开 DSL", command=self.open_spec)).pack(side="left")
        self._register_design(ttk.Button(mainbar, text="加载示例", command=lambda: self._load_text(EXAMPLE.read_text(encoding="utf-8")))).pack(side="left", padx=4)
        self._register_design(ttk.Button(mainbar, text="添加图片", command=self.add_image)).pack(side="left")
        self._register_design(ttk.Button(mainbar, text="重命名图片", command=self.rename_image)).pack(side="left", padx=4)
        self._register_design(ttk.Button(mainbar, text="保存 DSL", command=self.save_spec)).pack(side="left")
        self._register_design(ttk.Button(mainbar, text="校验", command=self.validate)).pack(side="left", padx=4)
        self._register_design(ttk.Button(mainbar, text="生成文件", command=self.generate_files)).pack(side="left")
        self.left_toggle_button = ttk.Button(mainbar, text="隐藏左侧", command=self._toggle_left_panel)
        self.left_toggle_button.pack(side="right")
        ttk.Button(mainbar, text="最大化/还原", command=self._toggle_maximize).pack(side="right", padx=4)
        ttk.Button(mainbar, text="最小化", command=self.iconify).pack(side="right")

        settingsbar = ttk.Frame(toolbar)
        settingsbar.pack(fill="x", pady=(0, 3))
        ttk.Label(settingsbar, text="Framework:").pack(side="left")
        self.framework_var = tk.StringVar(value="qt")
        self.framework_combo = self._register_design(ttk.Combobox(settingsbar, textvariable=self.framework_var, values=("qt", "lvgl"), state="readonly", width=8))
        self.framework_combo.pack(side="left")
        self.framework_combo.bind("<<ComboboxSelected>>", self._framework_changed)
        ttk.Label(settingsbar, text="版本:").pack(side="left", padx=(10, 3))
        self.target_version_var = tk.StringVar(value="Qt 6")
        self.version_combo = self._register_design(ttk.Combobox(settingsbar, textvariable=self.target_version_var, values=("Qt 5", "Qt 6"), state="readonly", width=8))
        self.version_combo.pack(side="left")
        self.version_combo.bind("<<ComboboxSelected>>", self._version_changed)
        ttk.Label(settingsbar, text="语言:").pack(side="left", padx=(14, 3))
        self.language_var = tk.StringVar(value="中文")
        self.language_combo = ttk.Combobox(settingsbar, textvariable=self.language_var, values=("中文", "English"), state="readonly", width=9)
        self.language_combo.pack(side="left")
        self.language_combo.bind("<<ComboboxSelected>>", lambda _event: self._set_language())
        ttk.Label(settingsbar, text="屏幕:").pack(side="left", padx=(14, 4))
        self.screen_width = self._register_design(ttk.Entry(settingsbar, width=6))
        self.screen_width.pack(side="left")
        ttk.Label(settingsbar, text="×").pack(side="left", padx=2)
        self.screen_height = self._register_design(ttk.Entry(settingsbar, width=6))
        self.screen_height.pack(side="left")
        self._register_design(ttk.Button(settingsbar, text="渲染", command=self.render_preview)).pack(side="left", padx=6)
        self.auto_preview_var = tk.BooleanVar(value=True)
        self._register_design(ttk.Checkbutton(settingsbar, text="自动预览", variable=self.auto_preview_var)).pack(side="left")
        ttk.Label(settingsbar, text="模式:").pack(side="left", padx=(14, 3))
        self.mode_var = tk.StringVar(value="设计模式")
        self.mode_combo = ttk.Combobox(settingsbar, textvariable=self.mode_var, values=("设计模式", "运行模式"), state="readonly", width=9)
        self.mode_combo.pack(side="left")
        self.mode_var.trace_add("write", lambda *_: self._mode_changed())

        tunebar = ttk.Frame(toolbar)
        tunebar.pack(fill="x")
        ttk.Label(tunebar, text="微调 WIDGET.PROPERTY=VALUE:").pack(side="left")
        self.change = ttk.Entry(tunebar, width=32)
        self.change.pack(side="left", fill="x", expand=True)
        self._register_design(ttk.Button(tunebar, text="预览微调", command=self.preview_tune)).pack(side="left", padx=6)
        self._register_design(ttk.Button(tunebar, text="应用微调", command=self.apply_tune)).pack(side="left")
        self._register_design(self.change)

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        left = ttk.Labelframe(panes, text="DSL JSON", padding=6)
        right = ttk.Labelframe(panes, text="原生代码预览", padding=6)
        self.panes = panes
        self.left_panel = left
        self.right_panel = right
        self._left_panel_hidden = False
        panes.add(left, weight=1); panes.add(right, weight=2)
        left_notebook = ttk.Notebook(left)
        left_notebook.pack(fill="both", expand=True)
        self.left_notebook = left_notebook
        help_tab = ttk.Frame(left_notebook, padding=6)
        page_tab = ttk.Frame(left_notebook, padding=6)
        widget_tab = ttk.Frame(left_notebook, padding=6)
        dsl_tab = ttk.Frame(left_notebook, padding=6)
        left_notebook.add(page_tab, text="页面")
        left_notebook.add(widget_tab, text="控件")
        left_notebook.add(dsl_tab, text="DSL JSON")
        left_notebook.add(help_tab, text="提示")
        self.dsl_tab = dsl_tab
        self.widget_tab = widget_tab
        hint = ttk.Labelframe(help_tab, text="功能提示", padding=(6, 4))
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
            "拖动右侧控件可调整 x/y；拖右下角可调整 width/height。"
        )
        ttk.Label(hint, text=hint_text, justify="left", anchor="w").pack(fill="x")
        page_frame = ttk.Labelframe(page_tab, text="页面管理", padding=(4, 3))
        page_frame.pack(fill="both", expand=True)
        self.page_list = self._register_design(tk.Listbox(page_frame, height=4, exportselection=False))
        self.page_list.pack(fill="x")
        self.page_list.bind("<<ListboxSelect>>", self._page_list_selected)
        page_buttons = ttk.Frame(page_frame)
        page_buttons.pack(fill="x", pady=(3, 0))
        self._register_design(ttk.Button(page_buttons, text="新建", command=self._new_page)).pack(side="left", expand=True, fill="x")
        self._register_design(ttk.Button(page_buttons, text="复制", command=self._duplicate_page)).pack(side="left", expand=True, fill="x", padx=2)
        self._register_design(ttk.Button(page_buttons, text="重命名", command=self._rename_page)).pack(side="left", expand=True, fill="x")
        self._register_design(ttk.Button(page_buttons, text="删除", command=self._delete_page)).pack(side="left", expand=True, fill="x")
        self._register_design(ttk.Button(page_buttons, text="设为初始", command=self._set_initial_page)).pack(side="left", expand=True, fill="x", padx=(2, 0))
        widget_buttons = ttk.Frame(page_frame)
        widget_buttons.pack(fill="x", pady=(3, 0))
        ttk.Label(widget_buttons, text="添加控件:").pack(side="left")
        for label, widget_type in (("文本", "label"), ("按钮", "button"), ("滑块", "slider"), ("容器", "container")):
            self._register_design(ttk.Button(widget_buttons, text=label, command=lambda kind=widget_type: self._add_standard_widget(kind))).pack(side="left", expand=True, fill="x", padx=(2, 0))
        self._register_design(ttk.Button(widget_buttons, text="图片", command=self.add_image)).pack(side="left", expand=True, fill="x", padx=(2, 0))
        tree_frame = ttk.Labelframe(widget_tab, text="控件列表", padding=(4, 3))
        tree_frame.pack(fill="x", pady=(0, 6))
        self.widget_list = self._register_design(tk.Listbox(tree_frame, height=6, exportselection=False))
        self.widget_list.pack(fill="x")
        self.widget_list.bind("<<ListboxSelect>>", self._widget_list_selected)
        property_frame = ttk.Labelframe(widget_tab, text="选中控件属性", padding=(4, 3))
        property_frame.pack(fill="x", pady=(0, 6))
        self.property_vars = {key: tk.StringVar() for key in ("id", "type", "x", "y", "width", "height", "text", "asset", "component")}
        for row, key in enumerate(("id", "type", "x", "y", "width", "height", "text", "asset", "component")):
            ttk.Label(property_frame, text=key, width=9).grid(row=row, column=0, sticky="w")
            entry = self._register_design(ttk.Entry(property_frame, textvariable=self.property_vars[key], width=22))
            entry.grid(row=row, column=1, sticky="ew", padx=(3, 0))
            if key in {"id", "type"}:
                entry.configure(state="readonly")
        property_frame.columnconfigure(1, weight=1)
        self.event_action_var = tk.StringVar(value="无")
        self.event_page_var = tk.StringVar()
        ttk.Label(property_frame, text="点击动作", width=9).grid(row=9, column=0, sticky="w")
        self.event_action_combo = self._register_design(ttk.Combobox(property_frame, textvariable=self.event_action_var, values=("无", "跳转页面", "返回上一页"), state="readonly", width=20))
        self.event_action_combo.grid(row=9, column=1, sticky="ew", padx=(3, 0))
        ttk.Label(property_frame, text="目标页面", width=9).grid(row=10, column=0, sticky="w")
        self.event_page_combo = self._register_design(ttk.Combobox(property_frame, textvariable=self.event_page_var, state="readonly", width=20))
        self.event_page_combo.grid(row=10, column=1, sticky="ew", padx=(3, 0))
        self._register_design(ttk.Button(property_frame, text="应用属性", command=self._apply_properties)).grid(row=11, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.editor = tk.Text(dsl_tab, undo=True, wrap="none", font=("Consolas", 10))
        self.editor.pack(fill="both", expand=True)
        self.editor.bind("<KeyRelease>", self._schedule_auto_preview)
        self.screen_width.bind("<KeyRelease>", self._schedule_auto_preview)
        self.screen_height.bind("<KeyRelease>", self._schedule_auto_preview)
        self._subwindow_mode = "split"
        subwindow_toolbar = ttk.Frame(right)
        subwindow_toolbar.pack(fill="x", pady=(0, 4))
        ttk.Label(subwindow_toolbar, text="子窗口:").pack(side="left")
        ttk.Button(subwindow_toolbar, text="UI 预览最大化", command=lambda: self._set_subwindow_mode("canvas")).pack(side="left", padx=(4, 0))
        ttk.Button(subwindow_toolbar, text="代码预览最大化", command=lambda: self._set_subwindow_mode("code")).pack(side="left", padx=(4, 0))
        ttk.Button(subwindow_toolbar, text="恢复双窗口", command=lambda: self._set_subwindow_mode("split")).pack(side="left", padx=(4, 0))
        right_split = ttk.PanedWindow(right, orient="vertical")
        self.right_split = right_split
        self.canvas_frame = ttk.Labelframe(right_split, text="屏幕渲染", padding=6)
        self.code_frame = ttk.Labelframe(right_split, text="原生代码", padding=6)
        right_split.pack(fill="both", expand=True)
        right_split.add(self.canvas_frame, weight=3)
        right_split.add(self.code_frame, weight=2)
        self.canvas = tk.Canvas(self.canvas_frame, background="#20252b", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self._redraw_canvas())
        self.canvas.bind("<Button-1>", self._canvas_press)
        self.canvas.bind("<B1-Motion>", self._canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<Double-1>", self._canvas_double_click)
        self.preview = tk.Text(self.code_frame, wrap="none", font=("Consolas", 10), state="disabled")
        self.preview.pack(fill="both", expand=True)
        self.editor.tag_configure("json_selection", background="#ffe8a3", foreground="#20252b")
        log_frame = ttk.Labelframe(self, text="运行日志", padding=(6, 3))
        log_frame.pack(fill="x", padx=8, pady=(0, 4))
        self.log_view = tk.Text(log_frame, height=5, wrap="none", font=("Consolas", 9), state="disabled")
        self.log_view.pack(fill="x")
        self.status = ttk.Label(self, text="就绪", anchor="w", padding=(8, 4))
        self.status.pack(fill="x")

    def _set_subwindow_mode(self, mode: str) -> None:
        """Show one internal preview pane or restore the split layout."""
        if mode not in {"canvas", "code", "split"}:
            return
        for pane in (self.canvas_frame, self.code_frame):
            if str(pane) in self.right_split.panes():
                self.right_split.forget(pane)
        if mode in {"canvas", "split"}:
            self.right_split.add(self.canvas_frame, weight=3 if mode == "split" else 1)
        if mode in {"code", "split"}:
            self.right_split.add(self.code_frame, weight=2 if mode == "split" else 1)
        self._subwindow_mode = mode
        labels = {"canvas": "已最大化 UI 预览", "code": "已最大化代码预览", "split": "已恢复 UI/代码双窗口"}
        self.status.configure(text=labels[mode])
        self.update_idletasks()

    def _set_language(self) -> None:
        language = self.language_var.get()
        for widget in self._walk_widgets(self):
            try:
                if widget in {self.language_combo, self.mode_combo, self.event_action_combo, self.event_page_combo, self.version_combo}:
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
        self._refresh_page_list()

    def _walk_widgets(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk_widgets(child)

    def _toggle_left_panel(self) -> None:
        if self._left_panel_hidden:
            self.panes.insert(0, self.left_panel, weight=1)
            self.left_toggle_button.configure(text="隐藏左侧")
            self._left_panel_hidden = False
            self.status.configure(text="已显示左侧编辑区")
        else:
            self.panes.forget(self.left_panel)
            self.left_toggle_button.configure(text="显示左侧")
            self._left_panel_hidden = True
            self.status.configure(text="已隐藏左侧编辑区；点击“显示左侧”恢复")
        self.update_idletasks()

    def _set_dirty(self, dirty: bool = True) -> None:
        self._dirty = dirty
        self.title(("* " if dirty else "") + "UI 生产力工具")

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
        self._preview_job = self.after(500, self._auto_preview)

    def _auto_preview(self) -> None:
        self._preview_job = None
        try:
            self.render_preview()
        except tk.TclError:
            pass

    def log(self, message: str, level: int = logging.INFO) -> None:
        self.logger.log(level, message)
        if hasattr(self, "log_view"):
            self.log_view.configure(state="normal")
            self.log_view.insert("end", message + "\n")
            self.log_view.see("end")
            self.log_view.configure(state="disabled")

    def _load_text(self, content: str) -> None:
        self._history.clear()
        self._redo_history.clear()
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", content)
        try:
            data = json.loads(content)
            project = normalize_project(data)
            self.current_page = project["initial_page"]
            self.framework_var.set(data.get("framework", "qt"))
            self._set_version_options(data.get("framework", "qt"), data)
            screen = data.get("screen", {"width": 320, "height": 240})
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, str(screen.get("width", 320)))
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, str(screen.get("height", 240)))
        except (ValueError, json.JSONDecodeError):
            pass
        self.log("已加载 DSL 内容")
        self.render_preview()
        self._set_dirty(False)

    def _project_page(self, project: dict) -> dict:
        if not is_project_spec(project):
            return project
        page = next(item for item in project["pages"] if item.get("name") == self.current_page)
        return {"page": f"page_{page['name']}", "framework": project["framework"], "qt_version": project.get("qt_version", "6"), "lvgl_version": project.get("lvgl_version", "8"), "screen": copy.deepcopy(project["screen"]), "components": copy.deepcopy(project.get("components", [])), "widgets": page.get("widgets", [])}

    def _active_widgets(self, spec: dict) -> list:
        return self._project_page(spec).get("widgets", [])

    def _refresh_page_list(self, spec: dict | None = None) -> None:
        if not hasattr(self, "page_list"):
            return
        try:
            spec = spec or self.read_spec()
            project = normalize_project(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        self.page_list.delete(0, "end")
        names = [str(page.get("name")) for page in project["pages"]]
        for name in names:
            suffix = "  (initial)" if name == project["initial_page"] and self.language_var.get() == "English" else ("  (初始)" if name == project["initial_page"] else "")
            self.page_list.insert("end", name + suffix)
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
            self.current_page = project["pages"][selection[0]]["name"]
            self.selected_widget = None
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
        self._update_mode_controls()
        self.status.configure(text="运行模式：点击控件执行导航" if self.run_mode else "设计模式：可拖动和调整控件")
        self._redraw_canvas()

    def _toggle_maximize(self) -> None:
        """Toggle the native application window between maximized and normal size."""
        try:
            self.state("normal" if self.state() == "zoomed" else "zoomed")
        except tk.TclError:
            fullscreen = self.attributes("-fullscreen") in (1, True, "1", "true")
            self.attributes("-fullscreen", not fullscreen)

    def _refresh_widget_list(self, spec: dict | None = None) -> None:
        if not hasattr(self, "widget_list"):
            return
        try:
            spec = spec or self.read_spec()
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        self.widget_list.delete(0, "end")
        ids = []
        widgets = self._active_widgets(spec)
        for widget in widgets:
            widget_id = str(widget.get("id", ""))
            ids.append(widget_id)
            self.widget_list.insert("end", f"{widget_id}  [{widget.get('type', '')}]")
        if self.selected_widget in ids:
            index = ids.index(self.selected_widget)
            self.widget_list.selection_set(index)
            self.widget_list.see(index)
            self._update_property_panel(widgets[index])

    def _update_property_panel(self, widget: dict | None = None) -> None:
        if not hasattr(self, "property_vars"):
            return
        for key, variable in self.property_vars.items():
            default = 0 if key in {"x", "y", "width", "height"} else ""
            variable.set("" if widget is None else str(widget.get(key, default)))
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

    def _widget_list_selected(self, _event: tk.Event) -> None:
        selection = self.widget_list.curselection()
        if not selection:
            return
        try:
            spec = self.read_spec()
            widget = self._active_widgets(spec)[selection[0]]
            self.selected_widget = widget.get("id")
            if widget.get("type") == "image":
                self.selected_image_widget = self.selected_widget
            else:
                self.selected_image_widget = None
            self._update_property_panel(widget)
            self.left_notebook.select(self.widget_tab)
            self._select_widget_in_editor(self.selected_widget)
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError, IndexError):
            pass

    def _snapshot(self) -> tuple[str, str, str, str, str]:
        return (self.editor.get("1.0", "end"), self.framework_var.get(), self.target_version_var.get(), self.screen_width.get(), self.screen_height.get())

    def _restore_snapshot(self, snapshot: tuple[str, str, str, str, str]) -> None:
        self._history_suspended = True
        try:
            content, framework, version, width, height = snapshot
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", content)
            self.framework_var.set(framework)
            self._set_version_options(framework, {"qt_version": "5" if version == "Qt 5" else "6", "lvgl_version": "8" if version == "LVGL 8" else "9"})
            self.target_version_var.set(version)
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, width)
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, height)
            self.render_preview()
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

    def _apply_properties(self) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        if not self.selected_widget:
            self.status.configure(text="请先选择一个控件")
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget)
            self._push_history()
            for key in ("x", "y", "width", "height"):
                widget[key] = int(self.property_vars[key].get())
            for key in ("text", "asset", "component"):
                value = self.property_vars[key].get()
                if value:
                    widget[key] = value
                elif key in widget:
                    widget.pop(key)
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
            self.render_preview(spec)
            self.status.configure(text=f"已应用 {self.selected_widget} 属性")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"属性应用失败: {exc}")
            self.log(f"属性应用失败: {exc}", logging.ERROR)

    def read_spec(self) -> dict:
        data = json.loads(self.editor.get("1.0", "end"))
        data["framework"] = self.framework_var.get()
        if self.framework_var.get() == "qt":
            data["qt_version"] = "5" if self.target_version_var.get() == "Qt 5" else "6"
        else:
            data["lvgl_version"] = "8" if self.target_version_var.get() == "LVGL 8" else "9"
        data["screen"] = {"width": int(self.screen_width.get()), "height": int(self.screen_height.get())}
        validate_spec(data)
        return data

    def _framework_changed(self, _event: tk.Event) -> None:
        try:
            raw = json.loads(self.editor.get("1.0", "end"))
            self._set_version_options(self.framework_var.get(), raw)
            spec = self.read_spec()
            self._write_spec_to_editor(spec)
            self._redraw_canvas(spec)
            self.log(f"切换目标框架: {spec['framework']}")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"框架切换失败: {exc}")
            self.log(f"框架切换失败: {exc}", logging.ERROR)

    def _set_version_options(self, framework: str, data: dict | None = None) -> None:
        data = data or {}
        if framework == "lvgl":
            values = ("LVGL 8", "LVGL 9")
            selected = f"LVGL {data.get('lvgl_version', '8')}"
        else:
            values = ("Qt 5", "Qt 6")
            selected = f"Qt {data.get('qt_version', '6')}"
        self.version_combo.configure(values=values)
        self.target_version_var.set(selected if selected in values else values[-1])

    def _version_changed(self, _event: tk.Event) -> None:
        try:
            spec = self.read_spec()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.log(f"切换目标版本: {self.target_version_var.get()}")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"版本切换失败: {exc}")
            self.log(f"版本切换失败: {exc}", logging.ERROR)

    def _redraw_canvas(self, spec: dict | None = None) -> None:
        if not hasattr(self, "canvas") or self._redrawing:
            return
        self._redrawing = True
        try:
            spec = spec or self.read_spec()
            self._refresh_widget_list(spec)
            spec = self._project_page(spec)
            width, height = float(spec["screen"]["width"]), float(spec["screen"]["height"])
            available_w = max(self.canvas.winfo_width() - 24, 1)
            available_h = max(self.canvas.winfo_height() - 24, 1)
            scale = min(available_w / width, available_h / height)
            screen_w, screen_h = width * scale, height * scale
            ox, oy = (self.canvas.winfo_width() - screen_w) / 2, (self.canvas.winfo_height() - screen_h) / 2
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
            self.canvas.create_text(ox + 6, oy - 10, anchor="sw", text=f"{int(width)} × {int(height)}", fill="#d9e1e8")
            colors = {"label": ("", "#20252b"), "button": ("#3478c9", "#ffffff"), "slider": ("#dbe4ed", "#3478c9"), "image": ("#d7dde4", "#303943"), "component": ("#eadcf8", "#5b3b78"), "custom_container": ("#e8e1cf", "#635734"), "container": ("#e4e8ec", "#303943")}
            for widget in spec.get("widgets", []):
                x, y = float(widget.get("x", 0)), float(widget.get("y", 0))
                w, h = float(widget.get("width", 0)), float(widget.get("height", 0))
                left, top, right, bottom = ox + x * scale, oy + y * scale, ox + (x + w) * scale, oy + (y + h) * scale
                fill, text_color = colors.get(widget.get("type"), colors["container"])
                tag = f"widget:{widget.get('id')}"
                if widget.get("type") == "label":
                    self.canvas.create_text(left, top + max(h * scale / 2, 8), anchor="w", text=str(widget.get("text", widget.get("id", ""))), fill=text_color, tags=(tag,))
                elif widget.get("type") == "image":
                    image_path = IMAGE_DIR / english_asset_name(str(widget.get("asset", "")))
                    try:
                        photo = None
                        if Image is not None and ImageTk is not None:
                            source_image = Image.open(image_path)
                            image = source_image
                            target_size = (max(1, int(w * scale)), max(1, int(h * scale)))
                            if str(image_path).lower().endswith(".gif") and ImageSequence is not None and getattr(image, "n_frames", 1) > 1:
                                cache_key = (str(image_path), image_path.stat().st_mtime_ns, target_size)
                                cached = self._gif_cache.get(cache_key)
                                if cached is None:
                                    frames, durations = [], []
                                    for frame in ImageSequence.Iterator(image):
                                        rendered = frame.convert("RGBA")
                                        rendered.thumbnail(target_size, Image.Resampling.LANCZOS)
                                        frames.append(ImageTk.PhotoImage(rendered))
                                        durations.append(max(20, int(frame.info.get("duration", 100))))
                                    self._gif_cache[cache_key] = (frames, durations)
                                else:
                                    frames, durations = cached
                                self._image_refs[widget.get("id")] = frames
                                item = self.canvas.create_image(left, top, anchor="nw", image=frames[0], tags=(tag,))
                                self._gif_items[widget.get("id")] = [item, frames, durations, 0]
                                self._gif_jobs[widget.get("id")] = self.after(durations[0], lambda wid=widget.get("id"): self._animate_gif(wid))
                            else:
                                image = image.convert("RGBA")
                                image.thumbnail(target_size, Image.Resampling.LANCZOS)
                                photo = ImageTk.PhotoImage(image)
                            source_image.close()
                            if image is not source_image:
                                image.close()
                        else:
                            photo = tk.PhotoImage(file=str(image_path))
                        if photo is None:
                            pass
                        else:
                            self._image_refs[widget.get("id")] = photo
                            self.canvas.create_image(left, top, anchor="nw", image=photo, tags=(tag,))
                    except (OSError, tk.TclError, ValueError):
                        self.canvas.create_rectangle(left, top, right, bottom, fill=fill, outline=text_color, tags=(tag,))
                        self.canvas.create_text((left + right) / 2, (top + bottom) / 2, text="图片无法读取", fill=text_color, tags=(tag,))
                else:
                    self.canvas.create_rectangle(left, top, right, bottom, fill=fill, outline=text_color, dash=(4, 2) if widget.get("type") in {"component", "custom_container"} else None, tags=(tag,))
                    label = widget.get("text", widget.get("asset", widget.get("component", widget.get("id", ""))))
                    self.canvas.create_text((left + right) / 2, (top + bottom) / 2, text=str(label), fill=text_color, tags=(tag,))
                if widget.get("id") == self.selected_widget:
                    self.canvas.create_rectangle(left - 2, top - 2, right + 2, bottom + 2, outline="#e85d75", width=2, tags=("selection", tag))
                    self.canvas.create_rectangle(right - 5, bottom - 5, right + 5, bottom + 5, fill="#e85d75", outline="#e85d75", tags=("selection", tag))
        except (ValueError, TypeError, json.JSONDecodeError):
            self.canvas.delete("all")
        finally:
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

    def _canvas_widget_at_pointer(self) -> str | None:
        current = self.canvas.find_withtag("current")
        if not current:
            return None
        for tag in self.canvas.gettags(current[0]):
            if tag.startswith("widget:"):
                return tag.split(":", 1)[1]
        return None

    def _canvas_press(self, event: tk.Event) -> None:
        widget_id = self._canvas_widget_at_pointer()
        if self.run_mode:
            self._run_canvas_action(widget_id)
            return
        if widget_id is None:
            self.selected_widget = None
            self.selected_image_widget = None
            self._drag_state = None
            self._update_property_panel()
            self._redraw_canvas()
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in self._active_widgets(spec) if item.get("id") == widget_id)
            scale, ox, oy = self._canvas_transform
            right = ox + (float(widget.get("x", 0)) + float(widget.get("width", 0))) * scale
            bottom = oy + (float(widget.get("y", 0)) + float(widget.get("height", 0))) * scale
            mode = "resize" if abs(event.x - right) <= 10 and abs(event.y - bottom) <= 10 else "move"
            self.selected_widget = widget_id
            if widget.get("type") == "image":
                self.selected_image_widget = widget_id
            else:
                self.selected_image_widget = None
            self._update_property_panel(widget)
            self.left_notebook.select(self.widget_tab)
            self._drag_state = {"id": widget_id, "mode": mode, "start_x": event.x, "start_y": event.y, "original": dict(widget), "spec": spec}
            self.status.configure(text=f"已选中 {widget_id}，拖动可移动，右下角可调整尺寸")
            self.log(f"选中控件: {widget_id} ({mode})")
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
                widget["width"] = max(4, int(round(float(original.get("width", 0)) + dx)))
                widget["height"] = max(4, int(round(float(original.get("height", 0)) + dy)))
            else:
                screen = spec["screen"]
                widget["x"] = max(0, min(int(screen["width"] - widget.get("width", 0)), int(round(float(original.get("x", 0)) + dx))))
                widget["y"] = max(0, min(int(screen["height"] - widget.get("height", 0)), int(round(float(original.get("y", 0)) + dy))))
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            pass

    def _canvas_release(self, _event: tk.Event) -> None:
        if self._drag_state:
            self.status.configure(text=f"已更新 {self._drag_state['id']} 的布局；点击“保存 DSL”写入磁盘")
            self.log(f"完成布局调整: {self._drag_state['id']} ({self._drag_state['mode']})")
            self.render_preview()
        self._drag_state = None

    def _canvas_double_click(self, _event: tk.Event) -> str:
        if self.run_mode:
            return "break"
        widget_id = self._canvas_widget_at_pointer()
        if widget_id:
            self.selected_widget = widget_id
            try:
                selected_spec = self.read_spec()
                selected_widget = next(item for item in self._active_widgets(selected_spec) if item.get("id") == widget_id)
                self.selected_image_widget = widget_id if selected_widget.get("type") == "image" else None
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass
            self._select_widget_in_editor(widget_id)
            try:
                spec = self.read_spec()
                self._update_property_panel(next(item for item in self._active_widgets(spec) if item.get("id") == widget_id))
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass
            self.status.configure(text=f"已定位 DSL 中的 {widget_id}")
            self.log(f"双击定位 DSL: {widget_id}")
            self._redraw_canvas()
        return "break"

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
            if is_project_spec(spec):
                page = next(item for item in spec["pages"] if item.get("name") == self.current_page)
                page["widgets"] = [item for item in page.get("widgets", []) if item.get("id") != self.selected_widget]
            else:
                spec["widgets"] = [item for item in spec["widgets"] if item.get("id") != self.selected_widget]
            deleted = self.selected_widget
            self.selected_widget = None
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
            source = next(item for item in self._active_widgets(spec) if item.get("id") == self.selected_widget)
            self._push_history()
            duplicate = copy.deepcopy(source)
            base_id = str(source.get("id", "widget")) + "_copy"
            new_id = base_id
            index = 2
            existing = {str(item.get("id")) for item in spec["widgets"]}
            while new_id in existing:
                new_id = f"{base_id}_{index}"
                index += 1
            duplicate["id"] = new_id
            duplicate["x"] = max(0, min(int(spec["screen"]["width"]) - int(duplicate.get("width", 0)), int(duplicate.get("x", 0)) + 8))
            duplicate["y"] = max(0, min(int(spec["screen"]["height"]) - int(duplicate.get("height", 0)), int(duplicate.get("y", 0)) + 8))
            self._active_widgets(spec).append(duplicate)
            self.selected_widget = new_id
            if duplicate.get("type") == "image":
                self.selected_image_widget = new_id
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"已复制控件为 {new_id}")
            return "break"
        except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
            return None

    def _select_widget_in_editor(self, widget_id: str) -> None:
        """Select the complete JSON object containing the widget id."""
        if hasattr(self, "left_notebook"):
            self.left_notebook.select(self.dsl_tab)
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
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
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
            page_spec = self._project_page(spec)
            header, source = qt_code(page_spec) if page_spec["framework"] == "qt" else lvgl_code(page_spec)
            content = header + "\n" + source
            self._redraw_canvas(spec)
            self.log("代码与屏幕预览已刷新")
        except (ValueError, json.JSONDecodeError) as exc:
            content = f"无法预览：{exc}"
            self.log(f"预览失败: {exc}", logging.ERROR)
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", content)
        self.preview.configure(state="disabled")

    def preview_tune(self) -> None:
        try:
            spec = copy.deepcopy(self.read_spec())
            set_property(spec, self.change.get().strip())
            self.render_preview(spec)
            self.status.configure(text="微调预览已更新；未写入文件")
            self.log(f"微调预览: {self.change.get().strip()}")
        except (ValueError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"微调失败: {exc}")
            self.log(f"微调失败: {exc}", logging.ERROR)

    def apply_tune(self) -> None:
        try:
            spec = self.read_spec()
            set_property(spec, self.change.get().strip())
            self._load_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
            self.status.configure(text="微调已应用到 DSL；尚未写入磁盘")
            self.log(f"已应用微调: {self.change.get().strip()}")
        except (ValueError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"微调失败: {exc}")
            self.log(f"应用微调失败: {exc}", logging.ERROR)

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
            add_image_widget(self._project_page(spec), asset_name)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            rename_note = f"（原名 {original_name}）" if original_name != asset_name else ""
            self.status.configure(text=f"图片已加入 images/{asset_name}{rename_note}，并添加到 JSON")
            self.log(f"已添加图片: {original_name} -> images/{asset_name}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("添加图片失败", str(exc))
            self.log(f"添加图片失败: {exc}", logging.ERROR)

    def _add_standard_widget(self, widget_type: str) -> None:
        if self.run_mode:
            self.status.configure(text="运行模式为只读，请切换到设计模式")
            return
        defaults = {
            "label": ("label", "新文本", 120, 28),
            "button": ("button", "按钮", 120, 36),
            "slider": ("slider", "", 160, 24),
            "container": ("container", "", 160, 60),
        }
        if widget_type not in defaults:
            return
        try:
            spec = self.read_spec()
            widgets = self._active_widgets(spec)
            self._push_history()
            prefix, text, width, height = defaults[widget_type]
            existing = {str(item.get("id")) for item in widgets}
            index = 1
            widget_id = prefix
            while widget_id in existing:
                index += 1
                widget_id = f"{prefix}_{index}"
            screen = spec["screen"]
            x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
            y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
            widget = {"id": widget_id, "type": widget_type, "x": x, "y": y, "width": width, "height": height}
            if text:
                widget["text"] = text
            widgets.append(widget)
            validate_spec(spec)
            self.selected_widget = widget_id
            self.selected_image_widget = None
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            self.status.configure(text=f"已添加{dict(label='文本', button='按钮', slider='滑块', container='容器')[widget_type]}: {widget_id}")
            self.log(f"已添加标准控件: {widget_id} ({widget_type})")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"添加控件失败: {exc}")
            self.log(f"添加控件失败: {exc}", logging.ERROR)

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

    def generate_files(self) -> None:
        try:
            spec = self.read_spec()
            folder = filedialog.askdirectory(title="选择输出目录")
            if folder:
                paths = generate(spec, Path(folder))
                self.status.configure(text="已生成: " + ", ".join(str(p) for p in paths))
                self.log("已生成文件: " + ", ".join(str(p) for p in paths))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            messagebox.showerror("生成失败", str(exc))
            self.log(f"生成失败: {exc}", logging.ERROR)


if __name__ == "__main__":
    UiProductivityApp().mainloop()
