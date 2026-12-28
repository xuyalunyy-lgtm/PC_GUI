#!/usr/bin/env python3
"""统一工程诊断：结构、能力、事件目标、资源、页面可达性。"""
from __future__ import annotations

from domain.generation import capability_backend, resolve_generation_target
from domain.focus import focus_issues
from domain.lvgl_targets import project_target, unsupported_widget_setting

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from codegen.issues import GenerationIssue
from codegen.v3.capability import DEFAULT_REGISTRY
from codegen.v3.enums import BindingKind, EventKind, StylePart, WidgetKind
from domain.data_contract import collect_data_contract_issues
from application.editor_capabilities import EDITOR_ONLY_FIELDS, known_property_names, property_support, widget_capability
from infrastructure.assets import image_output_conflicts, missing_image_message
from infrastructure.project_assets import ProjectAssets, normalize_asset_name
from domain.project import STYLE_PROPERTIES, normalize_project, validate_spec, widget_value_problems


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


class _EventTargets:
    def __init__(self, project: dict[str, Any]) -> None:
        self.project = project
        self.page_names: set[str] | None = None
        self.scope_ids: dict[str, set[str]] = {}

    def has_page(self, name: str) -> bool:
        if self.page_names is None:
            self.page_names = {str(page.get("name") or "") for page in self.project.get("pages") or []}
        return name in self.page_names

    def has_widget(self, scope: str, widget_id: str) -> bool:
        ids = self.scope_ids.get(scope)
        if ids is None:
            ids = self.scope_ids[scope] = _widget_ids_in_scope(self.project, scope)
        return widget_id in ids


