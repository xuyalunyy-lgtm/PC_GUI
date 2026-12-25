"""Check the editor workflow evidence contract without starting a desktop app."""
from __future__ import annotations

import json
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import verify_editor_workflow as verifier


def passing_report(run_id="this-run"):
    report = {"host": {}, "browser": {
        "ok": True, "kind": "editor-workflow", "run_id": run_id, "browser_errors": [],
        "checks": {name: {"ok": True} for name in verifier.REQUIRED_CHECKS},
        "revision": 12,
        "frontend": {"requested_generation": 7, "painted_generation": 7, "scene_document_revision": 12, "painted_document_revision": 12},
    }}
    report["browser"]["checks"]["preview_render"]["program"] = {"document_revision": 12, "generation": 7}
    report["browser"]["checks"]["component_impact"].update(
        pages=2, instances=3, page="settings", path=["outer", "inner"])
    report["browser"]["checks"]["getting_started"].update(
        widget="save", before_x=16, after_x=40, actions=["open_example"])
    report["browser"]["checks"]["preview_kernels"]["runs"] = [
        {"release": release, "clicks": 1, "resting": [33, 105, 173, 255],
         "pressed": [24, 207, 90, 255], "dragged_value": 80}
        for release in ("8.4.0", "9.5.0", "8.4.0")
    ]
    report["browser"]["checks"]["preview_edit_history"]["final_rgba"] = [206, 32, 66, 255]
    return report


def complete_mock_workflow(command, **kwargs):
    scenario_path = Path(command[command.index("--automation-scenario") + 1])
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    report = passing_report(scenario["run_id"])
    if scenario["native_validation"]:
        report["browser"]["checks"]["native_validation"] = {"ok": True}
    result_path = Path(command[command.index("--automation-result") + 1])
    result_path.write_text(json.dumps(report), encoding="utf-8")
    screenshots = Path(command[command.index("--automation-screenshots") + 1])
    (screenshots / "webview2-final.png").write_bytes(b"mock screenshot")
    return {"exit_code": 0, "timed_out": False}


