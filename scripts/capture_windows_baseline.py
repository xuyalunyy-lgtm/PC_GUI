#!/usr/bin/env python3
"""Capture R0 Windows release, compatibility and real WebView2 evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
TRACE_SCHEMA = "agent-gui-windows-command-trace-v1"


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8-sig") as stream:
        result = json.load(stream)
    if not isinstance(result, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return result


def write_json(path: Path, value: dict) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def stream_digest(stream) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return stream_digest(stream)


def project_digest(project: dict) -> str:
    data = json.dumps(project, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def provenance() -> dict:
    result = {
        "captured_at_utc": now_utc(), "hostname": socket.gethostname(),
        "os": platform.platform(), "architecture": platform.machine(), "python": platform.python_version(),
    }
    if sys.platform != "win32":
        return result
    import ctypes
    import winreg

    result["windows_version"] = sys.getwindowsversion().platform_version
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
    except AttributeError:
        dpi = None
    result["collector_system_dpi"] = dpi
    result["display_pixels"] = [ctypes.windll.user32.GetSystemMetrics(n) for n in (0, 1)]

    def registry(hive: int, key: str, name: str):
        try:
            with winreg.OpenKey(hive, key) as handle:
                return winreg.QueryValueEx(handle, name)[0]
        except OSError:
            return None

    hklm = winreg.HKEY_LOCAL_MACHINE
    result["dotnet_framework_release"] = registry(hklm, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release")
    result["windows_update_build_revision"] = registry(hklm, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "UBR")
    result["processor"] = registry(hklm, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString")
    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    result["evergreen_registered_versions"] = [
        {"scope": scope, "version": version}
        for scope, hive, prefix in (
            ("machine-x86", hklm, "SOFTWARE\\WOW6432Node\\"),
            ("machine", hklm, "SOFTWARE\\"),
            ("user", winreg.HKEY_CURRENT_USER, "SOFTWARE\\"),
        )
        if (version := registry(hive, prefix + client, "pv")) not in (None, "", "0.0.0.0")
    ]
    result["webview2_environment_overrides"] = {key: value for key, value in os.environ.items() if key.startswith("WEBVIEW2_")}
    return result


def scenario_info(value: dict) -> dict:
    project = value.get("project")
    if not isinstance(project, dict):
        raise ValueError("Scenario has no project")
    counts = [len(page["widgets"]) for page in project.get("pages", [])]
    if value.get("soak_minutes"):
        raise ValueError("Soak runs cannot be used as command traces")
    layout = value.get("layout", "release")
    expected = {"release": [500] * 4, "4x500": [500] * 4, "1x2000": [2000], "daily": [50] * 4}
    if layout not in expected or (layout != "release" and value.get("kind") != "scale-matrix"):
        raise ValueError(f"Unsupported fixture layout: {layout}")
    if counts != expected[layout]:
        raise ValueError(f"Expected a {len(expected[layout])} × {expected[layout][0]} widget fixture, found {counts}")
    if not value.get("run_id"):
        raise ValueError("Scenario has no run_id")
    return {
        "run_id": value["run_id"], "project_sha256": project_digest(project), "page_widget_counts": counts,
        "layout": layout, "release": project.get("lvgl_release", "9.5.0"),
        "requested_viewport": value.get("viewport"), "rounds": value["rounds"], "stress_cycles": value["stress_cycles"],
    }


def resolve_runtime(runtime: Path) -> Path:
    host = runtime / "webview2" / "sdk" / "CanvasWebViewHost.exe"
    for name in (host.name, "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
        if not (host.parent / name).is_file():
            raise FileNotFoundError(f"Prebuilt WebView2 SDK host is incomplete: {host.parent / name}")
    return host


def child_trace(source: Path, runtime: Path, out: Path, timeout: str) -> int:
    """Only the child imports target code. No file in either source tree is modified."""
    from contextvars import ContextVar

    sys.path.insert(0, str(source))
    from infrastructure import paths

    search = paths.runtime_search_roots
    paths.runtime_search_roots = lambda: tuple(dict.fromkeys((runtime, *search())))
    import ui_editor
    # Trace the selected checkout in its own layout, including frozen R0 sources.
    if (source / "desktop" / "webview2_embed.py").is_file():
        from desktop import webview2_embed as web
        from desktop.canvas_http import CanvasHttpBridge
    else:
        import webview2_embed as web
        from canvas_http import CanvasHttpBridge

    host = resolve_runtime(runtime)
    web.canvas_web_directory = lambda: out / "canvas_web"
    web.ensure_webview2_host = lambda **_options: (host, [f"R0 prebuilt host: {host}"])
    if hasattr(web, "stop_stale_webview_hosts"):  # Pre-refactor archived launcher only.
        web.stop_stale_webview_hosts = lambda: []  # Never kill unrelated WebView2 sessions.
    fixed = web.find_fixed_runtime
    web.find_fixed_runtime = lambda root=None: fixed(root or runtime / "webview2")

    outbound_cause = ContextVar("r0_outbound_cause", default=None)
    backend_events = []
    outbound_sequences = []
    original_dispatch = web.WebView2Host._on_http_message
    original_telemetry = CanvasHttpBridge._record_telemetry

    def dispatch(self, message):
        kind = message.get("type")
        sequence = message.get("sequence")
        if kind not in {"command", "intent", "ready", "request_full_sync", "request_ui_sync"} or sequence is None:
            return original_dispatch(self, message)
        body = message.get("payload") or message.get("intent") or {}
        token = outbound_cause.set(sequence)
        started = time.perf_counter()
        try:
            return original_dispatch(self, message)
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            outbound_cause.reset(token)
            backend_events.append({
                "inbound_sequence": sequence, "request_id": body.get("request_id"),
                "interaction_id": body.get("interaction_id"), "type": kind,
                "name": message.get("name") or body.get("type"), "dispatch_ms": round(elapsed, 3),
            })

    def telemetry(self, direction, message, size):
        original_telemetry(self, direction, message, size)
        if direction == "out":
            cause = outbound_cause.get()
            if cause is not None and message.get("sequence") is not None:
                outbound_sequences.append([message["sequence"], cause])

    web.WebView2Host._on_http_message = dispatch
    CanvasHttpBridge._record_telemetry = telemetry
    sys.argv = [str(source / "ui_editor.py"), "--automation-scenario", str(out / "scenario.json"),
                "--automation-result", str(out / "host-result.json"), "--automation-screenshots", str(out / "screenshots"),
                "--automation-timeout", timeout]
    try:
        return ui_editor.main()
    finally:
        browser_folder = web.find_evergreen_browser_folder() or web.find_fixed_runtime()
        write_json(out / "backend-trace.json", {
            "schema": TRACE_SCHEMA, "backend_events": backend_events, "outbound_sequences": outbound_sequences,
            "webview2_host": str(host), "requested_browser_executable": str(browser_folder / "msedgewebview2.exe") if browser_folder else None,
        })


def summary(values: list[float]) -> dict:
    values = sorted(values)
    result = {"count": len(values)}
    if values:
        for key, fraction in (("p50_ms", .5), ("p95_ms", .95)):
            rank = (len(values) - 1) * fraction
            low, high = math.floor(rank), math.ceil(rank)
            result[key] = round(values[low] + (values[high] - values[low]) * (rank - low), 3)
        result["max_ms"] = round(values[-1], 3)
    return result


def message_counts(rows: list[dict]) -> dict:
    types = Counter(f"{row['direction']}:{row['type']}" for row in rows)
    return {
        "frontend_to_backend_bytes": sum(row["bytes"] for row in rows if row["direction"] == "out"),
        "backend_to_frontend_bytes": sum(row["bytes"] for row in rows if row["direction"] == "in"),
        "document_full_loads": types["in:load"], "ui_full_state_messages": types["in:ui_state"],
        "document_sync_requests": types["out:request_full_sync"], "ui_sync_requests": types["out:request_ui_sync"],
        "messages_by_type": dict(types),
    }


def correlate(trace: dict, backend: dict) -> dict:
    if backend.get("schema") != TRACE_SCHEMA:
        raise ValueError("Unexpected backend trace schema")
    rows = [dict(zip(trace["message_columns"], row, strict=True)) for row in trace["messages"]]
    inbound_causes = dict(backend["outbound_sequences"])
    results = {row["request_id"]: row for row in rows if row["type"] == "command_result" and row["request_id"]}
    backend_events = {item["inbound_sequence"]: item for item in backend["backend_events"]}
    edits = {request_id: edit for edit in trace["property_edits"] for request_id in edit["request_ids"]}
    attributed = defaultdict(list)
    unassociated = []
    for row in rows:
        if row["direction"] == "in":
            cause = inbound_causes.get(row["sequence"])
            if cause is None:
                unassociated.append(row)
            else:
                attributed[cause].append(row)
    commands = []
    for row in rows:
        if row["direction"] != "out" or row["type"] not in {"command", "intent"}:
            continue
        request_id = row["request_id"]
        reply = results.get(request_id)
        dispatch = backend_events.get(row["sequence"], {})
        edit = edits.get(request_id)
        commands.append({
            "type": row["type"], "name": row["name"], "sequence": row["sequence"], "request_id": request_id,
            "interaction_id": row["interaction_id"], "backend_dispatch_ms": dispatch.get("dispatch_ms"),
            "frontend_round_trip_ms": round(reply["at_ms"] - row["at_ms"], 3) if reply else None,
            "ok": reply["ok"] if reply else None,
            "input_to_overlay_feedback_ms": edit["feedback_ms"] if edit else None,
            "input_to_authoritative_commit_ms": edit["authoritative_ms"] if edit else None,
            **message_counts([row, *attributed[row["sequence"]]]),
        })
    per_name = defaultdict(list)
    missing_dispatch = []
    unanswered_requests = []
    for row in commands:
        per_name[row["name"] or row["type"]].append(row)
        if row["backend_dispatch_ms"] is None:
            missing_dispatch.append(row["sequence"])
        if row["request_id"] and row["frontend_round_trip_ms"] is None:
            unanswered_requests.append(row["request_id"])
    timing_keys = ("backend_dispatch_ms", "frontend_round_trip_ms", "input_to_overlay_feedback_ms", "input_to_authoritative_commit_ms")
    return {
        "schema": TRACE_SCHEMA,
        "definition": {
            "bytes": "UTF-8 compact JSON editor message payloads observed by the browser bridge; excludes transport framing and automation control messages",
            "backend_dispatch_ms": "Time in Python dispatch including synchronous projection/queueing, excluding network/queue wait and asynchronous workers",
            "attribution": "Browser request_id pairs command/result; browser sequence and host emission sequence join Python dispatch and observed editor messages. Coalesced projections belong to the latest surviving emission. Asynchronous/unsolicited messages without causal context are not guessed.",
            "document_full_loads": "Browser-received load messages, including initial/project loads; explicit resync requests are counted separately",
            "ui_full_state_messages": "Browser-received ui_state messages (not ui_delta)",
        },
        "environment": trace["environment"], "totals": message_counts(rows),
        "unattributed_async_inbound": message_counts(unassociated),
        "commands": commands, "property_edits": trace["property_edits"],
        "correlation_gaps": {"commands_without_backend_dispatch": missing_dispatch, "requests_without_command_result": unanswered_requests},
        "by_name": {name: {
            "count": len(group), **{key: summary([row[key] for row in group if row[key] is not None]) for key in timing_keys},
            **{key: sum(row[key] for row in group) for key in (
                "frontend_to_backend_bytes", "backend_to_frontend_bytes", "document_full_loads", "ui_full_state_messages",
            )},
        } for name, group in per_name.items()},
    }


def run_trace(args: argparse.Namespace) -> bool:
    if platform.system() != "Windows":
        raise RuntimeError("A visible Windows desktop is required for real WebView2 traces")
    source, runtime, out = (path.resolve() for path in (args.source, args.runtime_root, args.out))
    if not (source / "ui_editor.py").is_file():
        raise FileNotFoundError(f"Target source tree is missing ui_editor.py: {source}")
    host = resolve_runtime(runtime)
    scenario = load_json(args.scenario)
    scenario.update(run_id=uuid.uuid4().hex, capture_trace=True, rounds=args.rounds, stress_cycles=args.stress_cycles)
    fixture = scenario_info(scenario)
    if not math.isfinite(args.timeout) or args.timeout <= 0 or args.rounds < 1 or args.stress_cycles < 0:
        raise ValueError("Use positive finite timeout/rounds and nonnegative stress cycles")
    overlay = args.overlay.resolve() if args.overlay else ROOT / "canvas_web" / "automation.js"
    system = provenance()
    if system["webview2_environment_overrides"]:
        raise ValueError("Unset WEBVIEW2_* overrides before claiming an isolated comparable trace")
    out.mkdir(parents=True, exist_ok=False)
    if fixture["layout"] == "daily":
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from scripts.automation.daily_fixture import stage_daily_project

        # A trace never touches the original performance run's document.
        scenario["document"] = str(stage_daily_project(out / ("fixture-" + scenario["run_id"]), scenario["project"]))
    shutil.copytree(source / "canvas_web", out / "canvas_web")
    shutil.copyfile(overlay, out / "canvas_web" / "automation.js")
    write_json(out / "scenario.json", scenario)
    temp = out / "browser-temp"
    temp.mkdir()
    data = out / "user-data"
    env = dict(os.environ, AGENT_GUI_DATA_DIR=str(data), TEMP=str(temp), TMP=str(temp))
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPT), "_trace", str(source), str(runtime), str(out), str(args.timeout)]
    metadata = {
        "kind": "instrumented-source", "fixture": fixture, "environment": system, "source": str(source),
        "prebuilt_host_sha256": sha256(host), "runtime_root": str(runtime),
        "automation_overlay_sha256": sha256(out / "canvas_web" / "automation.js"),
        "cache": {"app_data": "fresh", "webview2_profile": "fresh temporary profile", "os_file_cache": "not purged",
                  "startup": "in-app first editable state", "interaction": "after fixture/data/WASM setup"},
        "command": command,
    }
    write_json(out / "run.json", metadata)
    started = time.monotonic()
    with (out / "stdout.log").open("wb") as stdout, (out / "stderr.log").open("wb") as stderr:
        proc = subprocess.Popen(command, cwd=source, env=env, stdout=stdout, stderr=stderr)
        try:
            exit_code = proc.wait(args.timeout + 45)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=stdout, stderr=stderr, timeout=15, check=False)
            exit_code = proc.wait(15)
            metadata["timed_out"] = True
    metadata.update(exit_code=exit_code, elapsed_ms=round((time.monotonic() - started) * 1000, 3))
    raw = out / "host-result.json"
    backend_path = out / "backend-trace.json"
    metadata["errors"] = []
    if not raw.is_file() or not backend_path.is_file():
        metadata["errors"].append("Missing host/backend trace; inspect stdout.log and stderr.log")
    else:
        report = load_json(raw)
        browser = report.get("browser") or {}
        trace = browser.get("trace") or (browser.get("diagnostics") or {}).get("trace")
        if trace:
            backend = load_json(backend_path)
            correlated = correlate(trace, backend)
            metadata["observed_browser"] = correlated["environment"]
            metadata["requested_browser_executable"] = backend.get("requested_browser_executable")
            write_json(out / "command-trace.json", correlated)
        else:
            metadata["errors"].append("Browser returned no trace")
        if browser.get("run_id") != fixture["run_id"]:
            metadata["errors"].append("Host result run_id does not match scenario")
        if browser.get("ok") is not True or (report.get("host") or {}).get("error"):
            metadata["errors"].append(browser.get("error") or "WebView2 automation did not complete")
        if browser.get("ok") is True:
            metadata["timings"] = browser.get("timings", {})
            metadata["host"] = report.get("host", {})
            metadata["frame_phases"] = browser.get("frame_phases")
            for name in trace_metrics(fixture):
                if (browser.get("timings", {}).get(name) or {}).get("count") != args.rounds:
                    metadata["errors"].append(f"Missing {name} samples for requested rounds")
            if browser.get("stress_cycles") != args.stress_cycles:
                metadata["errors"].append("Host did not execute the requested number of mixed operations")
            if not browser.get("revision_continuous") or not browser.get("stale_guard_ok") or browser.get("browser_errors"):
                metadata["errors"].append("WebView2 acceptance checks failed; inspect host-result.json")
            if fixture["layout"] == "release":
                if not browser.get("data_arbitration_ok"):
                    metadata["errors"].append("Missing data arbitration evidence")
            elif (browser.get("release") != fixture["release"] or not browser.get("reorder_undo_ok")
                  or browser.get("rollback_checks") != args.stress_cycles // 5
                  or (browser.get("frontend") or {}).get("painted_lvgl_release") != fixture["release"]):
                metadata["errors"].append("Missing expected SDK, order or rollback evidence")
    if exit_code != 0:
        metadata["errors"].append(f"Editor process exit code {exit_code}")
    metadata["ok"] = not metadata["errors"]
    write_json(out / "run.json", metadata)
    return metadata["ok"]


ZIP_NAME = "LVGLGui-windows-x64.zip"
COMPAT_SCHEMA = "agent-gui-windows-compatibility-v1"
CASES = {"lvgl-v2-gallery": 2, "qt-v1-dashboard": 1, "data-v3": 3, "data-v4": 4}


def release_info(archive: Path) -> dict:
    zip_path = archive / ZIP_NAME
    checksum = archive / (ZIP_NAME + ".sha256")
    fields = checksum.read_text(encoding="ascii").split()
    if len(fields) != 2 or fields[1].lstrip("*") != ZIP_NAME or not re.fullmatch(r"[0-9a-fA-F]{64}", fields[0]):
        raise ValueError(f"Malformed expected checksum: {checksum}")
    expected = fields[0].lower()
    actual = sha256(zip_path)
    if actual != expected:
        raise ValueError(f"Release archive SHA-256 mismatch: expected {expected}, got {actual}")
    groups = defaultdict(lambda: {"compressed_member_bytes": 0, "uncompressed_bytes": 0})
    with zipfile.ZipFile(zip_path) as package:
        members = [member for member in package.infolist() if not member.is_dir()]
        if not members:
            raise ValueError("Release ZIP does not contain files")
        for member in members:
            parts = member.filename.split("/")[1:]
            group = parts[0] if parts else "root"
            if len(parts) >= 3 and parts[:2] == ["runtime", "toolchain"]:
                group = "/".join(parts[:3])
            elif len(parts) >= 2 and parts[0] == "runtime":
                group = "/".join(parts[:2])
            groups[group]["compressed_member_bytes"] += member.compress_size
            groups[group]["uncompressed_bytes"] += member.file_size
        package_name = next((member.filename for member in members if member.filename.endswith("/package-manifest.json")), None)
        if package_name is None:
            raise ValueError("Release ZIP has no package manifest")
        manifest = json.loads(package.read(package_name))
        exe_member = str(Path(package_name).parent.as_posix()) + "/LVGLGui.exe"
        with package.open(exe_member) as exe:
            exe_digest = stream_digest(exe)
    zip_bytes = zip_path.stat().st_size
    compressed_members = sum(member.compress_size for member in members)
    return {
        "filename": ZIP_NAME, "sha256": actual, "zip_bytes": zip_bytes, "executable_sha256": exe_digest,
        "compressed_member_bytes": compressed_members, "zip_overhead_bytes": zip_bytes - compressed_members,
        "uncompressed_bytes": sum(member.file_size for member in members), "file_count": len(members),
        "groups": dict(groups), "system_requirements": manifest["system_requirements"],
        "package_tools": {key: manifest[key] for key in ("python", "pyinstaller")},
    }


def file_inventory(root: Path, *, source: bool = False) -> dict:
    if not root.is_dir():
        raise FileNotFoundError(f"Missing inventory directory: {root}")
    files = {}
    root_skip = {".git", ".ui_dependencies", ".ui_preview_cache", "build", "dist", "runtime"}
    for folder, dirs, names in os.walk(root):
        relative = Path(folder).relative_to(root)
        if source:
            # Keep tracked nested dist files (the WASM bundle), but do not
            # descend into evidence, caches or local build/runtime trees.
            excluded = {"__pycache__", "artifacts"} | (root_skip if not relative.parts else set())
            dirs[:] = [name for name in dirs if name not in excluded]
        for name in names:
            path = Path(folder) / name
            files[path.relative_to(root).as_posix()] = {"sha256": sha256(path), "bytes": path.stat().st_size}
    return dict(sorted(files.items()))


def inventory_delta(old: dict, new: dict) -> dict:
    return {
        "added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
        "changed": sorted(key for key in old.keys() & new.keys() if old[key] != new[key]),
    }


def seed_fixtures(source: Path, fixtures: Path) -> None:
    fixtures.mkdir()
    assets = fixtures / "images"
    assets.mkdir()
    golden_images = source / "tests" / "golden" / "v1" / "control_gallery" / "dependencies" / "images"
    for asset in ("demo.gif", "placeholder.png"):
        shutil.copyfile(golden_images / asset, assets / asset)
    shutil.copyfile(source / "images" / "gif.gif", assets / "gif.gif")
    gallery = load_json(source / "examples" / "lvgl_control_gallery.json")
    write_json(fixtures / "lvgl-v2-gallery.json", gallery)
    edited = load_json(fixtures / "lvgl-v2-gallery.json")
    save = next(widget for page in edited["pages"] if page["name"] == "basic" for widget in page["widgets"] if widget["id"] == "save")
    if save["width"] != 100:
        raise ValueError("Archived control gallery does not have the expected original basic.save width of 100")
    save["width"] = 140
    write_json(fixtures / "lvgl-v2-gallery-edited.json", edited)
    shutil.copyfile(source / "examples" / "dashboard.json", fixtures / "qt-v1-dashboard.json")
    data = {
        "project": "r0_data_contract", "framework": "lvgl", "lvgl_version": "9",
        "screen": {"width": 160, "height": 80}, "initial_page": "main",
        "data_contract": {"version": 1, "points": [
            {"id": "sensor.temperature", "type": "string", "access": "read", "default": "21 C", "unit": "C"},
            {"id": "device.level", "type": "number", "access": "read_write", "default": 40},
        ]},
        "pages": [{"name": "main", "widgets": [
            {"id": "temperature", "type": "label", "x": 0, "y": 0, "width": 90, "height": 20,
             "binding": {"text": {"point": "sensor.temperature", "mode": "read"}}},
            {"id": "level", "type": "slider", "x": 0, "y": 25, "width": 140, "height": 20,
             "binding": {"value": {"point": "device.level", "mode": "two_way"}}},
        ]}],
    }
    write_json(fixtures / "data-v3.json", data)
    data["data_contract"]["version"] = 2
    data["data_contract"]["points"][1]["ownership"] = "ui"
    data["pages"][0]["widgets"][1]["binding"]["value"]["transform"] = {
        "read": [{"op": "scale", "factor": 2, "offset": 1}],
        "write": [{"op": "scale", "factor": 0.5, "offset": -0.5}],
    }
    write_json(fixtures / "data-v4.json", data)


def generate_fixtures(source: Path, fixtures: Path, out: Path, seeds: Path | None = None) -> int:
    sys.path.insert(0, str(source))
    from domain.generation import resolve_generation_target
    from ui_productivity import CUSTOM_BEGIN, CUSTOM_END, generate
    # This verifier deliberately runs against historical checkouts as well
    # as the current one. R2 uses only the pinned fixture images, not a CWD
    # fallback or unrelated builtins from the checkout under comparison.
    generation_options = {}
    if (source / "infrastructure" / "project_assets.py").is_file():
        from infrastructure.project_assets import ProjectAssets
        generation_options["resources"] = ProjectAssets(fixtures / "images", bundled_dir=None, legacy_dir=None)

    hooks = "user/ui_user_hooks.c"
    qt_marker = b'    custom_zone_->setToolTip(QStringLiteral("R0 handwritten Qt integration"));'
    unknown = "firmware-owned.txt"
    for case, expected in CASES.items():
        spec = load_json(fixtures / f"{case}.json")
        if resolve_generation_target(spec) != expected:
            raise ValueError(f"{case} no longer resolves to default API v{expected}")
        target = out / "generated" / case
        generate(spec, target, preserve=True, **generation_options)
        if expected != 1 and load_json(target / "ui_manifest.json")["generator_api_version"] != expected:
            raise ValueError(f"{case} output has the wrong generator API version")
        if expected in (3, 4):
            bindings = (target / "data" / "ui_data_bindings.c").read_text(encoding="utf-8")
            if "device.level" not in bindings or (expected == 4 and "ui_data_transform_write_" not in bindings):
                raise ValueError(f"{case} lost its device binding or v4 transform")
        if expected == 2:
            label_c = (target / "pages" / "ui_page_basic.c").read_text(encoding="utf-8")
            title = "基础交互控件"
            escaped_title = "".join(f"\\x{value:02X}" for value in title.encode("utf-8"))
            if title not in label_c and escaped_title not in label_c:
                raise ValueError("LVGL v2 fixture lost its CJK label")
        if expected == 2 and b"lv_gif_set_src" not in (target / "pages" / "ui_page_extra.c").read_bytes():
            raise ValueError("LVGL v2 fixture lost its GIF")

        owned = "dashboard.cpp" if expected == 1 else hooks if expected == 2 else "user/ui_device_data_port.c"
        seeded = out / "handwritten-seeds" / case
        if seeds is None:
            seeded.mkdir(parents=True)
            owned_path = seeded / owned
            owned_path.parent.mkdir(parents=True, exist_ok=True)
            original = (target / owned).read_bytes()
            if expected == 1:
                marker = CUSTOM_BEGIN.encode()
                if marker not in original or b"QMovie" not in original:
                    raise ValueError("Qt/v1 fixture lost GIF or protected custom region")
                eol = b"\r\n" if b"\r\n" in original else b"\n"
                custom = original.replace(marker, marker + eol + qt_marker, 1)
            elif expected == 2:
                custom = b'''#include "ui_user_hooks.h"

static void on_basic_lifecycle(ui_page_basic_t *page, ui_page_lifecycle_t phase, void *user_data)
{
    (void)user_data;
    if (phase == UI_PAGE_LIFECYCLE_CREATE && page->save) {
        lv_obj_set_style_opa(page->save, LV_OPA_COVER, LV_PART_MAIN);
    }
}

void ui_user_hooks_configure(ui_project_hooks_t *hooks)
{
    if (hooks) hooks->basic.on_lifecycle = on_basic_lifecycle;
}
'''
            else:
                custom = original + b"\n/* Handwritten R0 firmware hook; preserve these exact bytes. */\n"
            owned_path.write_bytes(custom)
            (seeded / unknown).write_text("Pre-existing firmware file outside the generated manifest.\n", encoding="utf-8", newline="\n")
        else:
            shutil.copytree(seeds / case, seeded)

        delivered = out / "regenerated" / case
        shutil.copytree(target, delivered)
        shutil.copytree(seeded, delivered, dirs_exist_ok=True)
        expected_user = (seeded / owned).read_bytes()
        if expected == 2:
            spec = load_json(fixtures / "lvgl-v2-gallery-edited.json")
        generate(spec, delivered, preserve=True, **generation_options)
        actual_user = (delivered / owned).read_bytes()
        if expected == 1:
            begin, end = CUSTOM_BEGIN.encode(), CUSTOM_END.encode()
            region = actual_user.partition(begin)[2].partition(end)[0]
            expected_region = expected_user.partition(begin)[2].partition(end)[0]
            if not expected_region or region != expected_region:
                raise ValueError("Qt/v1 protected source region was not preserved")
        elif actual_user != expected_user:
            raise ValueError(f"{case} changed the hand-written user file bytes")
        if (seeded / unknown).read_bytes() != (delivered / unknown).read_bytes():
            raise ValueError(f"{case} changed an unknown firmware file")
        if expected == 2:
            old_c = (target / "pages" / "ui_page_basic.c").read_bytes()
            new_c = (delivered / "pages" / "ui_page_basic.c").read_bytes()
            if b"lv_obj_set_size(page->save, 100, 36);" not in old_c or b"lv_obj_set_size(page->save, 140, 36);" not in new_c:
                raise ValueError("Gallery code does not reflect basic.save width changing from 100 to 140")
    return 0


def run_generation(source: Path, fixtures: Path, out: Path, seeds: Path | None = None) -> dict:
    data = out / "generation-data"
    shutil.copytree(fixtures / "images", data / "images")
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPT), "_generate", str(source), str(fixtures), str(out)]
    if seeds is not None:
        command.append(str(seeds))
    log_path = out / "generation.log"
    with log_path.open("wb") as log:
        completed = subprocess.run(command, cwd=out, env=dict(os.environ, AGENT_GUI_DATA_DIR=str(data)), stdout=log, stderr=subprocess.STDOUT)
    if completed.returncode != 0:
        raise RuntimeError(f"Compatibility generator exited with {completed.returncode}; see {log_path}")
    return {name: file_inventory(out / name) for name in ("generated", "regenerated", "handwritten-seeds")}


def preserve(args: argparse.Namespace) -> bool:
    archive = args.archive.resolve()
    source = archive / "source"
    release = release_info(archive)
    if not (source / "ui_productivity.py").is_file():
        raise FileNotFoundError(f"Missing archived pre-change source: {source}")
    args.out = archive / "compatibility"
    args.out.mkdir(exist_ok=False)
    fixtures = args.out / "fixtures"
    seed_fixtures(source, fixtures)
    inventories = run_generation(source, fixtures, args.out)
    write_json(args.out / "baseline.json", {
        "schema": COMPAT_SCHEMA, "source_snapshot": file_inventory(source, source=True), "release": release,
        "environment": provenance(), "cases": CASES, "fixtures": file_inventory(fixtures), "outputs": inventories,
    })
    return True


def compare(args: argparse.Namespace) -> bool:
    archive, source, out = (path.resolve() for path in (args.archive, args.source, args.out))
    if out.is_relative_to(archive) or archive.is_relative_to(out):
        raise ValueError("Use a comparison output directory separate from the preserved archive")
    preserved = archive / "compatibility"
    baseline = load_json(preserved / "baseline.json")
    if baseline.get("schema") != COMPAT_SCHEMA or baseline.get("cases") != CASES:
        raise ValueError("Unsupported preserved compatibility manifest")
    if file_inventory(preserved / "fixtures") != baseline["fixtures"]:
        raise ValueError("Preserved fixture bytes do not match baseline.json")
    for name, files in baseline["outputs"].items():
        if file_inventory(preserved / name) != files:
            raise ValueError(f"Preserved {name} bytes do not match baseline.json")
    out.mkdir(parents=True, exist_ok=False)
    fixtures = out / "fixtures"
    shutil.copytree(preserved / "fixtures", fixtures)
    inventories = run_generation(source, fixtures, out, preserved / "handwritten-seeds")
    deltas = {name: inventory_delta(baseline["outputs"][name], files) for name, files in inventories.items()}
    matches = not any(any(delta.values()) for delta in deltas.values())
    write_json(out / "comparison.json", {
        "schema": COMPAT_SCHEMA, "source": str(source), "environment": provenance(), "matches": matches,
        "baseline_manifest_sha256": sha256(preserved / "baseline.json"), "cases": CASES, "diff": deltas, "outputs": inventories,
    })
    return matches


def trace_metrics(fixture: dict) -> tuple[str, ...]:
    common = ("property_commit", "property_feedback")
    return common if fixture["layout"] == "1x2000" else common + ("page_wasm",)


def record(args: argparse.Namespace) -> bool:
    scenario, report = load_json(args.scenario), load_json(args.report)
    fixture = scenario_info(scenario)
    browser = report.get("browser") or {}
    exe_digest = sha256(args.exe)
    package = release_info(args.archive.resolve()) if args.archive else None
    if package and exe_digest != package["executable_sha256"]:
        raise ValueError("Measured executable does not match the archived ZIP member")
    if browser.get("run_id") not in (None, "", fixture["run_id"]):
        raise ValueError("Frozen host-result run_id does not match scenario")
    successful = browser.get("ok") is True and not (report.get("host") or {}).get("error")
    complete = successful and browser.get("run_id") == fixture["run_id"] and browser.get("stress_cycles") == fixture["stress_cycles"] and all(
        (browser.get("timings", {}).get(name) or {}).get("count") == fixture["rounds"]
        for name in trace_metrics(fixture)
    )
    args.out.mkdir(parents=True, exist_ok=False)
    for name, path in (("scenario.json", args.scenario), ("host-result.json", args.report)):
        shutil.copyfile(path, args.out / name)
    log = args.report.with_suffix(args.report.suffix + ".host.log")
    if log.is_file():
        shutil.copyfile(log, args.out / "host-result.json.host.log")
    write_json(args.out / "project.json", scenario["project"])
    write_json(args.out / "run.json", {
        "kind": "stock-frozen", "fixture": fixture, "environment_at_record_time": provenance(),
        "cache_at_launch_operator_reported": args.cache, "os_file_cache": "not measured",
        "observed_browser_dpi_or_runtime": None, "exe_sha256": exe_digest, "release": package,
        "command_telemetry": "The unmodified frozen harness does not emit a command trace",
        "automation_succeeded": successful, "requested_samples_completed": complete,
        "host_error": (report.get("host") or {}).get("error"), "browser_error": browser.get("error"),
        "files": file_inventory(args.out),
    })
    return True  # Capturing failed evidence can still succeed.


def compare_trace(args: argparse.Namespace) -> bool:
    old_run, new_run = (load_json(path / "run.json") for path in (args.baseline, args.current))
    old_trace, new_trace = (load_json(path / "command-trace.json") for path in (args.baseline, args.current))
    if any(trace.get("schema") != TRACE_SCHEMA for trace in (old_trace, new_trace)):
        raise ValueError("Unsupported command trace schema")
    for run in (old_run, new_run):
        if run.get("kind") != "instrumented-source" or not run.get("ok"):
            raise ValueError("Only completed instrumented-source runs can be compared")
    for key in ("project_sha256", "rounds", "stress_cycles", "requested_viewport"):
        if old_run["fixture"][key] != new_run["fixture"][key]:
            raise ValueError(f"Trace run fixture differs: {key}")
    for key, default in (("layout", "release"), ("release", "9.5.0")):
        if old_run["fixture"].get(key, default) != new_run["fixture"].get(key, default):
            raise ValueError(f"Trace run fixture differs: {key}")
    for key in ("prebuilt_host_sha256", "automation_overlay_sha256", "cache"):
        if old_run[key] != new_run[key]:
            raise ValueError(f"Trace run configuration differs: {key}")
    if old_trace["environment"] != new_trace["environment"]:
        raise ValueError("Effective browser runtime, viewport or DPI differs between traces")
    if {key: val for key, val in old_run["environment"].items() if key != "captured_at_utc"} != {
        key: val for key, val in new_run["environment"].items() if key != "captured_at_utc"
    }:
        raise ValueError("System environment differs between traces")
    metrics = ("frontend_to_backend_bytes", "backend_to_frontend_bytes", "document_full_loads", "ui_full_state_messages", "document_sync_requests", "ui_sync_requests")
    old_browser, new_browser = (load_json(path / "host-result.json")["browser"] for path in (args.baseline, args.current))
    timings = {}
    for name, before in old_browser["timings"].items():
        after = new_browser["timings"].get(name)
        if not before.get("count") or not after or not after.get("count"):
            continue
        timings[name] = {"baseline": before, "current": after, "p95_delta_ms": round(after["p95_ms"] - before["p95_ms"], 3)}
    args.out.mkdir(parents=True, exist_ok=False)
    write_json(args.out / "trace-comparison.json", {
        "schema": TRACE_SCHEMA, "baseline": str(args.baseline.resolve()), "current": str(args.current.resolve()),
        "metric_delta": {key: new_trace["totals"][key] - old_trace["totals"][key] for key in metrics},
        "operation_timings": timings,
        "runtime_observations": {"baseline": old_trace["environment"], "current": new_trace["environment"]},
        "by_name": {"baseline": old_trace["by_name"], "current": new_trace["by_name"]},
    })
    return True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_trace"]:
        source, runtime, out, timeout = argv[1:]
        return child_trace(Path(source), Path(runtime), Path(out), timeout)
    if argv[:1] == ["_generate"]:
        return generate_fixtures(*(Path(arg) for arg in argv[1:]))
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    trace = sub.add_parser("trace", help="Run matching command telemetry on a source tree without modifying it")
    for option in ("--source", "--runtime-root", "--scenario", "--out"):
        trace.add_argument(option, type=Path, required=True)
    trace.add_argument("--overlay", type=Path, help="Replay the exact archived automation.js from a prior trace")
    trace.add_argument("--rounds", type=int, default=1)
    trace.add_argument("--stress-cycles", type=int, default=10)
    trace.add_argument("--timeout", type=float, default=1800)
    trace.set_defaults(handler=run_trace)
    preserve_parser = sub.add_parser("preserve", help="Verify frozen ZIP and generate compatibility outputs exclusively from archived sources")
    preserve_parser.add_argument("--archive", type=Path, required=True)
    preserve_parser.set_defaults(handler=preserve)
    compare_parser = sub.add_parser("compare", help="Generate current compatibility outputs in a new directory and report byte-level deltas")
    for option in ("--archive", "--source", "--out"):
        compare_parser.add_argument(option, type=Path, required=True)
    compare_parser.set_defaults(handler=compare)
    record_parser = sub.add_parser("record", help="Archive an existing stock frozen run, including a failed one, without rerunning it")
    for option in ("--scenario", "--report", "--exe", "--out"):
        record_parser.add_argument(option, type=Path, required=True)
    record_parser.add_argument("--archive", type=Path, help="Also verify EXE against the pinned old release ZIP")
    record_parser.add_argument("--cache", choices=("cold", "warm", "unknown"), required=True, help="Operator-recorded app/profile cache condition at launch")
    record_parser.set_defaults(handler=record)
    trace_compare = sub.add_parser("compare-trace", help="Compare completed matching instrumented source runs")
    for option in ("--baseline", "--current", "--out"):
        trace_compare.add_argument(option, type=Path, required=True)
    trace_compare.set_defaults(handler=compare_trace)
    args = parser.parse_args(argv)
    try:
        passed = args.handler(args)
    except (OSError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print(f"R0 {args.action} failed: {exc}", file=sys.stderr)
        return 1
    print(f"R0 {args.action} {'passed' if passed else 'failed'}: {args.out}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
