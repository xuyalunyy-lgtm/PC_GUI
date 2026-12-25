#!/usr/bin/env python3
"""Run the release fixture through the real SDK WebView2 host.

This is intentionally separate from :mod:`scripts.benchmarks.bench_editor_scale`: the latter
isolates Python work, whereas this command records end-to-end browser evidence
that can be attached to a Windows release gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.benchmarks.bench_editor_scale import build_multi_page_spec


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "artifacts" / "webview2"
PERFORMANCE_ROUNDS = 30
PERFORMANCE_STRESS_CYCLES = 1000
RESIZES_PER_ROUND = 8
ROUND_METRICS = (
    "property_feedback", "property_commit", "select", "search", "binding_preflight",
    "source_explain", "page_overlay", "page_wasm", "navigation",
)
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


def build_scenario(*, rounds: int = PERFORMANCE_ROUNDS, stress_cycles: int = PERFORMANCE_STRESS_CYCLES,
                   layout: str = "release", release: str = "9.5.0") -> dict[str, Any]:
    """Build the 9.5 release workload or a matched 2,000-widget scale workload."""
    if rounds < 1 or stress_cycles < 0:
        raise ValueError("Use at least one round and a nonnegative stress operation count")
    if layout not in ("release", "4x500", "1x2000") or release not in ("8.4.0", "9.5.0"):
        raise ValueError("Unknown workload or SDK release")
    if layout == "release" and release != "9.5.0":
        raise ValueError("The release workload uses LVGL 9 data contracts. Select a scale layout for LVGL 8.")
    project = build_multi_page_spec(2000, 1 if layout == "1x2000" else 4)
    scenario = {
        "schema": "agent-gui-webview2-automation-v1",
        "run_id": uuid.uuid4().hex,
        "viewport": {"width": 1440, "height": 900, "dpi_percent": 125},
        "rounds": rounds, "stress_cycles": stress_cycles, "project": project,
    }
    if layout != "release":
        project.update(lvgl_version=release[0], lvgl_release=release)
        return {**scenario, "kind": "scale-matrix", "layout": layout}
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
    return scenario


def _run_process(command: list[str], *, cwd: Path, env: dict[str, str], timeout: float, log_prefix: Path,
                 sample_memory: bool = False) -> dict:
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
    started = time.monotonic()
    timed_out = False
    sampler = None
    with log_prefix.with_suffix(".stdout.log").open("wb") as stdout, log_prefix.with_suffix(".stderr.log").open("wb") as stderr:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=stdout, stderr=stderr, startupinfo=startupinfo)
        try:
            if sample_memory:
                from scripts.automation.windows_memory import WorkingSetSampler
                sampler = WorkingSetSampler(process.pid)
                deadline = started + timeout
                while process.poll() is None and time.monotonic() < deadline:
                    sampler.sample()
                    try:
                        process.wait(timeout=0.25)
                    except subprocess.TimeoutExpired:
                        pass
                exit_code = process.wait(timeout=max(0, deadline - time.monotonic()))
            else:
                exit_code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            # Only terminate the process tree started by this verifier. Killing
            # the launcher alone can leave the WebView2 host running on Windows.
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=10, check=False, startupinfo=startupinfo,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if process.poll() is None:
                process.kill()
            exit_code = process.wait(timeout=10)
    return {
        "command": command,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
        "stdout": str(log_prefix.with_suffix(".stdout.log")),
        "stderr": str(log_prefix.with_suffix(".stderr.log")),
        **({"tree_peak_working_set_bytes": sampler.peak, "tree_samples": sampler.samples,
            "tree_max_processes": sampler.processes} if sampler else {}),
    }


def _read_report(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Report must be a JSON object: {path}")
    return data


def _at(data: dict[str, Any], dotted: str) -> Any:
    for part in dotted.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


def _number_at(data: dict[str, Any], dotted: str) -> float | None:
    value = _at(data, dotted)
    if type(value) not in (float, int):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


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


ENVIRONMENT_FAILURE = "WebView2 could not start in this session, so no editor check ran (an environment problem, not a product failure): "


def host_startup_failure(report: dict[str, Any]) -> str | None:
    """The host's explanation when WebView2 failed before the editor page ran, else None.

    Such a run says nothing about the editor: the session cannot start a
    WebView2 browser at all (elevated or remote session, security software,
    broken runtime), and every browser-side check is simply absent.
    """
    host = report.get("host")
    if not isinstance(host, dict) or not host.get("error") or _browser_report(report):
        return None
    hint = host.get("hint")
    return str(hint).replace("\n", " ").strip() if hint else str(host["error"]).partition("\n")[0]


def validate_report(report: dict[str, Any], *, scenario: dict[str, Any], absolute: bool = False) -> list[str]:
    """Check observed behavior and samples against the scenario sent to the SDK host."""
    startup = host_startup_failure(report)
    if startup is not None:
        return [ENVIRONMENT_FAILURE + startup]
    failures: list[str] = []
    host = report.get("host")
    if not isinstance(host, dict) or "error" not in host:
        failures.append("SDK host result is missing")
    elif host["error"] is not None:
        failures.append("SDK host reported an automation error: " + str(host["error"]).partition("\n")[0])
    browser = _browser_report(report)
    if not browser:
        return failures + ["browser automation result is missing"]
    if browser.get("run_id") != scenario["run_id"]:
        return failures + ["automation result run_id does not match this invocation"]
    if browser.get("ok") is not True:
        failures.append("browser automation did not finish successfully: " + str(browser.get("error") or "no error detail"))
        return failures
    matrix = scenario.get("kind") == "scale-matrix"
    for key, message in (
        ("stale_guard_ok", "stale page/preview guard did not hold"),
        ("data_arbitration_ok", "runtime data arbitration did not preserve the UI/data ownership result"),
        ("revision_continuous", "document revision was not continuous"),
    ):
        if key == "data_arbitration_ok" and matrix:
            continue
        if browser.get(key) is not True:
            failures.append(message)
    errors = browser.get("browser_errors")
    if not isinstance(errors, list):
        failures.append("browser error evidence is missing")
    elif errors:
        failures.append("Browser reported uncaught errors: " + json.dumps(errors, ensure_ascii=False))
    if _at(browser, "bridge.transport") != "webview2":
        failures.append("SDK WebView2 transport was not observed")
    discontinuities = _at(browser, "bridge.revision_discontinuities")
    if type(discontinuities) is not int or discontinuities != 0:
        failures.append("bridge revision continuity evidence is missing or shows a discontinuity")

    revision = browser.get("revision")
    frontend = browser.get("frontend")
    if type(revision) is not int or revision < 1:
        failures.append("no document revision was observed")
    if not isinstance(frontend, dict) or not (
        frontend.get("frame_current") is True
        and frontend.get("scene_document_revision") == frontend.get("painted_document_revision") == revision
        and type(frontend.get("requested_generation")) is int and frontend["requested_generation"] > 0
        and frontend.get("painted_generation") == frontend["requested_generation"]
        and type(frontend.get("scene_runtime_revision")) is int and frontend["scene_runtime_revision"] >= 0
        and frontend.get("painted_runtime_revision") == frontend["scene_runtime_revision"]
        and isinstance(frontend.get("scene_page"), str) and frontend["scene_page"]
        and frontend["scene_page"] == browser.get("active_page")
        and frontend.get("painted_page") == frontend["scene_page"]
        and isinstance(frontend.get("scene_resource_scope"), str) and frontend["scene_resource_scope"]
        and frontend.get("painted_resource_scope") == frontend["scene_resource_scope"]
    ):
        failures.append("final WASM frame does not match the current document, page, generation, runtime revision and resource scope")

    rounds = scenario["rounds"]
    metrics = list(ROUND_METRICS)
    if matrix:
        metrics.remove("binding_preflight")
        metrics.remove("source_explain")
        if len(scenario["project"]["pages"]) == 1:
            metrics.remove("page_overlay")
            metrics.remove("page_wasm")
        metrics.extend(("property_wasm", "resize_wasm"))
        release = scenario["project"]["lvgl_release"]
        if (browser.get("scale_matrix_version") != 1 or browser.get("release") != release
                or _at(browser, "frontend.scene_lvgl_release") != release
                or _at(browser, "frontend.painted_lvgl_release") != release):
            failures.append("wrong SDK or missing scale-matrix instrumentation")
        if (browser.get("reorder_undo_ok") is not True or type(browser.get("rollback_checks")) is not int
                or browser["rollback_checks"] != scenario["stress_cycles"] // 5):
            failures.append("missing reorder or stress undo/redo evidence")
        if any(_at(browser, f"timings.{key}") is not None for key in set(ROUND_METRICS) - set(metrics)):
            failures.append("unexpected metrics from a different workload")
        for key in ("final_frame_ms", "timings.property_wasm.p95_ms", "timings.resize_wasm.p95_ms"):
            if _number_at(browser, key) is None:
                failures.append(f"missing WASM timing: {key}")
    for path, expected in (
        ("rounds", rounds), ("stress_cycles", scenario["stress_cycles"]),
        *((f"timings.{name}.count", rounds) for name in metrics),
        ("timings.resize.count", rounds * RESIZES_PER_ROUND),
    ):
        actual = _at(browser, path)
        if type(actual) is not int or actual != expected:
            failures.append(f"{path}: expected {expected}, observed {actual!r}")
    counts = [len(p["widgets"]) for p in scenario["project"]["pages"]]
    if browser.get("fixture_page_widget_counts") != counts:
        failures.append(f"loaded fixture did not have the requested page/widget counts: {counts}")
    for path in ("frontend.overlay_ms.count", "frame_count"):
        actual = _at(browser, path)
        if type(actual) is not int or actual < min(rounds, PERFORMANCE_ROUNDS):
            failures.append(f"insufficient samples for {path}: {actual!r}")

    for name, limit in ABSOLUTE_LIMITS.items():
        if name in ROUND_METRICS and name not in metrics:
            continue
        path = f"timings.{name}.p95_ms" if name in ROUND_METRICS else name
        value = _number_at(browser, path)
        if value is None or (name == "long_frame_ratio" and value > 1):
            failures.append(f"missing or invalid metric: {name}")
        elif absolute and value > limit:
            failures.append(f"{name}={value:.3f} exceeds {limit:.3f}")
    for name in ("property_commit", "resize", "navigation"):
        if _number_at(browser, f"timings.{name}.p95_ms") is None:
            failures.append(f"missing or invalid metric: {name}")
    return failures


def _baseline_failures(report: dict, baseline: dict, scenario: dict) -> list[str]:
    prior = baseline.get("harness")
    if baseline.get("passed") is not True or not isinstance(prior, dict):
        return ["relative baseline is not a passing acceptance report"]
    harness = report["harness"]
    if (prior.get("fixture_sha256") != harness["fixture_sha256"]
            or prior.get("platform") != harness["platform"]
            or prior.get("machine") != harness["machine"]
            or any(prior.get(k) != harness.get(k) for k in ("layout", "release", "rounds", "stress_cycles", "viewport", "matrix_version"))
            or prior.get("target") != harness["target"]):
        return ["relative baseline must use the same fixture, SDK, layout, workload, machine, platform and launch mode"]
    if prior.get("run_id") == harness.get("run_id"):
        return ["relative baseline cannot refer to the current run"]
    if not prior.get("run_id") or validate_report(baseline, scenario={**scenario, "run_id": prior["run_id"]}):
        return ["relative baseline lacks complete evidence for the requested workload"]
    failures = []
    browser, old = _browser_report(report), _browser_report(baseline)
    if scenario.get("kind") == "scale-matrix":
        if not _number_at(prior, "process.tree_peak_working_set_bytes") or (_number_at(prior, "process.tree_max_processes") or 0) < 2:
            failures.append("relative baseline lacks editor process-tree memory evidence")
    for path in ("frontend.overlay_ms.p95", "timings.property_feedback.p95_ms", "timings.property_commit.p95_ms",
                 "timings.resize.p95_ms", "timings.select.p95_ms", "timings.search.p95_ms"):
        current, previous = _number_at(browser, path), _number_at(old, path)
        if current is None or previous is None or previous <= 0:
            failures.append(f"relative baseline or measurement is invalid for {path}")
        elif current > previous * 1.15:
            failures.append(f"relative regression for {path}: {current:.3f} vs baseline {previous:.3f}")
    return failures


def markdown_summary(report: dict[str, Any], failures: list[str]) -> str:
    browser = _browser_report(report)
    if browser.get("ok") is False:
        diagnostics = browser.get("diagnostics")
        if isinstance(diagnostics, dict):
            progress = diagnostics.get("performance")
            browser = {**browser, **(progress if isinstance(progress, dict) else {}),
                       "revision": diagnostics.get("revision"), "frontend": diagnostics.get("frontend")}
    host = report.get("host") if isinstance(report.get("host"), dict) else {}
    harness = report["harness"]
    layout = harness.get("layout", "release")
    matrix = layout != "release"
    lines = [
        "# WebView2 自动化验收报告",
        "",
        "- 结果：" + ("通过" if not failures else "失败"),
        f"- 目标：`{harness.get('exe') or 'ui_editor.py'}`",
        f"- LVGL {harness.get('release', '9.5.0')} · {layout}",
        *([f"- 编辑器进程树采样峰值工作集：{_at(harness, 'process.tree_peak_working_set_bytes') or '未记录'} bytes",
           f"- 重排与撤销：{'通过' if browser.get('reorder_undo_ok') else '未通过'}",
           f"- 压力操作中验证的撤销和重做次数：{browser.get('rollback_checks', 0)}"] if matrix else []),
        f"- 性能门槛：{'绝对' if harness['absolute'] else '不比较绝对值'}{' + 同机相对对照' if harness['baseline'] else ''}",
        f"- 完成轮数：{browser.get('rounds', 0)} / {harness['rounds']}",
        f"- 宿主耗时：{host.get('elapsed_ms', 0)} ms",
        f"- 宿主工作集：{host.get('working_set_bytes', 0)} bytes",
        f"- 文档 revision：{browser.get('revision') or '未记录'}",
        f"- 完成压力操作：{browser.get('stress_cycles', 0)} / {harness['stress_cycles']}",
        "",
        "| 指标 | P95 / 值 |",
        "|---|---:|",
    ]
    for label, path in (
        ("启动到可编辑", "cold_start_to_editable_ms"),
        ("Overlay", "frontend.overlay_ms.p95"),
        ("属性本地反馈", "timings.property_feedback.p95_ms"),
        ("属性提交确认", "timings.property_commit.p95_ms"),
        ("属性对应的 WASM 帧", "timings.property_wasm.p95_ms"),
        ("选择", "timings.select.p95_ms"),
        ("树搜索", "timings.search.p95_ms"),
        ("绑定预检查", "timings.binding_preflight.p95_ms"),
        ("来源展开", "timings.source_explain.p95_ms"),
        ("切页 Overlay", "timings.page_overlay.p95_ms"),
        ("切页 WASM", "timings.page_wasm.p95_ms"),
        ("八方向缩放", "timings.resize.p95_ms"),
        ("每轮最后一次缩放对应的 WASM 帧", "timings.resize_wasm.p95_ms"),
        ("最后一条命令后等待当前帧", "final_frame_ms"),
        ("长帧比例", "long_frame_ratio"),
    ):
        if not matrix and path in {"timings.property_wasm.p95_ms", "timings.resize_wasm.p95_ms", "final_frame_ms"}:
            continue
        if matrix and (path.startswith(("timings.binding_", "timings.source_"))
                       or layout == "1x2000" and path.startswith("timings.page_")):
            lines.append(f"| {label} | 不适用 |")
            continue
        value = _number_at(browser, path)
        lines.append(f"| {label} | {value:.3f} |" if value is not None else f"| {label} | 未记录 |")
    if failures:
        lines.extend(["", "## 失败原因", ""] + [f"- {item}" for item in failures])
    return "\n".join(lines) + "\n"


def run_automation(
    *, out_dir: Path = DEFAULT_OUT, rounds: int = PERFORMANCE_ROUNDS, stress_cycles: int = PERFORMANCE_STRESS_CYCLES,
    timeout_sec: float = 240.0, absolute: bool = False, baseline: Path | None = None, exe: Path | None = None,
    layout: str = "release", release: str = "9.5.0", source: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    if platform.system() != "Windows":
        raise RuntimeError("真实 WebView2 自动化只能在 Windows 上运行")
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ValueError("Timeout must be a positive finite number")
    if (absolute or baseline is not None) and (rounds < PERFORMANCE_ROUNDS or stress_cycles < PERFORMANCE_STRESS_CYCLES):
        raise ValueError(f"Performance gates require at least {PERFORMANCE_ROUNDS} rounds and {PERFORMANCE_STRESS_CYCLES} stress operations")
    out_dir = Path(out_dir).resolve()
    if baseline is not None and baseline.resolve() == out_dir / "webview2_report.json":
        raise ValueError("Use a separate output directory; do not overwrite the comparison baseline")
    prior = _read_report(baseline) if baseline is not None else None
    exe = exe.resolve() if exe is not None else None
    if exe is not None and not exe.is_file():
        raise FileNotFoundError(f"Packaged executable is missing: {exe}")

    if source and exe:
        raise ValueError("Specify either an executable or a source tree")
    source = (source or ROOT).resolve()
    scenario = build_scenario(rounds=rounds, stress_cycles=stress_cycles, layout=layout, release=release)
    run_id = scenario["run_id"]
    shots = out_dir / "screenshots" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    scenario_path = out_dir / f"scenario-{run_id}.json"
    host_result = out_dir / f"host-result-{run_id}.json"
    scenario_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
    launch = [str(exe)] if exe is not None else [sys.executable, str(source / "ui_editor.py")]
    command = launch + [
        "--automation-scenario", str(scenario_path),
        "--automation-result", str(host_result),
        "--automation-screenshots", str(shots),
        "--automation-timeout", str(timeout_sec),
    ]
    data_dir = out_dir / "user-data" / run_id
    env = dict(os.environ, AGENT_GUI_DATA_DIR=str(data_dir), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    harness = {
        "layout": layout, "release": release, "viewport": scenario["viewport"],
        "matrix_version": 1 if layout != "release" else None,
        "source": str(source) if exe is None else None,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "target": "frozen" if exe is not None else "source",
        "exe": str(exe) if exe is not None else None,
        "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest() if exe is not None else None,
        "absolute": absolute,
        "baseline": str(baseline.resolve()) if baseline is not None else None,
        "rounds": rounds,
        "stress_cycles": stress_cycles,
        "fixture_sha256": hashlib.sha256(json.dumps(scenario["project"], sort_keys=True).encode("utf-8")).hexdigest(),
        "platform": platform.platform(),
        "machine": platform.node(),
        "scenario": str(scenario_path),
        "host_result": str(host_result),
        "screenshots": str(shots),
    }
    report: dict[str, Any] = {}
    failures: list[str] = []
    try:
        process = _run_process(command, cwd=exe.parent if exe is not None else source, env=env,
                               sample_memory=layout != "release", timeout=timeout_sec + 45, log_prefix=out_dir / f"process-{run_id}")
        if layout != "release" and (not process.get("tree_peak_working_set_bytes") or process.get("tree_max_processes", 0) < 2):
            failures.append("missing editor process-tree working-set samples")
        harness["process"] = process
        harness["command_exit_code"] = process["exit_code"]
        if process["timed_out"]:
            failures.append("editor process timed out")
        elif process["exit_code"] != 0:
            failures.append(f"editor process exited with {process['exit_code']}")
        report = _read_report(host_result)
        failures.extend(validate_report(report, scenario=scenario, absolute=absolute))
        screenshot = shots / "webview2-final.png"
        if not failures and (not screenshot.is_file() or screenshot.stat().st_size == 0):
            failures.append("Final WebView2 screenshot is missing")
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        failures.append(str(exc))
    report["harness"] = harness
    if prior is not None and not failures:
        failures.extend(_baseline_failures(report, prior, scenario))
    report.update(passed=not failures, failures=failures)
    (out_dir / "webview2_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "webview2_report.md").write_text(markdown_summary(report, failures), encoding="utf-8")
    return report, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行真实 WebView2 自动化验收")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--rounds", type=int, default=PERFORMANCE_ROUNDS)
    parser.add_argument("--stress-cycles", type=int, default=PERFORMANCE_STRESS_CYCLES)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--exe", type=Path, help="验证指定便携版 EXE，而不是通过 Python 启动源码")
    parser.add_argument("--source", type=Path, help="隔离源码目录，需准备同版自动化脚本与宿主")
    parser.add_argument("--layout", choices=("release", "4x500", "1x2000"), default="release")
    parser.add_argument("--release", choices=("8.4.0", "9.5.0"), default="9.5.0")
    parser.add_argument("--absolute", action="store_true", help="启用专用性能 Runner 的绝对门槛")
    parser.add_argument("--baseline", type=Path, help="使用同机、同规模且通过验收的完整报告比较相对退化")
    args = parser.parse_args(argv)
    try:
        _report, failures = run_automation(
            out_dir=args.out, rounds=args.rounds, stress_cycles=args.stress_cycles,
            timeout_sec=args.timeout, absolute=args.absolute, baseline=args.baseline, exe=args.exe,
            layout=args.layout, release=args.release, source=args.source,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print("WebView2 automation failed:", exc, file=sys.stderr)
        return 1
    if failures:
        print("WebView2 automation gate failed:\n- " + "\n- ".join(failures), file=sys.stderr)
        return 1
    print("WebView2 automation gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
