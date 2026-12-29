import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from infrastructure.lvgl_simulator import (
    PREVIEW_BACKEND_SDL, PREVIEW_BACKEND_WINDOWS, SDL2_RUNTIME, _lv_conf_text, _main_text,
    create_project, prepare_sdl2_runtime, sdl2_paths_at,
)
from ui_productivity import generate
from ui_productivity_gui import PreviewSession


def _dummy_sdl_profile(root: Path) -> dict[str, str]:
    include = root / "include"
    (include / "SDL2").mkdir(parents=True)
    (include / "SDL2" / "SDL.h").write_text("/* sdl */\n", encoding="utf-8")
    import_lib = root / "libSDL2.dll.a"
    dll = root / "SDL2.dll"
    import_lib.write_bytes(b"lib")
    dll.write_bytes(b"dll")
    return {"sdl_include": str(include), "sdl_import": str(import_lib), "sdl_dll": str(dll), "sdl_version": SDL2_RUNTIME["version"]}


class PreviewSessionTests(unittest.TestCase):
    def test_wizard_series_respect_native_toggle_and_do_not_enter_device_bindings(self):
        with tempfile.TemporaryDirectory() as folder, patch("infrastructure.lvgl_simulator.preflight", return_value=[]), \
                patch("infrastructure.lvgl_simulator.generate_project_font") as convert, \
                patch.dict("os.environ", {"AGENT_GUI_EXPORT_CACHE_DIR": "0"}):
            root = Path(folder)
            profile = {"lvgl_root": str(root), "backend": "windows_legacy"}
            for major, release in (("8", "8.4.0"), ("9", "9.5.0")):
                spec = {"page": "main", "framework": "lvgl", "lvgl_version": major,
                        "lvgl_release": release, "generator_api_version": 2,
                        "screen": {"width": 320, "height": 240}, "widgets": [
                            {"id": "name", "type": "label", "text": "Original", "x": 0, "y": 0,
                             "width": 120, "height": 32, "simulator_data": {"text": {
                                 "preset": "custom", "interval_ms": 450, "values": ["mock-only", "轮播"]}}},
                        ]}
                for enabled in (True, False):
                    with self.subTest(major=major, enabled=enabled):
                        project = create_project(spec, root, profile, demo_data=enabled)
                        page = (project.generated_dir / "pages/ui_page_main.c").read_text(encoding="utf-8")
                        self.assertEqual("ui_sim_series_attach" in page, enabled)
                        self.assertEqual("轮" in convert.call_args.kwargs["extra_default_glyphs"], enabled)
                        self.assertIn("Original", page)
                        self.assertNotIn("mock-only", page)
                        if enabled:
                            header = (project.root / "simulator_demo_data.h").read_text(encoding="utf-8")
                            self.assertIn("UI_SERIES_LABEL, 450, 2", header)
                            self.assertIn("mock-only", header)

    def test_native_demo_toggle_reuses_build_without_leaking_data_or_font_glyphs(self):
        spec = {"page": "page_2", "framework": "lvgl", "lvgl_version": "9",
                "screen": {"width": 320, "height": 240}, "widgets": [
                    {"id": "list", "type": "list", "x": 8, "y": 8, "width": 256, "height": 224},
                    {"id": "back", "type": "button", "text": "返回", "x": 272, "y": 200, "width": 48, "height": 20},
                ]}
        with tempfile.TemporaryDirectory() as folder, patch("infrastructure.lvgl_simulator.preflight", return_value=[]), \
                patch("infrastructure.lvgl_simulator.generate_project_font") as convert:
            root = Path(folder)
            profile = {"lvgl_root": str(root), "backend": "windows_legacy"}
            for enabled in (True, False, True):
                project = create_project(spec, root, profile, demo_data=enabled)
                self.assertEqual(project.demo_data, enabled)
                main = (project.root / "simulator_main.c").read_text(encoding="utf-8")
                self.assertEqual('#include "simulator_demo.h"' in main, enabled)
                page = (project.generated_dir / "pages/ui_page_page_2.c").read_text(encoding="utf-8")
                self.assertEqual("ui_sim_demo_attach" in page, enabled)
                glyphs = convert.call_args.kwargs["extra_default_glyphs"]
                if enabled:
                    self.assertTrue(set("平稳运行高负载异常告警温度转速电流°C%rpm") <= set(glyphs))
                else:
                    self.assertEqual(glyphs, "")

    def test_simulator_keeps_shared_frame_without_live_edit_ipc(self):
        source = _main_text({"screen": {"width": 320, "height": 240}})
        # Live UDP editing is gone; the per-widget hook only fills fonts.
        for removed in ("ui_live_set_text", "ui_live_recv_enqueue", "ui_live_run_queue", "--ipc-port", "winsock2.h",
                        "UI_DSL_FINGERPRINT", "ui_live_register"):
            self.assertNotIn(removed, source)
        self.assertIn("void ui_sim_widget_created(lv_obj_t *obj)", source)
        self.assertIn("OpenFileMappingW", source)
        self.assertIn("CreateFileMappingW", source)
        self.assertIn("SetUnhandledExceptionFilter", source)
        self.assertIn("crash.json", source)
        self.assertIn("lv_sdl_window_create", source)
        self.assertIn("SDL_HideWindow", source)
        self.assertNotIn("PrintWindow", source)
        self.assertNotIn("ui_frame_publish_from_display", source)
        self.assertIn("ui_live_snapshot_target", source)
        self.assertIn("ui_live_fix_overlay_fonts", source)
        self.assertIn("lv_dropdown_get_list", source)
        self.assertIn("lv_snapshot_take(screen, LV_COLOR_FORMAT_RGB565)", source)
        self.assertIn("lv_display_get_color_format(display) != LV_COLOR_FORMAT_RGB565", source)
        self.assertIn("dst[0] = (b << 3) | (b >> 2)", source)
        self.assertIn("dst[2] = (r << 3) | (r >> 2)", source)
        self.assertIn("ui_on_dropdown_font", source)
        self.assertIn("LV_EVENT_CLICKED", source)
        self.assertIn("lv_tick_elaps(frame_tick)", source)
        self.assertIn("#define LV_USE_SNAPSHOT 1", _lv_conf_text(320, 240))
        self.assertIn("#define LV_USE_SDL 1", _lv_conf_text(320, 240))
        self.assertNotIn("#define LV_USE_WINDOWS 1", _lv_conf_text(320, 240, PREVIEW_BACKEND_SDL))
        self.assertIn("#define LV_USE_WINDOWS 1", _lv_conf_text(320, 240, PREVIEW_BACKEND_WINDOWS))

    def test_native_simulators_use_rgb565(self):
        from infrastructure import lvgl8_simulator

        for backend in (PREVIEW_BACKEND_WINDOWS, PREVIEW_BACKEND_SDL):
            self.assertIn("#define LV_COLOR_DEPTH 16", _lv_conf_text(321, 240, backend))
        config = lvgl8_simulator.config(321, 240, 8 * 1024 * 1024)
        self.assertIn("#define LV_COLOR_DEPTH 16", config)
        self.assertIn("#define LV_COLOR_16_SWAP 0", config)
        self.assertIn("SDL_PIXELFORMAT_RGB565", lvgl8_simulator.MAIN)
        self.assertIn("rect.w * sizeof(*colors)", lvgl8_simulator.MAIN)

    def test_waiting_accepts_only_current_revision(self):
        session = PreviewSession()
        old_revision = session.begin_waiting(reference="tk-frame")
        current_revision = session.begin_sync("new edit")

        self.assertFalse(session.accept(old_revision, "old-frame", "old-key"))
        self.assertTrue(session.accept(current_revision, "new-frame", "new-key"))
        self.assertEqual(session.state, "live")
        self.assertEqual(session.snapshot, "new-frame")
        self.assertIsNone(session.reference)

    def test_rebuild_keeps_last_frame(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        self.assertTrue(session.accept(revision, "frame-1", "key-1"))

        sync_revision = session.begin_rebuild("move container")
        self.assertEqual(session.state, "rebuilding")
        self.assertEqual(session.snapshot, "frame-1")
        self.assertTrue(session.use_live_frame("key-2"))
        self.assertTrue(session.accept(sync_revision, "frame-2", "key-2"))
        self.assertTrue(session.use_live_frame("key-2"))

    def test_failed_keeps_last_frame_and_does_not_use_wireframe_state(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        session.accept(revision, "frame", "key")
        session.fail_current("build failed")
        self.assertEqual(session.state, "failed")
        self.assertEqual(session.snapshot, "frame")
        self.assertTrue(session.use_live_frame("key"))
        self.assertNotEqual(session.state, "tk")

    def test_auto_retry_once_per_fingerprint(self):
        session = PreviewSession()
        self.assertTrue(session.should_auto_retry("aaa"))
        self.assertFalse(session.should_auto_retry("aaa"))
        self.assertTrue(session.should_auto_retry("bbb"))
        self.assertFalse(session.should_auto_retry("bbb"))

    def test_reset_invalidates_delayed_capture(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        session.reset("simulator exited")

        self.assertFalse(session.accepts(revision))
        self.assertFalse(session.accept(revision, "late-frame", "late-key"))
        self.assertEqual(session.state, "stopped")
        self.assertIsNone(session.snapshot)

    def test_stop_cancels_rebuild_revision(self):
        session = PreviewSession()
        revision = session.begin_rebuild("rebuild")
        session.reset("用户停止")
        self.assertFalse(session.accepts(revision))
        self.assertEqual(session.state, "stopped")

    def test_force_tk_never_exposes_live_frame(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        session.accept(revision, "frame", "key")

        self.assertFalse(session.use_live_frame("key", force_tk=True))

    def test_replace_live_updates_waiting_frame_without_new_revision(self):
        session = PreviewSession()
        revision = session.begin_waiting()
        self.assertTrue(session.replace_live("frame-a"))
        self.assertEqual(session.state, "live")
        self.assertEqual(session.snapshot, "frame-a")
        self.assertTrue(session.replace_live("frame-b"))
        self.assertEqual(session.snapshot, "frame-b")
        self.assertFalse(session.accept(revision + 1, "late", "key"))

    def test_discard_blank_snapshot_returns_to_rebuilding(self):
        session = PreviewSession()
        session.begin_waiting()
        session.replace_live("frame")
        self.assertTrue(session.discard_blank_snapshot())
        self.assertIsNone(session.snapshot)
        self.assertEqual(session.state, "rebuilding")

    def test_blank_preview_image_is_rejected(self):
        from PIL import Image
        from ui_productivity_gui import UiProductivityApp
        black = Image.new("RGB", (16, 16), (0, 0, 0))
        black.putpixel((0, 0), (30, 30, 30))
        dark = Image.new("RGB", (16, 16), (16, 16, 16))
        content = Image.new("RGB", (16, 16), (200, 200, 200))
        self.assertFalse(UiProductivityApp._image_has_visible_pixels(black))
        self.assertTrue(UiProductivityApp._image_has_visible_pixels(dark))
        self.assertTrue(UiProductivityApp._image_has_visible_pixels(content))

    def test_sdl_and_windows_backends_generate_distinct_projects(self):
        spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 60}, "widgets": []}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lvgl_root = root / "lvgl"
            lvgl_root.mkdir()
            (lvgl_root / "lvgl.h").write_text("#define LVGL_VERSION_MAJOR 9\n#define LVGL_VERSION_MINOR 5\n#define LVGL_VERSION_PATCH 0\n")
            sdl = _dummy_sdl_profile(root / "sdl")
            common = {"lvgl_root": str(lvgl_root), "cmake": sys.executable, "compiler": "", "assets_dir": ""}
            sdl_project = create_project(spec, root / "sdl_out", {**common, **sdl, "backend": "sdl"})
            win_project = create_project(spec, root / "win_out", {**common, "backend": "windows_legacy"})
            sdl_main = (sdl_project.root / "simulator_main.c").read_text(encoding="utf-8")
            win_main = (win_project.root / "simulator_main.c").read_text(encoding="utf-8")
            sdl_cmake = (sdl_project.root / "CMakeLists.txt").read_text(encoding="utf-8")
            win_cmake = (win_project.root / "CMakeLists.txt").read_text(encoding="utf-8")
            self.assertIn("lv_sdl_window_create", sdl_main)
            self.assertIn("UI_PREVIEW_SDL", sdl_cmake)
            self.assertIn("SDL2.dll", sdl_cmake)
            self.assertIn("target_include_directories(lvgl PUBLIC", sdl_cmake)
            self.assertIn(Path(sdl["sdl_include"]).as_posix(), sdl_cmake)
            self.assertIn("lv_windows_create_display", win_main)
            self.assertIn("UI_PREVIEW_WINDOWS", win_cmake)
            self.assertNotIn("SDL2.dll", win_cmake)
            self.assertNotIn(str(root / "sdl_out"), sdl.get("sdl_dll", ""))

    def test_delivery_code_omits_preview_backend_and_ipc(self):
        spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 80, "height": 80}, "widgets": [{"id": "ok", "type": "button", "text": "Go"}]}
        with tempfile.TemporaryDirectory() as folder:
            paths = generate(spec, Path(folder))
            text = "\n".join(path.read_text(encoding="utf-8") for path in paths if path.suffix in {".c", ".h"})
            self.assertNotIn("ui_sim_widget_created", text)
            self.assertNotIn("SDL2", text)
            self.assertNotIn("LV_USE_SDL", text)
            self.assertNotIn("--ipc-port", text)
            self.assertNotIn("GEOMETRY", text)

    def test_lvgl8_interlude_uses_project_relative_mp4_only_in_its_native_build(self):
        from codegen.c_support import c_utf8_string
        widget = {"id": "view", "type": "container", "x": 0, "y": 0, "width": 80, "height": 60,
                  "native_mp4": "素材/测试.mp4"}
        spec = {"page": "clip", "framework": "lvgl", "lvgl_version": "8", "generator_api_version": 2,
                "screen": {"width": 80, "height": 60}, "widgets": [widget]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            media = root / "document" / "素材" / "测试.mp4"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"media")
            sdk = root / "sdk"
            sdk.mkdir()
            (sdk / "lvgl.h").write_text("#define LVGL_VERSION_MAJOR 8\n#define LVGL_VERSION_MINOR 4\n#define LVGL_VERSION_PATCH 0\n")
            profile = {**_dummy_sdl_profile(root / "sdl"), "lvgl_root": str(sdk), "cmake": sys.executable}
            with patch("infrastructure.lvgl_simulator.generate_project_font"):
                project = create_project(spec, root / "preview", profile, document_dir=root / "document")
                target = (project.root / "video_target.h").read_text(encoding="utf-8")
                self.assertIn(c_utf8_string(media.as_posix()), target)
                self.assertIn("->view_widget", target)
                self.assertIn("simulator_mp4.cpp", (project.root / "CMakeLists.txt").read_text())
                for invalid in ("missing.mp4", "../素材/测试.mp4", media.as_posix(), "player.exe"):
                    widget["native_mp4"] = invalid
                    with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                        create_project(spec, root / "preview", profile, document_dir=root / "document")
                del widget["native_mp4"]
                create_project(spec, root / "preview", profile)
                self.assertNotIn("mfreadwrite", (project.root / "CMakeLists.txt").read_text())

    def test_v9_native_mp4_targets_the_generated_page_for_each_api(self):
        widget = {"id": "view", "type": "container", "width": 80, "height": 60, "native_mp4": "movie.mp4"}
        spec = {"page": "clip", "framework": "lvgl", "lvgl_version": "9",
                "screen": {"width": 80, "height": 60}, "widgets": [widget]}
        with tempfile.TemporaryDirectory() as folder, patch("infrastructure.lvgl_simulator.generate_project_font"):
            root = Path(folder)
            (root / "movie.mp4").write_bytes(b"media")
            (root / "lvgl.h").write_text("#define LVGL_VERSION_MAJOR 9\n#define LVGL_VERSION_MINOR 5\n#define LVGL_VERSION_PATCH 0\n")
            profile = {**_dummy_sdl_profile(root / "sdl"), "lvgl_root": str(root), "cmake": sys.executable}
            for api, getter in [(1, "page_clip_preview_video()"), (2, "->view_widget"),
                                (3, "->widgets.view_widget"), (4, "->widgets.view_widget")]:
                with self.subTest(api=api):
                    project = create_project({**spec, "generator_api_version": api}, root / str(api), profile, document_dir=root)
                    self.assertIn(getter, (project.root / "video_target.h").read_text())
                    self.assertIn("ui_video_tick(box, file, &delay)", (project.root / "simulator_main.c").read_text())
            project = create_project(spec, root / "win", {**profile, "backend": "windows_legacy"}, document_dir=root)
            cmake = (project.root / "CMakeLists.txt").read_text()
            self.assertIn("UI_PREVIEW_WINDOWS=1", cmake)
            self.assertIn("mfreadwrite", cmake)
            self.assertIn("SDL2.dll", cmake)

    def test_prepare_sdl2_reuses_cache_without_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "sdl2" / SDL2_RUNTIME["directory"]
            header = package / SDL2_RUNTIME["header"]
            header.parent.mkdir(parents=True)
            header.write_text("/* sdl */\n", encoding="utf-8")
            (package / SDL2_RUNTIME["import_lib"]).parent.mkdir(parents=True, exist_ok=True)
            (package / SDL2_RUNTIME["import_lib"]).write_bytes(b"lib")
            (package / SDL2_RUNTIME["dll"]).parent.mkdir(parents=True, exist_ok=True)
            (package / SDL2_RUNTIME["dll"]).write_bytes(b"dll")
            with patch("infrastructure.lvgl_simulator._download_file") as download:
                paths, status = prepare_sdl2_runtime(root)
            download.assert_not_called()
            self.assertEqual(paths, sdl2_paths_at(root))
            self.assertTrue(any("已有缓存" in item for item in status))

    def test_device_canvas_keeps_real_frame_while_rebuilding(self):
        from PIL import Image
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            frame = Image.new("RGB", (32, 24), (180, 40, 40))
            revision = app._preview_session.begin_waiting()
            self.assertTrue(app._preview_session.accept(revision, frame, "key"))
            app._preview_session.begin_rebuild("container drag")
            app._show_compare_surfaces(True)
            app._preview_display_mode = "compare"
            app._force_tk_preview = False
            spec = {"page": "main", "framework": "lvgl", "lvgl_version": "9", "screen": {"width": 32, "height": 24}, "widgets": [{"id": "ok", "type": "button", "x": 0, "y": 0, "width": 10, "height": 10}]}
            app._document.replace(spec)
            app._redraw_canvas(spec)
            self.assertTrue(app.canvas.find_withtag("lvgl_snapshot"))
            self.assertTrue(app.canvas.find_withtag("layout_wire"))
            self.assertEqual(app._preview_session.state, "rebuilding")
        finally:
            app.destroy()

    def test_ipc_error_does_not_claim_live_success(self):
        import ui_productivity_gui as gui
        app = gui.UiProductivityApp()
        try:
            app.withdraw()
            app._validation_armed = True
            app.auto_rebuild_var.set(True)
            app._simulator_process = type("P", (), {"poll": staticmethod(lambda: None)})()
            app._simulator_ipc_port = 9
            app._simulator_structure_key = "abcd"
            try:
                with patch.object(app, "_send_live_command", return_value=False), \
                     patch.object(app, "_request_preview_run") as rebuild:
                    widget = {"id": "ok", "type": "label", "text": "Hi", "x": 1, "y": 2, "width": 10, "height": 10}
                    self.assertFalse(app._send_live_text(widget))
                    app._mark_ipc_stale_and_rebuild("ERR")
                self.assertIn(app._preview_session.state, {"stale", "rebuilding"})
                rebuild.assert_called()
            finally:
                app._simulator_process = None
        finally:
            app.destroy()


