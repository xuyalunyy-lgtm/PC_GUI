#!/usr/bin/env python3
"""Phase-1 golden snapshots: freeze current LVGL generate() output without API changes."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from ui_productivity import generate, validate_spec


ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "golden" / "v1"
TEXT_SUFFIXES = {".c", ".h", ".json", ".txt"}


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _text_files(folder: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name == "_dsl.json":
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name == "CMakeLists.txt":
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
    return files


class GoldenV1StableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not GOLDEN.is_dir():
            raise unittest.SkipTest(f"missing golden directory: {GOLDEN}")
        cls.cases = sorted(path for path in GOLDEN.iterdir() if path.is_dir())
        if not cls.cases:
            raise unittest.SkipTest("no golden cases")

    def test_baseline_report_exists(self) -> None:
        report_path = GOLDEN / "baseline_report.json"
        self.assertTrue(report_path.is_file())
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report.get("generator_api_version"), 1)
        self.assertTrue(report.get("cases"))

    def test_golden_cases_match_regenerated_output(self) -> None:
        report = json.loads((GOLDEN / "baseline_report.json").read_text(encoding="utf-8"))
        for case_dir in self.cases:
            with self.subTest(case=case_dir.name):
                dsl_path = case_dir / "_dsl.json"
                self.assertTrue(dsl_path.is_file(), f"missing {dsl_path}")
                spec = json.loads(dsl_path.read_text(encoding="utf-8"))
                validate_spec(spec)
                with tempfile.TemporaryDirectory() as folder:
                    out = Path(folder)
                    generate(spec, out, embed_lvgl_font=False, generator_api_version=1)
                    expected = report["cases"][case_dir.name]["files"]
                    actual_files = {
                        path.relative_to(out).as_posix(): path
                        for path in out.rglob("*")
                        if path.is_file()
                    }
                    self.assertEqual(set(expected), set(actual_files), msg=case_dir.name)
                    for rel, meta in expected.items():
                        data = actual_files[rel].read_bytes()
                        self.assertEqual(meta["sha256"], hashlib.sha256(data).hexdigest(), msg=f"{case_dir.name}:{rel}")
                        golden_bytes = (case_dir / rel).read_bytes()
                        self.assertEqual(golden_bytes, data, msg=f"{case_dir.name}:{rel} bytes")

    def test_generate_twice_is_byte_identical(self) -> None:
        for case_dir in self.cases:
            with self.subTest(case=case_dir.name):
                spec = json.loads((case_dir / "_dsl.json").read_text(encoding="utf-8"))
                with tempfile.TemporaryDirectory() as folder:
                    first = Path(folder) / "a"
                    second = Path(folder) / "b"
                    first.mkdir()
                    second.mkdir()
                    generate(spec, first, embed_lvgl_font=False, generator_api_version=1)
                    generate(spec, second, embed_lvgl_font=False, generator_api_version=1)
                    self.assertEqual(_text_files(first), _text_files(second))

    def test_golden_sources_have_no_absolute_paths(self) -> None:
        banned = ("C:\\Users", "C:/Users", "/Users/", "Administrator\\Desktop")
        for case_dir in self.cases:
            for path in case_dir.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES and path.name != "CMakeLists.txt":
                    continue
                if path.name == "_dsl.json":
                    continue
                text = path.read_text(encoding="utf-8")
                for token in banned:
                    self.assertNotIn(token, text, msg=f"{case_dir.name}/{path.name}")


class GalleryCompileBaselineTests(unittest.TestCase):
    """Record gallery simulator create/build facts; failures are reported, not hidden."""

    TEST_SUITE = "e2e"

    def test_write_gallery_compile_baseline_note(self) -> None:
        from infrastructure.lvgl_simulator import create_project, find_embedded_runtime, configure_and_build

        gallery = ROOT / "examples" / "lvgl_control_gallery.json"
        self.assertTrue(gallery.is_file())
        spec = json.loads(gallery.read_text(encoding="utf-8"))
        profile = find_embedded_runtime()
        note = {
            "example": "examples/lvgl_control_gallery.json",
            "runtime_profile_present": bool(profile),
            "create_ok": False,
            "build_returncode": None,
            "build_excerpt": "",
        }
        with tempfile.TemporaryDirectory(prefix="lvgl-gallery-") as scratch:
            try:
                if not profile:
                    note["build_excerpt"] = "embedded runtime profile missing; create_project skipped"
                else:
                    project = create_project(spec, Path(scratch), profile)
                    note["create_ok"] = True
                    code, output = configure_and_build(project, profile)
                    note["build_returncode"] = code
                    note["build_excerpt"] = (output or "")[-2000:]
            except Exception as exc:  # noqa: BLE001
                note["build_excerpt"] = f"{type(exc).__name__}: {exc}"
        report_path = ROOT / "artifacts" / "golden" / "gallery_compile_report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(note, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.assertTrue(report_path.is_file())
        self.assertIn("example", note)
        if note["runtime_profile_present"]:
            self.assertTrue(note["create_ok"], msg=note.get("build_excerpt"))
            self.assertEqual(note["build_returncode"], 0, msg=note.get("build_excerpt"))


if __name__ == "__main__":
    unittest.main()
