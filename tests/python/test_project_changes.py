"""R1 change preflight, transaction identity, and command-line publication."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from application.project_changes import ChangeRejected, apply_change, plan_change, plan_prevalidated_change
from application.editor_core import ProjectDocument, empty_project
from ui_productivity import CUSTOM_BEGIN


ROOT = Path(__file__).resolve().parents[2]


def _project_with_widget() -> dict:
    spec = empty_project()
    spec["pages"][0]["widgets"].append({"id": "save", "type": "button", "width": 100})
    spec["pages"].append({"name": "other", "widgets": []})
    return spec


class ChangePlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.image_dir = Path(self.folder.name)
        self.document = ProjectDocument(_project_with_widget())

    def test_snapshot_and_transaction_do_not_alias_candidate(self) -> None:
        before = self.document.spec
        candidate = copy.deepcopy(before)
        widget = candidate["pages"][0]["widgets"][0]
        widget.update(width=140, style={"bg_color": "#223344"})
        plan = plan_change(self.document, candidate, image_dir=self.image_dir)
        self.assertIs(self.document.spec, before)
        self.assertIs(plan.document, self.document)
        self.assertEqual(plan.base_revision, 0)
        self.assertFalse(any(issue.level == "error" for issue in plan.issues))
        widget["style"]["bg_color"] = "#AABBCC"
        candidate["screen"]["height"] = 1
        plan.candidate["screen"]["height"] = 2
        plan.operations.clear()
        with patch.object(self.document, "transact", wraps=self.document.transact) as transact:
            result = apply_change(self.document, plan, change_set={"hot": True})
        transact.assert_called_once()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["change_set"], {"hot": True})
        self.assertEqual(self.document.spec, plan.candidate)
        self.assertEqual(self.document.spec["screen"]["height"], 240)
        self.assertEqual(self.document.spec["pages"][0]["widgets"][0]["style"]["bg_color"], "#223344")
        self.assertEqual(before["pages"][0]["widgets"][0]["width"], 100)
        self.assertIs(self.document.spec["pages"][1], before["pages"][1])

    def test_wrong_document_stale_revision_and_noop(self) -> None:
        before = self.document.spec
        plan = plan_change(self.document, copy.deepcopy(before), image_dir=self.image_dir)
        with patch.object(self.document, "transact", wraps=self.document.transact) as transact:
            self.assertIsNone(apply_change(self.document, plan))
        transact.assert_not_called()
        self.assertEqual(self.document.revision, 0)
        self.assertIs(self.document.spec, before)
        other = ProjectDocument(before)
        with self.assertRaisesRegex(ChangeRejected, "different project"):
            apply_change(other, plan)
        self.document.replace(before)
        with self.assertRaisesRegex(ChangeRejected, "stale"):
            apply_change(self.document, plan)

    def test_invalid_candidate_cannot_commit_but_missing_asset_warning_can(self) -> None:
        candidate = copy.deepcopy(self.document.spec)
        candidate["pages"][0]["widgets"][0].update(type="image", asset="missing.png")
        strict = plan_change(self.document, candidate, image_dir=self.image_dir)
        self.assertIn(("image.missing_file", "error"), {(issue.code, issue.level) for issue in strict.issues})
        with self.assertRaises(ChangeRejected):
            apply_change(self.document, strict)
        self.assertEqual(self.document.revision, 0)
        permissive = plan_change(self.document, candidate, image_dir=self.image_dir, missing_asset_level="warning")
        self.assertIn(("image.missing_file", "warning"), {(issue.code, issue.level) for issue in permissive.issues})
        self.assertEqual(apply_change(self.document, permissive)["revision"], 1)

    def test_invalid_structure_rejected_even_when_detailed_diagnostic_is_deferred(self) -> None:
        candidate = copy.deepcopy(self.document.spec)
        candidate["pages"][0]["widgets"][0]["events"] = {"not_an_event": {"action": "callback", "name": "save"}}
        plan = plan_change(self.document, candidate, image_dir=self.image_dir)
        with self.assertRaisesRegex(ChangeRejected, "unsupported event"):
            apply_change(self.document, plan)
        self.assertEqual(self.document.revision, 0)

    def test_prevalidated_patch_uses_same_revision_guard_without_full_preflight(self) -> None:
        operations = [{"op": "replace", "path": "/pages/0/widgets/0/width", "value": 140}]
        with patch("application.project_changes.diagnose_project") as diagnose:
            plan = plan_prevalidated_change(self.document, operations, base_revision=0)
            operations[0]["value"] = 200
            self.assertEqual(apply_change(self.document, plan)["revision"], 1)
            stale = plan_prevalidated_change(self.document, operations, base_revision=0)
            with self.assertRaisesRegex(ChangeRejected, "stale"):
                apply_change(self.document, stale)
        diagnose.assert_not_called()
        self.assertEqual(self.document.spec["pages"][0]["widgets"][0]["width"], 140)


class CliPublicationTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.document = self.root / "project.json"
        self.images = self.root / "images"
        self.images.mkdir()
        self.output = self.root / "out"
        self.env = {**os.environ, "PYTHONIOENCODING": "utf-8", "AGENT_GUI_DATA_DIR": str(self.root / "app-data")}

    def _fixture(self, name: str, *assets: str) -> None:
        shutil.copyfile(ROOT / "examples" / name, self.document)
        for asset in assets:
            shutil.copyfile(ROOT / "images" / asset, self.images / asset)

    def _run_cli(self, command: str, *options: str, launcher: list[str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", *(launcher or [str(ROOT / "ui_productivity.py")]),
             command, "project.json", "-o", "out", *options],
            cwd=self.root, env=self.env, capture_output=True, encoding="utf-8", timeout=60,
        )

    def _assert_success(self, result: subprocess.CompletedProcess) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _output_snapshot(self) -> dict[Path, tuple[bytes, int]]:
        return {
            path.relative_to(self.output): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.output.rglob("*") if path.is_file()
        }

    def test_gallery_strict_tune_is_atomic_and_success_keeps_hook_bytes(self) -> None:
        self._fixture("lvgl_control_gallery.json", "placeholder.png", "demo.gif")
        original = self.document.read_bytes()
        generated = self._run_cli("generate", "--strict")
        self._assert_success(generated)
        delivery_record = self.root / "out-delivery/.agent-gui/firmware-delivery.json"
        prior_delivery = delivery_record.read_bytes()
        source_rel = Path("pages", "ui_page_basic.c")
        self.assertIn(str(Path("out") / source_rel), generated.stdout.splitlines())
        self.assertEqual(self.document.read_bytes(), original)

        hook = self.output / "user" / "ui_user_hooks.c"
        hand_written = hook.read_bytes() + b"\r\n/* handwritten board hook */\r\n"
        hook.write_bytes(hand_written)
        (self.output / "board.cfg").write_bytes(b"preserve this unrelated file\n")
        baseline = self._output_snapshot()
        bad_tune = ("--set", "basic.save.width=140", "--set", "extra.hero.asset=not-delivered.png")
        rejected = self._run_cli("tune", "--strict", *bad_tune)
        self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
        self.assertIn("error:", rejected.stderr)
        self.assertIn("not-delivered.png", rejected.stderr)
        self.assertEqual(self.document.read_bytes(), original)
        self.assertEqual(self._output_snapshot(), baseline)

        # Existing LVGL emitters require actual assets even when CLI preflight
        # only warns. A failure while emitting also cannot change delivery.
        failed_stage = self._run_cli("tune", *bad_tune)
        self.assertNotEqual(failed_stage.returncode, 0)
        self.assertIn("warning:", failed_stage.stdout)
        self.assertEqual(self.document.read_bytes(), original)
        self.assertEqual(self._output_snapshot(), baseline)

        self._assert_success(self._run_cli("tune", "--strict", "--set", "basic.save.width=140"))
        self.assertEqual(delivery_record.read_bytes(), prior_delivery)
        after = json.loads(self.document.read_bytes())
        save = next(widget for widget in after["pages"][0]["widgets"] if widget["id"] == "save")
        self.assertEqual(save["width"], 140)
        self._assert_success(self._run_cli("generate", "--strict"))
        self.assertNotEqual(delivery_record.read_bytes(), prior_delivery)
        source = (self.output / source_rel).read_text(encoding="utf-8")
        self.assertIn("lv_obj_set_size(page->save, 140, 36);", source)
        self.assertEqual(hook.read_bytes(), hand_written)
        self.assertEqual((self.output / "board.cfg").read_bytes(), b"preserve this unrelated file\n")

    def test_checked_cli_export_reports_scope_and_preserves_both_outputs_on_error(self) -> None:
        from infrastructure.lvgl_simulator import find_embedded_runtime
        if not find_embedded_runtime("8.4.0"):
            self.skipTest("LVGL 8.4 SDK required")
        spec = {"project": "panel", "framework": "lvgl", "lvgl_release": "8.4.0",
                "generator_api_version": 2, "initial_page": "home", "screen": {"width": 160, "height": 80},
                "pages": [{"name": "home", "widgets": [{"id": "volume", "type": "slider"}]}]}
        self.document.write_text(json.dumps(spec), encoding="utf-8")
        accepted = self._run_cli("generate", "--compile-check", "--board-target", "esp_idf")
        self._assert_success(accepted)
        self.assertIn("LVGL 8.4.0", accepted.stderr)
        self.assertIn("LV_CONF_SKIP", accepted.stderr)
        self.assertIn("未编译链接", accepted.stderr)
        receipt = self.root / "out-delivery/.agent-gui/firmware-delivery.json"
        delivery = receipt.read_bytes()
        (self.output / "lv_conf.h").write_text("#define LV_USE_SLIDER 0\n")
        baseline = self._output_snapshot()
        rejected = self._run_cli("generate", "--compile-check")
        self.assertNotEqual(rejected.returncode, 0)
        for text in ("lv_conf.h", "LV_USE_SLIDER", "lv_conf_ui_requirements.h:", "volume"):
            self.assertIn(text, rejected.stderr)
        self.assertEqual(self._output_snapshot(), baseline)
        self.assertEqual(receipt.read_bytes(), delivery)

    def test_qt_tune_preserves_custom_code_and_warns_for_missing_images(self) -> None:
        self._fixture("dashboard.json", "gif.gif")
        self._assert_success(self._run_cli("generate", "--strict"))
        self.assertFalse((self.root / "out-delivery").exists())
        source = self.output / "dashboard.cpp"
        body = b"\n    /* custom Qt workspace integration */"
        marker = CUSTOM_BEGIN.encode("ascii")
        before = source.read_bytes()
        self.assertIn(marker, before)
        source.write_bytes(before.replace(marker, marker + body, 1))
        tuned = self._run_cli("tune", "--set", "save_button.width=140",
                              "--set", "hero_image.asset=not-delivered.png")
        self._assert_success(tuned)
        self.assertIn("warning:", tuned.stdout)
        self.assertIn("not-delivered.png", tuned.stdout)
        self.assertIn(body, source.read_bytes())
        self.assertIn(b"save_button_->setGeometry(16, 52, 140, 36);", source.read_bytes())

        spec = json.loads(self.document.read_bytes())
        self.assertEqual(spec["widgets"][1]["width"], 140)
        formatted = json.dumps(spec, separators=(",", ":")).encode("utf-8") + b"\r\n\r\n"
        self.document.write_bytes(formatted)
        mtime = self.document.stat().st_mtime_ns
        self._assert_success(self._run_cli("tune", "--set", "save_button.width=140"))
        self.assertEqual(self.document.read_bytes(), formatted)
        self.assertEqual(self.document.stat().st_mtime_ns, mtime)

    def test_staged_source_verification_failure_leaves_both_deliverables_untouched(self) -> None:
        self._fixture("dashboard.json", "gif.gif")
        self._assert_success(self._run_cli("generate", "--strict"))
        original = self.document.read_bytes()
        baseline = self._output_snapshot()
        result = self._run_cli("tune", "--set", "save_button.text=C:/private/path")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("absolute filesystem path found in generated source", result.stderr)
        self.assertEqual(self.document.read_bytes(), original)
        self.assertEqual(self._output_snapshot(), baseline)

    def test_both_generate_and_tune_reject_concurrent_raw_input_changes(self) -> None:
        self._fixture("dashboard.json", "gif.gif")
        original = self.document.read_bytes()
        self._assert_success(self._run_cli("generate", "--strict"))
        baseline = self._output_snapshot()
        # Deterministically perform an external byte-only change during real
        # staging in the CLI subprocess, before its locked publication guard.
        launcher = ["-c", f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
import ui_productivity as cli
emit = cli.generate

def edit_during_generation(*args, **kwargs):
    paths = emit(*args, **kwargs)
    with Path('project.json').open('ab') as stream:
        stream.write(b'\\r\\n')
    return paths

cli.generate = edit_during_generation
raise SystemExit(cli.main())
"""]
        for command, options in (("generate", ()), ("tune", ("--set", "save_button.width=140"))):
            with self.subTest(command=command):
                self.document.write_bytes(original)
                result = self._run_cli(command, "--strict", *options, launcher=launcher)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.document.read_bytes(), original + b"\r\n")
                self.assertEqual(self._output_snapshot(), baseline)


if __name__ == "__main__":
    unittest.main()
