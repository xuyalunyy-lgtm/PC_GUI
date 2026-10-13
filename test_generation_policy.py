"""Regression coverage for shared version selection and dependency boundaries."""
from __future__ import annotations

import ast
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from domain.generation import capability_backend, resolve_generation_target
from domain.project import normalize_project, validate_spec
from ui_productivity import generate


ROOT = Path(__file__).resolve().parent


def project(**options):
    return {
        "project": "version_probe", "framework": "lvgl", "lvgl_version": "9",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": []}], **options,
    }


class GenerationPolicyTests(unittest.TestCase):
    def test_defaults_overrides_and_legacy_frameworks(self):
        cases = [
            (project(), None, 2), (project(lvgl_version="8"), None, 1),
            (project(framework="qt"), None, 1),
            (project(generator_api_version=3), None, 3),
            (project(generator_api_version="v4"), None, 4),
            (project(generator_api_version=3), 2, 2),
            (project(generator_api_version=2), "v3", 3),
        ]
        for spec, override, expected in cases:
            with self.subTest(spec=spec, override=override):
                before = copy.deepcopy(spec)
                self.assertEqual(resolve_generation_target(spec, override), expected)
                self.assertEqual(spec, before)

    def test_data_contract_sets_minimum_without_downgrading_explicit_v4(self):
        spec = project(data_contract={"version": 1, "points": [
            {"id": "temperature", "type": "number", "access": "read"},
        ]})
        self.assertEqual(resolve_generation_target(spec, 2), 3)
        self.assertEqual(resolve_generation_target(spec, 4), 4)
        self.assertEqual(resolve_generation_target(project(data_contract={"version": 2}), 2), 4)
        with self.assertRaises(ValueError):
            resolve_generation_target({**spec, "lvgl_version": "8"})

    def test_invalid_versions_are_rejected(self):
        for version in (0, 5, True, 3.5, "latest", ""):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    resolve_generation_target(project(generator_api_version=version))
                with self.assertRaises(ValueError):
                    validate_spec(project(generator_api_version=version))

    def test_single_page_normalization_retains_version(self):
        spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9",
                "generator_api_version": "v3", "screen": {"width": 320, "height": 240}, "widgets": []}
        self.assertEqual(normalize_project(spec)["generator_api_version"], "v3")
        with patch("codegen.v3.generate_v3.generate_v3", return_value=[]) as backend:
            generate(spec, Path("unused_mock_output"))
        backend.assert_called_once()

    def test_project_option_controls_actual_generated_manifest(self):
        for version in (3, 4):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                out = Path(folder)
                generate(project(generator_api_version=version), out)
                manifest = json.loads((out / "ui_manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["generator_api_version"], version)

    def test_cli_honors_project_option(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            spec = root / "project.json"
            spec.write_text(json.dumps(project(generator_api_version=3)), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "ui_productivity.py"), "generate", str(spec), "-o", str(root / "out")],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                env={**os.environ, "PYTHONUTF8": "1"}, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((root / "out" / "ui_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["generator_api_version"], 3)

    def test_v4_uses_v3_capabilities(self):
        from editor_capabilities import property_support
        self.assertEqual(capability_backend("v4"), "v3")
        cap = {"properties": [{"name": "text", "wasm": "supported", "v2": "unsupported", "v3": "supported"}]}
        with patch("editor_capabilities.widget_capability", return_value=cap):
            self.assertTrue(property_support("label", "text", generator="v4")["editable"])
            self.assertFalse(property_support("label", "text", generator="v2")["editable"])

    def test_diagnostics_and_editor_use_project_target(self):
        from editor_service import EditorService
        from project_diagnostics import diagnose_project
        spec = project(generator_api_version=4)
        spec["pages"][0]["widgets"] = [{"id": "title", "type": "label", "text": "Hi"}]
        self.assertEqual(EditorService._generator_api_version(None, spec), "v4")
        with patch("project_diagnostics._check_capability_fields", return_value=[]) as check:
            diagnose_project(spec)
        self.assertEqual(check.call_args.kwargs["generator"], "v4")

    def test_unrelated_validation_error_does_not_change_diagnostic_target(self):
        from project_diagnostics import diagnose_project
        spec = project(generator_api_version=4)
        spec["pages"][0]["widgets"] = [{"id": "title", "type": "label", "style": {"font_size": 1}}]
        with patch("project_diagnostics._check_capability_fields", return_value=[]) as check:
            issues = diagnose_project(spec)
        self.assertTrue(any(issue.level == "error" for issue in issues))
        self.assertEqual(check.call_args.kwargs["generator"], "v4")


class DependencyBoundaryTests(unittest.TestCase):
    def test_domain_and_codegen_do_not_depend_on_application_entry_points(self):
        forbidden = {"ui_productivity", "ui_productivity_gui", "ui_editor", "editor_service"}
        for folder in ("domain", "codegen"):
            for path in (ROOT / folder).rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    modules = ([node.module or ""] if isinstance(node, ast.ImportFrom) else
                               [item.name for item in node.names] if isinstance(node, ast.Import) else [])
                    with self.subTest(path=path.relative_to(ROOT)):
                        self.assertFalse(forbidden.intersection(module.split(".")[0] for module in modules))


if __name__ == "__main__":
    unittest.main()
