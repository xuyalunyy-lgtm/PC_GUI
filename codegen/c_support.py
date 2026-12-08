"""Shared generated-code markers and UTF-8 C string encoding."""
from __future__ import annotations


BEGIN = "/* --- GUI GENERATED CODE BEGIN: DO NOT TOUCH --- */"


END = "/* --- GUI GENERATED CODE END --- */"


def c_utf8_string(value: str) -> str:
    """Return a C string literal with explicit UTF-8 bytes for LVGL.

    Hex escapes must be terminated before a following hex digit, otherwise
    ``"\\xA5" + "1234"`` becomes ``\\xA51234`` and fails to compile.
    """
    value = str(value)
    if value.isascii() and value.isprintable() and '"' not in value and "\\" not in value:
        return '"' + value + '"'
    encoded = value.encode("utf-8")
    parts: list[str] = []
    after_hex = False
    hex_digits = set("0123456789abcdefABCDEF")
    for byte in encoded:
        if 0x20 <= byte <= 0x7E and byte not in (0x22, 0x5C):
            ch = chr(byte)
            if after_hex and ch in hex_digits:
                parts.append('""')
            parts.append(ch)
            after_hex = False
        elif byte == 0x22:
            parts.append('\\"')
            after_hex = False
        elif byte == 0x5C:
            parts.append('\\\\')
            after_hex = False
        elif byte == 0x0A:
            parts.append('\\n')
            after_hex = False
        elif byte == 0x0D:
            parts.append('\\r')
            after_hex = False
        elif byte == 0x09:
            parts.append('\\t')
            after_hex = False
        else:
            parts.append(f"\\x{byte:02X}")
            after_hex = True
    return '"' + "".join(parts) + '"'
