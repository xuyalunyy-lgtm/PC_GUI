from __future__ import annotations

import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PATHS_MODULE = Path(__file__).resolve().parents[2] / "infrastructure" / "paths.py"


def load_paths(root: Path, *, frozen: bool, override: Path | None = None) -> SimpleNamespace:
    environment = {"LOCALAPPDATA": str(root / "local")}
    if override is not None:
        environment["AGENT_GUI_DATA_DIR"] = str(override)
    with (
        patch.dict(os.environ, environment, clear=True),
        patch.object(sys, "frozen", frozen, create=True),
        patch.object(sys, "_MEIPASS", str(root / "bundle"), create=True),
        patch.object(sys, "executable", str(root / "install" / "LVGLGui.exe")),
    ):
        return SimpleNamespace(**runpy.run_path(str(PATHS_MODULE)))


class FrozenPathTests(unittest.TestCase):
    def test_source_defaults_keep_checkout_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = load_paths(Path(temporary), frozen=False)
            checkout = PATHS_MODULE.parents[1]
            self.assertEqual(paths.APP_ROOT, checkout)
            self.assertEqual(paths.RESOURCE_ROOT, checkout)
            self.assertEqual(paths.DATA_ROOT, checkout)
            self.assertEqual(paths.IMAGE_DIR, checkout / "images")
            self.assertEqual(paths.PREVIEW_DIR, checkout / "runtime" / "preview")
            self.assertEqual(paths.runtime_search_roots(), (checkout / "runtime",))

    def test_frozen_resources_installation_and_writes_are_separate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = load_paths(root, frozen=True)
            self.assertEqual(paths.RESOURCE_ROOT, root / "bundle")
            self.assertEqual(paths.APP_ROOT, root / "install")
            self.assertEqual(paths.DATA_ROOT, root / "local" / "LVGLGui")
            for name in (
                "IMAGE_DIR", "LVGL_ASSET_DIR", "LOG_PATH", "SETTINGS_PATH",
                "RUNTIME_DIR", "PREVIEW_DIR", "PREVIEW_CACHE_DIR", "DEFAULT_GENERATED_DIR", "RECOVERY_ROOT",
            ):
                self.assertTrue(getattr(paths, name).is_relative_to(paths.DATA_ROOT), name)
            self.assertFalse(paths.DATA_ROOT.exists(), "Import must not write to the filesystem")
            self.assertEqual(paths.runtime_search_roots(), (
                root / "install" / "runtime", root / "bundle" / "runtime", paths.DATA_ROOT / "runtime",
            ))

    def test_data_override_preserves_but_does_not_seed_shared_images(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "isolated-data"
            paths = load_paths(root, frozen=True, override=data)
            paths.BUNDLED_IMAGE_DIR.mkdir(parents=True)
            (paths.BUNDLED_IMAGE_DIR / "demo.gif").write_bytes(b"bundled-demo")
            (paths.BUNDLED_IMAGE_DIR / "placeholder.png").write_bytes(b"bundled-placeholder")
            paths.IMAGE_DIR.mkdir(parents=True)
            (paths.IMAGE_DIR / "demo.gif").write_bytes(b"user-edited-demo")
            paths.ensure_user_data()
            paths.ensure_user_data()
            self.assertEqual(paths.DATA_ROOT, data)
            self.assertEqual(paths.RECOVERY_ROOT, data / "recovery")
            self.assertEqual((paths.IMAGE_DIR / "demo.gif").read_bytes(), b"user-edited-demo")
            self.assertFalse((paths.IMAGE_DIR / "placeholder.png").exists())
            self.assertEqual((paths.BUNDLED_IMAGE_DIR / "demo.gif").read_bytes(), b"bundled-demo")
            self.assertFalse((paths.RESOURCE_ROOT / ".ui_preview_cache").exists())

    def test_native_runtime_discovery_falls_back_without_writing(self) -> None:
        import infrastructure.lvgl_simulator as simulator

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            roots = (root / "install", root / "user")
            with (
                patch.object(simulator, "runtime_search_roots", return_value=roots),
                patch.object(simulator, "runtime_profile_at", side_effect=[{}, {"compiler": "user-clang"}]) as discover,
            ):
                self.assertEqual(simulator.find_embedded_runtime(), {"compiler": "user-clang"})
                self.assertEqual([call.args[0] for call in discover.call_args_list], list(roots))
            self.assertEqual(list(root.iterdir()), [])

    def test_font_only_runtime_does_not_require_native_compiler(self) -> None:
        import infrastructure.font_tools as font_tools
        import infrastructure.lvgl_simulator as simulator

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for tool in font_tools.FONT_CONVERTER.values():
                path = root / "font_tools" / tool["directory"] / tool["executable"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"tool")
            with patch.object(simulator, "runtime_search_roots", return_value=(root,)), \
                    patch.object(font_tools, "runtime_search_roots", return_value=(root,)):
                self.assertEqual(simulator.find_embedded_runtime(), {})
                profile = font_tools.find_font_converter()
            self.assertTrue(Path(profile["font_node"]).is_relative_to(root), profile)
            self.assertTrue(Path(profile["font_converter"]).is_relative_to(root), profile)

    def test_font_conversion_reads_bundle_and_writes_requested_output(self) -> None:
        import infrastructure.font_tools as font_tools

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            font_dir = root / "bundle" / "fonts"
            font_dir.mkdir(parents=True)
            font = font_dir / "SourceHanSansSC-Regular.otf"
            font.write_bytes(b"test-font")
            node, converter = root / "node.exe", root / "converter.js"
            node.write_bytes(b"tool")
            converter.write_bytes(b"tool")
            output = root / "user" / "preview-cache"
            commands = []

            def convert(command: list[str], **_kwargs) -> SimpleNamespace:
                commands.append(command)
                Path(command[command.index("-o") + 1]).write_bytes(b"converted")
                return SimpleNamespace(returncode=0)

            with patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}), patch.object(font_tools, "FONT_DIR", font_dir), patch.object(font_tools, "_run_cancellable", side_effect=convert):
                generated = font_tools.generate_project_font(
                    {"pages": [{"name": "main", "widgets": []}]}, output,
                    {"font_node": str(node), "font_converter": str(converter)}, formats=("bin",),
                )
            self.assertEqual(commands[0][commands[0].index("--font") + 1], str(font))
            self.assertTrue(generated.is_relative_to(output))
            self.assertEqual(generated.read_bytes(), b"converted")
            self.assertEqual(list(font_dir.iterdir()), [font])


if __name__ == "__main__":
    unittest.main()
