"""Native validation helpers keep their output without console windows."""
from __future__ import annotations

import json
import sys
import unittest
from unittest.mock import patch

from infrastructure.processes import consoleless_process_options
from infrastructure.lvgl_simulator import _run_cancellable


class BackgroundProcessTests(unittest.TestCase):
    def test_non_windows_launch_does_not_pass_windows_flags(self):
        with patch("infrastructure.processes.sys.platform", "linux"):
            self.assertEqual(consoleless_process_options(), {})

    @unittest.skipUnless(sys.platform == "win32", "Windows console behavior")
    def test_real_tool_has_no_console_and_stdout_stderr_are_preserved(self):
        code = (
            "import ctypes,json,sys; "
            "print(json.dumps({'console': int(ctypes.windll.kernel32.GetConsoleWindow())})); "
            "print('compiler diagnostic',file=sys.stderr)"
        )
        result = _run_cancellable([sys.executable, "-c", code])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"console": 0})
        self.assertIn("compiler diagnostic", result.stderr)


if __name__ == "__main__":
    unittest.main()
