#!/usr/bin/env python3
"""Run DOM-free editor transaction/transport behavior tests with Node's test runner."""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path


TEST_SUITE = "integration"
ROOT = Path(__file__).resolve().parents[2]


def _find_node() -> Path | None:
    installed = shutil.which("node")
    candidates = ([Path(installed)] if installed else []) + [
        ROOT / "runtime" / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node.exe",
        ROOT / "runtime" / "font_tools" / "node-v24.11.1-win-x64" / "node.exe",
    ]
    return next((path for path in candidates if path.is_file()), None)


class EditorTransportTests(unittest.TestCase):
    def test_edit_session_and_command_client_behavior(self) -> None:
        node = _find_node()
        self.assertIsNotNone(node, "Node.js is required; run bootstrap_runtime.ps1 before integration tests")
        js_tests = sorted(
            str(p) for p in (ROOT / "tests" / "js").glob("*.test.cjs")
            if p.name != "preview_runtime_events.test.cjs"
        )
        completed = subprocess.run(
            [str(node), "--test", *js_tests],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
