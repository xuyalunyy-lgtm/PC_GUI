"""Evaluate a batch on a private project and only publish approved derivatives."""
from __future__ import annotations

import copy
import hashlib
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from application.component_locations import ComponentLocations
from application.project_assets import project_font_sources
from application.resource_trial_images import change_image, preview_resources
from domain.asset_names import normalize_asset_name
from domain.display_profile import project_for_display
from domain.generation import resolve_generation_target
from domain.project import (DEFAULT_FONT_SIZE, is_project_spec, locked_widget_holder, normalize_project,
                            project_default_font_size, project_font_sizes, validate_spec, widget_style_groups, widgets_by_id)
from infrastructure.assets import resolve_dependencies
from infrastructure.project_assets import ProjectAssets, iter_asset_refs
from infrastructure.publication import file_digest, publish_files


_DECORATIVE_TYPES = {"image", "label", "line", "spangroup", "container", "custom_container"}
_FIELDS = {
    "image": {"asset", "format", "width", "height", "first_frame"},
    "font": {"font_id", "bpp", "compress"},
    "merge_size": {"from_size", "to_size"},
    "remove": {"component", "widget"},
}


def _decorations(project):
    translated = {key.rsplit(".", 1)[0] for strings in project.get("translations", {}).values() for key in strings}
    for component in project.get("components", []):
        name = component["name"]
        locations = ComponentLocations(project, name)
        pages = list(dict.fromkeys(page for page, _, _ in locations.pages))
        widgets = widgets_by_id(component.get("widgets", []))
        parents = {widget.get("parent") for widget in widgets.values()}
        targets = {event.get("target") for w in widgets.values() for event in w.get("events", {}).values()}
        targets.update(w["target"] for w in widgets.values() if isinstance(w.get("target"), str))
        visual = {prop["widget"] for prop in component.get("prop_bindings", {}).values()}
        timeline = {item.get("widget") for t in component.get("timelines", [])
                    for item in [t.get("trigger", {}), *t.get("tracks", [])]}
        for wid, widget in widgets.items():
            text = str(widget.get("text", ""))
            reasons = []
            if widget["type"] not in _DECORATIVE_TYPES:
                reasons.append("非装饰控件")
            if wid in parents:
                reasons.append("含子控件")
            if locked_widget_holder(wid, widgets):
                reasons.append("已锁定")
            if widget.get("events") or widget.get("target") or wid in targets:
                reasons.append("关联事件或其他控件")
            if widget.get("binding") or widget.get("data_bindings"):
                reasons.append("数据绑定")
            if widget.get("external_control") or widget.get("native_mp4"):
                reasons.append("外部接口")
            if wid in visual or ("{{" in text and "}}" in text):
                reasons.append("组件公开属性")
            if widget.get("animation") or wid in timeline:
                reasons.append("关联动画")
            if widget.get("focusable") or "focus_order" in widget or widget.get("scrollable"):
                reasons.append("参与交互")
            if widget.get("text_key") or f"components.{name}.{wid}" in translated:
                reasons.append("关联翻译")
            yield dict(component=name, widget=wid, type=widget["type"], pages=pages, blockers=reasons,
                       instances=locations.summary["instance_count"])


def available_trial_options(spec: dict) -> dict:
    """Return design-space sizes and a read-only explanation for every protected widget."""
    project = normalize_project(spec, copy_data=False)
    return {"decorations": list(_decorations(project)), "sizes": project_font_sizes(project)}


def _change_font(trial, op):
    fid = op.get("font_id", "default")
    if fid == "default":
        font = trial.spec.setdefault("project_font", {})
        path = "project_font"
        pages = trial.all_pages
    else:
        font = next((f for f in trial.spec.get("project_fonts") or [] if f["id"] == fid), None)
        if font is None or "compress" in op:
            raise ValueError("请选择工程中已有的字体。压缩只能在默认字体中统一设置")
        path = f"project_fonts.{fid}"
        touched = set()
        for collection in ("pages", "components"):
            for scope in trial.spec.get(collection, []):
                if any(str(style.get("font_id", "")).strip() == fid for widget in scope.get("widgets", [])
                       for style in widget_style_groups(widget).values()):
                    touched.update(trial.scope_pages(scope["name"], collection == "components"))
        pages = trial.ordered(touched)
    changes = []
    if "bpp" in op and (type(op["bpp"]) is not int or op["bpp"] not in (1, 2, 4)):
        raise ValueError("字体位深必须是 1、2 或 4")
    if "compress" in op and type(op["compress"]) is not bool:
        raise ValueError("字体压缩开关必须是布尔值")
    if "bpp" in op and op["bpp"] != font.get("bpp", 4):
        if op["bpp"] < font.get("bpp", 4):
            trial.warnings.append(f"{fid} 降低位深后小字号边缘可能出现锯齿。")
        font["bpp"] = op["bpp"]
        changes.append(f"{op['bpp']} bpp")
    if "compress" in op and op["compress"] != font.get("compress", False):
        font["compress"] = op["compress"]
        changes.append("开启压缩" if op["compress"] else "关闭压缩")
        if op["compress"]:
            trial.warnings.append("RLE 压缩对全部高于 1 bpp 的设备字体生效，需要 LV_USE_FONT_COMPRESSED，绘制可能变慢。")
    if not changes:
        raise ValueError(f"字体 {fid} 设置没有变化")
    return {"summary": f"{fid} · {' · '.join(changes)}", "paths": [path], "pages": pages}


