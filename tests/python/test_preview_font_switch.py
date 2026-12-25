"""A pending subset conversion must not hold up a page whose glyphs are ready."""

import hashlib
from pathlib import Path
from queue import Queue
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from application.document_lifecycle import RecoveryStore
from application.editor_service import EditorService
from domain.project import project_font_sizes, project_font_symbol
from infrastructure import font_tools
from infrastructure.font_subset import _font_range_args, project_text
from infrastructure.paths import FONT_DIR
from infrastructure.tool_runner import OperationCancelled, _kill_process_tree, _run_cancellable


def _project(text="原", *, release="9.5.0", other="稳定", size=14):
    return {
        "project": "font_switch", "framework": "lvgl", "lvgl_version": release[0], "lvgl_release": release,
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": page, "widgets": [
            {"id": page + "_label", "type": "label", "x": 10, "y": 12, "width": 160, "height": 44,
             "text": label, "style": {"font_size": size}}
        ]} for page, label in (("main", text), ("other", other))],
    }


class PreviewFontSwitchTests(unittest.TestCase):
    def test_windows_cancellation_ignores_localized_taskkill_output(self):
        with (patch("infrastructure.tool_runner.sys.platform", "win32"),
              patch("infrastructure.tool_runner.consoleless_process_options", return_value={}),
              patch("infrastructure.tool_runner.subprocess.run") as run):
            _kill_process_tree(567)
        self.assertEqual(run.call_args.args[0], ["taskkill", "/PID", "567", "/T", "/F"])
        self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=root / "recovery")))
        self.enterContext(patch("application.preview_compiler.PREVIEW_CACHE_DIR", root / "subsets"))
        self.convert = self.enterContext(patch("infrastructure.lvgl_simulator.generate_preview_font_bins",
                                              side_effect=self._convert))
        self.editor = EditorService()
        self.addCleanup(self.editor.destroy)
        self.messages = Queue()
        self.host = Mock()
        self.host.post_json.side_effect = self.messages.put
        self.enterContext(patch.object(self.editor, "_canvas_host", self.host))
        self.doc = SimpleNamespace(spec=_project(), revision=0)
        self.enterContext(patch.object(self.editor, "_document", self.doc))
        self.started = threading.Event()
        self.released = threading.Event()
        self.failed = False
        self.addCleanup(self._finish)

    def _finish(self):
        self.released.set()
        worker = self.editor._preview_compile_thread
        if worker:
            worker.join(5)
        if hasattr(self.editor, "_preview_font_changed"):
            self._wait_for_idle()

    def _wait_for_idle(self):
        changed = self.editor._preview_font_changed
        with changed:
            self.assertTrue(changed.wait_for(lambda: self.editor._preview_font_running is None, timeout=3))

    def _convert(self, spec, root, *, resources, cancel_event, preview_converter):
        self.assertIs(preview_converter, self.editor._preview_font_converter)
        text = project_text(spec)
        if "新" in text:
            self.cancel = cancel_event
            self.started.set()
            if not self.released.wait(5):
                raise TimeoutError("test never released converter")
            if self.failed:
                raise ValueError("conversion failed")
        out = root / "dependencies" / "fonts"
        out.mkdir(parents=True, exist_ok=True)
        assets = []
        for size in project_font_sizes(spec):
            path = out / (project_font_symbol(size) + ".bin")
            data = text.encode("utf8")
            path.write_bytes(data)
            assets.append({"size": size, "asset": path.name, "path": path, "family": "cjk", "bpp": 4,
                           "digest": hashlib.sha256(data).hexdigest()})
        return assets

    def _show(self, page, spec=None):
        if spec is not None:
            self.doc.spec = spec
            self.doc.revision += 1
        self.editor.current_page = page
        self.editor._schedule_preview_compile(self.doc.spec, self.doc.revision)

    def _frame(self, page):
        message = self.messages.get(timeout=3)
        self.assertEqual((message["page"], message["document_revision"]), (page, self.doc.revision))
        self.assertEqual(message["lvgl_release"], self.doc.spec["lvgl_release"])
        self.assertFalse(message["error"])
        return [op["digest"] for op in message["program"]["ops"] if op["op"] == "load_font"]

    def _start_edit(self, release="9.5.0"):
        self._show("main", _project(release=release))
        original = self._frame("main")
        self.assertEqual(len(original), 1)
        self._show("main", _project("原新", release=release))
        self.assertTrue(self.started.wait(3))
        return original

    def test_other_page_and_undo_publish_while_converter_is_still_blocked(self):
        original = self._start_edit()
        self._show("other")
        self.assertEqual(self._frame("other"), original)
        self.assertNotIn("新", self.editor._preview_font_text)
        self._show("main", _project())  # undo
        self.assertEqual(self._frame("main"), original)
        self._show("main", _project("原新"))  # redo
        self._show("main", _project("新原"))
        self.assertFalse(self.cancel.is_set())
        self.released.set()
        self.assertNotEqual(self._frame("main"), original)
        self.assertIn("新", self.editor._preview_font_text)
        self.assertEqual(self.convert.call_count, 2)
        self.assertTrue(self.messages.empty())

    def test_completed_background_job_is_used_only_when_its_page_returns(self):
        original = self._start_edit("8.4.0")
        self._show("other")
        self.assertEqual(self._frame("other"), original)
        mounted = self.host.set_preview_font_root.call_args
        self.released.set()
        self._wait_for_idle()
        self.assertEqual(mounted, self.host.set_preview_font_root.call_args)
        self.assertTrue(self.messages.empty())
        self._show("main")
        self.assertNotEqual(self._frame("main"), original)
        self.assertEqual(self.convert.call_count, 2)

    def test_switch_to_another_release_cancels_and_never_reuses_the_previous_subset(self):
        self._start_edit()
        self._show("other", _project(release="8.4.0"))
        self.assertTrue(self.cancel.wait(3))
        self.released.set()
        self._frame("other")
        paths = [call.args[1] for call in self.convert.call_args_list]
        self.assertEqual(len(set(paths)), 3)

    def test_missing_glyphs_and_new_sizes_never_use_an_incomplete_set(self):
        self.released.set()
        self._show("main", _project())
        old = self._frame("main")
        self._show("other", _project("原新", other="新"))
        self.assertNotEqual(self._frame("other"), old)
        self._show("main", _project("原新", other="新", size=20))
        self.assertEqual(len(self._frame("main")), 2)

    def test_other_page_can_draw_when_new_size_is_only_used_on_edited_page(self):
        self._show("main", _project())
        old = self._frame("main")
        edited = _project("原新")
        edited["pages"][0]["widgets"][0]["style"]["font_size"] = 22
        self._show("main", edited)
        self.assertTrue(self.started.wait(3))
        self._show("other")
        self.assertEqual(self._frame("other"), old)
        self._show("main")
        self.released.set()
        self.assertEqual(len(self._frame("main")), 2)
        self.assertEqual(self.convert.call_count, 2)

    def test_removed_bin_cannot_claim_coverage(self):
        self._show("main", _project())
        old = self._frame("main")
        (self.host.set_preview_font_root.call_args.args[0] / "ui_project_font_14.bin").unlink()
        self.released.set()
        self._show("other", _project("原新"))
        self.assertNotEqual(self._frame("other"), old)

    def test_error_is_retryable_and_never_mounted_as_complete(self):
        old = self._start_edit()
        self.failed = True
        self.released.set()
        self.assertIn("conversion failed", self.messages.get(timeout=3)["error"])
        self.failed = False
        self._show("main")
        self.assertNotEqual(self._frame("main"), old)
        self.assertEqual(self.convert.call_count, 3)

    def test_shutdown_interrupts_wait_and_suppresses_late_completion(self):
        self._start_edit()
        self.editor.shutdown_lifecycle()
        self.assertTrue(self.cancel.is_set())
        self.assertTrue(self.editor._preview_font_converter._closed.is_set())
        self.released.set()
        self._wait_for_idle()
        self.assertTrue(self.messages.empty())


