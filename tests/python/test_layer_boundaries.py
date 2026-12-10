"""Architecture layering guardrails and Phase 1 observability/lock-offload tests."""
from __future__ import annotations

import ast
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import application.editor_core as editor_core
import application.editor_service as editor_service
import codegen.api as codegen_api
import desktop.package_diagnostics as package_diagnostics
import domain.asset_names as asset_names
import ui_productivity


ROOT = Path(__file__).resolve().parents[2]

LAYER_FORBIDDEN_IMPORTS: dict[str, set[str]] = {
    "domain": {"codegen", "infrastructure", "application", "desktop", "ui_productivity", "ui_editor", "ui_productivity_gui"},
    "codegen": {"application", "desktop", "ui_productivity", "ui_editor", "ui_productivity_gui"},
    "infrastructure": {"application", "desktop", "ui_productivity", "ui_editor", "ui_productivity_gui"},
    "application": {"desktop", "ui_productivity", "ui_editor", "ui_productivity_gui"},
    "desktop": {"ui_productivity", "ui_editor", "ui_productivity_gui"},
}

# desktop/launcher.py is the frozen executable entrypoint that dispatches --cli to ui_productivity.
LAYER_ALLOWLIST: dict[str, set[str]] = {
    "desktop/launcher.py": {"ui_productivity", "ui_editor"},
}