def _check_event_targets(
    targets: _EventTargets,
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    *,
    revision: int,
) -> list[GenerationIssue]:
    events = widget.get("events")
    if not isinstance(events, dict) or not events:
        return []
    findings: list[GenerationIssue] = []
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
            elif not targets.has_page(target):
                findings.append(_issue(
                    "error", "validate", "event.navigate.unknown_page",
                    f"{page_id}.{widget.get('id')}: 跳转目标不存在: {target}",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_page", revision=revision,
                ))
        if action == "callback" and (problem := _reserved_name_message(str(event.get("name") or ""), "回调名")):
            findings.append(_issue(
                "error", "codegen", "codegen.reserved_name", f"{page_id}.{widget.get('id')}: {problem}",
                dsl_path=f"{event_path}/name", page_id=page_id, widget_id=str(widget.get("id") or ""),
                property="event_callback", revision=revision,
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
            elif not targets.has_widget(page_id, target):
                findings.append(_issue(
                    "error", "validate", "event.target.missing_widget",
                    f"{page_id}.{widget.get('id')}: 事件目标不存在: {target}",
                    dsl_path=event_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
                    property="event_target", revision=revision,
                ))
    return findings


def _check_widget_values(
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    *,
    generator: str,
    lvgl_version: str,
    revision: int,
) -> list[GenerationIssue]:
    """Located rows for the per-widget rules validation and lowering enforce at export.

    Value rules come from the validator itself; event, style part and binding
    support per widget kind come from the lowering's capability registry, so no
    project lowering runs here.
    """
    wid = str(widget.get("id") or "")
    findings = [
        _issue("error", "validate", "widget.value.invalid", message, dsl_path=f"{dsl_path}/{path}",
               page_id=page_id, widget_id=wid, property=path.split("/", 1)[0], revision=revision)
        for path, message in widget_value_problems(widget, lvgl_major=lvgl_version)
    ]
    if generator == "v1":
        return findings  # the legacy emitter does not lower through the capability registry
    events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
    style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
    styles = widget.get("styles") if isinstance(widget.get("styles"), list) else ()
    binding = widget.get("binding") if isinstance(widget.get("binding"), dict) else {}
    if not (events or styles or binding or "indicator_color" in style or "knob_color" in style):
        return findings
    kind = WidgetKind._value2member_map_.get(str(widget.get("type") or ""))
    try:
        cap = DEFAULT_REGISTRY.get(kind)
    except KeyError:
        return findings
    type_name = cap.kind.value

    def unsupported(code: str, message: str, path: str, prop: str) -> None:
        findings.append(_issue("error", "capability", code, f"{page_id}.{wid}: {message}", dsl_path=f"{dsl_path}/{path}",
                               page_id=page_id, widget_id=wid, property=prop, revision=revision))

    for name in events:
        event = EventKind._value2member_map_.get(name)
        if event is not None and event not in cap.supported_events:
            unsupported("event.unsupported_for_widget", f"{type_name} 不支持 {name} 事件", f"events/{name}", "events")
    for key, part in (("indicator_color", StylePart.INDICATOR), ("knob_color", StylePart.KNOB)):
        if key in style and part not in cap.supported_parts:
            unsupported("style.part.unsupported", f"{type_name} 没有 {part.value} 部件，{key} 无法生成", f"style/{key}", "style")
    for index, entry in enumerate(styles):
        part = StylePart._value2member_map_.get(entry.get("part", "main") if isinstance(entry, dict) else "main")
        if part is not None and part not in cap.supported_parts:
            unsupported("style.part.unsupported", f"{type_name} 没有 {part.value} 部件", f"styles/{index}/part", "styles")
    for prop in binding:
        bound = BindingKind._value2member_map_.get(prop)
        if bound is None or bound not in cap.supported_bindings:
            unsupported("binding.unsupported", f"{type_name} 不支持绑定 {prop}", f"binding/{prop}", "binding")
    return findings


_CAP_SKIP_ROOT_KEYS = frozenset({
    "events", "styles", "widgets", "layout", "grid",
    "id", "type", "parent", "x", "y", "width", "height", "style", "binding",
    "focusable", "focus_order", "external_control", "scrollable", "component",
    "props", "data_bindings", "animation", "text_key",
})


def _check_capability_fields(
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    *,
    generator: str,
    lvgl_version: str,
    revision: int,
    backend: Any = None,
) -> list[GenerationIssue]:
    findings: list[GenerationIssue] = []
    type_name = str(widget.get("type") or "")
    unsupported = unsupported_widget_setting(lvgl_version, widget)
    if unsupported:
        prop, message = unsupported
        return [_issue("error", "capability", "lvgl.target.unsupported", message,
                       dsl_path=f"{dsl_path}/{prop}", page_id=page_id, widget_id=str(widget.get("id") or ""),
                       property=prop, revision=revision)]
    cap = widget_capability(type_name)
    resolved_backend = backend if backend is not None else capability_backend(generator)
    if cap.get(resolved_backend) == "unsupported" or cap.get("wasm") == "unsupported":
        findings.append(_issue(
            "error", "capability", "widget.unsupported",
            f"{page_id}.{widget.get('id')}: 控件类型 {type_name} 不被当前 WASM/生成器支持",
            dsl_path=dsl_path, page_id=page_id, widget_id=str(widget.get("id") or ""),
            property="type", revision=revision,
        ))
        return findings

    known_props = known_property_names(type_name)

    def _check_plain(plain: str, value: Any) -> None:
        if plain in EDITOR_ONLY_FIELDS or (plain == "placeholder" and type_name == "textarea"):
            return
        support = property_support(type_name, plain, generator=generator, backend=resolved_backend)
        if support.get("editor_only"):
            return
        if plain in known_props:
            if support.get("editable"):
                return
            if value is not None and value != "":
                findings.append(_issue(
                    "error", "capability", "property.unsupported",
                    f"{page_id}.{widget.get('id')}.{plain}: 当前生成器/预览不支持（已保留原值）"
                    + (f"；{support.get('reason')}" if support.get("reason") else ""),
                    dsl_path=f"{dsl_path}/{plain}", page_id=page_id,
                    widget_id=str(widget.get("id") or ""), property=plain, revision=revision,
                ))
            return
        if plain.startswith("_") or plain == "name":
            return
        if value is not None and value != "":
            findings.append(_issue(
                "warning", "capability", "property.unknown",
                f"{page_id}.{widget.get('id')}.{plain}: 未识别字段，已保留原值",
                dsl_path=f"{dsl_path}/{plain}", page_id=page_id,
                widget_id=str(widget.get("id") or ""), property=plain, revision=revision,
            ))

    for key, value in widget.items():
        if key in _CAP_SKIP_ROOT_KEYS:
            continue
        _check_plain(key, value)
    style = widget.get("style")
    if isinstance(style, dict) and style:
        for skey, svalue in style.items():
            if skey in STYLE_PROPERTIES or skey in _CAP_SKIP_ROOT_KEYS:
                continue
            if skey in {"indicator_color", "knob_color"} and generator != "v1":
                continue  # _check_widget_values reports a missing part as the export error it is
            _check_plain(skey, svalue)
    return findings


def _check_assets(
    page_id: str,
    widget: dict[str, Any],
    dsl_path: str,
    resources: ProjectAssets,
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
    try:
        name = normalize_asset_name(asset)
        if resources.resolve(name) is not None:
            return []
        message = missing_image_message(resources, page_id, str(widget.get("id") or ""), name)
        level = missing_file_level if missing_file_level in {"error", "warning", "info"} else "error"
        code = "image.missing_file"
    except (OSError, ValueError) as exc:
        message = f"{page_id}.{widget.get('id')}.asset: {exc}"
        level, code = "error", "image.invalid_path"
    return [_issue(
        level, "resource", code, message,
        dsl_path=f"{dsl_path}/asset", page_id=page_id,
        widget_id=str(widget.get("id") or ""), property="asset", revision=revision,
    )]


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3000 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0xFF00 <= cp <= 0xFFEF
        or 0xAC00 <= cp <= 0xD7AF
    )


def _collect_project_cjk_chars(project: dict[str, Any]) -> list[str]:
    visible_keys = {"text", "title", "placeholder", "hint", "options", "tabs", "rows", "headers", "cells", "items", "label"}
    found: dict[str, None] = {}

    def walk(value: Any, key: str | None = None) -> None:
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                if child_key == "project_font":
                    continue
                walk(child_value, str(child_key))
        elif isinstance(value, list):
            for child in value:
                walk(child, key)
        elif key in visible_keys and isinstance(value, str):
            for ch in value:
                if _is_cjk_char(ch):
                    found.setdefault(ch, None)

    walk(project)
    for table in (project.get("translations") or {}).values():
        if isinstance(table, dict):
            for text in table.values():
                if isinstance(text, str):
                    for ch in text:
                        if _is_cjk_char(ch):
                            found.setdefault(ch, None)
    return list(found.keys())


def _check_cjk_font_coverage(project: dict[str, Any], *, revision: int) -> list[GenerationIssue]:
    if project.get("framework") != "lvgl":
        return []
    cjk_chars = _collect_project_cjk_chars(project)
    if not cjk_chars:
        return []
    will_package_font = bool(project.get("display_target") or project.get("lvgl_release") or project.get("project_font")
                             or project.get("project_fonts"))
    if not will_package_font:
        sample = "".join(cjk_chars[:6])
        return [_issue(
            "warning",
            "resource",
            "font.cjk_missing_glyphs",
            f"工程包含中文字符（如“{sample}”），但未声明 lvgl_release / display_target / project_font，导出不会打包中文字库，设备显示可能变成方框；请补充 lvgl_release 或配置项目字体",
            dsl_path="/lvgl_release",
            property="lvgl_release",
            revision=revision,
        )]
    explicit = (project.get("project_font") or {}).get("characters")
    if isinstance(explicit, str) and explicit:
        from domain.asset_settings import subset_characters
        covered = set(subset_characters(explicit))
        missing = [ch for ch in cjk_chars if ch not in covered]
        if missing:
            sample = "".join(missing[:6])
            return [_issue(
                "warning",
                "resource",
                "font.cjk_missing_glyphs",
                f"工程包含自定义字体字符集未覆盖的中文字符（如“{sample}”，共 {len(missing)} 字），设备显示可能变成方框",
                dsl_path="/project_font/characters",
                property="project_font",
                revision=revision,
            )]
    return []


def _check_image_outputs(project: dict[str, Any], *, revision: int) -> list[GenerationIssue]:
    if "image_variants" in project:
        from domain.display_profile import project_for_display
        try:
            project = project_for_display(project)
        except (ValueError, TypeError, KeyError, ZeroDivisionError):
            return []  # Structural validation reports the invalid display/asset settings.
    conflicts = image_output_conflicts(project)
    if not conflicts:
        return []
    paths = {(scope, str(widget.get("id") or "")): path for scope, widget, path in _iter_page_widgets(project)}
    paths.update({(f"component:{scope}", str(widget.get("id") or "")): path
                  for scope, widget, path in _iter_component_widgets(project)})
    return [_issue(
        "error", "resource", "image.output_conflict", message,
        dsl_path=f"{paths[(scope, wid)]}/asset", page_id=scope, widget_id=wid,
        property="asset", revision=revision,
    ) for scope, wid, message in conflicts]


def _resource_context(resources: ProjectAssets | None, image_dir: Path | None) -> ProjectAssets:
    if resources is not None and image_dir is not None:
        raise TypeError("pass either resources or image_dir, not both")
    return resources or ProjectAssets(image_dir.absolute() if image_dir is not None else None)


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
    elif ("is a C keyword or standard macro" in message or "is a C++ keyword" in message
          or "collides with the generated page hook" in message):
        code = "codegen.reserved_name"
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
    # Reported with their location by the reserved-name checks below.
    "codegen.reserved_name",
})


