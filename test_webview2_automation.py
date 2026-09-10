#!/usr/bin/env python3
"""Release-mode and WebView2 automation contract tests (no GUI required)."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from editor_service import EditorService
import webview2_embed as wv
from webview2_automation import build_scenario, validate_report


def _passing_report() -> dict:
    return {
        "host": {"elapsed_ms": 1200, "working_set_bytes": 100, "error": None},
        "browser": {
            "ok": True,
            "revision": 42,
            "revision_continuous": True,
            "stale_guard_ok": True,
            "data_arbitration_ok": True,
            "long_frame_ratio": 0.01,
            "cold_start_to_editable_ms": 100,
            "frontend": {"overlay_ms": {"p95": 10}},
            "timings": {
                "property_feedback": {"p95_ms": 20}, "select": {"p95_ms": 30},
                "search": {"p95_ms": 40}, "page_overlay": {"p95_ms": 50},
                "binding_preflight": {"p95_ms": 45}, "source_explain": {"p95_ms": 12},
                "page_wasm": {"p95_ms": 60},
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
        self.assertEqual(validate_report(_passing_report(), absolute=True), [])

    def test_absolute_report_gate_rejects_missing_or_slow_metric(self) -> None:
        report = _passing_report()
        report["browser"]["timings"]["property_feedback"]["p95_ms"] = 81
        failures = validate_report(report, absolute=True)
        self.assertTrue(any("property_feedback" in item for item in failures))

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
             mock.patch.object(wv, "stop_stale_webview_hosts"), \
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
        root = Path(__file__).resolve().parent
        source = (root / "canvas_webview_host.cs").read_text(encoding="utf-8")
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
