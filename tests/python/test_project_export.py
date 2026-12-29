import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application.project_export import ExportVerificationError, prepare_export
from infrastructure.publication import PublicationConflict, file_digest, publish_files
from ui_productivity import CUSTOM_BEGIN, SLOT_BEGIN, generate, verify_source


TEST_SUITE = "integration"


def _project(api=2, framework="lvgl"):
    return {
        "project": "delivery", "framework": framework, "lvgl_version": "9",
        "generator_api_version": api, "screen": {"width": 240, "height": 120}, "initial_page": "basic",
        "pages": [
            {"name": "basic", "widgets": [{"id": "save", "type": "button", "width": 100, "height": 30}]},
            {"name": "details", "widgets": []},
        ],
    }


class ProjectExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.out = self.root / "delivery"
        registry = patch("infrastructure.publication._registry_path", return_value=self.root / "transactions")
        registry.start()
        self.addCleanup(registry.stop)

    def _prepare(self, spec, *, verify=None):
        return prepare_export(self.out, spec, emit=lambda stage: generate(spec, stage, preserve=True), verify=verify)

    def _publish(self, spec):
        with self._prepare(spec) as prepared:
            publish_files(prepared.files, output=self.out)
            return prepared.paths

    def _put(self, rel, raw):
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    @patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
    def test_simulator_series_leave_device_files_fonts_and_receipts_identical(self):
        from application.firmware_delivery import publish_firmware_delivery
        from application.project_diagnostics import diagnose_project
        from application.resource_budget import detailed_resource_report
        from infrastructure.project_assets import ProjectAssets

        def snapshot(spec, folder):
            out = self.root / folder / "ui"
            with prepare_export(out, spec, emit=lambda stage: generate(spec, stage)) as prepared:
                publish_files(prepared.files, output=out)
                result = publish_firmware_delivery(out, prepared)
                self.assertIn("delivery_path", result, result)
            return {path.relative_to(out.parent): file_digest(path)
                    for path in out.parent.rglob("*") if path.is_file()}

        for api, release in ((2, "8.4.0"), (4, "9.5.0")):
            with self.subTest(release=release):
                plain = _project(api)
                plain.update(lvgl_version=release[0], lvgl_release=release)
                plain["pages"][0]["widgets"] = [
                    {"id": "reading", "type": "label", "text": "Live",
                     **({"binding": {"text": "device.name"}} if api == 4 else {})},
                    {"id": "slot", "type": "component", "component": "panel"},
                ]
                plain["components"] = [{"name": "panel", "width": 190, "height": 40, "widgets": [
                    {"id": "body", "type": "table", "text": "Sensor|Online"},
                ]}]
                demo = copy.deepcopy(plain)
                demo["pages"][0]["widgets"][0]["simulator_data"] = {
                    "text": {"preset": "custom", "values": ["试验一", "试验二"], "interval_ms": 1250}}
                demo["components"][0]["widgets"][0]["simulator_data"] = {
                    "display": {"preset": "thermal", "values": ["温度|25", "温度|36"], "interval_ms": 800}}
                saved = copy.deepcopy(demo)
                self.assertEqual(diagnose_project(demo), diagnose_project(plain))
                assets = ProjectAssets()
                self.assertEqual(detailed_resource_report(demo, assets), detailed_resource_report(plain, assets))
                self.assertEqual(snapshot(demo, release + "-demo"), snapshot(plain, release + "-plain"))
                self.assertEqual(demo, saved)

    def test_stale_export_cannot_replace_a_newer_delivery(self):
        from application.firmware_delivery import publish_firmware_delivery
        spec = _project()
        with self._prepare(spec) as first:
            publish_files(first.files, output=self.out)
            spec["pages"].pop()
            with self._prepare(spec) as second:
                publish_files(second.files, output=self.out)
                result = publish_firmware_delivery(self.out, second)
                self.assertIn("delivery_path", result, result)
            package = Path(result["delivery_path"])
            receipt = package / ".agent-gui/firmware-delivery.json"
            before = receipt.read_bytes()
            late = publish_firmware_delivery(self.out, first)
            self.assertIn("过期", late["delivery_error"])
            self.assertEqual(receipt.read_bytes(), before)
            self.assertFalse((package / "firmware/pages/ui_page_details.c").exists())

    def test_stale_listed_files_are_removed_unlisted_files_survive(self):
        previous = _project()
        previous["translations"] = {"en": {"hello": "Hello"}}
        generate(previous, self.out)
        strings = self.out / "ui_strings.json"
        original_strings = strings.read_bytes()
        firmware = self._put("firmware/board.c", b"Firmware bytes")
        unlisted_page = self._put("pages/ui_page_firmware.c", b"Not generated")
        unlisted_legacy = self._put("pages/page_firmware.c", b"Also not generated")
        user_file = self._put("user/notes.txt", b"Notes")
        spec = _project()
        spec["pages"].pop()

        def emit(stage):
            for existing in (firmware, unlisted_page, unlisted_legacy, user_file):
                self.assertFalse((stage / existing.relative_to(self.out)).exists())
            return generate(spec, stage, preserve=True)

        with prepare_export(self.out, spec, emit=emit) as prepared:
            for rel in ("pages/ui_page_details.c", "pages/ui_page_details.h"):
                target = self.out / rel
                self.assertEqual(prepared.files[target], (file_digest(target), None))
                self.assertTrue(target.exists())
            self.assertNotIn(strings, prepared.files)
            self.assertTrue(all(path.is_absolute() for path in prepared.paths))
            publish_files(prepared.files, output=self.out)
        self.assertEqual(strings.read_bytes(), original_strings)
        for path, data in ((firmware, b"Firmware bytes"), (unlisted_page, b"Not generated"),
                           (unlisted_legacy, b"Also not generated"), (user_file, b"Notes")):
            self.assertEqual(path.read_bytes(), data)

    def test_pre_receipt_translation_edits_are_preserved_or_conflict(self):
        previous = _project()
        previous["translations"] = {"en": {"hello": "Hello"}}
        generate(previous, self.out)
        strings = self.out / "ui_strings.json"
        translated = json.loads(strings.read_bytes())
        translated["en"]["hello"] = "Welcome to our product"
        edited = json.dumps(translated, indent=2).encode() + b"\n"
        strings.write_bytes(edited)

        original = {path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}
        with self.assertRaisesRegex(PublicationConflict, "unowned.*ui_strings.json"):
            self._publish(previous)
        self.assertEqual({path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}, original)
        # No new strings output may silently claim or remove the edited file.
        self._publish(_project())
        self.assertEqual(strings.read_bytes(), edited)
        self.assertNotIn("ui_strings.json", json.loads((self.out / ".agent-gui/export-ownership.json").read_bytes())["files"])

    def test_pre_receipt_identical_generated_strings_can_be_taken_over(self):
        previous = _project()
        previous["translations"] = {"en": {"hello": "Hello"}}
        generate(previous, self.out)
        # Older v2 deliveries did not include their translations in the inventory.
        manifest_path = self.out / "ui_manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["generated_files"].remove("ui_strings.json")
        manifest.pop("build")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        strings = self.out / "ui_strings.json"
        expected = file_digest(strings)
        self._publish(previous)
        ownership = json.loads((self.out / ".agent-gui/export-ownership.json").read_bytes())
        self.assertEqual(ownership["files"]["ui_strings.json"], expected)
        self._publish(_project())
        self.assertFalse(strings.exists())

    def test_translation_edit_during_emission_does_not_create_ownership(self):
        spec = _project()
        spec["translations"] = {"en": {"hello": "Hello"}}
        generate(spec, self.out)
        strings = self.out / "ui_strings.json"
        original = strings.read_bytes()
        strings.write_bytes(original.replace(b"Hello", b"Welcome"))

        def emit(stage):
            paths = generate(spec, stage)
            strings.write_bytes(original)
            return paths

        with self.assertRaisesRegex(PublicationConflict, "unowned.*ui_strings.json"):
            with prepare_export(self.out, spec, emit=emit):
                self.fail("accepted translation ownership not proven by the original bytes")
        self.assertFalse((self.out / ".agent-gui/export-ownership.json").exists())

    def test_unknown_collision_and_firmware_cmake_are_not_overwritten(self):
        user_source = self._put("pages/ui_page_basic.c", b"Hand-written page\r\n")
        with self.assertRaisesRegex(PublicationConflict, "unowned"):
            with self._prepare(_project()):
                self.fail("prepared an overwrite of unowned code")
        self.assertEqual(user_source.read_bytes(), b"Hand-written page\r\n")
        user_source.unlink()
        board_cmake = self._put("CMakeLists.txt", b"add_executable(firmware board.c)\n")
        with self.assertRaisesRegex(PublicationConflict, "unowned"):
            with self._prepare(_project(1)):
                self.fail("prepared an overwrite of firmware build rules")
        self.assertEqual(board_cmake.read_bytes(), b"add_executable(firmware board.c)\n")

    def test_preserves_existing_hooks_and_repairs_missing_header_in_modern_layouts(self):
        for api in (2, 3, 4):
            with self.subTest(api=api):
                self.out = self.root / f"delivery{api}"
                hook = self._put("user/ui_user_hooks.c", b"/* User hook */\r\n")
                compat = self._put("user/ui_data_port_v2_compat.c", b"/* Firmware adapter */\r\n")
                self._publish(_project(api))
                self.assertTrue(hook.with_suffix(".h").is_file())
                self.assertEqual(hook.read_bytes(), b"/* User hook */\r\n")
                self.assertEqual(compat.read_bytes(), b"/* Firmware adapter */\r\n")
                verify = []
                with self._prepare(_project(api), verify=lambda path: verify.append(path.name) or 0) as prepared:
                    self.assertNotIn(hook, prepared.paths)
                    self.assertEqual(prepared.files[hook], (file_digest(hook), hook.read_bytes()))
                    self.assertNotIn(hook.name, verify)
                    self.assertIn("ui_page_basic.c", verify)

    def test_direct_regeneration_repairs_partial_user_modules_without_rebuilding_unchanged_pages(self):
        for api in (2, 3, 4):
            with self.subTest(api=api):
                self.out = self.root / f"direct-{api}"
                spec = _project(api)
                keep = {"user/ui_user_hooks.c": b"/* User callbacks */\r\n"}
                if api >= 3:
                    keep.update({"user/ui_device_data_port.h": b"/* Board declarations */\r\n",
                                 "user/ui_data_port_v2_compat.c": b"/* Board adapter */\r\n"})
                for name, content in keep.items():
                    self._put(name, content)
                emitted = generate(spec, self.out)
                for name, content in keep.items():
                    path = self.out / name
                    self.assertEqual(path.read_bytes(), content)
                    self.assertNotIn(path, emitted)
                    self.assertIn(path.with_suffix(".h" if path.suffix == ".c" else ".c"), emitted)
                manifest = json.loads((self.out / "ui_manifest.json").read_bytes())
                inventory = {p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()}
                self.assertCountEqual(manifest["generated_files"], inventory)
                page = self.out / "pages/ui_page_basic.c"
                os.utime(page, (1_000_000_000, 1_000_000_000))
                original_time = page.stat().st_mtime_ns
                self.assertIn(page, generate(spec, self.out))
                self.assertEqual(page.stat().st_mtime_ns, original_time)
                spec["pages"][0]["widgets"][0]["width"] = 120
                generate(spec, self.out)
                self.assertNotEqual(page.stat().st_mtime_ns, original_time)

    def test_emitter_mutation_of_existing_owned_file_conflicts_at_publication(self):
        spec = _project()
        self._publish(spec)
        target = self.out / "pages" / "ui_page_basic.c"
        old = file_digest(target)

        def emit(stage):
            result = generate(spec, stage, preserve=True)
            target.write_bytes(b"Changed during emit\r\n")
            return result

        with prepare_export(self.out, spec, emit=emit) as prepared:
            self.assertEqual(prepared.files[target][0], old)
            with self.assertRaises(PublicationConflict):
                publish_files(prepared.files, output=self.out)
        self.assertEqual(target.read_bytes(), b"Changed during emit\r\n")

    def test_emitter_creation_of_absent_output_conflicts_at_publication(self):
        spec = _project()

        def emit(stage):
            result = generate(spec, stage, preserve=True)
            self._put("pages/ui_page_basic.c", b"New user content")
            return result

        with prepare_export(self.out, spec, emit=emit) as prepared:
            target = self.out / "pages" / "ui_page_basic.c"
            self.assertIsNone(prepared.files[target][0])
            with self.assertRaises(PublicationConflict):
                publish_files(prepared.files, output=self.out)
        self.assertFalse((self.out / "ui_manifest.json").exists())

    def test_verify_runs_only_on_stage_and_failure_does_not_publish(self):
        spec = _project()
        self._publish(spec)
        live = {path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}
        spec["pages"][0]["widgets"][0]["width"] = 140

        def verify(path):
            self.assertFalse(path.is_relative_to(self.out))
            if path.name == "ui_page_basic.c":
                self.assertIn(b", 140, 30)", path.read_bytes())
                return 1
            return 0

        with self.assertRaises(ExportVerificationError) as raised:
            with self._prepare(spec, verify=verify):
                self.fail("prepared an unverified export")
        self.assertEqual(raised.exception.failed_files, ["pages/ui_page_basic.c"])
        self.assertEqual({path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}, live)

    def test_v1_tune_preserves_outer_fence_and_nested_protected_crlf(self):
        for framework, suffix in (("lvgl", "c"), ("qt", "cpp")):
            with self.subTest(framework=framework):
                self.out = self.root / framework
                spec = _project(1, framework)
                spec["pages"][0]["widgets"].append({"id": "host", "type": "custom_container"})
                generate(spec, self.out)
                target = self.out / "pages" / f"page_basic.{suffix}"
                manual = b"    /* protected \xe4\xb8\xad */\r\n    custom();\r\n"
                prefix = b"/* User prefix */\r\n"
                raw = prefix + target.read_bytes().replace(b"\n", b"\r\n")
                tail = b"\r\n/* User suffix */\r\n"
                marker = CUSTOM_BEGIN.encode() + b"\r\n"
                target.write_bytes(raw.replace(marker, marker + manual, 1)
                                   .replace(SLOT_BEGIN.encode(), SLOT_BEGIN.encode() + b"\r\n    user_hook();", 1) + tail)
                spec["pages"][0]["widgets"][0]["width"] = 140
                verified = []

                def verify(path):
                    if path.name == target.name:
                        verified.append(path.read_bytes())
                    return verify_source(path)

                with self._prepare(spec, verify=verify) as prepared:
                    publish_files(prepared.files, output=self.out)
                actual = target.read_bytes()
                self.assertEqual(verified, [actual])
                self.assertTrue(actual.startswith(prefix))
                self.assertIn(marker + manual, actual)
                self.assertTrue(actual.endswith(tail))
                if framework == "lvgl":
                    self.assertIn(b"    user_hook();\r\n", actual)
                self.assertIn(b", 140, 30);\r\n", actual)

    def test_legacy_lvgl_widget_scope_changes_conflict_without_publishing(self):
        for receipt in (False, True):
            for change in ("widget", "type", "parent", "style", "callback", "focus", "missing_declaration"):
                with self.subTest(receipt=receipt, change=change):
                    self.out = self.root / f"delivery-{receipt}-{change}"
                    spec = _project(1)
                    widgets = spec["pages"][0]["widgets"]
                    widgets.insert(0, {"id": "panel", "type": "container", "width": 200, "height": 100})
                    if receipt:
                        self._publish(spec)
                    else:
                        generate(spec, self.out)
                    target = self.out / "pages/page_basic.c"
                    raw = target.read_bytes()
                    if receipt:
                        raw += b"\n/* User firmware integration */\n"
                    if change == "widget":
                        widgets.append({"id": "caption", "type": "label", "text": "Ready"})
                    elif change == "type":
                        widgets[1]["type"] = "switch"
                    elif change == "parent":
                        widgets[1]["parent"] = "panel"
                    elif change == "style":
                        widgets[1]["style"] = {"bg_color": "#223344"}
                    elif change == "callback":
                        widgets[1]["events"] = {"clicked": {"action": "navigate", "page": "details"}}
                    elif change == "focus":
                        widgets[1]["focusable"] = False
                    else:
                        raw = raw.replace(b"static lv_obj_t *save;\n", b"")
                    target.write_bytes(raw)
                    before = {path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}
                    with self.assertRaisesRegex(PublicationConflict, "matching legacy generated scope.*page_basic.c"):
                        self._publish(spec)
                    self.assertEqual({path: path.read_bytes() for path in self.out.rglob("*") if path.is_file()}, before)

    def test_pristine_legacy_receipt_allows_widget_scope_regeneration(self):
        spec = _project(1)
        self._publish(spec)
        spec["pages"][0]["widgets"].append({"id": "caption", "type": "label", "text": "Ready"})
        self._publish(spec)
        source = (self.out / "pages/page_basic.c").read_bytes()
        self.assertIn(b"static lv_obj_t *caption;", source)
        self.assertIn(b"caption = lv_label_create(page);", source)
        self.assertIn(b"view->caption = caption;", source)
        self.assertIn(b"lv_obj_t *caption;", (self.out / "pages/page_basic.h").read_bytes())

    def test_reordered_nonempty_legacy_custom_blocks_conflict(self):
        spec = _project(1)
        widgets = spec["pages"][0]["widgets"]
        widgets[:] = [{"id": "first", "type": "custom_container"}, {"id": "second", "type": "custom_container"}]
        generate(spec, self.out)
        target = self.out / "pages/page_basic.c"
        marker = CUSTOM_BEGIN.encode() + b"\n"
        old = target.read_bytes().replace(marker, marker + b"    first_hook();\n", 1)
        target.write_bytes(old)
        widgets.reverse()
        with self.assertRaisesRegex(PublicationConflict, "reordered"):
            with self._prepare(spec):
                self.fail("prepared an ambiguous custom code move")
        self.assertEqual(target.read_bytes(), old)

    def test_lone_flat_v1_sources_are_migrated_and_archived_byte_for_byte(self):
        flat = {"page": "basic", "framework": "lvgl", "lvgl_version": "9", "generator_api_version": 1, "widgets": []}
        generate(flat, self.out)
        source, header = self.out / "basic.c", self.out / "basic.h"
        header.unlink()
        marker = SLOT_BEGIN.encode() + b"\r\n"
        hand_written = b"    /* Legacy hook */\r\n    hook();\r\n"
        raw = source.read_bytes().replace(b"\n", b"\r\n").replace(marker, marker + hand_written, 1)
        source.write_bytes(raw)
        hook = self._put("user/ui_user_hooks.c", b"/* Don't replace me */\r\n")
        self._publish(_project())
        old_dir = self.out / "user/legacy_slots"
        self.assertFalse(source.exists())
        self.assertEqual((old_dir / "basic.c.original").read_bytes(), raw)
        self.assertIn(hand_written, (old_dir / "basic.c.txt").read_bytes())
        report = json.loads((old_dir / "migration_report.json").read_bytes())
        self.assertEqual((report[0]["source"], report[0]["type"]), ("basic.c", "USER_SLOTS"))
        self.assertEqual(hook.read_bytes(), b"/* Don't replace me */\r\n")

    def test_v1_manifest_transition_removes_old_pages_and_migrates_router(self):
        old = _project(1)
        generate(old, self.out)
        router = self.out / "router/ui_router.c"
        old_router = b"/* user router notes */\r\n" + router.read_bytes()
        router.write_bytes(old_router)
        self._publish(_project(2))
        self.assertFalse((self.out / "pages/page_basic.c").exists())
        self.assertFalse((self.out / "pages/page_details.c").exists())
        self.assertEqual((self.out / "user/legacy_slots/ui_router.c.original").read_bytes(), old_router)
        self.assertIn(b"ui_router_init_page", router.read_bytes())

    def test_v3_and_v4_previous_manifests_own_old_layout(self):
        for api in (3, 4):
            with self.subTest(api=api):
                self.out = self.root / f"delivery{api}"
                generate(_project(api), self.out)
                manual = self._put("user/local.c", b"/* hand-written */\r\n")
                to_publish = _project()
                to_publish["pages"].pop()
                self._publish(to_publish)
                self.assertFalse((self.out / "pages/ui_page_details.h").exists())
                self.assertFalse((self.out / "data/ui_data_port.h").exists())
                self.assertFalse((self.out / "preview/preview_program.json").exists())
                self.assertTrue((self.out / "user/ui_device_data_port.c").exists())
                self.assertEqual(manual.read_bytes(), b"/* hand-written */\r\n")

    def test_receipt_tracks_unnamed_sidecars_and_flat_renames(self):
        flat = {"page": "basic", "framework": "qt", "widgets": []}
        self._publish(flat)
        updated = copy.deepcopy(flat)
        updated["page"] = "controls"
        paths = self._publish(updated)
        self.assertEqual(paths, [self.out / "controls.h", self.out / "controls.cpp"])
        self.assertFalse((self.out / "basic.h").exists())
        self.assertFalse((self.out / "basic.cpp").exists())

    def test_receipt_cannot_claim_arbitrary_firmware_or_unfenced_root_code(self):
        spec = _project()
        self._publish(spec)
        receipt = self.out / ".agent-gui/export-ownership.json"
        original = json.loads(receipt.read_bytes())
        firmware_notes = self._put("firmware/notes.txt", b"Unowned notes")
        tampered = copy.deepcopy(original)
        tampered["files"]["firmware/notes.txt"] = file_digest(firmware_notes)
        receipt.write_text(json.dumps(tampered), encoding="utf-8")
        with self.assertRaisesRegex(PublicationConflict, "Invalid export ownership entry"):
            with self._prepare(spec):
                self.fail("accepted a receipt claiming arbitrary firmware")
        firmware_source = self._put("firmware.c", b"int main(void) { return 0; }\n")
        original["files"]["firmware.c"] = file_digest(firmware_source)
        receipt.write_text(json.dumps(original), encoding="utf-8")
        self._publish(spec)
        self.assertEqual(firmware_source.read_bytes(), b"int main(void) { return 0; }\n")
        self.assertEqual(firmware_notes.read_bytes(), b"Unowned notes")

    def test_receipt_detects_replaced_build_rules_even_when_manifest_lists_them(self):
        self._publish(_project())
        board_cmake = self._put("CMakeLists.txt", b"add_executable(firmware main.c)\r\n")
        with self.assertRaisesRegex(PublicationConflict, "CMakeLists.txt"):
            with self._prepare(_project()):
                self.fail("accepted overwriting replaced build rules")
        self.assertEqual(board_cmake.read_bytes(), b"add_executable(firmware main.c)\r\n")

    def test_unsafe_manifest_entry_is_never_followed(self):
        spec = _project()
        generate(spec, self.out)
        outside = self.root / "firmware.c"
        outside.write_bytes(b"keep me")
        manifest = self.out / "ui_manifest.json"
        data = json.loads(manifest.read_bytes())
        data["generated_files"].append("../firmware.c")
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(PublicationConflict):
            with self._prepare(spec):
                self.fail("prepared a traversing manifest")
        self.assertEqual(outside.read_bytes(), b"keep me")

    def test_rejects_generated_case_collisions_and_nonstage_paths(self):
        for escaping in (False, True):
            with self.subTest(escaping=escaping):
                def emit(stage):
                    if escaping:
                        return [stage / ".." / "outside.c"]
                    first, second = stage / "A.c", stage / "a.c"
                    first.write_bytes(b"first")
                    second.write_bytes(b"second")
                    return [first, second]

                with self.assertRaises(PublicationConflict):
                    with prepare_export(self.out, _project(), emit=emit):
                        self.fail("prepared colliding paths")

    def test_rejects_linked_output_subdirectory_without_following_it(self):
        outside = self.root / "firmware"
        outside.mkdir()
        self.out.mkdir()
        link = self.out / "pages"
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                           check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(PublicationConflict):
            with self._prepare(_project()):
                self.fail("prepared a write through a linked directory")
        self.assertEqual(list(outside.iterdir()), [])
