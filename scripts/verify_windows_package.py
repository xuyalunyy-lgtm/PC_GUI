"""Verify a packaged Windows editor with its self-test and real WebView2 automation.

Example: python scripts/verify_windows_package.py --exe dist/LVGLGui/LVGLGui.exe
Every invocation keeps its reports, logs and screenshots in a separate run folder.
The verifier never prepares, repairs or downloads runtime dependencies.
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


def _build_scenario(*, large_project: bool = False) -> dict:
    # Package acceptance exercises all interactions with a bounded fixture.
    # The larger fixture is also a smoke test, not an absolute performance run.
    scenario = build_scenario(rounds=1, stress_cycles=1)
    if not large_project:
        for page in scenario["project"]["pages"]:
            page["widgets"] = page["widgets"][:50]
    return scenario


def verify_package(exe: Path, *, output: Path, timeout: float = 180, skip_ui: bool = False, large_project: bool = False) -> dict:
    exe = Path(exe).resolve()
    output = Path(output).resolve()
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")
    run_dir = output / ("run-" + uuid.uuid4().hex)
    run_dir.mkdir(parents=True, exist_ok=False)
    summary = {
        "ok": False, "exe": str(exe), "run_dir": str(run_dir),
        "skip_ui": skip_ui, "large_project": large_project, "errors": [],
    }
    env = dict(os.environ)
    env["AGENT_GUI_DATA_DIR"] = str(run_dir / "user-data")
    env["PYTHONUTF8"] = "1"
    try:
        if not exe.is_file():
            raise FileNotFoundError(f"Packaged executable is missing: {exe}")
        self_test_path = run_dir / "self-test.json"
        self_test_process = _run_process(
            [str(exe), "--self-test-json", str(self_test_path)],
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
    args = parser.parse_args(argv)
    try:
        result = verify_package(args.exe, output=args.output, timeout=args.timeout, skip_ui=args.skip_ui, large_project=args.large_project)
    except (OSError, ValueError) as exc:
        print(f"Package verification failed: {exc}", file=sys.stderr)
        return 1
    print(f"Package verification {'passed' if result['ok'] else 'failed'}: {result['run_dir']}")
    for error in result["errors"]:
        print("- " + error, file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
