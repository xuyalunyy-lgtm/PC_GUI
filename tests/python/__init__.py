"""Python regression and integration tests."""
import atexit
import os
import shutil
import tempfile

# Every EditorService opens a recovery session. Without this, tests would add
# thousands of drafts to the developer's real recovery folder, which the
# editor then scans on every start. Set before infrastructure.paths is imported.
if not os.environ.get("AGENT_GUI_RECOVERY_DIR"):
    _RECOVERY = tempfile.mkdtemp(prefix="agent_gui_test_recovery_")
    os.environ["AGENT_GUI_RECOVERY_DIR"] = _RECOVERY
    atexit.register(shutil.rmtree, _RECOVERY, ignore_errors=True)
