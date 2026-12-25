#!/usr/bin/env python3
"""Read-only checks: published WASM dist stays in sync with source runtime."""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path


TEST_SUITE = "dist"
ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "preview_wasm" / "dist"
RUNTIME_SRC = ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js"
RUNTIME_DIST = DIST / "lvgl_preview_runtime.js"
BUILD_INFO = DIST / "build-info.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PreviewWasmDistSyncTests(unittest.TestCase):
    def test_both_kernel_releases_are_complete(self) -> None:
        from scripts.check_dist import validate_dist

        self.assertEqual(validate_dist(RUNTIME_DIST.parent, RUNTIME_SRC), [])

    def test_runtime_js_source_matches_dist(self) -> None:
        self.assertTrue(RUNTIME_SRC.is_file(), msg="Missing source runtime js")
        self.assertTrue(RUNTIME_DIST.is_file(), msg="Missing dist runtime js")
        self.assertEqual(
            _sha256(RUNTIME_SRC),
            _sha256(RUNTIME_DIST),
            msg="js/lvgl_preview_runtime.js 与 dist/ 不同步；请运行 python preview_wasm/build.py",
        )

    def test_build_info_records_runtime_sha256(self) -> None:
        self.assertTrue(BUILD_INFO.is_file(), msg="Missing dist/build-info.json")
        self.assertTrue(RUNTIME_DIST.is_file(), msg="Missing dist runtime js")
        info = json.loads(BUILD_INFO.read_text(encoding="utf-8"))
        artifacts = info.get("artifacts") or {}
        entry = artifacts.get("lvgl_preview_runtime.js")
        self.assertIsInstance(entry, dict, msg="build-info.json 缺少 lvgl_preview_runtime.js")
        self.assertEqual(entry.get("sha256"), _sha256(RUNTIME_DIST))
        self.assertEqual(int(entry.get("bytes") or 0), RUNTIME_DIST.stat().st_size)

    def test_dist_publishables_present(self) -> None:
        for name in (
            "lvgl_preview.js",
            "lvgl_preview.wasm",
            "lvgl_preview_runtime.js",
            "build-info.json",
            "THIRD_PARTY_LICENSES.txt",
        ):
            self.assertTrue((DIST / name).is_file(), msg=f"缺少发布产物 {name}")


if __name__ == "__main__":
    unittest.main()
