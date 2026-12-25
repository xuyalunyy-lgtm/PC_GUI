"""Text reaches the font LVGL should draw it with, in generator API v2 and v4.

Framed containers, component instances, widgets the LVGL 9 default theme gives
LV_FONT_DEFAULT (tabview, tileview, keyboard) and dropdown lists, which LVGL
creates on the screen.  The emitted calls were checked against LVGL 9.5 and
8.4 with a tracing harness; these tests keep the emitted code in that shape.
"""
from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from domain.project import project_font_sizes
from infrastructure.font_subset import font_text_by_size
from ui_productivity import generate

# (label, extra spec keys, generate() options, C expression of a page widget)
V2 = ("v2", {}, {}, "page->{}")
V2_LVGL8 = ("v2 LVGL 8.4", {"lvgl_version": "8", "lvgl_release": "8.4.0"}, {}, "page->{}")
V4 = ("v4", {}, {"generator_api_version": 4}, "page->widgets.{}")
GENERATORS = (V2, V2_LVGL8, V4)


def _project(*widgets: dict, components: list[dict] | None = None, **extra) -> dict:
    return {
        "project": "fonts12", "framework": "lvgl", "lvgl_version": "9", "lvgl_release": "9.5.0",
        "screen": {"width": 320, "height": 240}, "initial_page": "main",
        "pages": [{"name": "main", "widgets": list(widgets)}],
        "components": components or [],
        **extra,
    }


def _generate(spec: dict, **options) -> dict[str, str]:
    """Generated UI sources (fonts excluded) by relative path."""
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
        out = Path(tmp)
        generate(spec, out, **options)
        return {path.relative_to(out).as_posix(): path.read_text(encoding="utf-8")
                for path in out.rglob("*.[ch]") if "dependencies" not in path.parts}


def _attached(source: str, styles_c: str, obj: str) -> str:
    """Property tables of the const styles attached to ``obj``'s main part."""
    tables = dict(re.findall(r"lv_style_const_prop_t ui_style_(\w+)_props\[\] = \{(.*?)\};", styles_c, re.S))
    keys = re.findall(rf"lv_obj_add_style\({re.escape(obj)}, &ui_style_(\w+), LV_PART_MAIN\);", source)
    return "\n".join(tables[key] for key in keys)


def _inherit(obj: str) -> str:
    return f"ui_font_follow_parent({obj});"


def _list_font(obj: str) -> str:
    return f"lv_obj_add_event_cb({obj}, ui_dropdown_list_font, LV_EVENT_READY, NULL);"


FRAMED = {"id": "box", "type": "container", "x": 0, "y": 0, "width": 200, "height": 100,
          "style": {"font_size": 20, "text_color": "#C00000", "text_letter_space": 3,
                    "bg_color": "#E0F0FF", "border_width": 2}}
CHILD = {"id": "caption", "type": "label", "parent": "box", "text": "容器子", "x": 2, "y": 2, "width": 120, "height": 26}


class FramedContainerTextTests(unittest.TestCase):
    """A framed container draws on its __visual sibling; its children live in the content object."""

    def test_v4_text_style_goes_to_the_content_object_and_the_look_stays_on_the_frame(self) -> None:
        files = _generate(_project(FRAMED, CHILD), generator_api_version=4)
        page, styles = files["pages/ui_page_main.c"], files["ui_styles.c"]
        content = _attached(page, styles, "page->widgets.box")
        frame = _attached(page, styles, "page->internal.box__visual")
        for prop in ("&ui_project_font_20", "LV_STYLE_TEXT_COLOR", "LV_STYLE_TEXT_LETTER_SPACE"):
            self.assertIn(prop, content)
            self.assertNotIn(prop, frame)
        self.assertIn("LV_STYLE_BG_COLOR", frame)
        self.assertIn("LV_STYLE_BORDER_WIDTH", frame)
        self.assertNotIn("LV_STYLE_BG_COLOR", content)

    def test_v4_component_frames_pass_text_style_to_their_children(self) -> None:
        card = {"name": "card", "width": 200, "height": 100, "widgets": [FRAMED, CHILD]}
        files = _generate(_project({"id": "c1", "type": "component", "component": "card", "x": 0, "y": 0},
                                   components=[card]), generator_api_version=4)
        component = files["components/ui_component_card.c"]
        content = _attached(component, files["ui_styles.c"], "comp->widgets.box")
        self.assertIn("&ui_project_font_20", content)
        self.assertNotIn("&ui_project_font_20", _attached(component, files["ui_styles.c"], "comp->internal.box__visual"))

    def test_v4_text_color_tokens_follow_the_text(self) -> None:
        box = {**FRAMED, "style": {"text_color": "$ink", "bg_color": "$paper", "border_width": 2}}
        spec = _project(box, CHILD, design_tokens={"ink": "#111111", "paper": "#FFFFFF"},
                        themes={"day": {"ink": "#111111", "paper": "#FFFFFF"}, "night": {"ink": "#EEEEEE", "paper": "#000000"}})
        page = _generate(spec, generator_api_version=4)["pages/ui_page_main.c"]
        self.assertIn("lv_obj_add_style(page->widgets.box, (lv_style_t *)&ui_style_token_text_color__ink", page)
        self.assertIn("lv_obj_add_style(page->internal.box__visual, (lv_style_t *)&ui_style_token_bg_color__paper", page)

    def test_v2_text_color_reaches_the_content_object_like_the_font(self) -> None:
        for label, extra, options, _ in (V2, V2_LVGL8):
            with self.subTest(label):
                files = _generate(_project(FRAMED, CHILD, **extra), **options)
                page = files["pages/ui_page_main.c"].replace("(lv_style_t *)", "")
                # v2 pools the colour like v4 (codegen.framed): on the content object, not the frame.
                content = _attached(page, files["ui_styles.c"], "page->box")
                self.assertIn("LV_STYLE_TEXT_COLOR", content)
                self.assertIn("LV_COLOR_MAKE(0xC0, 0x00, 0x00)", content)
                self.assertNotIn("LV_STYLE_TEXT_COLOR", _attached(page, files["ui_styles.c"], "page->box__visual"))
                self.assertIn("lv_obj_set_style_text_font(page->box, &ui_project_font_20, LV_PART_MAIN);", page)


