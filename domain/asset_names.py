"""Pure asset-path validation and normalization rules shared across layers."""
from __future__ import annotations

import re
from pathlib import PureWindowsPath

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"})
_DOS_SHORT_NAME = re.compile(r"~[0-9]+(?:\.|$)")


def normalize_asset_name(name: str) -> str:
    """Normalize path separators without accepting OS-specific path aliases."""
    if not isinstance(name, str):
        raise ValueError(f"无效的图片资源路径: {name!r}")
    parts = name.replace("\\", "/").split("/")
    if any(not part or part in {".", ".."} or part.endswith((".", " "))
           or part.casefold() == ".agent-gui" or part.casefold().startswith(".agent-gui-publication-")
           or _DOS_SHORT_NAME.search(part)
           or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or char in ':<>\"|?*' for char in part)
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise ValueError(f"无效的图片资源路径: {name!r}")
    return "/".join(parts)
