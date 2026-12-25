"""Run and summarize matched LVGL WebView2 workloads, one visible editor at a time."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from scripts.automation.webview2_automation import (
    PERFORMANCE_ROUNDS, PERFORMANCE_STRESS_CYCLES, _browser_report, _number_at,
    _read_report, build_scenario, run_automation, validate_report,
)


CASES = tuple((layout, release) for layout in ("4x500", "1x2000") for release in ("8.4.0", "9.5.0"))
DAILY_CASES = (("daily", "8.4.0"), ("daily", "9.5.0"))


def folder(prefix: Path, layout: str, release: str) -> Path:
    return prefix.with_name(f"{prefix.name}-{layout}-{release}")


def summary_row(layout: str, release: str, report: dict) -> str:
    browser = _browser_report(report)
    columns = [layout, release, "通过" if report.get("passed") else "未通过"]
    for name in ("cold_start_to_editable_ms", "frontend.overlay_ms.p95",
                 "property_feedback", "property_commit", "property_wasm", "select", "search", "resize",
                 "resize_wasm", "page_overlay", "page_wasm"):
        key = name if name.startswith(("cold_start", "frontend.")) else f"timings.{name}.p95_ms"
        value = _number_at(browser, key)
        if layout == "1x2000" and name.startswith("page_"):
            columns.append("不适用")
        else:
            columns.append("缺失" if value is None else f"{value:.2f}")
    peak = _number_at(report, "harness.process.tree_peak_working_set_bytes")
    ratio = _number_at(browser, "long_frame_ratio")
    frame = _number_at(browser, "frame_p95_ms")
    final = _number_at(browser, "final_frame_ms")
    columns.extend(["缺失" if final is None else f"{final:.2f}", "缺失" if ratio is None else f"{ratio:.3%}",
                    "缺失" if frame is None else f"{frame:.2f}", "缺失" if peak is None else f"{peak / 1048576:.1f}",
                    str(browser.get("rollback_checks", "缺失"))])
    return "| " + " | ".join(columns) + " |"


def comparison_row(layout: str, release: str, report: dict, previous: dict) -> str:
    """Report relative changes only when the two sets of samples were comparable."""
    if any(not failure.startswith("relative regression for ") for failure in report.get("failures", [])):
        return f"| {layout} | {release} | 不可比较 |"
    current, prior = _browser_report(report), _browser_report(previous)
    columns = [layout, release]
    for metric in ("frontend.overlay_ms.p95", "property_feedback", "property_commit", "select", "search",
                   "resize", "property_wasm", "resize_wasm", "page_wasm", "memory"):
        if layout == "1x2000" and metric == "page_wasm":
            columns.append("不适用")
            continue
        if metric == "memory":
            values = [_number_at(item, "harness.process.tree_peak_working_set_bytes") for item in (report, previous)]
        else:
            path = metric if "." in metric else f"timings.{metric}.p95_ms"
            values = [_number_at(item, path) for item in (current, prior)]
        new, old = values
        columns.append("缺失" if new is None or not old else f"{(new / old - 1):+.1%}")
    return "| " + " | ".join(columns) + " |"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="报告目录前缀，每组追加布局和 SDK 版本")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--source", type=Path)
    target.add_argument("--exe", type=Path)
    target.add_argument("--summary-only", action="store_true", help="汇总已有报告，不启动编辑器")
    parser.add_argument("--daily", action="store_true", help="仅测两版日常样本，默认测试四组大型样本")
    parser.add_argument("--absolute", action="store_true", help="执行绝对性能门槛")
    parser.add_argument("--baseline-prefix", type=Path, help="同机基线目录前缀")
    parser.add_argument("--rounds", type=int, default=PERFORMANCE_ROUNDS)
    parser.add_argument("--stress-cycles", type=int, default=PERFORMANCE_STRESS_CYCLES)
    parser.add_argument("--timeout", type=float, default=1800, help="每组超时秒数")
    args = parser.parse_args(argv)
    if args.summary_only and (args.baseline_prefix or args.absolute):
        parser.error("汇总时请使用报告内已有的对比结果")
    lines = [
        "# 双版本 WebView2 性能对照",
        "",
        f"每组执行 {args.rounds} 轮和 {args.stress_cycles} 次压力操作。启动与末帧列为单次测量，其余延迟为 P95，单位为毫秒。",
        "末帧列记录最后一条命令后等到当前帧的单次耗时。峰值为进程树工作集的采样最大值，单位为 MiB。",
        "",
        "| 布局 | LVGL | 验收 | 启动 | 覆盖层 | 属性反馈 | 属性提交 | 属性 WASM | 选中 | 搜索 | 八方向缩放 | 末次缩放 WASM | 切页覆盖层 | 切页 WASM | 末帧 | 长帧比 | 帧间隔 | 峰值 | 撤销重做组数 |",
        "|---|---|---|" + "---:|" * 16,
    ]
    comparison = [
        "", "## 相对同机基线的变化", "",
        "负值代表延迟降低或工作集减小。从覆盖层到缩放的六项 P95 各自允许最多 15% 的增长。其余列仅供观察。",
        "", "| 布局 | LVGL | 覆盖层 | 反馈 | 提交 | 选中 | 搜索 | 缩放 | 属性 WASM | 缩放 WASM | 切页 WASM | 峰值 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ] if args.baseline_prefix else []
    failed = False
    for layout, release in DAILY_CASES if args.daily else CASES:
        out = folder(args.prefix, layout, release)
        print(f"{layout} LVGL {release} → {out}", flush=True)
        if args.summary_only:
            report = _read_report(out / "webview2_report.json")
            harness = report["harness"]
            if (harness.get("layout"), harness.get("release")) != (layout, release) or harness.get("soak_minutes"):
                raise ValueError(f"报告目录与实际 SDK 或布局不符 {out}")
            scenario = build_scenario(layout=layout, release=release, rounds=args.rounds, stress_cycles=args.stress_cycles)
            scenario["run_id"] = harness["run_id"]
            scenario["collect_segments"] = harness.get("collect_segments", False)
            failures = validate_report(report, scenario=scenario, absolute=harness.get("absolute", False))
            if failures:
                report["passed"] = False
        else:
            baseline = folder(args.baseline_prefix, layout, release) / "webview2_report.json" if args.baseline_prefix else None
            report, failures = run_automation(
                out_dir=out, source=args.source, exe=args.exe, layout=layout, release=release,
                rounds=args.rounds, stress_cycles=args.stress_cycles, timeout_sec=args.timeout, baseline=baseline, absolute=args.absolute,
            )
            if baseline:
                comparison.append(comparison_row(layout, release, report, _read_report(baseline)))
        if not report.get("passed"):
            failed = True
            print(str(failures or report.get("failures"))[:750], file=sys.stderr)
        lines.append(summary_row(layout, release, report))
        args.prefix.with_suffix(".md").write_text("\n".join(lines + comparison) + "\n", encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
