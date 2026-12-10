"""Golden snapshot & MCU memory-footprint regression tests for v2 (LVGL 8.4/9.5) and v4."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ui_productivity import generate, validate_spec

TEST_SUITE = "integration"

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_ROOT = ROOT / "tests" / "golden"
CASES = ("v2_lvgl8", "v2_lvgl9", "v4_lvgl9")
TEXT_SUFFIXES = {".c", ".h", ".json", ".txt"}


def _generate_uncached(spec: dict, out: Path, api_ver: int) -> None:
    # Goldens pin what the generator emits now; an export-cache hit could replay older bytes.
    with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
        generate(spec, out, embed_lvgl_font=False, generator_api_version=api_ver)


def update_goldens() -> None:
    for name in CASES:
        case_dir = GOLDEN_ROOT / name
        report_path = case_dir / "baseline_report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        spec = json.loads((case_dir / "_dsl.json").read_text(encoding="utf-8"))
        validate_spec(spec)
        api_ver = int(report["generator_api_version"])
        for existing in list(case_dir.iterdir()):
            if existing.name in {"_dsl.json", "baseline_report.json"}:
                continue
            if existing.is_dir():
                shutil.rmtree(existing)
            else:
                existing.unlink()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _generate_uncached(spec, out, api_ver)
            files_meta: dict[str, dict[str, object]] = {}
            for path in sorted(p for p in out.rglob("*") if p.is_file()):
                rel = path.relative_to(out).as_posix()
                data = path.read_bytes()
                dst = case_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                files_meta[rel] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        report["files"] = files_meta
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"Updated golden {name}: {len(files_meta)} files")


class GoldenV2V4Tests(unittest.TestCase):
    def test_golden_v2_and_v4_match_regenerated_output(self) -> None:
        for name in CASES:
            with self.subTest(case=name):
                case_dir = GOLDEN_ROOT / name
                report = json.loads((case_dir / "baseline_report.json").read_text(encoding="utf-8"))
                spec = json.loads((case_dir / "_dsl.json").read_text(encoding="utf-8"))
                validate_spec(spec)
                api_ver = int(report["generator_api_version"])
                with tempfile.TemporaryDirectory() as tmp:
                    out = Path(tmp)
                    _generate_uncached(spec, out, api_ver)
                    actual = {
                        p.relative_to(out).as_posix(): p
                        for p in out.rglob("*")
                        if p.is_file()
                    }
                    expected = report["files"]
                    self.assertEqual(set(expected), set(actual), msg=name)
                    for rel, meta in expected.items():
                        data = actual[rel].read_bytes()
                        self.assertEqual(meta["sha256"], hashlib.sha256(data).hexdigest(), msg=f"{name}:{rel}")
                        self.assertEqual((case_dir / rel).read_bytes(), data, msg=f"{name}:{rel} bytes")

    def test_golden_v2_and_v4_have_no_absolute_paths(self) -> None:
        banned = ("C:\\Users", "C:/Users", "/Users/", "D:\\xuyl", "D:/xuyl")
        for name in CASES:
            case_dir = GOLDEN_ROOT / name
            for path in case_dir.rglob("*"):
                if not path.is_file() or path.name in {"_dsl.json", "baseline_report.json"}:
                    continue
                if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "CMakeLists.txt":
                    continue
                text = path.read_text(encoding="utf-8")
                for token in banned:
                    self.assertNotIn(token, text, msg=f"{name}/{path.name}")

    def test_v2_mcu_memory_optimizations_in_golden(self) -> None:
        for name in ("v2_lvgl8", "v2_lvgl9"):
            case_dir = GOLDEN_ROOT / name
            page_c = (case_dir / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            page_h = (case_dir / "pages" / "ui_page_main.h").read_text(encoding="utf-8")
            router_c = (case_dir / "router" / "ui_router.c").read_text(encoding="utf-8")
            controls_h = (case_dir / "ui_controls.h").read_text(encoding="utf-8")

            # 1. Configurable control text capacity emitted into ui_controls.h
            self.assertIn("#define UI_CONTROL_TEXT_CAPACITY 96", controls_h)

            # 2. Router uses unified lv_malloc / lv_free (no libc malloc/free mixing)
            self.assertIn("lv_malloc(sizeof(*router))", router_c)
            self.assertIn("lv_free(router)", router_c)
            self.assertNotIn(" malloc(sizeof(*router))", router_c)
            self.assertNotIn(" free(router)", router_c)

            # 3. Leaf container (card_bg) and zero-inset container (parent_box) avoid dual __visual lv_obj
            self.assertNotIn("card_bg__visual", page_h)
            self.assertNotIn("parent_box__visual", page_h)

            # 4. State styles (pressed, disabled) pooled into ROM const lv_style_t instead of local heap styles
            self.assertIn("LV_PART_MAIN | LV_STATE_PRESSED", page_c)
            self.assertIn("LV_PART_MAIN | LV_STATE_DISABLED", page_c)
            self.assertNotIn("lv_obj_set_style_bg_color(page->power_btn, lv_color_hex(0x1D4ED8)", page_c)
            self.assertNotIn("lv_obj_set_style_bg_color(page->power_btn, lv_color_hex(0x475569)", page_c)


if __name__ == "__main__":
    if "--update-golden" in sys.argv[1:]:
        update_goldens()
    else:
        unittest.main()
