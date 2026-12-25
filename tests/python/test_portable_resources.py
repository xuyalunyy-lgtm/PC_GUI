"""Cross-boundary regressions: encoded bytes, editable projects and per-page reuse."""
import copy
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from application.canvas_scene import build_scene
from application.project_archive import pack_project, unpack_project
from application.resource_budget import resource_report
from codegen.v3.lower import lower_project
from codegen.v3.preview_program import emit_preview_program
from domain.asset_settings import subset_characters
from domain.project import validate_spec
from infrastructure.image_pixels import encode_pixels
from infrastructure.lvgl_assets import convert_image_to_lvgl
from infrastructure.project_assets import ProjectAssets


def component_project():
    card = {"name": "card", "width": 24, "height": 16,
            "props": {"accent": "#123456", "icon": "icons/base.png", "title": "温度"},
            "prop_bindings": {"accent": {"type": "color", "widget": "face", "property": "bg_color"},
                              "icon": {"type": "asset", "widget": "picture", "property": "asset"}},
            "widgets": [{"id": "face", "type": "button", "width": 12, "height": 16,
                         "styles": [{"props": {"bg_color": "#ffffff"}}]},
                        {"id": "picture", "type": "image", "asset": "icons/base.png", "width": 8, "height": 8},
                        {"id": "caption", "type": "label", "text": "{{title}}", "width": 12, "height": 12}]}
    return {"framework": "lvgl", "lvgl_version": "9", "project": "card_demo", "initial_page": "main",
            "screen": {"width": 160, "height": 120}, "image_format": "auto",
            "translations": {"en": {"components.card.props.title": "Temperature",
                                    "pages.main.right.props.accent": "obsolete translation"}},
            "pages": [{"name": "main", "widgets": [
                {"id": "left", "type": "component", "component": "card", "width": 24, "height": 16},
                {"id": "right", "type": "component", "component": "card", "x": 28, "width": 24, "height": 16,
                 "props": {"accent": "#654321", "icon": "icons/other.png"}}]},
                {"name": "second", "widgets": [{"id": "other", "type": "label", "text": "乙"}]}],
            "components": [card]}


