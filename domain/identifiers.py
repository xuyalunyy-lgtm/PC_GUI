"""Stable mapping between user-facing widget IDs and C identifiers."""
from __future__ import annotations

import re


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
