#!/usr/bin/env python3
"""Validate preview_wasm/dist publish whitelist + build-info hashes."""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path


TEST_SUITE = "dist"
ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "preview_wasm" / "dist"
ALLOWED = {
    "lvgl_preview.js",
    "lvgl_preview.wasm",
    "lvgl_preview_runtime.js",
    "build-info.json",
    "THIRD_PARTY_LICENSES.txt",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class DistWhitelistTests(unittest.TestCase):
    def test_only_allowed_publishables(self) -> None:
        self.assertTrue(DIST.is_dir(), msg=f"Missing dist: {DIST}")
        names = {path.name for path in DIST.iterdir() if path.is_file()}
        extra = names - ALLOWED
        self.assertFalse(extra, msg=f"dist 含非白名单文件: {sorted(extra)}")
        missing = ALLOWED - names
        self.assertFalse(missing, msg=f"缺少发布产物: {sorted(missing)}")

    def test_build_info_hashes(self) -> None:
        info_path = DIST / "build-info.json"
        self.assertTrue(info_path.is_file(), msg="Missing dist/build-info.json")
        info = json.loads(info_path.read_text(encoding="utf-8"))
        artifacts = info.get("artifacts") or {}
        for name in ("lvgl_preview.js", "lvgl_preview.wasm", "lvgl_preview_runtime.js"):
            path = DIST / name
            self.assertTrue(path.is_file(), msg=name)
            entry = artifacts.get(name) or {}
            self.assertEqual(entry.get("sha256"), _sha256(path), msg=name)
            self.assertEqual(int(entry.get("bytes") or 0), path.stat().st_size, msg=name)


if __name__ == "__main__":
    unittest.main()
