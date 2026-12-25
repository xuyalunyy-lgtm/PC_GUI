"""Regression checks for missing/stale publishables and automatic suite coverage."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.check_dist import ARTIFACTS, PUBLISHABLES, validate_dist
from scripts.run_tests import partition, suite_for


class DistValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.source = self.root / "runtime.js"
        self.source.write_bytes(b"runtime source")
        metadata = {}
        for name in ARTIFACTS:
            data = self.source.read_bytes() if name == "lvgl_preview_runtime.js" else name.encode()
            (self.dist / name).write_bytes(data)
            metadata[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        for directory, release, factory in ((self.dist, "9.5.0", "createLvglPreview"),
                                            (self.dist / "lvgl8", "8.4.0", "createLvglPreview8")):
            directory.mkdir(exist_ok=True)
            if directory != self.dist:
                for name in ARTIFACTS:
                    (directory / name).write_bytes((self.dist / name).read_bytes())
            info = {"artifacts": metadata, "lvgl_version": release, "factory": factory,
                    "color_depth": 16, "display_format": "RGB565"}
            (directory / "build-info.json").write_text(json.dumps(info), encoding="utf-8")
            (directory / "THIRD_PARTY_LICENSES.txt").write_text("licenses", encoding="utf-8")

    def test_missing_or_substituted_lvgl8_build_fails(self) -> None:
        info = self.dist / "lvgl8" / "build-info.json"
        info.write_bytes((self.dist / "build-info.json").read_bytes())
        self.assertTrue(any("8.4.0" in message for message in validate_dist(self.dist, self.source)))
        info.unlink()
        self.assertTrue(any("lvgl8/Missing" in message for message in validate_dist(self.dist, self.source)))

    def test_complete_matching_publishables_pass(self) -> None:
        self.assertEqual(validate_dist(self.dist, self.source), [])

    def test_matching_hashes_do_not_hide_an_old_display_configuration(self) -> None:
        for directory in (self.dist, self.dist / "lvgl8"):
            path = directory / "build-info.json"
            original = json.loads(path.read_text(encoding="utf-8"))
            for change in ({"color_depth": 32}, {"display_format": "ARGB8888"}):
                with self.subTest(directory=directory, change=change):
                    path.write_text(json.dumps({**original, **change}), encoding="utf-8")
                    errors = validate_dist(self.dist, self.source)
                    self.assertTrue(any("RGB565" in message for message in errors))
            path.write_text(json.dumps(original), encoding="utf-8")

    def test_missing_directory_or_each_publishable_fails(self) -> None:
        self.assertTrue(validate_dist(self.root / "missing", self.source))
        for name in PUBLISHABLES:
            with self.subTest(name=name):
                path = self.dist / name
                data = path.read_bytes()
                path.unlink()
                self.assertTrue(validate_dist(self.dist, self.source))
                path.write_bytes(data)

    def test_tampered_artifact_fails_hash_and_size_checks(self) -> None:
        (self.dist / "lvgl_preview.wasm").write_bytes(b"modified")
        errors = validate_dist(self.dist, self.source)
        self.assertTrue(any("hash mismatch" in error for error in errors))
        self.assertTrue(any("size mismatch" in error for error in errors))

    def test_valid_hashes_do_not_hide_stale_runtime_source(self) -> None:
        self.source.write_bytes(b"changed source")
        self.assertTrue(any("source and dist differ" in error for error in validate_dist(self.dist, self.source)))

    def test_unexpected_directory_and_malformed_metadata_fail(self) -> None:
        (self.dist / "scratch").mkdir()
        (self.dist / "build-info.json").write_text("[]", encoding="utf-8")
        errors = validate_dist(self.dist, self.source)
        self.assertTrue(any("Unexpected publishable" in error for error in errors))
        self.assertTrue(any("Invalid build-info" in error for error in errors))


class SuiteDiscoveryTests(unittest.TestCase):
    def test_unmarked_new_test_is_included_exactly_once(self) -> None:
        class NewTest(unittest.TestCase):
            def runTest(self):
                pass

        test = NewTest()
        groups = partition([test])
        self.assertEqual(groups["fast"], [test])
        self.assertEqual(sum(map(len, groups.values())), 1)

    def test_module_class_and_method_tiers_have_explicit_precedence(self) -> None:
        class TieredTest(unittest.TestCase):
            TEST_SUITE = "integration"
            TEST_SUITES = {"runTest": "e2e"}

            def runTest(self):
                pass

        test = TieredTest()
        self.assertEqual(suite_for(test), "e2e")
        with patch.object(TieredTest, "TEST_SUITES", {}):
            self.assertEqual(suite_for(test), "integration")

    def test_unknown_tier_fails_instead_of_dropping_test(self) -> None:
        class MisspelledTest(unittest.TestCase):
            TEST_SUITE = "integation"

            def runTest(self):
                pass

        with self.assertRaisesRegex(ValueError, "Unknown TEST_SUITE"):
            partition([MisspelledTest()])


if __name__ == "__main__":
    unittest.main()