class BundledPreviewFontTests(unittest.TestCase):
    def test_lazy_cff_preview_matches_unmodified_cli_bytes(self):
        profile = font_tools.find_font_converter()
        if not profile:
            self.skipTest("lv_font_conv unavailable")
        with tempfile.TemporaryDirectory() as folder:
            spec = _project("自动化文本 0 AV")
            assets = font_tools.generate_preview_font_bins(spec, Path(folder), profile)
            self.assertEqual(len(assets), 1)
            font = FONT_DIR / "SourceHanSansSC-Regular.otf"
            reference = Path(folder) / "reference.bin"
            args = font_tools._conversion_args(font, 14, "4", "bin", reference,
                                               _font_range_args(project_text(spec), font),
                                               named=False, compress=False)
            result = _run_cancellable([profile["font_node"], profile["font_converter"], *args])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(reference.read_bytes(), assets[0]["path"].read_bytes())


class PreviewFontConverterTests(unittest.TestCase):
    def setUp(self):
        self.profile = font_tools.find_font_converter()
        if not self.profile:
            self.skipTest("lv_font_conv unavailable")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.converter = font_tools.PreviewFontConverter()
        self.addCleanup(self.converter.close)
        self.cancel = threading.Event()

    def _convert(self, value):
        assets = font_tools.generate_preview_font_bins(
            _project("自动化文本 " + value), self.root / value, preview_converter=self.converter,
            cancel_event=self.cancel)
        self.assertEqual(len(assets), 1)
        return assets[0]["path"].read_bytes()

    def test_successive_subsets_reuse_parser_until_batch_limit_and_match_one_shot(self):
        self.converter.MAX_BATCHES = 2
        previous = self._convert("0")
        proc = self.converter._process
        self.assertIsNone(proc.poll())
        current = self._convert("1")
        self.assertNotEqual(previous, current)
        self.assertEqual(self.converter._batches, 2)
        self.assertIsNone(self.converter._process)
        self.assertIsNotNone(proc.poll())
        direct = font_tools.generate_preview_font_bins(_project("自动化文本 1"), self.root / "direct")
        self.assertEqual(direct[0]["path"].read_bytes(), current)

    def test_idle_exit_and_scope_change_release_the_old_process(self):
        self.converter.IDLE_MS = 150
        self.converter.set_scope(("project1", "9.5.0"))
        self._convert("2")
        proc = self.converter._process
        self.assertEqual(proc.wait(timeout=4), 0)
        self.converter.IDLE_MS = 8000
        self._convert("3")
        restarted = self.converter._process
        self.assertIsNot(restarted, proc)
        self.converter.set_scope(("project1", "9.5.0"))
        self.assertIsNone(restarted.poll())
        self.converter.set_scope(("project2", "8.4.0"))
        self.assertIsNotNone(restarted.poll())
        self.assertIsNone(self.converter._process)

    def test_hung_pipe_falls_back_to_single_batch(self):
        self.converter.TIMEOUT = 0.1
        script = "if (process.argv[3] === '--preview') { process.stdin.resume(); } else {\n" + (
            font_tools._BATCH_DRIVER_JS + "\n}")
        with (patch.object(font_tools, "_BATCH_DRIVER_JS", script),
              patch.object(font_tools, "_run_cancellable", wraps=_run_cancellable) as retry):
            self.assertTrue(self._convert("4"))
            retry.assert_called_once()
        self.assertIsNone(self.converter._process)

    def test_cancel_during_request_stops_node_without_retry(self):
        exchange = self.converter._exchange

        def cancel_after_start(proc, jobs, event):
            self.cancel.set()
            return exchange(proc, jobs, event)

        with (patch.object(self.converter, "_exchange", side_effect=cancel_after_start),
              patch.object(font_tools, "_BATCH_DRIVER_JS", "process.stdin.resume()"),
              patch.object(font_tools, "_run_cancellable") as retry):
            with self.assertRaises(OperationCancelled):
                self._convert("5")
            retry.assert_not_called()
        self.assertIsNone(self.converter._process)
        self.assertFalse(list(self.root.rglob("*.chars.txt")))

    def test_converter_errors_keep_the_size_and_reason_without_transport_retry(self):
        with (patch.object(font_tools, "_font_range_args", return_value=["--range", "0xA-0xA"]),
              patch.object(font_tools, "_run_cancellable") as retry):
            with self.assertRaisesRegex(RuntimeError, "14px.*doesn't have any characters"):
                self._convert("6")
            retry.assert_not_called()
        self.assertIsNone(self.converter._process)

    def test_explicit_toolchain_or_project_fonts_never_use_the_editor_process(self):
        with patch.object(font_tools, "generate_project_font") as generate:
            for profile, additions in ((self.profile, {}), (None, {"project_font": {"source": "main.otf"}}),
                                       (None, {"project_fonts": [{"id": "title", "source": "title.otf"}]})):
                font_tools.generate_preview_font_bins({**_project(), **additions}, self.root, profile,
                                                      preview_converter=self.converter)
                self.assertIsNone(generate.call_args.kwargs["preview_converter"])


if __name__ == "__main__":
    unittest.main()
