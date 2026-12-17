#!/usr/bin/env python3
"""Structured C source writer for generated LVGL files."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
from dataclasses import dataclass, field


@dataclass
class CWriter:
    indent_unit: str = "    "
    _lines: list[str] = field(default_factory=list)
    _indent_level: int = 0
    _indent_prefix: str = ""

    @property
    def _indent(self) -> int:
        return self._indent_level

    @_indent.setter
    def _indent(self, value: int) -> None:
        level = max(0, int(value))
        self._indent_level = level
        self._indent_prefix = self.indent_unit * level

    def line(self, text: str = "") -> None:
        if text:
            self._lines.append(f"{self._indent_prefix}{text}")
        else:
            self._lines.append("")

    def blank(self) -> None:
        if self._lines and self._lines[-1] != "":
            self._lines.append("")

    def comment(self, text: str) -> None:
        self.line(f"/* {text} */")

    def section(self, title: str) -> None:
        self.blank()
        self.line(f"/* --- {title} --- */")

    def source_marker(self, dsl_path: str, *, entity: str, object_id: str) -> None:
        """写入机器可读定位标记，供 DSL→C source map 精确记录代码区段。"""
        # Fast path for standard ASCII identifiers/paths without quotes/backslashes/comment-close.
        if (
            '"' not in dsl_path and "\\" not in dsl_path and "*/" not in dsl_path
            and '"' not in object_id and "\\" not in object_id and "*/" not in object_id
            and '"' not in entity and "\\" not in entity and "*/" not in entity
        ):
            payload = f'{{"dsl_path":"{dsl_path}","entity":"{entity}","object_id":"{object_id}"}}'
        else:
            payload = json.dumps(
                {"dsl_path": dsl_path, "entity": entity, "object_id": object_id},
                ensure_ascii=False,
                separators=(",", ":"),
            ).replace("*/", "* /")
        self._lines.append(f"{self._indent_prefix}/* @ui-source {payload} */")

    def begin_block(self, header: str) -> None:
        self._lines.append(f"{self._indent_prefix}{header} {{")
        self._indent = self._indent_level + 1

    def end_block(self, suffix: str = "") -> None:
        self._indent = self._indent_level - 1
        self._lines.append(f"{self._indent_prefix}}}{suffix}")

    @contextmanager
    def block(self, header: str, *, suffix: str = "") -> Iterator[None]:
        """Open a braced C block and always close it with matching indentation."""
        self.begin_block(header)
        try:
            yield
        finally:
            self.end_block(suffix)

    def include_sys(self, name: str) -> None:
        self.line(f"#include <{name}>")

    def include_local(self, name: str) -> None:
        self.line(f'#include "{name}"')

    def directive(self, text: str) -> None:
        """A preprocessor line, always at column 0."""
        self._lines.append(text)

    def mark(self) -> int:
        """Position of the next line, for a line decided once later output is known."""
        return len(self._lines)

    def insert_line(self, index: int, text: str) -> None:
        self._lines.insert(index, text)

    def mentions(self, needle: str, *, since: int = 0) -> bool:
        return any(needle in line for line in self._lines[since:])

    def begin_cpp_guard(self) -> None:
        self.blank()
        self.line("#ifdef __cplusplus")
        self.line('extern "C" {')
        self.line("#endif")
        self.blank()

    def end_cpp_guard(self) -> None:
        self.blank()
        self.line("#ifdef __cplusplus")
        self.line("}")
        self.line("#endif")

    @contextmanager
    def cpp_guard(self) -> Iterator[None]:
        self.begin_cpp_guard()
        try:
            yield
        finally:
            self.end_cpp_guard()

    def text(self) -> str:
        body = "\n".join(self._lines)
        if body and not body.endswith("\n"):
            body += "\n"
        return body