def _reserved_name_message(name: str, kind: str) -> str | None:
    from domain.identifiers import C_KEYWORDS, CPP_KEYWORDS, PAGE_HOOK_MEMBERS

    if name in C_KEYWORDS:
        return f"{kind} {name!r} 是 C 关键字或标准宏，生成的代码无法编译，请改名"
    if name in CPP_KEYWORDS:
        return f"{kind} {name!r} 是 C++ 关键字，生成的公共头文件无法在 C++ 工程中编译，请改名"
    if kind == "回调名" and name in PAGE_HOOK_MEMBERS:
        return f"{kind} {name!r} 与生成的页面生命周期钩子同名，请改名"
    return None


def _check_data_contract(project: dict[str, Any], *, revision: int) -> list[GenerationIssue]:
    """Expose data-boundary errors in the existing Problems drawer."""
    findings: list[GenerationIssue] = []
    for item in collect_data_contract_issues(project):
        findings.append(_issue(
            item.level,
            "data",
            item.code,
            item.message,
            dsl_path=item.dsl_path,
            page_id=str(item.scope or ""),
            widget_id=item.widget_id,
            property=item.property,
            revision=revision,
        ))
    return findings


def _budget_findings(project: dict, resources: ProjectAssets, revision: int) -> list[GenerationIssue]:
    # Full estimates touch image headers. Only opt-in budgets incur that work
    # on edits; the report itself is always available on demand.
    if "resource_budget" not in project:
        return []
    from application.resource_budget import resource_report
    return [_issue("warning", "budget", row["code"], row["message"], page_id=row["page_id"],
                   widget_id=row["widget_id"], revision=revision) for row in resource_report(project, resources)["warnings"]]


