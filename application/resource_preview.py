"""Build isolated, versioned WASM frames without mutating the editor preview."""
from __future__ import annotations

import base64
import tempfile
from pathlib import Path

from domain.display_profile import project_for_display
from domain.lvgl_targets import project_target
from domain.project import normalize_project
from domain.translations import translated_project


def _encoded(path):
    if not path:
        raise ValueError("图片资源不存在，请刷新并检查工程")
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _font_sheet(design, sample, meta):
    """Show the actual subset, without adding sample characters to the font."""
    family, size = sample.get("font_id"), sample.get("size")
    if not isinstance(family, str) or type(size) is not int:
        raise ValueError("请选择试算字库和字号")
    name = "cjk" if family == "default" else "font:" + family
    available = [f["size"] for f in meta if f.get("family") == name]
    if not available:
        raise ValueError("没有可预览的字库子集，请查看受影响页面")
    size = min(available, key=lambda v: (abs(v - size), v))
    style = {"font_size": size}
    if family != "default":
        style["font_id"] = family
    height = max(36, 2 * size)
    width = max(320, size * 13)
    rows = ["温度  电量  设置", "0123456789", "LVGL   12.5%"]
    labels = [dict(type="label", id=f"line{i}", x=8, y=4 + height * i, width=width - 16, height=height,
                   style=style, text=text) for i, text in enumerate(rows)]
    return {k: design[k] for k in ("framework", "project", "lvgl_version", "lvgl_release",
                                    "project_font", "project_fonts") if k in design} | {
        "initial_page": "font_sample", "screen": dict(width=width, height=height * len(rows) + 8, font_size=size),
        "pages": [dict(name="font_sample", widgets=labels)]}


def comparison_frame(spec, resources, page, locale, font_cache, side, font_resources, sample=None):
    from codegen.v3.lower import lower_project
    from codegen.v3.preview_program import emit_preview_program
    from infrastructure.font_tools import generate_preview_font_bins

    target = project_target(spec)
    if not target.wasm_preview:
        raise ValueError(f"没有 LVGL {target.release} 的 WASM 内核")
    design = normalize_project(project_for_display(spec), copy_data=False)
    if not sample and page not in {p["name"] for p in design["pages"]}:
        raise ValueError("页面不存在")
    if side not in font_cache:
        with tempfile.TemporaryDirectory(prefix="lvgl-compare-") as folder:
            fonts = generate_preview_font_bins(design, Path(folder), resources=font_resources)
            font_cache[side] = ([{k: v for k, v in item.items() if k != "path"} for item in fonts],
                                {item["asset"]: _encoded(item["path"]) for item in fonts})
    meta, bins = font_cache[side]
    if sample:
        project = _font_sheet(design, sample, meta)
        page = project["initial_page"]
    else:
        project = translated_project(design, locale) if locale else design
    ir = lower_project({**project, "framework": "lvgl"}, preview_page=page)
    program = emit_preview_program(ir, generation=1, page_name=page, fonts=meta).to_dict()
    program.update(lvgl_release=target.release, resource_scope=resources.token)
    images = {}
    for op in program["ops"]:
        if op.get("op") == "load_image":
            asset = op["asset"]
            if target.major == "8" and design.get("lvgl8_gif_mode") == "first_frame" and asset.lower().endswith(".gif"):
                op["first_frame"] = True
            if asset not in images:
                images[asset] = _encoded(resources.resolve(asset))
    return {"program": program, "images": images, "fonts": bins,
            **({"size": project["screen"]["font_size"]} if sample else {})}


def image_pair(trial, asset):
    # Only expose the two validated references of an operation in this draft.
    op = next((op for op in trial.impacts if op["kind"] == "image" and op["asset"] == asset), None)
    if not op:
        raise ValueError("该图片不在试算中")
    return {"before": _encoded(trial.original_preview_resources.resolve(asset)),
            "after": _encoded(trial.preview_resources.resolve(op["result_asset"]))}
