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
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from ui_productivity import generate, qt_code, lvgl_code, set_property, validate_spec

try:
    from PIL import Image, ImageSequence, ImageTk
except ImportError:  # Optional preview enhancement; generated code stays dependency-free.
    Image = None
    ImageSequence = None
    ImageTk = None


EXAMPLE = Path(__file__).parent / "examples" / "dashboard.json"
IMAGE_DIR = Path(__file__).parent / "images"
LOG_PATH = Path(__file__).parent / "ui_productivity_gui.log"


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
        self._build()
        self.log("应用启动")
        self._load_text(EXAMPLE.read_text(encoding="utf-8"))

    def destroy(self) -> None:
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

    def _build(self) -> None:
        self.bind_all("<Control-z>", self._undo_edit)
        self.bind_all("<Control-y>", self._redo_edit)
        self.bind_all("<Control-d>", self._duplicate_selected)
        self.bind_all("<Delete>", self._delete_selected)
        toolbar = ttk.Frame(self, padding=8)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="打开 DSL", command=self.open_spec).pack(side="left")
        ttk.Button(toolbar, text="添加图片", command=self.add_image).pack(side="left", padx=6)
        ttk.Button(toolbar, text="重命名图片", command=self.rename_image).pack(side="left")
        ttk.Button(toolbar, text="加载示例", command=lambda: self._load_text(EXAMPLE.read_text(encoding="utf-8"))).pack(side="left", padx=6)
        ttk.Button(toolbar, text="校验", command=self.validate).pack(side="left")
        ttk.Button(toolbar, text="生成文件", command=self.generate_files).pack(side="left", padx=6)
        ttk.Button(toolbar, text="保存 DSL", command=self.save_spec).pack(side="left")
        ttk.Label(toolbar, text="Framework:").pack(side="left", padx=(18, 4))
        self.framework_var = tk.StringVar(value="qt")
        self.framework_combo = ttk.Combobox(toolbar, textvariable=self.framework_var, values=("qt", "lvgl"), state="readonly", width=8)
        self.framework_combo.pack(side="left")
        self.framework_combo.bind("<<ComboboxSelected>>", self._framework_changed)
        ttk.Label(toolbar, text="屏幕:").pack(side="left", padx=(18, 4))
        self.screen_width = ttk.Entry(toolbar, width=6)
        self.screen_width.pack(side="left")
        ttk.Label(toolbar, text="×").pack(side="left", padx=2)
        self.screen_height = ttk.Entry(toolbar, width=6)
        self.screen_height.pack(side="left")
        ttk.Button(toolbar, text="渲染", command=self.render_preview).pack(side="left", padx=6)
        ttk.Label(toolbar, text="微调 WIDGET.PROPERTY=VALUE:").pack(side="left", padx=(18, 4))
        self.change = ttk.Entry(toolbar, width=28)
        self.change.pack(side="left")
        ttk.Button(toolbar, text="预览微调", command=self.preview_tune).pack(side="left", padx=6)
        ttk.Button(toolbar, text="应用微调", command=self.apply_tune).pack(side="left")

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        left = ttk.Labelframe(panes, text="DSL JSON", padding=6)
        right = ttk.Labelframe(panes, text="原生代码预览", padding=6)
        panes.add(left, weight=1); panes.add(right, weight=2)
        hint = ttk.Labelframe(left, text="功能提示", padding=(6, 4))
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
        tree_frame = ttk.Labelframe(left, text="控件列表", padding=(4, 3))
        tree_frame.pack(fill="x", pady=(0, 6))
        self.widget_list = tk.Listbox(tree_frame, height=6, exportselection=False)
        self.widget_list.pack(fill="x")
        self.widget_list.bind("<<ListboxSelect>>", self._widget_list_selected)
        property_frame = ttk.Labelframe(left, text="选中控件属性", padding=(4, 3))
        property_frame.pack(fill="x", pady=(0, 6))
        self.property_vars = {key: tk.StringVar() for key in ("id", "type", "x", "y", "width", "height", "text", "asset", "component")}
        for row, key in enumerate(("id", "type", "x", "y", "width", "height", "text", "asset", "component")):
            ttk.Label(property_frame, text=key, width=9).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(property_frame, textvariable=self.property_vars[key], width=22)
            entry.grid(row=row, column=1, sticky="ew", padx=(3, 0))
            if key in {"id", "type"}:
                entry.configure(state="readonly")
        property_frame.columnconfigure(1, weight=1)
        ttk.Button(property_frame, text="应用属性", command=self._apply_properties).grid(row=9, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.editor = tk.Text(left, undo=True, wrap="none", font=("Consolas", 10))
        self.editor.pack(fill="both", expand=True)
        right_split = ttk.PanedWindow(right, orient="vertical")
        right_split.pack(fill="both", expand=True)
        canvas_frame = ttk.Labelframe(right_split, text="屏幕渲染", padding=6)
        code_frame = ttk.Labelframe(right_split, text="原生代码", padding=6)
        right_split.add(canvas_frame, weight=2)
        right_split.add(code_frame, weight=3)
        self.canvas = tk.Canvas(canvas_frame, background="#20252b", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _event: self._redraw_canvas())
        self.canvas.bind("<Button-1>", self._canvas_press)
        self.canvas.bind("<B1-Motion>", self._canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<Double-1>", self._canvas_double_click)
        self.preview = tk.Text(code_frame, wrap="none", font=("Consolas", 10), state="disabled")
        self.preview.pack(fill="both", expand=True)
        self.editor.tag_configure("json_selection", background="#ffe8a3", foreground="#20252b")
        log_frame = ttk.Labelframe(self, text="运行日志", padding=(6, 3))
        log_frame.pack(fill="x", padx=8, pady=(0, 4))
        self.log_view = tk.Text(log_frame, height=5, wrap="none", font=("Consolas", 9), state="disabled")
        self.log_view.pack(fill="x")
        self.status = ttk.Label(self, text="就绪", anchor="w", padding=(8, 4))
        self.status.pack(fill="x")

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
            self.framework_var.set(data.get("framework", "qt"))
            screen = data.get("screen", {"width": 320, "height": 240})
            self.screen_width.delete(0, "end")
            self.screen_width.insert(0, str(screen.get("width", 320)))
            self.screen_height.delete(0, "end")
            self.screen_height.insert(0, str(screen.get("height", 240)))
        except (ValueError, json.JSONDecodeError):
            pass
        self.log("已加载 DSL 内容")
        self.render_preview()

    def _refresh_widget_list(self, spec: dict | None = None) -> None:
        if not hasattr(self, "widget_list"):
            return
        try:
            spec = spec or self.read_spec()
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        self.widget_list.delete(0, "end")
        ids = []
        for widget in spec.get("widgets", []):
            widget_id = str(widget.get("id", ""))
            ids.append(widget_id)
            self.widget_list.insert("end", f"{widget_id}  [{widget.get('type', '')}]")
        if self.selected_widget in ids:
            index = ids.index(self.selected_widget)
            self.widget_list.selection_set(index)
            self.widget_list.see(index)
            self._update_property_panel(spec.get("widgets", [])[index])

    def _update_property_panel(self, widget: dict | None = None) -> None:
        if not hasattr(self, "property_vars"):
            return
        for key, variable in self.property_vars.items():
            variable.set("" if widget is None else str(widget.get(key, "")))

    def _widget_list_selected(self, _event: tk.Event) -> None:
        selection = self.widget_list.curselection()
        if not selection:
            return
        try:
            spec = self.read_spec()
            widget = spec["widgets"][selection[0]]
            self.selected_widget = widget.get("id")
            if widget.get("type") == "image":
                self.selected_image_widget = self.selected_widget
            self._update_property_panel(widget)
            self._select_widget_in_editor(self.selected_widget)
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError, IndexError):
            pass

    def _snapshot(self) -> tuple[str, str, str, str]:
        return (self.editor.get("1.0", "end"), self.framework_var.get(), self.screen_width.get(), self.screen_height.get())

    def _restore_snapshot(self, snapshot: tuple[str, str, str, str]) -> None:
        self._history_suspended = True
        try:
            content, framework, width, height = snapshot
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", content)
            self.framework_var.set(framework)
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
        if not self.selected_widget:
            self.status.configure(text="请先选择一个控件")
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in spec["widgets"] if item.get("id") == self.selected_widget)
            self._push_history()
            for key in ("x", "y", "width", "height"):
                widget[key] = int(self.property_vars[key].get())
            for key in ("text", "asset", "component"):
                value = self.property_vars[key].get()
                if value:
                    widget[key] = value
                elif key in widget:
                    widget.pop(key)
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
        data["screen"] = {"width": int(self.screen_width.get()), "height": int(self.screen_height.get())}
        validate_spec(data)
        return data

    def _framework_changed(self, _event: tk.Event) -> None:
        try:
            spec = self.read_spec()
            self._write_spec_to_editor(spec)
            self._redraw_canvas(spec)
            self.log(f"切换目标框架: {spec['framework']}")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.status.configure(text=f"框架切换失败: {exc}")
            self.log(f"框架切换失败: {exc}", logging.ERROR)

    def _redraw_canvas(self, spec: dict | None = None) -> None:
        if not hasattr(self, "canvas") or self._redrawing:
            return
        self._redrawing = True
        try:
            spec = spec or self.read_spec()
            self._refresh_widget_list(spec)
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
        if widget_id is None:
            self.selected_widget = None
            self.selected_image_widget = None
            self._drag_state = None
            self._update_property_panel()
            self._redraw_canvas()
            return
        try:
            spec = self.read_spec()
            widget = next(item for item in spec["widgets"] if item.get("id") == widget_id)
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
            self._drag_state = {"id": widget_id, "mode": mode, "start_x": event.x, "start_y": event.y, "original": dict(widget), "spec": spec}
            self.status.configure(text=f"已选中 {widget_id}，拖动可移动，右下角可调整尺寸")
            self.log(f"选中控件: {widget_id} ({mode})")
            self._redraw_canvas(spec)
        except (ValueError, TypeError, json.JSONDecodeError):
            self._drag_state = None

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
            widget = next(item for item in spec["widgets"] if item.get("id") == state["id"])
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
        widget_id = self._canvas_widget_at_pointer()
        if widget_id:
            self.selected_widget = widget_id
            try:
                selected_spec = self.read_spec()
                selected_widget = next(item for item in selected_spec["widgets"] if item.get("id") == widget_id)
                self.selected_image_widget = widget_id if selected_widget.get("type") == "image" else None
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass
            self._select_widget_in_editor(widget_id)
            try:
                spec = self.read_spec()
                self._update_property_panel(next(item for item in spec["widgets"] if item.get("id") == widget_id))
            except (ValueError, TypeError, json.JSONDecodeError, StopIteration):
                pass
            self.status.configure(text=f"已定位 DSL 中的 {widget_id}")
            self.log(f"双击定位 DSL: {widget_id}")
            self._redraw_canvas()
        return "break"

    def _delete_selected(self, event: tk.Event | None = None) -> str | None:
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry", "Listbox", "Combobox"}:
            return None
        if not self.selected_widget:
            return None
        try:
            spec = self.read_spec()
            self._push_history()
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
        if event is not None and event.widget.winfo_class() in {"Text", "Entry", "TEntry", "Listbox", "Combobox"}:
            return None
        if not self.selected_widget:
            return None
        try:
            spec = self.read_spec()
            source = next(item for item in spec["widgets"] if item.get("id") == self.selected_widget)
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
            spec["widgets"].append(duplicate)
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
            header, source = qt_code(spec) if spec["framework"] == "qt" else lvgl_code(spec)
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
        path = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")])
        if not path:
            return
        try:
            spec = self.read_spec()
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            original_name = Path(path).name
            asset_name = english_asset_name(original_name)
            shutil.copy2(path, IMAGE_DIR / asset_name)
            add_image_widget(spec, asset_name)
            self._write_spec_to_editor(spec)
            self.render_preview(spec)
            rename_note = f"（原名 {original_name}）" if original_name != asset_name else ""
            self.status.configure(text=f"图片已加入 images/{asset_name}{rename_note}，并添加到 JSON")
            self.log(f"已添加图片: {original_name} -> images/{asset_name}")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("添加图片失败", str(exc))
            self.log(f"添加图片失败: {exc}", logging.ERROR)

    def rename_image(self) -> None:
        try:
            spec = self.read_spec()
            image_id = self.selected_image_widget
            widget = next((item for item in spec["widgets"] if item.get("id") == image_id and item.get("type") == "image"), None)
            if widget is None and self.selected_widget:
                widget = next((item for item in spec["widgets"] if item.get("id") == self.selected_widget and item.get("type") == "image"), None)
            if widget is None:
                self.status.configure(text="请先在屏幕渲染中选中一个图片控件")
                self.log("重命名图片失败: 没有可用的图片选择", logging.WARNING)
                return
            self.selected_image_widget = widget.get("id")
            old_asset = Path(str(widget.get("asset", ""))).name
            requested = simpledialog.askstring("重命名图片", "输入新的图片名称：", initialvalue=old_asset, parent=self)
            if requested is None:
                return
            new_asset = rename_image_asset(spec, old_asset, requested, IMAGE_DIR)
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
