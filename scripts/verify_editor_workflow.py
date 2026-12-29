"""Exercise editor shortcuts, page layout and preview transactions in WebView2.

Run from source with ``python scripts/verify_editor_workflow.py`` or supply
``--exe build/windows/dist/LVGLGui/LVGLGui.exe`` after rebuilding the package.
Every run keeps a fixture, isolated user data, host/browser reports and a final
screenshot. Native file dialogs are never invoked; add ``--native-validation``
to also build, start and stop the real LVGL simulator. On Windows, combine it
with ``--locked-sdl-cache`` to prove a locked stale SDL2 download does not prevent
using the bundled native runtime.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from codegen.c_support import c_utf8_string
from scripts.automation.webview2_automation import (
    ENVIRONMENT_FAILURE, _browser_report, _read_report, _run_process, host_startup_failure,
)

# Exit status when WebView2 cannot start in this session at all, as opposed
# to 1 when the editor ran and a check failed.
EXIT_ENVIRONMENT = 2


REQUIRED_CHECKS = (
    "workbench_chrome", "workbench_colors", "selection_tools", "design_review",
    "preview_kernels", "simulator_data", "feature_discovery", "component_inspector", "project_colors", "command_palette", "palette_keyboard", "shortcut_redo", "page_panel",
    "ime_navigation", "starter_canvas", "component_impact", "getting_started",
    "mode_commit", "mode_validation", "preview_mode_switch", "preview_switch_clicks", "dsl_validation", "preview_render", "preview_edit_history", "inspector_layout", "preview_feedback",
)


def validate_locked_sdl_cache(evidence: dict) -> list[str]:
    failures = []
    if evidence.get("sharing_violation") != 32 or evidence.get("lock_held_during_process") is not True:
        failures.append("SDL2 cache was not held under a verified Windows sharing lock")
    if evidence.get("archive_unchanged") is not True:
        failures.append("Locked SDL2 archive was changed or removed")
    if evidence.get("unexpected_entries") != []:
        failures.append("Native validation created SDL2 cache files instead of using the bundled runtime")
    if evidence.get("lock_released") is not True:
        failures.append("SDL2 cache test lock was not released")
    if evidence.get("error"):
        failures.append("SDL2 cache evidence failed: " + str(evidence["error"]))
    return failures


@contextmanager
def _locked_sdl_cache(data_dir: Path):
    """Lock only a newly created verification fixture, never the user's cache."""
    import ctypes
    from ctypes import wintypes
    from infrastructure.lvgl_simulator import SDL2_RUNTIME

    if os.name != "nt":
        raise ValueError("--locked-sdl-cache requires Windows")
    cache_dir = data_dir / "runtime" / "sdl2"
    cache_dir.mkdir(parents=True, exist_ok=False)
    archive = cache_dir / f".{SDL2_RUNTIME['directory']}.tar.gz"
    contents = b"editor-workflow locked stale SDL2 cache fixture\n"
    archive.write_bytes(contents)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    invalid_handle = ctypes.c_void_p(-1).value
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = create_file(str(archive), 0x80000000, 0x1, None, 3, 0x80, None)
    if handle == invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    evidence = {
        "archive": str(archive), "expected_sha256": hashlib.sha256(contents).hexdigest(),
        "sharing_violation": None, "lock_held_during_process": False,
        "archive_unchanged": False, "unexpected_entries": None, "lock_released": False,
    }
    try:
        # Opening with GENERIC_WRITE | DELETE must fail without mutating the file.
        probe = create_file(str(archive), 0x40000000 | 0x00010000, 0x7, None, 3, 0x80, None)
        if probe != invalid_handle:
            close_handle(probe)
            raise RuntimeError("Windows did not deny writing/deleting the SDL2 cache fixture")
        evidence["sharing_violation"] = ctypes.get_last_error()
        if evidence["sharing_violation"] != 32:
            raise ctypes.WinError(evidence["sharing_violation"])
        evidence["lock_held_during_process"] = True
        yield evidence
    finally:
        try:
            actual = archive.read_bytes()
            evidence["actual_sha256"] = hashlib.sha256(actual).hexdigest()
            evidence["archive_unchanged"] = actual == contents
            evidence["unexpected_entries"] = sorted(
                str(path.relative_to(cache_dir)) for path in cache_dir.rglob("*") if path != archive
            )
        except OSError as exc:
            evidence["error"] = str(exc)
        finally:
            evidence["lock_released"] = bool(close_handle(handle))
        evidence["ok"] = not validate_locked_sdl_cache(evidence)