def _check_named_fonts(project: dict[str, Any], resources: ProjectAssets, *, revision: int) -> list[GenerationIssue]:
    """Report font_id references the generator cannot honour, before they become link errors."""
    from domain.project import project_named_fonts

    registered = project_named_fonts(project)
    findings: list[GenerationIssue] = []
    used: set[str] = set()
    used_in_rules: set[str] = set()
    for collection in ("pages", "components"):
        for scope in project.get(collection) or []:
            if not isinstance(scope, dict):
                continue
            name = str(scope.get("name") or "")
            page_id = name if collection == "pages" else f"component:{name}"
            for index, widget in enumerate(scope.get("widgets") or []):
                if not isinstance(widget, dict):
                    continue
                wid = str(widget.get("id") or "")
                base = f"/{collection}/{name}/widgets/{index}"
                groups = [(widget.get("style"), f"{base}/style/font_id")]
                rules = widget.get("styles")
                if isinstance(rules, list):
                    groups.extend((entry.get("props"), f"{base}/styles/{rule_index}/props/font_id")
                                  for rule_index, entry in enumerate(rules) if isinstance(entry, dict))
                for props, dsl_path in groups:
                    fid = str(props.get("font_id") or "").strip() if isinstance(props, dict) else ""
                    if not fid:
                        continue
                    if fid in registered:
                        used.add(fid)
                        if "/styles/" in dsl_path:
                            used_in_rules.add(fid)
                        continue
                    findings.append(_issue(
                        "error", "validate", "font.unknown_font_id",
                        f"控件 {wid} 使用了未注册的项目字体“{fid}”；请在项目字体中重新添加，或为该控件改选字体",
                        dsl_path=dsl_path, page_id=page_id, widget_id=wid, property="font_id", revision=revision,
                    ))
    for fid in sorted(used):
        source = str(registered[fid].get("source") or "")
        try:
            resources.font_path(source)
        except (OSError, ValueError) as exc:
            findings.append(_issue(
                "error", "validate", "font.named_font_missing",
                f"项目字体“{fid}”的字体文件不可用（{source}）：{exc}",
                dsl_path="/project_fonts", property="project_fonts", revision=revision,
            ))
    if used_in_rules:
        findings.append(_issue(
            "info", "capability", "font.named_preview_fallback",
            "画布预览只渲染默认样式里的项目字体；状态样式（如按下态）中的 " + "、".join(sorted(used_in_rules))
            + " 在画布上显示为默认样式的字体，实际效果以原生验证和导出为准",
            dsl_path="/project_fonts", property="project_fonts", revision=revision,
        ))
    return findings


def _visible_text(value: Any, key: str | None = None) -> Iterable[str]:
    """Text a widget shows, read with the same keys as the font subset."""
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            yield from _visible_text(child_value, str(child_key))
    elif isinstance(value, list):
        for child in value:
            yield from _visible_text(child, key)
    elif key in _VISIBLE_TEXT_KEYS and isinstance(value, str):
        yield value


_VISIBLE_TEXT_KEYS = frozenset({"text", "title", "placeholder", "hint", "options", "tabs", "rows", "headers", "cells", "items", "label"})


