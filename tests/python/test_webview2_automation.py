#!/usr/bin/env python3
"""Release-mode and WebView2 automation contract tests (no GUI required)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.editor_service import EditorService
import desktop.webview2_embed as wv
from scripts.automation.webview2_automation import build_scenario, main, validate_report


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
