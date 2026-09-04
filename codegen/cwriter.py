#!/usr/bin/env python3
"""Structured C source writer for generated LVGL files."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CWriter:
    indent_unit: str = "    "
    _lines: list[str] = field(default_factory=list)
    _indent: int = 0

    def line(self, text: str = "") -> None:
        if text:
            self._lines.append(f"{self.indent_unit * self._indent}{text}")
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

    def begin_block(self, header: str) -> None:
        self.line(f"{header} {{")
        self._indent += 1

    def end_block(self, suffix: str = "") -> None:
        self._indent = max(0, self._indent - 1)
        self.line(f"}}{suffix}")

    def include_sys(self, name: str) -> None:
        self.line(f"#include <{name}>")

    def include_local(self, name: str) -> None:
        self.line(f'#include "{name}"')

    def text(self) -> str:
        body = "\n".join(self._lines)
        if body and not body.endswith("\n"):
            body += "\n"
        return body
