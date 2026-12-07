#!/usr/bin/env python3
"""Deterministic backend interaction benchmark for the 4×500 fixture.

This complements the WebView2 benchmark: it measures the Python/editor side
without requiring a desktop session, while keeping the exact command sequence
used by the UI (property patch, undo/redo, and page switch).
"""
from __future__ import annotations

import json
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from scripts.benchmarks.bench_editor_scale import build_multi_page_spec
from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "perf"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * p
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] * (1.0 - (rank - lo)) + ordered[hi] * (rank - lo)


def timed(fn: Callable[[], Any], rounds: int) -> dict[str, float]:
    samples: list[float] = []
    for _ in range(max(1, rounds)):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return {
        "p50_ms": round(percentile(samples, 0.50), 3),
        "p95_ms": round(percentile(samples, 0.95), 3),
        "max_ms": round(max(samples), 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "samples": len(samples),
    }


def create_service(spec: dict[str, Any]) -> EditorService:
    recovery_root = Path(tempfile.mkdtemp(prefix="bench_interactions_rec_"))
    with mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)):
        with mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]):
            service = EditorService()
    service._load_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", mark_saved=True)
    service.bind_ui(lambda _message: None)
    service.current_page = "page_0"
    service.selected_ids = ["p0_btn_42"]
    service.selected_widget = "p0_btn_42"
    # Keep this benchmark focused on document/transaction/projection work;
    # renderer and WASM compilation have their own fixture and asynchronous
    # metrics.  The production path still invokes render_preview normally.
    service.render_preview = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    # Warm the projection/cache before timing user actions.
    service.ui_state(include_scene=False, include_analysis=False, lean=True)
    return service


def measure(rounds: int = 30) -> dict[str, Any]:
    spec = build_multi_page_spec(2000, 4)
    service = create_service(spec)
    service.ui_state(include_scene=False, include_analysis=False, lean=True)

    interaction_counter = 0

    def edit_once() -> None:
        nonlocal interaction_counter
        interaction_counter += 1
        service.apply_widget_patch(
            {"text": f"edited {interaction_counter}"},
            interaction_id=f"bench-{interaction_counter}",
        )

    def undo_redo_once() -> None:
        service._undo_edit()
        service._redo_edit()

    def switch_page() -> None:
        target = "page_1" if service.current_page == "page_0" else "page_0"
        service._select_page(target)
        service.ui_state(include_scene=False, include_analysis=False, lean=True)

    result = {
        "fixture": {"total_widgets": 2000, "pages": 4, "widgets_per_page": 500},
        "property_edit": timed(edit_once, rounds),
        "undo_redo": timed(undo_redo_once, rounds),
        "page_switch": timed(switch_page, max(3, min(rounds, 10))),
    }
    # Memory is sampled separately so tracemalloc instrumentation does not
    # distort the latency numbers above.
    tracemalloc.start()
    before_current, before_peak = tracemalloc.get_traced_memory()
    for _ in range(max(3, min(rounds, 10))):
        edit_once()
    after_current, after_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    result["memory"] = {
        "traced_current_before_bytes": before_current,
        "traced_current_after_bytes": after_current,
        "traced_peak_before_bytes": before_peak,
        "traced_peak_after_bytes": after_peak,
        "current_growth_bytes": after_current - before_current,
    }
    result["gates"] = {
        "property_p95_le_80ms": result["property_edit"]["p95_ms"] <= 80.0,
        "undo_redo_p95_le_150ms": result["undo_redo"]["p95_ms"] <= 150.0,
        "page_switch_p95_le_250ms": result["page_switch"]["p95_ms"] <= 250.0,
    }
    return result


def main() -> int:
    report = measure()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "editor_interaction_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {path}")
    return 0 if all(report["gates"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
