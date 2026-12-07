#!/usr/bin/env python3
"""Exercise the preview event memory contract and canvas pointer gestures."""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from tests.python.test_editor_transport import _find_node


TEST_SUITE = "integration"
ROOT = Path(__file__).resolve().parents[2]


class PreviewRuntimeEventTests(unittest.TestCase):
    def test_event_memory_and_canvas_pointer_behavior(self) -> None:
        node = _find_node()
        self.assertIsNotNone(node, "Node.js is required; run bootstrap_runtime.ps1 before integration tests")
        completed = subprocess.run(
            [str(node), "--test", str(ROOT / "tests/js/preview_runtime_events.test.cjs")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
