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
import statistics
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.benchmarks.bench_editor_scale import build_multi_page_spec
from scripts.automation.daily_fixture import daily_project, stage_daily_project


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
# The release fixture has 4 x 500 widgets and a real two-way data binding.
# The unbound scale-matrix "4x500" fixture is a different workload.
RESPONSIVENESS_LIMITS = {
    ("release", "9.5.0"): {
        "timings.select.p50_ms": 16.7,
        "timings.select.p95_ms": 50.0,
        "timings.page_overlay.p95_ms": 220.0,
        "timings.page_wasm.p95_ms": 350.0,
        "timings.page_wasm.max_ms": 1000.0,
    },
    ("1x2000", "8.4.0"): {
        "timings.select.p95_ms": 25.0,
        "frontend.overlay_ms.p95": 2.0,
    },
}
# Additional checks run after the last scored frame. Only the optional
# interaction report uses these budgets. Each Chinese page trip must pass.
INTERACTION_LIMITS = {
    "after_page": ("切页后立即点选", "p95_ms", 65),
    "page_followup": ("切页首选后立即换选", "p95_ms", None),
    "same_page": ("连续换选", "p95_ms", 50),
    "reselect": ("重选", "p95_ms", 50),
    "tree": ("控件树点击", "p95_ms", 50),
    "chinese_away": ("中文输入至切出页 WASM", "max_ms", 1000),
    "chinese_return": ("返回至新中文 WASM", "max_ms", 1000),
}


