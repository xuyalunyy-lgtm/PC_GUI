"""Portable image and subset-font settings stored in project JSON."""
import re

IMAGE_FORMATS = ("auto", "RGB565", "RGB565A8", "ARGB8888", "A8", "L8", "I4")


def selected_image_format(project, name):
    return project.get("image_formats", {}).get(name, project.get("image_format", "ARGB8888"))


# Glyph bitmap bytes with lv_font_conv's RLE compression relative to plain
# bitmaps, measured on Source Han Sans (ASCII and CJK text, lv_font_conv 1.5.3).
# lv_font_conv never compresses 1 bpp fonts.
_COMPRESSED_BITMAP_RATIO = {
    2: ((12, .92), (14, .88), (16, .83), (20, .79), (24, .72), (32, .65), (40, .59), (48, .53)),
    4: ((12, .85), (14, .82), (16, .78), (20, .72), (24, .65), (32, .58), (40, .52), (48, .46)),
}


def project_font_compression(project):
    """Whether device fonts (.c) use RLE-compressed glyph bitmaps (``project_font.compress``).

    Off by default: compressed glyphs take less flash but draw about twice as slowly
    and need LV_USE_FONT_COMPRESSED.  The WASM preview's .bin fonts stay uncompressed.
    """
    font = project.get("project_font")
    return isinstance(font, dict) and font.get("compress") is True


def uses_compressed_fonts(project):
    """Whether a converted device font holds compressed glyphs (compression on and a font above 1 bpp)."""
    if not project_font_compression(project):
        return False
    from domain.project import project_named_font_pairs, project_named_fonts
    if project.get("project_font", {}).get("bpp", 4) > 1:
        return True
    named = project_named_fonts(project)
    return any(int(named[fid].get("bpp", 4)) > 1 for fid in project_named_font_pairs(project))


def compressed_bitmap_ratio(size, bpp):
    """Estimated compressed / plain glyph bitmap size at ``size`` px and ``bpp``."""
    points = _COMPRESSED_BITMAP_RATIO.get(int(bpp))
    if not points:
        return 1.0
    if size <= points[0][0]:
        return points[0][1]
    for (low, low_ratio), (high, high_ratio) in zip(points, points[1:]):
        if size <= high:
            return low_ratio + (high_ratio - low_ratio) * (size - low) / (high - low)
    return points[-1][1]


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
    from domain.asset_names import normalize_asset_name
    if project.get("image_format", "ARGB8888") not in IMAGE_FORMATS:
        raise ValueError("image_format：未知图片格式")
    overrides = project.get("image_formats", {})
    if not isinstance(overrides, dict):
        raise ValueError("image_formats 必须是图片相对路径到像素格式的映射")
    for name, fmt in overrides.items():
        if normalize_asset_name(name) != name or fmt not in IMAGE_FORMATS:
            raise ValueError(f"image_formats：无效的格式或资源名 {name!r}")
    font = project.get("project_font", {})
    if not isinstance(font, dict) or set(font) - {"source", "bpp", "characters", "compress"}:
        raise ValueError("project_font 仅支持 source、bpp、characters、compress")
    bpp = font.get("bpp", 4)
    if type(bpp) is not int or bpp not in (1, 2, 4):
        raise ValueError("project_font.bpp 必须是 1、2 或 4")
    if type(font.get("compress", False)) is not bool:
        raise ValueError("project_font.compress 必须是 true 或 false")
    if "source" in font:
        name = normalize_asset_name(font["source"])
        if name != font["source"] or not name.startswith("fonts/") or not name.lower().endswith((".otf", ".ttf")):
            raise ValueError("project_font.source 必须指向工程 fonts/ 中的 TTF 或 OTF 文件")
    subset_characters(font.get("characters", ""))

    fonts = project.get("project_fonts", [])
    if fonts is not None:
        if not isinstance(fonts, list):
            raise ValueError("project_fonts 必须是字体条目列表")
        seen_ids: set[str] = set()
        for entry in fonts:
            if not isinstance(entry, dict) or set(entry) - {"id", "label", "source", "bpp", "characters"}:
                raise ValueError("project_fonts 条目仅支持 id、label、source、bpp、characters")
            fid = str(entry.get("id") or "").strip()
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", fid):
                raise ValueError(f"project_fonts.id 必须是小写字母开头的标识符：{fid!r}")
            if fid in seen_ids:
                raise ValueError(f"project_fonts 中存在重复字体 ID：{fid}")
            seen_ids.add(fid)
            f_bpp = entry.get("bpp", 4)
            if type(f_bpp) is not int or f_bpp not in (1, 2, 4):
                raise ValueError(f"project_fonts[{fid}].bpp 必须是 1、2 或 4")
            src = entry.get("source")
            if not isinstance(src, str) or not src:
                raise ValueError(f"project_fonts[{fid}].source 不能为空")
            norm = normalize_asset_name(src)
            if norm != src or not norm.startswith("fonts/") or not norm.lower().endswith((".otf", ".ttf")):
                raise ValueError(f"project_fonts[{fid}].source 必须指向工程 fonts/ 中的 TTF 或 OTF 文件")
            if "characters" in entry:
                subset_characters(entry["characters"])
