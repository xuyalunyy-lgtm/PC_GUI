"""Portable image and subset-font settings stored in project JSON."""
import re

IMAGE_FORMATS = ("auto", "RGB565", "RGB565A8", "ARGB8888", "A8", "L8", "I4")


def selected_image_format(project, name):
    return project.get("image_formats", {}).get(name, project.get("image_format", "ARGB8888"))


def subset_characters(expression):
    """Literal symbols, ASCII ranges (0-9), and Unicode ranges (U+E000-U+E00F)."""
    if not isinstance(expression, str):
        raise ValueError("project_font.characters 必须是字符串")
    result = set()
    pattern = r"U\+([0-9A-Fa-f]{4,6})(?:-U\+([0-9A-Fa-f]{4,6}))?|([0-9]-[0-9]|[a-z]-[a-z]|[A-Z]-[A-Z])|(.)"
    for match in re.finditer(pattern, expression, re.DOTALL):
        first, last, ascii_range, char = match.groups()
        if first:
            start, end = int(first, 16), int(last or first, 16)
        elif ascii_range:
            start, end = ord(ascii_range[0]), ord(ascii_range[2])
        else:
            start = end = ord(char)
        if start < 32 or end > 0x10ffff or start > end or start <= 0xdfff and end >= 0xd800:
            raise ValueError("字库字符范围无效")
        if end - start >= 65535:
            raise ValueError("单个字库范围最多 65535 个字符")
        result.update(map(chr, range(start, end + 1)))
    return "".join(sorted(result))


def validate_asset_settings(project):
    from infrastructure.project_assets import normalize_asset_name
    if project.get("image_format", "ARGB8888") not in IMAGE_FORMATS:
        raise ValueError("image_format：未知图片格式")
    overrides = project.get("image_formats", {})
    if not isinstance(overrides, dict):
        raise ValueError("image_formats 必须是图片相对路径到像素格式的映射")
    for name, fmt in overrides.items():
        if normalize_asset_name(name) != name or fmt not in IMAGE_FORMATS:
            raise ValueError(f"image_formats：无效的格式或资源名 {name!r}")
    font = project.get("project_font", {})
    if not isinstance(font, dict) or set(font) - {"source", "bpp", "characters"}:
        raise ValueError("project_font 仅支持 source、bpp、characters")
    bpp = font.get("bpp", 4)
    if type(bpp) is not int or bpp not in (1, 2, 4):
        raise ValueError("project_font.bpp 必须是 1、2 或 4")
    if "source" in font:
        name = normalize_asset_name(font["source"])
        if name != font["source"] or not name.startswith("fonts/") or not name.lower().endswith((".otf", ".ttf")):
            raise ValueError("project_font.source 必须指向工程 fonts/ 中的 TTF 或 OTF 文件")
    subset_characters(font.get("characters", ""))
