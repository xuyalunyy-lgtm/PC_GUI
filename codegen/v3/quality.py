#!/usr/bin/env python3
"""V3 交付质量：警告分级、ROM/RAM 预算、DSL→C 行映射。"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from codegen.v3.enums import WidgetKind
from codegen.v3.ir import ProjectIR
from codegen.v3.resources import collect_resources, data_binding_layout, data_bindings_bytes, estimate_context_bytes
from infrastructure.assets import missing_image_message
from infrastructure.project_assets import ProjectAssets, normalize_asset_name


SEVERITY_BLOCKING = "blocking"
SEVERITY_DEGRADED = "degraded"
SEVERITY_ADVICE = "advice"


def build_warning_report(
    project: ProjectIR,
    *,
    resources: ProjectAssets | None = None,
    image_dir: Path | None = None,
    resources_records: tuple | None = None,
) -> dict[str, Any]:
    """结构化警告：阻断 / 降级 / 建议。"""
    items: list[dict[str, str]] = []
    for warning in project.warnings:
        items.append({
            "severity": SEVERITY_ADVICE,
            "code": "lower_warning",
            "message": warning,
            "dsl_path": "",
        })

    referenced_pages = {project.initial_page}
    for page in project.pages:
        for widget in page.widgets:
            for event in widget.events:
                payload = event.payload
                page_name = getattr(payload, "page", None)
                if page_name:
                    referenced_pages.add(str(page_name))

    for page in project.pages:
        if page.name not in referenced_pages and page.name != project.initial_page:
            items.append({
                "severity": SEVERITY_ADVICE,
                "code": "unreachable_page",
                "message": f"页面可能不可达: {page.name}",
                "dsl_path": f"/pages/{page.name}",
            })

    if resources is not None and image_dir is not None:
        raise TypeError("pass either resources or image_dir, not both")
    resources = resources or ProjectAssets(image_dir.absolute() if image_dir is not None else None)
    image_root = resources.image_dir
    records = resources_records if resources_records is not None else collect_resources(project)
    used_assets = {item.key for item in records if item.kind == "image"}
    if image_root is not None and image_root.is_dir():
        for path in sorted(image_root.rglob("*")):
            name = path.relative_to(image_root).as_posix()
            if path.is_file() and name not in used_assets:
                items.append({
                    "severity": SEVERITY_ADVICE,
                    "code": "unused_asset",
                    "message": f"未使用资源: images/{name}",
                    "dsl_path": f"/images/{name}",
                })
    missing = {name for name in used_assets if resources.resolve(name) is None}
    if missing:
        scopes = [(page.name, page.widgets) for page in project.pages]
        scopes.extend((f"component:{comp.name}", comp.widgets) for comp in project.components)
        for scope_name, widgets in scopes:
            for widget in widgets:
                if widget.kind != WidgetKind.IMAGE or not widget.asset:
                    continue
                name = normalize_asset_name(widget.asset)
                if name in missing:
                    items.append({
                        "severity": SEVERITY_DEGRADED,
                        "code": "missing_asset",
                        "message": missing_image_message(resources, scope_name, widget.object_id, name),
                        "dsl_path": f"{widget.dsl_path}/asset",
                    })

    font_sizes: dict[int, list[str]] = {}
    for page in project.pages:
        for widget in page.widgets:
            for prop in getattr(widget, "style_props", ()) or ():
                if getattr(prop, "name", None) == "font_size" and isinstance(getattr(prop, "value", None), int):
                    font_sizes.setdefault(int(prop.value), []).append(widget.dsl_path)
    for size, paths in sorted(font_sizes.items()):
        if len(paths) >= 8:
            items.append({
                "severity": SEVERITY_ADVICE,
                "code": "repeated_font_size",
                "message": f"字号 {size} 被 {len(paths)} 处使用，可考虑共享字库子集",
                "dsl_path": paths[0],
            })

    blocking = sum(1 for item in items if item["severity"] == SEVERITY_BLOCKING)
    degraded = sum(1 for item in items if item["severity"] == SEVERITY_DEGRADED)
    advice = sum(1 for item in items if item["severity"] == SEVERITY_ADVICE)
    return {
        "schema": "ui_warnings.v1",
        "counts": {"blocking": blocking, "degraded": degraded, "advice": advice, "total": len(items)},
        "items": items,
    }


def build_budget_report(
    project: ProjectIR,
    generated_files: list[Path] | None = None,
    *,
    resources_records: tuple | None = None,
    context_budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """ROM/RAM 预算报告（带估算口径说明）。"""
    context = context_budget if context_budget is not None else estimate_context_bytes(project)
    resources = resources_records if resources_records is not None else collect_resources(project)
    source_bytes = 0
    object_files = 0
    if generated_files:
        for path in generated_files:
            if path.is_file() and path.suffix in {".c", ".h"}:
                source_bytes += path.stat().st_size
                if path.suffix == ".c":
                    object_files += 1

    widget_count = sum(len(page.widgets) for page in project.pages)
    component_count = len(project.components)
    image_count = sum(1 for item in resources if item.kind == "image")
    data_routes = [
        binding
        for page in project.pages
        for widget in page.widgets
        for binding in widget.bindings
    ] + [
        binding
        for component in project.components
        for widget in component.widgets
        for binding in widget.bindings
    ]

    # 口径：指针按 4 字节估算；静态上下文≈ pointer_fields * 4；ROM≈源码字节近似。
    pointer_bytes = 4
    static_ram = 0
    for page_info in context["pages"].values():
        static_ram += int(page_info["pointer_fields"]) * pointer_bytes
    static_ram += int(context["router"]["history_capacity"]) * pointer_bytes
    static_ram += int(context["router"]["page_unions"]) * pointer_bytes
    # ui_data_bindings_t keeps event and command queues and, per data point,
    # five text buffers, each sized by what the data contract can use.
    layout = data_binding_layout(project)
    data_binding_context = data_bindings_bytes(layout)
    data_cache_entry = data_bindings_bytes(replace(layout, points=2)) - data_bindings_bytes(replace(layout, points=1))
    capacities = {key: value for key, value in asdict(layout).items() if key not in {"points", "empty"}}
    if layout.empty:
        # The public macros remain legal nonzero C array sizes for compatibility,
        # but the generated project itself allocates none of these buffers.
        capacities = {key: 0 for key in capacities}

    return {
        "schema": "ui_budget.v1",
        "assumptions": {
            "pointer_bytes": pointer_bytes,
            "rom_source_proxy": "用生成 .c/.h 字节数近似 ROM 源码贡献（不含 LVGL 本体与图片像素）",
            "ram_static_proxy": "页面/路由指针字段 × pointer_bytes；不含运行时堆与样式临时对象",
            "data_bindings_proxy": (
                "工程没有数据点或命令，ui_data_bindings_t 只保留会话状态和计数器，无缓存、事件或命令队列"
                if layout.empty else
                "ui_data_bindings_t 按数据契约实际用到的队列与文本缓冲计算（无命令/无数据点/无文本值时只留 1 个元素），条目按 8 字节对齐"
            ),
            "images": "仅统计引用数量；像素 ROM 需在目标工程转换后另计",
            "fonts": "子集字库体积取决于字形集，交付时由 lv_font_conv 产物决定",
        },
        "counts": {
            "pages": len(project.pages),
            "widgets": widget_count,
            "components": component_count,
            "images": image_count,
            "data_points": len(project.data_points),
            "data_routes": len(data_routes),
            "generated_c_files": object_files,
        },
        "rom_estimate_bytes": {
            "generated_sources": source_bytes,
            "note": "未含 LVGL / 图片 / 字体 bin",
        },
        "ram_estimate_bytes": {
            "static_context": static_ram,
            "data_bindings_context": data_binding_context,
            "data_binding_cache_entry": data_cache_entry,
            "data_binding_capacities": capacities,
            "runtime_heap_note": "运行时对象由 LVGL 分配，此处不估峰值堆",
        },
        "data_port": {
            "transport_dependency": "none; application supplies ui_data_port_t callbacks",
            "test_adapter": "test_support/ui_mock_data_port.c is not linked into ui_generated",
            "points": [
                {
                    "id": point.point_id,
                    "type": point.value_type,
                    "access": point.access,
                    "update": point.update,
                    "declared": point.declared,
                }
                for point in project.data_points
            ],
        },
        "context_budget": context,
        "resources": [
            {"kind": item.kind, "key": item.key, "symbol": item.symbol, "users": list(item.users)}
            for item in resources
        ],
    }


@lru_cache(maxsize=24)
def _source_markers(rel: str, raw_text: str):
    markers = []
    entries = []
    line_no, previous = 1, 0
    for match in re.finditer(r"(?m)/\* @ui-source (.+?) \*/[ \t]*\r?$", raw_text):
        line_start = raw_text.rfind("\n", 0, match.start()) + 1
        if raw_text[line_start:match.start()].strip():
            continue
        line_no += raw_text.count("\n", previous, match.start())
        previous = match.start()
        try:
            payload = json.loads(match[1])
        except ValueError:
            continue
        if isinstance(payload, dict):
            markers.append((line_no, payload))
    total_lines = raw_text.count("\n") + int(not raw_text.endswith("\n"))
    for index, (line_no, payload) in enumerate(markers):
        next_line = markers[index + 1][0] if index + 1 < len(markers) else total_lines + 1
        entries.append({
            "dsl_path": str(payload.get("dsl_path") or ""),
            "file": rel,
            "line": line_no + 1,
            "end_line": max(line_no + 1, next_line - 1),
            "marker_line": line_no,
            "entity": str(payload.get("entity") or "widget"),
            "object_id": str(payload.get("object_id") or ""),
            "page_or_component": rel,
        })
    return entries


def build_source_map(out_dir: Path, project: ProjectIR, *, source_texts: dict[str, str] | None = None) -> dict[str, Any]:
    """Read the markers in the *actual* source, including when a caller provides its own."""
    entries = []
    def scan_file(rel):
        text = (source_texts or {}).get(rel)
        if text is None:
            path = out_dir / rel
            if not path.is_file():
                return
            text = path.read_text(encoding="utf-8")
        entries.extend(row.copy() for row in _source_markers(rel, text))

    for page in project.pages:
        rel = f"pages/ui_page_{page.name}.c"
        scan_file(rel)
    for component in project.components:
        rel = f"components/ui_component_{component.name}.c"
        scan_file(rel)
    scan_file("ui_styles.c")

    return {
        "schema": "ui_source_map.v1",
        "entries": entries,
        "note": "行号来自生成器写入的机器可读 marker；重新生成后映射自动更新",
    }


def write_quality_artifacts(
    out_dir: Path,
    project: ProjectIR,
    generated: list[Path],
    *,
    resources: ProjectAssets | None = None,
    image_dir: Path | None = None,
    source_texts: dict[str, str] | None = None,
    resources_records: tuple | None = None,
    context_budget: dict[str, Any] | None = None,
    style_budget: dict | None = None,
) -> list[Path]:
    from codegen.pipeline import format_line_array_json
    from codegen.project_files import write_generated

    out_dir = Path(out_dir)
    records = resources_records if resources_records is not None else collect_resources(project)
    budget_ctx = context_budget if context_budget is not None else estimate_context_bytes(project)
    warnings = build_warning_report(project, resources=resources, image_dir=image_dir, resources_records=records)
    budget = build_budget_report(project, generated_files=generated, resources_records=records, context_budget=budget_ctx)
    if style_budget is not None:
        budget["styles"] = style_budget
    source_map = build_source_map(out_dir, project, source_texts=source_texts)

    paths: list[Path] = [
        write_generated(out_dir / "ui_warnings.json", json.dumps(warnings, ensure_ascii=False, indent=2) + "\n"),
        write_generated(out_dir / "ui_budget_report.json", json.dumps(budget, ensure_ascii=False, indent=2) + "\n"),
        write_generated(out_dir / "ui_source_map.json", format_line_array_json(source_map, "entries")),
    ]
    return paths


__all__ = [
    "SEVERITY_ADVICE",
    "SEVERITY_BLOCKING",
    "SEVERITY_DEGRADED",
    "build_budget_report",
    "build_source_map",
    "build_warning_report",
    "write_quality_artifacts",
]
