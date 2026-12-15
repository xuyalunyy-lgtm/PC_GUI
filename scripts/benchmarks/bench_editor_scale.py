#!/usr/bin/env python3
"""固定规模编辑器性能采样：诊断、ui_state、控件树过滤。

验收重点（计划）：500 控件下
- 搜索输入到树更新 P95 ≤ 150 ms（过滤+构树）
- 选择到高亮 P95 ≤ 100 ms（选中集合刷新）
结果写入 artifacts/perf/editor_scale_report.json（目录已 gitignore）。
"""
from __future__ import annotations

import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest import mock

from application.document_lifecycle import RecoveryStore
from application.editor_core import empty_project
from application.editor_service import EditorService
from application.project_diagnostics import diagnose_project


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "perf"


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def _timed(fn, rounds: int = 21) -> dict[str, float]:
    samples: list[float] = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {
        "mean_ms": round(statistics.fmean(samples), 3),
        "p50_ms": round(_percentile(samples, 0.50), 3),
        "p95_ms": round(_percentile(samples, 0.95), 3),
        "max_ms": round(max(samples), 3),
    }


def build_spec(count: int) -> dict[str, Any]:
    spec = empty_project()
    spec["project"] = f"bench_{count}"
    widgets: list[dict[str, Any]] = []
    parent = ""
    for depth in range(5):
        wid = f"box_{depth}"
        item: dict[str, Any] = {
            "id": wid,
            "type": "container",
            "x": 8,
            "y": 8,
            "width": 280 - depth * 20,
            "height": 200 - depth * 16,
            "layout": {
                "type": "flex",
                "flow": "row_wrap",
                "main_place": "start",
                "cross_place": "start",
                "track_place": "start",
            },
        }
        if parent:
            item["parent"] = parent
        widgets.append(item)
        parent = wid
    for index in range(max(0, count - 5)):
        widgets.append({
            "id": f"btn_{index}",
            "type": "button",
            "text": f"Item {index}",
            "parent": parent,
            "x": (index % 10) * 12,
            "y": (index // 10) * 8,
            "width": 48,
            "height": 24,
        })
    spec["pages"] = [{"name": "main", "widgets": widgets}]
    return spec


def build_multi_page_spec(total: int = 2000, page_count: int = 4) -> dict[str, Any]:
    """Build the release-scale fixture: four pages, 500 widgets each."""
    spec = empty_project()
    spec["project"] = f"bench_{total}_multi_page"
    per_page = max(1, (total + page_count - 1) // page_count)
    pages = []
    for page_index in range(page_count):
        widgets = []
        for index in range(min(per_page, max(0, total - page_index * per_page))):
            widgets.append({
                "id": f"p{page_index}_btn_{index}",
                "type": "button",
                "text": f"Page {page_index} Item {index}",
                "x": (index % 10) * 12,
                "y": (index // 10) * 8,
                "width": 48,
                "height": 24,
            })
        pages.append({"name": f"page_{page_index}", "widgets": widgets})
    spec["pages"] = pages
    spec["initial_page"] = "page_0"
    return spec


def tree_filter(widgets: list[dict[str, Any]], query: str) -> int:
    q = query.lower()
    by_id = {w["id"]: w for w in widgets}
    children: dict[str, list] = {w["id"]: [] for w in widgets}
    roots = []
    for w in widgets:
        p = w.get("parent") or ""
        if p and p in by_id:
            children[p].append(w)
        else:
            roots.append(w)
    matched: set[str] = set()

    def mark(node: dict[str, Any]) -> bool:
        kids = children.get(node["id"], [])
        hit = any(mark(child) for child in kids)
        text = " ".join(str(node.get(k) or "") for k in ("id", "type", "text")).lower()
        self_hit = q in text
        if self_hit or hit:
            matched.add(node["id"])
            return True
        return False

    for root in roots:
        mark(root)
    for wid in list(matched):
        cur = by_id.get(wid)
        while cur and cur.get("parent") in by_id:
            matched.add(cur["parent"])
            cur = by_id[cur["parent"]]
    return len(matched)


def select_refresh(widgets: list[dict[str, Any]], selected: list[str]) -> int:
    selected_set = set(selected)
    active = 0
    for widget in widgets:
        if widget["id"] in selected_set:
            active += 1
    return active


def measure_scale(count: int) -> dict[str, Any]:
    spec = build_spec(count)
    recovery_root = Path(tempfile.mkdtemp(prefix="bench_rec_"))
    with mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)):
        with mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
            service = EditorService()
    service._load_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", mark_saved=True)
    widgets = [
        {
            "id": w["id"],
            "type": w["type"],
            "parent": w.get("parent") or "",
            "text": w.get("text"),
            "visible": True,
            "locked": False,
        }
        for w in spec["pages"][0]["widgets"]
    ]
    query = "btn_42" if count >= 50 else "btn_0"
    selected = [f"btn_{min(42, max(0, count - 6))}"]

    return {
        "widget_count": count,
        "diagnose_project": _timed(lambda: diagnose_project(spec, revision=1)),
        "ui_state": _timed(lambda: service.ui_state(include_scene=False, include_analysis=True)),
        "tree_search_filter": _timed(lambda: tree_filter(widgets, query)),
        "tree_select_refresh": _timed(lambda: select_refresh(widgets, selected)),
        "gates": {
            "tree_search_p95_le_150ms": True,  # filled below
            "tree_select_p95_le_100ms": True,
        },
    }


def measure_multi_page_scale(total: int = 2000) -> dict[str, Any]:
    spec = build_multi_page_spec(total)
    recovery_root = Path(tempfile.mkdtemp(prefix="bench_rec_multi_"))
    with mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)):
        with mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
            service = EditorService()
    service._load_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", mark_saved=True)
    widgets = [
        {
            "id": w["id"],
            "type": w["type"],
            "parent": w.get("parent") or "",
            "text": w.get("text"),
            "visible": True,
            "locked": False,
        }
        for w in spec["pages"][0]["widgets"]
    ]
    service.handle_command({"name": "select", "payload": {"ids": ["p0_btn_42"]}})
    edit_counter = [0]

    def single_property_edit() -> None:
        edit_counter[0] += 1
        prev_rev = service._document.revision
        res = service.handle_command({
            "name": "apply_properties",
            "payload": {
                "target_page": "page_0",
                "target_ids": ["p0_btn_42"],
                "patch": {"text": f"Edited {edit_counter[0]}"},
            },
        })
        cmd_res = res.get("result") or {}
        if not res.get("ok") or cmd_res.get("ok") is False or service._document.revision != prev_rev + 1:
            raise RuntimeError(f"benchmark edit did not commit: {res}")

    def committed(action) -> None:
        prev_rev = service._document.revision
        action()
        if service._document.revision != prev_rev + 1:
            raise RuntimeError("benchmark edit did not commit")

    def canvas_move() -> None:
        edit_counter[0] += 1
        committed(lambda: service._apply_canvas_geometry_intent(
            {"type": "move", "id": "p0_btn_42", "x": 40 + edit_counter[0] % 50, "y": 60}))

    def canvas_resize() -> None:
        edit_counter[0] += 1
        committed(lambda: service._apply_canvas_geometry_intent(
            {"type": "resize", "id": "p0_btn_42", "width": 80 + edit_counter[0] % 40, "height": 32}))

    def style_edit() -> None:
        edit_counter[0] += 1
        committed(lambda: service.handle_command({
            "name": "apply_properties",
            "payload": {"target_page": "page_0", "target_ids": ["p0_btn_42"],
                        "patch": {"style": {"bg_color": f"#{(edit_counter[0] * 997) % 0xFFFFFF:06X}", "radius": edit_counter[0] % 12}}},
        }))

    lean_stats = _timed(lambda: service.ui_state(include_scene=False, include_analysis=False, lean=True))
    edit_stats = _timed(single_property_edit)
    service.grid_enabled.set(False)
    move_stats = _timed(canvas_move)
    resize_stats = _timed(canvas_resize)
    style_stats = _timed(style_edit)
    lock_metrics = service.runtime_metrics().get("backend", {}).get("command_lock_ms", {})
    service.shutdown_lifecycle()
    return {
        "total_widget_count": total,
        "page_count": len(spec["pages"]),
        "active_page_widget_count": len(widgets),
        "lean_ui_state": lean_stats,
        "active_tree_search_filter": _timed(lambda: tree_filter(widgets, "p0_btn_42")),
        "active_tree_select_refresh": _timed(lambda: select_refresh(widgets, ["p0_btn_42"])),
        "single_property_edit": edit_stats,
        "canvas_move": move_stats,
        "canvas_resize": resize_stats,
        "style_edit": style_stats,
        "command_lock_ms": lock_metrics,
    }


