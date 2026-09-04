#!/usr/bin/env python3
"""零额外依赖的截图 SSIM 比较器（Pillow + 11×11 Gaussian window）。"""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageEnhance


def _pixels(image: Image.Image):
    """兼容 Pillow 旧版，同时避免 Pillow 14 的 getdata 弃用告警。"""
    flattened = getattr(image, "get_flattened_data", None)
    return flattened() if flattened else image.getdata()


def _luma(image: Image.Image) -> tuple[int, int, list[float]]:
    rgb = image.convert("RGBA")
    # Native XRGB 与 WASM Canvas 都按不透明黑底比较，规避无意义 alpha 差异。
    background = Image.new("RGBA", rgb.size, (0, 0, 0, 255))
    background.alpha_composite(rgb)
    pixels = list(_pixels(background.convert("RGB")))
    return rgb.width, rgb.height, [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels]


def _kernel(radius: int = 5, sigma: float = 1.5) -> list[float]:
    values = [math.exp(-(offset * offset) / (2.0 * sigma * sigma)) for offset in range(-radius, radius + 1)]
    total = sum(values)
    return [value / total for value in values]


def _blur(values: list[float], width: int, height: int, kernel: list[float]) -> list[float]:
    radius = len(kernel) // 2
    horizontal = [0.0] * len(values)
    output = [0.0] * len(values)
    for y in range(height):
        row = y * width
        for x in range(width):
            total = 0.0
            for index, weight in enumerate(kernel):
                sx = min(width - 1, max(0, x + index - radius))
                total += values[row + sx] * weight
            horizontal[row + x] = total
    for y in range(height):
        for x in range(width):
            total = 0.0
            for index, weight in enumerate(kernel):
                sy = min(height - 1, max(0, y + index - radius))
                total += horizontal[sy * width + x] * weight
            output[y * width + x] = total
    return output


def structural_similarity(
    first: Image.Image,
    second: Image.Image,
    *,
    masks: list[tuple[int, int, int, int]] | None = None,
) -> float:
    """返回 [0, 1] 范围的窗口化 SSIM；尺寸不一致直接报错。

    ``masks`` 为排除区域 (x, y, w, h)，区域内像素按第一张图复制，避免 GIF 等不稳定区拉低分数。
    """
    if first.size != second.size:
        raise ValueError(f"截图尺寸不同: {first.size} != {second.size}")
    left = first.convert("RGBA")
    right = second.convert("RGBA")
    if masks:
        right = right.copy()
        for x, y, w, h in masks:
            box = (int(x), int(y), int(x + w), int(y + h))
            right.paste(left.crop(box), box[:2])
    width, height, x = _luma(left)
    _, _, y = _luma(right)
    kernel = _kernel()
    mux = _blur(x, width, height, kernel)
    muy = _blur(y, width, height, kernel)
    ex2 = _blur([v * v for v in x], width, height, kernel)
    ey2 = _blur([v * v for v in y], width, height, kernel)
    exy = _blur([a * b for a, b in zip(x, y)], width, height, kernel)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    radius = len(kernel) // 2
    values: list[float] = []
    for py in range(radius, max(radius + 1, height - radius)):
        for px in range(radius, max(radius + 1, width - radius)):
            i = py * width + px
            vx = max(0.0, ex2[i] - mux[i] * mux[i])
            vy = max(0.0, ey2[i] - muy[i] * muy[i])
            covariance = exy[i] - mux[i] * muy[i]
            numerator = (2.0 * mux[i] * muy[i] + c1) * (2.0 * covariance + c2)
            denominator = (mux[i] * mux[i] + muy[i] * muy[i] + c1) * (vx + vy + c2)
            values.append(numerator / denominator if denominator else 1.0)
    return max(0.0, min(1.0, sum(values) / len(values))) if values else 1.0


def compare_screenshots(
    native_path: Path,
    wasm_path: Path,
    output_dir: Path,
    *,
    threshold: float = 0.98,
    masks: list[tuple[int, int, int, int]] | None = None,
) -> dict[str, float | int | bool | str | list]:
    native = Image.open(native_path).convert("RGBA")
    wasm = Image.open(wasm_path).convert("RGBA")
    if native.size != wasm.size:
        raise ValueError(f"截图尺寸不同: {native.size} != {wasm.size}")
    score = structural_similarity(native, wasm, masks=masks)
    compare_wasm = wasm
    if masks:
        compare_wasm = wasm.copy()
        for x, y, w, h in masks:
            box = (int(x), int(y), int(x + w), int(y + h))
            compare_wasm.paste(native.crop(box), box[:2])
    native_rgb = native.convert("RGB")
    wasm_rgb = compare_wasm.convert("RGB")
    difference = ImageChops.difference(native_rgb, wasm_rgb)
    extrema = difference.getextrema()
    maximum = max(channel[1] for channel in extrema)
    changed = sum(1 for pixel in _pixels(difference) if pixel != (0, 0, 0))
    ratio = changed / max(1, native.width * native.height)

    output_dir.mkdir(parents=True, exist_ok=True)
    native.save(output_dir / "native.png")
    wasm.save(output_dir / "wasm.png")
    ImageEnhance.Contrast(difference).enhance(4.0).save(output_dir / "difference.png")
    result: dict[str, float | int | bool | str | list] = {
        "ssim": score,
        "threshold": threshold,
        "passed": score >= threshold,
        "max_channel_error": maximum,
        "changed_pixel_ratio": ratio,
        "width": native.width,
        "height": native.height,
        "masks": [list(item) for item in (masks or [])],
        "algorithm": "SSIM 11x11 Gaussian sigma=1.5, K1=0.01, K2=0.03, L=255",
    }
    (output_dir / "metrics.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return result


__all__ = ["compare_screenshots", "structural_similarity"]