def _check_glyph_coverage(project: dict[str, Any], resources: ProjectAssets, *, revision: int) -> list[GenerationIssue]:
    """Warn about characters the chosen font file cannot draw.

    Export leaves them out of the converted font (lv_font_conv would otherwise
    fail), so on the device they show as LVGL's placeholder box or nothing.
    """
    if project.get("framework") != "lvgl":
        return []
    if not (project.get("display_target") or project.get("lvgl_release") or project.get("project_font")
            or project.get("project_fonts")):
        return []  # Nothing is converted; the CJK coverage check explains that case.
    from domain.lvgl_symbols import LVGL_SYMBOL_CHARS
    from domain.project import project_named_fonts
    from infrastructure.font_subset import font_codepoints
    from infrastructure.paths import FONT_DIR

    registered = project_named_fonts(project)
    settings = project.get("project_font") if isinstance(project.get("project_font"), dict) else {}
    fonts: dict[str, tuple[str, Path | None]] = {}

    def font_file(key: str) -> Path | None:
        if key not in fonts:
            source = str((registered[key] if key else settings).get("source") or "")
            label = key or (Path(source).name if source else "默认项目字体（思源黑体）")
            try:
                path = resources.font_path(source) if source else FONT_DIR / "SourceHanSansSC-Regular.otf"
            except (OSError, ValueError):
                path = None  # The named-font check reports a missing file.
            fonts[key] = (label, path)
        return fonts[key][1]

    # font key -> character -> where it first appears. Each distinct character
    # is looked up in the font once, however many widgets show it.
    used: dict[str, dict[str, tuple[str, str, str]]] = {}

    def check(text: str, keys: set[str], where: tuple[str, str, str]) -> None:
        for key in keys:
            bucket = used.setdefault(key, {})
            for ch in text:
                if ch not in bucket:
                    bucket[ch] = where

    for scope_id, widget, dsl_path in (*_iter_page_widgets(project),
                                        *((f"component:{name}", w, p) for name, w, p in _iter_component_widgets(project))):
        text = "".join(_visible_text(widget))
        if not text:
            continue
        style = widget.get("style") if isinstance(widget.get("style"), dict) else {}
        base = str(style.get("font_id") or "").strip()
        keys = {base if base in registered else ""}
        for rule in widget.get("styles") or []:
            props = rule.get("props") if isinstance(rule, dict) else None
            fid = str(props.get("font_id") or "").strip() if isinstance(props, dict) else ""
            if fid in registered:
                keys.add(fid)
        check(text, keys, (dsl_path, scope_id, str(widget.get("id") or "")))
    for table in (project.get("translations") or {}).values():
        if isinstance(table, dict):
            check("".join(v for v in table.values() if isinstance(v, str)), {""}, ("/translations", "", ""))

    findings: list[GenerationIssue] = []
    for key in sorted(used):
        available = font_codepoints(font_file(key))
        if available is None:
            continue
        chars = [ch for ch in used[key] if ord(ch) not in available and ch.isprintable() and not ch.isspace()
                 and ch not in LVGL_SYMBOL_CHARS]
        if not chars:
            continue
        dsl_path, page_id, widget_id = used[key][chars[0]]
        sample = "".join(chars[:8])
        findings.append(_issue(
            "warning", "resource", "font.glyph_not_in_font",
            f"字体“{fonts[key][0]}”里没有这些字符：{sample}（共 {len(chars)} 个）。导出时会略去它们，"
            "设备上显示为占位方框或空白；请改用包含这些字符的字体，或删去这些字符",
            dsl_path=dsl_path, page_id=page_id, widget_id=widget_id,
            property="text" if widget_id else "translations", revision=revision,
        ))
    return findings