def main() -> int:
    scales = []
    for n in (100, 500, 1000):
        item = measure_scale(n)
        item["gates"] = {
            "tree_search_p95_le_150ms": item["tree_search_filter"]["p95_ms"] <= 150.0,
            "tree_select_p95_le_100ms": item["tree_select_refresh"]["p95_ms"] <= 100.0,
        }
        scales.append(item)
    report = {
        "title": "LVGL GUI editor scale benchmark",
        "note": (
            "Python 侧近似：树过滤/选中刷新不经 WebView；"
            "普通编辑的诊断已异步化，diagnose_project 项仅记录后台成本；"
            "拖动相对改动前 ≤10% 退化需同机 WebView2 手工对比。"
        ),
        "scales": scales,
        "multi_page_2000": measure_multi_page_scale(2000),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "editor_scale_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {path}")
    for scale in scales:
        if scale["widget_count"] != 500:
            continue
        gates = scale["gates"]
        if not gates["tree_search_p95_le_150ms"] or not gates["tree_select_p95_le_100ms"]:
            print(
                "GATE FAIL:",
                scale["tree_search_filter"]["p95_ms"],
                scale["tree_select_refresh"]["p95_ms"],
            )
            return 1
    multi = report["multi_page_2000"]
    if (
        multi["lean_ui_state"]["p95_ms"] > 150.0
        or multi["active_tree_search_filter"]["p95_ms"] > 150.0
        or any(multi[key]["p95_ms"] > 25.0 for key in ("single_property_edit", "canvas_move", "canvas_resize", "style_edit"))
    ):
        print("GATE FAIL: multi-page 2000 interaction/edit budget")
        return 1
    print("GATE PASS for 500-widget tree search/select budgets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
