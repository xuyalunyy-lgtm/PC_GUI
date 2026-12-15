#!/usr/bin/env python3
"""Tk-free document helpers, preview session, and project utilities."""
from __future__ import annotations

import copy
import faulthandler
import json
import logging
import logging.handlers
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from application.dsl_patch import apply_ops
from domain.project import normalize_project, validate_spec
from infrastructure.project_assets import AssetConflict, ProjectAssets, english_asset_name, iter_asset_refs, normalize_asset_name
from infrastructure.paths import (
    ROOT, EXAMPLE, CONTROL_GALLERY_EXAMPLE, IMAGE_DIR, LVGL_ASSET_DIR,
    LOG_PATH, SETTINGS_PATH,
)


def pick_directory(
    *,
    title: str = "选择生成目录",
    initialdir: Path | str | None = None,
) -> Path | None:
    """Show a native folder picker. Returns None if cancelled, busy, or unavailable."""
    from application.document_lifecycle import FILE_DIALOG_LOCK

    if not FILE_DIALOG_LOCK.acquire(blocking=False):
        return None
    try:
        try:
            import tkinter as tk
            from tkinter import filedialog
        except Exception:
            return None

        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        start = str(initialdir) if initialdir else str(Path.home())
        try:
            chosen = filedialog.askdirectory(
                parent=root,
                title=title,
                initialdir=start,
                mustexist=True,
            )
        finally:
            try:
                root.destroy()
            except Exception:
                pass
        return Path(chosen) if chosen else None
    finally:
        FILE_DIALOG_LOCK.release()


LANGUAGE_PAIRS = {
    "打开 DSL": "Open DSL", "打开": "Open", "空白工程": "New Project", "添加图片": "Add Image", "重命名图片": "Rename Image", "加载示例": "Load Example",
    "校验": "Validate", "生成文件": "Generate", "保存 DSL": "Save DSL", "另存为": "Save As", "屏幕": "Screen",
    "模式:": "Mode:", "语言:": "Language:", "设计模式": "Design", "运行模式": "Run",
    "页面": "Pages", "控件": "Widgets", "新建": "New", "复制": "Duplicate", "重命名": "Rename", "删除": "Delete",
    "设为初始": "Set Initial", "文本": "Label", "按钮": "Button", "滑块": "Slider", "容器": "Container",
    "无": "None", "跳转页面": "Navigate", "返回上一页": "Back", "应用属性": "Apply Properties",
    "网格": "Grid", "运行": "Run", "编辑": "Edit", "验证 LVGL / 运行模拟器": "Validate LVGL / Run Simulator",
    "修复 WebView2": "Repair WebView2", "即时预览就绪": "Instant Ready", "即时预览加载中": "Instant Loading",
    "即时预览内核不可用": "Instant Kernel Unavailable", "布局辅助": "Layout Assist",
}

PAGE_PARENT_LABEL = "（页面）"
WIDGET_TYPE_LABELS = {
    "label": "文本", "button": "按钮", "slider": "滑块", "image": "图片", "container": "容器",
    "custom_container": "自定义容器", "component": "组件",
    "switch": "开关", "checkbox": "复选框", "bar": "进度条", "arc": "圆弧",
    "dropdown": "下拉框", "roller": "滚轮", "textarea": "文本输入", "keyboard": "键盘",
    "list": "列表", "table": "表格", "tabview": "标签页", "tileview": "平铺页",
    "chart": "图表", "scale": "刻度", "meter": "仪表", "spinner": "加载", "led": "指示灯",
    "spinbox": "逐位数值框", "line": "折线", "spangroup": "富文本",
}
WIDGET_TYPE_GROUPS = (
    ("基础", ("label", "button", "image", "video", "container", "custom_container")),
    ("输入", ("slider", "switch", "checkbox", "dropdown", "roller", "textarea", "keyboard", "spinbox")),
    ("数据", ("bar", "arc", "list", "table", "tabview", "tileview", "chart", "scale", "meter", "spinner", "led")),
    ("高级", ("component", "line", "spangroup")),
)
PLACEHOLDER_IMAGE_NAME = "placeholder.png"
DEMO_GIF_NAME = "demo.gif"
_PLACEHOLDER_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


@dataclass
class PreviewSession:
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
        if fingerprint != self.fingerprint:
            self.fingerprint = fingerprint
            self.auto_retry_count = 0
        if self.auto_retry_count >= 1:
            return False
        self.auto_retry_count += 1
        return True


