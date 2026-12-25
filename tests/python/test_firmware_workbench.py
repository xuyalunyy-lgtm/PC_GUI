"""Exercise desktop firmware commands through the same service as WebView."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService
from application.project_export import _DELIVERY_RECEIPT


def _files(root: Path):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class FirmwareWorkbenchTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", self.root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=self.root / "recovery")))
        self.enterContext(patch("infrastructure.publication._registry_path", return_value=self.root / "registry"))
        self.out = self.root / "out"
        self.delivery = self.root / "out-delivery"
        self.target = self.root / "device" / "ui"
        self.target.mkdir(parents=True)
        self.project = self.root / "project.json"
        self.asset = self.root / "images" / "badge.png"
        self.asset.parent.mkdir()
        Image.new("RGB", (24, 16), "teal").save(self.asset)
        spec = {
            "project": "panel", "project_id": "abcabc1231230000", "framework": "lvgl",
            "generator_api_version": 3, "lvgl_release": "9.5.0", "lvgl_version": "9",
            "screen": {"width": 200, "height": 120}, "initial_page": "home",
            "pages": [
                {"name": "home", "widgets": [{"id": "power", "type": "slider", "width": 90, "height": 15}]},
                {"name": "details", "widgets": [{"id": "image", "type": "image", "asset": "badge.png"}]},
            ],
        }
        self.project.write_text(json.dumps(spec), "utf-8")
        self._open()

    def _open(self):
        self.editor = EditorService()
        self.addCleanup(self.editor.shutdown_lifecycle)
        self.context = {}
        self._command("open_file", path=str(self.project))
        self._overview()

    def _command(self, name, *, success=True, **payload):
        response = self.editor.handle_command({"name": name, "payload": payload})
        result = response["result"]
        self.assertEqual(result["ok"], success, result.get("error"))
        return result

    def _query(self, name, **payload):
        return self._command(name, **{**self.context, **payload})

    def _overview(self, **options):
        view = self._command("resource_overview", **options)
        self.context = {key: view[key] for key in ("revision", "asset_context_token")}
        return view

    def _pick(self, path=None, *, success=True):
        return self._query("pick_firmware_target", _picked_firmware_target=str(path or self.target), success=success)

    def _generate(self):
        result = self._command("generate", folder=str(self.out))
        self.assertEqual(result.get("delivery_path"), str(self.delivery))

    def _commit(self, preview, *, success=True, confirm=True):
        return self._query("firmware_commit", plan_id=preview["plan_id"], confirm=confirm, success=success)

    def test_only_successful_sync_advances_all_profiles_and_rollback_restores_last_baseline(self):
        self._pick()
        self.assertIsNone(self._overview()["report"]["delta"])
        self._query("firmware_preview", success=False)
        self._generate()
        self.assertIsNone(self._overview()["report"]["delta"])
        first = self._query("firmware_preview")
        self.assertTrue(first["sync"]["initial"])
        self.assertEqual(_files(self.target), {})
        self._commit(first)
        self._commit(first, success=False)
        before = _files(self.target)
        self.assertEqual(before, _files(self.delivery / "firmware"))
        for depth in (16, 32):
            for keep in (True, False):
                report = self._overview(color_depth=depth, keep_page=keep)["report"]
                self.assertEqual(set(report["delta"].values()), {0})
        self._command("delete_page", page="details")
        edited = self._overview()
        delta = edited["report"]["delta"]
        self.assertLess(delta["flash"], 0)
        self.assertFalse(edited["output"])
        self._query("firmware_preview", success=False)
        self._generate()
        self.assertEqual(self._overview()["report"]["delta"], delta)
        preview = self._query("firmware_preview")
        self.assertEqual(_files(self.target), before)
        changed = self._commit(preview)["sync"]
        self.assertIn("pages/ui_page_details.c", changed["remove_sources"])
        self.assertIn("dependencies/lvgl_assets/ui_img_badge.c", changed["remove_sources"])
        self.assertEqual(_files(self.target), _files(self.delivery / "firmware"))
        self.assertEqual(self._overview()["report"]["delta"]["flash"], 0)
        rollback = self._query("firmware_preview", rollback=True)
        self.assertEqual(rollback["sync"]["add_sources"], changed["remove_sources"])
        self._commit(rollback)
        self.assertEqual(_files(self.target), before)
        self.assertEqual(self._overview()["report"]["delta"], delta)
        self._query("firmware_preview", rollback=True, success=False)

    def test_picker_restrictions_project_local_preferences_and_fresh_generation_required(self):
        self._query("pick_firmware_target", path=str(self.target), success=False)
        with patch.object(self.editor, "_generate_thread", object()):
            self._pick(success=False)
        self._pick(self.root, success=False)
        self._pick(self.root / "missing", success=False)
        (self.target / "user").mkdir()
        self._pick(self.target / "user", success=False)
        with patch.object(self.editor, "_desktop_file_io", False):
            self._pick(success=False)
            self.assertFalse(self._overview()["can_sync"])
        self._pick()
        self._command("generate", folder=str(self.target), success=False)
        self._command("generate", folder=str(self.target / "nested"), success=False)
        self.assertEqual(_files(self.target), {})
        self._generate()
        self._pick(self.out, success=False)
        self._pick(self.delivery / "firmware", success=False)
        self.assertEqual(self._overview()["sync"]["target"], str(self.target))
        self._commit(self._query("firmware_preview"))
        self._open()
        view = self._overview()
        self.assertEqual(view["sync"]["target"], str(self.target))
        self.assertTrue(view["sync"]["can_rollback"])
        self.assertEqual(view["report"]["delta"]["flash"], 0)
        self._query("firmware_preview", success=False)
        self._commit(self._query("firmware_preview", rollback=True))
        self.assertEqual(_files(self.target), {})
        self.target.rename(self.root / "disconnected")
        self._generate()

    def test_first_binding_via_old_receipt_and_stale_delivery_conflict(self):
        self._generate()
        shutil.copytree(self.delivery / "firmware", self.target, dirs_exist_ok=True)
        prior = self.root / "firmware-delivery.json"
        shutil.copy(self.delivery / _DELIVERY_RECEIPT, prior)
        self._pick()
        self._command("delete_page", page="details")
        self._overview()
        self._generate()
        before = _files(self.target)
        conflict = self._query("firmware_preview")
        self.assertFalse(conflict["sync"]["can_apply"])
        self.assertFalse(conflict["plan_id"])
        self._query("pick_firmware_receipt", path=str(prior), success=False)
        adopted = self._query("pick_firmware_receipt", _picked_firmware_receipt=str(prior))
        self.assertIn("pages/ui_page_details.c", adopted["sync"]["remove_sources"])
        self._commit(adopted, confirm=False, success=False)
        self.assertEqual(_files(self.target), before)
        self._commit(self._query("pick_firmware_receipt", _picked_firmware_receipt=str(prior)))
        self.assertEqual(_files(self.target), _files(self.delivery / "firmware"))
        (self.delivery / "firmware/ui_generated.h").write_bytes(b"external edit")
        result = self._command("generate", folder=str(self.out))
        self.assertIn("delivery_error", result)
        self._query("firmware_preview", success=False)

    def test_edit_external_resource_disk_and_new_export_invalidate_preview(self):
        self._pick()
        self._generate()
        self._query("firmware_preview", asset_context_token="old-token", success=False)
        preview = self._query("firmware_preview")
        self._generate()
        self._commit(preview, success=False)
        for path in (self.project, self.asset):
            preview = self._query("firmware_preview")
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            self._commit(preview, success=False)
            self._query("firmware_preview", success=False)
            path.write_bytes(original)
        preview = self._query("firmware_preview")
        self._command("delete_page", page="details")
        self._commit(preview, success=False)
        self.assertEqual(_files(self.target), {})
        self.assertIsNone(self._overview()["report"]["delta"])
