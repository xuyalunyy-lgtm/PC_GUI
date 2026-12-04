"""Three-way review of visual edits. Widget identity is scoped to a page or component."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
import math
import re

from domain.lvgl_targets import project_target, unsupported_widget_setting
from domain.project import STYLE_PROPERTIES, widget_parent_id, widgets_by_id


def _scopes(project: dict) -> dict:
    return {(group, scope["name"]): widgets_by_id(scope.get("widgets", []))
            for group in ("pages", "components") for scope in project.get(group, [])}


def _appearance(widget: dict) -> dict:
    values = {("style", key): value for key, value in widget.get("style", {}).items()
              if key in STYLE_PROPERTIES or key in {"knob_color", "indicator_color"}}
    for rule in widget.get("styles", []):
        selector = ("styles", rule.get("part", "main"), rule.get("state", "default"))
        for key, value in rule.get("props", {}).items():
            if key in STYLE_PROPERTIES:
                values[(*selector, key)] = value
    return values


def _visual_values(widget: dict) -> dict:
    values = _appearance(widget)
    for key in ("x", "y", "width", "height", "text", "image_align"):
        if key in widget:
            values[(key,)] = widget[key]
    layout = widget.get("layout") or {}
    for key in ("row_gap", "column_gap"):
        if key in layout:
            values[("layout", key)] = layout[key]
    return values


def _identity(widget: dict) -> tuple:
    return widget["type"], widget_parent_id(widget), widget.get("component")


def _write_field(widget: dict, path: tuple, value) -> None:
    if path[0] == "styles":
        _, part, state, key = path
        rules = widget.setdefault("styles", [])
        matching = [rule for rule in rules if rule.get("part", "main") == part and rule.get("state", "default") == state]
        overrides = [rule for rule in matching if key in rule.get("props", {})]
        if value is None:
            for rule in overrides:
                del rule["props"][key]
                if not rule["props"] and set(rule) <= {"part", "state", "props"}:
                    rules.remove(rule)
            if not rules:
                del widget["styles"]
        elif matching:
            (overrides or matching)[-1].setdefault("props", {})[key] = value
        else:
            rules.append({"part": part, "state": state, "props": {key: value}})
    else:
        target = widget if len(path) == 1 else widget.setdefault(path[0], {})
        if value is None:
            target.pop(path[-1], None)
            if target is not widget and not target:
                del widget[path[0]]
        else:
            target[path[-1]] = value


@dataclass
class DesignReview:
    changes: list[dict] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def _compare(self, scope, widget, before, current, proposed, *, managed=False, layout_changed=False,
                 size_changed=False, major="9"):
        # Append new part/state selectors in design order; their cascade can be order-sensitive.
        for path in dict.fromkeys((*proposed, *before)):
            old, local, new = before.get(path), current.get(path), proposed.get(path)
            if new == old or new == local:
                continue
            reason = ""
            if widget.get("locked"):
                reason = "控件已锁定"
            elif size_changed and path[0] in {"x", "y", "width", "height", "layout"}:
                reason = "原稿、新稿与当前设计尺寸不一致"
            elif managed and path in {("x",), ("y",)}:
                reason = "坐标由父布局管理"
            elif layout_changed and path[0] == "layout":
                reason = "布局类型已改变"
            elif path[0] == "layout" and new is not None and type(new) is not int:
                reason = "间距需要整数像素"
            elif path == ("text",) and new is not None and not isinstance(new, str):
                reason = "文字需要字符串"
            elif path == ("image_align",):
                unsupported = unsupported_widget_setting(major, {**widget, "image_align": new})
                if unsupported:
                    reason = unsupported[1]
            elif path[0] in {"x", "y", "width", "height"} and new is not None:
                pixels = type(new) in (int, float) and math.isfinite(new)
                size = path[0] in {"width", "height"}
                relative = isinstance(new, str) and (new in {"content", "auto"} or re.fullmatch(r"\d+(?:\.\d+)?%", new))
                if not pixels and not (size and relative):
                    reason = "位置需要像素值，尺寸需要像素、百分比或内容尺寸"
            self.changes.append({"group": scope[0], "scope": scope[1], "id": widget["id"], "field": path,
                                 "old": old, "current": local, "new": new, "blocked": reason, "conflict": local != old})

    def candidate(self, project: dict, selected: list[int]) -> dict:
        if not isinstance(selected, list) or not selected:
            raise ValueError("请勾选要应用的差异")
        if any(type(i) is not int or not 0 <= i < len(self.changes) for i in selected) or len(set(selected)) != len(selected):
            raise ValueError("选择的差异无效，请重新比较")
        candidate = deepcopy(project)
        scopes = _scopes(candidate)
        for i in sorted(selected):
            row = self.changes[i]
            if row["blocked"]:
                raise ValueError(row["blocked"])
            widget = scopes[row["group"], row["scope"]][row["id"]]
            _write_field(widget, row["field"], row["new"])
        return candidate


def compare_designs(original: dict, updated: dict, project: dict) -> DesignReview:
    base, incoming, live = (_scopes(doc) for doc in (original, updated, project))
    review = DesignReview()
    major = project_target(project).major
    sizes = {(doc["screen"]["width"], doc["screen"]["height"]) for doc in (original, updated, project)}
    for scope in sorted(base.keys() | incoming.keys()):
        label = ("公共组件 " if scope[0] == "components" else "页面 ") + scope[1]
        if scope not in base or scope not in incoming or scope not in live:
            review.skipped.append(f"{label}：范围新增、已删除或未匹配")
            continue
        common = base[scope].keys() & incoming[scope].keys()
        if [wid for wid in base[scope] if wid in common] != [wid for wid in incoming[scope] if wid in common]:
            review.skipped.append(f"{label}：控件顺序有变，保留当前工程的叠放顺序")
        for wid in sorted(base[scope].keys() | incoming[scope].keys()):
            old, new, current = (items[scope].get(wid) for items in (base, incoming, live))
            if old is None or new is None:
                review.skipped.append(f"{label} / {wid}：不自动增删控件")
                continue
            if _identity(old) != _identity(new):
                review.skipped.append(f"{label} / {wid}：控件类型、父级或组件引用有变")
                continue
            before, proposed = _visual_values(old), _visual_values(new)
            if before == proposed:
                continue
            if current is None or _identity(old) != _identity(current):
                review.skipped.append(f"{label} / {wid}：当前工程没有同一目标")
                continue
            parents = (items[scope].get(widget_parent_id(old), {}) for items in (base, incoming, live))
            managed = any((p.get("layout") or {}).get("type") in {"flex", "grid"} for p in parents)
            layouts = {(w.get("layout") or {}).get("type") for w in (old, new, current)}
            review._compare(scope, current, before, _visual_values(current), proposed,
                            managed=managed, layout_changed=len(layouts) != 1, size_changed=len(sizes) != 1, major=major)
    return review


def review_appearance(project: dict, source: dict, scope: tuple, target_ids: list[str]) -> DesignReview:
    """Reuse explicit style properties only; target-only overrides remain local."""
    scopes = _scopes(project)
    widget = scopes.get((source.get("group"), source.get("scope")), {}).get(source.get("id"))
    if not widget or not target_ids:
        raise ValueError("请选择外观来源和目标控件")
    source_values = _appearance(widget)
    review = DesignReview()
    for wid in target_ids:
        target = scopes.get(scope, {}).get(wid)
        if not target or target["type"] != widget["type"]:
            raise ValueError("复用外观需要同类型的控件")
        current = _appearance(target)
        review._compare(scope, target, current, current, {**current, **source_values})
    return review


def instance_counts(project: dict) -> dict:
    return dict(Counter(widget["component"] for page in project["pages"]
                        for widget in page.get("widgets", []) if widget.get("type") == "component"))
