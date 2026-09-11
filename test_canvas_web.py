#!/usr/bin/env python3
"""Static checks for the offline canvas renderer package."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from canvas_scene import build_scene


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "canvas_web"


class CanvasWebRendererTests(unittest.TestCase):
    def test_renderer_covers_gallery_types(self) -> None:
        renderer = (WEB / "renderer.js").read_text(encoding="utf-8")
        for widget_type in (
            "slider", "bar", "switch", "arc", "checkbox", "dropdown", "roller",
            "textarea", "keyboard", "chart", "spinner", "button", "led",
        ):
            self.assertIn(widget_type, renderer)

    def test_interact_has_run_mode(self) -> None:
        interact = (WEB / "interact.js").read_text(encoding="utf-8")
        self.assertIn("run_mode", interact)
        self.assertIn("type: \"toggle\"", interact)
        self.assertIn("t === \"slider\" || t === \"arc\"", interact)
        self.assertNotIn("t === \"slider\" || t === \"bar\" || t === \"arc\"", interact)
        self.assertIn("zOrderById", interact)
        self.assertIn("snapTargets:", interact)
        self.assertIn("layoutSiblings:", interact)
        self.assertNotIn("this.collectSnapTargets(excludeIds)", interact)
        self.assertIn("if (!bucket.size) this.spatialBuckets.delete", interact)
        self.assertIn("showWidgetContextMenu", interact)
        self.assertIn("allowNodeMove: false", interact)
        self.assertIn("Do not arm a move/layout_move gesture", interact)

    def test_indicator_styles_flow_into_scene(self) -> None:
        spec = {
            "framework": "lvgl",
            "screen": {"width": 200, "height": 80},
            "pages": [{"name": "main", "widgets": [{
                "id": "vol", "type": "slider", "x": 0, "y": 0, "width": 120, "height": 20, "value": 40,
                "styles": [
                    {"part": "indicator", "props": {"bg_color": "#00aa00"}},
                    {"part": "knob", "props": {"bg_color": "#eeeeee"}},
                ],
            }]}],
        }
        scene = build_scene(spec)
        node = scene["nodes"][0]
        self.assertEqual(node["style"]["indicator_color"], "#00aa00")
        self.assertEqual(node["style"]["knob_color"], "#eeeeee")

    def test_editor_shell_exists(self) -> None:
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "editor.css").read_text(encoding="utf-8")
        js = (WEB / "editor.js").read_text(encoding="utf-8")
        renderer = (WEB / "renderer.js").read_text(encoding="utf-8")
        self.assertIn("id=\"toolbar\"", html)
        self.assertIn("editor.js", html)
        self.assertIn("automation.js", html)
        self.assertIn("id=\"stage-slot\"", html)
        self.assertIn("id=\"page-list\"", html)
        self.assertIn("id=\"widget-tree\"", html)
        self.assertIn("id=\"widget-search\"", html)
        self.assertIn("nav-section-heading", html)
        self.assertIn("nav-actions", html)
        self.assertIn('data-group="identity"', html)
        self.assertIn('data-group="geometry"', html)
        self.assertIn("prop-subgroup", html)
        self.assertIn("name=\"font_family\"", html)
        self.assertIn("name=\"bg_color\"", html)
        self.assertIn("dataset.key", renderer)
        self.assertIn("type: \"key\"", (WEB / "interact.js").read_text(encoding="utf-8"))
        self.assertIn("id=\"dsl\"", html)
        self.assertIn("side-tabs", html)
        self.assertIn("id=\"props-pane\"", html)
        self.assertIn("id=\"component-summary\"", html)
        self.assertIn("id=\"component-summary-name\"", html)
        self.assertIn("id=\"component-summary-visible\"", html)
        self.assertIn("id=\"component-summary-lock\"", html)
        self.assertIn("id=\"component-summary-copy\"", html)
        self.assertIn("id=\"component-summary-delete\"", html)
        self.assertIn("id=\"event-target-options\"", html)
        self.assertIn("id=\"event-capability-hint\"", html)
        self.assertIn('name="event_property"', html)
        self.assertIn('name="event_value"', html)
        self.assertIn('name="event_callback"', html)
        self.assertIn("id=\"btn-properties\"", html)
        self.assertIn("id=\"btn-sim\"", html)
        self.assertIn("id=\"mode-notice\"", html)
        toolbar_menu = html.split('<div class="toolbar-menu"', 1)[1].split("</div>", 1)[0]
        self.assertNotIn('id="btn-sim"', toolbar_menu)
        self.assertIn("id=\"drawer-right\"", html)
        self.assertIn(".side-panel.is-open", css)
        self.assertIn("minmax(0, 1fr)", css)
        self.assertIn("setFieldEnabled", js)
        self.assertIn("renderComponentSummary", js)
        self.assertIn("bindComponentSummary", js)
        self.assertIn("runSummaryCommand", js)
        self.assertIn("toggleSummaryProperty", js)
        self.assertIn("component-summary", css)
        self.assertIn("event_capability", js)
        self.assertIn("EVENT_LABELS", js)
        self.assertIn("eventsSupported", js)
        self.assertIn("queueEventBinding", js)
        self.assertIn("eventBindingPatch", js)
        self.assertIn("currentEventBindings", js)
        self.assertIn("setEventDependentFields", js)
        self.assertIn("选择跳转页面后将自动保存事件", js)
        self.assertIn("queueDeferredProperty", js)
        self.assertIn("DEFERRED_PROPERTY_FIELDS", js)
        self.assertIn("id=\"external-control-group\"", html)
        self.assertIn("id=\"data-point-form\"", html)
        self.assertIn("id=\"runtime-state-panel\"", html)
        self.assertIn("id=\"runtime-state-layers\"", html)
        self.assertNotIn('name="external_control"', html)
        self.assertIn('id="external-control-properties"', html)
        self.assertIn('id="external-control-api-preview"', html)
        self.assertIn('id="btn-external-control-all"', html)
        self.assertIn('id="btn-external-control-none"', html)
        self.assertIn("external_control", js)
        self.assertIn("queueExternalControlSelection", js)
        self.assertIn("data-external-control-property", js)
        self.assertIn("生成属性 API", html)
        self.assertIn("renderDataCenter", js)
        self.assertIn("renderRuntimeState", js)
        self.assertIn("reset_runtime_state", js)
        self.assertIn("id=\"runtime-data-panel\"", html)
        self.assertIn("id=\"btn-runtime-data-inject\"", html)
        self.assertIn("inject_data", js)
        self.assertIn("confirm_data_write", js)
        self.assertIn("release_data_override", js)
        self.assertIn("retry_data_write", js)
        self.assertIn("set_data_connection", js)
        self.assertIn("runtime-data-panel", css)
        self.assertIn("binding_priority_counts", js)
        self.assertIn("data-point-row", css)
        self.assertIn("BLUR_COMMIT_FIELDS", js)
        self.assertIn("当前控件没有可生成的事件绑定", js)
        self.assertIn("knownPages", js)
        self.assertIn("treeSearchRaf", js)
        self.assertIn("state.raf", js)
        self.assertIn("legacyKeys", js)
        self.assertIn("showWidgetContextMenu", js)
        self.assertIn("patchWidgetFromContext", js)
        self.assertIn("ctx-menu-separator", js)
        self.assertIn("is-disabled", css)
        self.assertIn("nav-section-heading", css)
        self.assertIn("prop-subgroup", css)
        self.assertIn("ctx-menu-separator", css)
        self.assertNotIn("max-height: 140px", css)
        self.assertIn("stage-slot", renderer)
        self.assertIn("__snapGuideElements", renderer)
        self.assertIn("onUiState", js)
        self.assertIn("name=\"parent\"", html)
        self.assertIn("name=\"asset\"", html)
        self.assertIn("id=\"type-hint\"", html)
        self.assertIn("min-width: 480px", css)
        self.assertIn("splitter", css)
        self.assertIn("set_workspace_layout", js)
        self.assertIn("prop-group", html)
        self.assertIn("type-group", css)
        self.assertIn("arm_place", js)
        self.assertIn("widget_type_groups", js)
        self.assertIn("stop_simulator", js)
        self.assertIn("dataset.running", js)
        self.assertIn("browser_debug", js)
        self.assertIn("commandAsync: commandAsync", js)
        self.assertIn("function generateProject()", js)
        self.assertIn('commandAsync("pick_output_folder"', js)
        self.assertIn("FolderBrowserDialog", (ROOT / "canvas_webview_host.cs").read_text(encoding="utf-8"))
        self.assertIn("选择 LVGL 生成文件的存放目录", (ROOT / "canvas_webview_host.cs").read_text(encoding="utf-8"))
        self.assertIn("import_image", js)
        self.assertIn("id=\"btn-pick-image\"", html)
        self.assertIn("id=\"ctx-menu\"", html)
        self.assertIn("id=\"app-modal\"", html)
        self.assertIn("askText", js)
        self.assertNotIn("window.prompt", js)
        self.assertIn("rename_page", js)
        self.assertIn("rename_widget", js)
        self.assertIn("contextmenu", js)
        self.assertIn("z-index: 500", css)
        self.assertIn("AreDefaultContextMenusEnabled = false", (ROOT / "canvas_webview_host.cs").read_text(encoding="utf-8"))
        self.assertIn("onContextMenu", (WEB / "interact.js").read_text(encoding="utf-8"))
        self.assertIn("id=\"file-image\"", html)
        self.assertIn("id=\"preview-mode\"", html)
        self.assertIn("id=\"lvgl-canvas\"", html)
        self.assertIn("lvgl_preview_runtime.js", html)
        self.assertIn("DOM 近似预览", (WEB / "app.js").read_text(encoding="utf-8"))
        wasm_app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("stageFitRaf", wasm_app)
        self.assertIn("ResizeObserver", wasm_app)
        self.assertIn("scheduleStageFit", wasm_app)
        self.assertIn("refreshSpatialIndex", wasm_app)
        self.assertIn("CanvasInteract.updateSpatialNode", wasm_app)
        self.assertIn('type: "event"', wasm_app)
        for event_name in ("PRESSED", "CLICKED", "RELEASED", "FOCUSED", "DEFOCUSED", "VALUE_CHANGED"):
            self.assertIn("[LV." + event_name + "]", wasm_app)
        self.assertIn("/preview_wasm/dist/lvgl_preview_runtime.js", html)
        self.assertTrue((ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js").is_file())
        self.assertIn("is-dom-approx", (WEB / "styles.css").read_text(encoding="utf-8"))

    def test_first_frame_does_not_overlay_before_host(self) -> None:
        """Regression: first entry showed assist outlines only until page switch.

        WASM load READY used to flip previewBackend to wasm with no host yet, which
        hid DOM widgets while #lvgl-canvas was still blank.
        """
        app = (WEB / "app.js").read_text(encoding="utf-8")
        editor = (WEB / "editor.js").read_text(encoding="utf-8")
        self.assertIn("function hasPaintedWasmFrame()", app)
        self.assertIn("wantWasm && hasPaintedWasmFrame()", app)
        self.assertIn("lastPaintedGeneration", app)
        # SYNCING 时 candidate host 已存在；overlay 必须看 paint 标记而非 host 指针。
        self.assertNotIn("wantWasm && hasWasmFrame()", app)
        self.assertIn("LVGL WASM 就绪", app)
        self.assertIn("__previewIngestScene", app)
        self.assertIn("__previewIngestScene", editor)
        self.assertIn("hasFontWarnings", app)
        self.assertIn("scheduleFontRetry", app)
        self.assertIn("sceneRuntimeRevision", app)
        self.assertIn("runtime_revision", app)
        self.assertIn("runtimeRevision < sceneRuntimeRevision", app)


if __name__ == "__main__":
    unittest.main()
