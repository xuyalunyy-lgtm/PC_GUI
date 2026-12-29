"""Project a design onto one fixed hardware display without editing its source."""
from __future__ import annotations

import math

from domain.project import MAX_FONT_SIZE, MIN_FONT_SIZE, normalize_project, project_default_font_size
from domain.lvgl_targets import project_target
from domain.asset_names import normalize_asset_name


def validate_display_settings(project: dict) -> None:
    target = project.get("display_target")
    if target is not None:
        if project.get("framework") != "lvgl":
            raise ValueError("等比适配需要 LVGL 工程")
        project_target(project)
        if (not isinstance(target, dict) or set(target) != {"width", "height"}
                or any(type(v) is not int or not 1 <= v <= 4096 for v in target.values())):
            raise ValueError("目标宽高必须是 1–4096 的整数")
    variants = project.get("image_variants", {})
    if not isinstance(variants, dict):
        raise ValueError("image_variants 必须是图片版本映射")
    for base, versions in variants.items():
        if normalize_asset_name(base) != base:
            raise ValueError("图片版本映射的路径请使用 / 分隔")
        if not isinstance(versions, dict) or set(versions) - {"2", "3", "4"}:
            raise ValueError("图片版本支持 2×、3×、4×")
        for asset in versions.values():
            normalize_asset_name(asset)


def project_for_display(spec: dict) -> dict:
    """Return the original for legacy projects; consume settings on a private copy otherwise."""
    target = spec.get("display_target")
    if not target and not spec.get("image_variants"):
        return spec
    validate_display_settings(spec)
    project = normalize_project(spec)
    variants = project.pop("image_variants", {})
    project.pop("display_target", None)
    if not target:
        return project
    screen = project["screen"]
    scale = min(target["width"] / screen["width"], target["height"] / screen["height"])

    def pixels(n):
        # Preserve LVGL percent/content/auto and grid fraction expressions.
        try:
            return math.floor(float(n) * scale + 0.5)
        except (TypeError, ValueError):
            return n

    def font(n):
        return min(MAX_FONT_SIZE, max(MIN_FONT_SIZE, pixels(n)))

    default_font = project_default_font_size(project)
    width, height = (max(1, pixels(screen[key])) for key in ("width", "height"))
    screen.update(target, font_size=font(default_font))
    dimensions = ("x", "y", "width", "height")
    lengths = ("border_width", "radius", "pad_all", "pad_top", "pad_bottom", "pad_left", "pad_right",
                 "text_letter_space", "text_line_space", "outline_width", "shadow_width", "line_width")
    for o in project.get("overlays", ()):
        for key in ("width", "height"):
            if key in o:
                o[key] = max(1, pixels(o[key]))
    for scope in [*project["pages"], *project.get("components", [])]:
        for timeline in scope.get("timelines", ()):
            for track in timeline["tracks"]:
                if track["property"] in dimensions:
                    for key in ("from", "to"):
                        track[key] = pixels(track[key])
        for key in ("width", "height"):
            if key in scope:
                scope[key] = pixels(scope[key])
        for widget in scope.get("widgets", []):
            if widget["type"] == "line" and "points" in widget:
                widget["points"] = [[pixels(x), pixels(y)] for x, y in widget["points"]]
            if widget["type"] == "spangroup":
                for span in widget.get("spans", ()):
                    if "font_size" in span:
                        span["font_size"] = font(span["font_size"])
            for key in dimensions:
                if key in widget:
                    widget[key] = pixels(widget[key])
            style = widget.setdefault("style", {})
            style.setdefault("font_size", default_font)
            for props in [style, *(entry["props"] for entry in widget.get("styles", []) if "props" in entry)]:
                for key in lengths:
                    if key in props:
                        value = pixels(props[key])
                        if key == "border_width":
                            value = min(value, 255)
                        elif key in {"shadow_width", "outline_width"}:
                            value = min(value, 64)
                        elif key in {"radius", "pad_all"}:
                            value = min(value, 32767)
                        props[key] = value
                if "font_size" in props:
                    props["font_size"] = font(props["font_size"])
            layout = widget.get("layout", {})
            for key in ("row_gap", "column_gap"):
                if key in layout:
                    layout[key] = pixels(layout[key])
            for key in ("columns", "rows", "col_dsc", "row_dsc"):
                if key in layout:
                    layout[key] = [pixels(track) for track in layout[key]]
            asset = widget.get("asset")
            density = 1
            base = normalize_asset_name(asset) if asset else None
            if base in variants:
                choices = {1: asset, **{int(d): path for d, path in variants[base].items()}}
                density = next((d for d in sorted(choices) if d >= scale), max(choices))
                widget["asset"] = choices[density]
            if asset and widget.get("image_align") == "center":
                widget["image_scale"] = max(1, round(256 * scale / density))

    if (width, height) != (target["width"], target["height"]):
        for page in project["pages"]:
            widgets = page.setdefault("widgets", [])
            used = {w["id"] for w in widgets}
            viewport = "ui_design_viewport"
            while viewport in used:
                viewport += "_"
            for w in widgets:
                if not w.get("parent"):
                    w["parent"] = viewport
            widgets.insert(0, {
                "id": viewport, "type": "custom_container", "width": width, "height": height,
                "x": (target["width"] - width) // 2, "y": (target["height"] - height) // 2,
                "scrollable": False,
                "style": {"pad_all": 0, "border_width": 0, "radius": 0,
                          "bg_color": page.get("style", {}).get("bg_color", screen.get("bg_color", "#ffffff"))},
            })
    return project
