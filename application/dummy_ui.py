#!/usr/bin/env python3
"""Headless stand-ins so editor tests do not need Tk."""
from __future__ import annotations


class DummyVar:
    def __init__(self, value: object = "") -> None:
        self._value = value
        self._trace = None

    def get(self) -> object:
        return self._value

    def set(self, value: object) -> None:
        self._value = value
        if self._trace:
            self._trace()

    def trace_add(self, _mode: str, callback) -> None:  # noqa: ANN001
        self._trace = callback


class DummyBool(DummyVar):
    def __init__(self, value: bool = False) -> None:
        super().__init__(bool(value))

    def get(self) -> bool:
        return bool(self._value)

    def set(self, value: object) -> None:
        super().set(bool(value))


class DummyEntry:
    def __init__(self, value: str = "") -> None:
        self._value = str(value)
        self._state = "normal"
        self._text = ""
        self._values: tuple[str, ...] = ()

    def get(self) -> str:
        return self._value

    def delete(self, *_args: object) -> None:
        self._value = ""

    def insert(self, _index: object, text: object) -> None:
        self._value += str(text)

    def set(self, value: object) -> None:
        self._value = str(value)

    def configure(self, **kwargs: object) -> None:
        if "state" in kwargs:
            self._state = str(kwargs["state"])
        if "text" in kwargs:
            self._text = str(kwargs["text"])
        if "values" in kwargs:
            values = kwargs["values"]
            self._values = tuple(values) if not isinstance(values, tuple) else values  # type: ignore[arg-type]

    def cget(self, key: str) -> object:
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        if key == "values":
            return self._values
        return ""

    def __getitem__(self, key: str) -> object:
        return self.cget(key)

    def winfo_class(self) -> str:
        return "TEntry"

    def grid_info(self) -> dict:
        return {"row": 0}


class DummyText:
    def __init__(self, value: str = "") -> None:
        self._value = value
        self._state = "normal"
        self._tags: list[tuple[str, str, str]] = []

    def get(self, start: str = "1.0", end: str = "end") -> str:
        return self._value if end == "end" else self._value

    def delete(self, *_args: object) -> None:
        self._value = ""

    def insert(self, _index: object, text: object) -> None:
        self._value += str(text)

    def configure(self, **kwargs: object) -> None:
        if "state" in kwargs:
            self._state = str(kwargs["state"])

    def see(self, *_args: object) -> None:
        return None

    def search(self, needle: str, *_args: object) -> str:
        idx = self._value.find(needle)
        return "1.0" if idx >= 0 else ""

    def tag_remove(self, *_args: object) -> None:
        return None

    def tag_add(self, *_args: object) -> None:
        return None

    def mark_set(self, *_args: object) -> None:
        return None

    def index(self, *_args: object) -> str:
        return "1.0"

    def focus_set(self) -> None:
        return None

    def edit_undo(self) -> None:
        return None


class DummyCanvas:
    def __init__(self) -> None:
        self._tags: dict[str, list[str]] = {}
        self._width = 640
        self._height = 480
        self._cursor = ""

    def find_withtag(self, tag: str) -> tuple[str, ...]:
        items = self._tags.get(str(tag), [])
        if tag == "widget":
            items = self._tags.get("widget", items)
        return tuple(items)

    def set_widgets(self, ids: list[str], *, layout_wire: bool = False) -> None:
        self._tags = {"widget": [f"w:{wid}" for wid in ids]}
        for wid in ids:
            self._tags[f"widget:{wid}"] = [f"w:{wid}"]
        if layout_wire:
            self._tags["layout_wire"] = ["wire"]

    def delete(self, *args: object) -> None:
        return None

    def event_generate(self, *_args: object, **_kwargs: object) -> None:
        return None

    def configure(self, **kwargs: object) -> None:
        if "width" in kwargs:
            self._width = int(kwargs["width"])  # type: ignore[arg-type]
        if "height" in kwargs:
            self._height = int(kwargs["height"])  # type: ignore[arg-type]
        if "cursor" in kwargs:
            self._cursor = str(kwargs["cursor"])

    def winfo_exists(self) -> bool:
        return True

    def winfo_width(self) -> int:
        return self._width

    def winfo_height(self) -> int:
        return self._height

    def winfo_class(self) -> str:
        return "Canvas"

    def focus_set(self) -> None:
        return None

    def create_rectangle(self, *_args: object, **_kwargs: object) -> int:
        return 1

    def create_text(self, *_args: object, **_kwargs: object) -> int:
        return 1

    def create_line(self, *_args: object, **_kwargs: object) -> int:
        return 1


class DummyList:
    def __init__(self) -> None:
        self._items: list[str] = []
        self._selection: tuple[int, ...] = ()
        self._state = "normal"
        self._tree = type("Tree", (), {"get_children": lambda _s, _i=None: ("child",)})()
        self._sync_depth = 0

    def selection_set(self, index: int) -> None:
        self._selection = (index,)

    def selection_set_indexes(self, indexes: tuple[int, ...]) -> None:
        self._selection = indexes

    def index_of(self, widget_id: str) -> int | None:
        try:
            return self._items.index(widget_id)
        except ValueError:
            return None

    def configure(self, **kwargs: object) -> None:
        if "state" in kwargs:
            self._state = str(kwargs["state"])

    def cget(self, key: str) -> object:
        if key == "state":
            return self._state
        return ""

    def winfo_class(self) -> str:
        return "Treeview"


class DummyNotebook:
    def __init__(self) -> None:
        self._tabs = ("design", "project")
        self._selected = "design"

    def tabs(self) -> tuple[str, ...]:
        return self._tabs

    def tab(self, _tab: object, _key: str | None = None, **_kwargs: object) -> str:
        return "设计"

    def select(self, tab: object | None = None) -> str:
        if tab is not None:
            self._selected = str(tab)
        return self._selected


class DummyStatus:
    def __init__(self) -> None:
        self._text = "就绪"

    def configure(self, **kwargs: object) -> None:
        if "text" in kwargs:
            self._text = str(kwargs["text"])

    def cget(self, key: str) -> str:
        return self._text if key == "text" else ""
