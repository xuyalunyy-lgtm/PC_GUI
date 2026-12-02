"""Stable mapping between user-facing widget IDs and C identifiers."""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath


C_RESERVED_IDENTIFIERS = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline",
    "int", "long", "register", "restrict", "return", "short", "signed", "sizeof",
    "static", "struct", "switch", "typedef", "union", "unsigned", "void",
    "volatile", "while", "_Alignas", "_Alignof", "_Atomic", "_Bool", "_Complex",
    "_Generic", "_Imaginary", "_Noreturn", "_Static_assert", "_Thread_local",
    "bool", "true", "false", "nullptr",
    "root", "page", "view", "router", "parent", "group", "event", "index",
    "value", "key", "e",
})


def c_ident(name: str) -> str:
    ident = str(name or "widget")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ident):
        ident = "w_" + re.sub(r"[^A-Za-z0-9_]", "_", ident)
        ident = re.sub(r"_+", "_", ident).strip("_") or "widget"
        if ident[0].isdigit():
            ident = "w_" + ident
    if ident in C_RESERVED_IDENTIFIERS:
        return ident + "_widget"
    return ident


def image_symbol(asset: str | Path) -> str:
    """Keep the historical basename-derived symbol independent of host separators."""
    stem = PurePosixPath(str(asset).replace("\\", "/")).stem
    return "ui_img_" + re.sub(r"[^A-Za-z0-9_]", "_", stem)


def image_safe_identifiers(names: Iterable[str], image_symbols: Iterable[str], *, reserved: Iterable[str] = ()) -> dict[str, str]:
    """Avoid collisions with external image symbols and names used by the creator."""
    assets = {name for symbol in image_symbols for name in (symbol, f"{symbol}_map")}
    assets.update(reserved)
    if not assets:
        return {}
    taken = set(names)
    collisions = sorted(taken & assets)
    taken.update(assets)
    replacements = {}
    for name in collisions:
        candidate = f"{name}_widget"
        suffix = 2
        while candidate in taken:
            candidate = f"{name}_widget_{suffix}"
            suffix += 1
        taken.add(candidate)
        replacements[name] = candidate
    return replacements
