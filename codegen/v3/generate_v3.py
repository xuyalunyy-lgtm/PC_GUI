#!/usr/bin/env python3
"""Generator API v3 orchestration (opt-in via generator_api_version=3)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from codegen.cwriter import CWriter
from codegen.v3.ir import ProjectIR
from codegen.v3.lower import lower_project
from codegen.v3.emitters.pages import emit_page_files
from codegen.v3.emitters.router import emit_router_files
from codegen.v3.emitters.components import emit_component_files
from ui_productivity import materialize_dependencies, normalize_project, validate_project


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return path


def emit_common_header() -> str:
    w = CWriter()
    w.comment("Shared generated UI types (Generator API v3)")
    w.line("#pragma once")
    w.include_sys("stdint.h")
    w.include_sys("stdbool.h")
    w.blank()
    w.line("#ifndef UI_API")
    w.line("#if defined(_WIN32)")
    w.line("#define UI_API __declspec(dllexport)")
    w.line("#else")
    w.line("#define UI_API")
    w.line("#endif")
    w.line("#endif")
    w.blank()
    w.line("#ifdef __cplusplus")
    w.line('extern "C" {')
    w.line("#endif")
    w.blank()
    w.begin_block("typedef enum")
    w.line("UI_PAGE_LIFECYCLE_CREATE = 0,")
    w.line("UI_PAGE_LIFECYCLE_SHOW,")
    w.line("UI_PAGE_LIFECYCLE_HIDE,")
    w.line("UI_PAGE_LIFECYCLE_DESTROY")
    w.end_block(" ui_page_lifecycle_t;")
    w.blank()
    w.line("#ifdef __cplusplus")
    w.line("}")
    w.line("#endif")
    return w.text()


def emit_hooks_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Generated project hooks aggregation (v3)")
    w.line("#pragma once")
    for page in project.pages:
        w.include_local(f"ui_page_{page.name}.h")
    w.blank()
    w.begin_block("typedef struct ui_project_hooks_t")
    for page in project.pages:
        w.line(f"ui_page_{page.name}_hooks_t {page.name};")
    w.end_block(" ui_project_hooks_t;")
    w.blank()
    w.line("void ui_user_hooks_configure(ui_project_hooks_t *hooks);")
    return w.text()


def emit_user_hooks_stub() -> tuple[str, str]:
    header = """#pragma once
#include "ui_hooks.h"

#ifdef __cplusplus
extern "C" {
#endif

void ui_user_hooks_configure(ui_project_hooks_t *hooks);

#ifdef __cplusplus
}
#endif
"""
    source = """#include "ui_user_hooks.h"

