"""Verify project-owned resources in a real Windows editor and WASM framebuffer."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.automation.webview2_automation import _browser_report, _read_report, _run_process

PNG_ASSET = "相册/shared sample.png"
GIF_ASSET = "wide animation.gif"
LEGACY_ASSET = "legacy sample.png"
A_RGBA = (255, 0, 0, 255)
B_RGBA = (0, 0, 255, 255)
GIF_RGBA = ((0, 255, 0, 255), (255, 255, 0, 255))
LEGACY_RGBA = (255, 0, 255, 255)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prepare_fixtures(run_dir: Path, run_id: str) -> tuple[dict, dict[Path, str]]:
    from PIL import Image

    expected_files: dict[Path, str] = {}
    spec = {
        "schema_version": 2,
        "project": "resource_check",
        "framework": "lvgl",
        "lvgl_version": "9",
        "screen": {"width": 240, "height": 140},
        "initial_page": "main",
        "components": [{
            "name": "animated_panel", "width": 160, "height": 80,
            "widgets": [{"id": "animation", "type": "image", "asset": GIF_ASSET,
                         "x": 8, "y": 8, "width": 144, "height": 64, "image_align": "contain"}],
        }],
        "pages": [{
            "name": "main",
            "widgets": [
                {"id": "picture", "type": "image", "asset": PNG_ASSET,
                 "x": 8, "y": 8, "width": 48, "height": 48},
                {"id": "panel", "type": "component", "component": "animated_panel",
                 "x": 72, "y": 32, "width": 160, "height": 80},
            ],
        }],
    }

    def write_png(path: Path, rgba: tuple[int, ...]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with Image.new("RGBA", (48, 48), rgba) as image:
            image.save(path)
        expected_files[path] = _digest(path)

    def write_document(folder: Path, value: dict) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "project.json"
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        expected_files[path] = _digest(path)
        return path

    def prepare_project(folder_name: str, output_name: str, rgba: tuple[int, ...]) -> dict:
        folder = run_dir / folder_name
        document = write_document(folder, spec)
        png = folder / "images" / PNG_ASSET
        gif = folder / "images" / GIF_ASSET
        write_png(png, rgba)
        with (Image.new("RGB", (800, 200), GIF_RGBA[0][:3]) as first,
              Image.new("RGB", (800, 200), GIF_RGBA[1][:3]) as second):
            first.save(gif, save_all=True, append_images=[second], duration=[110, 150], loop=0)
        expected_files[gif] = _digest(gif)
        output = run_dir / output_name
        for source in (png, gif):
            expected_files[output / "dependencies" / "images" / source.relative_to(folder / "images")] = expected_files[source]
        return {"document": str(document), "output": str(output), "rgba": rgba}

    first = prepare_project("project-a", "export-a", A_RGBA)
    second = prepare_project("移动工程-b", "export-b", B_RGBA)
    legacy_widget = {**spec["pages"][0]["widgets"][0], "id": "legacy_picture", "asset": LEGACY_ASSET}
    legacy_spec = {**spec, "components": [], "pages": [{"name": "main", "widgets": [legacy_widget]}]}
    legacy_doc = write_document(run_dir / "legacy-project", legacy_spec)
    legacy_source = run_dir / "user-data" / "images" / LEGACY_ASSET
    write_png(legacy_source, LEGACY_RGBA)
    # A same-name file in the process CWD must not mask the missing legacy
    # asset or replace the resource explicitly approved in the issue drawer.
    write_png(run_dir / "third-cwd" / "images" / LEGACY_ASSET, GIF_RGBA[0])
    # Only the per-run fixture may be managed by the automation. This is the
    # same local setting produced by the editor's native folder picker.
    target = run_dir / "test-ui"
    target.mkdir()
    (run_dir / "user-data" / "ui_productivity_settings.json").write_text(
        json.dumps({"firmware_targets": {first["document"].casefold(): str(target)}}), encoding="utf-8")
    first["target"] = str(target)
    expected_files[legacy_doc.parent / "images" / LEGACY_ASSET] = expected_files[legacy_source]
    return {
        "schema": "agent-gui-webview2-automation-v1",
        "kind": "project-resources",
        "run_id": run_id,
        "resources": {
            "first": first, "second": second,
            "legacy": {"document": str(legacy_doc), "asset": LEGACY_ASSET, "source": str(legacy_source), "rgba": LEGACY_RGBA},
            "png_point": [32, 32], "gif_point": [150, 76], "gif_rgba": GIF_RGBA,
        },
    }, expected_files


def _verify_browser(report: dict, run_id: str) -> list[str]:
    errors = []
    host = report.get("host") or {}
    browser = _browser_report(report)
    if host.get("error"):
        errors.append("WebView2 SDK host: " + str(host["error"]).splitlines()[0])
    if browser.get("ok") is not True:
        errors.append("Browser workflow failed: " + str(browser.get("error") or "result missing"))
        return errors
    if browser.get("kind") != "project-resources" or browser.get("run_id") != run_id:
        errors.append("Browser result is not for this resource workflow invocation")
    checks = browser.get("checks") or {}
    if not checks.get("comparison") or not checks.get("synchronized_and_rolled_back"):
        errors.append("Missing resource trial, firmware synchronization or rollback evidence")
    for name, rgba in (("first", A_RGBA), ("second", B_RGBA), ("migrated", LEGACY_RGBA)):
        if (checks.get(name) or {}).get("rgba") != list(rgba):
            errors.append(f"Incorrect WASM framebuffer RGBA: {name}")
    if sorted(checks.get("gif_frames") or []) != sorted(map(list, GIF_RGBA)):
        errors.append("Component did not display both wide GIF frame colors")
    if checks.get("stale_status") != 404:
        errors.append("The old project image URL was not revoked")
    if checks.get("cancel_status") != 404 or not checks.get("missing_save"):
        errors.append("Missing resource save error or cancellation evidence is absent")
    return errors


def verify_project_resources(*, output: Path, exe: Path | None = None, timeout: float = 180) -> dict:
    if os.name != "nt":
        raise ValueError("Real WebView2 resource verification requires Windows")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    if exe is not None:
        exe = exe.resolve()
        if not exe.is_file():
            raise FileNotFoundError(f"Executable is missing: {exe}")
    output = output.resolve()
    run_id = uuid.uuid4().hex
    run_dir = output / ("run-" + run_id)
    run_dir.mkdir(parents=True, exist_ok=False)
    summary = {"ok": False, "run_dir": str(run_dir), "errors": []}
    errors = summary["errors"]
    try:
        scenario, expected_files = _prepare_fixtures(run_dir, run_id)
        scenario_path = run_dir / "scenario.json"
        scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report_path = run_dir / "host-result.json"
        screenshots = run_dir / "screenshots"
        screenshots.mkdir()
        env = dict(os.environ, AGENT_GUI_DATA_DIR=str(run_dir / "user-data"), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        launch = [str(exe)] if exe else [sys.executable, str(ROOT / "ui_editor.py")]
        process = _run_process(
            launch + ["--automation-scenario", str(scenario_path),
                      "--automation-result", str(report_path), "--automation-screenshots", str(screenshots),
                      "--automation-timeout", str(timeout)],
            cwd=run_dir / "third-cwd", env=env, timeout=timeout + 30, log_prefix=run_dir / "automation",
        )
        summary.update(process=process, report_path=str(report_path), screenshots=str(screenshots))
        if process["timed_out"]:
            errors.append("Editor resource workflow timed out")
        elif process["exit_code"] != 0:
            errors.append(f"Editor process exited with {process['exit_code']}")
        report = _read_report(report_path)
        summary["report"] = report
        errors.extend(_verify_browser(report, run_id))
        if any(p.is_file() for p in (run_dir / "test-ui").rglob("*")):
            errors.append("Firmware rollback left generated files in the empty test target")
        screenshot = screenshots / "webview2-final.png"
        if not screenshot.is_file() or screenshot.stat().st_size == 0:
            errors.append("Final WebView2 screenshot is missing")
        file_evidence = {}
        for path, expected in expected_files.items():
            actual = _digest(path) if path.is_file() else None
            relative = path.relative_to(run_dir).as_posix()
            file_evidence[relative] = {"expected_sha256": expected, "actual_sha256": actual}
            if actual != expected:
                errors.append(f"Wrong or missing original file: {relative}")
        summary["files"] = file_evidence
        summary["ok"] = not errors
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        errors.append(str(exc))
    finally:
        text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
        (run_dir / "verification.json").write_text(text, encoding="utf-8")
        (output / "verification.json").write_text(text, encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, help="Verify this rebuilt executable instead of the source editor")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "r2-resource-workflow")
    parser.add_argument("--timeout", type=float, default=180, help="WebView2 timeout in seconds (default: 180)")
    args = parser.parse_args(argv)
    try:
        result = verify_project_resources(output=args.output, exe=args.exe, timeout=args.timeout)
    except (OSError, ValueError) as exc:
        print(f"Project resource verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Project resource workflow {'passed' if result['ok'] else 'failed'}: {result['run_dir']}")
    for error in result["errors"]:
        print("- " + error, file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
