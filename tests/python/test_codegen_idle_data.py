"""Empty v3/v4 contracts keep adapter entry points without allocating queues."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application.compile_check import check_generated_c
from codegen.resource_layout import resident_layout
from codegen.v3.emitters.data_bindings import emit_data_bindings_header, emit_data_bindings_source
from codegen.v3.lower import lower_project
from codegen.v3.quality import build_budget_report
from domain.project import normalize_project
from infrastructure.lvgl_simulator import find_embedded_runtime
from ui_productivity import generate


def _spec(api, **contract):
    return {
        "project": "idle", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "generator_api_version": api, "initial_page": "main", "screen": {"width": 160, "height": 96},
        "pages": [{"name": "main", "widgets": [
            {"type": "label", "id": "title", "text": "Hi", "external_control": {"properties": ["text"]}},
        ]}],
        "data_contract": {"version": 2, **contract},
    }


class IdleDataTests(unittest.TestCase):
    def test_only_empty_contracts_omit_storage_and_keep_every_public_function(self):
        prototypes = re.compile(r"^\w+ ui_data_bindings_\w+\(.*\)(?=;| \{)", re.MULTILINE)
        for api in (3, 4):
            project = lower_project(_spec(api), generator_api_version=api)
            header = emit_data_bindings_header(project)
            source = emit_data_bindings_source(project)
            api_functions = sorted(prototypes.findall(header))
            self.assertEqual(sorted(prototypes.findall(source)), api_functions)
            self.assertIn("#define UI_DATA_NO_RUNTIME_STORAGE 1", header)
            self.assertNotIn("cache[", header)
            self.assertNotIn("pending_commands[", header)
            self.assertNotIn("ui_data_bindings_enqueue", source)
            ram = build_budget_report(project)["ram_estimate_bytes"]
            self.assertEqual(ram["data_bindings_context"], 68)
            self.assertEqual(ram["data_bindings_context"], resident_layout(project, keep_page=False)["parts"]["bindings"])
            self.assertFalse(any(ram["data_binding_capacities"].values()))
            for contract in ({"points": [{"id": "x", "type": "number", "access": "read"}]},
                             {"commands": [{"id": "go", "payload_type": "none"}]}):
                normal = lower_project(_spec(api, **contract), generator_api_version=api)
                full_header = emit_data_bindings_header(normal)
                self.assertNotIn("UI_DATA_NO_RUNTIME_STORAGE", full_header)
                self.assertEqual(sorted(prototypes.findall(full_header)), api_functions)
                self.assertIn("pending_commands[", full_header)
                self.assertIn("cache[", full_header)


class IdleAdapterTests(unittest.TestCase):
    TEST_SUITE = "integration"

    @patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"})
    def test_empty_adapter_compiles_and_rejects_unknown_endpoints(self):
        profile = find_embedded_runtime("9.5.0")
        if not profile or not profile.get("compiler"):
            self.skipTest("LVGL 9.5 toolchain not installed")
        for api in (3, 4):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as folder:
                spec = _spec(api)
                out = Path(folder)
                generate(spec, out, embed_lvgl_font=False)
                check_generated_c(out, normalize_project(spec, copy_data=False))
                (out / "idle.c").write_text(_PROBE, encoding="utf-8")
                exe = out / "idle.exe"
                args = [profile["compiler"], "-std=c99", "-Wall", "-Wextra", "-Werror",
                        "-DLV_CONF_SKIP", "-isystem", profile["lvgl_root"], "-I.", "-Idata",
                        "idle.c", "data/ui_data_bindings.c", "-o", str(exe)]
                for command in (args, [str(exe)]):
                    result = subprocess.run(command, cwd=out, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


_PROBE = r"""
#include "ui_data_bindings.h"
static int sent, unsubscribed;
uint32_t lv_event_register_id(void) { return 123; }
lv_result_t lv_obj_send_event(lv_obj_t *obj, lv_event_code_t code, void *arg) {
    if (obj && code == 123 && *(lv_event_code_t *)arg == LV_EVENT_READY) ++sent;
    return LV_RESULT_OK;
}
static void detach(void *ctx, ui_data_sample_cb_t cb, void *user) {
    if (ctx == user && cb == ui_data_bindings_on_sample) ++unsubscribed;
}
int main(void) {
    ui_data_bindings_t b;
    ui_data_port_t port = { .context = &b, .unsubscribe_sample = detach };
    ui_data_value_t value = {0};
    ui_data_sample_t sample = { .point = "x", .connected = true };
    ui_data_bindings_init(&b, NULL, &port);
    if (!b.session_id || b.port != &port) return 1;
    ui_data_bindings_on_change(&b, "x", &value);
    ui_data_bindings_on_sample(&b, &sample);
    ui_data_bindings_set_write_timeout(&b, 25);
    ui_data_bindings_process_pending(&b, 47);
    if (b.now_ms != 47 || b.write_timeout_ms != 25 || ui_data_bindings_dropped_events(&b)) return 2;
    if (ui_data_bindings_show_cached(&b, "x") || ui_data_bindings_apply(&b, "x", &value) ||
        ui_data_bindings_write(&b, "x", &value) || ui_data_bindings_command(&b, "y", NULL)) return 3;
    ui_data_bindings_write_widget((lv_obj_t *)&b, LV_EVENT_READY);
    if (sent != 1) return 4;
    ui_data_bindings_set_port(&b, NULL);
    if (b.port || unsubscribed != 1) return 5;
    ui_data_bindings_deinit(&b);
    return b.session_id ? 6 : 0;
}
"""
