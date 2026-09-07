#!/usr/bin/env python3
"""统一工程诊断：结构、能力、事件目标、资源、页面可达性。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from codegen.issues import GenerationIssue
from editor_capabilities import EDITOR_ONLY_FIELDS, property_support, widget_capability
from editor_core import IMAGE_DIR
from ui_productivity import STYLE_PROPERTIES, normalize_project, validate_spec


LEVEL_MAP = {"错误": "error", "警告": "warning", "提示": "info", "通过": "info"}


def _issue(
    level: str,
    stage: str,
    code: str,
    message: str,
    *,
    dsl_path: str = "",
    page_id: str = "",
    widget_id: str = "",
    property: str = "",
    revision: int = 0,
) -> GenerationIssue:
    return GenerationIssue(
        level=level,  # type: ignore[arg-type]
        stage=stage,
        code=code,
        message=message,
        dsl_path=dsl_path,
        page_id=page_id,
        widget_id=widget_id,
        property=property,
        revision=revision,
        short_zh=message,
    )


def _iter_page_widgets(project: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any], str]]:
    for page in project.get("pages") or []:
        page_name = str(page.get("name") or "")
        for index, widget in enumerate(page.get("widgets") or []):
            if isinstance(widget, dict):
                yield page_name, widget, f"/pages/{page_name}/widgets/{index}"


def _iter_component_widgets(project: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any], str]]:
    for component in project.get("components") or []:
        if not isinstance(component, dict):
            continue
        name = str(component.get("name") or "")
        for index, widget in enumerate(component.get("widgets") or []):
            if isinstance(widget, dict):
                yield name, widget, f"/components/{name}/widgets/{index}"


def _widget_ids_on_page(project: dict[str, Any], page_name: str) -> set[str]:
    for page in project.get("pages") or []:
        if page.get("name") == page_name:
            return {str(w.get("id")) for w in (page.get("widgets") or []) if isinstance(w, dict) and w.get("id")}
    return set()


def _widget_ids_in_scope(project: dict[str, Any], page_id: str) -> set[str]:
    if page_id.startswith("component:"):
        name = page_id.split(":", 1)[1]
        for component in project.get("components") or []:
            if isinstance(component, dict) and str(component.get("name") or "") == name:
                return {
                    str(w.get("id"))
                    for w in (component.get("widgets") or [])
                    if isinstance(w, dict) and w.get("id")
                }
        return set()
    return _widget_ids_on_page(project, page_id)


def _component_nav_targets(project: dict[str, Any], component_name: str) -> set[str]:
    targets: set[str] = set()
    for name, widget, _path in _iter_component_widgets(project):
        if name != component_name:
            continue
        events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
        for event in events.values():
            if isinstance(event, dict) and event.get("action") == "navigate" and event.get("page"):
                targets.add(str(event["page"]))
    return targets


def compute_reachable_pages(project: dict[str, Any]) -> set[str]:
    pages = {str(page.get("name") or "") for page in project.get("pages") or [] if page.get("name")}
    initial = str(project.get("initial_page") or (next(iter(pages), "") if pages else ""))
    if not initial:
        return set()
    reachable = {initial}
    queue = [initial]
    while queue:
        current = queue.pop(0)
        for page in project.get("pages") or []:
            if page.get("name") != current:
                continue
            for widget in page.get("widgets") or []:
                if not isinstance(widget, dict):
                    continue
                events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
                for event in events.values():
                    if isinstance(event, dict) and event.get("action") == "navigate" and event.get("page"):
                        target = str(event["page"])
                        if target in pages and target not in reachable:
                            reachable.add(target)
                            queue.append(target)
                if widget.get("type") == "component" and widget.get("component"):
                    for target in _component_nav_targets(project, str(widget.get("component"))):
                        if target in pages and target not in reachable:
                            reachable.add(target)
                            queue.append(target)
    return reachable


def _check_event_targets(
    project: dict[str, Any],
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    *,
    revision: int,
) -> list[GenerationIssue]:
    findings: list[GenerationIssue] = []
    events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
    ids = _widget_ids_in_scope(project, page_id)
    page_names = {str(p.get("name") or "") for p in project.get("pages") or []}
    for trigger, event in events.items():
        if not isinstance(event, dict):
            continue
        action = str(event.get("action") or "")
        event_path = f"{dsl_path}/events/{trigger}"
        if action == "navigate":
            target = str(event.get("page") or "")
            if not target:
                findings.append(_issue(
                    "error", "validate", "event.navigate.missing_page",
                    f"{page_id}.{widget.get('id')}: navigate 缺少 page",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_page", revision=revision,
                ))
            elif target not in page_names:
                findings.append(_issue(
                    "error", "validate", "event.navigate.unknown_page",
                    f"{page_id}.{widget.get('id')}: 跳转目标不存在: {target}",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_page", revision=revision,
                ))
        if action in {"toggle", "show", "hide"}:
            target = str(event.get("target") or "")
            if not target:
                findings.append(_issue(
                    "error", "validate", "event.target.missing",
                    f"{page_id}.{widget.get('id')}: {action} 缺少 target",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_target", revision=revision,
                ))
            elif target not in ids:
                findings.append(_issue(
                    "error", "validate", "event.target.missing_widget",
                    f"{page_id}.{widget.get('id')}: 事件目标不存在: {target}",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_target", revision=revision,
                ))
    return findings


def _check_capability_fields(
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    *,
    generator: str,
    revision: int,
) -> list[GenerationIssue]:
    findings: list[GenerationIssue] = []
    type_name = str(widget.get("type") or "")
    cap = widget_capability(type_name)
    backend = "v3" if str(generator) in {"3", "v3"} else "v2"
    if cap.get(backend) == "unsupported" or cap.get("wasm") == "unsupported":
        findings.append(_issue(
            "error", "capability", "widget.unsupported",
            f"{page_id}.{widget.get('id')}: 控件类型 {type_name} 不被当前 WASM/生成器支持",
            dsl_path=dsl_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
            property="type", revision=revision,
        ))
        return findings

    known_props = {str(p.get("name")) for p in (cap.get("properties") or [])}
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    candidates = {key: widget.get(key) for key in widget.keys() if key not in {"events", "styles", "widgets", "layout", "grid"}}
    for key, value in list(candidates.items()) + [(f"style.{k}", v) for k, v in style.items()]:
        plain = key.split(".", 1)[-1]
        if plain in {"id", "type", "parent", "x", "y", "width", "height", "style", "binding", "focusable", "focus_order"}:
            continue
        if plain in EDITOR_ONLY_FIELDS:
            continue
        if key.startswith("style.") and plain in STYLE_PROPERTIES:
            continue
        support = property_support(type_name, plain, generator=generator)
        if support.get("editor_only"):
            continue
        if plain in known_props and support.get("editable"):
            continue
        if plain in known_props and not support.get("editable"):
            # 已有值但当前后端不支持：保留数据，报告错误阻止“生成成功”。
            if value is not None and value != "":
                findings.append(_issue(
                    "error", "capability", "property.unsupported",
                    f"{page_id}.{widget.get('id')}.{plain}: 当前生成器/预览不支持（已保留原值）"
                    + (f"；{support.get('reason')}" if support.get("reason") else ""),
                    dsl_path=f"{dsl_path}/{plain}", page_id=page_id,
                    widget_id=str(widget.get("id") or ""), property=plain, revision=revision,
                ))
            continue
        # 目录未声明的额外字段：若像生成相关配置，报错；否则 info。
        if plain.startswith("_") or plain in {"name"}:
            continue
        if value is not None and value != "" and plain not in known_props:
            findings.append(_issue(
                "warning", "capability", "property.unknown",
                f"{page_id}.{widget.get('id')}.{plain}: 未识别字段，已保留原值",
                dsl_path=f"{dsl_path}/{plain}", page_id=page_id,
                widget_id=str(widget.get("id") or ""), property=plain, revision=revision,
            ))
    return findings


def _check_assets(
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    image_dir: Path,
    *,
    revision: int,
    missing_file_level: str = "error",
) -> list[GenerationIssue]:
    if widget.get("type") != "image":
        return []
    asset = str(widget.get("asset") or "")
    if not asset:
        return [_issue(
            "error", "resource", "image.missing_asset",
            f"{page_id}.{widget.get('id')}: 图片缺少 asset",
            dsl_path=f"{dsl_path}/asset", page_id=page_id,
            widget_id=str(widget.get("id") or ""), property="asset", revision=revision,
        )]
    name = Path(asset).name
    if not (image_dir / name).is_file():
        level = missing_file_level if missing_file_level in {"error", "warning", "info"} else "error"
        return [_issue(
            level, "resource", "image.missing_file",
            f"{page_id}.{widget.get('id')}: 图片未找到 images/{name}",
            dsl_path=f"{dsl_path}/asset", page_id=page_id,
            widget_id=str(widget.get("id") or ""), property="asset", revision=revision,
        )]
    return []


def _structure_issue_from_exc(exc: Exception, *, revision: int) -> GenerationIssue:
    message = str(exc)
    widget_id = ""
    property_name = ""
    code = "structure.invalid"
    if ".events." in message and "unknown target" in message:
        code = "event.target.missing_widget"
        property_name = "event_target"
        widget_id = message.split(".", 1)[0]
    elif "navigates to unknown page" in message:
        code = "event.navigate.unknown_page"
        property_name = "event_page"
        widget_id = message.split(" ", 1)[0].split(".", 1)[0]
    elif ".events" in message and "unsupported" in message:
        code = "event.unsupported"
        property_name = "event_action"
        widget_id = message.split(".", 1)[0]
    elif "unsupported widget type" in message:
        code = "widget.unsupported"
        property_name = "type"
    return _issue(
        "error",
        "validate",
        code,
        message,
        dsl_path=f"/widgets/{widget_id}" if widget_id else "",
        widget_id=widget_id,
        property=property_name,
        revision=revision,
    )


_EVENT_STRUCTURE_CODES = frozenset({
    "event.target.missing_widget",
    "event.target.missing",
    "event.navigate.unknown_page",
    "event.navigate.missing_page",
    "event.unsupported",
})


def diagnose_project(
    spec: dict[str, Any],
    *,
    image_dir: Path = IMAGE_DIR,
    generator: str = "v2",
    revision: int = 0,
    include_pass: bool = False,
    missing_asset_level: str = "error",
) -> list[GenerationIssue]:
    findings: list[GenerationIssue] = []
    structure_issue: GenerationIssue | None = None
    try:
        validate_spec(spec)
    except ValueError as exc:
        structure_issue = _structure_issue_from_exc(exc, revision=revision)

    try:
        project = normalize_project(spec)
    except Exception:  # noqa: BLE001
        if structure_issue is not None:
            findings.append(structure_issue)
        return _unique(findings)

    # validate_spec 的事件类错误改由页面/组件专项检查产出（带 page_id / 焦点字段）。
    if structure_issue is not None and structure_issue.code not in _EVENT_STRUCTURE_CODES:
        findings.append(structure_issue)

    for page_id, widget, dsl_path in _iter_page_widgets(project):
        findings.extend(_check_event_targets(project, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, image_dir, revision=revision, missing_file_level=missing_asset_level,
        ))

    # 组件定义：完整事件/能力/资源检查，page_id 使用 component:<name> 以便定位。
    for comp_name, widget, dsl_path in _iter_component_widgets(project):
        page_id = f"component:{comp_name}"
        findings.extend(_check_event_targets(project, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, image_dir, revision=revision, missing_file_level=missing_asset_level,
        ))

    reachable = compute_reachable_pages(project)
    for page in project.get("pages") or []:
        name = str(page.get("name") or "")
        if name and name not in reachable:
            findings.append(_issue(
                "warning", "reachability", "page.maybe_unreachable",
                f"页面可能不可达: {name}（无法从 initial_page 静态证明到达；动态钩子不计入）",
                dsl_path=f"/pages/{name}", page_id=name, revision=revision,
            ))

    unique = _unique(findings)
    if include_pass and not unique:
        unique.append(_issue("info", "validate", "ok", "未发现生成前问题", revision=revision))
    return unique


def _unique(findings: list[GenerationIssue]) -> list[GenerationIssue]:
    seen: set[tuple[Any, ...]] = set()
    unique: list[GenerationIssue] = []
    for item in findings:
        key = item.dedupe_key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def issues_to_ui(issues: list[GenerationIssue]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in issues:
        data = item.to_dict()
        # 兼容旧前端 level 中文显示
        data["level_zh"] = {"error": "错误", "warning": "警告", "info": "信息"}.get(item.level, item.level)
        rows.append(data)
    return rows


def has_errors(issues: Iterable[GenerationIssue]) -> bool:
    return any(item.level == "error" for item in issues)