class ComponentInstanceFontTests(unittest.TestCase):
    CARD = {"name": "card", "width": 120, "height": 60, "widgets": [
        {"id": "caption", "type": "label", "text": "卡片", "x": 0, "y": 0, "width": 100, "height": 30}]}

    def test_v4_instance_font_replaces_the_component_default(self) -> None:
        sized = {"id": "big", "type": "component", "component": "card", "x": 0, "y": 0, "style": {"font_size": 20}}
        pressed = {"id": "touch", "type": "component", "component": "card", "x": 0, "y": 70,
                   "styles": [{"part": "main", "state": "pressed", "props": {"font_size": 24}}]}
        files = _generate(_project(sized, pressed, components=[self.CARD]), generator_api_version=4)
        page = files["pages/ui_page_main.c"]
        # Firmware-created instances still get the project font from the component itself.
        self.assertIn("lv_obj_set_style_text_font(comp->root, &ui_project_font, LV_PART_MAIN);",
                      files["components/ui_component_card.c"])
        # The root's local default font would outrank the instance's pooled one.
        self.assertIn("&ui_project_font_20", _attached(page, files["ui_styles.c"], "page->widgets.big"))
        remove = "lv_obj_remove_local_style_prop(page->widgets.{}, LV_STYLE_TEXT_FONT, LV_PART_MAIN);"
        self.assertIn(remove.format("big"), page)
        # A pressed-state font already outranks the default-state local font.
        self.assertNotIn(remove.format("touch"), page)


class ThemeFontWidgetTests(unittest.TestCase):
    """The LVGL 9 default theme gives tabview, tileview and keyboard LV_FONT_DEFAULT."""

    WIDGETS = (
        {"id": "tabs", "type": "tabview", "text": "概览\n参数", "x": 0, "y": 0, "width": 200, "height": 100},
        {"id": "tiles", "type": "tileview", "x": 0, "y": 100, "width": 100, "height": 60},
        {"id": "sized", "type": "tabview", "text": "日志", "x": 100, "y": 100, "width": 100, "height": 60,
         "style": {"font_size": 18}},
        {"id": "entry", "type": "textarea", "x": 200, "y": 0, "width": 100, "height": 40},
        {"id": "keys", "type": "keyboard", "target": "entry", "x": 0, "y": 160, "width": 320, "height": 80},
    )

    def test_widgets_follow_the_font_their_parent_passes_on(self) -> None:
        for label, extra, options, access in (V2, V4):
            with self.subTest(label):
                page = _generate(_project(*self.WIDGETS, **extra), **options)["pages/ui_page_main.c"]
                for wid in ("tabs", "tiles", "keys"):
                    self.assertIn(_inherit(access.format(wid)), page)
                # A font of its own already replaces the theme's.
                self.assertNotIn(_inherit(access.format("sized")), page)
                self.assertEqual(page.count("static void ui_font_follow_parent(lv_obj_t *obj)"), 1)

    def test_lvgl8_widgets_inherit_without_help(self) -> None:
        # The 8.4 theme sets no font on them; a copy would stop them following later changes.
        label, extra, options, access = V2_LVGL8
        page = _generate(_project(*self.WIDGETS, **extra), **options)["pages/ui_page_main.c"]
        self.assertNotIn("ui_font_follow", page)

    def test_component_widgets_take_the_component_font(self) -> None:
        panel = {"name": "panel", "width": 200, "height": 100, "widgets": [self.WIDGETS[0]]}
        spec = _project({"id": "p1", "type": "component", "component": "panel", "x": 0, "y": 0}, components=[panel])
        self.assertIn(_inherit("tabs"), _generate(spec)["components/ui_component_panel.c"])
        self.assertIn(_inherit("comp->widgets.tabs"),
                      _generate(spec, generator_api_version=4)["components/ui_component_panel.c"])

    def test_without_project_fonts_the_theme_font_stays(self) -> None:
        spec = _project(*self.WIDGETS)
        del spec["lvgl_release"]
        for label, options in (("v2", {}), ("v4", {"generator_api_version": 4})):
            with self.subTest(label):
                page = _generate(spec, **options)["pages/ui_page_main.c"]
                self.assertNotIn("ui_font_follow", page)


