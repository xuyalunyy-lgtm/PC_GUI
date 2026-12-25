"""Regression coverage for Windows baseline evidence; no desktop required."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from scripts import capture_windows_baseline as baseline


class WindowsBaselineTests(unittest.TestCase):
    def test_release_evidence_checks_existing_digest_and_distinguishes_zip_sizes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / baseline.ZIP_NAME
            exe = root / "LVGLGui.exe"
            exe.write_bytes(b"frozen exe contents")
            with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(exe, "LVGLGui/LVGLGui.exe")
                archive.writestr("LVGLGui/runtime/toolchain/cmake-4/bin/cmake.exe", b"tool bytes" * 100)
                archive.writestr("LVGLGui/package-manifest.json", json.dumps({
                    "system_requirements": ["Windows x64", "System WebView2 Runtime"],
                    "python": "3.10.0", "pyinstaller": "6.0",
                }))
            checksum = root / (baseline.ZIP_NAME + ".sha256")
            expected = baseline.sha256(package)
            checksum.write_text(f"{expected}  {package.name}\n", encoding="ascii")

            report = baseline.release_info(root)
            self.assertEqual(report["sha256"], expected)
            self.assertEqual(report["executable_sha256"], baseline.sha256(exe))
            self.assertEqual(report["zip_bytes"], package.stat().st_size)
            self.assertEqual(report["file_count"], 3)
            group = report["groups"]["runtime/toolchain/cmake-4"]
            self.assertEqual(group["uncompressed_bytes"], 1000)
            self.assertLess(group["compressed_member_bytes"], group["uncompressed_bytes"])
            self.assertEqual(report["zip_bytes"], report["compressed_member_bytes"] + report["zip_overhead_bytes"])
            self.assertIn("System WebView2 Runtime", report["system_requirements"])

            with package.open("ab") as stream:
                stream.write(b"tampered")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                baseline.release_info(root)

    def test_source_inventory_prunes_artifacts_but_keeps_nested_wasm_dist(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("artifacts/snapshot.txt", "dist/release.zip", "preview_wasm/dist/preview.wasm",
                         "nested/artifacts/snapshot.txt", "nested/__pycache__/generated.pyc"):
                parent = root / name
                parent.parent.mkdir(parents=True, exist_ok=True)
                parent.write_bytes(b"data")
            inventory = baseline.file_inventory(root, source=True)
            self.assertEqual(list(inventory), ["preview_wasm/dist/preview.wasm"])
            previous = {"removed": {"sha256": "gone"}, "preview_wasm/dist/preview.wasm": {"sha256": "old"}}
            current = {**inventory, "added": {"sha256": "new"}}
            self.assertEqual(baseline.inventory_delta(previous, current), {
                "added": ["added"], "removed": ["removed"], "changed": ["preview_wasm/dist/preview.wasm"],
            })

    def test_interleaved_command_bytes_use_causality_not_time_windows(self):
        columns = "direction type sequence bytes at_ms name request_id interaction_id ok".split()
        trace = {
            "environment": {"device_pixel_ratio": 1.25}, "message_columns": columns,
            "messages": [
                ["out", "command", 4, 110, 10.0, "apply_properties", "req-A", "property-7", None],
                ["out", "command", 5, 60, 11.0, "select", "req-B", None, None],
                ["in", "preview_program", 70, 2345, 12.0, None, None, None, None],
                ["in", "command_result", 71, 45, 13.0, "select", "req-B", None, True],
                ["in", "load", 72, 300, 14.0, None, None, None, None],
                ["in", "command_result", 73, 153, 15.0, "apply_properties", "req-A", None, True],
                ["in", "ui_state", 74, 230, 16.0, None, None, None, None],
                ["out", "request_full_sync", 6, 10, 17.0, None, None, None, None],
                ["in", "load", 75, 200, 18.0, None, None, None, None],
            ],
            "property_edits": [{"request_ids": ["req-A"], "feedback_ms": 2, "authoritative_ms": 8}],
        }
        backend = {"schema": baseline.TRACE_SCHEMA, "backend_events": [
            {"inbound_sequence": 4, "dispatch_ms": 3.2}, {"inbound_sequence": 5, "dispatch_ms": 1.3},
        ], "outbound_sequences": [[71, 5], [72, 4], [73, 4], [74, 5], [75, 6]]}

        result = baseline.correlate(trace, backend)
        apply, select = result["commands"]
        self.assertEqual(apply["backend_to_frontend_bytes"], 453)
        self.assertEqual(apply["frontend_to_backend_bytes"], 110)
        self.assertEqual(apply["frontend_round_trip_ms"], 5)
        self.assertEqual(apply["backend_dispatch_ms"], 3.2)
        self.assertEqual(apply["document_full_loads"], 1)
        self.assertEqual(apply["input_to_overlay_feedback_ms"], 2)
        self.assertEqual(apply["input_to_authoritative_commit_ms"], 8)
        self.assertEqual(select["backend_to_frontend_bytes"], 275)
        self.assertEqual(select["ui_full_state_messages"], 1)
        self.assertEqual(result["unattributed_async_inbound"]["backend_to_frontend_bytes"], 2345)
        self.assertEqual(result["totals"]["document_sync_requests"], 1)
        self.assertEqual(result["totals"]["document_full_loads"], 2)

    def test_fixture_hash_is_independent_of_invocation_id_but_covers_widget_values(self):
        scenario = {"run_id": "old", "rounds": 30, "stress_cycles": 1000, "project": {
            "pages": [{"widgets": [{"text": str(index)} for index in range(500)]} for _ in range(4)],
        }}
        digest = baseline.scenario_info(scenario)["project_sha256"]
        scenario["run_id"] = "new"
        self.assertEqual(baseline.scenario_info(scenario)["project_sha256"], digest)
        scenario["project"]["pages"][0]["widgets"][0]["text"] = "changed"
        self.assertNotEqual(baseline.scenario_info(scenario)["project_sha256"], digest)
        scenario["project"]["pages"][1]["widgets"].pop()
        with self.assertRaisesRegex(ValueError, "4 × 500"):
            baseline.scenario_info(scenario)

    def test_daily_and_single_page_traces_require_matching_layout_and_exclude_soak(self):
        from scripts.automation.webview2_automation import build_scenario

        for layout in ("daily", "4x500", "1x2000"):
            scenario = build_scenario(layout=layout, release="8.4.0")
            info = baseline.scenario_info(scenario)
            self.assertEqual(info["release"], "8.4.0")
            self.assertEqual("page_wasm" in baseline.trace_metrics(info), layout != "1x2000")
            scenario["layout"] = "daily" if layout != "daily" else "1x2000"
            with self.assertRaises(ValueError):
                baseline.scenario_info(scenario)
        with self.assertRaisesRegex(ValueError, "Soak"):
            baseline.scenario_info(build_scenario(layout="daily", soak_minutes=30))

    def test_record_keeps_failed_stock_report_separate_and_does_not_invent_observations(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scenario, raw, exe = (root / name for name in ("scenario.json", "host-result.json", "LVGLGui.exe"))
            baseline.write_json(scenario, {"run_id": "original", "rounds": 30, "stress_cycles": 1000, "project": {
                "pages": [{"widgets": [{}] * 500} for _ in range(4)],
            }})
            baseline.write_json(raw, {"host": {"error": "fixture failed"}, "browser": {"ok": False}})
            exe.write_bytes(b"frozen exe")
            out = root / "stock-evidence"
            self.assertEqual(baseline.main(["record", "--scenario", str(scenario), "--report", str(raw),
                                            "--exe", str(exe), "--cache", "unknown", "--out", str(out)]), 0)
            report = baseline.load_json(out / "run.json")
            self.assertFalse(report["automation_succeeded"])
            self.assertFalse(report["requested_samples_completed"])
            self.assertIsNone(report["observed_browser_dpi_or_runtime"])
            self.assertEqual(report["host_error"], "fixture failed")
            self.assertEqual((out / raw.name).read_bytes(), raw.read_bytes())

    def test_trace_comparison_requires_matching_runtime_and_reports_measured_deltas(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / "old", root / "new"
            old.mkdir()
            new.mkdir()
            run = {
                "kind": "instrumented-source", "ok": True,
                "fixture": {"project_sha256": "fixed", "rounds": 30, "stress_cycles": 1000, "requested_viewport": {}},
                "prebuilt_host_sha256": "same-host", "automation_overlay_sha256": "same-overlay",
                "cache": {"app_data": "fresh"}, "environment": {"hostname": "same-machine"},
            }
            for folder, byte_count, p95_ms in ((old, 130, 40), (new, 100, 31)):
                baseline.write_json(folder / "run.json", run)
                totals = baseline.message_counts([{"direction": "out", "type": "command", "bytes": byte_count}])
                baseline.write_json(folder / "command-trace.json", {
                    "schema": baseline.TRACE_SCHEMA, "totals": totals, "by_name": {},
                    "environment": {"user_agent": "Browser 1", "device_pixel_ratio": 1.25},
                })
                baseline.write_json(folder / "host-result.json", {
                    "browser": {"timings": {"property_feedback": {"count": 30, "p95_ms": p95_ms}}},
                })

            argv = ["compare-trace", "--baseline", str(old), "--current", str(new)]
            out = root / "ok"
            self.assertEqual(baseline.main([*argv, "--out", str(out)]), 0)
            comparison = baseline.load_json(out / "trace-comparison.json")
            self.assertEqual(comparison["metric_delta"]["frontend_to_backend_bytes"], -30)
            self.assertEqual(comparison["operation_timings"]["property_feedback"]["p95_delta_ms"], -9)

            trace = baseline.load_json(new / "command-trace.json")
            trace["environment"]["device_pixel_ratio"] = 1.5
            baseline.write_json(new / "command-trace.json", trace)
            self.assertEqual(baseline.main([*argv, "--out", str(root / "incompatible")]), 1)
            self.assertFalse((root / "incompatible").exists())


if __name__ == "__main__":
    unittest.main()
