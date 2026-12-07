"""Write the files in a generated project and inventory the current delivery."""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path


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
