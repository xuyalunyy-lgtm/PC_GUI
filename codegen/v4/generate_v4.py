"""Generator API v4.

The v4 data boundary reuses the proven v3 LVGL emitters while changing the
binding lowering contract: UI endpoint keys are stable and device point IDs
live only in the generated binding table.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from codegen.v3.generate_v3 import generate_v3
from codegen.preview_hooks import LivePreview
from domain.data_contract import migrate_project_to_v2
from infrastructure.project_assets import ProjectAssets


def generate_v4(
    spec: dict[str, Any],
    out: Path,
    *,
    preserve_user: bool = True,
    live_preview: LivePreview = False,
    embed_lvgl_font: bool = False,
    resources: ProjectAssets | None = None,
    per_size_fonts: bool = True,
) -> list[Path]:
    # Keep the v4 boundary strict: old component-level point bindings are
    # normalized into public ports and per-instance wires on a private copy,
    # so generated page/component modules never regain device-point coupling.
    spec = migrate_project_to_v2(spec)
    return generate_v3(
        spec,
        out,
        preserve_user=preserve_user,
        live_preview=live_preview,
        embed_lvgl_font=embed_lvgl_font,
        api_version=4,
        resources=resources,
        per_size_fonts=per_size_fonts,
    )