class PortableResources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.images = self.root / "images"
        (self.images / "icons").mkdir(parents=True)
        self.resources = ProjectAssets(self.images, bundled_dir=None)
        image = Image.new("RGBA", (3, 2), (255, 0, 0, 255))
        image.save(self.images / "icons/base.png")
        image.putpixel((1, 1), (0, 255, 0, 63))
        image.save(self.images / "icons/other.png")
        self.spec = component_project()

    def test_encoded_payload_matches_budget_and_format_changes_in_place(self):
        source = self.images / "icons/other.png"
        for choice, resolved, length in (("auto", "RGB565A8", 18), ("RGB565", "RGB565", 12),
                                         ("ARGB8888", "ARGB8888", 24), ("A8", "A8", 6),
                                         ("L8", "L8", 6), ("I4", "I4", 68)):
            self.spec["image_formats"] = {"icons/other.png": choice}
            report = resource_report(self.spec, self.resources)
            rows = {row["name"]: row for row in report["assets"]}
            self.assertEqual((rows["icons/base.png"]["format"], rows["icons/base.png"]["bytes"]), ("RGB565", 12))
            row = rows["icons/other.png"]
            self.assertEqual((row["format"], row["bytes"], row["saved_bytes"]), (resolved, length, 24-length))
            self.assertEqual(report["image_saved_bytes"], 36-length)
            text = convert_image_to_lvgl(source, self.root / "out", pixel_format=choice).output.read_text()
            payload = bytes(int(byte, 16) for byte in re.findall(r"0x([0-9a-fA-F]{2})", text.split("};", 1)[0]))
            self.assertEqual(len(payload), length)
            self.assertIn("LV_COLOR_FORMAT_" + resolved, text)
            if resolved == "RGB565A8":
                self.assertEqual(payload, b"\x00\xf8"*4 + b"\xe0\x07\x00\xf8" + bytes([255,255,255,255,63,255]))
            elif resolved == "I4":
                colors = [payload[4*i:4*i+4] for i in range(16)]
                for y in range(2):
                    for x in range(3):
                        byte = payload[64 + 2*y + x//2]
                        self.assertEqual(colors[(byte & 15) if x%2 else (byte >> 4)],
                                         bytes((0,255,0,63) if (x,y) == (1,1) else (0,0,255,255)))
        self.assertEqual(encode_pixels(Image.new("L", (1, 1), 127), "A8"), b"\x7f")

    def test_independent_visual_props_on_translated_dom_and_preview(self):
        from domain.translations import translated_project
        project = translated_project(self.spec, "en")
        validate_spec(project)
        program = emit_preview_program(lower_project(project))
        nodes = {w["id"]: w for w in build_scene(project, page_name="main", run_mode=True)["nodes"]}
        for name, asset, color in (("left", "icons/base.png", "#123456"), ("right", "icons/other.png", "#654321")):
            self.assertEqual(nodes[name+"/picture"]["asset"], asset)
            self.assertEqual(nodes[name+"/face"]["style"]["bg_color"], color)
            self.assertEqual(nodes[name+"/caption"]["text"], "Temperature")
            self.assertTrue(any(op["op"] == "load_image" and op["handle"] == program.handles[name+".picture"]
                                and op["asset"] == asset for op in program.ops))
            styles = [op for op in program.ops if op["op"] == "apply_style" and op["name"] == "bg_color"
                      and op["handle"] == program.handles[name+".face"]]
            self.assertEqual(styles[-1]["value"]["rgb"], int(color[1:], 16))

    def test_archive_includes_local_resources_and_rejects_conflicting_target(self):
        self.spec["project_font"] = {"source": "fonts/demo.otf", "bpp": 2, "characters": "0-9.%:-"}
        self.assertEqual(subset_characters("0-9.%:-"), "%-.0123456789:")
        (self.root / "fonts").mkdir()
        (self.root / "fonts/demo.otf").write_bytes(b"font payload")
        self.spec["pages"][0]["widgets"].append({"id": "video", "type": "container", "native_mp4": "original.mp4"})
        (self.root / "original.mp4").write_bytes(b"original video bytes")
        archive = pack_project(self.spec, self.resources, self.root / "offline.lvglproj.zip")
        dest = self.root / "relocated"
        self.assertEqual(self.spec, json.loads(unpack_project(archive, dest).read_bytes()))
        for path in ("images/icons/base.png", "images/icons/other.png", "fonts/demo.otf", "original.mp4"):
            self.assertEqual((dest / path).read_bytes(), (self.root / path).read_bytes())
        (dest / "fonts/demo.otf").write_bytes(b"existing different font")
        with self.assertRaises(ValueError):
            unpack_project(archive, dest)
        self.assertEqual((dest / "fonts/demo.otf").read_bytes(), b"existing different font")

    def test_archive_carries_each_named_font_once(self):
        (self.root / "fonts").mkdir()
        (self.root / "fonts/body.otf").write_bytes(b"body font")
        (self.root / "fonts/title.ttf").write_bytes(b"title font")
        self.spec["project_font"] = {"source": "fonts/body.otf"}
        self.spec["project_fonts"] = [{"id": "body", "source": "fonts/body.otf"},
                                      {"id": "title", "source": "fonts/title.ttf"},
                                      {"id": "title_bold", "source": "fonts/title.ttf", "bpp": 2}]
        archive = pack_project(self.spec, self.resources, self.root / "fonts.lvglproj.zip")
        with zipfile.ZipFile(archive) as zipped:
            names = zipped.namelist()
        self.assertEqual(sorted(name for name in names if name.startswith("fonts/")), ["fonts/body.otf", "fonts/title.ttf"])
        self.assertEqual(len(names), len(set(names)))
        dest = self.root / "relocated"
        self.assertEqual(self.spec, json.loads(unpack_project(archive, dest).read_bytes()))
        for path in ("fonts/body.otf", "fonts/title.ttf"):
            self.assertEqual((dest / path).read_bytes(), (self.root / path).read_bytes())

    def test_page_edit_reuses_unchanged_ir_and_shared_edits_match_cold_generation(self):
        from unittest.mock import patch
        from codegen.v3.generate_v3 import generate_v3
        from codegen.v3.page_cache import PageCache
        original = lower_project(self.spec)
        warm, cold = self.root / "warm", self.root / "cold"
        generate_v3(self.spec, warm, resources=self.resources)
        changed = copy.deepcopy(self.spec)
        changed["pages"][1]["widgets"][0]["x"] = 21
        self.assertIs(lower_project(changed).pages[0].widgets, original.pages[0].widgets)
        for change in ("position", "component", "strings", "page_order", "v4", "shared_style", "binding", "screen"):
            if change == "component":
                changed["components"][0]["props"]["accent"] = "#000000"
            elif change == "strings":
                changed["translations"]["en"]["components.card.props.title"] = "T"
            elif change == "page_order":
                changed["pages"].reverse()
            elif change == "v4":
                changed["generator_api_version"] = 4
            elif change == "shared_style":
                changed["components"][0]["widgets"][0]["styles"][0]["props"]["bg_color"] = "#abcd00"
            elif change == "binding":
                changed["pages"][0]["widgets"][0]["binding"] = {"text": "title"}
            elif change == "screen":
                changed["screen"]["bg_color"] = "#fedcba"
            api = changed.get("generator_api_version", 3)
            generate_v3(changed, warm, api_version=api, resources=self.resources)
            with (patch("codegen.v3.generate_v3._page_sources", PageCache()),
                  patch("codegen.v3.generate_v3._delivery_preview", PageCache()),
                  patch("codegen.v3.lower._widget_nodes", PageCache()),
                  patch("codegen.v3.lower._widget_scopes", PageCache())):
                generate_v3(changed, cold, api_version=api, resources=self.resources)
            self.assertEqual({p.relative_to(warm): p.read_bytes() for p in warm.rglob("*") if p.is_file()},
                             {p.relative_to(cold): p.read_bytes() for p in cold.rglob("*") if p.is_file()}, change)
