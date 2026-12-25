"""End-to-end LVGL sync against isolated temporary exports and UI roots."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application.firmware_delivery import publish_firmware_delivery
from application.firmware_sync import (
    apply_sync, preview_rollback, preview_sync, sync_status, validate_sync_paths,
)
from application.project_export import _DELIVERY_RECEIPT, _RECEIPT, prepare_export
from codegen.api import generate
from domain.lvgl_targets import project_target
from infrastructure import publication
from infrastructure.project_assets import ProjectAssets
from infrastructure.publication import PublicationConflict, file_digest, publish_files

_ID = "abcabc1231230000"
_HOME = "pages/ui_page_home.c"
_OLD = "pages/ui_page_details.c"


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _project(api=2, release="9.5.0"):
    return {
        "project": "panel", "project_id": _ID, "framework": "lvgl",
        "generator_api_version": api, "lvgl_release": release, "lvgl_version": release[0],
        "screen": {"width": 200, "height": 120}, "initial_page": "home",
        "pages": [
            {"name": "home", "widgets": [{"id": "power", "type": "slider", "width": 90, "height": 15}]},
            {"name": "details", "widgets": [{"id": "title", "type": "label", "text": "Details"}]},
        ],
    }


class FirmwareSyncTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.out = self.root / "out"
        self.package = self.root / "out-delivery"
        self.firmware = self.package / "firmware"
        self.target = self.root / "固件"
        self.target.mkdir()
        self.enterContext(patch.object(publication, "_registry_path", return_value=self.root / "transactions"))
        self.resources = ProjectAssets(self.root / "images")

    def _export(self, spec=None):
        spec = spec or _project()
        with prepare_export(self.out, spec, emit=lambda stage: generate(
                spec, stage, preserve=True, resources=self.resources)) as prepared:
            publish_files(prepared.files, output=self.out)
            result = publish_firmware_delivery(self.out, prepared)
            self.assertIn("delivery_path", result)
        return file_digest(self.out / _RECEIPT)

    def _preview(self, n=1, **options):
        return preview_sync(self.out, self.target, _ID, {"flash": n}, **options)

    def test_matrices_copy_only_generated_inputs_preserve_unknown_and_undo_initial(self):
        for release in ("8.4.0", "9.5.0"):
            for api in range(2, 1 + project_target(_project(release=release)).max_generator_api):
                with self.subTest(api=api, release=release):
                    receipt = self._export(_project(api, release))
                    self.target = self.root / f"device-{api}-{release}"
                    keep = ["user/ui_user_hooks.c", "board/custom.h", "pages/ui_page_custom.c",
                            "lv_conf.h", "CMakeLists.txt", "user_template/hooks.c"]
                    for name in keep:
                        path = self.target / name
                        path.parent.mkdir(exist_ok=True, parents=True)
                        path.write_bytes(b"custom")
                    untouched = _files(self.target)
                    plan = self._preview(export_receipt_sha256=receipt)
                    self.assertTrue(plan.summary()["initial"])
                    self.assertEqual(_files(self.target), untouched)
                    self.assertIsNone(sync_status(self.target, _ID)["baseline"])
                    result = apply_sync(plan)
                    generated = _files(self.firmware)
                    self.assertEqual(_files(self.target), {**untouched, **generated})
                    self.assertEqual(result["add_sources"], sorted(n for n in generated if n.endswith(".c")))
                    self.assertTrue(result["can_rollback"])
                    repeat = self._preview()
                    self.assertTrue(all(c["kind"] == "same" for c in repeat.changes))
                    self.assertEqual(apply_sync(repeat)["add_sources"], [])
                    undo = preview_rollback(self.target, _ID)
                    self.assertEqual(apply_sync(undo)["remove_sources"], result["add_sources"])
                    self.assertEqual(_files(self.target), untouched)
                    self.assertIsNone(sync_status(self.target, _ID)["baseline"])

    def test_skipped_exports_resources_repair_reverse_build_lists_and_baseline(self):
        self._export(_project(release="8.4.0"))
        apply_sync(self._preview())
        (self.target / _HOME).unlink()
        before = _files(self.target)
        spec = _project()
        spec["pages"].pop()
        self._export(spec)
        (self.root / "images").mkdir(exist_ok=True)
        Image.new("RGBA", (5, 4), (60, 90, 150, 128)).save(self.root / "images/badge.png")
        spec["pages"][0]["widgets"].extend([
            {"id": "icon", "type": "image", "asset": "badge.png"},
            {"id": "title", "type": "label", "text": "保存参数", "style": {"font_size": 20}},
        ])
        self._export(spec)
        plan = self._preview(3)
        self.assertIn(_HOME, [c["path"] for c in plan.changes if c["kind"] == "repair"])
        self.assertNotIn(_HOME, plan.summary()["add_sources"])
        self.assertIn(_OLD, plan.summary()["remove_sources"])
        self.assertIn("dependencies/lvgl_assets/ui_img_badge.c", plan.summary()["add_sources"])
        self.assertIn("dependencies/fonts/ui_project_font_20.c", plan.summary()["add_sources"])
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})
        result = apply_sync(plan)
        self.assertEqual(_files(self.target), _files(self.firmware))
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 3})
        rollback = preview_rollback(self.target, _ID)
        self.assertEqual(rollback.summary()["add_sources"], result["remove_sources"])
        self.assertEqual(rollback.summary()["remove_sources"], result["add_sources"])
        apply_sync(rollback)
        self.assertEqual(_files(self.target), before)
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})
        self.assertFalse(sync_status(self.target, _ID)["can_rollback"])

    def test_initial_adoption_requires_matching_bytes_or_explicit_old_receipt(self):
        self._export()
        shutil.copytree(self.firmware, self.target, dirs_exist_ok=True)
        copy = _files(self.target)
        initial = self._preview().summary()
        self.assertTrue(initial["initial"])
        self.assertTrue(initial["can_apply"])
        self.assertEqual(initial["add_sources"], [])
        prior = self.root / "prior.json"
        shutil.copy(self.package / _DELIVERY_RECEIPT, prior)
        spec = _project()
        spec["pages"].pop()
        self._export(spec)
        unowned = self._preview()
        self.assertFalse(unowned.summary()["can_apply"])
        with self.assertRaises(PublicationConflict):
            apply_sync(unowned)
        self.assertEqual(_files(self.target), copy)
        approved = self._preview(prior_receipt=prior)
        self.assertTrue(approved.summary()["can_apply"])
        self.assertIn(_OLD, approved.summary()["remove_sources"])
        original = prior.read_bytes()
        for override in ({"project_id": "other"}, {"project_id": ""},
                         {"files": {"firmware/user/hooks.h": "0" * 64, "更新清单.md": "0" * 64}}):
            prior.write_text(json.dumps({**json.loads(original), **override}), "utf-8")
            with self.assertRaises(PublicationConflict):
                self._preview(prior_receipt=prior)
        with self.assertRaises(PublicationConflict):
            apply_sync(approved)
        prior.write_bytes(original)
        apply_sync(self._preview(prior_receipt=prior))
        self.assertEqual(_files(self.target), _files(self.firmware))
        with self.assertRaises(PublicationConflict):
            self._preview(prior_receipt=prior)
        apply_sync(preview_rollback(self.target, _ID))
        self.assertEqual(_files(self.target), copy)

    def test_manual_changes_stop_whole_batch_and_rollback(self):
        self._export()
        apply_sync(self._preview())
        undo = preview_rollback(self.target, _ID)
        spec = _project()
        spec["pages"].pop()
        self._export(spec)
        (self.target / _OLD).write_bytes(b"custom changes in obsolete file")
        (self.target / _HOME).write_bytes(b"custom changes")
        before = _files(self.target)
        sync = self._preview(2)
        self.assertEqual({c["path"] for c in sync.changes if c["kind"] == "conflict"}, {_HOME, _OLD})
        for plan in (sync, undo, preview_rollback(self.target, _ID)):
            with self.assertRaises(PublicationConflict):
                apply_sync(plan)
            self.assertEqual(_files(self.target), before)
            self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})

    def test_reject_changed_package_export_revision_or_target(self):
        receipt = self._export()
        with self.assertRaises(PublicationConflict):
            self._preview(export_receipt_sha256="0" * 64)
        plan = self._preview(export_receipt_sha256=receipt)
        for path in (self.out / _RECEIPT, self.out / "ui_manifest.json", self.out / _HOME,
                     self.package / _DELIVERY_RECEIPT, self.firmware / _HOME):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                with self.assertRaises(PublicationConflict):
                    apply_sync(plan)
                self.assertEqual(_files(self.target), {})
                path.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "stale"):
            apply_sync(plan, guard=self._reject)
        (self.target / "ui_generated.h").write_bytes(b"unreviewed")
        with self.assertRaises(PublicationConflict):
            apply_sync(plan)
        self.assertEqual(_files(self.target), {"ui_generated.h": b"unreviewed"})
        self.assertFalse(sync_status(self.target, _ID)["can_rollback"])

    @staticmethod
    def _reject():
        raise ValueError("stale")

    def test_multi_target_independent_receipts_stale_preview_cannot_replace_owner(self):
        self._export()
        other = self.root / "other"
        other.mkdir()
        apply_sync(self._preview(1))
        apply_sync(preview_sync(self.out, other, _ID, {"flash": 2}))
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})
        self.assertEqual(sync_status(other, _ID)["baseline"], {"flash": 2})
        with self.assertRaises(PublicationConflict):
            preview_sync(self.out, self.target, "other", {})
        stale = self._preview(3)
        apply_sync(self._preview(4))
        with self.assertRaises(PublicationConflict):
            apply_sync(stale)
        apply_sync(preview_rollback(self.target, _ID))
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})
        self.assertEqual(sync_status(other, _ID)["baseline"], {"flash": 2})

    def test_damaged_backup_does_not_restore_partial_files_or_replace_baseline(self):
        self._export()
        apply_sync(self._preview())
        spec = _project()
        spec["pages"].pop()
        self._export(spec)
        apply_sync(self._preview(2))
        before = _files(self.target)
        pending = preview_rollback(self.target, _ID)
        path = pending.binding.path
        with zipfile.ZipFile(path) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        self.assertIn("backup/" + _OLD, contents)
        contents["backup/" + _OLD] = b"corrupted"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in contents.items():
                archive.writestr(name, data)
        # A changed receipt invalidates an existing preview. Even a fresh
        # preview cannot use bytes which disagree with the recorded file hash.
        for plan in (pending, preview_rollback(self.target, _ID)):
            with self.assertRaises(PublicationConflict):
                apply_sync(plan)
        self.assertEqual(_files(self.target), before)
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 2})

    def test_overlap_case_alias_and_link_rejected_before_writes(self):
        for output in (self.target, self.target / "new", self.root):
            with self.assertRaises(PublicationConflict):
                validate_sync_paths(output, self.target)
        self._export()
        with self.assertRaises(PublicationConflict):
            validate_sync_paths(self.out, self.firmware)
        (self.target / "UI_GENERATED.H").write_bytes(b"business")
        with self.assertRaises(PublicationConflict):
            self._preview()
        (self.target / "UI_GENERATED.H").unlink()
        linked = self.root / "business.h"
        linked.write_bytes(b"handwritten")
        os.link(linked, self.target / "ui_generated.h")
        with self.assertRaises(PublicationConflict):
            self._preview()
        self.assertEqual(linked.read_bytes(), b"handwritten")

    def test_failed_readback_and_abrupt_interruption_restore_files_and_baseline(self):
        class Interrupted(BaseException):
            pass

        self._export()
        apply_sync(self._preview(1))
        before = _files(self.target)
        spec = _project()
        spec["pages"].pop()
        self._export(spec)
        plan = self._preview(2)
        original_apply = publication._apply
        original_verify = publication._verify
        committed = False

        def failure_after_write(journal, entry, index, registry):
            nonlocal committed
            original_apply(journal, entry, index, registry)
            if entry.target == plan.binding.path:
                committed = True

        def fail_readback(target, expected):
            nonlocal committed
            if committed:
                committed = False
                raise OSError("readback failed")
            original_verify(target, expected)

        with patch.object(publication, "_apply", failure_after_write), patch.object(publication, "_verify", fail_readback):
            with self.assertRaisesRegex(OSError, "readback failed"):
                apply_sync(plan)
        self.assertEqual(_files(self.target), before)
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})

        def interrupt(journal, entry, index, registry):
            original_apply(journal, entry, index, registry)
            if index == 1:
                raise Interrupted

        with patch.object(publication, "_apply", interrupt):
            with self.assertRaises(Interrupted):
                apply_sync(self._preview(2))
        self.assertEqual(sync_status(self.target, _ID)["baseline"], {"flash": 1})
        self.assertEqual(_files(self.target), before)
        self.assertTrue(apply_sync(self._preview(2))["can_rollback"])
