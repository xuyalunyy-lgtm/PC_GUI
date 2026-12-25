"""Themes keep manual colours; the Native SDK installs from the UI, recovers, and checks archives."""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import application.editor_service as editor_service
from application.document_lifecycle import RecoveryStore
from domain.lvgl_themes import (
    apply_custom_theme_to_spec,
    apply_theme_to_spec,
    build_custom_theme_preset,
    get_theme_preset,
    toggle_theme_polarity,
)
from infrastructure import native_sdk

RED = "#D32F2F"


def _spec() -> dict:
    return {
        "project": "theme_keep", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "alarm", "type": "button", "text": "Alarm", "x": 10, "y": 10, "width": 100, "height": 40},
            {"id": "ok", "type": "button", "text": "OK", "x": 120, "y": 10, "width": 100, "height": 40},
            {"id": "title", "type": "label", "text": "Title", "x": 10, "y": 60, "width": 120, "height": 24},
            {"id": "power", "type": "switch", "x": 10, "y": 100, "width": 50, "height": 26},
        ]}],
    }


def _widget(spec: dict, wid: str) -> dict:
    return next(w for w in spec["pages"][0]["widgets"] if w["id"] == wid)


def _rule(widget: dict, part: str, state: str) -> dict:
    return next(e["props"] for e in widget["styles"] if e.get("part") == part and e.get("state") == state)


class ThemeKeepsManualEditsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = _spec()
        apply_theme_to_spec(self.spec, "lvgl9_light", scope="project")
        self.light = get_theme_preset("lvgl9_light")
        self.dark = get_theme_preset("industrial_dark")
        # The user restyles one button and one state rule by hand.
        _widget(self.spec, "alarm")["style"]["bg_color"] = RED
        _rule(_widget(self.spec, "power"), "indicator", "checked")["bg_color"] = RED

    def test_first_theme_fills_unset_values(self) -> None:
        self.assertEqual(_widget(self.spec, "ok")["style"]["bg_color"], self.light.primary)
        self.assertEqual(_widget(self.spec, "title")["style"]["text_color"], self.light.text)

    def test_switching_preset_keeps_manual_values_and_updates_theme_owned_ones(self) -> None:
        kept: list[str] = []
        apply_theme_to_spec(self.spec, "industrial_dark", scope="project", kept=kept)
        alarm = _widget(self.spec, "alarm")["style"]
        self.assertEqual(alarm["bg_color"], RED, "the manual colour survives")
        self.assertEqual(alarm["text_color"], self.dark.on_primary, "its untouched values follow the theme")
        self.assertEqual(alarm["radius"], self.dark.button_radius)
        self.assertEqual(_widget(self.spec, "ok")["style"]["bg_color"], self.dark.primary)
        self.assertEqual(_widget(self.spec, "title")["style"]["text_color"], self.dark.text)
        self.assertEqual(_rule(_widget(self.spec, "power"), "indicator", "checked")["bg_color"], RED)
        self.assertEqual(_widget(self.spec, "power")["style"]["bg_color"], self.dark.track)
        self.assertEqual(sorted(kept), ["alarm", "power"])

    def test_overwrite_replaces_manual_values_too(self) -> None:
        kept: list[str] = []
        apply_theme_to_spec(self.spec, "industrial_dark", scope="project", keep_edits=False, kept=kept)
        self.assertEqual(_widget(self.spec, "alarm")["style"]["bg_color"], self.dark.primary)
        self.assertEqual(_rule(_widget(self.spec, "power"), "indicator", "checked")["bg_color"], self.dark.primary)
        self.assertEqual(kept, [])

    def test_custom_theme_and_day_night_toggle_follow_the_same_rule(self) -> None:
        brand = build_custom_theme_preset({"primary": "#0A7F5A", "text": "#102030", "name": "Brand"}, base_theme_id="lvgl9_light")
        apply_custom_theme_to_spec(self.spec, brand, scope="project")
        self.assertEqual(_widget(self.spec, "ok")["style"]["bg_color"], "#0A7F5A")
        self.assertEqual(_widget(self.spec, "alarm")["style"]["bg_color"], RED)

        # The previous custom theme is no preset: its values must still count as theme-owned.
        flipped = toggle_theme_polarity(self.spec)
        kept: list[str] = []
        apply_custom_theme_to_spec(self.spec, flipped, scope="project", kept=kept)
        self.assertEqual(flipped.mode, "dark")
        self.assertEqual(_widget(self.spec, "title")["style"]["text_color"], flipped.text)
        self.assertEqual(_widget(self.spec, "ok")["style"]["bg_color"], "#0A7F5A")
        self.assertEqual(_widget(self.spec, "alarm")["style"]["bg_color"], RED)
        self.assertEqual(sorted(kept), ["alarm", "power"])

        back = toggle_theme_polarity(self.spec)
        apply_custom_theme_to_spec(self.spec, back, scope="project")
        self.assertEqual(_widget(self.spec, "title")["style"]["text_color"], back.text)


