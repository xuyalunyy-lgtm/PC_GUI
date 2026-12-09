#!/usr/bin/env python3
"""Unified C identifier registry for generated LVGL sources."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


C_RESERVED = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline",
    "int", "long", "register", "restrict", "return", "short", "signed", "sizeof",
    "static", "struct", "switch", "typedef", "union", "unsigned", "void",
    "volatile", "while", "_Alignas", "_Alignof", "_Atomic", "_Bool", "_Complex",
    "_Generic", "_Imaginary", "_Noreturn", "_Static_assert", "_Thread_local",
    "bool", "true", "false", "nullptr",
    "root", "page", "view", "router", "parent", "group", "event", "index",
    "value", "key", "e", "hooks", "user_data",
})


def enum_token(prefix: str, key: str) -> str:
    """Build an uppercase C enum identifier from a prefix and arbitrary DSL key."""
    token = re.sub(r"[^A-Za-z0-9]+", "_", str(key)).strip("_").upper() or "VALUE"
    return f"{prefix}_{token}"


@dataclass
class NameConflict(Exception):
    left_id: str
    right_id: str
    c_name: str
    left_path: str
    right_path: str

    def __str__(self) -> str:
        return (
            f"C identifier conflict '{self.c_name}' between "
            f"{self.left_id} ({self.left_path}) and {self.right_id} ({self.right_path}); "
            f"rename one of the DSL ids"
        )


@dataclass
class CNameRegistry:
    _taken: dict[str, tuple[str, str]] = field(default_factory=dict)

    def sanitize(self, raw: str) -> str:
        ident = str(raw or "widget")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ident):
            ident = "w_" + re.sub(r"[^A-Za-z0-9_]", "_", ident)
            ident = re.sub(r"_+", "_", ident).strip("_") or "widget"
            if ident[0].isdigit():
                ident = "w_" + ident
        if ident in C_RESERVED:
            ident = ident + "_widget"
        return ident

    def register(self, preferred: str, *, owner_id: str, dsl_path: str) -> str:
        base = self.sanitize(preferred)
        candidate = base
        n = 2
        while candidate in self._taken:
            existing_id, existing_path = self._taken[candidate]
            if existing_id == owner_id and existing_path == dsl_path:
                return candidate
            if existing_id != owner_id:
                # Try suffix before failing hard when preferred was already mangled.
                candidate = f"{base}_{n}"
                n += 1
                if n > 1000:
                    raise NameConflict(existing_id, owner_id, base, existing_path, dsl_path)
                continue
            return candidate
        self._taken[candidate] = (owner_id, dsl_path)
        return candidate

    def must_register(self, preferred: str, *, owner_id: str, dsl_path: str) -> str:
        base = self.sanitize(preferred)
        if base in self._taken:
            existing_id, existing_path = self._taken[base]
            if existing_id != owner_id or existing_path != dsl_path:
                raise NameConflict(existing_id, owner_id, base, existing_path, dsl_path)
            return base
        return self.register(preferred, owner_id=owner_id, dsl_path=dsl_path)
