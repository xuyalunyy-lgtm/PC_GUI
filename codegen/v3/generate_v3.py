#!/usr/bin/env python3
"""Generator API v3 orchestration (opt-in via generator_api_version=3)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from codegen.build_layout import DeviceBuild, device_build, emit_cmake
from codegen.preview_hooks import LivePreview
from codegen.cwriter import CWriter
from codegen.i18n import LocaleCatalog
from codegen.motion import motion_header, uses_motion
from codegen.device_requirements import compile_checks
from codegen.pipeline import (
    DeliveryCollector,
    materialize_generation_assets,
    prepare_generation_target,
)
from domain.data_contract import binding_priority, ownership_priority
from codegen.v3.ir import ProjectIR
from codegen.v3.lower import lower_project
from codegen.v3.page_cache import PageCache, fingerprint
from codegen.v3.emitters.pages import emit_page_files
from codegen.v3.emitters.router import emit_router_files
from codegen.v3.emitters.styles import build_style_pool_plan, emit_style_files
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
from infrastructure.project_assets import ProjectAssets


_page_sources = PageCache()
_delivery_preview = PageCache(8)


def emit_common_header() -> str:
    w = CWriter()
    w.comment("Shared generated UI types (Generator API v3)")
    w.line("#pragma once")
    w.line("typedef struct ui_router_t ui_router_t;")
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
    with w.cpp_guard():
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


def emit_manifest(
    project: ProjectIR,
    generated_rel: list[str],
    *,
    preview_program: dict | None = None,
    preview_ops: int | None = None,
    lvgl_release: str | None = None,
    device: dict | None = None,
    build: DeviceBuild | None = None,
    resources_records: tuple | None = None,
    context_budget: dict[str, Any] | None = None,
) -> str:
    from codegen.binding_emit import binding_keys
    from codegen.v3.emitters._util import collect_bindings, page_prefix
    from codegen.v3.resources import collect_resources, estimate_context_bytes

    bindings: dict[str, Any] = {}
    points_by_id = {point.point_id: point for point in project.data_points}
    for page in project.pages:
        keys = binding_keys(page_prefix(page), collect_bindings(page), f"页面 {page.name}")
        # Preserve the four original groups on pages with no bindings.
        bindings[page.name] = {kind: values for kind, values in keys.items()
                               if values or kind in {"text", "value", "checked", "visible"}}
    resources = [
        {
            "kind": item.kind,
            "key": item.key,
            "source_path": item.source_path,
            "symbol": item.symbol,
            "digest": item.digest,
            "users": list(item.users),
        }
        for item in (resources_records if resources_records is not None else collect_resources(project))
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
        "context_budget": context_budget if context_budget is not None else estimate_context_bytes(project),
        "warnings": list(project.warnings),
        "wasm_preview": {
            "status": "emitter_ready",
            "protocol_version": 1,
            "program_ops": len((preview_program or {}).get("ops") or []) if preview_ops is None else preview_ops,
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
    with w.cpp_guard():
        pass
    return w.text()


def generate_v3(
    spec: dict[str, Any],
    out: Path,
    *,
    preserve_user: bool = True,
    live_preview: LivePreview = False,
    embed_lvgl_font: bool = False,
    api_version: int = 3,
    resources: ProjectAssets | None = None,
    per_size_fonts: bool = True,
) -> list[Path]:
    out = Path(out)
    prep = prepare_generation_target(
        spec,
        api_version=api_version,
        out=out,
        embed_lvgl_font=embed_lvgl_font,
        resources=resources,
        validate_v2_spec=False,
    )
    project_dict = prep.display_spec
    device = prep.device
    embed_lvgl_font = prep.embed_lvgl_font
    ir = lower_project(project_dict, generator_api_version=api_version)
    # The CLI can upgrade a v1 export directly to either typed API.
    if out.exists():
        from codegen.generate_v2 import export_legacy_slots
        export_legacy_slots(out)
    dependency_paths, font_sources = materialize_generation_assets(
        prep,
        out,
        lvgl_version=ir.lvgl_version,
        per_size_fonts=per_size_fonts,
        live_preview=live_preview,
    )

    delivery = DeliveryCollector(out, dependency_paths)
    style_plan = build_style_pool_plan(*ir.pages, *ir.components, embed_font=embed_lvgl_font,
                                       default_font_size=ir.default_font_size,
                                       named_fonts=frozenset(ir.named_font_ids))
    style_h, style_c = emit_style_files(style_plan, embed_font=embed_lvgl_font)
    delivery.write("ui_styles.h", style_h)
    delivery.write("ui_styles.c", style_c, cache_text=True)
    catalog = LocaleCatalog(project_dict) if ir.translations else None
    if catalog:
        catalog.emit(delivery)
        delivery.write_json("ui_strings.json", project_dict["translations"])

    common = emit_common_header()
    if uses_motion(project_dict):
        delivery.write("ui_motion.h", motion_header())
        common += '\n#include "ui_motion.h"\n'
    delivery.write("ui_common.h", common)
    delivery.write("ui_hooks.h", emit_hooks_header(ir))
    delivery.write("ui_generated.h", emit_ui_generated_header(ir))
    delivery.write("data/ui_data_port.h", emit_data_port_header(api_version=api_version))
    delivery.write("data/ui_data_bindings.h", emit_data_bindings_header(ir))
    delivery.write("data/ui_data_bindings.c", emit_data_bindings_source(ir))
    mock_h, mock_c = emit_mock_data_port(ir)
    delivery.write("test_support/ui_mock_data_port.h", mock_h)
    delivery.write("test_support/ui_mock_data_port.c", mock_c)
    vectors = data_test_vectors(ir)
    if project_dict.get("data_presets"):
        vectors["data_presets"] = project_dict["data_presets"]
    delivery.write_json("test_support/ui_data_test_vectors.json", vectors)
    scenario_h, scenario_c = emit_scenario_runner()
    delivery.write("test_support/ui_scenario_runner.h", scenario_h)
    delivery.write("test_support/ui_scenario_runner.c", scenario_c)
    delivery.write("test_support/scenario_to_c.py", scenario_converter_script())

    # A page references content-addressed style symbols; adding the first (or removing
    # the last) pooled style changes its includes. Locale token collisions are global.
    shared = fingerprint({key: value for key, value in project_dict.items() if key != "pages"})
    symbols = fingerprint([catalog.strings, catalog.tabs]) if catalog else None
    shared_key = (api_version, shared, symbols, bool(style_plan.pools), live_preview, embed_lvgl_font)
    page_keys = {}
    for page, raw_page in zip(ir.pages, project_dict["pages"]):
        key = (page.dsl_path, fingerprint(raw_page), shared_key)
        page_keys[page.name] = key
        header, source = _page_sources.get_or_build(key, lambda: emit_page_files(
            ir, page, live_preview=live_preview, embed_font=embed_lvgl_font, pool_plan=style_plan, catalog=catalog))
        delivery.write(f"pages/ui_page_{page.name}.h", header)
        delivery.write(f"pages/ui_page_{page.name}.c", source, cache_text=True)

    for component in ir.components:
        header, source = emit_component_files(ir, component, embed_font=embed_lvgl_font, pool_plan=style_plan,
                                              catalog=catalog, live_preview=live_preview)
        delivery.write(f"components/ui_component_{component.name}.h", header)
        delivery.write(f"components/ui_component_{component.name}.c", source, cache_text=True)

    from codegen.presentation import runtime_headers
    runtime_headers(delivery, ir)
    rh, rc = emit_router_files(ir, embed_font=embed_lvgl_font)
    delivery.write("router/ui_router.h", rh)
    delivery.write("lv_conf_ui_requirements.h", "#pragma once\n" + compile_checks(device))
    timeline_impl = "#define UI_TIMELINE_IMPLEMENTATION\n" if any(p.timelines for p in ir.pages) else ""
    delivery.write("router/ui_router.c", timeline_impl + '#include "lv_conf_ui_requirements.h"\n' + rc)

    hook_h, hook_c = emit_user_hooks_stub()
    port_h, port_c = emit_device_port_stub()
    compat_h, compat_c = emit_v2_compat_adapter()
    delivery.write_user(
        {
            "user/ui_user_hooks.h": hook_h,
            "user/ui_user_hooks.c": hook_c,
            "user/ui_device_data_port.h": port_h,
            "user/ui_device_data_port.c": port_c,
            "user/ui_data_port_v2_compat.h": compat_h,
            "user/ui_data_port_v2_compat.c": compat_c,
        },
        preserve=preserve_user,
    )

    build = device_build(ir, font_sources)
    delivery.write("CMakeLists.txt", build.cmake(ir.project))
    from codegen.v3.quality import write_quality_artifacts
    from codegen.v3.resources import collect_resources, estimate_context_bytes, write_migration_report
    from codegen.v3.preview_program import emit_preview_program

    resources_records = collect_resources(ir)
    context_budget = estimate_context_bytes(ir)
    delivery.paths.append(
        write_migration_report(
            out / "user" / "v2_to_v3_migration_report.json",
            ir,
            resources_records=resources_records,
            context_budget=context_budget,
        )
    )
    def build_preview():
        program = emit_preview_program(ir)
        return program.to_json(), len(program.ops)

    preview_text, op_count = _delivery_preview.get_or_build(
        (page_keys[ir.initial_page], tuple(page_keys), ir.theme_slots), build_preview)
    delivery.write("preview/preview_program.json", preview_text)
    quality_paths = write_quality_artifacts(
        out,
        ir,
        sorted(set(delivery.paths).union(delivery.user_paths)),
        resources=prep.resources,
        source_texts=delivery.source_texts,
        resources_records=resources_records,
        context_budget=context_budget,
        style_budget=style_plan.budget(ir),
    )
    delivery.paths.extend(quality_paths)
    generated_rel = delivery.inventory()
    delivery.cleanup_stale(
        keep_rel=generated_rel,
        keep_pages={f"ui_page_{page.name}" for page in ir.pages},
        keep_components={f"ui_component_{component.name}" for component in ir.components},
    )
    manifest = emit_manifest(
        ir,
        generated_rel,
        preview_ops=op_count,
        device=device,
        build=build,
        resources_records=resources_records,
        context_budget=context_budget,
    )
    delivery.write("ui_manifest.json", manifest)
    return delivery.paths
