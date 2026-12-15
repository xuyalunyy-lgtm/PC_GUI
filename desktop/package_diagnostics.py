"""Exercise the installed application without starting a desktop window (R5)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import traceback
import urllib.request


def run_self_test(
    report_path: Path,
    *,
    require_native_sdk: bool = False,
    verify_native_compile: bool = False,
) -> int:
    from infrastructure.native_sdk import inspect_native_sdk, read_package_manifest, sdk_compat_id
    from infrastructure.paths import APP_ROOT, BUNDLED_IMAGE_DIR, DATA_ROOT, RESOURCE_ROOT, ensure_user_data
    from infrastructure.project_assets import ProjectAssets

    pkg_manifest = read_package_manifest(APP_ROOT)
    edition = str(pkg_manifest.get("edition", "full")) if pkg_manifest else ("full" if getattr(sys, "frozen", False) else "source")
    expected_compat = str(pkg_manifest.get("expected_sdk_compat_id") or sdk_compat_id()) if pkg_manifest else sdk_compat_id()

    report: dict = {
        "ok": False,
        "frozen": bool(getattr(sys, "frozen", False)),
        "edition": edition,
        "expected_sdk_compat_id": expected_compat,
        "native_sdk_state": "unknown",
        "native_compile_verified": False,
        "exe": sys.executable,
        "resource_root": str(RESOURCE_ROOT),
        "app_root": str(APP_ROOT),
        "data_root": str(DATA_ROOT),
        "checks": {},
        "errors": [],
    }

    def check(name, action):
        try:
            report["checks"][name] = {"ok": True, "detail": action()}
        except Exception:
            detail = traceback.format_exc()
            report["checks"][name] = {"ok": False, "error": detail}
            report["errors"].append(name + ": " + detail)

    ensure_user_data()
    with tempfile.TemporaryDirectory(prefix="package-check-", dir=DATA_ROOT, ignore_cleanup_errors=True) as folder:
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
                "canvas_web/index.html", "canvas_web/editor.js",
                "canvas_web/stage_pan.js", "canvas_web/command_dispatch.js",
                "canvas_web/file_dialogs.js", "canvas_web/issues_panel.js",
                "canvas_web/export_dialog.js", "canvas_web/value_sources.js",
                "canvas_web/preview_mode_commands.js",
                "canvas_web/widget_palette.js",
                "canvas_web/project_wizard.js",
                "canvas_web/widget_tree_ops.js", "canvas_web/widget_tree_view.js",
                "canvas_web/symbol_picker.js",
                "canvas_web/theme_editor.js",
                "canvas_web/state_preview_timeline.js",
                "canvas_web/app.js", "canvas_web/run_input.js",
                "canvas_web/color_palette.js", "canvas_web/edit_session.js",
                "canvas_web/inspector_panel.js", "canvas_web/data_center_panel.js",
                "canvas_web/theme_templates.js", "canvas_web/command_client.js",
                "canvas_web/design_review.js", "canvas_web/project_tools.js",
                "codegen/ui_motion.h", "examples/lvgl_control_gallery.json",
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

        def check_native_sdk():
            info = inspect_native_sdk(expected_compat_id=expected_compat, verify_all_files=True)
            state = str(info["state"])
            report["native_sdk_state"] = state
            if state == "installed":
                entry = {"ok": True, "skipped": False, "state": state, "detail": info}
                report["checks"]["native_sdk"] = entry
                report["checks"]["native_toolchain"] = entry
                return
            if state == "not_installed" and not require_native_sdk and not verify_native_compile and edition != "full":
                entry = {
                    "ok": True,
                    "skipped": True,
                    "state": state,
                    "detail": {
                        **info,
                        "native_compile_verified": False,
                        "note": "Optional Native SDK is not installed; native compilation was skipped and not verified.",
                    },
                }
                report["checks"]["native_sdk"] = entry
                report["checks"]["native_toolchain"] = entry
                return
            err_msg = "; ".join(info.get("errors") or [info.get("message") or f"Native SDK state={state}"])
            entry = {"ok": False, "skipped": False, "state": state, "error": err_msg, "detail": info}
            report["checks"]["native_sdk"] = entry
            report["checks"]["native_toolchain"] = entry
            report["errors"].append(f"native_sdk ({state}): {err_msg}")

        def generators():
            from codegen.api import generate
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
            from infrastructure.font_tools import find_font_converter, generate_preview_font_bins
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
                for route in ("index.html", "edit_session.js", "command_client.js", "stage_pan.js", "preview_wasm/dist/lvgl_preview.wasm"):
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
            from codegen.api import generate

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

        def native_compile():
            from infrastructure.lvgl_simulator import (
                DEFAULT_PREVIEW_BACKEND,
                configure_and_build,
                create_project,
                find_embedded_runtime,
                find_executable,
                find_font_converter,
            )
            profile = find_embedded_runtime("9.5.0")
            if not profile:
                raise RuntimeError("Native SDK for LVGL 9.5.0 is not available for native compile check")
            merged = {**find_font_converter(), **profile, "backend": DEFAULT_PREVIEW_BACKEND}
            sim_dir = scratch / "native-compile-check"
            project = create_project(spec, sim_dir, merged, resources=fixture_assets)
            code, build_log = configure_and_build(project, merged)
            if code != 0:
                raise RuntimeError(f"Native simulator build failed (exit {code}):\n" + build_log[-2000:])
            exe_path = find_executable(project)
            if exe_path is None or not exe_path.is_file():
                raise RuntimeError("Native simulator executable missing after build")
            report["native_compile_verified"] = True
            return {"release": "9.5.0", "executable": str(exe_path), "size_bytes": exe_path.stat().st_size}

        check("resources", resources)
        check("webview2", host)
        check_native_sdk()
        check("generators", generators)
        check("chinese_fonts", fonts)
        check("http_assets", bridge)
        check("gif_images", gif_images)
        if verify_native_compile:
            check("native_compile", native_compile)

    report["ok"] = not report["errors"]
    report_path = Path(report_path).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
