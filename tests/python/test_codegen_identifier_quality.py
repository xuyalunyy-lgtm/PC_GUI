"""Names shared by generated C, firmware-facing headers and the editor."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.compile_check import check_generated_c
from application.project_diagnostics import diagnose_project
from codegen.generate_v2 import emit_controls_header, emit_page_files, emit_router_files
from codegen.lower import lower_project
from codegen.names import CNameRegistry
from codegen.v3.emitters.components import emit_component_files
from codegen.v3.lower import lower_project as lower_typed
from domain.identifiers import CPP_KEYWORDS, c_ident
from domain.project import normalize_project, validate_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


def _project(release="9.5.0"):
    fields = ("identity", "identity_widget", "initialized", "restoring_runtime_state",
              "locale_overrides", "class", "operator", "go_label", "go_label_2", "dial_label")
    widgets = [{"id": name, "type": "label", "text": name} for name in fields]
    widgets[0]["binding"] = {"text": "caption"}
    widgets.extend([
        {"id": "go", "type": "button", "text": "Go"},
        {"id": "dial", "type": "arc", "value": 12},
    ])
    return {
        "project": "identifier_demo", "framework": "lvgl", "generator_api_version": 2,
        "lvgl_release": release, "lvgl_version": release[0], "screen": {"width": 320, "height": 240},
        "initial_page": "main", "pages": [{"name": "main", "widgets": widgets}],
    }


class CodegenIdentifierTests(unittest.TestCase):
    def test_public_ids_take_precedence_over_internal_names_in_either_order(self):
        for release in ("8.4.0", "9.5.0"):
            spec = _project(release)
            for reverse in (False, True):
                with self.subTest(release=release, reverse=reverse):
                    if reverse:
                        spec["pages"][0]["widgets"].reverse()
                    validate_project(spec)
                    project = lower_project(spec)
                    page = project.pages[0]
                    by_id = {w.user_id: w for w in page.widgets}
                    self.assertEqual(by_id["identity"].c_ident, "identity_widget_2")
                    self.assertEqual(by_id["identity_widget"].c_ident, "identity_widget")
                    self.assertEqual(by_id["locale_overrides"].c_ident, "locale_overrides")
                    self.assertEqual(by_id["go"].button_label_ident, "go_label_3")
                    self.assertEqual(by_id["dial"].arc_label_ident, "dial_label_2")
                    header, source = emit_page_files(project, page)
                    for name in ("class_widget", "operator_widget", "initialized_widget",
                                 "restoring_runtime_state_widget", "go_label", "dial_label"):
                        self.assertEqual(header.count(f"lv_obj_t *{name};"), 1)
                        self.assertIn(f"page->{name}", source)

    def test_v2_metadata_escapes_are_scoped_to_actual_page_members(self):
        spec = _project()
        spec["translations"] = {"en": {"hello": "Hello"}}
        spec["components"] = [{"name": "card", "width": 80, "height": 32,
                               "widgets": [{"id": "identity", "type": "label", "text": "ID"}]}]
        project = lower_project(spec)
        self.assertIn("locale_overrides_widget", {w.c_ident for w in project.pages[0].widgets})
        self.assertEqual(project.components[0].widgets[0].c_ident, "identity")
        for version in (3, 4):
            typed = lower_typed(spec, generator_api_version=version)
            for w in typed.pages[0].widgets:
                if w.object_id in {"identity", "initialized", "restoring_runtime_state", "locale_overrides"}:
                    self.assertEqual(w.c_ident, w.object_id)

    def test_member_alias_does_not_change_public_controls_or_cross_page_diagnostics(self):
        spec = _project()
        spec["initial_page"] = "a"
        spec["pages"] = [
            {"name": page, "widgets": [
                {"id": wid, "type": "label", "text": "A", "external_control": {"properties": ["text"]}},
            ]} for page, wid in (("a", "b_identity_widget"), ("a_b", "identity"))
        ]
        project = lower_project(spec)
        controls = emit_controls_header(project)
        _, source = emit_router_files(project)
        for wid in ("a_b_identity_widget", "a_b_identity"):
            self.assertIn(f"ui_control_{wid}_set_text(", controls)
            self.assertIn(f"ui_control_{wid}_set_text(", source)
        self.assertFalse(any(i.code == "codegen.control_field_collision" for i in diagnose_project(spec)))
        spec["pages"][0]["widgets"][0]["id"] = "b_identity"
        self.assertTrue(any(i.code == "codegen.control_field_collision" for i in diagnose_project(spec)))
        with self.assertRaisesRegex(ValueError, "a_b_identity_text"):
            emit_router_files(lower_project(spec))

    def test_v4_port_sentinels_and_diagnostic_match_the_component_header(self):
        spec = _project()
        spec["generator_api_version"] = 4
        ports = [{"id": name, "type": "string", "direction": "in"} for name in ("none", "count", "mode")]
        spec["components"] = [{"name": "card", "data_ports": ports, "widgets": [
            {"id": "caption", "type": "label", "text": "test"},
        ]}]
        project = lower_typed(spec, generator_api_version=4)
        header, _ = emit_component_files(project, project.components[0])
        self.assertIn("UI_COMPONENT_CARD_PORT_NONE = 0,", header)
        self.assertIn("UI_COMPONENT_CARD_PORT_NONE_,", header)
        self.assertIn("UI_COMPONENT_CARD_PORT_COUNT_,", header)
        self.assertIn("#define UI_COMPONENT_CARD_PORT_COUNT 3u", header)
        ports.append({"id": "MODE", "type": "string", "direction": "in"})
        issues = [i for i in diagnose_project(spec) if i.code == "codegen.port_enum_collision"]
        self.assertEqual([i.dsl_path for i in issues], ["/components/card/data_ports/3/id"])
        self.assertIn("UI_COMPONENT_CARD_PORT_MODE", issues[0].message)

    def test_cpp17_identifiers_and_verbatim_public_names(self):
        for name in CPP_KEYWORDS:
            self.assertEqual(c_ident(name), name + "_widget")
            self.assertEqual(CNameRegistry().sanitize(name), c_ident(name))
        for name in ("override", "final", "concept", "requires"):
            self.assertEqual(c_ident(name), name)
        spec = _project()
        spec["pages"][0]["name"] = spec["initial_page"] = "namespace"
        spec["pages"][0]["widgets"][-2]["events"] = {"clicked": {"action": "callback", "name": "delete"}}
        spec["components"] = [{"name": "card", "props": {"private": "test"}}]
        with self.assertRaisesRegex(ValueError, r"C\+\+ keyword"):
            validate_project(spec)
        errors = [i for i in diagnose_project(spec) if i.code == "codegen.reserved_name"]
        self.assertEqual({i.dsl_path for i in errors}, {
            "/pages/namespace", "/pages/namespace/widgets/10/events/clicked/name", "/components/card/props/private",
        })


class IdentifierCompileTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_v2_c_and_cpp_headers_on_both_releases(self):
        for release in ("8.4.0", "9.5.0"):
            with self.subTest(release=release):
                runtime = find_embedded_runtime(release)
                if not runtime or not runtime.get("compiler"):
                    self.skipTest(f"LVGL {release} toolchain not installed")
                spec = _project(release)
                with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    out = Path(tmp)
                    generate(spec, out, preserve=True)
                    check_generated_c(out, normalize_project(spec, copy_data=False))
                    manifest = json.loads((out / "ui_manifest.json").read_bytes())
                    result = subprocess.run([
                        runtime["compiler"], "-x", "c++", "-std=c++17", "-fsyntax-only",
                        "-Wall", "-Wextra", "-Werror", "-DLV_CONF_SKIP", "-isystem", runtime["lvgl_root"],
                        *(f"-D{m}=1" for m in manifest["required_lvgl_config"]),
                        *(f"-I{d}" for d in manifest["build"]["include_dirs"]), "-",
                    ], cwd=out, input='#include "ui_generated.h"\n', capture_output=True,
                        encoding="utf-8", errors="replace", timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
