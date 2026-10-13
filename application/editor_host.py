"""Transport port implemented by the desktop or browser host."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class EditorHost(Protocol):
    def post_json(self, message: dict[str, Any]) -> None: ...

    def set_preview_font_root(self, root: Path) -> None: ...
