#!/usr/bin/env python3
"""Generator API v3 orchestration (opt-in via generator_api_version=3)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from codegen.build_layout import DeviceBuild, delivery_files, device_build, emit_cmake
from codegen.cwriter import CWriter
from codegen.device_requirements import compile_checks, device_manifest
from data_contract import binding_priority, ownership_priority
from codegen.v3.ir import ProjectIR
from codegen.v3.lower import lower_project
from codegen.v3.emitters.pages import emit_page_files
from codegen.v3.emitters.router import emit_router_files
from codegen.v3.emitters.components import emit_component_files
from codegen.v3.emitters.data import (
    data_test_vectors,
    emit_data_bindings_header,
    emit_data_bindings_source,
    emit_data_port_header,
    emit_device_port_stub,
    emit_mock_data_port,
    emit_v2_compat_adapter,
)
from codegen.v3.emitters.scenario import emit_scenario_runner, scenario_converter_script
from infrastructure.assets import materialize_dependencies
from domain.project import normalize_project, validate_project
from infrastructure.project_assets import ProjectAssets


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


def emit_manifest(project: ProjectIR, generated_rel: list[str], *, preview_program: dict | None = None,
                  lvgl_release: str | None = None, device: dict | None = None, build: DeviceBuild | None = None) -> str:
    from codegen.v3.emitters._util import enum_token, page_prefix
    from codegen.v3.resources import collect_resources, estimate_context_bytes

    bindings: dict[str, Any] = {}
    points_by_id = {point.point_id: point for point in project.data_points}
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
    # The canonical expanded graph is the manifest's source of truth.  The
    # old implementation keyed ownership by ``BindingRef.key``; API v4 uses a
    # stable UI endpoint key there (``widget__property``), so that silently
    # reported every route as external.  Reading the graph keeps point IDs and
    # component instance paths correct without exposing Router internals.
    data_routes = []
    for route in project.binding_routes:
        point_id = str(route.get("point") or "")
        point = points_by_id.get(point_id)
        mode = str(route.get("mode") or "read")
        priority = "data" if mode == "read" else ("session" if mode == "write" else ownership_priority(point.ownership if point else "external"))
        data_routes.append({
            "route_id": route.get("route_id") or route.get("target"),
            "page": route.get("page") or "",
            "instance_path": route.get("instance_path") or "",
            "widget": route.get("widget_id") or "",
            "effective_widget_id": route.get("effective_widget_id") or route.get("widget_id") or "",
            "property": route.get("property") or "",
            "target": route.get("target") or "",
            "point": point_id,
            "port": route.get("port") or None,
            "mode": mode,
            "transform": route.get("transform") or {"read": [], "write": []},
            "priority": priority,
            "legacy": route.get("source") == "component_legacy",
            "source": route.get("source") or "",
            "component": route.get("component") or None,
        })
    payload = {
        "generator_api_version": project.generator_api_version,
        "project": project.project,
        "framework": project.framework,
        "lvgl_version": project.lvgl_version,
        **({"lvgl_release": lvgl_release} if lvgl_release else {}),
        **(device or {}),
        "lvgl_version_range": [project.lvgl_version, "9.5.x"],
        "screen": {"width": project.screen_width, "height": project.screen_height},
        "initial_page": project.initial_page,
        "pages": [page.name for page in project.pages],
        "components": [component.name for component in project.components],
        "generated_files": generated_rel,
        "build": (build or device_build(project)).manifest(),
        "bindings": bindings,
        "data_contract": {
            "version": 2 if project.generator_api_version >= 4 else 1,
            "runtime": {
                "string_capacity": project.string_capacity,
                "event_queue_capacity": project.event_queue_capacity,
                "command_queue_capacity": project.command_queue_capacity,
            },
            "points": [
                {
                    "id": point.point_id,
                    "type": point.value_type,
                    "access": point.access,
                    "update": point.update,
                    "ownership": point.ownership,
                    "priority": ownership_priority(point.ownership),
                    "default": point.default,
                    "unit": point.unit,
                    "description": point.description,
                    "declared": point.declared,
                    "subscription": point.subscription,
                    "interval_ms": point.interval_ms,
                }
                for point in project.data_points
            ],
            "routes": data_routes,
            "expanded_routes": list(project.binding_routes),
            "commands": list(project.commands),
            "component_ports": [
                {"component": component.name, "ports": [dict(port) for port in component.data_ports]}
                for component in project.components if component.data_ports
            ],
        },
        "resources": resources,
        "context_budget": estimate_context_bytes(project),
        "warnings": list(project.warnings),
        "wasm_preview": {
            "status": "emitter_ready",
            "protocol_version": 1,
            "program_ops": len((preview_program or {}).get("ops") or []),
            "editor_only": True,
            "not_a_delivery_dependency": True,
        },
        "delivery": {
            "runtime_dependencies": ["lvgl"],
            "simulator_dependency": False,
            "device_port": "user/ui_device_data_port.c",
            "test_vectors": "test_support/ui_data_test_vectors.json",
        },
        "input": {"requires_driver": False},
        "languages": [locale for locale, _ in project.translations],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def emit_ui_generated_header(project: ProjectIR) -> str:
    w = CWriter()
    w.comment("Unified generated UI entry (v3)")
    w.line("#pragma once")
    w.include_local("ui_common.h")
    w.include_local("ui_hooks.h")
    w.include_local("data/ui_data_bindings.h")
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
    api_version: int = 3,
    resources: ProjectAssets | None = None,
) -> list[Path]:
    project_dict = normalize_project(spec)
    validate_project(project_dict)
    from domain.lvgl_targets import project_target
    target = project_target(project_dict)
    if api_version > target.max_generator_api:
        raise ValueError(f"LVGL {target.release} 尚不支持生成器 API v{api_version}")
    from domain.display_profile import project_for_display
    package_fonts = bool(project_dict.get("display_target") or project_dict.get("lvgl_release"))
    embed_lvgl_font = embed_lvgl_font or package_fonts
    design = project_dict
    project_dict = project_for_display(design)
    device = device_manifest(design, project_dict)
    if api_version not in {3, 4}:
        raise ValueError("Generator API must be v3 or v4")
    ir = lower_project(project_dict, generator_api_version=api_version)
    project_dict["lvgl_version"] = ir.lvgl_version
    out = Path(out)
    resources = resources or ProjectAssets()
    dependency_paths = materialize_dependencies(project_dict, out, resources=resources)
    font_sources = []
    if package_fonts:
        from lvgl_simulator import materialize_display_fonts
        fonts = materialize_display_fonts(project_dict, out)
        dependency_paths.extend(fonts)
        font_sources = [p.relative_to(out).as_posix() for p in fonts if p.suffix == ".c"]
    out.mkdir(parents=True, exist_ok=True)

    paths: list[Path] = list(dependency_paths)

    paths.append(_write(out / "ui_common.h", emit_common_header()))
    paths.append(_write(out / "ui_hooks.h", emit_hooks_header(ir)))
    paths.append(_write(out / "ui_generated.h", emit_ui_generated_header(ir)))
    paths.append(_write(out / "data" / "ui_data_port.h", emit_data_port_header(api_version=api_version)))
    compat_header, compat_source = emit_v2_compat_adapter()
    paths.append(_write(out / "user" / "ui_data_port_v2_compat.h", compat_header))
    paths.append(_write(out / "user" / "ui_data_port_v2_compat.c", compat_source))
    paths.append(_write(out / "data" / "ui_data_bindings.h", emit_data_bindings_header(ir)))
    paths.append(_write(out / "data" / "ui_data_bindings.c", emit_data_bindings_source(ir)))
    mock_h, mock_c = emit_mock_data_port(ir)
    paths.append(_write(out / "test_support" / "ui_mock_data_port.h", mock_h))
    paths.append(_write(out / "test_support" / "ui_mock_data_port.c", mock_c))
    paths.append(_write(
        out / "test_support" / "ui_data_test_vectors.json",
        json.dumps(data_test_vectors(ir), ensure_ascii=False, indent=2) + "\n",
    ))
    scenario_h, scenario_c = emit_scenario_runner()
    paths.append(_write(out / "test_support" / "ui_scenario_runner.h", scenario_h))
    paths.append(_write(out / "test_support" / "ui_scenario_runner.c", scenario_c))
    paths.append(_write(out / "test_support" / "scenario_to_c.py", scenario_converter_script()))

    for page in ir.pages:
        header, source = emit_page_files(ir, page, live_preview=live_preview, embed_font=embed_lvgl_font)
        rel_h = f"pages/ui_page_{page.name}.h"
        rel_c = f"pages/ui_page_{page.name}.c"
        paths.append(_write(out / rel_h, header))
        paths.append(_write(out / rel_c, source))

    for component in ir.components:
        header, source = emit_component_files(ir, component, embed_font=embed_lvgl_font)
        rel_h = f"components/ui_component_{component.name}.h"
        rel_c = f"components/ui_component_{component.name}.c"
        paths.append(_write(out / rel_h, header))
        paths.append(_write(out / rel_c, source))

    rh, rc = emit_router_files(ir)
    paths.append(_write(out / "router" / "ui_router.h", rh))
    paths.append(_write(out / "router" / "ui_router.c", compile_checks(device) + rc))

    user_h = out / "user" / "ui_user_hooks.h"
    user_c = out / "user" / "ui_user_hooks.c"
    if not (preserve_user and user_c.is_file()):
        uh, uc = emit_user_hooks_stub()
        paths.append(_write(user_h, uh))
        paths.append(_write(user_c, uc))

    device_h = out / "user" / "ui_device_data_port.h"
    device_c = out / "user" / "ui_device_data_port.c"
    if not (preserve_user and device_c.is_file()):
        dh, dc = emit_device_port_stub()
        paths.append(_write(device_h, dh))
        paths.append(_write(device_c, dc))
    elif not device_h.is_file():
        dh, _dc = emit_device_port_stub()
        paths.append(_write(device_h, dh))

    build = device_build(ir, font_sources)
    paths.append(_write(out / "CMakeLists.txt", build.cmake(ir.project)))
    from codegen.v3.quality import write_quality_artifacts
    from codegen.v3.resources import write_migration_report
    from codegen.v3.preview_program import write_preview_program
    paths.append(write_migration_report(out / "user" / "v2_to_v3_migration_report.json", ir))
    preview_path, preview_program = write_preview_program(out / "preview" / "preview_program.json", ir)
    paths.append(preview_path)
    quality_paths = write_quality_artifacts(out, ir, paths, resources=resources)
    paths.extend(quality_paths)
    generated_rel = delivery_files(out, paths, (user_h, user_c, device_h, device_c))
    manifest = emit_manifest(ir, generated_rel, preview_program=preview_program.to_dict(), device=device, build=build)
    paths.append(_write(out / "ui_manifest.json", manifest))
    return paths
