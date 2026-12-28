"""Font conversion runs every size in one node process and caches each converted file on its own."""
from __future__ import annotations

import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import infrastructure.font_tools as font_tools
from domain.project import normalize_project
from infrastructure.font_subset import _font_range_args
from infrastructure.font_tools import _FontJob, _conversion_args, _run_font_jobs, find_font_converter, generate_project_font
from infrastructure.paths import FONT_DIR
from infrastructure.tool_runner import _run_cancellable

TEXT = "Ab09:% 中文字库测试"


def _label(wid: str, text: str, size: int | None = None) -> dict:
    widget = {"id": wid, "type": "label", "x": 0, "y": 0, "width": 120, "height": 24, "text": text}
    if size is not None:
        widget["style"] = {"font_size": size}
    return widget


def _spec(*widgets: dict) -> dict:
    return normalize_project({
        "project": "font_batch", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": list(widgets)}],
    })


class FontBatchConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = find_font_converter()
        if not self.profile.get("font_node") or not self.profile.get("font_converter"):
            self.skipTest("lv_font_conv not installed")
        self.node, self.converter = self.profile["font_node"], self.profile["font_converter"]
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _counting_runs(self) -> tuple[list[list[str]], mock._patch]:
        calls: list[list[str]] = []

        def run(command, **kwargs):
            calls.append([str(part) for part in command])
            return _run_cancellable(command, **kwargs)

        return calls, mock.patch.object(font_tools, "_run_cancellable", side_effect=run)

    def test_batch_output_is_byte_identical_to_one_cli_run_per_file(self) -> None:
        # A second font file (same glyphs, other bytes) makes the batch switch fonts mid-way.
        other = self.root / "fonts" / "other.otf"
        other.parent.mkdir()
        other.write_bytes((FONT_DIR / "SourceHanSansSC-Regular.otf").read_bytes() + b"\0" * 16)
        out = self.root / "out"
        out.mkdir()
        jobs = []
        for font, named in ((FONT_DIR / "SourceHanSansSC-Regular.otf", False), (other, True)):
            ranges = _font_range_args(TEXT, font)
            for size in (14, 20):
                for fmt, suffix in (("lvgl", "c"), ("bin", "bin")):
                    output = out / f"{font.stem}_{size}.{suffix}"
                    jobs.append(_FontJob(f"{size}px", font, output,
                                         _conversion_args(font, size, "4", fmt, output, ranges, named=named, compress=False),
                                         "failed: "))
        calls, counting = self._counting_runs()
        with counting:
            _run_font_jobs(jobs, self.node, self.converter)
        self.assertEqual(len(calls), 1, "every job runs in the same node process")
        batch = {job.output: job.output.read_bytes() for job in jobs}
        for job in jobs:
            job.output.unlink()
            result = _run_cancellable([self.node, self.converter, *job.args])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(job.output.read_bytes(), batch[job.output], job.output.name)
        self.assertIn(b"Opts: --font ", batch[jobs[0].output], "lvgl output records the CLI arguments")

    def test_a_failing_job_reports_its_own_size(self) -> None:
        font = FONT_DIR / "SourceHanSansSC-Regular.otf"
        jobs = []
        for size, ranges in ((14, _font_range_args("abc", font)), (18, ["--range", "0xE000-0xE001"])):
            output = self.root / f"f{size}.bin"
            jobs.append(_FontJob(f"{size}px", font, output,
                                 _conversion_args(font, size, "4", "bin", output, ranges, named=False, compress=False),
                                 f"转换失败（{size}px）: "))
        with self.assertRaisesRegex(RuntimeError, r"转换失败（18px）: .*doesn't have any characters"):
            _run_font_jobs(jobs, self.node, self.converter)
        self.assertTrue(jobs[0].output.is_file())

    def test_preview_worker_rereads_a_same_size_face_with_unchanged_timestamp(self) -> None:
        # The CLI gets underline thickness from OpenType, while glyphs come
        # from FreeType. Both need to see the same bytes after a replacement.
        font = self.root / "SourceHanSansSC-Regular.otf"
        data = bytearray((FONT_DIR / font.name).read_bytes())
        font.write_bytes(data)
        original = font.stat()
        output = self.root / "preview.bin"
        args = _conversion_args(font, 20, "4", "bin", output, _font_range_args(TEXT, font),
                                named=False, compress=False)
        job = _FontJob("20px", font, output, args, "failed: ")
        worker = font_tools.PreviewFontConverter()
        self.addCleanup(worker.close)

        def convert() -> bytes:
            self.assertTrue(worker.convert([job], self.node, self.converter, None))
            content = output.read_bytes()
            output.unlink()
            return content

        first = convert()
        process = worker._process
        self.assertEqual(convert(), first)
        count, = struct.unpack_from(">H", data, 4)
        entries = struct.iter_unpack(">4sIII", data[12:12 + count * 16])
        post = next(offset for tag, _, offset, _ in entries if tag == b"post")
        struct.pack_into(">h", data, post + 10, 350)  # post.underlineThickness
        font.write_bytes(data)
        os.utime(font, ns=(original.st_atime_ns, original.st_mtime_ns))
        changed = convert()
        self.assertIs(worker._process, process)
        self.assertNotEqual(changed, first)
        reference = _run_cancellable([self.node, self.converter, *args])
        self.assertEqual(reference.returncode, 0, reference.stderr)
        self.assertEqual(output.read_bytes(), changed)

    def test_all_sizes_and_formats_convert_in_one_node_process(self) -> None:
        spec = _spec(_label("body", "正文"), _label("title", "标题", 24), _label("note", "注释", 18))
        calls, counting = self._counting_runs()
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}), counting:
            generate_project_font(spec, self.root / "out", self.profile, formats=("lvgl", "bin"), per_size=True)
        fonts = self.root / "out" / "dependencies" / "fonts"
        self.assertEqual(sorted(path.name for path in fonts.glob("ui_project_font_*")),
                         ["ui_project_font_14.bin", "ui_project_font_14.c", "ui_project_font_18.bin",
                          "ui_project_font_18.c", "ui_project_font_24.bin", "ui_project_font_24.c"])
        self.assertEqual(len(calls), 1, calls)

    def _recording_jobs(self) -> tuple[list[list[str]], mock._patch]:
        jobs_run: list[list[str]] = []
        real = font_tools._run_font_jobs

        def recording(jobs, *args, **kwargs):
            jobs_run.append(sorted(job.output.name for job in jobs))
            return real(jobs, *args, **kwargs)

        return jobs_run, mock.patch.object(font_tools, "_run_font_jobs", side_effect=recording)

    def test_a_text_edit_converts_only_the_sizes_whose_characters_changed(self) -> None:
        cache = self.root / "cache"
        before = _spec(_label("body", "正文"), _label("title", "标题", 24), _label("note", "注释", 18))
        after = _spec(_label("body", "正文"), _label("title", "标题", 24), _label("note", "说明", 18))
        jobs_run, recording = self._recording_jobs()
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache)}), recording:
            generate_project_font(before, self.root / "s1", self.profile, per_size=True)
            generate_project_font(after, self.root / "s2", self.profile, per_size=True)
            generate_project_font(before, self.root / "s3", self.profile, per_size=True)
        self.assertEqual(jobs_run[0], ["ui_project_font_14.c", "ui_project_font_18.c", "ui_project_font_24.c"])
        # 14 px is every page root's font, so it holds the edited text too; 24 px is untouched.
        self.assertEqual(jobs_run[1], ["ui_project_font_14.c", "ui_project_font_18.c"])
        self.assertEqual(jobs_run[2], [], "every file of the earlier text is still cached")
        fresh = self.root / "fresh"
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            generate_project_font(after, fresh, self.profile, per_size=True)
        for name in ("ui_project_font_14.c", "ui_project_font_18.c", "ui_project_font_24.c",
                     "ui_project_font.chars.txt", "ui_project_font.h"):
            self.assertEqual((self.root / "s2" / "dependencies" / "fonts" / name).read_bytes(),
                             (fresh / "dependencies" / "fonts" / name).read_bytes(), name)

    def test_cache_keeps_the_most_recently_used_entries(self) -> None:
        cache = self.root / "cache"
        entry_of: dict[str, Path] = {}

        def entries() -> set[Path]:
            return {path for path in (cache / "fonts").iterdir() if path.is_dir()}

        def convert(text: str, folder: str) -> None:
            generate_project_font(_spec(_label("a", text)), self.root / folder, self.profile)

        jobs_run, recording = self._recording_jobs()
        with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": str(cache)}), \
                mock.patch.object(font_tools, "_FONT_CACHE_ENTRIES", 3), recording:
            for text in ("一", "二", "三"):
                before = entries() if (cache / "fonts").is_dir() else set()
                convert(text, f"first_{text}")
                (entry_of[text],) = entries() - before
            # Oldest first, with whole seconds between them whatever the file system's clock resolution.
            now = time.time()
            for age, text in ((300, "一"), (200, "二"), (100, "三")):
                os.utime(entry_of[text], (now - age, now - age))
            convert("一", "again_一")
            self.assertEqual(jobs_run[-1], [], "the oldest entry is restored, which marks it as just used")
            self.assertEqual(entries(), set(entry_of.values()))
            convert("四", "first_四")
            (entry_of["四"],) = entries() - set(entry_of.values())
            self.assertEqual(entries(), {entry_of[text] for text in ("一", "三", "四")},
                             "the fourth entry evicts the least recently used one")
            for entry in entries():
                self.assertTrue((entry / "job.json").is_file())
                self.assertTrue((entry / "ui_project_font_14.c").is_file())
            convert("二", "again_二")
            self.assertEqual(jobs_run[-1], ["ui_project_font_14.c"], "the evicted entry is converted again")
            self.assertEqual(len(entries()), 3)


if __name__ == "__main__":
    unittest.main()
