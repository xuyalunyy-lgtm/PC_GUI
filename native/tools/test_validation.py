"""Synthetic unit inputs exercise the checker. Never use these as measurements."""
from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ..bench.check_perf import evaluate, p95_us, unique_fields
from .fixtures import PIN, export_fixtures, inventory, native_scale_project


def synthetic(role: str) -> dict:
    native = role == "native"
    fraction = 80 if native else 100
    report = {
        "schema": "lvgl-studio-perf-1", "package": role,
        "zip_sha256": "a" * 64 if native else PIN["artifact"]["zip_sha256"],
        "environment": {"machine": "unit-test", "os": "Windows", "dpi": 96,
                        "display_px": [1920, 1080], "refresh_hz": 75, "interval_ms": 250,
                        "window_px": [1440, 900], "cache_state": "clean", "color_depth": 16},
        "cases": {},
    }
    for case_key, workload in PIN["project_sha256"].items():
        release, layout = case_key.split("/")
        case = {
            "project_sha256": workload, "clock": "exe_to_editable",
            "launches": [{"run": str(i), "elapsed_us": fraction * 10_000 + i} for i in [-1, 1, 0]],
            "memory": [{"run": str(i), "complete": True, "max_processes": 2, "sample_us": [0, 250000],
                        "tree_bytes": [fraction * 100_000 - i, fraction * 1_000_000 - i]} for i in [1, 0]],
        }
        report["cases"][case_key] = case
        if not native:
            continue
        seq = itertools.count(1)

        def sample(elapsed, target):
            serial = next(seq)
            return {"request": serial, "frame_request": serial, "target": target,
                    "elapsed_us": elapsed, "presented": True}

        def click(elapsed, target):
            return dict(sample(elapsed, target), properties=target, box=target)

        def switch(target, revision):
            return dict(sample(500_000, target), real_lvgl=True, release=release, frame_page=target,
                        revision=revision, frame_revision=revision)

        case["rounds"] = []
        for i in range(1, 61):
            trip = {"round": i}
            page = 0
            if layout != "1x2000":
                page = 1 + (i - 1) % 3
                trip.update(away=switch(f"page_{page}", i), after_page=click(20000, f"p{page}_btn_59"),
                            page_followup=click(16000, f"p{page}_btn_119"))
            trip["same_page"] = [click(16000, f"p{page}_btn_89"), click(16000, f"p{page}_btn_149")]
            if layout != "1x2000":
                trip["return"] = switch("page_0", i)
            case["rounds"].append(trip)
    return report


class PerformanceGateTests(unittest.TestCase):
    def setUp(self):
        self.old, self.new = synthetic("legacy"), synthetic("native")
        self.case = self.new["cases"]["8.4.0/4x500"]

    def reject(self, message):
        result = evaluate(self.old, self.new)
        self.assertFalse(result["passed"])
        self.assertIn(message, str(result["failures"]))

    def test_limits_are_inclusive(self):
        result = evaluate(self.old, self.new)
        self.assertTrue(result["passed"], result)
        self.assertEqual(len(result["cases"]), 5)
        self.assertEqual(len(result["cases"]["9.5.0/release"]), 6)
        self.assertNotIn("max_switch_us", result["cases"]["9.5.0/1x2000"])

    def test_exact_linear_p95(self):
        self.assertEqual(p95_us(list(range(60))), 56.05)
        self.assertEqual(p95_us(list(range(120))), 113.05)
        self.assertEqual(p95_us([16000] * 57 + [16001] * 3), 16000.05)

    def test_bad_case_cannot_hide_in_fast_version_or_rounding(self):
        for trip in self.case["rounds"][-3:]:
            trip["after_page"]["elapsed_us"] = 20001
            trip["page_followup"]["elapsed_us"] = 16001
        for trip in self.case["rounds"][-3:]:
            for sample in trip["same_page"]:
                sample["elapsed_us"] = 16001
        for name in ("same_page", "after_page", "page_followup"):
            self.reject("8.4.0/4x500: " + name + "_p95_us")

    def test_max_includes_first_and_last_switch(self):
        for trip, side in ((self.case["rounds"][0], "away"), (self.case["rounds"][-1], "return")):
            trip[side]["elapsed_us"] += 1
            self.reject("max_switch_us")
            trip[side]["elapsed_us"] -= 1

    def test_relative_limits_use_median_and_larger_peak(self):
        self.case["launches"][-1]["elapsed_us"] += 1
        self.case["memory"][0]["tree_bytes"][0] = 80_000_001
        self.reject("cold_start_median_us")
        self.reject("process_tree_peak_bytes")

    def test_missing_version_bound_workload_and_samples(self):
        del self.new["cases"]["9.5.0/release"]
        del self.new["cases"]["8.4.0/1x2000"]
        self.case["rounds"].pop()
        self.reject("9.5.0/release")
        self.reject("8.4.0/1x2000")
        self.reject("expected 60 samples")

    def test_stale_or_wrong_frame(self):
        frame = self.case["rounds"][1]["away"]
        for key, value in (("real_lvgl", False), ("frame_page", "page_0"), ("frame_revision", 1),
                           ("release", "9.5.0"), ("frame_request", 101), ("presented", False)):
            prior, frame[key] = frame[key], value
            self.reject("frame")
            frame[key] = prior

    def test_early_selection_and_repeated_requests(self):
        sample = self.case["rounds"][1]["after_page"]
        sample["properties"] = "prior selection"
        self.reject("property panel mismatch")
        sample["properties"] = sample["target"]
        sample["request"] = sample["frame_request"] = 1
        self.reject("Repeated request")

    def test_reject_non_measurements(self):
        for value in (float("nan"), float("inf"), 0, -1, True, "1", 2**64):
            self.case["rounds"][0]["after_page"]["elapsed_us"] = value
            self.reject("elapsed_us")

    def test_no_silent_overwriting_of_failed_samples(self):
        with self.assertRaisesRegex(ValueError, "Duplicate JSON field"):
            json.loads('{"rounds":[{"elapsed_us":500001,"elapsed_us":499999}]}',
                       object_pairs_hook=unique_fields)

    def test_cannot_repeat_one_cached_destination_or_click_wrong_widget(self):
        trip = self.case["rounds"][1]
        trip["away"]["target"] = trip["away"]["frame_page"] = "page_1"
        self.reject("page or revision")
        trip["away"]["target"] = trip["away"]["frame_page"] = "page_2"
        trip["after_page"].update(target="p1_btn_59", box="p1_btn_59", properties="p1_btn_59")
        self.reject("selection box")

    def test_missing_timing_evidence(self):
        self.case["memory"][0]["max_processes"] = 1
        self.reject("Missing child")
        self.case["memory"][0]["max_processes"] = 2
        self.case["memory"][0]["sample_us"][-1] = 800000
        self.reject("wrong interval")
        self.case["launches"][0]["run"] = self.case["launches"][1]["run"]
        self.reject("Reused run")
        self.case["clock"] = "webview_handshake"
        self.reject("handshake")

    def test_missing_or_changed_baseline(self):
        self.assertFalse(evaluate(PIN, self.new)["passed"])
        self.case["project_sha256"] = "stale"
        self.reject("Workload mismatch")
        self.old["environment"]["refresh_hz"] = 144
        self.reject("test conditions differ")
        self.old["zip_sha256"] = "b" * 64
        self.reject("baseline package")


