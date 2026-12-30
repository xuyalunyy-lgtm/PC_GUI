"""Compare native Windows performance evidence against the frozen release.

Development/QA only. A pass here covers the six desktop performance metrics,
not the full release. Missing evidence must never act as a zero-latency sample.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

from ..tools.fixtures import PIN


ROUNDS = 60
P95_LIMIT_US = {"same_page": 16_000, "after_page": 20_000, "page_followup": 16_000}
MAX_SWITCH_US = 500_000


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def positive(value, field: str) -> int:
    require(type(value) is int and 0 < value < 2**64, f"{field} must be a positive 64-bit integer")
    return value


def unique_fields(pairs: list[tuple]) -> dict:
    # A duplicate case or timing must not silently replace a failed measurement.
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON field in measurement report")
    return obj


def series(obj: dict, key: str, count: int) -> list:
    rows = obj[key]
    require(isinstance(rows, list) and len(rows) == count, f"{key}: expected {count} samples")
    return rows


def p95_us(samples: list[int]) -> float:
    # Match canvas_web/automation.js interpolation without rounding before the comparison.
    ordered = sorted(samples)
    index, remainder = divmod((len(ordered) - 1) * 95, 100)
    if not remainder:
        return ordered[index]
    return ordered[index] + (ordered[index + 1] - ordered[index]) * remainder / 100


def validate_environment(env: dict) -> None:
    require(isinstance(env, dict), "Expected an environment object")
    for field in ("machine", "os", "cache_state"):
        require(isinstance(env[field], str) and env[field].strip(), f"Missing {field}")
    for field in ("dpi", "refresh_hz", "interval_ms"):
        positive(env[field], field)
    require(env["refresh_hz"] > 1 and env["interval_ms"] <= 250, "Unknown refresh or coarse memory sampling")
    require(env["color_depth"] in (16, 32), "Unsupported color depth")
    for field in ("window_px", "display_px"):
        for value in series(env, field, 2):
            positive(value, field)


def capture_metrics(case: dict, interval_ms: int) -> tuple[int, int]:
    """Compare three independent launches and the larger of two process-tree peaks."""
    require(case["clock"] == "exe_to_editable", "Old browser-only handshake is not comparable")
    launches = series(case, "launches", 3)
    memory = series(case, "memory", 2)
    for runs in (launches, memory):
        require(all(isinstance(row["run"], str) and row["run"].strip() for row in runs), "Missing run ID")
        require(len({row["run"] for row in runs}) == len(runs), "Reused run")
    startup = statistics.median(positive(row["elapsed_us"], "launch time") for row in launches)
    peaks = []
    for row in memory:
        require(row["complete"] is True, "Incomplete memory run")
        require(positive(row["max_processes"], "max_processes") >= 2, "Missing child process samples")
        trace = row["tree_bytes"]
        require(isinstance(trace, list) and len(trace) >= 2, "Missing working-set time series")
        times = series(row, "sample_us", len(trace))
        require(all(type(t) is int and t >= 0 for t in times), "Invalid memory timestamp")
        require(all(a < b for a, b in zip(times, times[1:])), "Memory timestamps out of order")
        require(all(abs(t - i * interval_ms * 1000) < interval_ms * 1000 for i, t in enumerate(times)),
                "Missing memory sample or wrong interval")
        peaks.append(max(positive(total, "tree_bytes") for total in trace))
    return startup, max(peaks)


def interactions(case: dict, release: str, multi: bool) -> dict[str, float]:
    """Each round has an ordered pair of selections, plus two switches on multi-page fixtures."""
    groups = {name: [] for name in P95_LIMIT_US if multi or name == "same_page"}
    last_request = 0
    switches = []

    def elapsed(row: dict) -> int:
        nonlocal last_request
        request = positive(row["request"], "request")
        require(request > last_request, f"Repeated request or out-of-order event {request}")
        last_request = request
        require(row["presented"] is True and positive(row["frame_request"], "frame_request") == request,
                f"Wrong or missing frame, request {request}")
        return positive(row["elapsed_us"], "elapsed_us")

    def selection(name: str, row: dict, page: int, widget: int) -> None:
        target = f"p{page}_btn_{widget}"
        require(row["target"] == row["box"] == row["properties"] == target,
                f"{name}: selection box or property panel mismatch")
        groups[name].append(elapsed(row))

    def switch(row: dict, page: int) -> None:
        require(row["real_lvgl"] is True and row["release"] == release
                and row["frame_page"] == row["target"] == f"page_{page}"
                and positive(row["frame_revision"], "frame_revision") == positive(row["revision"], "revision"),
                f"Wrong LVGL frame, page or revision in round {index + 1}")
        switches.append(elapsed(row))

    for index, trip in enumerate(series(case, "rounds", ROUNDS)):
        require(positive(trip["round"], "round") == index + 1, "Missing, repeated or reordered round")
        # Mirror the exposed hit targets in canvas_web/automation.js. Cycling pages
        # avoids measuring only an already-cached destination.
        page = 1 + index % 3 if multi else 0
        if multi:
            switch(trip["away"], page)
            selection("after_page", trip["after_page"], page, 59)
            selection("page_followup", trip["page_followup"], page, 119)
        first, second = series(trip, "same_page", 2)
        selection("same_page", first, page, 89)
        selection("same_page", second, page, 149)
        if multi:
            switch(trip["return"], 0)
    metrics = {f"{name}_p95_us": p95_us(rows) for name, rows in groups.items()}
    if switches:
        metrics["max_switch_us"] = max(switches)
    return metrics


def evaluate(legacy: dict, native: dict) -> dict:
    failures, results = [], {}
    try:
        for role, report in (("legacy", legacy), ("native", native)):
            require(report["schema"] == "lvgl-studio-perf-1" and report["package"] == role,
                    f"Expected a {role} package report")
            require(re.fullmatch("[0-9a-f]{64}", report["zip_sha256"]), "Missing ZIP digest")
            validate_environment(report["environment"])
        require(legacy["zip_sha256"] == PIN["artifact"]["zip_sha256"], "Wrong baseline package")
        require(native["zip_sha256"] != legacy["zip_sha256"], "Candidate equals baseline")
        require(legacy["environment"] == native["environment"], "Machine or test conditions differ")
    except (KeyError, ValueError, TypeError) as error:
        return {"passed": False, "failures": [f"Invalid input: {error}"], "cases": results}

    for key, fixture in PIN["project_sha256"].items():
        release, layout = key.split("/")
        try:
            old, new = legacy["cases"][key], native["cases"][key]
            require(old["project_sha256"] == new["project_sha256"] == fixture, "Workload mismatch")
            interval = legacy["environment"]["interval_ms"]
            old_time, old_peak = capture_metrics(old, interval)
            new_time, new_peak = capture_metrics(new, interval)
            values = interactions(new, release, layout != "1x2000")
            limits = {f"{name}_p95_us": limit for name, limit in P95_LIMIT_US.items()}
            limits["max_switch_us"] = MAX_SWITCH_US
            findings = {name: {"value": value, "limit": limits[name], "passed": value <= limits[name]}
                        for name, value in values.items()}
            for name, before, after in (("cold_start_median_us", old_time, new_time),
                                        ("process_tree_peak_bytes", old_peak, new_peak)):
                findings[name] = {"value": after, "baseline": before, "limit": before * 4 // 5,
                                  "passed": after * 5 <= before * 4}
            results[key] = findings
            failures.extend(f"{key}: {name}" for name, row in findings.items() if not row["passed"])
        except (KeyError, ValueError, TypeError) as error:
            failures.append(f"{key}: invalid or incomplete evidence: {error}")
    return {"passed": not failures, "failures": failures, "cases": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("legacy", type=Path)
    parser.add_argument("native", type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(*(json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
                            for path in (args.legacy, args.native)))
    except (ValueError, OSError) as error:
        result = {"passed": False, "failures": [str(error)]}
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
