"""Compact v2 route metadata on the firmware and host ABIs."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from application.compile_check import check_generated_c
from codegen.cwriter import CWriter
from codegen.lower import lower_project
from codegen.runtime_state import emit_route_snapshots
from domain.project import normalize_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


def _project(release, widgets):
    return {
        "project": "route_layout", "framework": "lvgl", "generator_api_version": 2,
        "lvgl_release": release, "lvgl_version": release[0], "screen": {"width": 320, "height": 240},
        "initial_page": "main", "pages": [{"name": "main", "widgets": widgets}],
    }


def _snapshots(project):
    source = CWriter()
    emit_route_snapshots(source, project)
    return source.text()


class RouteLayoutTests(unittest.TestCase):
    def test_only_captured_auxiliary_handles_require_a_second_offset(self):
        button = {"id": "go", "type": "button", "text": "Go"}
        switch = {"id": "sw", "type": "switch"}
        project = _project("8.4.0", [button, switch])
        source = _snapshots(lower_project(project))
        self.assertIn("uint8_t kind;", source)
        self.assertNotIn("label_offset", source)
        self.assertNotIn("ui_route_text(", source)
        button["binding"] = {"text": "caption"}
        source = _snapshots(lower_project(project))
        self.assertIn("offsetof(ui_page_main_t, go_label)", source)
        self.assertIn("widget->label_offset", source)


class RouteLayoutCompileTests(unittest.TestCase):
    TEST_SUITE = "integration"

    def test_specialized_routes_compile_on_both_sdks(self):
        label = {"id": "caption", "type": "label", "text": "Hi", "binding": {"text": "title"}}
        entry = {"id": "edit", "type": "textarea", "text": "input"}
        frame = {"id": "card", "type": "container", "binding": {"visible": "shown"}}
        for release in ("8.4.0", "9.5.0"):
            runtime = find_embedded_runtime(release)
            if not runtime or not runtime.get("compiler"):
                self.skipTest(f"LVGL {release} toolchain not installed")
            for name, widgets in (
                ("label", [label]),
                ("textarea", [entry]),
                ("mixed", [label, entry]),
                ("no_text", [{"id": "level", "type": "slider"}, {"id": "power", "type": "switch"}]),
                ("frame", [frame, {**label, "parent": "card"}]),
                ("labels", [label, entry, {"id": "dial", "type": "arc", "value": 12},
                            {"id": "go", "type": "button", "text": "Go", "binding": {"text": "button"}}]),
            ):
                with self.subTest(release=release, mode=name), tempfile.TemporaryDirectory() as tmp, \
                        mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    spec = _project(release, widgets)
                    root = Path(tmp)
                    generate(spec, root, embed_lvgl_font=False)
                    source = (root / "router/ui_router.c").read_text(encoding="utf-8")
                    self.assertEqual("label_offset" in source, name in {"frame", "labels"})
                    check_generated_c(root, normalize_project(spec, copy_data=False))

    def test_target_offsets_do_not_wrap_at_byte_or_word_boundaries(self):
        runtime = find_embedded_runtime("9.5.0")
        if not runtime or not runtime.get("compiler"):
            self.skipTest("Bundled Clang not installed")
        project = lower_project(_project("9.5.0", [
            {"id": "title", "type": "label", "text": "Static"}, {"id": "last", "type": "switch"},
        ]))
        page = project.pages[0]
        static, last = page.widgets
        # Only the last widget participates in the table. Preceding static
        # objects still occupy pointers. Model them as an array in the probe.
        for handles in (31, 32, 63, 64, 8191, 8192, 16383, 16384):
            padded = replace(page, widgets=(static,) * (handles - 1) + (last,))
            table = _snapshots(replace(project, pages=(padded,))).split("static lv_obj_t *ui_route_object", 1)[0]
            for target, width in (("armv7m-none-eabi", 4), ("x86_64-unknown-none", 8)):
                with self.subTest(handles=handles, target=target):
                    expected = 1 if handles * width <= 255 else 2 if handles * width <= 65535 else width
                    probe = f"""
#include <stdint.h>
#include <stddef.h>
enum {{ UI_PAGE_ID_MAIN }};
typedef struct {{ void *preceding[{handles}]; void *last; void *router; _Bool restoring_runtime_state; }} ui_page_main_t;
{table}
typedef char check_width[(sizeof(ui_route_offset_t) == {expected}) ? 1 : -1];
int probe(void) {{ return ui_route_layouts[0].widgets[0].object_offset == offsetof(ui_page_main_t, last); }}
"""
                    result = subprocess.run([
                        runtime["compiler"], "-target", target, "-ffreestanding", "-std=c99",
                        "-Wall", "-Wextra", "-Werror", "-fsyntax-only", "-x", "c", "-",
                    ], input=probe, text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
