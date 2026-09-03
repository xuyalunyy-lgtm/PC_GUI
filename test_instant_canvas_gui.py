#!/usr/bin/env python3
"""GUI flow: property edits update instant canvas without LVGL builds."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import tkinter as tk

from canvas_bridge import CanvasState
from run_pipeline import RunStage
from ui_productivity_gui import Image, ImageTk, UiProductivityApp


ROOT = Path(__file__).resolve().parent


class InstantCanvasGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root_available = True
        try:
            root = tk.Tk()
            root.withdraw()
            root.destroy()
        except tk.TclError:
            cls.root_available = False

    def setUp(self) -> None:
        if not self.root_available:
            self.skipTest("Tk not available")
        # Avoid launching Edge during unit tests.
        with mock.patch("ui_productivity_gui.WebView2Host") as host_cls:
            host = host_cls.return_value
            host.available = True
            host.last_error = ""
            host.initialize.return_value = True
            host.post_json = mock.Mock()
            host.set_asset_root = mock.Mock()
            host.destroy = mock.Mock()
            self.app = UiProductivityApp()
            self.app.withdraw()
            # Cancel deferred host init / pipeline timers that are irrelevant here.
            for job_name in ("_pipeline_event_job",):
                job = getattr(self.app, job_name, None)
                if job is not None:
                    try:
                        self.app.after_cancel(job)
                    except tk.TclError:
                        pass
            self.app._canvas_host = host
            self.app._canvas_bridge.mark_ready()
            self.app._canvas_bridge.on_outbound = lambda message: host.post_json(message)

    def tearDown(self) -> None:
        try:
            self.app.destroy()
        except tk.TclError:
            pass

    def test_property_edit_does_not_start_run_controller(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        before_stage = self.app._run_controller.stage
        self.assertFalse(self.app._validation_armed)
        spec = self.app.read_spec()
        # Mutate a value and write back as the property panel would.
        page = self.app._project_page(spec)
        widgets = page.get("widgets", [])
        target = next((w for w in widgets if "value" in w), None)
        if target is None:
            target = next(w for w in widgets if w.get("type") in {"label", "button", "slider", "arc", "bar"})
            target["value"] = 12
        else:
            target["value"] = int(target.get("value") or 0) + 1
        self.app._write_project_page_widgets(spec, widgets)
        self.app._write_spec_to_editor(spec)
        self.app.render_preview(spec)
        self.assertEqual(self.app._run_controller.stage, before_stage)
        self.assertNotEqual(self.app._run_controller.stage, RunStage.BUILDING)
        self.assertIsNone(self.app._simulator_process)
        self.assertFalse(self.app._validation_armed)
        self.assertGreaterEqual(self.app._canvas_bridge.revision, 1)

    def test_waiting_lvgl_not_default_badge(self) -> None:
        self.app._set_preview_badge("ready")
        text = str(self.app.preview_state_label.cget("text"))
        self.assertNotIn("等待 LVGL", text)
        self.assertNotIn("Waiting LVGL", text)

    def test_instant_preview_draws_tk_scene(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        self.app.update_idletasks()
        items = self.app.canvas.find_withtag("widget")
        self.assertGreater(len(items), 0)
        badge = str(self.app.preview_state_label.cget("text"))
        self.assertIn("即时预览就绪", badge)
        image = self.app._render_scene_image()
        self.assertIsNotNone(image)

    def test_instant_canvas_animates_gif(self) -> None:
        if Image is None or ImageTk is None:
            self.skipTest("Pillow is not installed")
        asset = ROOT / "images" / "zz_test_preview.gif"
        asset.parent.mkdir(parents=True, exist_ok=True)
        frames = [Image.new("RGB", (8, 8), color) for color in ((255, 0, 0), (0, 0, 255), (0, 255, 0))]
        frames[0].save(asset, save_all=True, append_images=frames[1:], duration=40, loop=0, format="GIF")
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 120, "height": 80},
            "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "hero", "type": "image", "asset": asset.name, "x": 4, "y": 4, "width": 40, "height": 30},
            ]}],
        }
        try:
            self.app.current_page = "main"
            self.app._write_spec_to_editor(spec)
            self.app.render_preview(spec)
            self.app.update_idletasks()
            self.assertIn("hero", self.app._gif_items)
            item, photos, durations, index = self.app._gif_items["hero"]
            self.assertGreater(len(photos), 1)
            self.assertIn("hero", self.app._gif_jobs)
        finally:
            if asset.exists():
                asset.unlink()

    def test_webview_unavailable_keeps_tk_preview(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        self.app._show_instant_unavailable("Edge missing")
        self.app.update_idletasks()
        self.assertGreater(len(self.app.canvas.find_withtag("widget")), 0)
        badge = str(self.app.preview_state_label.cget("text"))
        self.assertNotIn("不可用", badge)
        self.assertIn("即时预览就绪", badge)

    def test_webview_init_does_not_clobber_ready_badge(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        self.app._set_preview_badge("ready")
        self.app._canvas_bridge.state = CanvasState.LOADING
        self.app._on_canvas_state(CanvasState.LOADING, "正在加载")
        badge = str(self.app.preview_state_label.cget("text"))
        self.assertIn("即时预览就绪", badge)
        self.assertNotIn("加载中", badge)

    def test_nudge_redraws_instant_canvas(self) -> None:
        dashboard = (ROOT / "examples" / "dashboard.json").read_text(encoding="utf-8")
        self.app._load_text(dashboard)
        spec = self.app.read_spec()
        page = self.app._project_page(spec)
        widgets = page.get("widgets", [])
        target = next(w for w in widgets if w.get("id") and "x" in w)
        self.app.selected_widget = str(target["id"])
        self.app.selected_ids = [str(target["id"])]
        self.app.grid_enabled.set(False)
        event = mock.Mock()
        event.keysym = "Right"
        event.state = 0
        event.widget = mock.Mock()
        event.widget.winfo_class.return_value = "Canvas"
        result = self.app._nudge_selected(event)
        self.assertEqual(result, "break")
        self.app.update_idletasks()
        updated = self.app.read_spec()
        page2 = self.app._project_page(updated)
        moved = next(w for w in page2["widgets"] if w.get("id") == target["id"])
        self.assertEqual(int(moved["x"]), int(target["x"]) + 1)
        self.assertGreater(len(self.app.canvas.find_withtag(f"widget:{target['id']}")), 0)

    def test_run_mode_toggles_switch(self) -> None:
        spec = {
            "framework": "lvgl",
            "lvgl_version": "9",
            "screen": {"width": 320, "height": 240},
            "initial_page": "basic",
            "pages": [
                {
                    "name": "basic",
                    "widgets": [
                        {"id": "enable", "type": "switch", "x": 20, "y": 40, "width": 56, "height": 28, "checked": False},
                        {"id": "volume", "type": "slider", "x": 20, "y": 80, "width": 160, "height": 20, "min_value": 0, "max_value": 100, "value": 10},
                    ],
                }
            ],
        }
        self.app.current_page = "basic"
        self.app._write_spec_to_editor(spec)
        self.app.render_preview(spec)
        self.app._set_run_mode(True)
        self.app._run_canvas_action("enable")
        updated = self.app.read_spec()
        page = next(p for p in updated["pages"] if p["name"] == "basic")
        switch = next(w for w in page["widgets"] if w["id"] == "enable")
        self.assertTrue(switch.get("checked"))
        self.app._drag_state = {"id": "volume", "mode": "run_value", "spec": self.app.read_spec(), "history_saved": True}
        event = mock.Mock()
        with mock.patch.object(self.app, "_canvas_transform", (1.0, 0.0, 0.0)):
            with mock.patch.object(self.app, "_layout_widget_size", return_value=(160.0, 20.0)):
                with mock.patch("ui_productivity_gui.widget_abs_xy", return_value=(20, 80)):
                    event.x = 20 + 80
                    event.y = 90
                    self.app._apply_run_value_at(event, commit=True)
        page2 = next(p for p in self.app.read_spec()["pages"] if p["name"] == "basic")
        slider = next(w for w in page2["widgets"] if w["id"] == "volume")
        self.assertEqual(int(slider["value"]), 50)

    def test_run_mode_navigates_gallery_next_button(self) -> None:
        gallery = (ROOT / "examples" / "lvgl_control_gallery.json").read_text(encoding="utf-8")
        self.app._load_text(gallery)
        self.app.current_page = "basic"
        self.app._set_run_mode(True)
        self.assertTrue(self.app.run_mode)
        next_btn = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "next")
        self.assertEqual(next_btn.get("events", {}).get("clicked", {}).get("page"), "input")
        self.app._run_canvas_action("next")
        self.assertEqual(self.app.current_page, "input")
        titles = [w.get("text") for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "title"]
        self.assertTrue(titles and "输入" in str(titles[0]))
        # Recursion guard: refreshing the page list in run mode must not hang.
        self.app._refresh_page_list()
        self.app.update()
        self.assertEqual(self.app.current_page, "input")
        # Simulated canvas pick over the switch on the basic page after going back.
        self.app._run_canvas_action("back")
        self.assertEqual(self.app.current_page, "basic")
        self.app.canvas.configure(width=960, height=640)
        self.app.update_idletasks()
        self.app._canvas_scale_mode = "actual"
        self.app._redraw_canvas()
        self.app.update_idletasks()
        scale, ox, oy = self.app._canvas_transform
        switch = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "enable")
        from ui_productivity import widget_abs_xy

        ax, ay = widget_abs_xy(switch, self.app._active_widgets(self.app.read_spec()))
        event = mock.Mock()
        event.x = ox + (ax + float(switch.get("width", 20)) / 2) * scale
        event.y = oy + (ay + float(switch.get("height", 20)) / 2) * scale
        # Prefer geometry when the withdrawn window reports unreliable item stacking.
        with mock.patch.object(self.app.canvas, "find_overlapping", return_value=()):
            with mock.patch.object(self.app.canvas, "find_withtag", return_value=()):
                picked = self.app._canvas_widget_at_pointer(event)
        self.assertEqual(picked, "enable")
        before = bool(switch.get("checked"))
        self.app._run_canvas_press(event, picked)
        after = next(w for w in self.app._active_widgets(self.app.read_spec()) if w.get("id") == "enable")
        self.assertNotEqual(bool(after.get("checked")), before)


if __name__ == "__main__":
    unittest.main()