def build_scenario(*, native_validation: bool = False) -> dict:
    from scripts.benchmarks.bench_editor_scale import build_multi_page_spec

    project = build_multi_page_spec(12, 2)
    project["project"] = "editor_workflow_acceptance"
    for page in project["pages"]:
        for index, widget in enumerate(page["widgets"]):
            widget.update(x=24 + index % 2 * 136, y=24 + index // 2 * 48, width=120, height=36)
    project["pages"][0]["widgets"].append({
        "id": "workflow_switch", "type": "switch", "checked": False,
        "x": 300, "y": 24, "width": 56, "height": 28,
    })
    project["pages"][1]["widgets"][0]["style"] = {"bg_color": "#cc2244"}
    return {
        "schema": "agent-gui-webview2-automation-v1", "kind": "editor-workflow",
        "native_validation": native_validation,
        "project_color": True,
        "run_id": uuid.uuid4().hex,
        "viewport": {"width": 1440, "height": 900, "dpi_percent": 125},
        "project": project,
    }


def validate_workflow(report: dict, run_id: str, *, native_validation: bool = False) -> list[str]:
    startup = host_startup_failure(report)
    if startup is not None:
        return [ENVIRONMENT_FAILURE + startup]
    failures = []
    host = report.get("host") if isinstance(report.get("host"), dict) else {}
    if host.get("error"):
        failures.append("WebView2 host failed: " + str(host["error"]))
    browser = _browser_report(report)
    if browser.get("ok") is not True:
        failures.append("Editor workflow failed: " + str(browser.get("error") or "missing successful browser result"))
    if browser.get("run_id") != run_id:
        failures.append("Browser run_id does not match this invocation")
    if browser.get("kind") != "editor-workflow":
        failures.append("Browser did not execute the editor-workflow scenario")
    if browser.get("browser_errors"):
        failures.append("Uncaught browser errors: " + json.dumps(browser["browser_errors"], ensure_ascii=False))
    checks = browser.get("checks") if isinstance(browser.get("checks"), dict) else {}
    required = REQUIRED_CHECKS + (("native_validation",) if native_validation else ())
    for name in required:
        check = checks.get(name)
        if not isinstance(check, dict) or check.get("ok") is not True:
            failures.append("Missing or failed workflow check: " + name)
    usage = checks.get("component_impact", {})
    if not isinstance(usage, dict) or (usage.get("pages"), usage.get("instances"), usage.get("page"),
                                      usage.get("path")) != (2, 3, "settings", ["outer", "inner"]):
        failures.append("Missing shared definition impact or nested instance location")
    guide = checks.get("getting_started", {})
    if (not isinstance(guide, dict) or guide.get("widget") != "save"
            or not all(isinstance(guide.get(key), (float, int)) for key in ("before_x", "after_x"))
            or guide.get("before_x") == guide.get("after_x") or not isinstance(guide.get("actions"), list)
            or "open_example" not in guide["actions"]
            or any(name in guide["actions"] for name in ("install_native_sdk", "start_simulator"))):
        failures.append("Missing the no-SDK example drag or unexpected native operation")
    kernels = checks.get("preview_kernels")
    if isinstance(kernels, dict) and kernels.get("ok") is True:
        runs = kernels.get("runs")
        if (not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs)
                or [run.get("release") for run in runs] != ["8.4.0", "9.5.0", "8.4.0"]
                or any(run.get("clicks") != 1 or run.get("resting") != [33, 105, 173, 255]
                       or run.get("pressed") != [24, 207, 90, 255] for run in runs)
                or any(type(run.get("dragged_value")) is not int or not 60 < run["dragged_value"] <= 100
                       for run in runs[:2])):
            failures.append("Missing or stale dual-SDK framebuffer and input evidence")
    history = checks.get("preview_edit_history")
    if not isinstance(history, dict) or history.get("final_rgba") != [206, 32, 66, 255]:
        failures.append("The redone #CC2244 fill did not produce its opaque RGB565 framebuffer color")
    frontend = browser.get("frontend") if isinstance(browser.get("frontend"), dict) else {}
    requested = frontend.get("requested_generation")
    painted = frontend.get("painted_generation")
    revision = browser.get("revision")
    if not isinstance(requested, (int, float)) or not math.isfinite(requested) or painted != requested:
        failures.append("Final preview did not paint the requested generation")
    if (not isinstance(revision, (int, float)) or revision <= 0
            or frontend.get("scene_document_revision") != revision or frontend.get("painted_document_revision") != revision):
        failures.append("Final preview does not represent the current document revision")
    preview_check = checks.get("preview_render") or {}
    program = preview_check.get("program") if isinstance(preview_check, dict) else None
    if not isinstance(program, dict) or program.get("document_revision") != revision or program.get("generation") != painted:
        failures.append("The current document's compiled program has not been painted")
    return failures


