"""R5 tests: dual Windows artifacts (Base Editor + Companion Native SDK), manifest validation, offline install, download resume/mirror, and self-test separation."""
from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import infrastructure.lvgl_simulator as simulator
import infrastructure.native_sdk as native_sdk
from application.editor_service import EditorService
from desktop import package_diagnostics
from domain.lvgl_targets import TARGETS
from infrastructure.font_subset import _parse_cmap
from scripts import package_windows as package
from scripts import verify_windows_package as verifier


def _populate_fake_sdk(runtime_root: Path, *, with_manifest: bool = True, compat_override: str | None = None) -> dict:
    for release in TARGETS:
        lvgl_dir = runtime_root / f"lvgl-{release}"
        lvgl_dir.mkdir(parents=True, exist_ok=True)
        (lvgl_dir / "lvgl.h").write_text(f"/* lvgl {release} */\n", encoding="utf-8")
        (lvgl_dir / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")
    for item in simulator.PORTABLE_TOOLCHAIN.values():
        exe = runtime_root / "toolchain" / str(item["directory"]) / str(item["executable"])
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"fake-exe-" + str(item["executable"]).encode("ascii"))
    sdl_dir = runtime_root / "sdl2" / str(simulator.SDL2_RUNTIME["directory"])
    for key in ("header", "import_lib", "dll"):
        p = sdl_dir / str(simulator.SDL2_RUNTIME[key])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"fake-sdl-" + key.encode("ascii"))
    manifest = native_sdk.build_native_sdk_manifest(runtime_root, source_commit="deadbeef", source_dirty=False)
    if compat_override is not None:
        manifest["sdk_compat_id"] = compat_override
    if with_manifest:
        (runtime_root / native_sdk.SDK_MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    return manifest


def _pack_sdk_zip(sdk_stage_root: Path, zip_path: Path, *, write_sha256: bool = True) -> str:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(sdk_stage_root.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(sdk_stage_root.parent).as_posix())
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    if write_sha256:
        zip_path.with_suffix(".zip.sha256").write_text(f"{digest}  {zip_path.name}\n", encoding="ascii")
    return digest


class NativeSdkManifestAndInstallTests(unittest.TestCase):
    def test_completed_install_survives_interrupted_backup_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _populate_fake_sdk(root)
            partial = root / ".b-leftover" / "toolchain"
            partial.mkdir(parents=True)
            (partial / "old.txt").write_text("partial old files")
            self.assertEqual(native_sdk.recover_interrupted_install(root), [])
            self.assertTrue(native_sdk.inspect_native_sdk(roots=(root,))["ok"])
            self.assertFalse(partial.parent.exists())
            self.assertFalse((root / "toolchain" / "old.txt").exists())

    def test_cancel_after_commit_does_not_uninstall_new_sdk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / native_sdk.NATIVE_SDK_ARTIFACT_NAME
            _populate_fake_sdk(sdk / "runtime")
            archive = root / "sdk.zip"
            _pack_sdk_zip(sdk, archive)
            target = root / "local"
            (target / "toolchain").mkdir(parents=True)
            (target / "toolchain" / "old.txt").write_text("old")
            rename = Path.rename

            def interrupt_after_commit(source, dest):
                moved = rename(source, dest)
                if moved.name == "retired-sdk":
                    raise KeyboardInterrupt
                return moved

            with mock.patch.object(Path, "rename", interrupt_after_commit), self.assertRaises(KeyboardInterrupt):
                native_sdk.install_native_sdk_archive(archive, target)
            self.assertEqual(native_sdk.recover_interrupted_install(target), [])
            self.assertTrue(native_sdk.inspect_native_sdk(roots=(target,))["ok"])
            self.assertFalse((target / "toolchain" / "old.txt").exists())

    def test_archive_targets_are_registered_unique_releases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / native_sdk.NATIVE_SDK_ARTIFACT_NAME
            manifest = _populate_fake_sdk(sdk / "runtime")
            archive = root / "sdk.zip"
            target = root / "local"
            for invalid in (None, "9.5.0", [], ["9.5.0", "9.5.0"], [123], ["9.5.0/extra"], ["9.6.0"]):
                with self.subTest(invalid=invalid):
                    manifest["targets"] = invalid
                    (sdk / "runtime" / native_sdk.SDK_MANIFEST_NAME).write_text(json.dumps(manifest))
                    _pack_sdk_zip(sdk, archive)
                    with self.assertRaisesRegex(ValueError, "targets"):
                        native_sdk.install_native_sdk_archive(archive, target)
                    self.assertEqual(native_sdk.has_partial_native_sdk_at(target), [])

    def test_install_stages_licenses_inside_the_archive_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "local"
            custom = target / "licenses" / "user.txt"
            custom.parent.mkdir(parents=True)
            custom.write_text("keep")
            sdk = root / native_sdk.NATIVE_SDK_ARTIFACT_NAME
            _populate_fake_sdk(sdk)
            archive = root / "sdk.zip"
            _pack_sdk_zip(sdk, archive)
            for _ in range(2):
                native_sdk.install_native_sdk_archive(archive, target)
                self.assertEqual(custom.read_text(), "keep")
                self.assertFalse((target / "sdk-licenses").exists())
                self.assertFalse(list(target.glob(".b-*")))

    def test_manifest_validation_detects_intact_mismatch_and_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp) / "runtime"
            _populate_fake_sdk(rt, with_manifest=True)

            ok, reason, errors, manifest = native_sdk.validate_manifest_at(rt)
            self.assertTrue(ok, errors)
            self.assertEqual(reason, "valid")
            self.assertEqual(manifest["sdk_compat_id"], native_sdk.sdk_compat_id())
            self.assertTrue(simulator.runtime_profile_at(rt, "9.5.0"))

            # Tamper with critical binary -> corrupted and refused by runtime_profile_at
            clang_rel = f"toolchain/{simulator.PORTABLE_TOOLCHAIN['compiler']['directory']}/{simulator.PORTABLE_TOOLCHAIN['compiler']['executable']}"
            (rt / clang_rel).write_bytes(b"tampered-binary")
            ok, reason, errors, _ = native_sdk.validate_manifest_at(rt)
            self.assertFalse(ok)
            self.assertEqual(reason, "corrupted")
            self.assertEqual(simulator.runtime_profile_at(rt, "9.5.0"), {})

            # Version mismatch -> refused
            rt2 = Path(tmp) / "runtime-mismatch"
            _populate_fake_sdk(rt2, with_manifest=True, compat_override="0000000000000000")
            ok, reason, errors, _ = native_sdk.validate_manifest_at(rt2)
            self.assertFalse(ok)
            self.assertEqual(reason, "version_mismatch")
            self.assertEqual(simulator.runtime_profile_at(rt2, "9.5.0"), {})

    def test_inspect_distinguishes_not_installed_corrupted_and_refuses_mixed_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            font_only = root / "app-runtime"
            for tool in simulator.FONT_CONVERTER.values():
                p = font_only / "font_tools" / str(tool["directory"]) / str(tool["executable"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"tool")

            empty_user = root / "user-runtime"
            empty_user.mkdir()
            status = native_sdk.inspect_native_sdk(roots=(font_only, empty_user))
            self.assertFalse(status["ok"])
            self.assertEqual(status["state"], "not_installed")
            self.assertEqual(status["errors"], [])

            # Split SDK across two roots (lvgl in A, toolchain+sdl2 in B) MUST NOT stitch!
            root_a = root / "split-a"
            root_b = root / "split-b"
            for release in TARGETS:
                (root_a / f"lvgl-{release}").mkdir(parents=True)
                (root_a / f"lvgl-{release}" / "lvgl.h").write_text("/* h */\n", encoding="utf-8")
            for item in simulator.PORTABLE_TOOLCHAIN.values():
                p = root_b / "toolchain" / str(item["directory"]) / str(item["executable"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"exe")
            sdl_dir = root_b / "sdl2" / str(simulator.SDL2_RUNTIME["directory"])
            for key in ("header", "import_lib", "dll"):
                p = sdl_dir / str(simulator.SDL2_RUNTIME[key])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"sdl")

            split_status = native_sdk.inspect_native_sdk(roots=(root_a, root_b))
            self.assertFalse(split_status["ok"])
            self.assertEqual(split_status["state"], "corrupted")

    def test_offline_install_preserves_font_tools_and_rejects_bad_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage_parent = root / "stage"
            sdk_dir = stage_parent / native_sdk.NATIVE_SDK_ARTIFACT_NAME
            _populate_fake_sdk(sdk_dir / "runtime", with_manifest=True)
            (sdk_dir / "licenses").mkdir(parents=True)
            (sdk_dir / "licenses" / "SDK-INDEX.txt").write_text("licenses\n", encoding="utf-8")
            zip_path = root / native_sdk.NATIVE_SDK_ZIP_NAME
            _pack_sdk_zip(sdk_dir, zip_path, write_sha256=True)

            user_runtime = root / "user-data" / "runtime"
            sentinel_font = user_runtime / "font_tools" / "keep.txt"
            sentinel_font.parent.mkdir(parents=True)
            sentinel_font.write_text("keep-me", encoding="utf-8")

            res = native_sdk.install_native_sdk_archive(zip_path, user_runtime)
            self.assertTrue(res["ok"])
            self.assertEqual(sentinel_font.read_text(encoding="utf-8"), "keep-me")
            status = native_sdk.inspect_native_sdk(roots=(user_runtime,))
            self.assertTrue(status["ok"])
            self.assertEqual(status["state"], "installed")

            # Bad SHA-256 rejected without harming installed SDK
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                native_sdk.install_native_sdk_archive(zip_path, user_runtime, expected_sha256="0" * 64)
            self.assertEqual(native_sdk.inspect_native_sdk(roots=(user_runtime,))["state"], "installed")

            # Mismatched compat ID rejected without harming installed SDK
            bad_parent = root / "bad-stage"
            bad_sdk = bad_parent / native_sdk.NATIVE_SDK_ARTIFACT_NAME
            _populate_fake_sdk(bad_sdk / "runtime", with_manifest=True, compat_override="deadbeef00000000")
            bad_zip = root / "bad-sdk.zip"
            _pack_sdk_zip(bad_sdk, bad_zip, write_sha256=False)
            with self.assertRaisesRegex(ValueError, "版本不匹配"):
                native_sdk.install_native_sdk_archive(bad_zip, user_runtime)
            self.assertEqual(native_sdk.inspect_native_sdk(roots=(user_runtime,))["state"], "installed")

            # Path traversal rejected
            evil_zip = root / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            with self.assertRaisesRegex(ValueError, "非法路径"):
                native_sdk.install_native_sdk_archive(evil_zip, user_runtime)


class DownloadHardeningTests(unittest.TestCase):
    def test_cancelled_lvgl_download_retries_cleanly_and_verifies_both_tags(self) -> None:
        self.assertEqual(set(simulator.LVGL_SOURCE_SHA256), set(TARGETS))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cancel = threading.Event()

            def download(url, archive, *, expected_sha256, **_kwargs):
                release = url.rsplit("/v", 1)[1]
                self.assertEqual(expected_sha256, simulator.LVGL_SOURCE_SHA256[release])
                with zipfile.ZipFile(archive, "w") as package:
                    package.writestr(f"lvgl-{release}/lvgl.h", release)
                if first_attempt:
                    cancel.set()

            first_attempt = True
            with mock.patch.object(simulator, "_download_zip", side_effect=download):
                path = root / "lvgl-9.5.0"
                with self.assertRaises(simulator.OperationCancelled):
                    simulator.download_lvgl9(path, cancel_event=cancel)
                self.assertEqual(list(root.iterdir()), [])
                cancel.clear()
                first_attempt = False
                self.assertEqual(simulator.download_lvgl9(path, cancel_event=cancel), (path.resolve(), "zip"))
                second = simulator.prepare_target_sdk(root, "8.4.0", reuse_installed=False)
                self.assertEqual((second / "lvgl.h").read_text(), "8.4.0")

    @unittest.skipUnless(os.name == "nt", "Windows host")
    def test_webview_package_mismatch_stops_before_extraction(self) -> None:
        from desktop import webview2_embed as web

        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            with mock.patch.object(web, "webview2_sdk_directory", return_value=sdk), \
                 mock.patch.object(web.urllib.request, "urlopen", return_value=io.BytesIO(b"incomplete")):
                exe, status = web.ensure_webview2_host()
            self.assertIsNone(exe)
            self.assertIn("SHA-256", "".join(status))
            self.assertEqual(list(sdk.iterdir()), [])

    def test_wasm_build_rejects_unpinned_emsdk_before_running_compiler(self) -> None:
        from preview_wasm import build

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / ".git").mkdir()
            with mock.patch.object(build, "find_emsdk", return_value=directory), \
                 mock.patch.object(build.subprocess, "check_output", return_value="mismatched") as check:
                with self.assertRaisesRegex(SystemExit, "emsdk 提交"):
                    build.build()
            check.assert_called_once_with(["git", "-C", str(directory), "rev-parse", "HEAD"], text=True)

    def test_cmap_groups_are_bounded_sorted_and_kept_as_ranges(self) -> None:
        def cmap(*ranges):
            groups = b"".join(struct.pack(">III", *group) for group in ranges)
            table = struct.pack(">HHIII", 12, 0, 16 + len(groups), 0, len(ranges)) + groups
            directory = struct.pack(">HHHHI", 0, 1, 3, 10, 12) + table
            return struct.pack(">4sH6x4sIII", b"OTTO", 1, b"cmap", 0, 28, len(directory)) + directory

        result = _parse_cmap(cmap((65, 67, 0), (68, 70, 3)))
        self.assertNotIn(65, result)
        self.assertEqual(len(result), 5)
        self.assertEqual(len(result._starts), 1)
        for data in (cmap((0x110000, 0x110001, 1)), cmap((2, 1, 1)), cmap((1, 4, 1), (4, 6, 1)),
                     cmap((1, 5, 65535)), cmap((1, 4, 1))[:-2]):
            with self.assertRaises(ValueError):
                _parse_cmap(data)

    def test_mirror_env_rewrites_github_node_and_npm_urls(self) -> None:
        env = {
            "AGENT_GUI_GITHUB_MIRROR": "https://mirror.local/gh",
            "AGENT_GUI_NODE_MIRROR": "https://mirror.local/node",
            "AGENT_GUI_NPM_REGISTRY": "https://mirror.local/npm",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertEqual(
                simulator._apply_download_mirror("https://github.com/lvgl/lvgl/archive/v9.5.0.zip"),
                "https://mirror.local/gh/https://github.com/lvgl/lvgl/archive/v9.5.0.zip",
            )
            self.assertEqual(
                simulator._apply_download_mirror("https://nodejs.org/dist/v24.11.1/node.zip"),
                "https://mirror.local/node/v24.11.1/node.zip",
            )
            self.assertEqual(
                simulator._apply_download_mirror("https://registry.npmjs.org/lv_font_conv/-/lv_font_conv-1.5.3.tgz"),
                "https://mirror.local/npm/lv_font_conv/-/lv_font_conv-1.5.3.tgz",
            )

    def test_download_file_resumes_from_part_and_verifies_sha256(self) -> None:
        payload = b"PK\x03\x04hello-resumed-payload-0123456789"
        expected_hash = hashlib.sha256(payload).hexdigest()
        seen_ranges: list[str | None] = []

        class _FakeResponse(io.BytesIO):
            def __init__(self, data: bytes, status: int) -> None:
                super().__init__(data)
                self.status = status

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.close()

        def fake_urlopen(req, timeout=120):
            rng = req.get_header("Range")
            seen_ranges.append(rng)
            if rng and rng.startswith("bytes="):
                start = int(rng.removeprefix("bytes=").rstrip("-"))
                return _FakeResponse(payload[start:], 206)
            return _FakeResponse(payload, 200)

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "tool.zip"
            part = archive.with_name(archive.name + ".part")
            part.write_bytes(payload[:10])
            with mock.patch.object(simulator.urllib.request, "urlopen", side_effect=fake_urlopen):
                simulator._download_file("https://example.invalid/tool.zip", archive, expected_sha256=expected_hash)
            self.assertEqual(seen_ranges, ["bytes=10-"])
            self.assertEqual(archive.read_bytes(), payload)
            self.assertFalse(part.exists())

            # Bad SHA-256 fails and cleans .part
            archive2 = Path(tmp) / "bad.zip"
            with mock.patch.object(simulator.urllib.request, "urlopen", side_effect=fake_urlopen):
                with self.assertRaisesRegex(OSError, "校验失败"):
                    simulator._download_file("https://example.invalid/bad.zip", archive2, expected_sha256="f" * 64)
            self.assertFalse(archive2.exists())
            self.assertFalse(archive2.with_name(archive2.name + ".part").exists())


class SplitPackagePlanAndDiagnosticsTests(unittest.TestCase):
    def test_base_and_native_sdk_copy_plans_are_disjoint(self) -> None:
        base_dests = {e.destination.as_posix() for e in package.base_runtime_copies()}
        sdk_dests = {e.destination.as_posix() for e in package.native_sdk_runtime_copies()}
        self.assertTrue(any("font_tools" in d for d in base_dests))
        self.assertTrue(any("CanvasWebViewHost.exe" in d for d in base_dests))
        self.assertFalse(any("toolchain" in d or "lvgl-" in d or "sdl2" in d for d in base_dests))
        self.assertTrue(any("lvgl-9.5.0" in d for d in sdk_dests))
        self.assertTrue(any("lvgl-8.4.0" in d for d in sdk_dests))
        self.assertTrue(any("toolchain" in d for d in sdk_dests))
        self.assertTrue(any("sdl2" in d for d in sdk_dests))
        self.assertEqual(base_dests & sdk_dests, set())

    def test_frozen_base_edition_refuses_implicit_native_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch("application.editor_service.SETTINGS_PATH", settings_path),
                mock.patch("infrastructure.lvgl_simulator.find_embedded_runtime", return_value={}),
                mock.patch("infrastructure.lvgl_simulator.prepare_embedded_runtime") as prepare,
                mock.patch("infrastructure.native_sdk.is_frozen_base_edition", return_value=True),
                mock.patch("infrastructure.native_sdk.inspect_native_sdk", return_value={
                    "ok": False, "state": "not_installed", "errors": [], "message": "not installed",
                }),
            ):
                svc = EditorService()
                try:
                    spec = svc.read_spec()
                    with self.assertRaisesRegex(RuntimeError, "LVGLGui-native-sdk-windows-x64.zip"):
                        svc._prepare_simulator_profile(spec)
                    prepare.assert_not_called()
                finally:
                    svc._closing = True

    def test_self_test_separates_not_installed_from_corrupted_on_base_edition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app_root = root / "app"
            app_root.mkdir()
            (app_root / "package-manifest.json").write_text(
                json.dumps({"edition": "base", "expected_sdk_compat_id": native_sdk.sdk_compat_id()}),
                encoding="utf-8",
            )
            data_root = root / "data"
            report_base = root / "self-test-base.json"
            with (
                mock.patch("infrastructure.paths.APP_ROOT", app_root),
                mock.patch("infrastructure.paths.DATA_ROOT", data_root),
                mock.patch("infrastructure.paths.ensure_user_data", side_effect=lambda: data_root.mkdir(parents=True, exist_ok=True)),
                mock.patch("desktop.webview2_embed.ensure_webview2_host", return_value=(app_root / "host.exe", ["ok"])),
                mock.patch("desktop.webview2_embed.find_evergreen_browser_folder", return_value=app_root),
                mock.patch("infrastructure.native_sdk.inspect_native_sdk", return_value={
                    "ok": False, "state": "not_installed", "root": None, "errors": [], "message": "not installed",
                }),
            ):
                code = package_diagnostics.run_self_test(report_base, require_native_sdk=False)
                self.assertEqual(code, 0)
                data = json.loads(report_base.read_text(encoding="utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["edition"], "base")
                self.assertEqual(data["native_sdk_state"], "not_installed")
                self.assertTrue(data["checks"]["native_sdk"]["skipped"])
                self.assertFalse(data["native_compile_verified"])
                self.assertTrue(data["checks"]["chinese_fonts"]["ok"])
                for release in TARGETS:
                    check = data["checks"]["preview_" + release]["detail"]
                    self.assertEqual((check["release"], check["mode"], check["clicks"]), (release, "wasm", 1))
                    self.assertTrue(check["retry"])
                    self.assertIn(release, data["checks"]["generators"]["detail"])
                self.assertIn("preview_wasm/dist/lvgl8/lvgl_preview.wasm", data["checks"]["http_assets"]["detail"])

                # Same base edition with --require-native-sdk MUST fail
                report_req = root / "self-test-req.json"
                code_req = package_diagnostics.run_self_test(report_req, require_native_sdk=True)
                self.assertEqual(code_req, 1)

            # Same base edition with CORRUPTED SDK MUST fail even without --require-native-sdk
            report_corrupt = root / "self-test-corrupt.json"
            with (
                mock.patch("infrastructure.paths.APP_ROOT", app_root),
                mock.patch("infrastructure.paths.DATA_ROOT", data_root),
                mock.patch("infrastructure.paths.ensure_user_data", side_effect=lambda: data_root.mkdir(parents=True, exist_ok=True)),
                mock.patch("desktop.webview2_embed.ensure_webview2_host", return_value=(app_root / "host.exe", ["ok"])),
                mock.patch("desktop.webview2_embed.find_evergreen_browser_folder", return_value=app_root),
                mock.patch("infrastructure.native_sdk.inspect_native_sdk", return_value={
                    "ok": False, "state": "corrupted", "root": str(data_root / "runtime"),
                    "errors": ["missing clang.exe"], "message": "corrupted",
                }),
            ):
                code_corrupt = package_diagnostics.run_self_test(report_corrupt, require_native_sdk=False)
                self.assertEqual(code_corrupt, 1)
                data_c = json.loads(report_corrupt.read_text(encoding="utf-8"))
                self.assertFalse(data_c["ok"])
                self.assertEqual(data_c["native_sdk_state"], "corrupted")
                self.assertFalse(data_c["checks"]["native_sdk"]["ok"])

    def test_verifier_native_sdk_overlay_flow(self) -> None:
        from tests.python.test_windows_package_verifier import _passing_self_test
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "LVGLGui.exe"
            exe.write_bytes(b"exe")
            sdk_zip = root / native_sdk.NATIVE_SDK_ZIP_NAME
            sdk_zip.write_bytes(b"zip")
            calls: list[list[str]] = []

            def fake_run(cmd, **_kwargs):
                calls.append(cmd)
                if "--self-test-json" in cmd:
                    out = Path(cmd[cmd.index("--self-test-json") + 1])
                    with_sdk = "--require-native-sdk" in cmd
                    out.write_text(json.dumps({
                        **_passing_self_test(native="--verify-native-compile" in cmd),
                        "edition": "base",
                        "native_sdk_state": "installed" if with_sdk else "not_installed",
                    }), encoding="utf-8")
                return {"exit_code": 0, "timed_out": False}

            with mock.patch.object(verifier, "_run_process", side_effect=fake_run):
                summary = verifier.verify_package(
                    exe, output=root / "out", skip_ui=True, native_sdk=sdk_zip, verify_native_compile=True,
                )
            self.assertTrue(summary["ok"], summary["errors"])
            self.assertEqual(len(calls), 3)
            self.assertIn("--self-test-json", calls[0])
            self.assertEqual(calls[1][1], "install-sdk")
            self.assertIn("--require-native-sdk", calls[2])
            self.assertIn("--verify-native-compile", calls[2])


if __name__ == "__main__":
    unittest.main()
