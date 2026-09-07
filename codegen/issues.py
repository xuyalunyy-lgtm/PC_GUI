#!/usr/bin/env python3
"""Structured generation / validation issues for GUI + logs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class GenerationIssue:
    level: Literal["error", "warning", "info"]
    stage: str
    code: str
    message: str
    dsl_path: str = ""
    page_id: str = ""
    widget_id: str = ""
    property: str = ""
    revision: int = 0
    short_zh: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def gui_text(self) -> str:
        return self.short_zh or self.message

    def dedupe_key(self) -> tuple[Any, ...]:
        return (self.level, self.stage, self.code, self.dsl_path, self.page_id, self.widget_id, self.property, self.message)