def _check_codegen_identifier_collisions(project: dict[str, Any], *, revision: int) -> list[GenerationIssue]:
    """Detect C enum/struct identifier collisions using the generator's own naming helpers."""
    from codegen.names import CNameRegistry, NameConflict, enum_token as _enum_token
    from domain.project import selected_external_control_properties

    findings: list[GenerationIssue] = []

    # 1. Page enum ID collision: UI_PAGE_ID_<UPPER> (e.g. Main vs main)
    seen_pages: dict[str, str] = {}
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        name = str(page.get("name") or "")
        if not name:
            continue
        if problem := _reserved_name_message(name, "页面名"):
            findings.append(_issue("error", "codegen", "codegen.reserved_name", problem,
                                   dsl_path=f"/pages/{name}", page_id=name, property="name", revision=revision))
        token = f"UI_PAGE_ID_{name.upper()}"
        prev = seen_pages.get(token)
        if prev is not None and prev != name:
            findings.append(_issue(
                "error", "codegen", "codegen.page_id_collision",
                f"页面名折叠后冲突：{prev!r} 与 {name!r} 均生成枚举 {token}",
                dsl_path=f"/pages/{name}", page_id=name, revision=revision,
            ))
        else:
            seen_pages[token] = name

    # 2. Component port enum & component internal external_control setter collisions
    for comp in project.get("components") or []:
        if not isinstance(comp, dict):
            continue
        comp_name = str(comp.get("name") or "")
        for prop_name in comp.get("props") if isinstance(comp.get("props"), dict) else ():
            if problem := _reserved_name_message(str(prop_name), "组件属性名"):
                findings.append(_issue("error", "codegen", "codegen.reserved_name", f"组件 {comp_name}: {problem}",
                                       dsl_path=f"/components/{comp_name}/props/{prop_name}",
                                       page_id=f"component:{comp_name}", property="props", revision=revision))
        ports = comp.get("ports") if isinstance(comp.get("ports"), dict) else {}
        port_ids = [(str(key), f"ports/{key}") for key in ports]
        if isinstance(comp.get("data_ports"), list):
            port_ids.extend((str(port["id"]), f"data_ports/{index}/id")
                            for index, port in enumerate(comp["data_ports"])
                            if isinstance(port, dict) and port.get("id"))
        seen_ports: dict[str, str] = {}
        for port_key, port_path in port_ids:
            token = _enum_token(f"UI_COMPONENT_{comp_name.upper()}_PORT", port_key)
            prev = seen_ports.get(token)
            if prev is not None and prev != port_key:
                findings.append(_issue(
                    "error", "codegen", "codegen.port_enum_collision",
                    f"组件 {comp_name} 的端口键名折叠后冲突：{prev!r} 与 {port_key!r} 均生成枚举 {token}",
                    dsl_path=f"/components/{comp_name}/{port_path}",
                    page_id=f"component:{comp_name}", revision=revision,
                ))
            else:
                seen_ports[token] = port_key

        comp_reg = CNameRegistry()
        seen_comp_setters: dict[str, str] = {}
        for index, widget in enumerate(comp.get("widgets") or []):
            if not isinstance(widget, dict):
                continue
            wid = str(widget.get("id") or "")
            dsl_path = f"/components/{comp_name}/widgets/{index}"
            try:
                c_ident = comp_reg.must_register(wid, owner_id=wid, dsl_path=dsl_path)
            except NameConflict as exc:
                findings.append(_issue(
                    "error", "codegen", "codegen.widget_ident_collision",
                    f"组件 {comp_name} 的控件 C 标识冲突：{exc}",
                    dsl_path=dsl_path, page_id=f"component:{comp_name}", widget_id=wid,
                    property="id", revision=revision,
                ))
                c_ident = comp_reg.sanitize(wid)
            for prop_name in selected_external_control_properties(widget):
                setter = f"ui_component_{comp_name}_{c_ident}_set_{prop_name}"
                owner = f"component:{comp_name}.{wid}.{prop_name}"
                prev_owner = seen_comp_setters.get(setter)
                if prev_owner is not None and prev_owner != owner:
                    findings.append(_issue(
                        "error", "codegen", "codegen.control_field_collision",
                        f"组件外部控制函数名冲突：{prev_owner} 与 {owner} 均生成 {setter}",
                        dsl_path=f"{dsl_path}/external_control",
                        page_id=f"component:{comp_name}", widget_id=wid,
                        property="external_control", revision=revision,
                    ))
                else:
                    seen_comp_setters[setter] = owner

    # 3 & 4. Per-page binding enum collisions + cross-page external_control struct field collisions
    seen_control_fields: dict[str, str] = {}
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_name = str(page.get("name") or "")
        if not page_name:
            continue
        prefix = f"UI_PAGE_{page_name.upper()}"
        seen_bindings: dict[str, dict[str, str]] = {}
        page_reg = CNameRegistry()
        for index, widget in enumerate(page.get("widgets") or []):
            if not isinstance(widget, dict):
                continue
            wid = str(widget.get("id") or "")
            dsl_path = f"/pages/{page_name}/widgets/{index}"
            try:
                c_ident = page_reg.must_register(wid, owner_id=wid, dsl_path=dsl_path)
            except NameConflict as exc:
                findings.append(_issue(
                    "error", "codegen", "codegen.widget_ident_collision",
                    f"页面 {page_name} 的控件 C 标识冲突：{exc}",
                    dsl_path=dsl_path, page_id=page_name, widget_id=wid,
                    property="id", revision=revision,
                ))
                c_ident = page_reg.sanitize(wid)

            def _record_binding(prop: str, key: str, source_field: str) -> None:
                kind = "text" if prop in {"text", "label", "options"} else prop
                if kind not in {"text", "value", "checked", "visible", "enabled", "asset", "bg_color", "text_color"}:
                    return
                bucket = seen_bindings.setdefault(kind, {})
                token = _enum_token(f"{prefix}_{kind.upper()}", key)
                prev = bucket.get(token)
                if prev is not None and prev != key:
                    findings.append(_issue(
                        "error", "codegen", "codegen.binding_enum_collision",
                        f"页面 {page_name} 的 {kind} 绑定键名折叠后冲突：{prev!r} 与 {key!r} 均生成枚举 {token}",
                        dsl_path=f"{dsl_path}/{source_field}/{prop}",
                        page_id=page_name, widget_id=wid, property=source_field, revision=revision,
                    ))
                elif prev is None:
                    bucket[token] = key

            bound_props: set[str] = set()
            for field_name_src in ("binding", "bindings"):
                raw_bindings = widget.get(field_name_src) if isinstance(widget.get(field_name_src), dict) else {}
                for prop, val in raw_bindings.items():
                    key_str = ""
                    if isinstance(val, str) and val.strip():
                        key_str = val.strip()
                    elif isinstance(val, dict) and isinstance(val.get("key"), str) and val["key"].strip():
                        key_str = val["key"].strip()
                    if key_str:
                        bound_props.add(str(prop))
                        _record_binding(str(prop), key_str, field_name_src)

            for prop_name in selected_external_control_properties(widget):
                if prop_name not in bound_props:
                    _record_binding(prop_name, wid, "external_control")
                field_name = f"{page_name}_{c_ident}_{prop_name}"
                owner = f"{page_name}.{wid}.{prop_name}"
                prev_owner = seen_control_fields.get(field_name)
                if prev_owner is not None and prev_owner != owner:
                    findings.append(_issue(
                        "error", "codegen", "codegen.control_field_collision",
                        f"外部控制字段名冲突：{prev_owner} 与 {owner} 均生成字段 {field_name}",
                        dsl_path=f"{dsl_path}/external_control",
                        page_id=page_name, widget_id=wid, property="external_control", revision=revision,
                    ))
                else:
                    seen_control_fields[field_name] = owner
    return findings


