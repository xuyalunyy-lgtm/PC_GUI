"""Exercise the installed application without starting a desktop window."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import traceback
import urllib.request


def run_self_test(report_path: Path) -> int:
    from infrastructure.paths import APP_ROOT, BUNDLED_IMAGE_DIR, DATA_ROOT, RESOURCE_ROOT, ensure_user_data
    from infrastructure.project_assets import ProjectAssets

    report: dict = {
        "ok": False, "frozen": bool(getattr(sys, "frozen", False)),
        "exe": sys.executable, "resource_root": str(RESOURCE_ROOT),
        "app_root": str(APP_ROOT), "data_root": str(DATA_ROOT),
        "checks": {}, "errors": [],
    }

    def check(name, action):
        try:
            report["checks"][name] = {"ok": True, "detail": action()}
        except Exception:
            detail = traceback.format_exc()
            report["checks"][name] = {"ok": False, "error": detail}
            report["errors"].append(name + ": " + detail)

    ensure_user_data()
    with tempfile.TemporaryDirectory(prefix="package-check-", dir=DATA_ROOT) as folder:
        scratch = Path(folder)
        fixture_dir = scratch / "images"
        fixture_dir.mkdir()
        fixture_assets = ProjectAssets(fixture_dir, bundled_dir=None, legacy_dir=None)
        spec = {
            "project": "package_check", "framework": "lvgl", "lvgl_version": "9",
            "screen": {"width": 320, "height": 240}, "initial_page": "main",
            "pages": [{"name": "main", "widgets": [
                {"id": "title", "type": "label", "text": "你好 LVGL", "x": 8, "y": 8, "width": 160, "height": 32},
            ]}],
        }

        def resources():
            required = [
                "canvas_web/index.html", "canvas_web/editor.js", "canvas_web/color_palette.js", "canvas_web/edit_session.js",
                "canvas_web/inspector_panel.js", "canvas_web/data_center_panel.js", "canvas_web/theme_templates.js",
                "canvas_web/command_client.js", "canvas_web/design_review.js", "canvas_web/project_tools.js", "codegen/ui_motion.h", "examples/lvgl_control_gallery.json",
                "fonts/SourceHanSansSC-Regular.otf", "preview_wasm/dist/lvgl_preview.js",
                "preview_wasm/dist/lvgl_preview.wasm", "preview_wasm/dist/lvgl_preview_runtime.js",
            ]
            missing = [name for name in required if not (RESOURCE_ROOT / name).is_file()]
            if missing:
                raise RuntimeError("Missing resources: " + ", ".join(missing))
            return required

        def host():
            from desktop.webview2_embed import ensure_webview2_host, find_evergreen_browser_folder, find_fixed_runtime
            path, status = ensure_webview2_host()
            if path is None:
                raise RuntimeError("; ".join(status))
            browser = find_evergreen_browser_folder() or find_fixed_runtime()
            if browser is None:
                raise RuntimeError("Microsoft Edge WebView2 Runtime is not installed")
            return {"host": str(path), "browser": str(browser)}

        def runtime():
            from infrastructure.lvgl_simulator import find_embedded_runtime
            profile = find_embedded_runtime()
            if not profile:
                raise RuntimeError("Native toolchain profile is missing")
            for key in ("cmake", "ninja", "compiler", "sdl_import", "sdl_dll"):
                if not profile.get(key) or not Path(profile[key]).is_file():
                    raise RuntimeError("Missing runtime tool: " + key)
            for key in ("lvgl_root", "sdl_include"):
                if not profile.get(key) or not Path(profile[key]).is_dir():
                    raise RuntimeError("Missing runtime directory: " + key)
            return profile

        def generators():
            from ui_productivity import generate
            versions = []
            for version in (2, 3, 4):
                output = scratch / f"v{version}"
                generate({**spec, "generator_api_version": version}, output, resources=fixture_assets)
                manifest = json.loads((output / "ui_manifest.json").read_text(encoding="utf-8"))
                if manifest["generator_api_version"] != version:
                    raise RuntimeError(f"Wrong generator version: {manifest}")
                versions.append(version)
            return versions

        def fonts():
            from infrastructure.lvgl_simulator import find_font_converter, generate_preview_font_bins
            profile = find_font_converter()
            if not profile:
                raise RuntimeError("Preview font converter is missing")
            assets = generate_preview_font_bins(spec, scratch / "font-cache", profile)
            if not assets:
                raise RuntimeError("Chinese preview font conversion returned no assets")
            return assets

        def bridge():
            from desktop.canvas_http import CanvasHttpBridge
            server = CanvasHttpBridge(RESOURCE_ROOT / "canvas_web", extra_roots={"preview_wasm": RESOURCE_ROOT / "preview_wasm"})
            name = "placeholder.png"
            bundled = ProjectAssets(bundled_dir=BUNDLED_IMAGE_DIR, builtin_names={name}, legacy_dir=None)
            server.set_project_assets(bundled)
            base = server.start()
            try:
                checks = {}
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                for route in ("index.html", "edit_session.js", "command_client.js", "preview_wasm/dist/lvgl_preview.wasm"):
                    with opener.open(base + route, timeout=10) as response:
                        checks[route] = len(response.read())
                    if not checks[route]:
                        raise RuntimeError("Empty HTTP resource: " + route)
                with opener.open(base.rstrip("/") + bundled.url(name), timeout=10) as response:
                    image = response.read()
                    if response.headers.get_content_type() != "image/png":
                        raise RuntimeError("Invalid MIME type for packaged PNG")
                if not image or image != (BUNDLED_IMAGE_DIR / name).read_bytes():
                    raise RuntimeError("Packaged PNG did not match the original")
                checks[name] = len(image)
                return checks
            finally:
                server.stop()

        def gif_images():
            from io import BytesIO
            from PIL import Image
            from desktop.canvas_http import CanvasHttpBridge
            from ui_productivity import generate

            source = fixture_dir / "wide.gif"
            with Image.new("RGB", (800, 200), "red") as first, Image.new("RGB", (800, 200), "blue") as second:
                first.save(source, save_all=True, append_images=[second], duration=[80, 120], loop=0)
            original = source.read_bytes()
            server = CanvasHttpBridge(RESOURCE_ROOT / "canvas_web")
            server.set_project_assets(fixture_assets)
            base = server.start()
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(base.rstrip("/") + fixture_assets.url(source.name), timeout=10) as response:
                    encoded = response.read()
                with Image.open(BytesIO(encoded)) as decoded:
                    if decoded.size != (480, 120) or decoded.n_frames != 2:
                        raise RuntimeError(f"Invalid preview GIF: {decoded.size}, {decoded.n_frames} frames")
                    if decoded.convert("RGB").getpixel((240, 60)) != (255, 0, 0):
                        raise RuntimeError("Incorrect first preview GIF frame")
                    decoded.seek(1)
                    if decoded.convert("RGB").getpixel((240, 60)) != (0, 0, 255):
                        raise RuntimeError("Incorrect second preview GIF frame")
            finally:
                server.stop()
            gif_spec = {**spec, "pages": [{"name": "main", "widgets": [
                {"id": "picture", "type": "image", "asset": source.name, "width": 100, "height": 100},
            ]}]}
            for version in (2, 3, 4):
                output = scratch / f"gif-v{version}"
                generate(gif_spec, output, generator_api_version=version, resources=fixture_assets)
                if (output / "dependencies" / "images" / source.name).read_bytes() != original:
                    raise RuntimeError(f"Wrong original GIF in generator v{version}")
                code = (output / "pages" / "ui_page_main.c").read_text(encoding="utf-8")
                obj = "page->picture" if version == 2 else "page->widgets.picture"
                if f"lv_image_set_inner_align({obj}, LV_IMAGE_ALIGN_CONTAIN);" not in code:
                    raise RuntimeError(f"GIF fitting is missing from generator v{version}")
            if source.read_bytes() != original:
                raise RuntimeError("GIF conversion changed the source file")
            return {"source_size": [800, 200], "preview_size": [480, 120], "frames": 2,
                    "native_fit_versions": [2, 3, 4]}

        check("resources", resources)
        check("webview2", host)
        check("native_toolchain", runtime)
        check("generators", generators)
        check("chinese_fonts", fonts)
        check("http_assets", bridge)
        check("gif_images", gif_images)
    report["ok"] = not report["errors"]
    report_path = Path(report_path).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
