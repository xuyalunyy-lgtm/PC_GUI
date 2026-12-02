"""Compile the same exported design with each installed device SDK."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from domain.lvgl_targets import TARGETS
from lvgl_simulator import find_embedded_runtime
from infrastructure.project_assets import ProjectAssets
from ui_productivity import generate


ROOT = Path(__file__).resolve().parent


class DeviceSdkBuildTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_gallery_compiles_with_selected_sdk_headers(self):
        source = json.loads((ROOT / "examples/lvgl_control_gallery.json").read_text("utf-8"))
        # The gallery also demonstrates V9's scale widget; use the common subset.
        for page in source["pages"]:
            page["widgets"] = [w for w in page["widgets"] if w["type"] != "scale"]
        for target in TARGETS.values():
            with self.subTest(release=target.release), tempfile.TemporaryDirectory() as tmp:
                profile = find_embedded_runtime(target.release)
                if not profile:
                    self.skipTest(f"LVGL {target.release} SDK/toolchain not installed")
                out = Path(tmp)
                spec = {**source, "lvgl_release": target.release, "lvgl_version": target.major,
                        "display_target": {"width": 800, "height": 480}}
                files = generate(spec, out, resources=ProjectAssets(ROOT / "images"))
                manifest = json.loads((out / "ui_manifest.json").read_text("utf-8"))
                self.assertEqual(manifest["lvgl_release"], target.release)
                includes = {p.parent for p in files if p.suffix == ".h"} | {out, Path(profile["lvgl_root"])}
                config = (["-DLV_CONF_INCLUDE_SIMPLE", f"-I{ROOT / 'preview_wasm'}"]
                          if target.major == "9" else ["-DLV_CONF_SKIP"])
                result = subprocess.run(
                    [profile["compiler"], "-std=c11", "-Werror", "-fsyntax-only", *config,
                     *(f"-I{p}" for p in sorted(includes)), *(p for p in files if p.suffix == ".c")],
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
