"""Write the files in a generated project and inventory the current delivery."""
from __future__ import annotations

import os
import re
import stat
import tempfile
from collections.abc import Iterable
from pathlib import Path, PureWindowsPath


def ordinary_child(root: Path, name: object) -> Path | None:
    """Resolve a canonical delivery name without following links or Windows aliases."""
    if not isinstance(name, str):
        return None
    path = root
    for part in name.split("/"):
        if (not part or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
                or re.search(r"~[0-9]+(?:\.|$)", part)
                or any(c in '\\:<>"|?*' or ord(c) < 32 for c in part)):
            return None
        path /= part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
    return path


def write_generated(path: Path, content: str) -> Path:
    """Preserve the timestamp of unchanged build inputs; replace changed files atomically."""
    data = content.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return path
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def write_user_files(templates: dict[Path, str], *, preserve: bool) -> list[Path]:
    """A missing source or header can be regenerated independently of its partner."""
    return [write_generated(path, content) for path, content in templates.items()
            if not preserve or not path.is_file()]


def delivery_files(out: Path, written: list[Path], preserved: Iterable[Path]) -> list[str]:
    """Inventory this generation, including user files omitted from its write result."""
    files = {path.relative_to(out).as_posix() for path in written}
    files.update(path.relative_to(out).as_posix() for path in preserved)
    files.add("ui_manifest.json")
    return sorted(files)