class EditorWorkflowVerifierTests(unittest.TestCase):
    def test_publication_color_must_belong_to_the_edited_widget(self):
        with tempfile.TemporaryDirectory() as folder:
            delivery = Path(folder)
            page = "lv_obj_add_style(page->save, &ui_style_first, LV_PART_MAIN);"
            shared = """static const lv_style_const_prop_t ui_style_first_props[] = {
    { UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), { .color = LV_COLOR_MAKE(0xCC, 0x22, 0x44) } },
};
LV_STYLE_CONST_INIT(ui_style_first, (void *)ui_style_first_props);
"""
            pool = delivery / "ui_styles.c"
            pool.write_text(shared, encoding="utf-8")
            self.assertTrue(verifier._published_palette_color(delivery, page, "save"))
            self.assertFalse(verifier._published_palette_color(delivery, page, "other"))
            self.assertFalse(verifier._published_palette_color(delivery, page.replace("first", "other"), "save"))
            pool.write_text(shared.replace("BG_COLOR", "TEXT_COLOR") + shared.replace("first", "other"), encoding="utf-8")
            self.assertFalse(verifier._published_palette_color(delivery, page, "save"))
            inline = "lv_obj_set_style_bg_color(page->save, LV_COLOR_MAKE(0xCC, 0x22, 0x44), LV_PART_MAIN);"
            self.assertTrue(verifier._published_palette_color(delivery, inline, "save"))

    def test_dual_sdk_requires_real_pixels_single_click_and_held_slider(self):
        for field, stale in (("release", "9.5.0"), ("resting", None), ("pressed", [36, 104, 174, 255]),
                             ("resting", [36, 104, 174, 255]), ("pressed", [24, 207, 90, 254]),
                             ("clicks", 2), ("dragged_value", 25)):
            with self.subTest(field=field):
                report = passing_report()
                report["browser"]["checks"]["preview_kernels"]["runs"][0][field] = stale
                self.assertTrue(verifier.validate_workflow(report, "this-run"))

    def test_redone_fill_requires_exact_opaque_rgb565(self):
        for stale in (None, [204, 34, 68, 255], [206, 32, 66, 0]):
            report = passing_report()
            report["browser"]["checks"]["preview_edit_history"]["final_rgba"] = stale
            self.assertTrue(verifier.validate_workflow(report, "this-run"))

    def test_guide_and_nested_location_reject_incomplete_evidence(self):
        for check, key, value in (("component_impact", "instances", 2), ("component_impact", "path", ["inner"]),
                                  ("getting_started", "after_x", 16),
                                  ("getting_started", "actions", ["open_example", "install_native_sdk"])):
            with self.subTest(check=check, key=key):
                report = passing_report()
                report["browser"]["checks"][check][key] = value
                self.assertTrue(verifier.validate_workflow(report, "this-run"))

    def test_success_requires_every_behavior_and_current_preview(self):
        self.assertEqual(verifier.validate_workflow(passing_report(), "this-run"), [])
        for missing in verifier.REQUIRED_CHECKS:
            with self.subTest(missing=missing):
                report = passing_report()
                del report["browser"]["checks"][missing]
                self.assertIn("Missing or failed workflow check: " + missing, verifier.validate_workflow(report, "this-run"))
        for field, value in (("painted_generation", 6), ("scene_document_revision", 11), ("painted_document_revision", 11), ("requested_generation", None)):
            with self.subTest(field=field):
                report = passing_report()
                report["browser"]["frontend"][field] = value
                self.assertTrue(verifier.validate_workflow(report, "this-run"))

    def test_stale_run_browser_error_and_host_failure_are_rejected(self):
        cases = [passing_report("previous-run"), passing_report(), passing_report()]
        cases[1]["browser"]["browser_errors"] = [{"message": "TypeError"}]
        cases[2]["host"]["error"] = "WebView2 crashed"
        for report in cases:
            with self.subTest(report=report):
                self.assertTrue(verifier.validate_workflow(report, "this-run"))

    def test_native_evidence_is_required_only_when_requested(self):
        report = passing_report()
        self.assertEqual(verifier.validate_workflow(report, "this-run"), [])
        self.assertIn("Missing or failed workflow check: native_validation", verifier.validate_workflow(report, "this-run", native_validation=True))
        report["browser"]["checks"]["native_validation"] = {"ok": True}
        self.assertEqual(verifier.validate_workflow(report, "this-run", native_validation=True), [])

    def test_current_scene_does_not_accept_an_old_painted_program(self):
        report = passing_report()
        report["browser"]["checks"]["preview_render"]["program"]["document_revision"] = 11
        self.assertIn("The current document's compiled program has not been painted", verifier.validate_workflow(report, "this-run"))

    def test_run_isolates_data_and_preserves_reports_without_overwriting_previous_run(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            data_paths = []

            def run(command, **kwargs):
                scenario_path = Path(command[command.index("--automation-scenario") + 1])
                scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
                result_path = Path(command[command.index("--automation-result") + 1])
                result_path.write_text(json.dumps(passing_report(scenario["run_id"])), encoding="utf-8")
                screenshots = Path(command[command.index("--automation-screenshots") + 1])
                (screenshots / "webview2-final.png").write_bytes(b"mock screenshot")
                data_paths.append(Path(kwargs["env"]["AGENT_GUI_DATA_DIR"]))
                self.assertEqual(data_paths[-1].parent, scenario_path.parent)
                self.assertEqual(scenario["kind"], "editor-workflow")
                return {"exit_code": 0, "timed_out": False}

            with patch.object(verifier, "_run_process", side_effect=run):
                first = verifier.verify_workflow(output=output)
                second = verifier.verify_workflow(output=output)
            self.assertTrue(first["ok"], first)
            self.assertTrue(second["ok"], second)
            self.assertNotEqual(data_paths[0], data_paths[1])
            self.assertTrue(Path(first["report_path"]).is_file())
            self.assertTrue(Path(second["report_path"]).is_file())

    def test_failure_keeps_diagnostic_summary(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(verifier, "_run_process", return_value={"exit_code": 1, "timed_out": True}):
            result = verifier.verify_workflow(output=Path(temp))
            self.assertFalse(result["ok"])
            self.assertIn("Editor workflow process timed out", result["errors"])
            self.assertTrue((Path(result["run_dir"]) / "verification.json").is_file())

    def test_locked_cache_requires_native_validation_and_windows_before_creating_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "unused"
            with self.assertRaisesRegex(ValueError, "requires --native-validation"):
                verifier.verify_workflow(output=output, locked_sdl_cache=True)
            with patch.object(verifier.os, "name", "posix"):
                with self.assertRaisesRegex(ValueError, "requires Windows"):
                    verifier.verify_workflow(output=output, native_validation=True, locked_sdl_cache=True)
            self.assertFalse(output.exists())

    def test_locked_cache_validator_rejects_missing_or_failed_evidence(self):
        evidence = {"sharing_violation": 32, "lock_held_during_process": True,
                    "archive_unchanged": True, "unexpected_entries": [], "lock_released": True}
        self.assertEqual(verifier.validate_locked_sdl_cache(evidence), [])
        for field, value in (("sharing_violation", 5), ("lock_held_during_process", False),
                             ("archive_unchanged", False), ("unexpected_entries", ["new-download"]),
                             ("lock_released", False), ("error", "unable to inspect fixture")):
            with self.subTest(field=field):
                self.assertTrue(verifier.validate_locked_sdl_cache({**evidence, field: value}))
        for field in evidence:
            with self.subTest(missing=field):
                self.assertTrue(verifier.validate_locked_sdl_cache({key: value for key, value in evidence.items() if key != field}))

    @unittest.skipUnless(os.name == "nt", "requires Windows sharing semantics")
    def test_locked_cache_is_real_isolated_and_released_after_success(self):
        with tempfile.TemporaryDirectory() as temp:
            def run(command, **kwargs):
                data_dir = Path(kwargs["env"]["AGENT_GUI_DATA_DIR"])
                archive = next((data_dir / "runtime" / "sdl2").glob("*.tar.gz"))
                self.assertTrue(data_dir.is_relative_to(Path(temp)))
                with self.assertRaises(OSError) as denied:
                    archive.write_bytes(b"cannot overwrite")
                self.assertEqual(denied.exception.errno, errno.EACCES)
                with self.assertRaises(OSError) as denied:
                    archive.unlink()
                self.assertEqual(denied.exception.winerror, 32)
                return complete_mock_workflow(command, **kwargs)

            with patch.object(verifier, "_run_process", side_effect=run):
                result = verifier.verify_workflow(output=Path(temp), native_validation=True, locked_sdl_cache=True)
            self.assertTrue(result["ok"], result)
            evidence = result["locked_sdl_cache_evidence"]
            self.assertTrue(evidence["ok"])
            self.assertEqual(evidence["expected_sha256"], evidence["actual_sha256"])
            Path(evidence["archive"]).unlink()

    @unittest.skipUnless(os.name == "nt", "requires Windows sharing semantics")
    def test_locked_cache_rejects_successful_workflow_that_downloaded_sdl(self):
        with tempfile.TemporaryDirectory() as temp:
            def run(command, **kwargs):
                cache_dir = Path(kwargs["env"]["AGENT_GUI_DATA_DIR"]) / "runtime" / "sdl2"
                (cache_dir / "unwanted-download.tar.gz").write_bytes(b"download")
                return complete_mock_workflow(command, **kwargs)

            with patch.object(verifier, "_run_process", side_effect=run):
                result = verifier.verify_workflow(output=Path(temp), native_validation=True, locked_sdl_cache=True)
            self.assertFalse(result["ok"])
            self.assertIn("Native validation created SDL2 cache files instead of using the bundled runtime", result["errors"])
            self.assertEqual(result["locked_sdl_cache_evidence"]["unexpected_entries"], ["unwanted-download.tar.gz"])

    @unittest.skipUnless(os.name == "nt", "requires Windows sharing semantics")
    def test_locked_cache_releases_handle_when_process_launch_fails(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(verifier, "_run_process", side_effect=RuntimeError("launch failed")):
            result = verifier.verify_workflow(output=Path(temp), native_validation=True, locked_sdl_cache=True)
            self.assertFalse(result["ok"])
            self.assertIn("launch failed", result["errors"])
            evidence = result["locked_sdl_cache_evidence"]
            self.assertTrue(evidence["lock_released"])
            Path(evidence["archive"]).unlink()


if __name__ == "__main__":
    unittest.main()