def _published_palette_color(delivery: Path, generated: str, widget: str) -> bool:
    """Follow the edited button's main style into the shared const style pool."""
    color = "LV_COLOR_MAKE(0xCC, 0x22, 0x44)"
    if f"lv_obj_set_style_bg_color(page->{widget}, {color}," in generated:
        return True
    pool = delivery / "ui_styles.c"
    if not pool.is_file():
        return False
    definitions = pool.read_text(encoding="utf-8")
    for symbol in re.findall(rf"lv_obj_add_style\(page->{re.escape(widget)}, (?:\(lv_style_t \*\))?&(ui_style_\w+), LV_PART_MAIN\);", generated):
        props = re.search(rf"\b{symbol}_props\[\] = \{{(.*?)\n\}};", definitions, re.DOTALL)
        if (props and f"LV_STYLE_CONST_INIT({symbol}, (void *){symbol}_props);" in definitions
                and f"UI_STYLE_PROPERTY(LV_STYLE_BG_COLOR), {{ .color = {color}" in props.group(1)):
            return True
    return False


def _publication_errors(run_dir: Path, scenario: dict, report: dict) -> list[str]:
    browser = _browser_report(report)
    if scenario.get("guide_folder"):
        example = Path(scenario["guide_folder"])
        if (not browser.get("checks", {}).get("getting_started", {}).get("exported")
                or not (example / "pages/ui_page_basic.c").is_file() or not (example / "ui_manifest.json").is_file()):
            return ["Guided example did not produce its C page and manifest"]
    proof = (browser.get("checks") or {}).get("publication") or {}
    revision = browser.get("revision")
    if not (proof.get("ok") and isinstance(revision, int) and revision > 0
            and proof.get("saved_revision") == proof.get("exported_revision") == revision):
        return ["Save and export did not acknowledge the same project revision"]
    initial = scenario["project"]["pages"][0]
    page, widget = initial["name"], initial["widgets"][0]["id"]
    target = proof.get("widget_text")
    if not isinstance(target, str) or not target or target == initial["widgets"][0]["text"]:
        return ["Publication check did not edit the fixture's button text"]
    saved = _read_report(run_dir / "project.json")
    widgets = [w for p in saved.get("pages", []) if p.get("name") == page for w in p.get("widgets", [])]
    if not any(w.get("id") == widget and w.get("text") == target for w in widgets):
        return ["Saved project does not contain the edit acknowledged by WebView2"]
    delivery = run_dir / "delivery"
    generated = (delivery / "pages" / f"ui_page_{page}.c").read_text(encoding="utf-8")
    if not any(w.get("id") == widget and w.get("style", {}).get("bg_color") == "#CC2244" for w in widgets):
        return ["Saved project does not contain the color applied from the palette"]
    if not _published_palette_color(delivery, generated, widget):
        return ["Published C page does not contain the saved palette color"]
    # LVGL code can express Unicode as a literal or as explicit UTF-8 bytes.
    if target not in generated and c_utf8_string(target) not in generated:
        return ["Published C page does not contain the saved button text"]
    if (delivery / "user" / "ui_user_hooks.c").read_bytes() != (run_dir / "original-hook.c").read_bytes():
        return ["Regeneration changed the application's hand-written hook"]
    return []


