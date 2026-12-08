"""Static estimates for a 32-bit MCU. No simulator timings or host sizeofs."""
from __future__ import annotations

import math
from collections import Counter
from unicodedata import east_asian_width

from PIL import Image

from domain.display_profile import project_for_display
from domain.lvgl_targets import project_target
from domain.project import normalize_project, ordered_widgets, project_font_sizes
from infrastructure.lvgl_simulator import project_text
from infrastructure.project_assets import ProjectAssets


def _extent(value, available: float) -> float:
    if isinstance(value, str) and value.endswith("%"):
        try:
            return available * float(value[:-1]) / 100
        except ValueError:
            return 0
    return max(0, value) if isinstance(value, (int, float)) else 0


def _asset(name: str, resources: ProjectAssets, v8: bool, first_frame: bool) -> dict:
    row = {"name": name, "bytes": None, "format": "未知"}
    try:
        file = resources.resolve(name)
        if file is None:
            return row
        with Image.open(file) as image:
            if image.format == "GIF" and not first_frame:
                row.update(format="GIF 压缩流（按源文件估算）", bytes=file.stat().st_size)
            else:
                alpha = "A" in image.getbands() or "transparency" in image.info
                stride = (3 if alpha else 2) if v8 else 4
                row.update(format=("RGB565+A" if alpha else "RGB565") if v8 else "ARGB8888",
                           bytes=image.width * image.height * stride)
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return row


def resource_report(spec: dict, resources: ProjectAssets) -> dict:
    project = normalize_project(project_for_display(spec), copy_data=False)
    glyphs = project_text(project)
    fonts = []
    for size in project_font_sizes(project):
        widths = (size if east_asian_width(char) in "FW" else math.ceil(size * .6) for char in glyphs)
        bitmap = sum(math.ceil(width * size * 4 / 8) for width in widths)
        fonts.append({"size": size, "bpp": 4, "glyphs": len(glyphs), "bytes": bitmap + len(glyphs) * 16 + 64})
    screen = project["screen"]
    v8 = project_target(project).major == "8"
    assets = {}
    warnings = []
    components = {c["name"]: c for c in project.get("components", [])}
    pages = []
    cache = {}

    def measure(scope: dict, prefix: str, visiting: set[str]) -> Counter:
        if prefix in cache:
            return cache[prefix]
        totals = Counter(objects=1, ram=128)
        width, height = (scope.get(k, screen[k]) for k in ("width", "height"))
        sizes = {}
        for w in ordered_widgets(list(scope.get("widgets", []))):
            kind, wid = w["type"], w["id"]
            path = dict(page_id=prefix, widget_id=wid)
            pw, ph = sizes.get(w.get("parent"), (width, height))
            ww, wh = sizes[wid] = _extent(w.get("width"), pw), _extent(w.get("height"), ph)
            area = ww * wh / max(1, screen["width"] * screen["height"])
            styles = [w.get("style", {}), *(r.get("props", {}) for r in w.get("styles", []))]
            if area >= .20 and any(p.get("shadow_width", 0) > 0 and p.get("shadow_opa", 255) for p in styles):
                warnings.append(dict(**path, code="budget.shadow", message="大面积阴影：减小阴影宽度，或改用边框。"))
            if area >= .90 and any(0 < p.get("opa", 255) < 255 for p in styles):
                warnings.append(dict(**path, code="budget.opacity", message="近全屏半透明叠加：缩小覆盖区域，或改用不透明背景。"))
            name = w.get("asset") if kind == "image" else None
            first_frame = v8 and project.get("lvgl8_gif_mode") == "first_frame"
            if name and name not in assets:
                assets[name] = _asset(name, resources, v8, first_frame)
            animated = bool(w.get("animation") or kind == "spinner" or
                            (name and name.lower().endswith(".gif") and not first_frame))
            totals["animations"] += int(animated)
            text = str(w.get("text") or "")
            count = 1 + int(kind in {"arc", "container", "textarea"} or (kind == "button" and bool(text)))
            if kind == "tabview":
                count += 2 + 2 * (1 + text.count("\n"))
            if kind == "component" and w.get("component") in components and w["component"] not in visiting:
                name = w["component"]
                totals.update(measure(components[name], "component:" + name, visiting | {name}))
                count -= 1  # instance root already counted in its definition
            totals["objects"] += count
            totals["ram"] += count * 128 + len(text.encode("utf-8")) + 16 * sum(map(len, styles)) + 48 * animated
        cache[prefix] = totals
        return totals

    for page in project["pages"]:
        total = measure(page, page["name"], set())
        pages.append(dict(name=page["name"], **total))
        if total["animations"] > 6:
            warnings.append(dict(page_id=page["name"], widget_id="", code="budget.animations",
                                 message=f"本页有 {total['animations']} 个动画控件（含组件实例）；减少同时入场的控件或用静态图替代 GIF。"))
    # Uninstantiated components are exported too, so count their assets in Flash.
    for name, definition in components.items():
        measure(definition, "component:" + name, {name})
    flash = sum(row["bytes"] for row in fonts) + sum(row["bytes"] or 0 for row in assets.values())
    ram = max((p["ram"] for p in pages), default=0)
    limits = project.get("resource_budget") or {}
    for field, value, tip in (("flash", flash, "合并字号、裁切图片或缩小 GIF。"),
                              ("ram", ram, "减少同页对象、拆分页面或复用控件。")):
        limit = limits.get(field + "_kb")
        if limit and value > limit * 1024:
            warnings.append(dict(page_id="", widget_id="", code="budget." + field,
                                 message=f"{field.upper()} 估算 {value / 1024:.1f} KiB，超过 {limit} KiB 预算；{tip}"))
    return dict(fonts=fonts, assets=list(assets.values()), pages=pages, flash=flash, ram=ram,
                limits=limits, warnings=warnings)
