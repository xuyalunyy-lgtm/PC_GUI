"""An interrupted preview compilation must never become a browser base."""
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from application.document_lifecycle import RecoveryStore
from application.dsl_patch import apply_ops
from application.editor_service import EditorService
from application.preview_compiler import _MAX_SKIPPED_SLOTS, _PreviewSlots
from tests.python.test_dual_preview import project


class SkippedPreviewEditTests(TestCase):
    def _exercise(self, release, *, supports_edits=True, full_edit=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("application.editor_service.SETTINGS_PATH", root / "settings.json"))
        self.enterContext(patch("application.editor_service.RecoveryStore",
                                side_effect=lambda: RecoveryStore(root=root / "recovery")))
        self.enterContext(patch("infrastructure.lvgl_simulator.generate_preview_font_bins", return_value=[]))
        editor = EditorService()
        self.addCleanup(editor.destroy)
        editor.current_page = "main"
        doc = SimpleNamespace(spec=project(release), revision=1)
        host = Mock()
        messages = Queue()
        host.post_json.side_effect = messages.put
        reuse = editor._reuse_pixel_preview

        def update(index, field, value):
            ops = [{"op": "replace", "path": f"/pages/0/widgets/{index}/{field}", "value": value}]
            doc.spec = apply_ops(doc.spec, ops)
            doc.revision += 1
            editor._schedule_preview_compile(doc.spec, doc.revision, operations=ops)

        def interrupted(context, revision, *args, **kwargs):
            result = reuse(context, revision, *args, **kwargs)
            # Queue another edit while each intermediate frame is still compiling.
            if revision == 2:
                if full_edit:
                    update(0, "style/bg_color", "#555555")
                else:
                    update(0, "text", "参数保存")
            elif revision == 3:
                update(1, "x", 37)
            elif revision == 4:
                update(0, "width", 75)
            return result

        with (patch.object(editor, "_document", doc), patch.object(editor, "_canvas_host", host),
              patch.object(editor._canvas_bridge, "supports_preview_edits", supports_edits),
              patch.object(editor, "_reuse_pixel_preview", side_effect=interrupted)):
            editor._schedule_preview_compile(doc.spec, 1)
            first = messages.get(timeout=5)
            update(0, "width", 90)
            final = messages.get(timeout=5)
            self.assertEqual(final["document_revision"], 5)
            self.assertIsNone(editor._skipped_preview_slots)
            if full_edit or not supports_edits:
                self.assertNotIn("op_edits", final)
                self.assertEqual(final["program"], editor._last_preview_program)
                return
            self.assertNotIn("program", final)
            self.assertEqual(final["preview_base_revision"], 1)
            delta = final["preview_delta"]
            self.assertEqual(delta["base_generation"], first["preview_generation"])
            indices = [i for i, _ in final["op_edits"]]
            self.assertEqual(indices, sorted(set(indices)))
            self.assertEqual(len(indices), 5)  # two markers and three distinct slots
            patched = list(first["program"]["ops"])
            for index, op in final["op_edits"]:
                patched[index] = op
            self.assertEqual(patched, editor._last_preview_program["ops"])
            self.assertEqual(delta["ops"], [op for _, op in final["op_edits"] if "generation" not in op])
            self.assertEqual(delta["reasons"], ["set_geometry", "set_text"])
            self.assertNotEqual(editor._last_preview_delta["base_generation"], delta["base_generation"])
            update(0, "width", 80)
            following = messages.get(timeout=5)
            self.assertEqual(following["preview_base_revision"], 5)
            self.assertEqual(following["preview_delta"]["base_generation"], final["preview_generation"])
            self.assertEqual(len(following["op_edits"]), 3)

    def test_skipped_text_and_geometry_are_sent_once_from_the_published_base(self):
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                self._exercise(release)

    def test_full_compilation_breaks_the_chain(self):
        self._exercise("8.4.0", full_edit=True)

    def test_older_hosts_always_get_complete_programs(self):
        self._exercise("8.4.0", supports_edits=False)

    def test_different_context_revision_generation_or_excessive_slots_break_the_chain(self):
        published, base, target = ("a", 1, 7), ("a", 2, 8), ("a", 3, 9)
        skipped = _PreviewSlots(published, base, (1, 2))
        edits = [(4, {})]
        self.assertIsNone(skipped.extend(("b", 2, 8), target, edits))
        self.assertIsNone(skipped.extend(("a", 1, 8), target, edits))
        self.assertIsNone(skipped.extend(("a", 2, 9), target, edits))
        self.assertIsNone(skipped.extend(base, ("b", 3, 9), edits))
        self.assertIsNone(skipped.extend(base, target, [(i, {}) for i in range(_MAX_SKIPPED_SLOTS + 1)]))