@unittest.skipUnless(sys.platform == "win32", "Windows Media Foundation")
class NativeVideoTests(unittest.TestCase):
    TEST_SUITE = "e2e"

    def test_lvgl8_plays_odd_width_rgb565_video_and_releases_the_mp4(self):
        self._check_video_eof("8.4.0")

    def test_eof_releases_the_mp4_and_keeps_the_last_frame_on_a_single_page(self):
        self._check_video_eof("9.5.0")

    def _check_video_eof(self, release):
        import _winapi
        import mmap
        import os
        import shutil
        import struct
        import subprocess
        import time
        from infrastructure.lvgl_simulator import configure_and_build, find_embedded_runtime, find_executable

        profile = find_embedded_runtime(release)
        if not profile:
            self.skipTest(f"LVGL {release} native toolchain not installed")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # Six progressively lighter solid gray frames, encoded locally with Media Foundation.
            media = root / "video.mp4"
            shutil.copyfile(Path(__file__).resolve().parents[1] / "fixtures/video-eof.mp4", media)
            spec = {"page": "main", "framework": "lvgl", "lvgl_version": release[0], "lvgl_release": release,
                    "screen": {"width": 64, "height": 64},
                    "widgets": [{"id": "clip", "type": "container", "width": 47, "height": 47,
                                 "native_mp4": media.name, "style": {"pad_all": 0, "border_width": 0}}]}
            if release == "8.4.0":
                spec["generator_api_version"] = 2
            else:
                spec["widgets"].append({"id": "swatch", "type": "container", "x": 48, "y": 48,
                                        "width": 16, "height": 16,
                                        "style": {"bg_color": "#2266AA", "radius": 0, "border_width": 0}})
            project = create_project(spec, root, profile, document_dir=root)
            self.assertIn("#define LV_COLOR_DEPTH 16", (project.root / "lv_conf.h").read_text(encoding="utf-8"))
            code, output = configure_and_build(project, profile)
            self.assertEqual(code, 0, output[-3000:])
            name = "lvgl-eof-" + root.name
            log = root / "video.log"
            header = struct.Struct("<6I")
            with mmap.mmap(-1, header.size + 64 * 64 * 4, tagname=name) as frame, log.open("wb") as stream:
                proc = subprocess.Popen([str(find_executable(project)), "--frame-map", name], cwd=root,
                                        env=dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_RENDER_DRIVER="software"),
                                        stdout=stream, stderr=stream, creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    deadline = time.monotonic() + 12
                    while b"MP4 end:" not in log.read_bytes() and proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(.05)
                    self.assertIn(b"MP4 end: frames=6 ", log.read_bytes())
                    handle = _winapi.CreateFile(str(media), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
                    _winapi.CloseHandle(handle)
                    self.assertIsNone(proc.poll())
                    if release == "8.4.0":
                        return  # Only the LVGL 9 simulator publishes a shared frame.
                    sequence = header.unpack_from(frame)[4]
                    deadline = time.monotonic() + 3
                    while header.unpack_from(frame)[4] == sequence and time.monotonic() < deadline:
                        time.sleep(.05)
                    _, width, height, stride, refreshed, _ = header.unpack_from(frame)
                    self.assertEqual((width, height), (64, 64))
                    self.assertGreater(refreshed, sequence)
                    pixel = header.size + 24 * stride + 24 * 4
                    self.assertTrue(all(170 <= value <= 220 for value in frame[pixel:pixel+3]))
                    b, g, r, a = frame[pixel:pixel+4]
                    self.assertEqual((b & 7, g & 3, r & 7, a), (b >> 5, g >> 6, r >> 5, 255))
                    swatch = header.size + 56 * stride + 56 * 4
                    self.assertEqual(tuple(frame[swatch:swatch+4]), (173, 101, 33, 255))
                    self.assertIsNone(proc.poll())
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