class _ServiceCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        recovery_root = self.root / "recovery"
        for patcher in (
            mock.patch.object(editor_service, "SETTINGS_PATH", self.root / "settings.json"),
            mock.patch("application.editor_service.RecoveryStore", side_effect=lambda *a, **k: RecoveryStore(root=recovery_root)),
            mock.patch.object(RecoveryStore, "list_recoverable_sessions", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.svc = editor_service.EditorService()
        self.addCleanup(setattr, self.svc, "_closing", True)


class ThemeCommandTests(_ServiceCase):
    def test_apply_theme_reports_kept_widgets_and_overwrite_replaces_them(self) -> None:
        spec = _spec()
        apply_theme_to_spec(spec, "lvgl9_light", scope="project")
        _widget(spec, "alarm")["style"]["bg_color"] = RED
        self.svc._load_text(json.dumps(spec, ensure_ascii=False), mark_saved=True)

        result = self.svc.handle_command({"name": "apply_theme", "payload": {"theme_id": "industrial_dark", "scope": "project"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["kept_manual"], 1)
        self.assertEqual(_widget(self.svc._document.spec, "alarm")["style"]["bg_color"], RED)
        status = self.svc.status.cget("text")
        self.assertIn("alarm", status)
        self.assertIn("覆盖手工配色", status)

        result = self.svc.handle_command({"name": "apply_theme", "payload": {
            "theme_id": "minimal_gray", "scope": "project", "overwrite_custom": True}})
        self.assertEqual(result["result"]["kept_manual"], 0)
        self.assertEqual(_widget(self.svc._document.spec, "alarm")["style"]["bg_color"], get_theme_preset("minimal_gray").primary)

        # One undo step restores the manual colour.
        self.svc._undo_edit()
        self.assertEqual(_widget(self.svc._document.spec, "alarm")["style"]["bg_color"], RED)

    def test_day_night_toggle_keeps_manual_colours(self) -> None:
        spec = _spec()
        apply_theme_to_spec(spec, "lvgl9_light", scope="project")
        _widget(spec, "alarm")["style"]["bg_color"] = RED
        self.svc._load_text(json.dumps(spec, ensure_ascii=False), mark_saved=True)
        result = self.svc.handle_command({"name": "toggle_theme_polarity", "payload": {"scope": "project"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["mode"], "dark")
        self.assertEqual(result["result"]["kept_manual"], 1)
        self.assertEqual(_widget(self.svc._document.spec, "alarm")["style"]["bg_color"], RED)
        self.assertIn("工程主题", self.svc.status.cget("text"))


class NativeSdkInstallTests(_ServiceCase):
    def _dummy_archive(self) -> Path:
        archive = self.root / "LVGLGui-native-sdk-windows-x64.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("readme.txt", "not a real sdk")
        return archive

    def test_checksum_is_required_when_asked_and_the_target_stays_untouched(self) -> None:
        archive = self._dummy_archive()
        target = self.root / "runtime"
        with self.assertRaises(native_sdk.NativeSdkChecksumMissing):
            native_sdk.install_native_sdk_archive(archive, target, require_checksum=True)
        self.assertEqual([p.name for p in target.iterdir() if p.name != ".sdk-install.lock"], [])
        # A wrong sidecar is still a checksum failure, not a missing checksum.
        archive.with_name(archive.name + ".sha256").write_text("0" * 64 + "  " + archive.name, encoding="ascii")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            native_sdk.install_native_sdk_archive(archive, target, require_checksum=True)

    def test_only_one_installer_per_runtime_directory(self) -> None:
        target = self.root / "runtime"
        target.mkdir()
        with native_sdk._install_lock(target):
            with self.assertRaisesRegex(RuntimeError, "正在进行"):
                with native_sdk._install_lock(target):
                    self.fail("a second installer must not get the lock")
        with native_sdk._install_lock(target):
            pass  # released again

    def test_interrupted_install_is_rolled_back_to_the_previous_sdk(self) -> None:
        target = self.root / "runtime"
        (target / ".b-old" / "toolchain").mkdir(parents=True)
        (target / ".b-old" / "toolchain" / "version.txt").write_text("old", encoding="utf-8")
        (target / ".b-old" / "native-sdk-manifest.json").write_text("{\"old\": true}", encoding="utf-8")
        (target / "toolchain").mkdir()  # half-installed replacement
        (target / "toolchain" / "version.txt").write_text("new-partial", encoding="utf-8")
        (target / ".s-stage" / "runtime").mkdir(parents=True)
        (target / "font_tools").mkdir()  # never managed by the SDK

        restored = native_sdk.recover_interrupted_install(target)

        self.assertEqual(sorted(restored), ["native-sdk-manifest.json", "toolchain"])
        self.assertEqual((target / "toolchain" / "version.txt").read_text(encoding="utf-8"), "old")
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["font_tools", "native-sdk-manifest.json", "toolchain"])
        self.assertEqual(native_sdk.recover_interrupted_install(target), [], "nothing left to recover")

    def test_ui_install_command_reports_cancel_and_missing_checksum(self) -> None:
        cancelled = self.svc.handle_command({"name": "install_native_sdk", "payload": {}})
        self.assertTrue(cancelled["result"].get("cancelled"))

        archive = self._dummy_archive()
        calls: list[dict] = []

        def fake_install(path, target=None, **kwargs):
            calls.append({"path": Path(path), **kwargs})
            if kwargs.get("require_checksum"):
                raise native_sdk.NativeSdkChecksumMissing("no checksum")
            return {"ok": True, "installed_dir": str(self.root / "runtime"), "targets": ["9.5.0"], "file_count": 3}

        self.svc._native_sdk_missing = True
        with mock.patch.object(native_sdk, "install_native_sdk_archive", side_effect=fake_install):
            first = self.svc.handle_command({"name": "install_native_sdk", "payload": {"_picked_sdk_archive": str(archive)}})
            self.assertFalse(first["result"]["ok"])
            self.assertTrue(first["result"]["checksum_missing"])
            self.assertEqual(first["result"]["archive"], str(archive))
            self.assertTrue(self.svc.ui_state(include_scene=False)["native_sdk_missing"])

            # The page cannot waive the checksum by itself, for this or any other archive.
            forged = self.svc.handle_command({"name": "install_native_sdk", "payload": {
                "_picked_sdk_archive": str(archive), "allow_unverified": True}})
            self.assertTrue(forged["result"]["checksum_missing"])
            token = forged["result"]["unverified_token"]
            self.assertNotEqual(token, first["result"]["unverified_token"])
            stale = self.svc.handle_command({"name": "install_native_sdk", "payload": {
                "unverified_token": first["result"]["unverified_token"]}})
            self.assertFalse(stale["result"]["ok"])
            self.assertIn("已失效", stale["result"]["error"])

            # The grant is for the archive as checked: a changed file needs a new check.
            again = self.svc.handle_command({"name": "install_native_sdk", "payload": {"_picked_sdk_archive": str(archive)}})
            with archive.open("ab") as handle:
                handle.write(b"tampered")
            changed = self.svc.handle_command({"name": "install_native_sdk", "payload": {
                "unverified_token": again["result"]["unverified_token"]}})
            self.assertFalse(changed["result"]["ok"])
            self.assertIn("已改变", changed["result"]["error"])

            confirmed = self.svc.handle_command({"name": "install_native_sdk", "payload": {"_picked_sdk_archive": str(archive)}})
            second = self.svc.handle_command({"name": "install_native_sdk", "payload": {
                "unverified_token": confirmed["result"]["unverified_token"], "_picked_sdk_archive": "/elsewhere/other.zip"}})
            self.assertTrue(second["result"]["ok"], second)
            reused = self.svc.handle_command({"name": "install_native_sdk", "payload": {
                "unverified_token": confirmed["result"]["unverified_token"]}})
            self.assertFalse(reused["result"]["ok"])
        self.assertEqual([c["require_checksum"] for c in calls], [True, True, True, True, False])
        self.assertTrue(all(c["path"] == archive for c in calls))
        self.assertFalse(self.svc.ui_state(include_scene=False)["native_sdk_missing"], "installing clears the prompt flag")


if __name__ == "__main__":
    unittest.main()