def _merge_size(trial, op):
    old, new = op.get("from_size"), op.get("to_size")
    if old == new or any(type(n) is not int or n not in trial.sizes for n in (old, new)):
        raise ValueError("请从工程中选择两个不同的设计字号")
    paths, pages = [], set()
    if project_default_font_size(trial.spec) == old:
        trial.spec["screen"]["font_size"] = new
        paths.append("screen.font_size")
        pages.update(trial.all_pages)
    for collection in ("pages", "components"):
        for scope in trial.spec.get(collection, []):
            for widget in scope.get("widgets", []):
                fields = [("style", widget.get("style", {}))]
                fields.extend((f"styles.{i}.props", rule.get("props", {}))
                              for i, rule in enumerate(widget.get("styles", [])))
                if widget["type"] == "spangroup":
                    fields.extend((f"spans.{i}", span) for i, span in enumerate(widget.get("spans", [])))
                for item, props in fields:
                    if "font_size" in props and float(props["font_size"]) == old:
                        props["font_size"] = new
                        paths.append(f"{collection}.{scope['name']}.{widget['id']}.{item}.font_size")
                        pages.update(trial.scope_pages(scope["name"], collection == "components"))
    if not paths:
        raise ValueError(f"没有可合并的 {old} px 声明，生成器会保留 {DEFAULT_FONT_SIZE} px 后备字号")
    trial.warnings.append(f"字号 {old} → {new} px 将影响相应的默认、命名字体和状态样式，请检查换行和裁切。")
    if old == DEFAULT_FONT_SIZE:
        trial.warnings.append(f"生成器仍会保留 {DEFAULT_FONT_SIZE} px 后备字号。")
    return {"summary": f"{old} → {new} px", "paths": paths, "pages": trial.ordered(pages)}


