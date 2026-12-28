"""Firmware-facing bindings must agree across declarations, definitions and manifest."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from application.compile_check import check_generated_c
from codegen.api import lvgl_code
from codegen.v3.emitters.data_bindings import emit_data_bindings_source
from codegen.v3.lower import lower_project
from domain.project import normalize_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


def _binding_project(release, api):
    return {
        "project": "quality_demo", "framework": "lvgl", "generator_api_version": api,
        "lvgl_release": release, "lvgl_version": release[0], "screen": {"width": 320, "height": 240},
        "initial_page": "main",
        "components": [{"name": "card", "width": 90, "height": 48, "widgets": [
            {"id": "mode", "type": "dropdown", "text": "A\nB", "external_control": {"properties": ["options"]}},
        ]}],
        "pages": [{"name": "main", "widgets": [
            {"id": "title", "type": "label", "text": "T", "binding": {"text": "none"}},
            {"id": "desc", "type": "label", "text": "D", "binding": {"text": "none"}},
            {"id": "other", "type": "label", "text": "X", "binding": {"text": "none_key"}},
            {"id": "dd", "type": "dropdown", "text": "A\nB\nC", "binding": {"options": "modes"}},
            {"id": "roll", "type": "roller", "text": "A\nB\nC", "binding": {"options": "modes"}},
            {"id": "status", "type": "label", "text": "OK",
             "external_control": {"properties": ["enabled", "text_color", "bg_color"]}},
            {"id": "icon", "type": "image", "asset": "placeholder.png",
             "external_control": {"properties": ["asset"]}},
            {"id": "card1", "type": "component", "component": "card"},
            {"id": "card2", "type": "component", "component": "card"},
        ]}],
    }


class BindingEmissionTests(unittest.TestCase):
    def test_legacy_page_escapes_binding_keys_and_includes_each_component_once(self):
        spec = _binding_project("8.4.0", 1)
        spec.update(page="main", widgets=spec["pages"][0]["widgets"])
        spec["widgets"][0]["binding"] = {"text": 'A"??/B'}
        _, source = lvgl_code(spec)
        self.assertEqual(source.count('#include "comp_card.h"'), 1)
        self.assertIn(r'strcmp(key, "A\"?\?/B")', source)

    def test_resolver_only_emitted_for_connected_device_assets(self):
        spec = _binding_project("9.5.0", 4)
        spec["data_contract"] = {"version": 2, "points": [
            {"id": "dev.icon", "type": "string", "access": "read", "default": "idle"},
        ]}
        image = {"id": "icon", "type": "image", "asset": "placeholder.png"}
        endpoint = {"point": "dev.icon", "mode": "read"}
        spec["pages"][0]["widgets"] = [{**image, "binding": {"asset": endpoint}}]
        for api in (3, 4):
            source = emit_data_bindings_source(lower_project(spec, generator_api_version=api))
            self.assertEqual(source.count("ui_data_bindings_resolve_asset("), 2)  # definition and call

        component = spec["components"][0]
        component["data_ports"] = [{"id": "pic", "type": "string", "direction": "in"}]
        component["widgets"] = [{**image, "binding": {"asset": {"port": "pic", "mode": "read"}}}]
        instance = {"id": "one", "type": "component", "component": "card"}
        spec["pages"][0]["widgets"] = [instance]
        for connected in (False, True):
            if connected:
                instance["data_bindings"] = {"pic": endpoint}
            source = emit_data_bindings_source(lower_project(spec, generator_api_version=4))
            self.assertEqual(source.count("ui_data_bindings_resolve_asset("), 2 if connected else 0)


class BindingOutputTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_bindings_match_public_headers_and_compile(self):
        for release, api in (("8.4.0", 2), ("9.5.0", 2), ("9.5.0", 3), ("9.5.0", 4)):
            with self.subTest(release=release, api=api), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                spec = _binding_project(release, api)
                out = Path(tmp)
                generate(spec, out, embed_lvgl_font=False)
                header = (out / "pages/ui_page_main.h").read_text(encoding="utf-8")
                source = (out / "pages/ui_page_main.c").read_text(encoding="utf-8")
                component = (out / "components/ui_component_card.c").read_text(encoding="utf-8")
                bindings = json.loads((out / "ui_manifest.json").read_bytes())["bindings"]["main"]
                self.assertEqual((header + source).count('#include "ui_component_card.h"'), 1)
                active = {kind for kind, mapping in bindings.items() if mapping}
                self.assertEqual(active, {"text", "enabled", "asset", "bg_color", "text_color"})
                self.assertEqual(source.count("switch (key)"), len(active))
                for kind in active:
                    for token in bindings[kind].values():
                        self.assertIn(f"{token},", header)
                        self.assertEqual(source.count(f"case {token}:"), 1)
                if api < 4:  # v4 creates a stable key for each target.
                    self.assertEqual(bindings["text"]["none"], "UI_PAGE_MAIN_TEXT_NONE_")
                    self.assertIn("UI_PAGE_MAIN_TEXT_NONE = 0,", header)
                    case = source.split("case UI_PAGE_MAIN_TEXT_NONE_:", 1)[1].split("return true;", 1)[0]
                    self.assertEqual(case.count("lv_label_set_text("), 2)
                for body in (source, component):
                    self.assertIn("|| !value) return false;", body)
                    self.assertIn("strcmp(current, value)", body)
                runtime = find_embedded_runtime(release)
                if not runtime or not runtime.get("compiler"):
                    self.skipTest(f"LVGL {release} toolchain not installed")
                check_generated_c(out, normalize_project(spec, copy_data=False))