def _focus_findings(project, revision):
    for collection in ("pages", "components"):
        for scope in project.get(collection, []):
            name = scope["name"]
            for index, code, message in focus_issues(scope):
                yield _issue("warning", "focus", "focus." + code, message,
                             dsl_path=f"/{collection}/{name}/widgets/{index}/focus_order",
                             page_id=name if collection == "pages" else "component:" + name,
                             widget_id=scope["widgets"][index]["id"], property="focus_order", revision=revision)


def diagnose_project(
    spec: dict[str, Any],
    *,
    resources: ProjectAssets | None = None,
    image_dir: Path | None = None,
    generator: str | None = None,
    revision: int = 0,
    include_pass: bool = False,
    missing_asset_level: str = "error",
) -> list[GenerationIssue]:
    resources = _resource_context(resources, image_dir)
    findings: list[GenerationIssue] = []
    structure_issue: GenerationIssue | None = None
    try:
        validate_spec(spec)
    except ValueError as exc:
        structure_issue = _structure_issue_from_exc(exc, revision=revision)

    try:
        project = normalize_project(spec, copy_data=False)
    except Exception:  # noqa: BLE001
        if structure_issue is not None:
            findings.append(structure_issue)
        return _unique(findings)

    try:
        generator = f"v{resolve_generation_target(project, generator)}"
    except ValueError as exc:
        structure_issue = _structure_issue_from_exc(exc, revision=revision)
        generator = "v2"

    # validate_spec 的事件类错误改由页面/组件专项检查产出（带 page_id / 焦点字段）。
    data_findings = _check_data_contract(project, revision=revision)
    if any(item.level == "error" for item in data_findings):
        # validate_spec reports only the first failure.  The structured rows
        # below carry the point, component and precise DSL path instead.
        structure_issue = None
    findings.extend(data_findings)
    if structure_issue is not None and structure_issue.code not in _EVENT_STRUCTURE_CODES:
        findings.append(structure_issue)

    targets = _EventTargets(project)
    backend = capability_backend(generator)
    lvgl_version = str(project.get("lvgl_version"))
    for page_id, widget, dsl_path in _iter_page_widgets(project):
        findings.extend(_check_event_targets(targets, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, lvgl_version=lvgl_version, revision=revision, backend=backend))
        findings.extend(_check_widget_values(page_id, widget, dsl_path, generator=generator, lvgl_version=lvgl_version, revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, resources, revision=revision, missing_file_level=missing_asset_level,
        ))

    # 组件定义：完整事件/能力/资源检查，page_id 使用 component:<name> 以便定位。
    for comp_name, widget, dsl_path in _iter_component_widgets(project):
        page_id = f"component:{comp_name}"
        findings.extend(_check_event_targets(targets, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, lvgl_version=lvgl_version, revision=revision, backend=backend))
        findings.extend(_check_widget_values(page_id, widget, dsl_path, generator=generator, lvgl_version=lvgl_version, revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, resources, revision=revision, missing_file_level=missing_asset_level,
        ))
    findings.extend(_check_image_outputs(project, revision=revision))
    findings.extend(_check_cjk_font_coverage(project, revision=revision))
    findings.extend(_check_named_fonts(project, resources, revision=revision))
    findings.extend(_check_glyph_coverage(project, resources, revision=revision))
    findings.extend(_check_codegen_identifier_collisions(project, revision=revision))
    if structure_issue is None:
        findings.extend(_focus_findings(project, revision))
        findings.extend(_budget_findings(project, resources, revision))

    if structure_issue is not None and any(
            item is not structure_issue and item.dsl_path and item.message == structure_issue.message for item in findings):
        # validate_spec stops at the first problem; the located row above already reports it.
        findings = [item for item in findings if item is not structure_issue]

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


