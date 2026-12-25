"""Verify a packaged Windows editor with its self-test, optional Native SDK overlay, and WebView2 automation.

Example:
  python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --skip-ui
  python scripts/verify_windows_package.py --exe build/windows/dist/LVGLGui/LVGLGui.exe --native-sdk build/windows/LVGLGui-native-sdk-windows-x64.zip --verify-native-compile --skip-ui

Every invocation keeps its reports, logs and screenshots in a separate run folder.
The verifier never prepares, repairs or downloads runtime dependencies over the network.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.automation.webview2_automation import _read_report, _run_process, build_scenario, validate_report
from domain.lvgl_targets import TARGETS


def _release_errors(report: dict, *, native: bool) -> list[str]:
    """An older, single-kernel package cannot satisfy the current release gate."""
    checks = report.get("checks", {})
    errors = []
    generators = checks.get("generators", {}).get("detail", {})
    for release, target in TARGETS.items():
        result = checks.get("preview_" + release, {})
        preview = result.get("detail", {})
        if (result.get("ok") is not True or preview.get("release") != release or preview.get("mode") != "wasm"
                or preview.get("clicks") != 1 or preview.get("retry") is not True or not preview.get("frame_sha256")):
            errors.append(f"Missing or incorrect LVGL {release} preview, retry or first click")
        if not isinstance(generators, dict) or generators.get(release) != list(range(2, target.max_generator_api + 1)):
            errors.append(f"Missing C generation evidence for LVGL {release}")
        if native:
            compiled = report.get("native_compiles", {}).get(release, {})
            if (compiled.get("release") != release or not compiled.get("sha256")
                    or int(compiled.get("size_bytes", 0)) <= 0):
                errors.append(f"Missing native executable for LVGL {release}")
    if native and report.get("native_compile_verified") is not True:
        errors.append("Native compilation was not verified for all supported releases")
    return errors


def _build_scenario(*, large_project: bool = False) -> dict:
    # Package acceptance exercises all interactions with a bounded fixture.
    # The larger fixture is also a smoke test, not an absolute performance run.
    scenario = build_scenario(rounds=1, stress_cycles=1)
    if not large_project:
        for page in scenario["project"]["pages"]:
            page["widgets"] = page["widgets"][:50]
    return scenario


def verify_package(
    exe: Path,
    *,
    output: Path,
    timeout: float = 180,
    skip_ui: bool = False,
    large_project: bool = False,
    native_sdk: Path | None = None,
    require_native_sdk: bool = False,
    verify_native_compile: bool = False,
) -> dict:
    exe = Path(exe).resolve()
    output = Path(output).resolve()
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    run_dir = output / ("run-" + uuid.uuid4().hex)
    run_dir.mkdir(parents=True, exist_ok=False)
    summary: dict = {
        "ok": False,
        "exe": str(exe),
        "run_dir": str(run_dir),
        "skip_ui": skip_ui,
        "large_project": large_project,
        "native_sdk": str(Path(native_sdk).resolve()) if native_sdk else None,
        "errors": [],
    }
    env = dict(os.environ)
    env["AGENT_GUI_DATA_DIR"] = str(run_dir / "user-data")
    env["PYTHONUTF8"] = "1"
    try:
        if not exe.is_file():
            raise FileNotFoundError(f"Packaged executable is missing: {exe}")

        self_test_path = run_dir / "self-test.json"
        self_test_cmd = [str(exe), "--self-test-json", str(self_test_path)]
        if require_native_sdk and native_sdk is None:
            self_test_cmd.append("--require-native-sdk")
        if verify_native_compile and native_sdk is None:
            self_test_cmd.append("--verify-native-compile")

        self_test_process = _run_process(
            self_test_cmd,
            cwd=exe.parent, env=env, timeout=timeout, log_prefix=run_dir / "self-test",
        )
        summary["self_test"] = {"process": self_test_process, "report_path": str(self_test_path)}
        if self_test_process["timed_out"]:
            summary["errors"].append("Packaged self-test timed out")
        elif self_test_process["exit_code"] != 0:
            summary["errors"].append(f"Packaged self-test exited with {self_test_process['exit_code']}")
        self_test = _read_report(self_test_path)
        summary["self_test"]["report"] = self_test
        if self_test.get("ok") is not True:
            summary["errors"].append("Packaged self-test failed: " + json.dumps(self_test.get("errors", []), ensure_ascii=False))
        if self_test.get("frozen") is not True:
            summary["errors"].append("Self-test did not run from a frozen executable")
        summary["errors"].extend(_release_errors(self_test, native=verify_native_compile and native_sdk is None))
        if summary["errors"]:
            return summary

        if native_sdk is not None:
            sdk_archive = Path(native_sdk).resolve()
            if not sdk_archive.is_file():
                raise FileNotFoundError(f"Companion Native SDK archive is missing: {sdk_archive}")
            install_proc = _run_process(
                [str(exe), "install-sdk", str(sdk_archive), "--json"],
                cwd=exe.parent, env=env, timeout=timeout, log_prefix=run_dir / "sdk-install",
            )
            summary["native_sdk_install"] = {"process": install_proc, "archive": str(sdk_archive)}
            if install_proc["timed_out"]:
                summary["errors"].append("Offline Native SDK installation timed out")
                return summary
            if install_proc["exit_code"] != 0:
                summary["errors"].append(f"Offline Native SDK installation exited with {install_proc['exit_code']}")
                return summary

            sdk_self_test_path = run_dir / "self-test-with-sdk.json"
            sdk_cmd = [str(exe), "--self-test-json", str(sdk_self_test_path), "--require-native-sdk"]
            if verify_native_compile:
                sdk_cmd.append("--verify-native-compile")
            sdk_proc = _run_process(
                sdk_cmd,
                cwd=exe.parent, env=env, timeout=max(timeout, 240), log_prefix=run_dir / "self-test-with-sdk",
            )
            summary["self_test_with_sdk"] = {"process": sdk_proc, "report_path": str(sdk_self_test_path)}
            if sdk_proc["timed_out"]:
                summary["errors"].append("Post-SDK self-test timed out")
            elif sdk_proc["exit_code"] != 0:
                summary["errors"].append(f"Post-SDK self-test exited with {sdk_proc['exit_code']}")
            sdk_report = _read_report(sdk_self_test_path)
            summary["self_test_with_sdk"]["report"] = sdk_report
            if sdk_report.get("ok") is not True:
                summary["errors"].append("Post-SDK self-test failed: " + json.dumps(sdk_report.get("errors", []), ensure_ascii=False))
            if sdk_report.get("native_sdk_state") != "installed":
                summary["errors"].append(f"Expected native_sdk_state='installed' after SDK overlay, got {sdk_report.get('native_sdk_state')!r}")
            if sdk_report.get("frozen") is not True:
                summary["errors"].append("Post-SDK test did not run from a frozen executable")
            summary["errors"].extend(_release_errors(sdk_report, native=verify_native_compile))
            if summary["errors"]:
                return summary

        if skip_ui:
            summary["ok"] = True
            return summary

        scenario = _build_scenario(large_project=large_project)
        summary["fixture_widgets"] = sum(len(page.get("widgets", [])) for page in scenario.get("project", {}).get("pages", []))
        scenario_path = run_dir / "scenario.json"
        scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
        result_path = run_dir / "host-result.json"
        screenshots = run_dir / "screenshots"
        screenshots.mkdir()
        automation_process = _run_process(
            [str(exe), "--automation-scenario", str(scenario_path),
             "--automation-result", str(result_path), "--automation-screenshots", str(screenshots),
             "--automation-timeout", str(timeout)],
            cwd=exe.parent, env=env, timeout=timeout + 30, log_prefix=run_dir / "automation",
        )
        summary["automation"] = {
            "process": automation_process, "scenario": str(scenario_path),
            "report_path": str(result_path), "screenshots": str(screenshots),
        }
        if automation_process["timed_out"]:
            summary["errors"].append("Packaged editor automation timed out")
        elif automation_process["exit_code"] != 0:
            summary["errors"].append(f"Packaged editor exited with {automation_process['exit_code']}")
        report = _read_report(result_path)
        summary["automation"]["report"] = report
        summary["errors"].extend(validate_report(report, scenario=scenario))
        screenshot = screenshots / "webview2-final.png"
        if not screenshot.is_file() or screenshot.stat().st_size == 0:
            summary["errors"].append("Final WebView2 screenshot is missing")
        summary["ok"] = not summary["errors"]
        return summary
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        summary["errors"].append(str(exc))
        return summary
    finally:
        text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
        (run_dir / "verification.json").write_text(text, encoding="utf-8")
        (output / "verification.json").write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True, help="Packaged editor executable to verify")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "package_verify")
    parser.add_argument("--timeout", type=float, default=180, help="Per-stage self-test/automation timeout in seconds")
    parser.add_argument("--skip-ui", action="store_true", help="Only run the packaged executable's non-UI self-test")
    parser.add_argument("--large-project", action="store_true", help="Run the package smoke test with 2,000 widgets instead of 200")
    parser.add_argument("--native-sdk", type=Path, default=None, help="Companion Native SDK ZIP to install into isolated user data and verify")
    parser.add_argument("--require-native-sdk", action="store_true", help="Fail self-test if Native SDK is not installed")
    parser.add_argument("--verify-native-compile", action="store_true", help="Build both LVGL 8.4.0 and 9.5.0 native simulator binaries during self-test")
    args = parser.parse_args(argv)
    try:
        result = verify_package(
            args.exe,
            output=args.output,
            timeout=args.timeout,
            skip_ui=args.skip_ui,
            large_project=args.large_project,
            native_sdk=args.native_sdk,
            require_native_sdk=args.require_native_sdk,
            verify_native_compile=args.verify_native_compile,
        )
    except (OSError, ValueError) as exc:
        print(f"Package verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Package verification {'passed' if result['ok'] else 'failed'}: {result['run_dir']}")
    for error in result["errors"]:
        print("- " + error, file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
