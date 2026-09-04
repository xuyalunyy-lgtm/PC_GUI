#!/usr/bin/env python3
"""Codegen package for LVGL IR lowering and rendering."""

from codegen.ir import ProjectIR
from codegen.lower import lower_project
from codegen.names import CNameRegistry, NameConflict
from codegen.cwriter import CWriter

__all__ = [
    "ProjectIR",
    "lower_project",
    "CNameRegistry",
    "NameConflict",
    "CWriter",
]
