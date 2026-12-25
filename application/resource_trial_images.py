"""Image references, lossless source derivatives and LVGL pixel previews for trials."""
from __future__ import annotations

import hashlib
import io
import shutil
from pathlib import Path

from PIL import Image

from domain.asset_names import IMAGE_SUFFIXES, normalize_asset_name
from domain.asset_settings import IMAGE_FORMATS, selected_image_format
from domain.component_props import visual_props
from domain.lvgl_targets import project_target
from infrastructure.image_pixels import encode_pixels, image_format
from infrastructure.project_assets import ProjectAssets, english_asset_name, iter_asset_refs


def _image_slots(spec):
    """Yield only typed image fields. A label containing the filename is still text."""
    asset_keys = {}
    for component in spec.get("components", []):
        name = component["name"]
        asset_keys[name] = [prop.key for prop in visual_props(component) if prop.kind == "asset"]
        for key in asset_keys[name]:
            yield f"components.{name}.props.{key}", component["props"], key
    for collection in ("pages", "components"):
        for scope in spec.get(collection, []):
            for widget in scope.get("widgets", []):
                prefix = f"{collection}.{scope['name']}.{widget['id']}"
                if widget["type"] == "image":
                    yield prefix + ".asset", widget, "asset"
                if widget["type"] == "component":
                    for key in asset_keys.get(widget["component"], []):
                        if key in widget.get("props", {}):
                            yield f"{prefix}.props.{key}", widget["props"], key


def _replace(spec, name, result):
    paths = []
    for path, owner, field in _image_slots(spec):
        if normalize_asset_name(owner[field]) == name:
            paths.append(path)
            if result != name:
                owner[field] = result
    variants = spec.get("image_variants", {})
    for base, versions in variants.items():
        for scale, variant in versions.items():
            if normalize_asset_name(variant) == name:
                paths.append(f"image_variants.{base}.{scale}")
                if result != name:
                    versions[scale] = result
    if name in variants:
        paths.append(f"image_variants.{name}")
        if result != name:
            variants[result] = variants.pop(name)
    if not paths:
        raise ValueError(f"试算后图片已无引用，请移除该调整：{name}")
    return paths


