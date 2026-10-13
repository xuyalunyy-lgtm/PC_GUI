"""Supported generator API identifiers, independent of project normalization."""
from __future__ import annotations


def parse_api_version(value: int | str) -> int:
    text = str(value).strip().lower()
    if text.startswith("v"):
        text = text[1:]
    if text not in {"1", "2", "3", "4"}:
        raise ValueError("generator_api_version must be 1, 2, 3 or 4")
    return int(text)
