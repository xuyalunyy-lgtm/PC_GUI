import unittest

from ui_productivity import lvgl_code, validate_spec


class LvglStyleTests(unittest.TestCase):

    def test_container_splits_visual_frame_from_layout_host(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "panel", "type": "container", "x": 10, "y": 12, "width": 160, "height": 80,
                 "style": {"bg_color": "#FFFFFF", "pad_all": 12}},
                {"id": "child", "type": "button", "parent": "panel", "x": 20, "y": 8, "width": 120, "height": 36},
            ],
        }
        _, source = lvgl_code(spec, live_preview=True)
        self.assertIn("lv_obj_t *panel__visual = lv_obj_create(page);", source)
        self.assertIn("panel = lv_obj_create(page);", source)
        self.assertIn("lv_obj_remove_style_all(panel);", source)
        self.assertIn("child = lv_button_create(panel);", source)
        self.assertIn('ui_live_register("panel__visual", panel__visual);', source)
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
        self.assertIn("lv_obj_add_style(volume, &ui_style_0, LV_PART_MAIN);", source)
        self.assertIn("static lv_style_t ui_style_0;", source)
        self.assertNotIn("ui_live_register", source)
        self.assertNotIn("ui_apply_project_font", source)

    def test_shared_styles_are_pooled_and_live_preview_is_opt_in(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 160, "height": 80},
            "widgets": [
                {"id": "one", "type": "button", "x": 0, "y": 0, "width": 40, "height": 20, "style": {"bg_color": "#3478C9", "radius": 8}},
                {"id": "two", "type": "button", "x": 50, "y": 0, "width": 40, "height": 20, "style": {"bg_color": "#3478C9", "radius": 8}},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertEqual(source.count("static lv_style_t ui_style_0;"), 1)
        self.assertNotIn("ui_style_1", source)
        self.assertNotIn("ui_live_register", source)
        _, live = lvgl_code(spec, live_preview=True)
        self.assertIn('ui_live_register("one", one);', live)
        _, with_font = lvgl_code(spec, font_header="ui_project_font.h")
        self.assertIn("lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);", with_font)
        self.assertNotIn("ui_apply_project_font", with_font)

    def test_generates_per_widget_font_size(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "title", "type": "label", "text": "Hi", "style": {"font_size": 20}},
                {"id": "body", "type": "label", "text": "Hi"},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec, font_header="ui_project_font.h")
        self.assertIn("lv_obj_set_style_text_font(title, &ui_project_font_20, LV_PART_MAIN);", source)
        self.assertIn("lv_obj_set_style_text_font(body, &ui_project_font, LV_PART_MAIN);", source)
        self.assertNotIn("lv_obj_set_style_text_font(body, &ui_project_font_20", source)
        self.assertIn("lv_obj_set_style_text_font(page, &ui_project_font, LV_PART_MAIN);", source)

    def test_tabview_children_get_project_font(self) -> None:
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "tabs", "type": "tabview", "x": 0, "y": 0, "width": 160, "height": 120},
                {"id": "tab_body", "type": "label", "parent": "tabs", "text": "标签页子控件", "x": 10, "y": 36, "width": 140, "height": 22},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec, font_header="ui_project_font.h")
        self.assertIn("lv_obj_set_style_text_font(tab_body, &ui_project_font, LV_PART_MAIN);", source)
        self.assertIn("lv_obj_set_style_text_font(tabs, &ui_project_font, LV_PART_MAIN);", source)

    def test_rejects_invalid_font_size(self):
        with self.assertRaisesRegex(ValueError, "font_size"):
            validate_spec({"page": "main", "framework": "lvgl", "widgets": [{"id": "title", "type": "label", "style": {"font_size": 3}}]})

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

    def test_generates_latin_font_family(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [{"id": "title", "type": "label", "text": "Hi", "style": {"font_family": "latin", "bg_color": "#112233"}}],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("lv_font_montserrat_14", source)
        self.assertIn("lv_color_hex(0x112233)", source)

    def test_generates_arc_center_value_and_thin_slider_defaults(self):
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "temperature", "type": "arc", "x": 10, "y": 10, "width": 100, "height": 100, "min_value": 0, "max_value": 100, "value": 72},
                {"id": "volume", "type": "slider", "x": 10, "y": 120, "width": 200, "height": 24, "min_value": 0, "max_value": 100, "value": 65},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("temperature = lv_arc_create(page);", source)
        self.assertIn("lv_arc_set_value(temperature, 72);", source)
        self.assertIn("lv_obj_t *temperature_label = lv_label_create(temperature);", source)
        self.assertIn('"72"', source)
        self.assertIn("lv_obj_center(temperature_label);", source)
        self.assertIn("lv_obj_set_style_arc_width(temperature, 6, LV_PART_INDICATOR);", source)
        self.assertIn("volume = lv_slider_create(page);", source)
        self.assertIn("LV_PART_KNOB", source)
        self.assertIn("0xFFFFFF", source)

    def test_bar_is_not_clickable(self) -> None:
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [{"id": "progress", "type": "bar", "x": 0, "y": 0, "width": 160, "height": 16, "value": 60}],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("progress = lv_bar_create(page);", source)
        self.assertIn("lv_obj_remove_flag(progress, LV_OBJ_FLAG_CLICKABLE);", source)
        self.assertNotIn("lv_slider_create", source)

    def test_c_keyword_widget_ids_are_escaped(self) -> None:
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "switch", "type": "switch", "x": 0, "y": 0, "width": 56, "height": 32},
                {"id": "input", "type": "textarea", "x": 0, "y": 0, "width": 200, "height": 36,
                 "events": {"clicked": {"action": "show", "target": "keyboard"}}},
                {"id": "keyboard", "type": "keyboard", "x": 0, "y": 40, "width": 200, "height": 120, "target": "input"},
            ],
        }
        validate_spec(spec)
        header, source = lvgl_code(spec, with_router=True, live_preview=True)
        self.assertIn("lv_obj_t *switch_widget;", header)
        self.assertNotIn("lv_obj_t *switch;", header)
        self.assertIn("static lv_obj_t *switch_widget;", source)
        self.assertIn("switch_widget = lv_switch_create(page);", source)
        self.assertIn('ui_live_register("switch", switch_widget);', source)
        self.assertIn("lv_keyboard_set_textarea(keyboard, input);", source)
        self.assertIn("lv_obj_remove_flag(keyboard, LV_OBJ_FLAG_HIDDEN);", source)

    def test_rejects_widget_ids_that_collide_after_codegen_normalization(self) -> None:
        base = {"page": "main", "framework": "lvgl", "lvgl_version": "9"}
        with self.assertRaisesRegex(ValueError, "same C identifier"):
            validate_spec({**base, "widgets": [
                {"id": "page", "type": "label"},
                {"id": "page_widget", "type": "label"},
            ]})
        with self.assertRaisesRegex(ValueError, "same C identifier"):
            validate_spec({**base, "widgets": [
                {"id": "panel", "type": "container"},
                {"id": "panel__visual", "type": "label"},
            ]})

    def test_textarea_binds_page_keyboard_without_explicit_target(self) -> None:
        spec = {
            "page": "main", "framework": "lvgl", "lvgl_version": "9",
            "widgets": [
                {"id": "keys", "type": "keyboard", "x": 0, "y": 80, "width": 200, "height": 120},
                {"id": "name", "type": "textarea", "x": 0, "y": 0, "width": 200, "height": 36},
                {"id": "note", "type": "textarea", "x": 0, "y": 40, "width": 200, "height": 36},
            ],
        }
        validate_spec(spec)
        _, source = lvgl_code(spec)
        self.assertIn("lv_obj_add_event_cb(name, ui_keyboard_bind_event, LV_EVENT_ALL, keys);", source)
        self.assertIn("lv_obj_add_event_cb(note, ui_keyboard_bind_event, LV_EVENT_ALL, keys);", source)
        self.assertIn("lv_keyboard_set_textarea(keys, name);", source)
