"""Stable mapping between user-facing widget IDs and C identifiers."""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath


# C11/C23 keywords (with the GNU ``asm``/``typeof``) and the standard macros a
# generated header can meet in a firmware build (<stddef.h>, <stdbool.h>,
# <stdio.h>, <errno.h>; newlib defines stdin/stdout/stderr as expressions).
# No generated declaration may spell one of these.
C_KEYWORDS = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline",
    "int", "long", "register", "restrict", "return", "short", "signed", "sizeof",
    "static", "struct", "switch", "typedef", "union", "unsigned", "void",
    "volatile", "while", "_Alignas", "_Alignof", "_Atomic", "_Bool", "_Complex",
    "_Generic", "_Imaginary", "_Noreturn", "_Static_assert", "_Thread_local",
    "alignas", "alignof", "bool", "constexpr", "false", "nullptr", "static_assert",
    "thread_local", "true", "typeof", "typeof_unqual", "_BitInt", "_Decimal32",
    "_Decimal64", "_Decimal128", "asm",
    "NULL", "EOF", "stdin", "stdout", "stderr", "errno",
})

# Additional C++17 keywords, including the alternative operator spellings.
# Contextual identifiers such as final and override remain valid field names.
CPP_KEYWORDS = frozenset({
    "and", "and_eq", "bitand", "bitor", "catch", "char16_t", "char32_t",
    "class", "compl", "const_cast", "decltype", "delete", "dynamic_cast",
    "explicit", "export", "friend", "mutable", "namespace", "new", "noexcept",
    "not", "not_eq", "operator", "or", "or_eq", "private", "protected", "public",
    "reinterpret_cast", "static_cast", "template", "this", "throw", "try",
    "typeid", "typename", "using", "virtual", "wchar_t", "xor", "xor_eq",
})

# Names the generated code declares itself next to widget fields: parameters,
# locals and page/router members.
GENERATOR_NAMES = frozenset({
    "root", "page", "view", "router", "parent", "group", "event", "index",
    "value", "key", "e", "hooks", "user_data",
})

# The one reserved-identifier list.  Code generation renames a widget id found
# here (``c_ident`` and ``codegen.names.CNameRegistry``); the validator rejects
# page, callback and component property names that are keywords, because
# those are emitted as written.
C_RESERVED_IDENTIFIERS = C_KEYWORDS | CPP_KEYWORDS | GENERATOR_NAMES

# Members every generated page hooks struct declares beside the callbacks.
PAGE_HOOK_MEMBERS = frozenset({"on_lifecycle"})


def reserved_name_problem(name: str, kind: str) -> str | None:
    """Why ``name`` cannot be used as a page, callback or component property name."""
    if name in C_KEYWORDS:
        return f"{kind} '{name}' is a C keyword or standard macro and cannot be used in the generated code; rename it"
    if name in CPP_KEYWORDS:
        return f"{kind} '{name}' is a C++ keyword and cannot be used in the generated headers; rename it"
    if kind == "callback" and name in PAGE_HOOK_MEMBERS:
        return f"callback '{name}' collides with the generated page hook of the same name; rename it"
    return None


_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NON_IDENT_RE = re.compile(r"[^A-Za-z0-9_]")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


def c_ident(name: str) -> str:
    ident = str(name or "widget")
    if not _IDENT_RE.fullmatch(ident):
        ident = "w_" + _NON_IDENT_RE.sub("_", ident)
        ident = _MULTI_UNDERSCORE_RE.sub("_", ident).strip("_") or "widget"
        if ident[0].isdigit():
            ident = "w_" + ident
    if ident in C_RESERVED_IDENTIFIERS:
        return ident + "_widget"
    return ident


def image_symbol(asset: str | Path) -> str:
    """Keep the historical basename-derived symbol independent of host separators."""
    stem = PurePosixPath(str(asset).replace("\\", "/")).stem
    return "ui_img_" + _NON_IDENT_RE.sub("_", stem)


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
