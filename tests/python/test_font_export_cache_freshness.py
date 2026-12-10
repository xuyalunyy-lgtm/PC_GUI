"""The font export cache holds converter output only; derived files always come from the current generator."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import infrastructure.lvgl_simulator as simulator
from domain.project import normalize_project
from infrastructure.font_subset import _project_font_header_text
from infrastructure.lvgl_simulator import find_font_converter, generate_project_font

STALE = "/* header written by an older build */\n"


def _spec() -> dict:
    return normalize_project({
        "project": "font_cache_freshness",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "pages": [{"name": "main", "widgets": [
            {"id": "lbl", "type": "label", "x": 0, "y": 0, "width": 100, "height": 24, "text": "缓存新鲜度"},
        ]}],
    })


class FontExportCacheFreshnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache = self.root / "cache"
        env = mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(self.cache)})
        env.start()
        self.addCleanup(env.stop)
        self.spec = _spec()

    def _generate(self, stage: Path) -> Path:
        result = generate_project_font(self.spec, stage, self.profile, formats=("lvgl",))
        self.assertIsNotNone(result)
        return stage / "dependencies" / "fonts" / "ui_project_font.h"

    def _expected_header(self, stage: Path) -> str:
        sizes = simulator._generation_font_sizes(self.spec, stage)
        return _project_font_header_text(self.spec, converted=True, sizes=sizes)

    def test_cache_hit_writes_the_current_header_not_a_cached_copy(self) -> None:
        first = self._generate(self.root / "s1")
        entries = [path for path in (self.cache / "fonts").iterdir() if path.is_dir()]
        self.assertEqual(len(entries), 1)
        # An entry written by an older build may still carry its header.
        (entries[0] / first.name).write_text(STALE, encoding="utf-8")

        with mock.patch.object(simulator, "_run_cancellable", side_effect=AssertionError("should hit font cache")):
            second = self._generate(self.root / "s2")
        text = second.read_text(encoding="utf-8")
        self.assertEqual(text, self._expected_header(self.root / "s2"))
        self.assertIn("__cplusplus", text)

    def test_existing_output_directory_gets_its_header_refreshed(self) -> None:
        stage = self.root / "s1"
        header = self._generate(stage)
        header.write_text(STALE, encoding="utf-8")
        with mock.patch.object(simulator, "_run_cancellable", side_effect=AssertionError("fonts are already converted")):
            self._generate(stage)
        self.assertEqual(header.read_text(encoding="utf-8"), self._expected_header(stage))

    def test_output_format_bump_invalidates_cached_conversions(self) -> None:
        self._generate(self.root / "s1")
        real_run = simulator._run_cancellable
        calls: list[list[str]] = []

        def counting_run(command, **kwargs):
            calls.append(list(command))
            return real_run(command, **kwargs)

        with mock.patch.object(simulator, "_FONT_OUTPUT_FORMAT", simulator._FONT_OUTPUT_FORMAT + 1), \
                mock.patch.object(simulator, "_run_cancellable", side_effect=counting_run):
            self._generate(self.root / "s2")
        self.assertTrue(calls, "a new output format must not reuse conversions cached by the previous one")


if __name__ == "__main__":
    unittest.main()