class FixtureTests(unittest.TestCase):
    def test_static_pin_has_no_invented_measurements(self):
        self.assertIsNone(PIN["measurements"])

    def test_matrix_covers_every_legacy_widget_without_marking_as_verified(self):
        result = inventory()
        self.assertEqual(set(result["checks"]), {"8.4.0", "9.5.0"})
        for checks in result["checks"].values():
            self.assertEqual(checks.keys(), result["catalog"]["widgets"].keys())
            self.assertTrue({"table", "list", "chart", "component", "textarea"} <= checks.keys())
            for item in checks.values():
                self.assertEqual(item, {"edit": None, "preview": None, "export": None})

    def test_equivalent_geometry_and_no_bound_control_substitution(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            emitted = export_fixtures(out)
            self.assertEqual(len(emitted), 5)
            for case, status in emitted.items():
                old = json.loads((out / case / "legacy.json").read_text(encoding="utf-8"))
                path = out / case / "native.json"
                if case == "9.5.0/release":
                    self.assertFalse(status["paired"])
                    self.assertFalse(path.exists())
                    with self.assertRaisesRegex(ValueError, "textarea"):
                        native_scale_project(old)
                    continue
                new = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(new["lvgl"], old["lvgl_release"])
                self.assertEqual(len(new["pages"]), len(old["pages"]))
                for a, b in zip(old["pages"], new["pages"]):
                    self.assertEqual(a["name"], b["id"])
                    self.assertEqual(len(a["widgets"]), len(b["widgets"]))
                    for source, widget in zip(a["widgets"], b["widgets"]):
                        for field in ("id", "type", "text", "x", "y", "width", "height"):
                            self.assertEqual(source[field], widget[{"width": "w", "height": "h"}.get(field, field)])
            with self.assertRaises(FileExistsError):
                export_fixtures(out)


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh") and shutil.which("7z"),
                     "Windows Qt bootstrap requires PowerShell 7 and 7-Zip")
class BootstrapTests(unittest.TestCase):
    def test_failed_download_cleans_only_its_stage_and_keeps_the_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "native/tools"
            scripts.mkdir(parents=True)
            shutil.copyfile(Path(__file__).with_name("bootstrap-qt.ps1"), scripts / "bootstrap-qt.ps1")
            # Exercise a fresh checkout without contacting the network.
            def run_bootstrap():
                return subprocess.run(["pwsh", "-NoProfile", "-Command", """
                    function curl.exe {
                        $target = $args[$args.IndexOf('--output') + 1]
                        Set-Content -LiteralPath $target -Value 'incomplete'
                        $global:LASTEXITCODE = 22
                    }
                    & './native/tools/bootstrap-qt.ps1'
                """], cwd=root, capture_output=True, text=True, errors="replace", timeout=20)

            result = run_bootstrap()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Download failed for qtbase", result.stderr)
            self.assertEqual(list((root / "build").iterdir()), [])
            deps = root / "runtime/native-deps"
            self.assertEqual(list(deps.iterdir()), [])
            (deps / "bin").mkdir()
            marker = deps / "bin/keep.txt"
            marker.write_text("existing files")
            result = run_bootstrap()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Refusing to overwrite", result.stderr)
            self.assertEqual(marker.read_text(), "existing files")
