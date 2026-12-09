import hashlib
from io import BytesIO
import json
import os
import re
from pathlib import Path
from struct import pack
import tempfile
import unittest
from unittest.mock import patch

from infrastructure.project_assets import ProjectAssets
from infrastructure.lvgl_assets import Image, convert_image_to_lvgl, image_symbol, prepare_gif_for_lvgl
from ui_productivity import generate


@unittest.skipIf(Image is None, "Pillow is optional")
class LvglAssetTests(unittest.TestCase):
    def assert_same_animation(self, source, compact):
        with Image.open(BytesIO(source)) as old, Image.open(BytesIO(compact)) as new:
            self.assertEqual((new.size, new.n_frames, new.info.get("loop")),
                             (old.size, old.n_frames, old.info.get("loop")))
            for i in range(old.n_frames):
                old.seek(i)
                new.seek(i)
                self.assertEqual(new.info.get("duration"), old.info.get("duration"))
                self.assertEqual(new.disposal_method, old.disposal_method)
                self.assertEqual(new.convert("RGBA").tobytes(), old.convert("RGBA").tobytes(), f"frame {i}")

    def test_converts_rgba_image_to_lvgl9_c_descriptor(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "status-icon.png"
            Image.new("RGBA", (2, 1), (12, 34, 56, 255)).save(source)
            result = convert_image_to_lvgl(source, root / "assets")
            generated = result.output.read_text(encoding="utf-8")

        self.assertEqual(result.symbol, "ui_img_status_icon")
        self.assertEqual(image_symbol("status-icon.png"), result.symbol)
        self.assertIn("LV_COLOR_FORMAT_ARGB8888", generated)
        self.assertIn(".w = 2", generated)
        self.assertIn("0x38, 0x22, 0x0C, 0xFF", generated)

    def test_preserves_animated_gif_as_raw_lvgl_resource(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "spinner.gif"
            first = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
            second = Image.new("RGBA", (2, 2), (0, 0, 255, 255))
            first.save(source, save_all=True, append_images=[second], duration=80, loop=0)
            result = convert_image_to_lvgl(source, root / "assets")
            generated = result.output.read_text(encoding="utf-8")

        self.assertTrue(result.animated_gif)
        self.assertFalse(result.gif_scaled)
        self.assertEqual(result.frame_count, 2)
        self.assertIn("LV_COLOR_FORMAT_RAW", generated)
        self.assertIn(".data_size = sizeof(ui_img_spinner_map)", generated)

    def test_downscales_wide_gif_for_lvgl_decoder_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "wide.gif"
            first = Image.new("RGBA", (960, 10), (255, 0, 0, 255))
            second = Image.new("RGBA", (960, 10), (0, 0, 255, 255))
            first.save(source, save_all=True, append_images=[second], duration=80, loop=0)
            result = convert_image_to_lvgl(source, root / "assets")

        self.assertTrue(result.animated_gif)
        self.assertTrue(result.gif_scaled)
        self.assertEqual((result.width, result.height), (480, 5))

    def test_v8_animation_upgrades_static_cache_and_preserves_frame_delays(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "indicator.GIF"
            first, second = (Image.new("RGB", (8, 4), color) for color in ("red", "blue"))
            first.save(source, save_all=True, append_images=[second], duration=[30, 120], loop=2)
            static = convert_image_to_lvgl(source, root, lvgl_version="8")
            self.assertFalse(static.animated_gif)
            animated = convert_image_to_lvgl(source, root, lvgl_version="8", lvgl8_gif_playback=True)
            generated = animated.output.read_text("utf-8")
            self.assertTrue(animated.animated_gif)
            self.assertIn("const lv_img_dsc_t ui_img_indicator", generated)
            self.assertIn("LV_IMG_CF_RAW", generated)
            raw = bytes.fromhex(" ".join(re.findall(r"0x([0-9A-F]{2})", generated)))
            self.assertLess(len(raw), source.stat().st_size)
            self.assert_same_animation(source.read_bytes(), raw)
            self.assertEqual(convert_image_to_lvgl(source, root, lvgl_version="8"), static)
            self.assertIn(".cf = LV_IMG_CF_TRUE_COLOR,", static.output.read_text("utf-8"))

    def test_v8_static_cache_upgrade_only_omits_fully_opaque_alpha(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "icon.png"
            with Image.new("RGBA", (3, 1), (12, 34, 56, 255)) as image:
                for alpha in (255, 254, 0):
                    image.putpixel((1, 0), (90, 80, 70, alpha))
                    image.save(source)
                    asset = convert_image_to_lvgl(source, root, lvgl_version="8")
                    meta = asset.output.with_suffix(".meta.json")
                    meta.write_text(json.dumps({**json.loads(meta.read_bytes()), "version": 2}))
                    asset.output.write_text("old cache")
                    convert_image_to_lvgl(source, root, lvgl_version="8")
                    text = asset.output.read_text(encoding="utf-8")
                    color = "LV_IMG_CF_TRUE_COLOR" if alpha == 255 else "LV_IMG_CF_TRUE_COLOR_ALPHA"
                    self.assertIn(f".cf = {color},", text)
                    self.assertIn(f"UI_RGBA(90, 80, 70, {alpha})", text)

    def test_v8_local_palettes_preserve_playback_and_upgrade_v5_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "local.gif"
            for loop in (None, 0, 2):
                with self.subTest(loop=loop):
                    first, second = (Image.new("RGB", (4, 4), color) for color in ("red", "blue"))
                    first.save(source, save_all=True, append_images=[second], duration=[10, 100],
                               **({} if loop is None else {"loop": loop}))
                    # Relocate the first palette from the logical screen header to the first image.
                    original = bytearray(source.read_bytes())
                    size_code = original[10] & 7
                    end = 13 + (6 << size_code)
                    palette = original[13:end]
                    del original[13:end]
                    original[10] &= 0x7f
                    start = original.index(b",", 13)
                    original[start + 9] |= 0x80 | size_code
                    original[start + 10:start + 10] = palette
                    source.write_bytes(original)
                    asset = convert_image_to_lvgl(source, root, lvgl_version="8", lvgl8_gif_playback=True)
                    meta_path = asset.output.with_suffix(".meta.json")
                    meta = json.loads(meta_path.read_bytes())
                    meta_path.write_text(json.dumps({**meta, "version": 5}))
                    asset.output.write_text("stale descriptor")
                    convert_image_to_lvgl(source, root, lvgl_version="8", lvgl8_gif_playback=True)
                    raw = bytes.fromhex(" ".join(re.findall(r"0x([0-9A-F]{2})", asset.output.read_text())))
                    self.assertTrue(raw[10] & 0x80)
                    self.assert_same_animation(original, raw)
                    with Image.open(BytesIO(raw)) as decoded:
                        self.assertEqual(decoded.info.get("loop"), loop)
                        for index, duration in enumerate([10, 100]):
                            decoded.seek(index)
                            self.assertEqual(decoded.info["duration"], duration)

    def test_v8_compacts_full_frames_without_cropping_disposal_or_transparency(self):
        from infrastructure.gif_compaction import compact_gif

        w, h = 80, 48
        palette = bytes([0, 0, 0, 255, 0, 0, 0, 255, 0]) + bytes(768 - 9)
        header = b"GIF89a" + pack("<HHBBB", w, h, 0x87, 0, 0) + palette
        comment = b"!\xfe\x05\x2c\x3b\xff\x21\x00\0"
        blocks = [header, comment]
        pixels = Image.new("L", (w, h), 1)
        for i, flags in enumerate((4, 4, 4, 8, 5, 12, 4)):
            if i != 2:
                pixels.putpixel((i, 7), 2)
            blocks.append(b"!\xf9\x04" + pack("<BHB", flags, i, 1) + b"\0")
            blocks.append(b"," + pack("<HHHHB", 0, 0, w, h, 0x87) + palette)
            blocks.append(b"\x08" + pixels.tobytes("gif", "L", 8, False) + b"\0")
        source = b"".join([*blocks, b";"])
        pieces, count = compact_gif(source)
        compact = b"".join(pieces)
        self.assertEqual(count, 7)
        self.assertLess(len(compact), len(source) // 4)
        self.assertIn(comment, compact)
        self.assert_same_animation(source, compact)
        with Image.open(BytesIO(compact)) as decoded:
            for i, box in enumerate(((0, 0, w, h), (1, 7, 2, 8), (0, 0, 1, 1),
                                     *((0, 0, w, h),) * 4)):
                decoded.seek(i)
                self.assertEqual(decoded.tile[0][1], box)
        again, _ = compact_gif(compact)
        self.assertEqual(b"".join(again), compact)

    def test_v8_streamed_rows_keep_exact_layout_and_unchanged_file_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "指示灯.gif"
            with Image.new("RGB", (9, 1), (12, 34, 56)) as image:
                image.save(source, duration=80)
            raw = source.read_bytes()
            pixel = "UI_RGBA(12, 34, 56, 255)"
            for playback in (True, False):
                with self.subTest(playback=playback):
                    options = {"lvgl_version": "8", "lvgl8_gif_playback": playback}
                    asset = convert_image_to_lvgl(source, root / "assets", "indicator", **options)
                    content = asset.output.read_bytes()
                    self.assertIn(source.name.encode("utf-8"), content)
                    self.assertNotIn(b"\n", content.replace(b"\r\n", b""))
                    body = content.split(b"indicator_map[] = {\r\n", 1)[1].split(b"};", 1)[0]
                    if playback:
                        encoded = bytes.fromhex(" ".join(re.findall(r"0x([0-9A-F]{2})", body.decode("ascii"))))
                        self.assert_same_animation(raw, encoded)
                        rows = ["    " + ", ".join(f"0x{v:02X}" for v in encoded[i:i + 16]) + ","
                                for i in range(0, len(encoded), 16)]
                    else:
                        rows = ["    " + " ".join([pixel] * 8), "    " + pixel]
                    self.assertEqual(body, ("\r\n".join(rows) + "\r\n").encode("ascii"))
                    os.utime(asset.output, (1_000_000_000, 1_000_000_000))
                    mtime = asset.output.stat().st_mtime_ns
                    asset.output.with_suffix(".meta.json").unlink()  # Force serialization despite identical content.
                    convert_image_to_lvgl(source, asset.output.parent, "indicator", **options)
                    self.assertEqual(asset.output.stat().st_mtime_ns, mtime)

    def test_interrupted_gif_serialization_preserves_previous_output_and_can_retry(self):
        def interrupted_rows(data):
            yield "    0x00,\n"
            raise OSError("interrupted write")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "icon.gif"
            assets = root / "assets"
            options = {"lvgl_version": "8", "lvgl8_gif_playback": True}
            with Image.new("RGB", (4, 4), "red") as image:
                image.save(source)
            convert_image_to_lvgl(source, assets, **options)
            before = {p.name: p.read_bytes() for p in assets.iterdir()}
            with Image.new("RGB", (4, 4), "blue") as image:
                image.save(source)
            with patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}), patch("infrastructure.lvgl_assets._hex_rows", interrupted_rows), self.assertRaisesRegex(OSError, "interrupted"):
                convert_image_to_lvgl(source, assets, **options)
            self.assertEqual({p.name: p.read_bytes() for p in assets.iterdir()}, before)
            rebuilt = convert_image_to_lvgl(source, assets, **options)
            self.assertNotEqual(rebuilt.output.read_bytes(), before[rebuilt.output.name])

    def assert_gif_descriptor(self, descriptor, symbol, size, color):
        generated = descriptor.read_text(encoding="utf-8")
        data = generated.split(f"{symbol}_map[] = {{", 1)[1].split("};", 1)[0]
        raw = bytes(int(value, 16) for value in re.findall(r"0x([0-9A-F]{2})", data))
        self.assertIn(f"const lv_image_dsc_t {symbol} = {{", generated)
        self.assertIn(".cf = LV_COLOR_FORMAT_RAW", generated)
        self.assertIn(f".data_size = sizeof({symbol}_map)", generated)
        self.assertIn(f".data = {symbol}_map", generated)
        with Image.open(BytesIO(raw)) as decoded:
            self.assertEqual(decoded.format, "GIF")
            self.assertEqual(decoded.size, size)
            self.assertEqual(decoded.n_frames, 1)
            self.assertEqual(decoded.convert("RGB").getpixel((size[0] // 2, size[1] // 2)), color)
        return raw

    def test_generators_bind_decodable_single_frame_gif_for_page_and_component(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = root / "images"
            images.mkdir()
            source = images / "badge.GIF"
            color = (12, 34, 56)
            with Image.new("RGB", (12, 8), color) as image:
                image.save(source, duration=80)
            original = source.read_bytes()
            resources = ProjectAssets(images, bundled_dir=None, legacy_dir=None)
            widget = {"type": "image", "asset": source.name, "width": 12, "height": 8}
            project = {
                "project": "single_gif", "framework": "lvgl", "lvgl_version": "9",
                "screen": {"width": 80, "height": 60}, "initial_page": "home",
                "pages": [{"name": "home", "widgets": [
                    {**widget, "id": "hero"},
                    {"id": "panel", "type": "component", "component": "card", "width": 20, "height": 20},
                ]}],
                "components": [{"name": "card", "width": 20, "height": 20,
                                "widgets": [{**widget, "id": "indicator"}]}],
            }
            for version in (1, 2, 3, 4):
                with self.subTest(version=version):
                    out = root / str(version)
                    generate(project, out, resources=resources, generator_api_version=version)
                    page = "page_home.c" if version == 1 else "ui_page_home.c"
                    component = "comp_card.c" if version == 1 else "ui_component_card.c"
                    assets = out / "dependencies" / "lvgl_assets"
                    raw = self.assert_gif_descriptor(assets / "ui_img_badge.c", "ui_img_badge", (12, 8), color)
                    self.assertEqual(raw, original)
                    self.assertEqual(raw, prepare_gif_for_lvgl(original))
                    self.assertEqual((out / "dependencies" / "images" / source.name).read_bytes(), original)
                    meta = json.loads((assets / "ui_img_badge.meta.json").read_text(encoding="utf-8"))
                    self.assertEqual(meta["frame_count"], 1)
                    self.assertFalse(meta["animated_gif"])
                    self.assertFalse(meta["gif_scaled"])
                    for c_file in (out / "pages" / page, out / "components" / component):
                        generated = c_file.read_text(encoding="utf-8")
                        self.assertIn(" = lv_gif_create(", generated)
                        self.assertRegex(generated, r"lv_gif_set_src\([^,]+, &ui_img_badge\);")

    def test_wide_single_frame_gif_is_scaled_only_for_lvgl9(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "wide.gif"
            color = (12, 34, 56)
            with Image.new("RGB", (960, 10), color) as image:
                image.save(source, duration=90)
            result = convert_image_to_lvgl(source, root / "lvgl9")
            self.assertEqual((result.width, result.height), (480, 5))
            self.assertEqual(result.frame_count, 1)
            self.assertFalse(result.animated_gif)
            self.assertTrue(result.gif_scaled)
            raw = self.assert_gif_descriptor(result.output, result.symbol, (480, 5), color)
            with Image.open(BytesIO(raw)) as decoded:
                self.assertEqual(decoded.info["duration"], 90)

            static = convert_image_to_lvgl(source, root / "lvgl8", lvgl_version="8")
            self.assertEqual((static.width, static.height, static.frame_count), (960, 10, 1))
            self.assertFalse(static.animated_gif)
            self.assertFalse(static.gif_scaled)
            generated = static.output.read_text(encoding="utf-8")
            self.assertIn(".cf = LV_IMG_CF_TRUE_COLOR,", generated)
            data = generated.split(f"{static.symbol}_map[] = {{", 1)[1].split("};", 1)[0]
            self.assertEqual(re.findall(r"UI_RGBA\(([^)]+)\)", data), ["12, 34, 56, 255"] * 9600)

    def test_replaces_legacy_single_frame_argb_cache_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "badge.gif"
            png = source.with_suffix(".png")
            with Image.new("RGB", (2, 1), (12, 34, 56)) as image:
                image.save(png)
                image.save(source)
            old = convert_image_to_lvgl(png, root / "assets")
            meta_path = old.output.with_suffix(".meta.json")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta.update(version=2, source_hash=hashlib.sha256(source.read_bytes()).hexdigest())
            meta_path.write_text(json.dumps(meta, sort_keys=True) + "\n", encoding="utf-8")
            legacy_c = old.output.read_text(encoding="utf-8").replace(png.name, source.name, 1)
            self.assertIn("LV_COLOR_FORMAT_ARGB8888", legacy_c)
            old.output.write_text(legacy_c, encoding="utf-8")

            rebuilt = convert_image_to_lvgl(source, old.output.parent)
            self.assertEqual(rebuilt.output, old.output)
            self.assert_gif_descriptor(rebuilt.output, rebuilt.symbol, (2, 1), (12, 34, 56))
            upgraded = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertGreater(upgraded["version"], meta["version"])
            self.assertEqual(upgraded["frame_count"], 1)
            self.assertFalse(upgraded["animated_gif"])
            self.assertEqual(convert_image_to_lvgl(source, old.output.parent), rebuilt)

    def test_rejects_renamed_images_even_with_legacy_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with Image.new("RGB", (2, 1), "red") as image:
                for original_suffix, wrong_suffix in ((".png", ".gif"), (".gif", ".png"), (".png", ".jpeg")):
                    with self.subTest(original=original_suffix, renamed=wrong_suffix):
                        original = root / f"badge{original_suffix}"
                        image.save(original)
                        wrong = original.with_suffix(wrong_suffix)
                        wrong.write_bytes(original.read_bytes())
                        for lvgl_version in ("8", "9"):
                            assets = root / lvgl_version
                            convert_image_to_lvgl(original, assets, lvgl_version=lvgl_version)
                            with self.assertRaisesRegex(ValueError, "图片格式与文件扩展名不匹配"):
                                convert_image_to_lvgl(wrong, assets, lvgl_version=lvgl_version)

    def test_rejects_missing_empty_and_truncated_gifs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "badge.gif"
            assets = root / "assets"
            with self.assertRaises(FileNotFoundError):
                convert_image_to_lvgl(source, assets)
            with Image.new("RGB", (2, 1), "red") as image:
                image.save(source)
            complete = source.read_bytes()
            for broken in (b"", complete[:10], complete[:-1], complete[:-2] + b"\x01;", complete[:13] + b";"):
                with self.subTest(broken=broken):
                    source.write_bytes(broken)
                    with self.assertRaises(ValueError):
                        convert_image_to_lvgl(source, assets)
                    with self.assertRaises(ValueError):
                        prepare_gif_for_lvgl(broken)
                    self.assertFalse(assets.exists())
