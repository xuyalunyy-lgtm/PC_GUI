"""Memory, batch 2: data bindings sized by the contract, one page in memory per page change,
opaque GIFs in RGB565, NULL-checked labels and a growing WASM preview heap."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

from PIL import Image, ImageSequence

from codegen.v3.lower import lower_project
from codegen.v3.resources import data_binding_layout, data_bindings_bytes, estimate_context_bytes
from infrastructure.lvgl_assets import convert_image_to_lvgl, gif_is_opaque, prepare_gif_for_lvgl
from infrastructure.project_assets import ProjectAssets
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


def _gif(frames, **save) -> bytes:
    data = BytesIO()
    frames[0].save(data, format="GIF", save_all=len(frames) > 1, append_images=frames[1:], **save)
    return data.getvalue()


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
        # Eight commands in flight by default (32 before); commands without a result type may answer with text.
        self.assertEqual((layout.command_queue, layout.command_name, layout.command_payload, layout.command_result),
                         (8, len("device.start") + 1, 1, 256))
        typed = [{**command, "result_type": kind} for command, kind in zip(commands, ("boolean", "none"))]
        self.assertEqual(self._layout(_project(commands=typed)).command_result, 1)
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


class RouterPageChangeTests(unittest.TestCase):
    def test_the_router_frees_the_current_page_before_building_the_next(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _generate(_project(), out)
            header = (out / "router" / "ui_router.h").read_text(encoding="utf-8")
            source = (out / "router" / "ui_router.c").read_text(encoding="utf-8")
        self.assertIn("#define UI_ROUTER_KEEP_PAGE_DURING_SWITCH 0", header)
        self.assertIn("} slots[UI_ROUTER_PAGE_SLOTS];", header)
        load = source[source.index("static bool ui_router_load("):]
        load = load[:load.index("\n}\n")]
        keep, destroy_first = load.split("#else")
        # Build-first (macro set): the old order, both pages alive during the change.
        self.assertLess(keep.index("ui_router_init_page(router, page, slot)"), keep.index("ui_router_release_active(router)"))
        # Default: release first; a failed build brings the previous page back.
        self.assertLess(destroy_first.index("ui_router_release_active(router)"),
                        destroy_first.index("ui_router_init_page(router, page, slot)"))
        self.assertIn("ui_router_init_page(router, previous, slot)) ui_router_activate(router, previous, slot);", destroy_first)

    def test_the_context_budget_counts_one_page_slot(self) -> None:
        context = estimate_context_bytes(lower_project(_project(), generator_api_version=4))
        self.assertEqual(context["router"]["slots"], 1)


class LabelFailureTests(unittest.TestCase):
    def test_v4_button_and_arc_labels_are_checked_like_their_widgets(self) -> None:
        spec = _project()
        spec["components"] = [{"name": "chip", "width": 80, "height": 30, "widgets": [
            {"id": "press", "type": "button", "text": "Go", "x": 0, "y": 0, "width": 80, "height": 30}]}]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _generate(spec, out)
            page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
            component = (out / "components" / "ui_component_chip.c").read_text(encoding="utf-8")
        # LVGL returns NULL when it is out of memory; setting text on NULL would halt in an assert.
        self.assertIn("if (!page->internal.ok_label) { ui_page_main_deinit(page); return false; }", page)
        self.assertRegex(page, r"if \(!page->internal\.gauge_\w*label\) \{ ui_page_main_deinit\(page\); return false; \}")
        self.assertRegex(component, r"if \(!comp->internal\.press_\w*label\) \{ ui_component_chip_deinit\(comp\); return false; \}")


class OpaqueGifTests(unittest.TestCase):
    def test_opacity_comes_from_the_stream_lvgl_decodes(self) -> None:
        opaque = _gif([Image.new("RGB", (64, 48), c) for c in ("red", "blue", "green")], duration=100, loop=0)
        hole = Image.new("RGBA", (64, 48), (255, 0, 0, 255))
        hole.paste((0, 0, 0, 0), (0, 0, 16, 16))
        self.assertTrue(gif_is_opaque(prepare_gif_for_lvgl(opaque)))
        self.assertFalse(gif_is_opaque(prepare_gif_for_lvgl(_gif([hole]))))
        self.assertFalse(gif_is_opaque(prepare_gif_for_lvgl(
            _gif([hole, Image.new("RGBA", (64, 48), "blue")], duration=100, loop=0, disposal=2))))
        # A first image smaller than the canvas leaves the (transparent) background showing.
        stream = bytearray(_gif([Image.new("RGB", (64, 48), "red")]))
        at = stream.index(b"\x2c\x00\x00\x00\x00")
        stream[at + 1] = 1  # image x = 1
        self.assertFalse(gif_is_opaque(bytes(stream)))
        self.assertFalse(gif_is_opaque(b"GIF89a"))

    def test_opaque_animations_are_reencoded_without_a_transparency_index(self) -> None:
        frames = [Image.new("RGB", (64, 48), c) for c in ("red", "blue", "green")]
        source = _gif(frames, duration=100, loop=0)
        prepared = prepare_gif_for_lvgl(source)
        self.assertNotIn(b"\x21\xf9\x04\x09", prepared)  # graphic control with disposal 2 + transparency flag
        decoded = [f.convert("RGB").tobytes() for f in ImageSequence.Iterator(Image.open(BytesIO(prepared)))]
        self.assertEqual(decoded, [f.tobytes() for f in frames])

    def test_descriptors_mark_transparency_and_pages_pick_the_buffer_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "movie.gif").write_bytes(_gif([Image.new("RGB", (64, 48), c) for c in ("red", "blue")],
                                                    duration=100, loop=0))
            hole = Image.new("RGBA", (64, 48), (255, 0, 0, 255))
            hole.paste((0, 0, 0, 0), (0, 0, 16, 16))
            hole.save(folder / "hole.gif")
            cf = {name: re.search(r"\.cf = (\w+)", convert_image_to_lvgl(folder / name, folder / "out").output
                                  .read_text(encoding="utf-8"))[1] for name in ("movie.gif", "hole.gif")}
            self.assertEqual(cf, {"movie.gif": "LV_COLOR_FORMAT_RAW", "hole.gif": "LV_COLOR_FORMAT_RAW_ALPHA"})
            image = {"id": "movie", "type": "image", "asset": "movie.gif", "x": 0, "y": 0, "width": 64, "height": 48}
            for api in (2, 4):
                out = folder / f"v{api}"
                with mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
                    generate({**_project(widgets=[image]), "generator_api_version": api}, out,
                             resources=ProjectAssets(folder.absolute()))
                page = (out / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                self.assertIn("#if LV_COLOR_DEPTH == 16", page)
                self.assertIn(".header.cf == LV_COLOR_FORMAT_RAW ? LV_COLOR_FORMAT_RGB565 : LV_COLOR_FORMAT_ARGB8888);", page)


class WasmPreviewHeapTests(unittest.TestCase):
    def test_the_preview_heap_grows_instead_of_reserving_a_fixed_pool(self) -> None:
        conf = (ROOT / "preview_wasm" / "lv_conf.h").read_text(encoding="utf-8")
        self.assertIn("#define LV_USE_STDLIB_MALLOC LV_STDLIB_CLIB", conf)
        self.assertNotIn("#define LV_MEM_SIZE", conf)
        cmake = (ROOT / "preview_wasm" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("ALLOW_MEMORY_GROWTH=1", cmake)


if __name__ == "__main__":
    unittest.main()
