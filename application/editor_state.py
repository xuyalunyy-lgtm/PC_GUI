"""Explicit, typed editor workspace state replacing legacy Tk dummy widgets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from application.document_lifecycle import canonical_dsl_text


@dataclass
class EditorWorkspaceState:
    """Authoritative non-document UI state for EditorService."""

    status_text: str = "就绪"
    preview_badge_text: str = "即时预览就绪"
    chrome_summary_text: str = "320 × 240"
    widget_list_hint_text: str = "从顶栏点类型，再点画布放置"
    screen_width: int = 320
    screen_height: int = 240
    screen_editable: bool = True

    def sync_screen(self, spec: dict[str, Any] | None) -> tuple[int, int]:
        screen = (spec or {}).get("screen") if isinstance(spec, dict) else None
        if isinstance(screen, dict):
            try:
                w = int(screen.get("width", self.screen_width))
                h = int(screen.get("height", self.screen_height))
                if w > 0 and h > 0:
                    self.screen_width = w
                    self.screen_height = h
            except (TypeError, ValueError):
                pass
        self.chrome_summary_text = f"{self.screen_width} × {self.screen_height}"
        return self.screen_width, self.screen_height


class StatusTextView:
    """Thin legacy-compatible view over an EditorWorkspaceState text field."""

    def __init__(self, state: EditorWorkspaceState, field: str) -> None:
        self._state = state
        self._field = field

    def configure(self, **kwargs: Any) -> None:
        if "text" in kwargs:
            setattr(self._state, self._field, str(kwargs["text"]))

    config = configure

    def cget(self, key: str) -> str:
        if key == "text":
            return str(getattr(self._state, self._field))
        return ""

    def __getitem__(self, key: str) -> str:
        return self.cget(key)


class ScreenDimView:
    """Thin legacy-compatible view over EditorWorkspaceState screen width/height."""

    def __init__(self, state: EditorWorkspaceState, field: str) -> None:
        self._state = state
        self._field = field

    def get(self) -> str:
        return str(getattr(self._state, self._field))

    def delete(self, _start: Any = 0, _end: Any = "end") -> None:
        return

    def insert(self, _index: Any, text: str) -> None:
        try:
            value = int(str(text).strip())
        except (TypeError, ValueError):
            return
        if value > 0:
            setattr(self._state, self._field, value)
            self._state.chrome_summary_text = f"{self._state.screen_width} × {self._state.screen_height}"

    def configure(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self._state.screen_editable = str(kwargs["state"]) != "disabled"

    config = configure

    def cget(self, key: str) -> str:
        if key == "state":
            return "normal" if self._state.screen_editable else "disabled"
        return ""


class LazyEditorTextView:
    """Lazy DSL text view that avoids O(N) json.dumps on every edit.

    When callers mutate text explicitly via ``delete``/``insert`` (legacy tests
    or manual editor buffer overrides), that explicit buffer is served until
    ``invalidate()`` is called on the next document commit.
    """

    def __init__(self, get_spec: Callable[[], dict[str, Any]]) -> None:
        self._get_spec = get_spec
        self._override: str | None = None
        self._cached_spec: dict[str, Any] | None = None
        self._cached_text: str | None = None

    def invalidate(self) -> None:
        self._override = None
        self._cached_spec = None
        self._cached_text = None

    def delete(self, _start: Any = "1.0", _end: Any = "end") -> None:
        self._override = ""

    def insert(self, _index: Any, text: str) -> None:
        if self._override is None:
            self._override = str(text)
        else:
            self._override += str(text)

    def get(self, _start: Any = "1.0", _end: Any = "end") -> str:
        if self._override is not None:
            return self._override
        spec = self._get_spec()
        if self._cached_spec is not spec or self._cached_text is None:
            self._cached_spec = spec
            self._cached_text = canonical_dsl_text(spec)
        return self._cached_text

    def winfo_class(self) -> str:
        return "Text"
