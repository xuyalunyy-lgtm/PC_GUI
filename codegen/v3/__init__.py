#!/usr/bin/env python3
"""Generator API v3 package (typed IR + capability registry; not default emit path yet)."""

from codegen.v3.capability import DEFAULT_REGISTRY, WidgetCapability, WidgetCapabilityRegistry
from codegen.v3.generate_v3 import generate_v3
from codegen.v3.ir import ComponentIR, EventIR, PageIR, ProjectIR, WidgetIR
from codegen.v3.lower import lower_project, parse_size
from codegen.v3.preview_program import emit_preview_program

__all__ = [
    "DEFAULT_REGISTRY",
    "WidgetCapability",
    "WidgetCapabilityRegistry",
    "ComponentIR",
    "EventIR",
    "PageIR",
    "ProjectIR",
    "WidgetIR",
    "emit_preview_program",
    "generate_v3",
    "lower_project",
    "parse_size",
]
