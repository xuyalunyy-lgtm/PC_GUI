from pathlib import Path
import tempfile
import unittest

from lvgl_assets import Image, convert_image_to_lvgl, image_symbol


@unittest.skipIf(Image is None, "Pillow is optional")
class LvglAssetTests(unittest.TestCase):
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