def _imported_top_modules(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((node.lineno, alias.name.split(".", 1)[0]))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                found.append((node.lineno, node.module.split(".", 1)[0]))
    return found


class _ListLogHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class _DummyHost:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self._event = threading.Event()

    def set_project_assets(self, _assets) -> None:
        return

    def post_json(self, message: dict) -> None:
        self.messages.append(message)
        if message.get("type") == "command_result":
            self._event.set()


class LayerBoundariesTests(unittest.TestCase):
    def test_layer_import_boundaries(self) -> None:
        violations: list[str] = []
        for layer, forbidden in LAYER_FORBIDDEN_IMPORTS.items():
            layer_dir = ROOT / layer
            self.assertTrue(layer_dir.is_dir(), f"Missing layer directory: {layer}")
            for py_file in sorted(layer_dir.rglob("*.py")):
                rel = py_file.relative_to(ROOT).as_posix()
                allowed = LAYER_ALLOWLIST.get(rel, set())
                for lineno, top_mod in _imported_top_modules(py_file):
                    if top_mod in forbidden and top_mod not in allowed:
                        violations.append(f"{rel}:{lineno} imports forbidden module {top_mod!r}")
        self.assertEqual(violations, [], "Layer boundary violations found:\n" + "\n".join(violations))

    def test_editor_service_coordinator_stays_modular(self) -> None:
        es_lines = len((ROOT / "application" / "editor_service.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(es_lines, 1100, f"editor_service.py regrew to {es_lines} lines")
        for mod_name in (
            "application.workspace_settings",
            "application.scenario_ops",
            "application.ui_projection",
            "application.document_editing",
            "application.canvas_geometry_ops",
            "application.editor_state",
        ):
            __import__(mod_name)

    def test_codegen_api_and_compat_exports(self) -> None:
        self.assertIs(ui_productivity.generate, codegen_api.generate)
        self.assertIs(ui_productivity.lvgl_code, codegen_api.lvgl_code)
        self.assertIs(ui_productivity.compile_verify, codegen_api.compile_verify)
        self.assertIs(ui_productivity.validate_spec, codegen_api.validate_spec)
        self.assertTrue(callable(asset_names.normalize_asset_name))
        self.assertTrue(callable(package_diagnostics.run_self_test))


class Phase1ObservabilityAndLockOffloadTests(unittest.TestCase):
    def test_request_code_runs_outside_command_lock_headless(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            entered = threading.Event()
            release = threading.Event()
            calls = {"count": 0}

            def slow_generate(_spec, out_dir, **_kwargs):
                calls["count"] += 1
                entered.set()
                self.assertTrue(release.wait(timeout=5.0), "generate was not released")
                out = Path(out_dir) / "ui_generated.c"
                out.write_text("/* demo */\n", encoding="utf-8")
                return [out]

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path),                  mock.patch.object(editor_service, "generate", side_effect=slow_generate):
                svc = editor_service.EditorService()
                try:
                    holder: dict[str, object] = {}

                    def run_req() -> None:
                        holder["resp"] = svc.handle_command(
                            {"name": "request_code", "payload": {"request_id": "sync-1"}}
                        )

                    worker = threading.Thread(target=run_req, daemon=True)
                    worker.start()
                    self.assertTrue(entered.wait(timeout=5.0), "request_code did not enter generate")

                    # _command_lock MUST NOT be held while generate() runs.
                    acquired = svc._command_lock.acquire(blocking=False)
                    self.assertTrue(acquired, "_command_lock was held during request_code generation")
                    if acquired:
                        svc._command_lock.release()

                    # Another command can complete concurrently while request_code is still generating.
                    concurrent = svc.handle_command({"name": "validate"})
                    self.assertTrue(concurrent["ok"])

                    release.set()
                    worker.join(timeout=5.0)
                    self.assertFalse(worker.is_alive())
                    resp = holder["resp"]
                    self.assertTrue(resp["ok"])
                    self.assertEqual(resp["result"]["request_id"], "sync-1")
                    self.assertIn("ui_generated.c", resp["result"]["files"])
                    self.assertEqual(calls["count"], 1)

                    # Second call at same revision hits cache without calling generate again.
                    cached = svc.handle_command({"name": "request_code", "payload": {"request_id": "sync-2"}})
                    self.assertTrue(cached["ok"])
                    self.assertEqual(cached["result"]["request_id"], "sync-2")
                    self.assertIn("ui_generated.c", cached["result"]["files"])
                    self.assertEqual(calls["count"], 1)
                finally:
                    svc._closing = True

    def test_request_code_async_host_path_defers_and_runs_off_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            entered = threading.Event()
            release = threading.Event()
            calls = {"count": 0}

            def slow_generate(_spec, out_dir, **_kwargs):
                calls["count"] += 1
                entered.set()
                self.assertTrue(release.wait(timeout=5.0), "generate was not released")
                out = Path(out_dir) / "ui_async.c"
                out.write_text("/* async */\n", encoding="utf-8")
                return [out]

            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path),                  mock.patch.object(editor_service, "generate", side_effect=slow_generate):
                svc = editor_service.EditorService()
                host = _DummyHost()
                svc.attach_host(host)
                try:
                    svc.handle_host_message({
                        "type": "command",
                        "name": "request_code",
                        "payload": {"request_id": "async-1"},
                    })
                    self.assertTrue(entered.wait(timeout=5.0), "async request_code did not start")

                    # No premature/empty command_result may be emitted while worker is running.
                    premature = [m for m in host.messages if m.get("type") == "command_result"]
                    self.assertEqual(premature, [])

                    # _command_lock must remain free while async generate runs.
                    acquired = svc._command_lock.acquire(blocking=False)
                    self.assertTrue(acquired, "_command_lock was held during async request_code")
                    if acquired:
                        svc._command_lock.release()

                    release.set()
                    self.assertTrue(host._event.wait(timeout=5.0), "async command_result did not arrive")
                    results = [m for m in host.messages if m.get("type") == "command_result"]
                    self.assertEqual(len(results), 1)
                    payload = results[0]["result"]
                    self.assertTrue(payload["ok"])
                    self.assertEqual(payload["request_id"], "async-1")
                    self.assertIn("ui_async.c", payload["files"])
                    self.assertEqual(calls["count"], 1)

                    # Cache hit on host path replies synchronously without re-invoking generate.
                    host._event.clear()
                    svc.handle_host_message({
                        "type": "command",
                        "name": "request_code",
                        "payload": {"request_id": "async-2"},
                    })
                    results = [m for m in host.messages if m.get("type") == "command_result"]
                    self.assertEqual(len(results), 2)
                    self.assertEqual(results[1]["result"]["request_id"], "async-2")
                    self.assertEqual(calls["count"], 1)
                finally:
                    svc._closing = True

    def test_timed_command_lock_records_metric_and_warns_above_50ms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with mock.patch.object(editor_service, "SETTINGS_PATH", settings_path):
                svc = editor_service.EditorService()
                handler = _ListLogHandler()
                svc.logger.addHandler(handler)
                try:
                    with svc._timed_command_lock("slow_lock_probe"):
                        time.sleep(0.065)
                    metrics = svc.runtime_metrics()["backend"]
                    self.assertIn("command_lock_ms", metrics)
                    self.assertGreaterEqual(metrics["command_lock_ms"]["p95_ms"], 50.0)
                    warnings = [r.getMessage() for r in handler.records if r.levelno == logging.WARNING]
                    self.assertTrue(
                        any("slow_lock_probe" in msg and "50ms" in msg for msg in warnings),
                        f"Expected >50ms lock warning, got: {warnings}",
                    )
                finally:
                    svc.logger.removeHandler(handler)
                    svc._closing = True

    def test_install_runtime_exception_hooks_logs_background_thread_error(self) -> None:
        prev_hook = threading.excepthook
        logger = logging.getLogger("test.bg_exception_hook")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        handler = _ListLogHandler()
        logger.addHandler(handler)
        try:
            editor_core.install_runtime_exception_hooks(logger)

            def crasher() -> None:
                raise RuntimeError("bg-boom-sentinel")

            t = threading.Thread(target=crasher, name="test-crasher-thread")
            t.start()
            t.join(timeout=5.0)
            self.assertFalse(t.is_alive())

            formatter = logging.Formatter("%(levelname)s %(message)s")
            formatted = [formatter.format(r) for r in handler.records if r.levelno == logging.ERROR]
            self.assertTrue(
                any("test-crasher-thread" in text and "bg-boom-sentinel" in text for text in formatted),
                f"Expected background thread error in logs, got: {formatted}",
            )
        finally:
            threading.excepthook = prev_hook
            logger.removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
