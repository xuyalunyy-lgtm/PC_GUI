#!/usr/bin/env python3
"""Release-mode and WebView2 automation contract tests (no GUI required)."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.editor_service import EditorService
import desktop.webview2_embed as wv
from scripts.automation import scale_matrix
from scripts.automation.daily_fixture import ASSET_NAME, stage_daily_project
from scripts.automation.webview2_automation import _check_soak_process
from scripts.automation.webview2_automation import _baseline_failures, build_scenario, main, markdown_summary, validate_report


def _passing_report(scenario: dict) -> dict:
    rounds = scenario["rounds"]
    return {
        "host": {"elapsed_ms": 1200, "working_set_bytes": 100, "error": None},
        "browser": {
            "ok": True,
            "run_id": scenario["run_id"], "active_page": "page_0",
            "rounds": rounds, "stress_cycles": scenario["stress_cycles"],
            "fixture_page_widget_counts": [len(page["widgets"]) for page in scenario["project"]["pages"]],
            "browser_errors": [], "frame_count": 500,
            "bridge": {"transport": "webview2", "revision_discontinuities": 0},
            "revision": 42,
            "revision_continuous": True,
            "stale_guard_ok": True,
            "data_arbitration_ok": True,
            "long_frame_ratio": 0.01,
            "cold_start_to_editable_ms": 100,
            "frontend": {
                "overlay_ms": {"count": 120, "p95": 10}, "frame_current": True,
                "scene_document_revision": 42, "painted_document_revision": 42,
                "requested_generation": 17, "painted_generation": 17,
                "scene_runtime_revision": 2, "painted_runtime_revision": 2,
                "scene_page": "page_0", "painted_page": "page_0",
                "scene_resource_scope": "asset-scope", "painted_resource_scope": "asset-scope",
            },
            "timings": {
                name: {"count": rounds * multiplier, "p95_ms": 20}
                for name, multiplier in (
                    ("property_feedback", 1), ("property_commit", 1), ("select", 1), ("search", 1),
                    ("binding_preflight", 1), ("source_explain", 1), ("page_overlay", 1), ("page_wasm", 1),
                    ("navigation", 1), ("resize", 8),
                )
            },
        },
    }


def _scale_report(scenario):
    report = _passing_report(scenario)
    browser = report["browser"]
    timings = browser["timings"]
    for key in ("binding_preflight", "source_explain"):
        del timings[key]
    if scenario["layout"] == "1x2000":
        del timings["page_overlay"], timings["page_wasm"]
    for key in ("property_wasm", "resize_wasm"):
        timings[key] = {"count": scenario["rounds"], "p95_ms": 30}
    release = scenario["project"]["lvgl_release"]
    browser.update(data_arbitration_ok=None, reorder_undo_ok=True, rollback_checks=scenario["stress_cycles"] // 5,
                   final_frame_ms=25, scale_matrix_version=1, release=release)
    browser["frontend"].update(painted_lvgl_release=release, scene_lvgl_release=release)
    report.update(passed=True, harness={
        "target": "source", "fixture_sha256": "fixture", "platform": "Windows", "machine": "local",
        "layout": scenario["layout"], "rounds": scenario["rounds"], "stress_cycles": scenario["stress_cycles"],
        "release": release, "viewport": scenario["viewport"], "matrix_version": 1, "run_id": scenario["run_id"],
        "process": {"tree_peak_working_set_bytes": 3145728, "tree_max_processes": 4, "tree_samples": 20},
    })
    return report


def _interaction_report(scenario):
    report = _scale_report(scenario)
    report["harness"].update(interaction_checks=True, baseline=None, absolute=False)
    multi = scenario["layout"] == "4x500"
    samples = {}
    checks = {"ok": True, "samples": samples, "timings": {}, "original_page_wasm": []}
    report["browser"]["interaction_checks"] = checks
    for i in range(scenario["rounds"]):
        selected = f"page_{i % 4}" if multi else "page_0"
        order = [("original_select", 42)]
        if multi:
            order.extend([("after_page", 59), ("page_followup", 119)])
        order.extend([("same_page", 89), ("same_page", 149), ("reselect", 149), ("tree", 147)])
        for seq, (name, widget) in enumerate(order):
            samples.setdefault(name, []).append({
                "page": selected, "id": f"p{selected[-1]}_btn_{widget}", "projection_sequence": i * 10 + seq,
                "transport": "command" if name == "tree" else "intent", "elapsed_ms": 20,
                "dispatch_ms": 1, "reply_ms": 5, "panel_ms": 4, "frame_ms": 10,
            })
        if multi:
            checks["original_page_wasm"].append({"round": i + 1, "elapsed_ms": 20, "page": selected})
            for offset, name in enumerate(("chinese_away", "chinese_return")):
                generation = 20 + 3 * i + offset
                samples.setdefault(name, []).append({
                    "page": selected if offset else f"page_{(i+1) % 4}", "id": samples["tree"][i]["id"],
                    "text": f"即时切页{i}", "revision": 43 + i, "runtime_revision": 3 + 2 * i + offset,
                    "scope": "asset-scope", "release": scenario["project"]["lvgl_release"], "elapsed_ms": 20,
                    "generation": generation, "previous_generation": generation - 1, "visible": True, "frame_current": True,
                })
    if multi:
        checks["first_page_wasm"] = checks["slowest_page_wasm"] = checks["original_page_wasm"][0]
    for name, rows in samples.items():
        checks["timings"][name] = {"count": len(rows), "p50_ms": 20, "p95_ms": 20, "max_ms": 20}
    return report


class InteractionCheckTests(unittest.TestCase):
    def test_optional_flag_keeps_the_same_fixture_and_original_gate(self):
        normal = build_scenario()
        extra = build_scenario(interaction_checks=True)
        self.assertNotIn("interaction_checks", normal)
        self.assertEqual(extra["project"], normal["project"])
        self.assertEqual(validate_report(_passing_report(normal), scenario=normal, absolute=True), [])
        self.assertIn("interaction checks missing", str(validate_report(_passing_report(extra), scenario=extra)))
        with self.assertRaises(ValueError):
            build_scenario(layout="daily", interaction_checks=True)
        with mock.patch("scripts.automation.webview2_automation.run_automation", return_value=({}, [])) as run:
            self.assertEqual(main(["--interaction-checks", "--rounds", "3", "--stress-cycles", "0"]), 0)
            self.assertTrue(run.call_args.kwargs["interaction_checks"])

    def test_three_round_smoke_checks_multiple_layouts_separately(self):
        for layout, release in (("4x500", "9.5.0"), ("4x500", "8.4.0"), ("1x2000", "8.4.0")):
            scenario = build_scenario(layout=layout, release=release, rounds=3, stress_cycles=0, interaction_checks=True)
            report = _interaction_report(scenario)
            self.assertEqual(validate_report(report, scenario=scenario), [])
            summary = markdown_summary(report, [])
            self.assertIn("真实点选", summary)
            self.assertEqual("中文输入至切出页" in summary, layout == "4x500")
            self.assertEqual(report["browser"]["timings"]["select"]["count"], 3)
            report["browser"]["interaction_checks"]["samples"]["same_page"].pop()
            self.assertIn("incomplete interaction samples", str(validate_report(report, scenario=scenario)))

    def test_real_selection_needs_a_fresh_reply_and_both_visible_wasm_generations(self):
        scenario = build_scenario(layout="4x500", rounds=3, stress_cycles=0, interaction_checks=True)
        for key, field, bad in (("tree", "transport", "intent"), ("reselect", "projection_sequence", 0),
                                ("reselect", "id", "other"), ("same_page", "panel_ms", -0.1),
                                ("after_page", "elapsed_ms", float("nan")), ("chinese_away", "visible", False),
                                ("chinese_return", "frame_current", False), ("chinese_return", "release", "8.4.0"),
                                ("chinese_return", "previous_generation", 19), ("chinese_return", "text", "旧值")):
            with self.subTest(key=key, field=field):
                report = _interaction_report(scenario)
                report["browser"]["interaction_checks"]["samples"][key][0][field] = bad
                self.assertTrue(validate_report(report, scenario=scenario))

    def test_interaction_budgets_apply_without_absolute_and_include_the_first_trip(self):
        scenario = build_scenario(layout="4x500", rounds=30, stress_cycles=0, interaction_checks=True)
        for key, limit in (("after_page", 65), ("same_page", 50), ("reselect", 50),
                           ("tree", 50), ("chinese_away", 1000), ("chinese_return", 1000)):
            with self.subTest(key=key):
                report = _interaction_report(scenario)
                checks = report["browser"]["interaction_checks"]
                rows, metric = checks["samples"][key], checks["timings"][key]
                for value in (limit, limit + .1):
                    if key.startswith("chinese_"):
                        rows[0]["elapsed_ms"] = metric["max_ms"] = value
                    else:
                        for row in rows:
                            row.update(elapsed_ms=value, frame_ms=value - 10)
                        metric.update(p50_ms=value, p95_ms=value, max_ms=value)
                    failures = validate_report(report, scenario=scenario)
                    if value == limit:
                        self.assertEqual(failures, [])
                    else:
                        self.assertIn("exceeds", str(failures))


class ResponsivenessTests(unittest.TestCase):
    def test_both_original_workloads_at_their_limits_and_just_over(self):
        for layout, release, limits in (
            ("release", "9.5.0", {"timings.select.p50_ms": 16.7, "timings.select.p95_ms": 50,
                                 "timings.page_overlay.p95_ms": 220, "timings.page_wasm.p95_ms": 350,
                                 "timings.page_wasm.max_ms": 1000}),
            ("1x2000", "8.4.0", {"timings.select.p95_ms": 25, "frontend.overlay_ms.p95": 2}),
        ):
            scenario = build_scenario(layout=layout, release=release)
            report = _passing_report(scenario) if layout == "release" else _scale_report(scenario)
            browser = report["browser"]
            browser["frontend"].update(scene_lvgl_release=release, painted_lvgl_release=release)
            for path, limit in limits.items():
                group, metric, key = path.split(".")
                browser[group][metric][key] = limit
            self.assertEqual(validate_report(report, scenario=scenario, absolute=True, responsiveness=True), [])
            for path, limit in limits.items():
                with self.subTest(path=path, layout=layout):
                    group, metric, key = path.split(".")
                    browser[group][metric][key] = limit + .01
                    self.assertEqual(validate_report(report, scenario=scenario, absolute=True), [])
                    failures = validate_report(report, scenario=scenario, responsiveness=True)
                    self.assertTrue(any(path in item and "exceeds" in item for item in failures), failures)
                    browser[group][metric][key] = limit

    def test_missing_invalid_or_inconsistent_measurements_and_incomplete_counts_fail(self):
        scenario = build_scenario()
        valid = _passing_report(scenario)
        valid["browser"]["frontend"].update(scene_lvgl_release="9.5.0", painted_lvgl_release="9.5.0")
        valid["browser"]["timings"]["select"]["p50_ms"] = 10
        valid["browser"]["timings"]["page_wasm"]["max_ms"] = 42
        self.assertEqual(validate_report(valid, scenario=scenario, responsiveness=True), [])
        for field, value in (
            ("timings.select.p50_ms", None), ("timings.select.p50_ms", True), ("timings.select.p50_ms", -1),
            ("timings.page_wasm.max_ms", "10"), ("timings.page_wasm.max_ms", float("nan")),
            ("timings.page_wasm.max_ms", float("inf")), ("timings.page_wasm.max_ms", 19),
            ("timings.select.p95_ms", 9), ("timings.page_overlay.count", 29), ("timings.select.count", 29),
            ("timings.page_wasm.count", 29), ("timings.binding_preflight.count", 0), ("stress_cycles", 999),
            ("frontend.scene_lvgl_release", "8.4.0"), ("frontend.painted_lvgl_release", None),
            ("fixture_page_widget_counts", [2000]),
        ):
            with self.subTest(field=field, value=value):
                report = copy.deepcopy(valid)
                target = report["browser"]
                for key in field.split(".")[:-1]:
                    target = target[key]
                target[field.split(".")[-1]] = value
                self.assertTrue(validate_report(report, scenario=scenario, responsiveness=True))
        del scenario["project"]["pages"][0]["widgets"][0]["binding"]
        self.assertIn("original project fixture", str(validate_report(valid, scenario=scenario, responsiveness=True)))

    def test_single_page_requires_overlay_samples_and_optional_checks_are_independent(self):
        scenario = build_scenario(layout="1x2000", release="8.4.0", interaction_checks=True)
        report = _interaction_report(scenario)
        report["harness"]["responsiveness"] = True
        overlay = report["browser"]["frontend"]["overlay_ms"]
        overlay["p95"] = 1.9
        self.assertEqual(validate_report(report, scenario=scenario, responsiveness=True), [])
        self.assertIn("frontend.overlay_ms.p95", markdown_summary(report, []))
        overlay["count"] = 29
        self.assertIn("overlay_ms.count", str(validate_report(report, scenario=scenario, responsiveness=True)))
        overlay["count"] = 120
        overlay["p50"] = 2
        self.assertIn("inconsistent percentiles", str(validate_report(report, scenario=scenario, responsiveness=True)))
        overlay["p50"] = 1
        del report["browser"]["interaction_checks"]
        self.assertIn("interaction checks missing", str(validate_report(report, scenario=scenario, responsiveness=True)))

    def test_cli_rejects_short_runs_and_wrong_layout_or_sdk_before_launch(self):
        with mock.patch("scripts.automation.webview2_automation.platform.system", return_value="Windows"), \
             mock.patch("scripts.automation.webview2_automation._run_process") as process:
            for args in (["--rounds", "29"], ["--stress-cycles", "999"], ["--layout", "4x500"],
                         ["--layout", "daily"], ["--layout", "1x2000"], ["--release", "8.4.0"]):
                with self.subTest(args=args):
                    self.assertEqual(main(["--responsiveness", *args]), 1)
            process.assert_not_called()
        with mock.patch("scripts.automation.webview2_automation.run_automation", return_value=({}, [])) as run:
            self.assertEqual(main(["--responsiveness", "--absolute", "--interaction-checks"]), 0)
            for flag in ("responsiveness", "absolute", "interaction_checks"):
                self.assertTrue(run.call_args.kwargs[flag])


class ScaleMatrixTests(unittest.TestCase):
    def test_isolated_daily_document_has_nested_overrides_and_png_alpha(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            for layout, release in scale_matrix.DAILY_CASES:
                project = build_scenario(layout=layout, release=release)["project"]
                self.assertEqual(project["lvgl_release"], release)
                self.assertEqual([len(page["widgets"]) for page in project["pages"]], [50] * 4)
                self.assertEqual(project["components"][1]["widgets"][0]["props"]["caption"], "运行正常")
                for p, page in enumerate(project["pages"]):
                    self.assertEqual(page["widgets"][42]["styles"][0]["state"], "pressed")
                    self.assertEqual([w["id"] for w in page["widgets"][:44]], [f"p{p}_btn_{i}" for i in range(44)])
                root = Path(tmp) / release
                document = stage_daily_project(root, project)
                self.assertEqual(json.loads(document.read_bytes()), project)
                with Image.open(root / "images" / ASSET_NAME) as img:
                    self.assertEqual(img.getpixel((6, 12)), (255, 0, 255, 255))
                    self.assertEqual(img.getpixel((18, 12))[-1], 0)
                with self.assertRaises(FileExistsError):
                    stage_daily_project(root, project)

    def test_daily_checks_input_segments_frame_counts_and_existing_absolute_budgets(self):
        scenario = build_scenario(layout="daily")
        report = _scale_report(scenario)
        b = report["browser"]
        b["daily"] = dict(nested_override=True, png_alpha=True, pressed_restored=True)
        b["frame_phases"] = {
            name: dict(count=count, long_count=count // 100, p95_ms=17, long_ratio=0.01, excess_ms=8)
            for name, count in (("startup", 100), ("interaction", 200), ("stress", 200))
        }
        for key in ("input_local", "input_dispatch", "dispatch_ack", "input_ack"):
            b["timings"][key] = {"count": 30, "p95_ms": 45}
        self.assertEqual(validate_report(report, scenario=scenario, absolute=True), [])
        for key in b["daily"]:
            b["daily"][key] = False
            self.assertTrue(validate_report(report, scenario=scenario))
            b["daily"][key] = True
        for name, limit in (("property_feedback", 80), ("select", 150), ("search", 150),
                            ("page_overlay", 250), ("page_wasm", 1000)):
            b["timings"][name]["p95_ms"] = limit + 0.01
            self.assertTrue(validate_report(report, scenario=scenario, absolute=True), name)
            b["timings"][name]["p95_ms"] = limit
        b["timings"]["input_ack"]["count"] -= 1
        self.assertTrue(validate_report(report, scenario=scenario))
        b["timings"]["input_ack"]["count"] += 1
        b["frame_phases"]["stress"]["long_count"] += 1
        self.assertTrue(validate_report(report, scenario=scenario))

    def test_soak_rejects_short_runs_dropped_replies_missing_saves_and_wrong_frames(self):
        scenario = build_scenario(layout="daily", soak_minutes=2)
        report = _scale_report(scenario)
        b = report["browser"]
        b.update(kind="daily-soak", soak={
            "blocks": 20, "saves": 2, "operations": 100, "sent": 103, "answered": 103,
            "pending": 0, "unmatched": 0, "elapsed_ms": 120010,
            "counts": dict(set_page=20, select=20, apply_properties=20, undo=20, redo=20, save=2, export_download=1),
            "checkpoints": [dict(elapsed_ms=i * 60000, blocks=i * 10, sent=i * 51, answered=i * 51,
                                 revision=i * 21, painted_generation=10 + i) for i in (1, 2)],
        })
        self.assertFalse(validate_report(report, scenario=scenario))
        for name, wrong in (("saves", 1), ("elapsed_ms", 119999), ("operations", 99), ("sent", 102), ("answered", 102),
                            ("pending", 1), ("unmatched", 1), ("checkpoints", [{}]), ("counts", {})):
            bad = copy.deepcopy(report)
            bad["browser"]["soak"][name] = wrong
            self.assertTrue(validate_report(bad, scenario=scenario), name)
        b["frontend"]["painted_lvgl_release"] = "8.4.0"
        self.assertTrue(validate_report(report, scenario=scenario))

    def test_soak_requires_saved_bytes_and_shutdown_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / "project.json"
            saved.write_bytes(b"{}")
            scenario = {"document": str(saved)}
            report = {"browser": {"soak": {"exported_text": "{}"}}}
            process = dict(surviving_children=[], memory_first_median=123, memory_last_median=456)
            self.assertFalse(_check_soak_process(report, scenario, process))
            self.assertIn("saved_document_sha256", report)
            self.assertTrue(_check_soak_process(report, scenario, dict(process, surviving_children=[10])))
            saved.write_bytes(b'{"changed":true}')
            self.assertTrue(_check_soak_process(report, scenario, process))

    def test_soak_is_not_a_performance_gate(self):
        with self.assertRaises(ValueError):
            build_scenario(layout="4x500", soak_minutes=30)
        with self.assertRaises(ValueError):
            build_scenario(layout="daily", soak_minutes=float("nan"))
        with mock.patch("scripts.automation.webview2_automation.platform.system", return_value="Windows"), \
             mock.patch("scripts.automation.webview2_automation._run_process") as process:
            self.assertEqual(main(["--layout", "daily", "--absolute", "--soak-minutes", "30"]), 1)
            process.assert_not_called()

    def test_four_cases_have_distinct_layouts_and_release_matched_frames(self):
        for layout, release in scale_matrix.CASES:
            scenario = build_scenario(layout=layout, release=release)
            self.assertNotIn("data_contract", scenario["project"])
            self.assertEqual(scenario["project"]["lvgl_version"], release[0])
            self.assertEqual([len(p["widgets"]) for p in scenario["project"]["pages"]],
                             [500] * 4 if layout == "4x500" else [2000])
            report = _scale_report(scenario)
            self.assertEqual(validate_report(report, scenario=scenario, absolute=True), [])
            row = scale_matrix.summary_row(layout, release, report)
            self.assertEqual(row.count("不适用"), 2 if layout == "1x2000" else 0)
            report["browser"]["frontend"]["painted_lvgl_release"] = "stale"
            self.assertTrue(validate_report(report, scenario=scenario))
        with self.assertRaises(ValueError):
            build_scenario(release="8.4.0")

    def test_scale_requires_stress_rollback_reorder_and_actual_frame_per_round(self):
        scenario = build_scenario(layout="1x2000", release="8.4.0")
        for key, value in (("rollback_checks", 199), ("reorder_undo_ok", False), ("final_frame_ms", None)):
            report = _scale_report(scenario)
            report["browser"][key] = value
            self.assertTrue(validate_report(report, scenario=scenario))
        for key in ("property_wasm", "resize_wasm", "resize"):
            report = _scale_report(scenario)
            report["browser"]["timings"][key]["count"] -= 1
            self.assertTrue(validate_report(report, scenario=scenario))

    def test_relative_gate_checks_commit_resize_and_workload_identity(self):
        scenario = build_scenario(layout="4x500", release="9.5.0")
        prior = _scale_report(scenario)
        current = copy.deepcopy(prior)
        current["harness"]["run_id"] = current["browser"]["run_id"] = "next"
        self.assertEqual(_baseline_failures(current, prior, scenario), [])
        for key in ("property_commit", "resize", "property_feedback", "select", "search"):
            slow = copy.deepcopy(current)
            slow["browser"]["timings"][key]["p95_ms"] = 23.1
            self.assertIn(key, " ".join(_baseline_failures(slow, prior, scenario)))
        for key in ("machine", "platform", "target", "fixture_sha256", "layout", "release", "rounds",
                    "stress_cycles", "viewport", "matrix_version", "process"):
            bad = copy.deepcopy(prior)
            bad["harness"][key] = "different"
            self.assertTrue(_baseline_failures(current, bad, scenario), key)

    def test_summary_only_revalidates_the_four_saved_runs_without_launching(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory) / "baseline"
            for layout, release in scale_matrix.CASES:
                output = scale_matrix.folder(prefix, layout, release)
                output.mkdir()
                report = _scale_report(build_scenario(layout=layout, release=release))
                (output / "webview2_report.json").write_text(json.dumps(report), encoding="utf-8")
            with mock.patch.object(scale_matrix, "run_automation") as run:
                self.assertEqual(scale_matrix.main(["--summary-only", "--prefix", str(prefix)]), 0)
                run.assert_not_called()
            self.assertEqual(prefix.with_suffix(".md").read_text("utf-8").count("通过"), 4)

    def test_matrix_reports_signed_changes_but_does_not_compare_mismatched_runs(self):
        scenario = build_scenario(layout="1x2000", release="8.4.0")
        old, new = _scale_report(scenario), _scale_report(scenario)
        new["browser"]["timings"]["property_commit"]["p95_ms"] = 10
        new["browser"]["timings"]["resize"]["p95_ms"] = 30
        new.update(passed=False, failures=["relative regression for timings.resize.p95_ms"])
        row = scale_matrix.comparison_row("1x2000", "8.4.0", new, old)
        self.assertIn("-50.0%", row)
        self.assertIn("+50.0%", row)
        self.assertIn("不适用", row)
        new["failures"] = ["wrong SDK"]
        self.assertIn("不可比较", scale_matrix.comparison_row("1x2000", "8.4.0", new, old))


class WebView2AutomationContractTests(unittest.TestCase):
    def test_release_fixture_is_four_pages_of_five_hundred_widgets(self) -> None:
        scenario = build_scenario(rounds=30, stress_cycles=1000)
        self.assertEqual(scenario["viewport"], {"width": 1440, "height": 900, "dpi_percent": 125})
        self.assertEqual(len(scenario["project"]["pages"]), 4)
        self.assertTrue(all(len(page["widgets"]) == 500 for page in scenario["project"]["pages"]))
        self.assertEqual(scenario["stress_cycles"], 1000)
        self.assertEqual(scenario["project"]["data_contract"]["points"][0]["ownership"], "ui")
        self.assertEqual(scenario["project"]["pages"][0]["widgets"][0]["binding"]["text"]["mode"], "two_way")

    def test_absolute_report_gate_accepts_complete_evidence(self) -> None:
        scenario = build_scenario()
        self.assertEqual(validate_report(_passing_report(scenario), scenario=scenario, absolute=True), [])

    def test_absolute_report_gate_rejects_missing_or_slow_metric(self) -> None:
        scenario = build_scenario()
        for value in (81, None, "0", True, -1, float("nan"), float("inf")):
            with self.subTest(value=value):
                report = _passing_report(scenario)
                report["browser"]["timings"]["property_feedback"]["p95_ms"] = value
                failures = validate_report(report, scenario=scenario, absolute=True)
                self.assertTrue(any("property_feedback" in item for item in failures), failures)

    def test_missing_work_or_stale_frames_fail_even_without_timing_limits(self) -> None:
        scenario = build_scenario()
        for path, invalid, diagnostic in (
            (("rounds",), 29, "rounds"), (("stress_cycles",), 999, "stress_cycles"),
            (("fixture_page_widget_counts",), [50] * 4, "fixture"),
            (("timings", "page_wasm", "count"), 0, "page_wasm.count"),
            (("timings", "resize", "count"), 30, "resize.count"),
            (("frontend", "overlay_ms", "count"), 1, "overlay_ms.count"),
            (("frontend", "painted_document_revision"), 41, "final WASM frame"),
            (("frontend", "painted_generation"), 16, "final WASM frame"),
            (("frontend", "painted_runtime_revision"), 1, "final WASM frame"),
            (("frontend", "painted_page"), "page_1", "final WASM frame"),
            (("active_page",), "page_1", "final WASM frame"),
            (("frontend", "painted_resource_scope"), "previous-project", "final WASM frame"),
            (("browser_errors",), [{"message": "Uncaught TypeError"}], "uncaught errors"),
        ):
            with self.subTest(field=path):
                report = _passing_report(scenario)
                target = report["browser"]
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = invalid
                self.assertTrue(any(diagnostic in item for item in validate_report(report, scenario=scenario)))

    def test_smoke_cannot_be_used_as_an_absolute_run(self) -> None:
        with mock.patch("scripts.automation.webview2_automation.platform.system", return_value="Windows"), \
             mock.patch("scripts.automation.webview2_automation._run_process") as process:
            self.assertEqual(main(["--absolute", "--rounds", "1", "--stress-cycles", "20"]), 1)
        process.assert_not_called()

    def test_frozen_performance_uses_same_gate_and_does_not_promote_failed_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "editor.exe"
            exe.write_bytes(b"frozen candidate")

            def run(command, *, cwd, env, **_options):
                def path(flag):
                    return Path(command[command.index(flag) + 1])

                self.assertEqual(Path(command[0]), exe)
                self.assertEqual(cwd, root)
                scenario = json.loads(path("--automation-scenario").read_text(encoding="utf-8"))
                self.assertEqual(Path(env["AGENT_GUI_DATA_DIR"]).name, scenario["run_id"])
                shots = path("--automation-screenshots")
                shots.mkdir(parents=True)
                (shots / "webview2-final.png").write_bytes(b"screenshot evidence")
                report = _passing_report(scenario)
                report["browser"]["timings"]["select"]["p95_ms"] = 151
                path("--automation-result").write_text(json.dumps(report), encoding="utf-8")
                return {"exit_code": 0, "timed_out": False}

            with mock.patch("scripts.automation.webview2_automation.platform.system", return_value="Windows"), \
                 mock.patch("scripts.automation.webview2_automation._run_process", side_effect=run):
                self.assertEqual(main(["--exe", str(exe), "--out", str(root / "baseline"), "--absolute"]), 1)
                baseline = root / "baseline" / "webview2_report.json"
                original = baseline.read_bytes()
                report = json.loads(original)
                self.assertFalse(report["passed"])
                self.assertIn("select=151.000 exceeds 150.000", report["failures"])
                self.assertEqual(main(["--exe", str(exe), "--out", str(root / "next"), "--baseline", str(baseline)]), 1)
                self.assertIn("relative baseline is not a passing acceptance report",
                              json.loads((root / "next/webview2_report.json").read_bytes())["failures"])
                self.assertEqual(baseline.read_bytes(), original)

    def test_browser_debug_disables_direct_file_writes(self) -> None:
        service = EditorService()
        try:
            service.configure_launch_mode("browser_debug")
            self.assertFalse(service.ui_state(lean=True)["desktop_file_io"])
            self.assertFalse(service.generate_files()["ok"])
            denied = service.handle_command({"name": "open_file", "payload": {}})
            self.assertFalse(denied["result"]["ok"])
            self.assertIn("浏览器调试", service.status.cget("text"))
        finally:
            service.shutdown_lifecycle()

    def test_desktop_host_never_uses_edge_fallback_when_sdk_is_missing(self) -> None:
        with mock.patch.object(wv, "ensure_webview2_host", return_value=(None, ["missing"])), \
             mock.patch.object(wv, "_find_edge_browser_exe") as edge:
            host = wv.WebView2Host(mode=wv.LAUNCH_DESKTOP)
            try:
                self.assertFalse(host.initialize())
                edge.assert_not_called()
                self.assertIn("WebView2", host.last_error)
            finally:
                host.destroy()

    def test_browser_debug_does_not_try_to_build_sdk_host(self) -> None:
        with mock.patch.object(wv, "ensure_webview2_host") as ensure, \
             mock.patch.object(wv, "_find_edge_browser_exe", return_value=None):
            host = wv.WebView2Host(mode=wv.LAUNCH_BROWSER_DEBUG)
            try:
                self.assertFalse(host.initialize())
                ensure.assert_not_called()
            finally:
                host.destroy()

    def test_web_undo_redo_return_request_results(self) -> None:
        service = EditorService()
        try:
            spec = service.read_spec()
            service._push_history()
            spec["initial_page"] = str(spec.get("initial_page") or "main")
            service._write_spec_to_editor(spec)
            undone = service.handle_command({"name": "undo", "payload": {"request_id": "undo-1"}})
            redone = service.handle_command({"name": "redo", "payload": {"request_id": "redo-1"}})
            self.assertTrue(undone["result"]["ok"])
            self.assertEqual(undone["result"]["request_id"], "undo-1")
            self.assertTrue(redone["result"]["ok"])
            self.assertEqual(redone["result"]["request_id"], "redo-1")
        finally:
            service.shutdown_lifecycle()

    def test_first_lean_selection_after_full_state_uses_ui_delta(self) -> None:
        service = EditorService()
        try:
            full = service.ui_state(include_scene=True, include_analysis=False, lean=False)
            self.assertEqual(service.format_ui_message(full)["type"], "ui_state")
            service._select_ids(["title"])
            lean = service.ui_state(include_scene=False, include_analysis=False, lean=True)
            delta = service.format_ui_message(lean)
            self.assertEqual(delta["type"], "ui_delta")
            self.assertNotIn("widgets", delta["changes"])
            self.assertEqual(delta["changes"]["selected_ids"], ["title"])
        finally:
            service.shutdown_lifecycle()

    def test_automation_host_source_has_arguments_and_gated_api(self) -> None:
        root = Path(__file__).resolve().parents[2]
        source = (root / "desktop" / "canvas_webview_host.cs").read_text(encoding="utf-8")
        page = (root / "canvas_web" / "automation.js").read_text(encoding="utf-8")
        self.assertIn("--automation-scenario", source)
        self.assertIn("CapturePreviewAsync", source)
        self.assertIn("automationCompletion", source)
        self.assertIn("automation_start", source)
        self.assertIn("ExtractAutomationResult", source)
        self.assertIn('get("automation")', page)
        self.assertIn("AgentGuiAutomation", page)
        self.assertIn("runDataArbitration", page)
        self.assertIn("data_arbitration_ok", page)
        self.assertIn("automation_result", page)


if __name__ == "__main__":
    unittest.main()