class ResourceTrial:
    """The service owns one trial per active preview and closes it on discard/apply."""

    def __init__(self, spec: dict, resources: ProjectAssets, color_depth: int):
        self.spec = copy.deepcopy(spec)
        self.color_depth = color_depth
        self.all_pages = [p["name"] for p in self.spec["pages"]]
        self.sizes = project_font_sizes(self.spec)
        self.warnings: list[str] = []
        self.impacts: list[dict] = []
        self.pages: list[str] = []
        self._scope_pages = {}
        self._original = resources
        self._inputs = []
        self._outputs = {}
        self._closed = False
        self._work = TemporaryDirectory(prefix="lvgl-trial-")
        self.root = Path(self._work.name)
        self.resources = ProjectAssets(self.root / "images", bundled_dir=None, legacy_dir=None)

    def ordered(self, pages):
        return [page for page in self.all_pages if page in pages]

    def scope_pages(self, name, component):
        if not component:
            return [name]
        if name not in self._scope_pages:
            self._scope_pages[name] = {page for page, _, _ in ComponentLocations(self.spec, name).pages}
        return self._scope_pages[name]

    def snapshot(self):
        images = resolve_dependencies(self.spec, self._original)
        self.image_names = frozenset(images)
        for name, source in images.items():
            self._snapshot(name, source, self.resources.target(name), False)
        for name in project_font_sources(self.spec):
            self._snapshot(name, self._original.font_path(name), self.resources.font_path(name, must_exist=False), True)

    def _snapshot(self, name, source, target, font):
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        self._inputs.append((name, source, file_digest(target), font))

    def stage_image(self, name, data):
        if name in self.image_names or name in self.spec.get("image_formats", {}) or name in self._original.builtin_names:
            raise ValueError(f"派生文件与现有资源重名：{name}")
        target = self.resources.target(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        self._outputs[name] = hashlib.sha256(data).hexdigest()

    def verify(self, resources):
        if self._closed or self._original != resources:
            raise ValueError("资源试算已过期，请重新试算")
        for name, source, digest, font in self._inputs:
            current = resources.font_path(name, must_exist=False) if font else resources.resolve(name)
            if source != current or file_digest(source) != digest:
                raise ValueError(f"工程资源已改变，请重新试算：{name}")

    def publish(self, resources: ProjectAssets) -> None:
        """Only add content-addressed files. Undo/redo changes references, never originals."""
        self.verify(resources)
        if not self._outputs:
            return
        if resources.image_dir is None:
            raise ValueError("请先保存工程再应用缩图或静态首帧")
        files, hashes = {}, {}
        for name, digest in self._outputs.items():
            target = resources.target(name)
            old = file_digest(target)
            if old not in (None, digest):
                raise ValueError(f"工程已存在不同内容的派生文件：{name}")
            files[target] = old, self.resources.target(name)
            hashes[target] = digest
        publish_files(files, output=resources.image_dir, source_digests=hashes, guard=lambda: self.verify(resources))

    def close(self) -> None:
        self._closed = True
        self._work.cleanup()


def _apply_changes(trial, changes):
    options = {(item["component"], item["widget"]): item for item in _decorations(trial.spec)}
    display = project_for_display(trial.spec)
    image_pages = {}
    for scope, _, name in iter_asset_refs(display):
        component = scope.startswith("component:")
        pages = trial.scope_pages(scope.removeprefix("component:"), component)
        image_pages.setdefault(normalize_asset_name(name), set()).update(pages)
    merged, destinations, selected = set(), set(), set()
    for op in changes:
        kind = op.get("kind") if isinstance(op, dict) else None
        if not isinstance(kind, str) or kind not in _FIELDS or set(op) - _FIELDS[kind] - {"kind"}:
            raise ValueError("无效的资源试算操作或字段")
        if kind in ("image", "font"):
            key = normalize_asset_name(op.get("asset")) if kind == "image" else op.get("font_id", "default")
            if not isinstance(key, str) or (kind, key) in selected:
                raise ValueError("请把同一资源的调整合并为一项")
            selected.add((kind, key))
        if kind == "merge_size":
            old, new = op.get("from_size"), op.get("to_size")
            if type(old) is not int or type(new) is not int or old in merged | destinations or new in merged:
                raise ValueError("请直接合并到最终字号，避免重复或连续合并")
            merged.add(old)
            destinations.add(new)
    # Check dependencies against the original definition. Removing the owner of a
    # reference in the same batch must never unlock its target.
    for op in sorted(changes, key=lambda item: item["kind"] != "remove"):
        kind = op["kind"]
        if kind == "remove":
            name, wid = op.get("component"), op.get("widget")
            if not isinstance(name, str) or not isinstance(wid, str) or (name, wid) not in options:
                raise ValueError("请选择现有组件中的装饰控件，且不要重复移除")
            candidate = options.pop((name, wid))
            if candidate["blockers"]:
                raise ValueError(f"{name}.{wid} 受保护：{'、'.join(candidate['blockers'])}")
            scope = next(c for c in trial.spec["components"] if c["name"] == name)
            scope["widgets"] = [w for w in scope["widgets"] if w["id"] != wid]
            impact = dict(summary=f"移除 {name}.{wid} · {candidate['instances']} 处实例",
                          paths=[f"components.{name}.{wid}"], pages=candidate["pages"])
        elif kind == "image":
            impact = change_image(trial, op)
            impact["pages"] = trial.ordered(image_pages.get(impact["asset"], set()))
        elif kind == "font":
            impact = _change_font(trial, op)
        else:
            impact = _merge_size(trial, op)
        trial.impacts.append({**op, **impact})
    trial.pages = trial.ordered({page for item in trial.impacts for page in item["pages"]})


def prepare_resource_trial(spec: dict, resources: ProjectAssets, changes: list[dict], *, color_depth=16) -> ResourceTrial:
    if spec.get("framework") != "lvgl" or type(color_depth) is not int or color_depth not in (16, 32):
        raise ValueError("资源试算仅支持 16 或 32 位色深的 LVGL 工程")
    if not isinstance(changes, list) or not changes:
        raise ValueError("请至少选择一项调整")
    # Do not insert unrelated default metadata into an existing project.
    original = spec if is_project_spec(spec) else normalize_project(spec, copy_data=False)
    validate_spec(original)
    trial = ResourceTrial(original, resources, color_depth)
    try:
        trial.snapshot()
        _apply_changes(trial, changes)
        if trial.spec == original:
            raise ValueError("试算没有产生变化")
        validate_spec(trial.spec)
        resolve_generation_target(trial.spec)
        resolve_dependencies(trial.spec, trial.resources)
        if any(item["kind"] in ("font", "merge_size") for item in trial.impacts):
            # Never replace an explicit runtime charset with the set of visible strings.
            for font in [trial.spec.get("project_font", {}), *(trial.spec.get("project_fonts") or [])]:
                if font.get("characters"):
                    trial.warnings.append(f"{font.get('id', 'default')} 保留原字符范围，请核对动态文本和后备字体。")
        converted = {}
        trial.original_preview_resources = preview_resources(original, trial.resources, trial.root / "before",
                                                             color_depth, converted)
        trial.preview_resources = preview_resources(trial.spec, trial.resources, trial.root / "after",
                                                    color_depth, converted)
        trial.verify(resources)
        return trial
    except BaseException:
        trial.close()
        raise
