"""One-page design preview reuse never crosses a publication or resource boundary."""
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from application.document_lifecycle import RecoveryStore
from application.dsl_patch import apply_ops
from application.editor_service import EditorService
from tests.python.test_dual_preview import project


class PreviewReturnPageTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=root / "recovery")))
        binary = root / "font.bin"
        binary.write_bytes(b"font")
        self.enterContext(patch("infrastructure.lvgl_simulator.generate_preview_font_bins", return_value=[
            {"path": binary, "size": 14, "family": "cjk", "bpp": 4, "asset": binary.name, "digest": "abc"},
        ]))
        self.editor = EditorService()
        self.addCleanup(self.editor.destroy)
        spec = project("9.5.0")
        spec["pages"].append({"name": "other", "widgets": []})
        self.doc = SimpleNamespace(spec=spec, revision=1)
        self.messages = Queue()
        host = Mock()
        host.post_json.side_effect = self.messages.put
        self.enterContext(patch.object(self.editor, "_canvas_host", host))
        self.enterContext(patch.object(self.editor, "_document", self.doc))
        self.enterContext(patch.object(self.editor._canvas_bridge, "supports_preview_edits", True))
        self.build = self.enterContext(patch.object(self.editor, "_build_preview_program",
                                                   wraps=self.editor._build_preview_program))

    def show(self, page, ops=None):
        if self.editor.current_page != page:
            self.editor.current_page = page
            self.editor._run_epoch += 1
            self.editor._bump_runtime_state_revision()
        if ops:
            self.doc.spec = apply_ops(self.doc.spec, ops)
            self.doc.revision += 1
        self.editor._schedule_preview_compile(self.doc.spec, self.doc.revision, operations=ops)
        result = self.messages.get(timeout=5)
        worker = self.editor._preview_compile_thread
        if worker:
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
        self.assertFalse(result["error"])
        return result

    def test_hot_page_returns_as_fresh_full_program_then_accepts_indexed_edits(self):
        self.show("main")
        edit = [{"op": "replace", "path": "/pages/0/widgets/0/width", "value": 87}]
        hot = self.show("main", edit)
        self.assertIn("op_edits", hot)
        old = self.editor._last_preview_program
        other = self.show("other")
        back = self.show("main")
        self.assertEqual(self.build.call_count, 2)
        self.assertIsNone(back["preview_delta"])
        self.assertEqual(back["preview_fonts"], hot["preview_fonts"])
        self.assertGreater(back["preview_generation"], other["preview_generation"])
        for before, after in zip(old["ops"], back["program"]["ops"], strict=True):
            if before["op"] in ("reset", "begin_page"):
                self.assertEqual(before["generation"], hot["preview_generation"])
                self.assertEqual(after["generation"], back["preview_generation"])
            else:
                self.assertIs(before, after)
        following = self.show("main", [{**edit[0], "value": 99}])
        self.assertEqual(following["preview_delta"]["base_generation"], back["preview_generation"])
        self.assertIsNone(self.editor._return_page)

    def test_different_snapshot_or_revision_or_font_invalidates_page(self):
        self.show("main")
        self.show("other")
        self.doc.spec = dict(self.doc.spec)
        self.show("main")
        self.assertEqual(self.build.call_count, 3)
        self.show("other")
        self.doc.revision += 1
        self.show("main")
        self.assertEqual(self.build.call_count, 5)
        self.show("other")
        with patch("application.preview_compiler._bundled_font_digest", return_value="new-digest"):
            self.show("main")
        self.assertEqual(self.build.call_count, 7)

    def test_capacity_and_skipped_generation_force_rebuild(self):
        self.show("main")
        with patch("application.preview_compiler._MAX_RETURN_PAGE_OPS", 1):
            self.show("other")
        self.assertIsNone(self.editor._return_page)
        self.show("main")
        self.assertEqual(self.build.call_count, 3)
        self.show("other")
        previous_builds = self.build.call_count
        self.editor._published_preview_base = None
        self.show("main")
        self.assertEqual(self.build.call_count, previous_builds + 1)
