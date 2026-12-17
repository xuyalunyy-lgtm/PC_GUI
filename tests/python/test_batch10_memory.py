"""Memory, batch 2: data bindings sized by the contract."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from codegen.v3.lower import lower_project
from codegen.v3.resources import data_binding_layout, data_bindings_bytes
from ui_productivity import generate

ROOT = Path(__file__).resolve().parents[2]


def _project(points=(), commands=(), widgets=None, **overrides) -> dict:
    spec = {
        "project": "memory2", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": widgets or [
            {"id": "ok", "type": "button", "text": "OK", "x": 0, "y": 0, "width": 80, "height": 30},
            {"id": "gauge", "type": "arc", "x": 0, "y": 40, "width": 100, "height": 100, "value": 40},
        ]}, {"name": "next", "widgets": [
            {"id": "title", "type": "label", "text": "Next", "x": 0, "y": 0, "width": 80, "height": 20},
        ]}],
    }
    if points or commands:
        spec["data_contract"] = {"version": 2, "points": list(points), "commands": list(commands)}
    spec.update(overrides)
    return spec


_LEVEL = {"id": "device.level", "type": "number", "access": "read_write", "default": 40}
_NAME = {"id": "sensor.name", "type": "string", "access": "read", "default": "probe"}
_SLIDER = {"id": "level", "type": "slider", "x": 0, "y": 0, "width": 200, "height": 20,
           "binding": {"value": {"point": "device.level", "mode": "two_way"}}}


def _generate(spec: dict, out: Path, api: int = 4) -> None:
    with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
        generate({**spec, "generator_api_version": api}, out)


class DataBindingLayoutTests(unittest.TestCase):
    def _layout(self, spec: dict):
        return data_binding_layout(lower_project(spec, generator_api_version=4))

    def test_a_project_without_data_keeps_one_slot_per_queue(self) -> None:
        layout = self._layout(_project())
        self.assertEqual((layout.event_queue, layout.command_queue, layout.point_text,
                          layout.command_payload, layout.command_result), (1, 1, 1, 1, 1))
        # It was about 56 KB whatever the project (55,604 B measured).
        self.assertLess(data_bindings_bytes(layout), 1_000)

    def test_numeric_points_keep_their_event_queue_but_no_text(self) -> None:
        layout = self._layout(_project(points=[_LEVEL], widgets=[_SLIDER]))
        self.assertEqual((layout.points, layout.event_queue, layout.point_text, layout.command_queue), (1, 32, 1, 1))

    def test_a_text_point_keeps_full_text_buffers(self) -> None:
        label = {"id": "name", "type": "label", "x": 0, "y": 30, "width": 200, "height": 20,
                 "binding": {"text": {"point": "sensor.name", "mode": "read"}}}
        layout = self._layout(_project(points=[_LEVEL, _NAME], widgets=[_SLIDER, label]))
        self.assertEqual(layout.point_text, layout.string_capacity)

    def test_commands_size_names_payloads_and_results(self) -> None:
        commands = [{"id": "device.start", "payload_type": "boolean"}, {"id": "motor.go", "payload_type": "none"}]
        layout = self._layout(_project(commands=commands))
        self.assertEqual((layout.command_queue, layout.command_name, layout.command_payload, layout.command_result),
                         (32, len("device.start") + 1, 1, 256))
        layout = self._layout(_project(commands=[{"id": "say", "payload_type": "string"}]))
        self.assertEqual(layout.command_payload, 256)

    def test_generated_buffers_follow_the_layout_and_copies_know_their_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _generate(_project(points=[_LEVEL], widgets=[_SLIDER]), out)
            header = (out / "data" / "ui_data_bindings.h").read_text(encoding="utf-8")
            source = (out / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            budget = json.loads((out / "ui_budget_report.json").read_text(encoding="utf-8"))
        for line in ("#define UI_DATA_STRING_CAPACITY 256u", "#define UI_DATA_EVENT_QUEUE_CAPACITY 32u",
                     "#define UI_DATA_COMMAND_QUEUE_CAPACITY 1u", "#define UI_DATA_POINT_TEXT_CAPACITY 1u"):
            self.assertIn(line, header)
        self.assertIn("char value_text[UI_DATA_POINT_TEXT_CAPACITY];", header)
        self.assertIn("char result_text[UI_DATA_COMMAND_RESULT_CAPACITY];", header)
        calls = re.findall(r"ui_data_value_copy\(([^;]*)\)", source)
        self.assertGreater(len(calls), 10)
        for call in calls:
            if call.startswith("ui_data_value_t *destination"):
                continue  # the definition
            self.assertIn("sizeof(", call, "every copy is bounded by its own buffer")
        self.assertNotIn("UI_DATA_STRING_CAPACITY && ", source)
        self.assertEqual(budget["ram_estimate_bytes"]["data_binding_capacities"]["point_text"], 1)


if __name__ == "__main__":
    unittest.main()