def build_scenario(*, rounds: int = PERFORMANCE_ROUNDS, stress_cycles: int = PERFORMANCE_STRESS_CYCLES,
                   layout: str = "release", release: str = "9.5.0", soak_minutes: float = 0,
                   interaction_checks: bool = False) -> dict[str, Any]:
    """Build the 9.5 release workload, mixed daily project, or matched scale workload."""
    if rounds < 1 or stress_cycles < 0:
        raise ValueError("Use at least one round and a nonnegative stress operation count")
    if not math.isfinite(soak_minutes) or soak_minutes < 0 or (soak_minutes and layout != "daily"):
        raise ValueError("Soak tests require daily layout and a positive, finite duration")
    if layout not in ("release", "daily", "4x500", "1x2000") or release not in ("8.4.0", "9.5.0"):
        raise ValueError("Unknown workload or SDK release")
    if layout == "release" and release != "9.5.0":
        raise ValueError("The release workload uses LVGL 9 data contracts. Select a scale layout for LVGL 8.")
    if interaction_checks and layout == "daily":
        raise ValueError("Interaction checks require the release, 4x500 or 1x2000 fixture")
    project = daily_project() if layout == "daily" else build_multi_page_spec(2000, 1 if layout == "1x2000" else 4)
    scenario = {
        "schema": "agent-gui-webview2-automation-v1",
        "run_id": uuid.uuid4().hex,
        "viewport": {"width": 1440, "height": 900, "dpi_percent": 125},
        "rounds": rounds, "stress_cycles": stress_cycles, "project": project,
    }
    if interaction_checks:
        scenario["interaction_checks"] = True
    if layout != "release":
        project.update(lvgl_version=release[0], lvgl_release=release)
        if soak_minutes:
            scenario["soak_minutes"] = soak_minutes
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
                 sample_memory: bool = False, monitor_soak: bool = False) -> dict:
    startupinfo = None
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
    started = time.monotonic()
    timed_out = False
    sampler = None
    history = []
    with log_prefix.with_suffix(".stdout.log").open("wb") as stdout, log_prefix.with_suffix(".stderr.log").open("wb") as stderr:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=stdout, stderr=stderr, startupinfo=startupinfo)
        try:
            if sample_memory:
                from scripts.automation.windows_memory import WorkingSetSampler
                sampler = WorkingSetSampler(process.pid, monitor_cleanup=monitor_soak)
                deadline = started + timeout
                while process.poll() is None and time.monotonic() < deadline:
                    sampler.sample()
                    if monitor_soak and sampler.current:
                        elapsed = time.monotonic() - started
                        if not history or elapsed - history[-1][0] >= 1:
                            history.append((round(elapsed, 2), sampler.current))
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
    soak_data = {}
    if monitor_soak and sampler:
        timeline = log_prefix.with_suffix(".memory.csv")
        timeline.write_text("seconds,tree_working_set_bytes\n" + "".join(f"{s},{v}\n" for s, v in history), encoding="utf-8")
        window = max(1, min(60, len(history) // 4))
        soak_data = {
            "surviving_children": sampler.surviving_children(), "memory_csv": str(timeline),
            "memory_window_samples": window, "memory_samples": len(history),
            "memory_first_median": statistics.median([v for _, v in history[:window]]) if history else None,
            "memory_last_median": statistics.median([v for _, v in history[-window:]]) if history else None,
        }
    return {
        **soak_data,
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


def _validate_soak(browser: dict, scenario: dict) -> list[str]:
    failures = []
    soak = browser.get("soak")
    if browser.get("kind") != "daily-soak" or not isinstance(soak, dict):
        return ["missing soak evidence"]
    blocks, saves = soak.get("blocks"), soak.get("saves")
    if type(blocks) is not int or type(saves) is not int or blocks < 1 or saves < math.ceil(scenario["soak_minutes"]):
        return ["incomplete soak operations or save checkpoints"]
    expected = dict.fromkeys(("set_page", "select", "apply_properties", "undo", "redo"), blocks)
    expected.update(save=saves, export_download=1)
    if (soak.get("counts") != expected or soak.get("operations") != blocks * 5 or
            not soak.get("sent") == soak.get("answered") == sum(expected.values()) or
            soak.get("pending") != 0 or soak.get("unmatched") != 0):
        failures.append("lost, pending, duplicate or unexpected soak command")
    elapsed = _number_at(soak, "elapsed_ms") or 0
    checkpoints = soak.get("checkpoints")
    if (elapsed < scenario["soak_minutes"] * 60000 or not isinstance(checkpoints, list) or len(checkpoints) != saves
            or not all(isinstance(row, dict) and type(row.get("blocks")) is int
                       and row.get("sent") == row.get("answered") == row["blocks"] * 5 + i
                       and (_number_at(row, "painted_generation") or 0) > 0
                       and (_number_at(row, "elapsed_ms") or 0) >= min(i, scenario["soak_minutes"]) * 60000 - 1
                       for i, row in enumerate(checkpoints, 1))
            or checkpoints[-1].get("blocks") != blocks or checkpoints[-1].get("revision") != browser.get("revision")):
        failures.append("missing soak duration or save/preview checkpoint")
    release = scenario["project"]["lvgl_release"]
    if (browser.get("fixture_page_widget_counts") != [50] * 4 or _at(browser, "frontend.scene_lvgl_release") != release
            or _at(browser, "frontend.painted_lvgl_release") != release):
        failures.append("wrong daily soak fixture or kernel")
    return failures


def _validate_segments(browser: dict, rounds: int) -> list[str]:
    failures = []
    for name in ("input_local", "input_dispatch", "dispatch_ack", "input_ack"):
        metric = _at(browser, f"timings.{name}")
        if (not isinstance(metric, dict) or metric.get("count") != rounds or _number_at(metric, "p95_ms") is None):
            failures.append(f"incomplete inspector input segment: {name}")
    total = long_count = 0
    for name in ("startup", "interaction", "stress"):
        part = _at(browser, f"frame_phases.{name}")
        if (not isinstance(part, dict) or type(part.get("count")) is not int or type(part.get("long_count")) is not int
                or not 0 <= part["long_count"] <= part["count"] or _number_at(part, "p95_ms") is None
                or _number_at(part, "excess_ms") is None
                or _number_at(part, "long_ratio") != part["long_count"] / max(1, part["count"])):
            failures.append(f"incomplete frame segment: {name}")
            continue
        total += part["count"]
        long_count += part["long_count"]
    ratio = _number_at(browser, "long_frame_ratio")
    if total != browser.get("frame_count") or not total or ratio is None or abs(ratio - long_count / total) > 0.0000051:
        failures.append("frame segments disagree with the full-run frame count or ratio")
    return failures


def _check_soak_process(report: dict, scenario: dict, process: dict) -> list[str]:
    failures = []
    if process.get("surviving_children") != []:
        failures.append("editor descendants survived shutdown or cleanup evidence is missing")
    if not process.get("memory_first_median") or not process.get("memory_last_median"):
        failures.append("missing soak working-set samples")
    saved = Path(scenario["document"]).read_bytes()
    exported = _at(_browser_report(report), "soak.exported_text")
    if not isinstance(exported, str) or saved != exported.encode("utf-8"):
        failures.append("saved project differs from the final authoritative export")
    else:
        report["saved_document_sha256"] = hashlib.sha256(saved).hexdigest()
    return failures


def _validate_interactions(browser: dict, scenario: dict) -> list[str]:
    checks = browser.get("interaction_checks")
    if not isinstance(checks, dict) or checks.get("ok") is not True:
        return ["interaction checks missing or failed: " + str(_at(browser, "interaction_checks.error") or "no evidence")]
    rounds = scenario["rounds"]
    multi = len(scenario["project"]["pages"]) > 1
    failures = []
    for name in ("original_select", *INTERACTION_LIMITS):
        if not multi and name in ("after_page", "page_followup", "chinese_away", "chinese_return"):
            if _at(checks, f"timings.{name}") is not None:
                failures.append("single-page interaction checks included " + name)
            continue
        count = rounds * (2 if name == "same_page" else 1)
        rows = _at(checks, f"samples.{name}")
        stats = _at(checks, f"timings.{name}")
        if (not isinstance(rows, list) or len(rows) != count or not isinstance(stats, dict)
                or stats.get("count") != count or any(_number_at(row, "elapsed_ms") is None for row in rows)):
            failures.append("incomplete interaction samples: " + name)
            continue
        values = sorted(row["elapsed_ms"] for row in rows)
        # Match the browser's linear interpolation and three-decimal reporting.
        rank = (count - 1) * .95
        p95 = values[int(rank)] + (values[math.ceil(rank)] - values[int(rank)]) * (rank % 1)
        expected = {"p50_ms": statistics.median(values), "p95_ms": p95, "max_ms": values[-1]}
        if any(_number_at(stats, k) is None or abs(stats[k] - v) > .000501 for k, v in expected.items()):
            failures.append("interaction summary disagrees with samples: " + name)
        if name in INTERACTION_LIMITS:
            _, key, limit = INTERACTION_LIMITS[name]
            if limit is not None and expected[key] > limit:
                failures.append(f"interaction {name}.{key}={expected[key]:.3f} exceeds {limit} ms")
        if name.startswith("chinese_"):
            if any(row.get("frame_current") is not True or row.get("visible") is not True
                   or row.get("release") != scenario["project"].get("lvgl_release", "9.5.0") or not row.get("scope")
                   or type(row.get("revision")) is not int or type(row.get("runtime_revision")) is not int
                   or type(row.get("generation")) is not int or type(row.get("previous_generation")) is not int
                   or row["generation"] <= row["previous_generation"] for row in rows):
                failures.append("missing current visible WASM frame: " + name)
            continue
        segments = ("dispatch_ms", "reply_ms", "panel_ms", "frame_ms")
        if any(any(_number_at(row, k) is None for k in segments)
               or abs(sum(row[k] for k in segments) - row["elapsed_ms"]) > .001 for row in rows):
            failures.append("invalid selection segments: " + name)
        if name != "original_select" and any(
                row.get("transport") != ("command" if name == "tree" else "intent")
                or type(row.get("projection_sequence")) is not int or not isinstance(row.get("id"), str) or not row["id"]
                or not isinstance(row.get("page"), str) or not row["page"] for row in rows):
            failures.append("missing selection confirmation: " + name)
    if failures:
        return failures
    samples = checks["samples"]
    for i in range(rounds):
        selections = [samples[key][i] for key in ("after_page", "page_followup")] if multi else []
        selections.extend(samples["same_page"][2 * i:2 * i + 2])
        selections.extend([samples["reselect"][i], samples["tree"][i]])
        if (any(a["projection_sequence"] >= b["projection_sequence"] or a.get("page") != b.get("page")
                for a, b in zip(selections, selections[1:]))
                or len({row["id"] for row in selections[:-2]}) != len(selections) - 2
                or selections[-2]["id"] != selections[-3]["id"] or selections[-1]["id"] == selections[-2]["id"]):
            return [f"stale or mismatched selection in interaction round {i + 1}"]
        if multi:
            away, back = samples["chinese_away"][i], samples["chinese_return"][i]
            if (away.get("page") == back.get("page") or back.get("page") != selections[-1].get("page")
                    or away.get("id") != selections[-1]["id"] or away["generation"] != back["previous_generation"]
                    or not isinstance(away.get("text"), str) or not away["text"]
                    or any(away.get(k) != back.get(k) for k in ("id", "scope", "revision", "text"))):
                return [f"unmatched Chinese edit and return in interaction round {i + 1}"]
    if multi and len({row["text"] for row in samples["chinese_return"]}) != rounds:
        failures.append("Chinese interaction text was reused")
    return failures


def _responsiveness_profile(scenario: dict) -> tuple[str, str]:
    layout = scenario.get("layout", "release")
    project = scenario.get("project")
    if not isinstance(project, dict):
        raise ValueError("Responsiveness requires an original project fixture")
    release = project.get("lvgl_release", "9.5.0")
    if (not isinstance(layout, str) or not isinstance(release, str)
            or (layout, release) not in RESPONSIVENESS_LIMITS or scenario.get("soak_minutes")):
        raise ValueError("Responsiveness requires release (9.5.0, with bindings) or 1x2000 (8.4.0)")
    if (type(scenario.get("rounds")) is not int or scenario["rounds"] < PERFORMANCE_ROUNDS
            or type(scenario.get("stress_cycles")) is not int or scenario["stress_cycles"] < PERFORMANCE_STRESS_CYCLES):
        raise ValueError(f"Responsiveness requires at least {PERFORMANCE_ROUNDS} rounds and {PERFORMANCE_STRESS_CYCLES} stress operations")
    # Check the actual fixture when revalidating a saved report. A layout
    # label alone cannot establish that the binding and workload were kept.
    expected = build_scenario(layout=layout, release=release)
    if scenario.get("kind") != expected.get("kind") or project != expected["project"]:
        raise ValueError("Responsiveness requires the original project fixture and workload")
    return layout, release


def _validate_responsiveness(browser: dict, profile: tuple[str, str]) -> list[str]:
    failures = []
    release = profile[1]
    if (browser.get("release", release) != release or _at(browser, "frontend.scene_lvgl_release") != release
            or _at(browser, "frontend.painted_lvgl_release") != release):
        failures.append("responsiveness: wrong or unverified LVGL release")
    for path, limit in RESPONSIVENESS_LIMITS[profile].items():
        value = _number_at(browser, path)
        if value is None:
            failures.append(f"responsiveness: missing or invalid metric: {path}")
        elif value > limit:
            failures.append(f"responsiveness: {path}={value:.3f} exceeds {limit:.3f} ms")
    groups = {path.rsplit(".", 1)[0] for path in RESPONSIVENESS_LIMITS[profile]}
    for name in sorted(groups):
        stats = _at(browser, name)
        if not isinstance(stats, dict):
            continue  # The original gate checks all required metric counts.
        keys = ("p50", "p95") if name == "frontend.overlay_ms" else ("p50_ms", "p95_ms", "max_ms")
        values = [_number_at(stats, key) for key in keys if key in stats]
        if None in values or values != sorted(values):
            failures.append(f"responsiveness: inconsistent percentiles in {name}")
    return failures


def validate_report(report: dict[str, Any], *, scenario: dict[str, Any], absolute: bool = False,
                    responsiveness: bool = False) -> list[str]:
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
    if responsiveness:
        try:
            profile = _responsiveness_profile(scenario)
        except ValueError as exc:
            return failures + [str(exc)]
        failures.extend(_validate_responsiveness(browser, profile))
    matrix = scenario.get("kind") == "scale-matrix"
    for key, message in (
        ("stale_guard_ok", "stale page/preview guard did not hold"),
        ("data_arbitration_ok", "runtime data arbitration did not preserve the UI/data ownership result"),
        ("revision_continuous", "document revision was not continuous"),
    ):
        if (key == "data_arbitration_ok" and matrix) or (key == "stale_guard_ok" and scenario.get("soak_minutes")):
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

    if scenario.get("soak_minutes"):
        return failures + _validate_soak(browser, scenario)
    if scenario.get("interaction_checks"):
        failures.extend(_validate_interactions(browser, scenario))
    rounds = scenario["rounds"]
    if scenario.get("layout") == "daily":
        if any(_at(browser, f"daily.{key}") is not True for key in ("nested_override", "png_alpha", "pressed_restored")):
            failures.append("daily fixture lacks verified component override, transparent image or pressed-state evidence")
    if scenario.get("layout") == "daily" or scenario.get("collect_segments") or "frame_phases" in browser:
        failures.extend(_validate_segments(browser, rounds))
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
    prior_scenario = {**scenario, "run_id": prior.get("run_id"), "collect_segments": prior.get("collect_segments", False),
                      "interaction_checks": prior.get("interaction_checks", False)}
    if not prior.get("run_id") or validate_report(baseline, scenario=prior_scenario):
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
    if harness.get("soak_minutes"):
        process = harness.get("process", {})
        soak = browser.get("soak", {})
        lines = [
            f"# LVGL {harness['release']} 持续编辑{'失败' if failures else '通过'}",
            "",
            f"- 计划 {harness['soak_minutes']} 分钟，实测 {soak.get('elapsed_ms', 0) / 60000:.3f} 分钟",
            f"- 执行 {soak.get('operations', 0)} 次操作，保存 {soak.get('saves', 0)} 次",
            f"- 发送 {soak.get('sent')}，收到回复 {soak.get('answered')}，未回复 {soak.get('pending')}，异常回复 {soak.get('unmatched')}",
            f"- 退出后观测到的剩余子进程 {process.get('surviving_children')}",
            f"- 浏览器错误 {browser.get('browser_errors')}",
            f"- 末次保存与最终导出内容一致的文件 SHA-256 为 `{report.get('saved_document_sha256', '未核实')}`",
            "",
            "进程树工作集按同一时刻各进程之和计算。首尾两段各取最多 60 个约一秒间隔的样本。",
            "",
        ]
        for label, key in (("首段中位数", "memory_first_median"), ("尾段中位数", "memory_last_median"),
                           ("全程峰值", "tree_peak_working_set_bytes")):
            value = _number_at(process, key)
            lines.append(f"- {label} {value / 1048576:.1f} MiB" if value else f"- {label}未记录")
        lines.extend(["", "| 分钟 | 已完成操作 | 已保存版本 | 已回复指令 | 绘制代次 |", "|---:|---:|---:|---:|---:|"])
        for row in soak.get("checkpoints", []):
            lines.append(f"| {row['elapsed_ms'] / 60000:.2f} | {row['blocks'] * 5} | {row['revision']} | {row['answered']} | {row['painted_generation']} |")
        if failures:
            lines.extend(["", "## 失败原因", ""] + [f"- {item}" for item in failures])
        return "\n".join(lines) + "\n"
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
        ("输入至本地场景更新", "timings.input_local.p95_ms"),
        ("属性本地反馈", "timings.property_feedback.p95_ms"),
        ("输入至指令发出", "timings.input_dispatch.p95_ms"),
        ("指令发出至收到回复", "timings.dispatch_ack.p95_ms"),
        ("输入至收到回复", "timings.input_ack.p95_ms"),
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
        ("帧间隔", "frame_p95_ms"),
    ):
        if not matrix and path in {"timings.property_wasm.p95_ms", "timings.resize_wasm.p95_ms", "final_frame_ms"}:
            continue
        if matrix and (path.startswith(("timings.binding_", "timings.source_"))
                       or layout == "1x2000" and path.startswith("timings.page_")):
            lines.append(f"| {label} | 不适用 |")
            continue
        value = _number_at(browser, path)
        lines.append(f"| {label} | {value:.3f} |" if value is not None else f"| {label} | 未记录 |")
    if browser.get("frame_phases"):
        lines.extend(["", "长帧指相邻动画帧回调间隔超过 33 ms，超出时间为每个长帧超出 33 ms 的部分之和。",
                      "", "| 阶段 | 间隔数 | 长帧数 | 长帧比例 | 帧间隔 P95 (ms) | 超出时间 (ms) |",
                      "|---|---:|---:|---:|---:|---:|"])
        for key, label in (("startup", "启动与预热"), ("interaction", "分轮交互"), ("stress", "压力操作与末帧")):
            part = _at(browser, f"frame_phases.{key}")
            if isinstance(part, dict) and _number_at(part, "long_ratio") is not None:
                lines.append(f"| {label} | {part.get('count')} | {part.get('long_count')} | {part['long_ratio']:.2%} "
                             f"| {part.get('p95_ms')} | {part.get('excess_ms')} |")
    if harness.get("responsiveness"):
        lines.extend(["", "## 响应性门槛", "", "| 原始指标 | 实测 (ms) | 上限 (ms) |", "|---|---:|---:|"])
        for path, limit in RESPONSIVENESS_LIMITS[(layout, harness["release"])].items():
            value = _number_at(browser, path)
            observed = f"{value:.3f}" if value is not None else "未记录"
            lines.append(f"| `{path}` | {observed} | {limit:g} |")
    if harness.get("interaction_checks"):
        checks = browser.get("interaction_checks") or {}
        lines.extend(["", "## 真实点选与中文切页专项", "",
                      "原测试完成后单独采样。点选从点击到后台确认、选框、属性值和控件树活跃行一致后的下一帧。"
                      "中文切页包含首次，每次切出和返回分别等待对应版本真实可见的当前 WASM 帧。",
                      "", "| 操作 | 次数 | P50 (ms) | P95 (ms) | 最大 (ms) | 目标 |",
                      "|---|---:|---:|---:|---:|---|"])
        for name, (label, metric, limit) in INTERACTION_LIMITS.items():
            stats = _at(checks, f"timings.{name}")
            if isinstance(stats, dict):
                target = "P95" if metric == "p95_ms" else "最大"
                goal = f"{target} ≤ {limit} ms" if limit is not None else "仅记录"
                lines.append(f"| {label} | {stats.get('count')} | {stats.get('p50_ms')} | {stats.get('p95_ms')} | "
                             f"{stats.get('max_ms')} | {goal} |")
        segments = _at(checks, "timings.original_select.segments")
        if isinstance(segments, dict):
            lines.extend(["", "原选中计时各阶段的 P95 如下。", "",
                          "| 开始到发出 (ms) | 发出到回执 (ms) | 回执到面板就绪 (ms) | 面板就绪到下一帧 (ms) |",
                          "|---:|---:|---:|---:|", "| " + " | ".join(str(_at(segments, key + ".p95_ms"))
                            for key in ("dispatch_ms", "reply_ms", "panel_ms", "frame_ms")) + " |"])
        for key, label in (("first_page_wasm", "首次"), ("slowest_page_wasm", "最慢")):
            value = _number_at(checks, f"{key}.elapsed_ms")
            if value is not None:
                lines.append(f"\n原切页 WASM {label}为第 {checks[key].get('round')} 轮，耗时 {value:.3f} ms。")
    if failures:
        lines.extend(["", "## 失败原因", ""] + [f"- {item}" for item in failures])
    return "\n".join(lines) + "\n"


def run_automation(
    *, out_dir: Path = DEFAULT_OUT, rounds: int = PERFORMANCE_ROUNDS, stress_cycles: int = PERFORMANCE_STRESS_CYCLES,
    timeout_sec: float = 240.0, absolute: bool = False, baseline: Path | None = None, exe: Path | None = None,
    layout: str = "release", release: str = "9.5.0", source: Path | None = None, soak_minutes: float = 0,
    interaction_checks: bool = False, responsiveness: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    if platform.system() != "Windows":
        raise RuntimeError("真实 WebView2 自动化只能在 Windows 上运行")
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ValueError("Timeout must be a positive finite number")
    if soak_minutes and (absolute or baseline):
        raise ValueError("Soak monitoring is separate from performance gates")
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
    scenario = build_scenario(rounds=rounds, stress_cycles=stress_cycles, layout=layout, release=release,
                              soak_minutes=soak_minutes, interaction_checks=interaction_checks)
    if responsiveness:
        _responsiveness_profile(scenario)
    if soak_minutes:
        timeout_sec = max(timeout_sec, soak_minutes * 60 + 180)
    run_id = scenario["run_id"]
    shots = out_dir / "screenshots" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    scenario_path = out_dir / f"scenario-{run_id}.json"
    host_result = out_dir / f"host-result-{run_id}.json"
    if layout == "daily":
        scenario["document"] = str(stage_daily_project(out_dir / f"fixture-{run_id}", scenario["project"]))
    if layout != "release" and not soak_minutes:
        scenario["collect_segments"] = True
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
    if soak_minutes:
        # Stability runs may have another editor on top. Never change the scored frame environment.
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "") +
            " --disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-background-timer-throttling"
        )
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
        "responsiveness": responsiveness,
        "soak_minutes": soak_minutes,
        "collect_segments": scenario.get("collect_segments", False),
        "interaction_checks": interaction_checks,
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
        sample_memory = layout != "release" or responsiveness
        process = _run_process(command, cwd=exe.parent if exe is not None else source, env=env, monitor_soak=bool(soak_minutes),
                               sample_memory=sample_memory, timeout=timeout_sec + 45, log_prefix=out_dir / f"process-{run_id}")
        if sample_memory and (not process.get("tree_peak_working_set_bytes") or process.get("tree_max_processes", 0) < 2):
            failures.append("missing editor process-tree working-set samples")
        harness["process"] = process
        harness["command_exit_code"] = process["exit_code"]
        if process["timed_out"]:
            failures.append("editor process timed out")
        elif process["exit_code"] != 0:
            failures.append(f"editor process exited with {process['exit_code']}")
        report = _read_report(host_result)
        failures.extend(validate_report(report, scenario=scenario, absolute=absolute, responsiveness=responsiveness))
        if soak_minutes:
            failures.extend(_check_soak_process(report, scenario, process))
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
    parser.add_argument("--interaction-checks", action="store_true", help="原测试后独立检查画布和控件树点选、中文编辑与真实切页帧")
    parser.add_argument("--soak-minutes", type=float, default=0, help="仅 daily，持续编辑、保存和监控，单独运行")
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--exe", type=Path, help="验证指定便携版 EXE，而不是通过 Python 启动源码")
    parser.add_argument("--source", type=Path, help="隔离源码目录，需准备同版自动化脚本与宿主")
    parser.add_argument("--layout", choices=("release", "daily", "4x500", "1x2000"), default="release")
    parser.add_argument("--release", choices=("8.4.0", "9.5.0"), default="9.5.0")
    parser.add_argument("--absolute", action="store_true", help="启用专用性能 Runner 的绝对门槛")
    parser.add_argument("--responsiveness", action="store_true",
                        help="校验原始指标的响应性门槛，适用 9.5.0 release 或 8.4.0 1x2000，至少 30 轮与 1000 次压力操作")
    parser.add_argument("--baseline", type=Path, help="使用同机、同规模且通过验收的完整报告比较相对退化")
    args = parser.parse_args(argv)
    try:
        _report, failures = run_automation(
            out_dir=args.out, rounds=args.rounds, stress_cycles=args.stress_cycles,
            timeout_sec=args.timeout, absolute=args.absolute, baseline=args.baseline, exe=args.exe,
            layout=args.layout, release=args.release, source=args.source, soak_minutes=args.soak_minutes,
            interaction_checks=args.interaction_checks, responsiveness=args.responsiveness,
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
