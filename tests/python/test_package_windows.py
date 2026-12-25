"""Packaging safety and resource-selection tests; no PyInstaller build is run."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import package_windows as package


class PortablePackagePlanTests(unittest.TestCase):
    def test_unreadable_webview_host_rebuilds_in_stage_after_references(self):
        relative = Path("runtime/webview2/sdk/CanvasWebViewHost.exe")
        self.assertEqual(package.base_runtime_copies()[-1].destination, relative)
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / relative
            destination.parent.mkdir(parents=True)

            def compile_host(*, sdk_directory):
                self.assertEqual(sdk_directory, destination.parent)
                destination.write_bytes(b"recompiled")
                return destination, []

            module = SimpleNamespace(ensure_webview2_host=compile_host)
            with patch.dict(sys.modules, {"desktop.webview2_embed": module}), \
                    patch.object(package.shutil, "copy2", side_effect=PermissionError):
                package._copy_runtime_file(relative, destination, relative)
                self.assertEqual(destination.read_bytes(), b"recompiled")
                with self.assertRaises(PermissionError):
                    package._copy_runtime_file(relative, destination, relative)
                with self.assertRaises(PermissionError):
                    package._copy_runtime_file(relative, Path(tmp) / "loader.dll", Path("loader.dll"))

    def test_package_requires_both_kernel_hashes_and_the_offline_check(self):
        from desktop.package_diagnostics import kernel_hashes
        config = json.loads(package.CONFIG_FILE.read_text(encoding="utf-8"))
        self.assertIn("desktop/check_preview.cjs", config["readonly_data"])
        self.assertIn("preview_wasm/dist", config["readonly_data"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lvgl8").mkdir()
            (root / "lvgl_preview.wasm").write_bytes(b"nine")
            with self.assertRaises(FileNotFoundError):
                kernel_hashes(root)
            legacy = root / "lvgl8/lvgl_preview.wasm"
            legacy.write_bytes(b"eight")
            original = kernel_hashes(root)
            self.assertEqual(set(original), {"8.4.0", "9.5.0"})
            legacy.write_bytes(b"wrong")
            changed = kernel_hashes(root)
            self.assertNotEqual(original["8.4.0"], changed["8.4.0"])
            self.assertEqual(original["9.5.0"], changed["9.5.0"])

    def test_images_include_example_references_without_unrelated_imports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "examples").mkdir()
            (root / "images").mkdir()
            (root / "examples" / "page.json").write_text(json.dumps({"pages": [{"widgets": [{"asset": "selected.gif"}]}]}), encoding="utf-8")
            for name in ("demo.gif", "placeholder.png", "selected.gif", "private.png"):
                (root / "images" / name).write_bytes(b"image")
            with patch.object(package, "ROOT", root):
                names = {path.name for path in package.example_assets()}
            self.assertEqual(names, {"demo.gif", "placeholder.png", "selected.gif"})

    def test_example_asset_cannot_escape_image_directory(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "examples").mkdir()
            (root / "images").mkdir()
            (root / "examples" / "page.json").write_text('{"asset": "../private.png"}', encoding="utf-8")
            (root / "private.png").write_bytes(b"image")
            with patch.object(package, "ROOT", root), self.assertRaisesRegex(ValueError, "escapes images"):
                package.example_assets()

    def test_shipped_example_images_are_real_packaging_inputs(self) -> None:
        from PIL import Image

        # Exercise the production inventory with the checkout's actual files;
        # synthetic packaging plans cannot catch a missing or truncated asset.
        for path in package.example_assets():
            with self.subTest(asset=path.name), Image.open(path) as original:
                original.verify()
        with Image.open(package.ROOT / "images" / "demo.gif") as animation:
            self.assertGreater(animation.n_frames, 1)

    def test_runtime_copy_keeps_binaries_and_skips_archives_and_generated_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in ("bin/clang.exe", "bin/lldb.exe", "bin/lldb-server.exe", "lib/builtin.a",
                             "lib/manual/header.h", "manual/page.html", ".git/config", "download.zip",
                             "__pycache__/module.pyc"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"content")
            entry = package.RuntimeCopy(root, Path("runtime/compiler"), frozenset({"manual", "bin/lldb*.exe"}))
            copied = {destination.as_posix() for _source, destination in package.runtime_files(entry)}
            self.assertEqual(copied, {"runtime/compiler/bin/clang.exe", "runtime/compiler/lib/builtin.a",
                                      "runtime/compiler/lib/manual/header.h"})

    def test_offline_package_keeps_both_sdks_and_lvgl8_cmake_inputs(self) -> None:
        entries = {entry.destination.as_posix(): entry for entry in package.runtime_copies()}
        self.assertIn("runtime/lvgl-9.5.0", entries)
        self.assertFalse({"examples", "demos"} & entries["runtime/lvgl-8.4.0"].exclude_paths)

    def test_slim_copy_plan_keeps_windows_libraries_and_demo_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(package, "ROOT", root):
                entries = package.runtime_copies()
            for entry, keep, omit in (
                (next(e for e in entries if "llvm-mingw" in e.destination.name),
                 "lib/clang/22/lib/windows/clang_rt.builtins.a", "lib/clang/22/lib/linux/clang_rt.asan.a"),
                (next(e for e in entries if e.destination.name == "lvgl-8.4.0"),
                 "demos/music/assets/cover.c", "demos/music/screenshot1.gif"),
            ):
                for name in (keep, omit, "LICENSE.txt"):
                    path = entry.source / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"data")
                files = {path.relative_to(entry.source).as_posix() for path, _ in package.runtime_files(entry)}
                self.assertEqual(files, {keep, "LICENSE.txt"})

    def test_managed_paths_reject_sibling_and_checkout_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(package, "BUILD_ROOT", root / "build/windows"):
                self.assertEqual(package._managed_path(root / "build/windows/dist/app"), root / "build/windows/dist/app")
                for target in (root / "source.py", root / "build/windows-other", root / "build/windows/../source.py"):
                    with self.subTest(target=target), self.assertRaises(ValueError):
                        package._managed_path(target)

    def test_unknown_existing_package_is_preserved_and_owned_rebuild_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            build = root / "build/windows"
            candidate = build / "candidate"
            output = candidate / "dist" / "LVGLGui"
            output.mkdir(parents=True)
            user_file = output / "keep.txt"
            user_file.write_text("user content", encoding="utf-8")
            owner = candidate / "package-owner.json"
            with patch.multiple(package, ROOT=root, BUILD_ROOT=build):
                with self.assertRaisesRegex(RuntimeError, "unowned"):
                    package._claim_build_directory(candidate)
                self.assertEqual(user_file.read_text(encoding="utf-8"), "user content")
                owner.write_text(json.dumps({"schema": 1, "project_root": str(root), "package_root": str(output)}), encoding="utf-8")
                package._claim_build_directory(candidate)
                self.assertEqual(user_file.read_text(encoding="utf-8"), "user content")
                self.assertFalse((build / "dist").exists())

    def test_publish_failure_restores_executable_zip_and_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            stage = output / ".stage"
            for folder, version in ((output, "old"), (stage, "new")):
                app = folder / "dist" / package.APP_NAME
                app.mkdir(parents=True)
                (app / "LVGLGui.exe").write_text(version)
                (folder / package.ZIP_NAME).write_text(version)
            checksum = package.ZIP_NAME + ".sha256"
            (output / checksum).write_text("old")
            with self.assertRaises(FileNotFoundError):
                package._publish_package(stage, output)
            for folder, version in ((output, "old"), (stage, "new")):
                self.assertEqual((folder / "dist" / "LVGLGui" / "LVGLGui.exe").read_text(), version)
                self.assertEqual((folder / package.ZIP_NAME).read_text(), version)
            self.assertEqual((output / checksum).read_text(), "old")
            (stage / checksum).write_text("new")
            package._publish_package(stage, output)
            self.assertEqual((output / checksum).read_text(), "new")
            self.assertFalse((output / ".publish-previous").exists())


if __name__ == "__main__":
    unittest.main()
