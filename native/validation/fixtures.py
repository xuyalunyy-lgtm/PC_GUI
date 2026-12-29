"""Developer-only tools. No editor is launched and no installed package is changed."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import socket
import sys
import time
import uuid
from pathlib import Path
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[2]
PIN = json.loads(Path(__file__).with_name("baseline.json").read_text(encoding="utf-8"))


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_legacy(folder: Path) -> dict:
    """Check the installed EXE and manifest against the pinned ZIP without extracting it."""
    package = folder / "LVGLGui-windows-x64.zip"
    release = folder / "dist" / "LVGLGui"
    archive_hash = file_hash(package)
    if Path(str(package) + ".sha256").read_text(encoding="ascii").split() != [archive_hash, package.name]:
        raise ValueError("ZIP checksum file disagrees with archive")
    if archive_hash != PIN["artifact"]["zip_sha256"]:
        raise ValueError("This is not the pinned baseline ZIP")
    with ZipFile(package) as archive:
        manifest = archive.read("LVGLGui/package-manifest.json")
        executable = archive.read("LVGLGui/LVGLGui.exe")
    metadata = json.loads(manifest)
    if (release / "package-manifest.json").read_bytes() != manifest:
        raise ValueError("Installed manifest does not match the ZIP")
    if (release / "LVGLGui.exe").read_bytes() != executable:
        raise ValueError("Installed executable does not match the ZIP")
    identity = {key: metadata[key] for key in
                ("app", "edition", "source_commit", "source_dirty", "expected_sdk_compat_id")}
    identity.update(zip_bytes=package.stat().st_size, zip_sha256=archive_hash,
                    manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                    exe_sha256=hashlib.sha256(executable).hexdigest())
    if identity != PIN["artifact"]:
        raise ValueError("Baseline metadata mismatch")
    return identity


def native_scale_project(project: dict) -> dict:
    """Preserve the intentionally overlapping/offscreen 48 x 24 test buttons."""
    pages = []
    for page in project["pages"]:
        widgets = []
        for w in page["widgets"]:
            if w["type"] != "button" or "binding" in w:
                raise ValueError("Bound textarea fixture needs native two-way input support")
            widgets.append({
                "id": w["id"], "type": "button", "text": w["text"],
                "x": w["x"], "y": w["y"], "w": w["width"], "h": w["height"],
                "bg": "#1976D2", "fg": "#FFFFFF", "opacity": 255, "radius": 6,
                "fontSize": 16, "canvasVisible": True, "initialHidden": False,
                "visibleSignal": "", "textSignal": "", "action": "", "target": "",
            })
        pages.append({"id": page["name"], "name": page["name"], "bg": "#FFFFFF", "widgets": widgets})
    return {"format": 1, "lvgl": project["lvgl_release"], **project["screen"],
            "initialPage": project["initial_page"], "keepParents": 1, "pages": pages}


def export_fixtures(output: Path) -> dict:
    from scripts.automation.webview2_automation import build_scenario
    from scripts.capture_windows_baseline import project_digest

    result = {}
    for case, expected in PIN["project_sha256"].items():
        release, layout = case.split("/")
        old = build_scenario(layout=layout, release=release, rounds=60)["project"]
        if project_digest(old) != expected:
            raise ValueError(f"{case}: legacy fixture changed, check workload before comparing")
        projects = {"legacy": old}
        if layout != "release":
            projects["native"] = native_scale_project(old)
        folder = output / case
        folder.mkdir(parents=True, exist_ok=True)
        for name, project in projects.items():
            with (folder / f"{name}.json").open("x", encoding="utf-8") as stream:
                json.dump(project, stream, ensure_ascii=False, indent=2)
        result[case] = {"project_sha256": expected, "paired": "native" in projects}
    return result


def inventory() -> dict:
    """Build an unverified test matrix from the current legacy editor's own catalogue."""
    from application.editor_capabilities import get_capability_catalog

    catalog = get_capability_catalog()
    return {
        "catalog": catalog,
        "checks": {
            release: {name: {"edit": None, "preview": None, "export": None}
                      for name in catalog["widgets"]}
            for release in sorted({case.split("/")[0] for case in PIN["project_sha256"]})
        },
    }


def environment() -> dict:
    """Snapshot the primary display. Match recorded settings on both executables."""
    if sys.platform != "win32":
        raise ValueError("Measure the Windows packages on Windows")
    import ctypes
    from ctypes import wintypes

    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    dc = user32.GetDC(None)
    if not dc:
        raise OSError("No display context")
    try:
        hz = gdi32.GetDeviceCaps(dc, 116)  # VREFRESH
        if hz <= 1:
            raise ValueError("Display refresh rate is unknown")
        return {"machine": hashlib.sha256(socket.gethostname().encode()).hexdigest(),
                "os": platform.platform(), "dpi": user32.GetDpiForSystem(),
                "display_px": [user32.GetSystemMetrics(i) for i in (0, 1)],
                "refresh_hz": hz}
    finally:
        user32.ReleaseDC(None, dc)


def memory_run(pid: int, count: int, interval_ms: int) -> dict:
    """Observe an existing benchmark PID and children. Do not launch or terminate them."""
    if sys.platform != "win32":
        raise ValueError("Measure the Windows packages on Windows")
    if pid <= 0 or count < 2 or not 1 <= interval_ms <= 250:
        raise ValueError("Expected a valid PID, two or more samples and a 1–250 ms interval")
    from scripts.automation.windows_memory import WorkingSetSampler

    sampler = WorkingSetSampler(pid)
    totals, offsets = [], []
    start = time.monotonic_ns()
    for i in range(count):
        deadline = start + i * interval_ms * 1_000_000
        delay = deadline - time.monotonic_ns()
        if delay > 0:
            time.sleep(delay / 1_000_000_000)
        offsets.append((time.monotonic_ns() - start) // 1000)
        sampler.sample()
        if not sampler.current or sampler.samples != i + 1:
            raise ValueError(f"Process tree disappeared or was unreadable at sample {i + 1}")
        totals.append(sampler.current)
    return {"run": uuid.uuid4().hex, "tree_bytes": totals, "sample_us": offsets,
            "max_processes": sampler.processes, "complete": sampler.processes >= 2}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("legacy").add_argument("--folder", type=Path, default=ROOT / "build/windows")
    commands.add_parser("fixtures").add_argument("output", type=Path, help="new directory")
    commands.add_parser("inventory", help="enumerate legacy widget capabilities and pending checks")
    commands.add_parser("environment")
    memory = commands.add_parser("memory", help="sample an already running process tree")
    memory.add_argument("--pid", type=int, required=True)
    memory.add_argument("--samples", type=int, required=True)
    memory.add_argument("--interval-ms", type=int, default=250)
    args = parser.parse_args()
    try:
        if args.command == "legacy":
            result = verify_legacy(args.folder)
        elif args.command == "fixtures":
            result = export_fixtures(args.output)
        elif args.command == "inventory":
            result = inventory()
        elif args.command == "memory":
            result = memory_run(args.pid, args.samples, args.interval_ms)
        else:
            result = environment()
    except (OSError, ValueError, KeyError, BadZipFile) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
