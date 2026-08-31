import unittest

from ui_productivity import lvgl_code, validate_spec


class LvglStyleTests(unittest.TestCase):
    def test_generates_lvgl9_style_slider_and_image_apis(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 80},
            "widgets": [
                {"id": "volume", "type": "slider", "x": 1, "y": 2, "width": 100, "height": 24,
                 "min_value": 0, "max_value": 10, "value": 6,
                 "style": {"bg_color": "#DDEEFF", "indicator_color": "#3478C9", "knob_color": "#FFFFFF", "radius": 0}},
                {"id": "picture", "type": "image", "asset": "logo.png", "x": 1, "y": 30, "width": 60, "height": 40,
                 "image_align": "contain"},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("lv_slider_set_range(volume, 0, 10);", source)
        self.assertIn("lv_obj_set_style_bg_color(volume, lv_color_hex(0x3478C9), LV_PART_INDICATOR);", source)
        self.assertIn("lv_image_set_inner_align(picture, LV_IMAGE_ALIGN_CONTAIN);", source)

    def test_rejects_invalid_style_color(self):
        with self.assertRaisesRegex(ValueError, "#RRGGBB"):
            validate_spec({"page": "main", "framework": "lvgl", "widgets": [{"id": "button", "type": "button", "style": {"bg_color": "blue"}}]})

    def test_generates_centered_label_for_button_text(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [{"id": "confirm", "type": "button", "text": "确认", "x": 1, "y": 2, "width": 80, "height": 32}],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("confirm = lv_button_create(page);", source)
        self.assertIn("lv_obj_t *confirm_label = lv_label_create(confirm);", source)
        self.assertIn("lv_label_set_text(confirm_label,", source)
        self.assertIn("lv_obj_center(confirm_label);", source)
