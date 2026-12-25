"""Combined resource trials stay isolated until a successful editor apply."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from application import resource_trial_images
from application.resource_trial import available_trial_options, prepare_resource_trial
from domain.display_profile import project_for_display
from domain.project import project_font_sizes, validate_spec
from infrastructure import publication
from infrastructure.project_assets import ProjectAssets, iter_asset_refs


def instance(wid, component):
    return dict(id=wid, type="component", component=component, width=40, height=24)


def project(version="9"):
    return {
        "framework": "lvgl", "lvgl_version": version, "lvgl_release": f"{version}.{'5' if version == '9' else '4'}.0",
        "initial_page": "main", "screen": dict(width=320, height=240), "project": "demo",
        "pages": [
            dict(name="main", widgets=[instance("left", "panel"), instance("right", "panel")]),
            dict(name="detail", widgets=[instance("item", "card")]),
            dict(name="other", widgets=[dict(type="label", id="caption", text="icons/base.png")]),
        ],
        "components": [
            dict(name="panel", widgets=[instance("inner", "card")]),
            dict(name="card", widgets=[
                dict(type="label", id="caption", text="{{title}}", style=dict(font_size=18)),
                dict(type="line", id="rule"),
                dict(type="image", id="icon", asset="icons/base.png", width=20, height=12),
            ], props=dict(title="温度", icon="icons/base.png"), prop_bindings={
                "icon": dict(type="asset", property="asset", widget="icon"),
            }),
        ],
    }


class ResourceTrialTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        registry = patch.object(publication, "_registry_path", return_value=self.root / "registry")
        registry.start()
        self.addCleanup(registry.stop)
        self.images = self.root / "project/images"
        (self.images / "icons").mkdir(parents=True)
        self.resources = ProjectAssets(self.images, bundled_dir=None, legacy_dir=None)
        self.source = self.images / "icons/base.png"
        Image.new("RGBA", (10, 6), (132, 153, 249, 48)).save(self.source)
        self.spec = project()
        self.resize = dict(kind="image", asset="icons/base.png", width=5, format="RGB565")

    def prepare(self, *ops, depth=16):
        trial = prepare_resource_trial(self.spec, self.resources, list(ops), color_depth=depth)
        self.addCleanup(trial.close)
        return trial

    def test_combined_impact_and_publication_preserve_originals_and_nested_props(self):
        self.spec["components"][0]["widgets"][0]["props"] = {"icon": "icons/base.png"}
        self.spec["pages"][1]["widgets"][0]["props"] = {"icon": "icons/base.png"}
        before = copy.deepcopy(self.spec)
        original = self.source.read_bytes()
        trial = self.prepare(self.resize, dict(kind="font", bpp=2, compress=True),
                             dict(kind="merge_size", from_size=18, to_size=14),
                             dict(kind="remove", component="card", widget="rule"))
        self.assertEqual(self.spec, before)
        self.assertEqual(trial.pages, ["main", "detail", "other"])
        image = next(op for op in trial.impacts if op["kind"] == "image")
        self.assertEqual(image["pages"], ["main", "detail"])
        self.assertEqual(len(image["paths"]), 4)
        self.assertEqual((image["width"], image["height"]), (5, 3))
        self.assertEqual(trial.spec["pages"][2]["widgets"][0]["text"], "icons/base.png")
        self.assertEqual(trial.spec["project_font"], {"bpp": 2, "compress": True})
        self.assertEqual(project_font_sizes(trial.spec), [14])
        self.assertNotIn("rule", {w["id"] for w in trial.spec["components"][1]["widgets"]})
        derived = image["result_asset"]
        self.assertEqual({name for _, _, name in iter_asset_refs(trial.spec)}, {derived})
        self.assertFalse((self.images / "optimized").exists())
        with Image.open(trial.preview_resources.resolve(derived)) as converted:
            self.assertEqual(converted.getpixel((0, 0))[3], 255)
        with Image.open(trial.resources.resolve(derived)) as source:
            self.assertEqual(source.size, (5, 3))
            self.assertEqual(source.getpixel((0, 0))[3], 48)
        self.assertTrue(any("透明度" in warning for warning in trial.warnings))
        trial.publish(self.resources)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.resources.resolve(derived).read_bytes(), trial.resources.resolve(derived).read_bytes())
        trial.publish(self.resources)  # reapplying an identical derivative is a checked no-op
        trial.close()
        self.assertFalse(trial.root.exists())
        self.assertTrue(self.resources.resolve(derived).exists())
        self.assertEqual(self.spec, before)
        with self.assertRaises(ValueError):
            trial.publish(self.resources)

    def test_nested_removal_protects_references_and_all_instance_pages(self):
        card = self.spec["components"][1]
        card["widgets"].extend([
            dict(id="api", type="label", external_control=dict(properties=["text"])),
            dict(id="bound", type="label", binding={"text": "temp"}),
            dict(id="tap", type="label", events={"clicked": {"action": "hide", "target": "target"}}),
            dict(id="target", type="label"),
            dict(id="box", type="container", locked=True),
            dict(id="child", type="line", parent="box"),
            dict(id="decor", type="custom_container"),
            dict(id="btn", type="button"),
        ])
        validate_spec(self.spec)
        opts = available_trial_options(self.spec)
        candidates = {c["widget"]: c for c in opts["decorations"] if c["component"] == "card"}
        self.assertEqual(candidates["rule"]["instances"], 3)
        self.assertEqual(candidates["rule"]["pages"], ["main", "detail"])
        for wid in ("api", "bound", "tap", "target", "box", "child", "btn", "caption", "icon"):
            with self.subTest(wid=wid):
                self.assertTrue(candidates[wid]["blockers"])
                with self.assertRaisesRegex(ValueError, "受保护"):
                    self.prepare(self.resize, dict(kind="remove", component="card", widget=wid))
                self.assertFalse((self.images / "optimized").exists())
        trial = self.prepare(*(dict(kind="remove", component="card", widget=w) for w in ("rule", "decor")))
        self.assertEqual(trial.pages, ["main", "detail"])
        self.assertEqual(len(trial.impacts), 2)

    def test_gif_requires_explicit_first_frame_and_respects_both_versions(self):
        animation = self.images / "loading.gif"
        Image.new("RGB", (10, 10), "red").save(animation, save_all=True,
                                               append_images=[Image.new("RGB", (10, 10), "blue")], duration=250)
        for version in ("8", "9"):
            self.spec = project(version)
            self.spec["pages"][2]["widgets"].append(dict(id="loading", type="image", asset="loading.gif"))
            op = dict(kind="image", asset="loading.gif", width=4)
            with self.assertRaisesRegex(ValueError, "首帧"):
                self.prepare(op)
            trial = self.prepare(dict(op, first_frame=True))
            self.assertEqual(trial.pages, ["other"])
            derived = trial.impacts[0]["result_asset"]
            self.assertTrue(derived.endswith(".png"))
            with Image.open(trial.resources.resolve(derived)) as image:
                self.assertEqual(image.size, (4, 4))
                self.assertEqual(image.convert("RGB").getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(self.spec["pages"][2]["widgets"][-1]["asset"], "loading.gif")
            self.assertFalse((self.images / "optimized").exists())

    def test_format_only_uses_preview_pixels_and_leaves_original_asset_for_export(self):
        original = self.source.read_bytes()
        for fmt in ("I4", "L8", "A8", "RGB565", "RGB565A8", "auto"):
            trial = self.prepare(dict(kind="image", asset="icons/base.png", format=fmt))
            self.assertEqual(trial.resources.resolve("icons/base.png").read_bytes(), original)
            self.assertEqual(trial.original_preview_resources.resolve("icons/base.png").read_bytes(), original)
            with Image.open(trial.preview_resources.resolve("icons/base.png")) as image:
                pixel = image.convert("RGBA").getpixel((0, 0))
                if fmt == "A8":
                    self.assertEqual(pixel, (0, 0, 0, 48))
                elif fmt == "L8":
                    self.assertEqual(pixel[0], pixel[1])
                    self.assertEqual(pixel[3], 255)
                elif fmt != "I4":
                    self.assertEqual(pixel, (132, 154, 255, 255 if fmt == "RGB565" else 48))
            trial.publish(self.resources)
            self.assertEqual(self.source.read_bytes(), original)
            self.assertFalse((self.images / "optimized").exists())

    def test_v8_format_and_color_depth(self):
        self.spec = project("8")
        with self.assertRaisesRegex(ValueError, "LV_COLOR_DEPTH"):
            self.prepare(self.resize)
        for depth, expected in ((16, "RGB565A8"), (32, "ARGB8888")):
            trial = self.prepare(dict(kind="image", asset="icons/base.png", height=3), depth=depth)
            self.assertEqual(trial.impacts[0]["format"], expected)
            self.assertNotIn("image_formats", trial.spec)

    def test_half_pixel_resize_matches_the_ui_and_preserves_luminance_mask(self):
        Image.new("RGB", (8, 4), "#404040").save(self.source)
        trial = self.prepare(dict(self.resize, format="A8"))
        image = trial.impacts[0]
        self.assertEqual((image["width"], image["height"]), (5, 3))
        with Image.open(trial.preview_resources.resolve(image["result_asset"])) as value:
            self.assertEqual(value.getpixel((0, 0)), (0, 0, 0, 64))

    def test_unchanged_image_is_quantized_once_for_both_sides(self):
        self.spec["image_format"] = "I4"
        with patch.object(resource_trial_images, "_preview_bitmap", wraps=resource_trial_images._preview_bitmap) as encode:
            trial = self.prepare(dict(kind="font", bpp=1))
        self.assertEqual(encode.call_count, 1)
        before = trial.original_preview_resources.resolve("icons/base.png")
        after = trial.preview_resources.resolve("icons/base.png")
        self.assertEqual(before.read_bytes(), after.read_bytes())
        self.assertNotEqual(before, after)

    def test_preserve_runtime_glyphs_and_merge_all_style_shapes(self):
        self.spec["project_font"] = dict(characters="0-9温度")
        self.spec["screen"]["font_size"] = 18
        self.spec["pages"][2]["widgets"].append(dict(
            type="spangroup", id="spans", spans=[dict(text="分", font_size=18)],
            styles=[dict(state="pressed", props=dict(font_size=18))]))
        font = self.root / "project/fonts/alt.ttf"
        font.parent.mkdir()
        font.write_bytes(b"immutable test source")
        self.spec["project_fonts"] = [dict(id="alt", source="fonts/alt.ttf", characters="0-9")]
        self.spec["components"][1]["widgets"][0]["style"]["font_id"] = "alt"
        trial = self.prepare(dict(kind="merge_size", from_size=18, to_size=14),
                             dict(kind="font", font_id="alt", bpp=1))
        self.assertEqual(trial.spec["project_fonts"][0], dict(self.spec["project_fonts"][0], bpp=1))
        self.assertEqual(trial.spec["project_font"]["characters"], "0-9温度")
        self.assertEqual(project_font_sizes(trial.spec), [14])
        self.assertIn("screen.font_size", trial.impacts[0]["paths"])
        self.assertEqual(trial.impacts[1]["pages"], ["main", "detail"])
        self.assertTrue(any("字符范围" in warning for warning in trial.warnings))
        self.assertEqual(trial.preview_resources.font_path("fonts/alt.ttf").read_bytes(), font.read_bytes())
        font.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "已改变"):
            trial.publish(self.resources)

    def test_density_source_and_original_names_are_handled_independently(self):
        self.spec["display_target"] = dict(width=640, height=480)
        self.spec["image_variants"] = {"icons/base.png": {"2": "icons/dense.png"}}
        self.spec["image_formats"] = {"icons/dense.png": "I4"}
        Image.new("RGB", (20, 12)).save(self.images / "icons/dense.png")
        trial = self.prepare(dict(kind="image", asset="icons/dense.png", height=6))
        derived = trial.impacts[0]["result_asset"]
        self.assertEqual(trial.pages, ["main", "detail"])
        self.assertEqual(trial.spec["image_variants"]["icons/base.png"]["2"], derived)
        self.assertEqual(trial.spec["image_formats"], {derived: "I4"})
        self.assertEqual(project_for_display(trial.spec)["components"][1]["widgets"][2]["asset"], derived)

    def test_stale_sources_and_conflicts_never_publish_partial_results(self):
        self.spec["pages"][2]["widgets"].append(dict(id="photo", type="image", asset="photo.png"))
        Image.new("RGB", (16, 12)).save(self.images / "photo.png")
        trial = self.prepare(self.resize, dict(kind="image", asset="photo.png", width=4))
        first, second = [self.images / item["result_asset"] for item in trial.impacts]
        second.parent.mkdir(parents=True)
        second.write_bytes(b"manual work")
        with self.assertRaisesRegex(ValueError, "已存在"):
            trial.publish(self.resources)
        self.assertFalse(first.exists())
        self.assertEqual(second.read_bytes(), b"manual work")
        with self.assertRaisesRegex(ValueError, "已过期"):
            trial.publish(ProjectAssets(self.images, bundled_dir=None))
        self.source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "已改变"):
            trial.publish(self.resources)
        self.assertFalse(first.exists())

    def test_second_write_failure_rolls_back_first_derivative(self):
        self.spec["pages"][2]["widgets"].append(dict(id="photo", type="image", asset="photo.png"))
        Image.new("RGB", (16, 12)).save(self.images / "photo.png")
        before = {p: p.read_bytes() for p in self.images.rglob("*") if p.is_file()}
        trial = self.prepare(self.resize, dict(kind="image", asset="photo.png", width=4))
        apply = publication._apply

        def fail_second(journal, entry, index, registry):
            if index == 1:
                raise OSError("publication interrupted")
            apply(journal, entry, index, registry)

        with patch.object(publication, "_apply", fail_second), self.assertRaisesRegex(OSError, "interrupted"):
            trial.publish(self.resources)
        self.assertEqual({p: p.read_bytes() for p in self.images.rglob("*") if p.is_file()}, before)
        trial.publish(self.resources)
        for op in trial.impacts:
            self.assertTrue(self.resources.resolve(op["result_asset"]).is_file())

    def test_reject_non_references_invalid_fields_and_ambiguous_batches(self):
        for op in (dict(self.resize, asset="../outside.png"), dict(self.resize, asset="unknown.png"),
                   dict(self.resize, width=True), dict(self.resize, width=1000), dict(self.resize, output="u.png"),
                   dict(self.resize, width=10, format="ARGB8888"),
                   dict(kind="font", characters="A-Z"), dict(kind="font", bpp=True),
                   dict(kind="merge_size", from_size=18, to_size=12)):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.prepare(op)
        with self.assertRaises(ValueError):
            self.prepare(self.resize, self.resize)
        self.assertFalse((self.images / "optimized").exists())
