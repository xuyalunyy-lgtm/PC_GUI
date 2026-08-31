import unittest

from ui_productivity_gui import PreviewSession


class PreviewSessionTests(unittest.TestCase):
    def test_waiting_accepts_only_current_revision(self):
        session = PreviewSession()
        old_revision = session.begin_waiting(reference="tk-frame")
        current_revision = session.begin_sync("new edit")

        self.assertFalse(session.accept(old_revision, "old-frame", "old-key"))
        self.assertTrue(session.accept(current_revision, "new-frame", "new-key"))
        self.assertEqual(session.state, "live")
        self.assertEqual(session.snapshot, "new-frame")
        self.assertIsNone(session.reference)

    def test_sync_keeps_last_frame_until_replacement(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        self.assertTrue(session.accept(revision, "frame-1", "key-1"))

        sync_revision = session.begin_sync("move")
        self.assertEqual(session.state, "syncing")
        self.assertTrue(session.use_live_frame("key-2"))
        self.assertTrue(session.accept(sync_revision, "frame-2", "key-2"))
        self.assertTrue(session.use_live_frame("key-2"))
        self.assertFalse(session.use_live_frame("key-1"))

    def test_reset_invalidates_delayed_capture(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        session.reset("simulator exited")

        self.assertFalse(session.accepts(revision))
        self.assertFalse(session.accept(revision, "late-frame", "late-key"))
        self.assertEqual(session.state, "tk")
        self.assertIsNone(session.snapshot)

    def test_force_tk_never_exposes_live_frame(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        session.accept(revision, "frame", "key")

        self.assertFalse(session.use_live_frame("key", force_tk=True))


if __name__ == "__main__":
    unittest.main()