void ui_user_hooks_configure(ui_project_hooks_t *hooks)
{
    if (!hooks) return;
    /* Bind page callbacks here. Regenerating the project will not overwrite this file. */
}
"""
    return header, source


def emit_manifest(project: ProjectIR, generated_rel: list[str], *, preview_program: dict | None = None) -> str:
    from codegen.v3.emitters._util import enum_token, page_prefix
    from codegen.v3.resources import collect_resources, estimate_context_bytes

    bindings: dict[str, Any] = {}
    for page in project.pages:
        page_map: dict[str, dict[str, str]] = {"text": {}, "value": {}, "checked": {}, "visible": {}}
        prefix = page_prefix(page)
        for widget in page.widgets:
            for binding in widget.bindings:
                kind = binding.kind.value
                if kind == "options":
                    kind = "text"
                if kind not in page_map:
                    continue
                page_map[kind][binding.key] = enum_token(f"{prefix}_{kind.upper()}", binding.key)
        bindings[page.name] = page_map
    resources = [
        {
            "kind": item.kind,
            "key": item.key,
            "source_path": item.source_path,
            "symbol": item.symbol,
            "digest": item.digest,
            "users": list(item.users),
        }
        for item in collect_resources(project)
    ]
    payload = {
        "generator_api_version": project.generator_api_version,
        "project": project.project,
        "framework": project.framework,
        "lvgl_version": project.lvgl_version,
        "lvgl_version_range": [project.lvgl_version, "9.5.x"],
        "screen": {"width": project.screen_width, "height": project.screen_height},
        "initial_page": project.initial_page,
        "pages": [page.name for page in project.pages],
        "components": [component.name for component in project.components],
        "generated_files": generated_rel,
        "bindings": bindings,
        "resources": resources,
        "context_budget": estimate_context_bytes(project),
        "warnings": list(project.warnings),
        "wasm_preview": {
            "status": "emitter_ready",
            "protocol_version": 1,
            "program_ops": len((preview_program or {}).get("ops") or []),
            "artifact": "preview_wasm/dist/lvgl_preview.js",
            "runtime_js": "preview_wasm/js/lvgl_preview_runtime.js",
        },
        "input": {"requires_driver": False},
        "languages": [locale for locale, _ in project.translations],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def emit_cmake(project: ProjectIR) -> str:
    pages = "\n    ".join(f"pages/ui_page_{page.name}.c" for page in project.pages)
    components = "\n    ".join(f"components/ui_component_{component.name}.c" for component in project.components)
    return f'''cmake_minimum_required(VERSION 3.20)
project({project.project} C)

# Portable LVGL UI package; Generator API v3.
add_library(ui_generated STATIC
    {pages}
    router/ui_router.c
    user/ui_user_hooks.c
    {components}
)
target_include_directories(ui_generated PUBLIC
    ${{CMAKE_CURRENT_SOURCE_DIR}}
    ${{CMAKE_CURRENT_SOURCE_DIR}}/pages
    ${{CMAKE_CURRENT_SOURCE_DIR}}/components
    ${{CMAKE_CURRENT_SOURCE_DIR}}/router
    ${{CMAKE_CURRENT_SOURCE_DIR}}/user
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
'''


def emit_ui_generated_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Unified generated UI entry (v3)")
    w.line("#pragma once")
    w.include_local("ui_common.h")
    w.include_local("ui_hooks.h")
    w.include_local("ui_router.h")
    for page in project.pages:
        w.include_local(f"ui_page_{page.name}.h")
    for component in project.components:
        w.include_local(f"ui_component_{component.name}.h")
    return w.text()


def generate_v3(
    spec: dict[str, Any],
    out: Path,
    *,
    preserve_user: bool = True,
    live_preview: bool = False,
    embed_lvgl_font: bool = False,
) -> list[Path]:
    project_dict = normalize_project(spec)
    validate_project(project_dict)
    ir = lower_project(project_dict, generator_api_version=3)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    materialize_dependencies(project_dict, out)

    paths: list[Path] = []
    generated_rel: list[str] = []

    paths.append(_write(out / "ui_common.h", emit_common_header()))
    paths.append(_write(out / "ui_hooks.h", emit_hooks_header(ir)))
    paths.append(_write(out / "ui_generated.h", emit_ui_generated_header(ir)))
    generated_rel.extend(["ui_common.h", "ui_hooks.h", "ui_generated.h"])

    for page in ir.pages:
        header, source = emit_page_files(ir, page, live_preview=live_preview, embed_font=embed_lvgl_font)
        rel_h = f"pages/ui_page_{page.name}.h"
        rel_c = f"pages/ui_page_{page.name}.c"
        paths.append(_write(out / rel_h, header))
        paths.append(_write(out / rel_c, source))
        generated_rel.extend([rel_h, rel_c])

    for component in ir.components:
        header, source = emit_component_files(ir, component)
        rel_h = f"components/ui_component_{component.name}.h"
        rel_c = f"components/ui_component_{component.name}.c"
        paths.append(_write(out / rel_h, header))
        paths.append(_write(out / rel_c, source))
        generated_rel.extend([rel_h, rel_c])

    rh, rc = emit_router_files(ir)
    paths.append(_write(out / "router" / "ui_router.h", rh))
    paths.append(_write(out / "router" / "ui_router.c", rc))
    generated_rel.extend(["router/ui_router.h", "router/ui_router.c"])

    user_h = out / "user" / "ui_user_hooks.h"
    user_c = out / "user" / "ui_user_hooks.c"
    if not (preserve_user and user_c.is_file()):
        uh, uc = emit_user_hooks_stub()
        paths.append(_write(user_h, uh))
        paths.append(_write(user_c, uc))
    generated_rel.extend(["user/ui_user_hooks.h", "user/ui_user_hooks.c"])

    paths.append(_write(out / "CMakeLists.txt", emit_cmake(ir)))
    from codegen.v3.quality import write_quality_artifacts
    from codegen.v3.resources import write_migration_report
    from codegen.v3.preview_program import write_preview_program
    paths.append(write_migration_report(out / "user" / "v2_to_v3_migration_report.json", ir))
    preview_path, preview_program = write_preview_program(out / "preview" / "preview_program.json", ir)
    paths.append(preview_path)
    image_dir = Path(__file__).resolve().parents[2] / "images"
    quality_paths = write_quality_artifacts(out, ir, paths, image_dir=image_dir)
    paths.extend(quality_paths)
    generated_rel.extend([
        "CMakeLists.txt",
        "user/v2_to_v3_migration_report.json",
        "preview/preview_program.json",
        "ui_warnings.json",
        "ui_budget_report.json",
        "ui_source_map.json",
        "ui_manifest.json",
    ])
    paths.append(_write(out / "ui_manifest.json", emit_manifest(ir, generated_rel, preview_program=preview_program.to_dict())))
    return paths
