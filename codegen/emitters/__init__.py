#!/usr/bin/env python3
"""Emitter package: re-export generate_v2 emitters for structured imports."""
from codegen.generate_v2 import (
    emit_cmake,
    emit_component_files,
    emit_hooks_header,
    emit_manifest,
    emit_page_files,
    emit_router_files,
    emit_ui_generated_header,
    emit_user_hooks_stub,
)

__all__ = [
    "emit_cmake",
    "emit_component_files",
    "emit_hooks_header",
    "emit_manifest",
    "emit_page_files",
    "emit_router_files",
    "emit_ui_generated_header",
    "emit_user_hooks_stub",
]