def diagnose_project_incremental(
    spec: dict[str, Any],
    *,
    previous_spec: dict[str, Any] | None = None,
    previous_issues: list[GenerationIssue] | None = None,
    change_set: dict[str, Any] | None = None,
    resources: ProjectAssets | None = None,
    image_dir: Path | None = None,
    generator: str | None = None,
    revision: int = 0,
    include_pass: bool = False,
    missing_asset_level: str = "error",
) -> list[GenerationIssue]:
    """Refresh only diagnostics affected by a local document change.

    Diagnostics are intentionally conservative: structural or unknown changes
    fall back to :func:`diagnose_project`.  For a hot property edit we retain
    findings for untouched pages/components and re-run the same checks only for
    the changed scope.  This keeps ordinary text/geometry edits proportional to
    one page instead of the complete project while preserving the existing
    diagnostic output and revision metadata.
    """
    resources = _resource_context(resources, image_dir)
    if not previous_spec or previous_issues is None or not change_set:
        return diagnose_project(
            spec,
            resources=resources,
            generator=generator,
            revision=revision,
            include_pass=include_pass,
            missing_asset_level=missing_asset_level,
        )
    kinds = {str(item) for item in (change_set.get("kinds") or [])}
    if change_set.get("full") or change_set.get("structural") or "structure" in kinds:
        return diagnose_project(
            spec,
            resources=resources,
            generator=generator,
            revision=revision,
            include_pass=include_pass,
            missing_asset_level=missing_asset_level,
        )

    try:
        target = resolve_generation_target(spec, generator)
        if target != resolve_generation_target(previous_spec, generator) or project_target(spec) != project_target(previous_spec):
            return diagnose_project(
                spec, resources=resources, generator=generator, revision=revision,
                include_pass=include_pass, missing_asset_level=missing_asset_level,
            )
        generator = f"v{target}"
        project = normalize_project(spec, copy_data=False)
    except Exception:
        return diagnose_project(
            spec,
            resources=resources,
            generator=generator,
            revision=revision,
            include_pass=include_pass,
            missing_asset_level=missing_asset_level,
        )

    if "data" in kinds or "data_contract" in kinds or "binding" in kinds:
        return diagnose_project(
            spec,
            resources=resources,
            generator=generator,
            revision=revision,
            include_pass=include_pass,
            missing_asset_level=missing_asset_level,
        )

    changed_pages = {str(item) for item in (change_set.get("pages") or []) if item}
    changed_widget_ids = {str(item) for item in (change_set.get("widget_ids") or []) if item}
    if not changed_pages and not changed_widget_ids:
        # A hot top-level change (for example the screen size) is not scoped to
        # one widget, and is cheap/safe to handle through the regular path.
        return diagnose_project(
            spec,
            resources=resources,
            generator=generator,
            revision=revision,
            include_pass=include_pass,
            missing_asset_level=missing_asset_level,
        )

    # A changed widget may be referenced by an event on another page.  Keep
    # those pages in scope as well; this is still much smaller than a project
    # wide pass for ordinary style/geometry edits.
    for page_id, widget, _path in _iter_page_widgets(project):
        events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
        if any(
            isinstance(event, dict) and str(event.get("target") or "") in changed_widget_ids
            for event in events.values()
        ):
            changed_pages.add(page_id)
    for comp_name, widget, _path in _iter_component_widgets(project):
        events = widget.get("events") if isinstance(widget.get("events"), dict) else {}
        if any(
            isinstance(event, dict) and str(event.get("target") or "") in changed_widget_ids
            for event in events.values()
        ):
            changed_pages.add(f"component:{comp_name}")

    findings: list[GenerationIssue] = []
    # Preserve global reachability findings and untouched scope findings.  They
    # are immutable values; only the revision is refreshed for the new model.
    for issue in previous_issues:
        scope = str(issue.page_id or "")
        if scope in changed_pages or issue.widget_id in changed_widget_ids or (issue.code == "image.output_conflict" or issue.code.startswith("font.")) or issue.stage in {"budget", "focus"}:
            continue
        findings.append(replace(issue, revision=revision))

    targets = _EventTargets(project)
    for page_id, widget, dsl_path in _iter_page_widgets(project):
        if page_id not in changed_pages and not (str(widget.get("id") or "") in changed_widget_ids):
            continue
        findings.extend(_check_event_targets(targets, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, lvgl_version=str(project.get("lvgl_version")), revision=revision))
        findings.extend(_check_widget_values(page_id, widget, dsl_path, generator=generator, lvgl_version=str(project.get("lvgl_version")), revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, resources, revision=revision, missing_file_level=missing_asset_level,
        ))
    for comp_name, widget, dsl_path in _iter_component_widgets(project):
        page_id = f"component:{comp_name}"
        if page_id not in changed_pages and str(widget.get("id") or "") not in changed_widget_ids:
            continue
        findings.extend(_check_event_targets(targets, page_id, widget, dsl_path, revision=revision))
        findings.extend(_check_capability_fields(page_id, widget, dsl_path, generator=generator, lvgl_version=str(project.get("lvgl_version")), revision=revision))
        findings.extend(_check_widget_values(page_id, widget, dsl_path, generator=generator, lvgl_version=str(project.get("lvgl_version")), revision=revision))
        findings.extend(_check_assets(
            page_id, widget, dsl_path, resources, revision=revision, missing_file_level=missing_asset_level,
        ))
    findings.extend(_check_image_outputs(project, revision=revision))
    findings.extend(_check_cjk_font_coverage(project, revision=revision))
    findings.extend(_check_named_fonts(project, resources, revision=revision))
    findings.extend(_check_glyph_coverage(project, resources, revision=revision))
    findings.extend(_budget_findings(project, resources, revision))
    findings.extend(_focus_findings(project, revision))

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
        # The projection carries the revision once. Per row it made every edit
        # resend an unchanged list (and rebuild the issues panel).
        data.pop("revision", None)
        # 兼容旧前端 level 中文显示
        data["level_zh"] = {"error": "错误", "warning": "警告", "info": "信息"}.get(item.level, item.level)
        rows.append(data)
    return rows


def has_errors(issues: Iterable[GenerationIssue]) -> bool:
    return any(item.level == "error" for item in issues)