class DropdownListFontTests(unittest.TestCase):
    """LVGL creates the open list on the screen, so it inherits nothing from the dropdown."""

    WIDGETS = (
        {"id": "sized", "type": "dropdown", "text": "甲\n乙", "x": 0, "y": 0, "width": 100, "height": 40,
         "style": {"font_size": 20}},
        {"id": "pressed", "type": "dropdown", "text": "庚\n辛", "x": 0, "y": 50, "width": 100, "height": 40,
         "styles": [{"part": "main", "state": "pressed", "props": {"font_size": 24}}]},
        {"id": "plain", "type": "dropdown", "text": "壹\n贰", "x": 0, "y": 100, "width": 100, "height": 40},
    )

    def test_every_generator_copies_the_dropdown_font_after_its_styles(self) -> None:
        for label, extra, options, access in GENERATORS:
            with self.subTest(label):
                page = _generate(_project(*self.WIDGETS, **extra), **options)["pages/ui_page_main.c"]
                for wid in ("sized", "pressed", "plain"):
                    self.assertIn(_list_font(access.format(wid)), page)
                self.assertNotIn("lv_obj_set_style_text_font(lv_dropdown_get_list(", page)
                self.assertEqual(page.count("static void ui_dropdown_list_font(lv_event_t *e)"), 1)
                sized = access.format("sized")
                own_font = page.index(f"lv_obj_add_style({sized}" if label == "v4" else
                                      f"lv_obj_set_style_text_font({sized}, &ui_project_font_20")
                self.assertLess(own_font, page.index(_list_font(sized)))

    def test_component_dropdowns_copy_their_font(self) -> None:
        card = {"name": "card", "width": 120, "height": 60, "widgets": [self.WIDGETS[0]]}
        spec = _project({"id": "c1", "type": "component", "component": "card", "x": 0, "y": 0}, components=[card])
        self.assertIn(_list_font("sized"), _generate(spec)["components/ui_component_card.c"])
        self.assertIn(_list_font("comp->widgets.sized"),
                      _generate(spec, generator_api_version=4)["components/ui_component_card.c"])

    def test_without_project_fonts_only_a_dropdown_font_is_copied(self) -> None:
        spec = _project(*self.WIDGETS)
        del spec["lvgl_release"]
        for label, options, access in (("v2", {}, "page->{}"), ("v4", {"generator_api_version": 4}, "page->widgets.{}")):
            with self.subTest(label):
                page = _generate(spec, **options)["pages/ui_page_main.c"]
                self.assertIn(_list_font(access.format("sized")), page)
                self.assertNotIn(_list_font(access.format("plain")), page)


class SubsetCoverageTests(unittest.TestCase):
    """font_text_by_size must hold the text at the sizes the code above now draws it with."""

    def test_lists_and_theme_styled_widgets_are_covered_at_their_new_sizes(self) -> None:
        box = {"id": "box", "type": "container", "x": 0, "y": 0, "width": 300, "height": 200,
               "style": {"font_size": 24, "border_width": 2}}
        spec = _project(
            box,
            {"id": "tabs", "type": "tabview", "parent": "box", "text": "概览", "x": 0, "y": 0, "width": 200, "height": 100},
            {"id": "inside", "type": "label", "parent": "tabs", "text": "页内", "x": 0, "y": 0, "width": 60, "height": 30},
            {"id": "tiles", "type": "tileview", "parent": "box", "x": 0, "y": 100, "width": 100, "height": 60},
            {"id": "tile_text", "type": "label", "parent": "tiles", "text": "平铺", "x": 0, "y": 0, "width": 60, "height": 30},
            {"id": "pick", "type": "dropdown", "text": "甲\n乙", "x": 0, "y": 200, "width": 100, "height": 40,
             "style": {"font_size": 20}},
            {"id": "nested", "type": "dropdown", "parent": "box", "text": "丙\n丁", "x": 200, "y": 0, "width": 90, "height": 40},
        )
        sets = {size: set(text) for size, text in font_text_by_size(spec, project_font_sizes(spec)).items()}
        self.assertLessEqual(set("概览页内平铺丙丁"), sets[24])  # under the 24px container
        self.assertLessEqual(set("甲乙"), sets[20])  # the open list uses the dropdown's own font


if __name__ == "__main__":
    unittest.main()
