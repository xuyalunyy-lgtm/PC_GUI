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

