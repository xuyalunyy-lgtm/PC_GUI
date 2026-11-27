#!/usr/bin/env python3
"""Run the release fixture through the real SDK WebView2 host.

This is intentionally separate from :mod:`bench_editor_scale`: the latter
isolates Python work, whereas this command records end-to-end browser evidence
that can be attached to a Windows release gate.
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bench_editor_scale import build_multi_page_spec


ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "artifacts" / "webview2"
ABSOLUTE_LIMITS: dict[str, float] = {
    "cold_start_to_editable_ms": 2000.0,
    "frontend.overlay_ms.p95": 33.0,
    "property_feedback": 80.0,
    "select": 150.0,
    "search": 150.0,
    "binding_preflight": 150.0,
    "source_explain": 150.0,
    "page_overlay": 250.0,
    "page_wasm": 1000.0,
    "long_frame_ratio": 0.05,
}


def build_scenario(*, rounds: int = 30, stress_cycles: int = 1000) -> dict[str, Any]:
    """Return the fixed 4 × 500 project and repeatable interaction contract."""
    project = build_multi_page_spec(2000, 4)
    # Keep the fixture size stable while reserving one real two-way textarea
    # for the WebView2 data-arbitration scenario.
    runtime_input = project["pages"][0]["widgets"][0]
    runtime_input.update({
        "type": "textarea", "text": "device initial", "width": 96, "height": 24,
        "binding": {"text": {"point": "automation.text", "mode": "two_way"}},
    })
    project["data_contract"] = {
        "version": 1,
        "points": [{
            "id": "automation.text", "type": "string", "access": "read_write",
            "ownership": "ui", "update": "push", "default": "device initial",
        }],
    }
    return {
        "schema": "agent-gui-webview2-automation-v1",
        "run_id": uuid.uuid4().hex,
        "viewport": {"width": 1440, "height": 900, "dpi_percent": 125},
        "warmup_rounds": 1,
        "rounds": max(1, int(rounds)),
        "stress_cycles": max(0, int(stress_cycles)),
        "project": project,
    }


def _number_at(data: dict[str, Any], dotted: str) -> float | None:
    current: Any = data
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    try:
        return float(current)
    except (TypeError, ValueError):
        return None


def _browser_report(report: dict[str, Any]) -> dict[str, Any]:
    browser = report.get("browser")
    # ExecuteScriptAsync normally returns object JSON.  Older WebView2 builds
    # may wrap it as a JSON string, so accept that shape without hiding errors.
    for _ in range(2):
        if not isinstance(browser, str):
            break
        try:
            browser = json.loads(browser)
        except json.JSONDecodeError:
            break
    return browser if isinstance(browser, dict) else {}


def validate_report(report: dict[str, Any], *, absolute: bool = False, baseline: dict[str, Any] | None = None) -> list[str]:
    """Return human-readable failures; an empty list is a passing report."""
    failures: list[str] = []
    host = report.get("host") if isinstance(report.get("host"), dict) else {}
    if host.get("error"):
        failures.append("SDK host reported an automation error: " + str(host["error"]).splitlines()[0])
    browser = _browser_report(report)
    if not browser:
        failures.append("browser automation result is missing")
        return failures
    if browser.get("ok") is not True:
        failures.append("browser automation did not finish successfully")
    if not browser.get("stale_guard_ok"):
        failures.append("stale page/preview guard did not hold")
    if not browser.get("data_arbitration_ok"):
        failures.append("runtime data arbitration did not preserve the UI/data ownership result")
    if not browser.get("revision_continuous"):
        failures.append("document revision was not continuous")
    if int(browser.get("revision", 0) or 0) <= 0:
        failures.append("no document revision was observed")

    if absolute:
        measured = {
            "cold_start_to_editable_ms": _number_at(browser, "cold_start_to_editable_ms"),
            "frontend.overlay_ms.p95": _number_at(browser, "frontend.overlay_ms.p95"),
            "property_feedback": _number_at(browser, "timings.property_feedback.p95_ms"),
            "select": _number_at(browser, "timings.select.p95_ms"),
            "search": _number_at(browser, "timings.search.p95_ms"),
            "binding_preflight": _number_at(browser, "timings.binding_preflight.p95_ms"),
            "source_explain": _number_at(browser, "timings.source_explain.p95_ms"),
            "page_overlay": _number_at(browser, "timings.page_overlay.p95_ms"),
            "page_wasm": _number_at(browser, "timings.page_wasm.p95_ms"),
            "long_frame_ratio": _number_at(browser, "long_frame_ratio"),
        }
        for name, limit in ABSOLUTE_LIMITS.items():
            value = measured.get(name)
            if value is None:
                failures.append(f"missing absolute metric: {name}")
            elif value > limit:
                failures.append(f"{name}={value:.3f} exceeds {limit:.3f}")

    if baseline:
        old_browser = _browser_report(baseline)
        for path in ("frontend.overlay_ms.p95", "timings.property_feedback.p95_ms", "timings.select.p95_ms", "timings.search.p95_ms"):
            current = _number_at(browser, path)
            previous = _number_at(old_browser, path)
            if current is not None and previous is not None and previous > 0 and current > previous * 1.15:
                failures.append(f"relative regression for {path}: {current:.3f} vs baseline {previous:.3f}")
    return failures


def markdown_summary(report: dict[str, Any], failures: list[str]) -> str:
    browser = _browser_report(report)
    host = report.get("host") if isinstance(report.get("host"), dict) else {}
    lines = [
        "# WebView2 自动化验收报告",
        "",
        "- 结果：" + ("通过" if not failures else "失败"),
        f"- 宿主耗时：{host.get('elapsed_ms', 0)} ms",
        f"- 宿主工作集：{host.get('working_set_bytes', 0)} bytes",
        f"- 文档 revision：{browser.get('revision', 0)}",
        f"- 压力循环：{browser.get('stress_cycles', 0)}",
        "",
        "| 指标 | P95 / 值 |",
        "|---|---:|",
    ]
    for label, path in (
        ("Overlay", "frontend.overlay_ms.p95"),
        ("属性本地反馈", "timings.property_feedback.p95_ms"),
        ("属性内核确认", "timings.property_commit.p95_ms"),
        ("选择", "timings.select.p95_ms"),
        ("树搜索", "timings.search.p95_ms"),
        ("绑定预检查", "timings.binding_preflight.p95_ms"),
        ("来源展开", "timings.source_explain.p95_ms"),
        ("切页 Overlay", "timings.page_overlay.p95_ms"),
        ("切页 WASM", "timings.page_wasm.p95_ms"),
        ("长帧比例", "long_frame_ratio"),
    ):
        value = _number_at(browser, path)
        lines.append(f"| {label} | {value:.3f} |" if value is not None else f"| {label} | 未记录 |")
    if failures:
        lines.extend(["", "## 失败原因", ""] + [f"- {item}" for item in failures])
    return "\n".join(lines) + "\n"


def run_automation(
    *, out_dir: Path = DEFAULT_OUT, rounds: int = 30, stress_cycles: int = 1000,
    timeout_sec: float = 240.0, absolute: bool = False, baseline: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    if platform.system() != "Windows":
        raise RuntimeError("真实 WebView2 自动化只能在 Windows 上运行")
    out_dir = Path(out_dir).resolve()
    scenario = build_scenario(rounds=rounds, stress_cycles=stress_cycles)
    run_id = str(scenario["run_id"])
    shots = out_dir / "screenshots" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    scenario_path = out_dir / f"scenario-{run_id}.json"
    host_result = out_dir / f"host-result-{run_id}.json"
    scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
    command = [
        sys.executable, str(ROOT / "ui_editor.py"),
        "--automation-scenario", str(scenario_path),
        "--automation-result", str(host_result),
        "--automation-screenshots", str(shots),
        "--automation-timeout", str(timeout_sec),
    ]
    completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=timeout_sec + 45, check=False)
    if not host_result.is_file():
        raise RuntimeError("automation host did not produce a result file\n" + (completed.stderr or completed.stdout)[-2000:])
    report = json.loads(host_result.read_text(encoding="utf-8-sig"))
    browser = _browser_report(report)
    if browser and browser.get("run_id") != run_id:
        raise RuntimeError("automation result run_id does not match this invocation")
    report["harness"] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "command_exit_code": completed.returncode,
        "rounds": rounds,
        "stress_cycles": stress_cycles,
        "platform": platform.platform(),
    }
    baseline_report = json.loads(Path(baseline).read_text(encoding="utf-8")) if baseline else None
    failures = validate_report(report, absolute=absolute, baseline=baseline_report)
    if completed.returncode != 0:
        failures.append(f"ui_editor.py exited with {completed.returncode}")
    (out_dir / "webview2_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "webview2_report.md").write_text(markdown_summary(report, failures), encoding="utf-8")
    return report, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行真实 WebView2 自动化验收")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--stress-cycles", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--absolute", action="store_true", help="启用专用性能 Runner 的绝对门槛")
    parser.add_argument("--baseline", type=Path, help="用于通用 Runner 的相对退化比较报告")
    args = parser.parse_args(argv)
    try:
        _report, failures = run_automation(
            out_dir=args.out, rounds=args.rounds, stress_cycles=args.stress_cycles,
            timeout_sec=args.timeout, absolute=args.absolute, baseline=args.baseline,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        print("WebView2 automation failed:", exc, file=sys.stderr)
        return 1
    if failures:
        print("WebView2 automation gate failed:\n- " + "\n- ".join(failures), file=sys.stderr)
        return 1
    print("WebView2 automation gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