def _dimensions(image, op):
    width, height = op.get("width"), op.get("height")
    for key, limit in (("width", image.width), ("height", image.height)):
        if key in op and (type(op[key]) is not int or not 1 <= op[key] <= limit):
            raise ValueError(f"缩图 {key} 必须是 1–{limit} 的整数")
    # At exactly half a pixel use the editor's positive Math.round convention.
    if width is None and height is not None:
        width = max(1, (image.width * height + image.height // 2) // image.height)
    if height is None and width is not None:
        height = max(1, (image.height * width + image.width // 2) // image.width)
    return width or image.width, height or image.height


def _derivative(source, image, size):
    # Keep alpha-less sources alpha-less. The A8 encoder uses luminance on RGB images.
    has_alpha = "A" in image.getbands() or "transparency" in image.info
    bitmap = image.convert("RGBA" if has_alpha else "RGB")
    if bitmap.size != size:
        bitmap = bitmap.resize(size, Image.Resampling.LANCZOS)
    output = io.BytesIO()
    bitmap.save(output, format="PNG")
    data = output.getvalue()
    digest = hashlib.sha256(source.encode() + b"\0")
    digest.update(data)
    stem = Path(english_asset_name(source)).stem[:32]
    return f"optimized/{stem}_{digest.hexdigest()[:16]}.png", data, bitmap


def _requested_format(v8, depth, fmt):
    if v8:
        return "auto" if depth == 16 else "ARGB8888"
    return fmt


def change_image(trial, op):
    name = normalize_asset_name(op.get("asset"))
    if name not in trial.image_names:
        raise ValueError(f"工程没有引用这张图片：{name}")
    v8 = project_target(trial.spec).major == "8"
    fmt = op.get("format", selected_image_format(trial.spec, name))
    if fmt not in IMAGE_FORMATS or v8 and "format" in op:
        raise ValueError("图片格式无效。LVGL 8.4 静态图由 LV_COLOR_DEPTH 决定格式")
    first = op.get("first_frame", False)
    if type(first) is not bool or name.lower().endswith(".gif") != first:
        raise ValueError("GIF 优化需要显式选择静态首帧，其他图片请勿启用此选项")
    with Image.open(trial.resources.resolve(name)) as source:
        suffix = Path(name).suffix.lower()
        if suffix not in IMAGE_SUFFIXES or source.format != Image.registered_extensions().get(suffix):
            raise ValueError(f"图片内容与扩展名不一致：{name}")
        width, height = _dimensions(source, op)
        if v8 and max(width, height) > 2047:
            raise ValueError("LVGL 8.4 图片尺寸不能超过 2047 像素")
        result, bitmap = name, source
        if first or (width, height) != source.size:
            result, data, bitmap = _derivative(name, source, (width, height))
            trial.stage_image(result, data)
        elif "format" not in op or fmt == selected_image_format(trial.spec, name):
            raise ValueError(f"图片 {name} 的尺寸和格式没有变化")
        if first:
            trial.warnings.append(f"{name} 将只显示首帧，原 GIF 保留。")
        if (width, height) != source.size:
            trial.warnings.append(f"{name} 缩图后可能损失细节，控件尺寸不变，请检查缩放和对齐。")
        actual = image_format(bitmap, _requested_format(v8, trial.color_depth, fmt))
        if actual == "RGB565" and bitmap.convert("RGBA").getchannel("A").getextrema()[0] < 255:
            trial.warnings.append(f"{name} 转为 RGB565 会丢失透明度，透明区域可能显示底色。")
        if actual in ("RGB565", "RGB565A8"):
            trial.warnings.append(f"{name} 的 RGB 通道精度降为 5/6/5 位，渐变可能出现色带。")
        if actual == "I4":
            trial.warnings.append(f"{name} 最多保留 16 种颜色，半透明边缘和渐变可能失真。")
        if actual in ("L8", "A8"):
            trial.warnings.append(f"{name} 转为灰度并移除透明度。" if actual == "L8" else
                                  f"{name} 只保留透明度蒙版，预览按黑色着色，实际颜色取决于固件样式。")
        details = dict(asset=name, result_asset=result, width=width, height=height, format=actual,
                       source_width=source.width, source_height=source.height)
    paths = _replace(trial.spec, name, result)
    overrides = trial.spec.get("image_formats", {})
    if result != name and name in overrides:
        overrides[result] = overrides.pop(name)
    if "format" in op:
        trial.spec.setdefault("image_formats", {})[result] = fmt
    return dict(**details, paths=paths, summary=f"{name} → {width}×{height} · {actual}")


def _preview_bitmap(image, fmt):
    if fmt == "I4":
        # Same palette and alpha quantization as infrastructure.image_pixels.encode_pixels.
        return image.convert("RGBA").quantize(colors=16, method=Image.Quantize.FASTOCTREE).convert("RGBA")
    if fmt == "L8":
        return image.convert("L")
    if fmt == "A8":
        alpha = Image.frombytes("L", image.size, encode_pixels(image, fmt))
        mask = Image.new("RGBA", image.size)
        mask.putalpha(alpha)
        return mask
    # Expand the quantized channels to the RGBA preview buffer. Quantizing
    # them again in the native RGB565 WASM loader leaves each bit unchanged.
    red, green, blue, alpha = image.convert("RGBA").split()
    five = [(i & 248) | (i >> 5) for i in range(256)]
    six = [(i & 252) | (i >> 6) for i in range(256)]
    if fmt == "RGB565":
        alpha = Image.new("L", image.size, 255)
    return Image.merge("RGBA", (red.point(five), green.point(six), blue.point(five), alpha))


def preview_resources(spec, assets, directory, color_depth, converted):
    """Overlay converted pixels on a frozen snapshot, sharing unmodified files and fonts."""
    names = frozenset(normalize_asset_name(name) for _, _, name in iter_asset_refs(spec))
    preview = ProjectAssets(directory, bundled_dir=assets.image_dir, builtin_names=names, legacy_dir=None)
    v8 = project_target(spec).major == "8"
    for name in names:
        if name.lower().endswith(".gif"):
            continue
        requested = _requested_format(v8, color_depth, selected_image_format(spec, name))
        if requested == "ARGB8888":
            continue
        dest = preview.target(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # The two sides share one immutable source tree. Avoid quantizing and
        # encoding every unchanged picture twice on each adjustment.
        if (name, requested) in converted:
            shutil.copyfile(converted[name, requested], dest)
            continue
        with Image.open(assets.resolve(name)) as source:
            _preview_bitmap(source, image_format(source, requested)).save(dest, format="PNG")
        converted[name, requested] = dest
    return preview