@dataclass
class ProjectDocument:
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

    def transact(self, operations: list[dict], *, change_set: dict | None = None) -> dict:
        """Apply a versioned copy-on-write transaction.

        The document root is replaced atomically, so callers may retain the
        previous root for background analysis or undo without cloning the
        complete project.  ``change_set`` is intentionally opaque to this
        model and is carried to the bridge/UI layers.
        """
        before = self.revision
        self.spec = apply_ops(self.spec, operations)
        self.json_error = None
        self.revision += 1
        return {
            "base_revision": before,
            "revision": self.revision,
            "operations": list(operations),
            "change_set": dict(change_set or {}),
        }


def empty_project() -> dict:
    return {
        "project": "project",
        "framework": "lvgl",
        "lvgl_version": "9",
        "image_format": "auto",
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


_EXCEPTION_HOOKS_INSTALLED = False
_FAULTHANDLER_STREAM = None


CRASH_LOG_MAX_BYTES = 1_000_000


def _rotate_crash_log(path: Path, *, max_bytes: int = CRASH_LOG_MAX_BYTES, keep: int = 2) -> None:
    """Move a crash log that grew past ``max_bytes`` to ``.1`` (older ones shift; ``keep`` files remain)."""
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return
        for index in range(keep - 1, 0, -1):
            older = path.with_name(f"{path.name}.{index}")
            if older.exists():
                older.replace(path.with_name(f"{path.name}.{index + 1}"))
        path.replace(path.with_name(f"{path.name}.1"))
    except OSError:
        pass  # a locked or unreadable log must never stop the editor from starting


def install_runtime_exception_hooks(
    logger: logging.Logger | None = None,
    *,
    crash_log_path: Path | None = None,
) -> None:
    """Install process-wide threading.excepthook and faulthandler for background thread visibility."""
    global _EXCEPTION_HOOKS_INSTALLED, _FAULTHANDLER_STREAM
    target_logger = logger or logging.getLogger("ui_productivity_gui")

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        if issubclass(args.exc_type, SystemExit):
            return
        tname = getattr(args.thread, "name", "<unknown>") if args.thread is not None else "<unknown>"
        target_logger.error(
            "后台线程未捕获异常 [%s]",
            tname,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = _thread_excepthook
    if not _EXCEPTION_HOOKS_INSTALLED:
        from infrastructure import paths as _paths

        target_crash_log = crash_log_path
        if target_crash_log is None and LOG_PATH == _paths.LOG_PATH:
            target_crash_log = LOG_PATH.with_name("crash_traceback.log")
        try:
            if target_crash_log is not None:
                target_crash_log.parent.mkdir(parents=True, exist_ok=True)
                _rotate_crash_log(target_crash_log)
                _FAULTHANDLER_STREAM = open(target_crash_log, "a", encoding="utf-8")
                faulthandler.enable(file=_FAULTHANDLER_STREAM, all_threads=True)
            else:
                faulthandler.enable(all_threads=True)
        except Exception:  # noqa: BLE001
            try:
                faulthandler.enable(all_threads=True)
            except Exception:  # noqa: BLE001
                pass
        _EXCEPTION_HOOKS_INSTALLED = True


def configure_runtime_log() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("ui_productivity_gui")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=4, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    install_runtime_exception_hooks(logger)
    return logger


def ensure_placeholder_image(image_dir: Path = IMAGE_DIR) -> str:
    image_dir.mkdir(parents=True, exist_ok=True)
    path = image_dir / PLACEHOLDER_IMAGE_NAME
    if path.is_file() and path.stat().st_size > 32:
        return PLACEHOLDER_IMAGE_NAME
    try:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (80, 56), (47, 55, 68))
        draw = ImageDraw.Draw(image)
        draw.rectangle((3, 3, 76, 52), outline=(152, 166, 184))
        draw.polygon([(10, 46), (30, 22), (42, 34), (52, 18), (70, 46)], fill=(78, 138, 196))
        draw.ellipse((16, 12, 28, 24), fill=(214, 222, 232))
        image.save(path, "PNG")
    except Exception:
        path.write_bytes(_PLACEHOLDER_PNG)
    return PLACEHOLDER_IMAGE_NAME


def ensure_demo_gif(image_dir: Path = IMAGE_DIR) -> str:
    image_dir.mkdir(parents=True, exist_ok=True)
    path = image_dir / DEMO_GIF_NAME
    if path.is_file() and path.stat().st_size > 64:
        try:
            from PIL import Image as PilImage

            with PilImage.open(path) as opened:
                if int(getattr(opened, "n_frames", 1)) > 1:
                    return DEMO_GIF_NAME
        except Exception:
            return DEMO_GIF_NAME
    try:
        from PIL import Image, ImageDraw

        frames = []
        for index, color in enumerate(("#3478C9", "#1F7A4D", "#C97A34")):
            frame = Image.new("RGB", (64, 48), (24, 28, 36))
            draw = ImageDraw.Draw(frame)
            draw.rectangle((4, 4, 59, 43), outline=(214, 222, 232))
            left = 8 + index * 14
            draw.rectangle((left, 12, left + 18, 36), fill=color)
            frames.append(frame)
        frames[0].save(
            path,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=180,
            loop=0,
            disposal=2,
        )
        for frame in frames:
            frame.close()
    except Exception as exc:
        raise RuntimeError("无法创建示例 GIF，请安装 Pillow") from exc
    return DEMO_GIF_NAME


def add_image_widget(spec: dict, asset_name: str) -> dict:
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
    spec.setdefault("widgets", []).append({
        "id": widget_id, "type": "image", "asset": english_asset_name(asset_name),
        "x": 8, "y": 8, "width": width, "height": height,
    })
    return spec


def rename_image_asset(spec: dict, old_asset: str, requested_name: str, image_dir: Path) -> str:
    resources = ProjectAssets(image_dir.absolute())
    old_name = normalize_asset_name(old_asset)
    requested = Path(requested_name).name
    if not requested:
        raise ValueError("新图片名称不能为空")
    if not Path(requested).suffix:
        requested += Path(old_name).suffix
    new_name = (Path(old_name).parent / english_asset_name(requested)).as_posix()
    source = resources.target(old_name)
    target = resources.target(new_name)
    if not source.exists():
        raise FileNotFoundError(f"图片不存在: {source}")
    if source != target:
        if target.exists():
            raise FileExistsError(f"目标图片已存在: {target.name}")
        source.rename(target)
    for scope in (spec.get("pages") or [spec]) + (spec.get("components") or []):
        for widget in scope.get("widgets", []):
            if widget.get("type") == "image" and str(widget.get("asset", "")).replace("\\", "/") == old_name:
                widget["asset"] = new_name
    variants = spec.get("image_variants", {})
    if old_name in variants:
        variants[new_name] = variants.pop(old_name)
    for versions in variants.values():
        for density, asset in versions.items():
            if normalize_asset_name(asset) == old_name:
                versions[density] = new_name
    return new_name


def analyze_project_issues(spec: dict, image_dir: Path | None = None) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    try:
        validate_spec(spec)
    except ValueError as exc:
        return [("错误", str(exc))]
    project = normalize_project(spec)
    resources = ProjectAssets(image_dir.absolute() if image_dir is not None else None)
    referenced_assets = set()
    for scope, widget_id, asset in iter_asset_refs(spec):
        referenced_assets.add(asset)
        try:
            if resources.resolve(asset) is None:
                findings.append(("警告", f"{scope}.{widget_id}: 图片未在 images/ 中找到: {asset}"))
        except AssetConflict as exc:
            findings.append(("错误", f"{scope}.{widget_id}: {exc}"))
    connected_pages = {project["initial_page"]}

    def dimension(value: object, available: float) -> float | None:
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value.endswith("%"):
            try:
                return available * float(value[:-1]) / 100.0
            except ValueError:
                return None
        return None

    for page in project["pages"]:
        for widget in page.get("widgets", []):
            event = widget.get("events", {}).get("clicked", {})
            if isinstance(event, dict) and event.get("action") == "navigate":
                connected_pages.update({page["name"], event.get("page")})
            screen_w, screen_h = float(project["screen"]["width"]), float(project["screen"]["height"])
            x, y = dimension(widget.get("x", 0), screen_w), dimension(widget.get("y", 0), screen_h)
            width, height = dimension(widget.get("width", 0), screen_w), dimension(widget.get("height", 0), screen_h)
            if x is not None and y is not None and width is not None and height is not None and (
                x < 0 or y < 0 or x + width > screen_w or y + height > screen_h
            ):
                findings.append(("警告", f"{page['name']}.{widget.get('id')}: 控件超出屏幕边界"))
    for page in project["pages"]:
        if page["name"] not in connected_pages:
            findings.append(("提示", f"孤立页面: {page['name']}"))
    if image_dir is not None and image_dir.is_dir():
        for asset in sorted(p.relative_to(image_dir).as_posix() for p in image_dir.rglob("*") if p.is_file()):
            if asset not in referenced_assets:
                findings.append(("提示", f"未使用资源: images/{asset}"))
    if not findings:
        findings.append(("通过", "未发现生成前问题"))
    return findings


def aligned_widget_xy(widget: dict, reference: dict, mode: str, offset_x: int = 0, offset_y: int = 0) -> tuple[int, int]:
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


def image_has_visible_pixels(image: Any) -> bool:
    if image is None:
        return False
    gray = image.convert("L")
    data = gray.tobytes()
    if not data:
        return False
    step = max(1, len(data) // 400)
    samples = data[::step]
    if len(samples) < 8:
        return False
    average = sum(samples) / len(samples)
    non_black = sum(1 for value in samples if value > 4)
    return average > 4 or non_black >= max(4, len(samples) // 40)