def verify_workflow(*, output: Path, exe: Path | None = None, timeout: float = 120,
                    native_validation: bool = False, locked_sdl_cache: bool = False,
                    publication: bool = False) -> dict:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    if locked_sdl_cache and not native_validation:
        raise ValueError("--locked-sdl-cache requires --native-validation")
    if locked_sdl_cache and os.name != "nt":
        raise ValueError("--locked-sdl-cache requires Windows")
    output = Path(output).resolve()
    run_dir = output / ("run-" + uuid.uuid4().hex)
    run_dir.mkdir(parents=True, exist_ok=False)
    summary = {"ok": False, "run_dir": str(run_dir), "native_validation": native_validation,
               "locked_sdl_cache": locked_sdl_cache, "errors": []}
    try:
        if exe is not None:
            exe = Path(exe).resolve()
            if not exe.is_file():
                raise FileNotFoundError(f"Executable is missing: {exe}")
            launch = [str(exe)]
            cwd = exe.parent
        else:
            launch = [sys.executable, str(ROOT / "ui_editor.py")]
            cwd = ROOT
        scenario = build_scenario(native_validation=native_validation)
        if publication:
            project = run_dir / "project.json"
            project.write_text(json.dumps(scenario["project"], ensure_ascii=False, indent=2), encoding="utf-8")
            delivery = run_dir / "delivery"
            hook = delivery / "user" / "ui_user_hooks.c"
            hook.parent.mkdir(parents=True)
            original = (b'#include "ui_user_hooks.h"\r\n/* Firmware-owned callback registration */\r\n'
                        b'void ui_user_hooks_configure(ui_project_hooks_t *hooks) { (void)hooks; }\r\n')
            hook.write_bytes(original)
            (run_dir / "original-hook.c").write_bytes(original)
            scenario["publication"] = {"document": str(project), "output": str(delivery)}
            scenario["guide_folder"] = str(run_dir / "guided-example")
        scenario["native_timeout_ms"] = max(1000, (timeout - 10) * 1000)
        scenario_path = run_dir / "scenario.json"
        scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report_path = run_dir / "host-result.json"
        screenshots = run_dir / "screenshots"
        screenshots.mkdir()
        env = dict(os.environ)
        data_dir = run_dir / "user-data"
        env["AGENT_GUI_DATA_DIR"] = str(data_dir)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        with _locked_sdl_cache(data_dir) if locked_sdl_cache else nullcontext(None) as cache_evidence:
            if cache_evidence is not None:
                summary["locked_sdl_cache_evidence"] = cache_evidence
            process = _run_process(
                launch + ["--automation-scenario", str(scenario_path),
                          "--automation-result", str(report_path),
                          "--automation-screenshots", str(screenshots),
                          "--automation-timeout", str(timeout)],
                cwd=cwd, env=env, timeout=timeout + 30, log_prefix=run_dir / "automation",
            )
        if cache_evidence is not None:
            summary["errors"].extend(validate_locked_sdl_cache(cache_evidence))
        summary.update(process=process, scenario=str(scenario_path), report_path=str(report_path), screenshots=str(screenshots))
        if process["timed_out"]:
            summary["errors"].append("Editor workflow process timed out")
        elif process["exit_code"] != 0:
            summary["errors"].append(f"Editor process exited with {process['exit_code']}")
        report = _read_report(report_path)
        summary["report"] = report
        summary["errors"].extend(validate_workflow(report, scenario["run_id"], native_validation=native_validation))
        summary["environment_failure"] = host_startup_failure(report) is not None
        if not summary["environment_failure"]:  # otherwise nothing ran: no output to check
            if publication:
                summary["errors"].extend(_publication_errors(run_dir, scenario, report))
            screenshot = screenshots / "webview2-final.png"
            if not screenshot.is_file() or screenshot.stat().st_size == 0:
                summary["errors"].append("Final WebView2 screenshot is missing")
        summary["ok"] = not summary["errors"]
    except (OSError, ValueError, RuntimeError) as exc:
        summary["errors"].append(str(exc))
    finally:
        result = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
        (run_dir / "verification.json").write_text(result, encoding="utf-8")
        (output / "verification.json").write_text(result, encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, help="Test a freshly rebuilt executable instead of source")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "editor_workflow")
    parser.add_argument("--timeout", type=float, help="Timeout in seconds (default: 120, or 240 with native validation)")
    parser.add_argument("--native-validation", action="store_true", help="Also build, start and stop the real native simulator through the editor")
    parser.add_argument("--publication", action="store_true", help="Save and export a real isolated project, then compare disk outputs")
    parser.add_argument("--locked-sdl-cache", action="store_true", help="Hold a real Windows sharing lock on an isolated stale SDL2 archive and verify native validation uses the bundled runtime (requires --native-validation)")
    args = parser.parse_args(argv)
    try:
        timeout = args.timeout if args.timeout is not None else (240 if args.native_validation else 120)
        result = verify_workflow(output=args.output, exe=args.exe, timeout=timeout,
                                 native_validation=args.native_validation, locked_sdl_cache=args.locked_sdl_cache,
                                 publication=args.publication)
    except (OSError, ValueError) as exc:
        print(f"Editor workflow verification failed: {exc}", file=sys.stderr)
        return 1
    if result.get("environment_failure"):
        print(f"Editor workflow could not run in this session: {result['run_dir']}")
        print("Run it again from a normal (non-elevated) interactive desktop session.", file=sys.stderr)
    else:
        print(f"Editor workflow {'passed' if result['ok'] else 'failed'}: {result['run_dir']}")
    for error in result["errors"]:
        print("- " + error, file=sys.stderr)
    if result["ok"]:
        return 0
    return EXIT_ENVIRONMENT if result.get("environment_failure") else 1


if __name__ == "__main__":
    raise SystemExit(main())
