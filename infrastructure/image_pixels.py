"""LVGL 9 uncompressed image layout (including I4 palettes and alpha planes)."""
from PIL import Image


def image_format(image, requested):
    if requested != "auto":
        return requested
    if "A" not in image.getbands() and "transparency" not in image.info:
        return "RGB565"
    return "RGB565" if image.convert("RGBA").getchannel("A").getextrema()[0] == 255 else "RGB565A8"


def pixel_layout(width, height, fmt):
    if fmt == "I4":
        stride = (width + 1) // 2
        return stride, 64 + stride * height
    stride = width * {"RGB565": 2, "RGB565A8": 2, "ARGB8888": 4, "A8": 1, "L8": 1}[fmt]
    return stride, height * (stride + (width if fmt == "RGB565A8" else 0))


def encode_pixels(image, fmt):
    rgba = image.convert("RGBA")
    if fmt == "ARGB8888":
        return rgba.tobytes("raw", "BGRA")
    if fmt == "L8":
        return image.convert("L").tobytes()
    if fmt == "A8":
        channel = rgba.getchannel("A") if "A" in image.getbands() or "transparency" in image.info else image.convert("L")
        return channel.tobytes()
    if fmt == "I4":
        indexed = rgba.quantize(colors=16, method=Image.Quantize.FASTOCTREE)
        palette = Image.new("P", (16, 1))
        palette.putpalette(indexed.getpalette("RGBA"), rawmode="RGBA")
        palette.putdata(range(16))
        return palette.convert("RGBA").tobytes("raw", "BGRA") + indexed.tobytes("raw", "P;4")
    if fmt not in ("RGB565", "RGB565A8"):
        raise ValueError(f"未知像素格式 {fmt}")
    data = bytearray(rgba.width * rgba.height * 2)
    pixels = memoryview(rgba.tobytes())
    for i in range(0, len(pixels), 4):
        r, g, b = pixels[i:i+3]
        data[i//2] = ((g & 28) << 3) | (b >> 3)
        data[i//2+1] = (r & 248) | (g >> 5)
    if fmt == "RGB565A8":
        data.extend(rgba.getchannel("A").tobytes())
    return data
