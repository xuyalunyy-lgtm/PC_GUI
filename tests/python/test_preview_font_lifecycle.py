"""Exercise loaded-font ownership against the real, packaged WASM kernel."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from infrastructure.lvgl_simulator import find_embedded_runtime, generate_preview_font_bins


ROOT = Path(__file__).resolve().parents[2]
TEST_SUITE = "e2e"


class PreviewFontLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile = find_embedded_runtime() or {}
        node = cls.profile.get("font_node", "")
        if not node or not Path(node).is_file():
            raise unittest.SkipTest("bundled font converter runtime missing")
        if not (ROOT / "preview_wasm/dist/lvgl_preview.wasm").is_file():
            raise unittest.SkipTest("built WASM kernel missing")
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        spec = {
            "project": "font_lifecycle", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 240, "height": 100},
            "pages": [{"name": "main", "widgets": [{
                "id": "text", "type": "textarea", "text": "Font lifecycle ABC 123",
            }]}],
        }
        fonts = generate_preview_font_bins(spec, Path(cls.folder.name), cls.profile)
        cls.font = next(item["path"] for item in fonts if item["size"] == 14)

    def run_lifecycle(self, mode: str) -> None:
        result = subprocess.run(
            [self.profile["font_node"], str(ROOT / "preview_wasm/tests/font_lifecycle.mjs"),
             str(self.font), mode],
            cwd=ROOT, text=True, encoding="utf-8", errors="replace",
            capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["cycles"], 12)

    def test_destroy_focused_page_while_candidate_exists(self) -> None:
        self.run_lifecycle("destroy")

    def test_reset_loaded_font_page(self) -> None:
        self.run_lifecycle("reset")

    def test_reload_font_preserves_existing_widget_style_references(self) -> None:
        self.run_lifecycle("reload")


if __name__ == "__main__":
    unittest.main()
