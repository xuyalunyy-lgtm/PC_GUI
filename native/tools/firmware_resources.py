"""Measure an exported UI module, its LVGL video allocation and rendered frames.

Developer-side only. Runs the real exporter and binary simulator offscreen.
Resource figures describe the host object, not a target MCU linker map.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import struct
import subprocess
import threading
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build"
WORK = BUILD / "native-validation"
DEPS = ROOT / "runtime/native-deps"
TOOLS = DEPS / "Tools/mingw1310_64/bin"
VERSIONS = {"8.4.0": "84/lib/liblvgl.a", "9.5.0": "95/lvgl/lib/liblvgl.a"}
FLAGS = ["-std=c11", "-O0", "-pipe", "-Wall", "-Wextra", "-Wpedantic", "-Werror",
         "-fdiagnostics-color=never", "-fmax-errors=8",
         "-DLV_CONF_INCLUDE_SIMPLE", "-DLV_LVGL_H_INCLUDE_SIMPLE", "-DLV_KCONFIG_IGNORE"]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_metadata(path: Path) -> tuple[dict, bytes]:
    """Read the LVGS v1 index only. The real exporter decodes and validates media."""
    if not 0 < path.stat().st_size <= 512 << 20:
        raise ValueError("Invalid project file size")
    with path.open("rb") as source:
        magic = source.read(8)
        if magic != b"LVGS\x01\r\n\x1a":
            source.seek(0)
            return json.load(source), b""
        source.seek(-40, os.SEEK_END)
        footer = source.read(40)
        raw, stored = struct.unpack("<II", footer[:8])
        prefix_size = source.tell() - 40 - stored
        if prefix_size < len(magic) or not 0 < raw <= 64 << 20:
            raise ValueError("Invalid LVGS v1 index lengths")
        source.seek(0)
        records = source.read(prefix_size)
        payload = source.read(stored)
    checksum = hashlib.sha256(records)
    checksum.update(payload)
    checksum.update(footer[:8])
    if checksum.digest() != footer[8:]:
        raise ValueError("LVGS checksum mismatch")
    decoder = zlib.decompressobj()
    index = decoder.decompress(payload, raw + 1)
    if len(index) != raw or not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid LVGS index")
    return json.loads(index), records


def target_copy(folder: Path, version: str, project: dict, records: bytes) -> Path:
    """Keep record order and media bytes unchanged; only switch the LVGL version."""
    path = folder / ("input.lvgs" if records else "input.json")
    metadata = {**project, "lvgl": version}
    if not records:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(metadata, stream, ensure_ascii=False, separators=(",", ":"))
        return path
    raw = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stored = zlib.compress(raw, 5)
    checksum = hashlib.sha256()
    with path.open("xb") as stream:
        for block in (records, stored, struct.pack("<II", len(raw), len(stored))):
            stream.write(block)
            checksum.update(block)
        stream.write(checksum.digest())
    return path


def summarize(values: list[int]) -> dict:
    samples = sorted(values)
    return {"samples_us": values, "p95_us": samples[math.ceil(.95 * len(samples)) - 1],
            "max_us": samples[-1], "mean_us": round(sum(samples) / len(samples))}


def sections(obj: Path) -> dict:
    result = subprocess.check_output([TOOLS / "size.exe", "-A", "-d", obj], text=True)
    sizes = {name: int(size) for name, size in re.findall(r"^(\.\S+)\s+(\d+)\s+\d+", result, re.M)}
    if not {".text", ".data", ".bss", ".rdata"} <= sizes.keys():
        raise ValueError(f"Unexpected sections in {obj}")
    return sizes


def source_files(firmware: Path, legacy: bool = False) -> list[Path]:
    """Use the same constrained path syntax as the editor's build driver."""
    manifest = firmware / "ui_sources.txt"
    if legacy:
        if manifest.exists():
            raise ValueError("Do not use --legacy-source for a layered export")
        names = ["studio_ui.c"]
    else:
        names = manifest.read_text(encoding="ascii").splitlines()
    if not names:
        raise ValueError(f"Empty source list in {firmware}")
    base = firmware.resolve()
    sources, seen = [], set()
    for name in names:
        if not re.fullmatch(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.c", name):
            raise ValueError(f"Invalid generated source name: {name!r}")
        src = firmware / name
        path = src.resolve(strict=True)
        key = str(path).casefold()
        if not path.is_relative_to(base) or not path.is_file() or not path.stat().st_size or key in seen:
            raise ValueError(f"Duplicate, invalid or external generated source: {name}")
        seen.add(key)
        sources.append(src)
    return sources


def link_probe(version: str, work: Path, simulator: Path, probe: Path, library: Path, flags: list[str],
               runner: Path, env: dict, *, compact: bool = False) -> None:
    """Reuse the same allocator probe for either public video signature."""
    alloc = "lv_mem_alloc" if version == "8.4.0" else "lv_malloc"
    api = "studio_video_frame"
    symbols = []
    if compact:
        api += "_rgb565"
        symbols = [f"-D__{prefix}_studio_video_frame=__{prefix}_{api}" for prefix in ("wrap", "real")]
    subprocess.run([TOOLS / "gcc.exe", *flags, *symbols, simulator, probe, "studio_ui.o", library,
                    "-Wl,--wrap=" + api, "-Wl,--wrap=" + alloc, "-o", runner.name],
                   cwd=work, env=env, check=True, timeout=120)


def sample_project(runner: Path, project: dict, rounds: int, env: dict, *, log: Path | None = None) -> dict:
    """Capture every page, every sampled album GIF frame and synthetic video updates."""
    pages = project["pages"]
    frame_bytes = project["width"] * project["height"] * 4
    hashes, videos, captures, media = {}, {}, {}, {}
    log = log or runner.with_suffix(".log")
    with log.open("wb") as errors, subprocess.Popen(
            [runner], cwd=runner.parent, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, bufsize=4 << 20) as child:
        def send(op: str, index: int, payload: bytes = b""):
            command = op.encode("ascii") + b"\n"
            start = time.perf_counter_ns()
            child.stdin.write(command)
            if payload:
                child.stdin.write(payload)
            child.stdin.flush()
            fields = child.stdout.readline(256).decode("ascii").split()
            if len(fields) != 8 or fields[:4] != ["FRAME", str(frame_bytes), str(index), "1"]:
                raise RuntimeError(f"Bad response to {op}: {fields}, see {log}")
            data = child.stdout.read(frame_bytes)
            us = (time.perf_counter_ns() - start) // 1000
            if len(data) != frame_bytes:
                raise RuntimeError("Truncated frame")
            return fields, data, us

        deadline = threading.Timer(180, child.kill)
        deadline.start()
        try:
            initial = next(i for i, page in enumerate(pages) if page["id"] == project["initialPage"])
            send("sample 36 -1 -1", initial)
            for index, page in enumerate(pages):
                key = page["id"]
                image = next((w for w in page["widgets"] if w["type"] == "image" and w["id"] == "media"), None)
                if image:
                    media[key] = {"width": image["w"], "height": image["h"], "interval": image.get("frameMs", 0),
                                  "clip": image.get("videoId"), "frames": []}

                def capture(frame: bytes) -> str:
                    if image:
                        x, y = image["x"], image["y"]
                        right, bottom = x + image["w"], y + image["h"]
                        if x < 0 or y < 0 or right > project["width"] or bottom > project["height"]:
                            raise ValueError(f"Clipped media on {key}")
                        view = memoryview(frame)
                        stamp = hashlib.sha256()
                        for row in range(y, bottom):
                            start = (row * project["width"] + x) * 4
                            stamp.update(view[start:start + image["w"] * 4])
                        media[key]["frames"].append(stamp.hexdigest())
                    return hashlib.sha256(frame).hexdigest()

                fields, poster, _ = send(f"page {index}", index)
                hashes[key] = capture(poster)
                # Album detail pages have one top-level animated image.
                for widget in page["widgets"]:
                    frames = widget.get("frames")
                    if widget["type"] != "image" or not frames:
                        continue
                    sequence = []
                    for _ in frames:
                        _, data, _ = send(f"tick {widget['frameMs']}", index)
                        sequence.append(capture(data))
                    captures[key] = sequence
                    break
                if fields[4] == "0":
                    continue
                token, clip, width, height = fields[4:]
                area = int(width) * int(height)
                # Opaque video input, including colour levels between RGB565 steps.
                patterns = [bytes.fromhex(color) * area for color in
                            ("ff0000ff", "00ff00ff", "213375ff", "f5bf5dff")]
                command = f"video {token} {area * 4}"
                sample_hashes, times = [], []
                for n in range(4 + rounds):
                    result, data, us = send(command, index, patterns[n % 4])
                    if fields[4:] != result[4:]:
                        raise ValueError("Video target changed unexpectedly")
                    if n < 4:
                        sample_hashes.append(capture(data))
                    else:
                        times.append(us)
                if len(set(sample_hashes)) != 4:
                    raise ValueError(f"Video not visibly changing on {key}")
                videos[key] = {"token": int(token), "clip": clip, "width": int(width),
                               "height": int(height), "hashes": sample_hashes, **summarize(times)}
            child.stdin.write(b"quit\n")
            child.stdin.flush()
            if child.wait(timeout=10) != 0:
                raise RuntimeError(f"Simulator failed, see {log}")
        finally:
            deadline.cancel()
            if child.poll() is None:
                child.kill()
    allocation = {}
    for line in log.read_text(encoding="ascii", errors="replace").splitlines():
        if line.startswith("ALLOC "):
            token, source, largest, total = map(int, line.split()[1:])
            if token in allocation:
                raise ValueError("Frame updates continued allocating after the first update")
            allocation[token] = dict(input_bytes=source, largest_allocation=largest, total_allocation=total)
    for video in videos.values():
        if video["token"] not in allocation:
            raise ValueError("LVGL allocator probe did not observe the video buffer")
        video.update(allocation[video["token"]])
    return {"pages": hashes, "gif_frames": captures, "videos": videos, "media": media}


def measure(args: argparse.Namespace) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run) or not 1 <= args.rounds <= 500:
        raise ValueError("Use a simple run name and 1 to 500 rounds")
    base = WORK / args.run
    if base.resolve().parent != WORK.resolve():
        raise ValueError("Invalid output path")
    base.mkdir(parents=True, exist_ok=args.reuse)
    report = base / "resources.json"
    if report.exists():
        raise FileExistsError(f"Choose another run name: {report}")
    project_path, app = args.project.resolve(), args.app.resolve()
    project, records = read_metadata(project_path)
    if project["lvgl"] not in VERSIONS:
        raise ValueError("Unknown LVGL version")
    simulator = HERE.parent / "firmware/hosts/simulator_main.c"
    probe = HERE.parent / "bench/video_alloc_probe.c"
    data = {"schema": 1, "project_bytes": project_path.stat().st_size,
            "project_sha256": digest(project_path), "app_sha256": digest(app),
            "display": [project["width"], project["height"]], "rounds": args.rounds,
            "host": platform.platform(), "gcc_sha256": digest(TOOLS / "gcc.exe"),
            "simulator_sha256": digest(simulator), "probe_sha256": digest(probe),
            "lv_conf_sha256": digest(HERE.parent / "firmware/lv_conf.h"),
            "flags": FLAGS, "reused_build": args.reuse, "legacy_source": args.legacy_source, "versions": {}}
    for version, archive in VERSIONS.items():
        work = base / version
        work.mkdir(exist_ok=args.reuse)
        env = dict(os.environ, TMP=str(work), TEMP=str(work), QT_QPA_PLATFORM="offscreen",
                   QT_QPA_PLATFORM_PLUGIN_PATH=str(DEPS / "plugins/platforms"),
                   PATH=os.pathsep.join(map(str, [TOOLS, DEPS / "bin", os.environ["PATH"]])))
        lvgl = ROOT / ("runtime/lvgl-" + version)
        library = BUILD / ("native-preview-qt" + archive)
        flags = [*FLAGS, "-I" + str(HERE.parent / "firmware"), "-isystem", str(lvgl), "-Ioutput/firmware"]
        if version == "8.4.0":
            flags.append("-DPREVIEW_LVGL8=1")
        gcc = TOOLS / "gcc.exe"
        obj = work / "studio_ui.o"
        firmware = work / "output/firmware"
        runner = work / "probe.exe"
        if not args.reuse:
            local = project_path
            if project["lvgl"] != version:
                local = target_copy(work, version, project, records)
            print(f"{version}: exporting and compiling", flush=True)
            subprocess.run([app, "--export", local, work / "output"], cwd=work, env=env, check=True, timeout=240)
        sources = source_files(firmware, args.legacy_source)
        if not args.reuse:
            response = work / "studio_sources.rsp"
            response.write_text("".join(src.relative_to(work).as_posix() + "\n" for src in sources),
                                encoding="ascii", newline="\n")
            subprocess.run([gcc, *flags, "-nostdlib", "-r", "@" + response.name, "-o", obj.name],
                           cwd=work, env=env, check=True, timeout=360)
        else:
            inputs = [*sources, *firmware.rglob("*.h")]
            if not args.legacy_source:
                inputs.append(firmware / "ui_sources.txt")
            if obj.stat().st_mtime_ns < max(path.stat().st_mtime_ns for path in inputs):
                raise ValueError("Existing object predates generated inputs")
        compact = bool(re.search(rb"(?m)^#define\s+STUDIO_COMPACT_VIDEO\s+1\s*$",
                                 (firmware / "studio_ui.h").read_bytes()))
        link_probe(version, work, simulator, probe, library, flags, runner, env, compact=compact)
        sizes = sections(obj)
        hashes = {src.relative_to(firmware).as_posix(): digest(src) for src in sources}
        source_digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode("ascii")).hexdigest()
        entry = {"sections": sizes, "linked_simulator_sections": sections(runner),
                 "library_sha256": digest(library), "object_sha256": digest(obj), "runner_sha256": digest(runner),
                 "compact_video": compact,
                 "c_sha256": source_digest, "c_files": hashes, "c_bytes": sum(src.stat().st_size for src in sources),
                 "ui_flash_proxy": sizes[".text"] + sizes[".rdata"] + sizes[".data"],
                 "ui_static_ram": sizes[".data"] + sizes[".bss"],
                 **sample_project(runner, project, args.rounds, env)}
        data["versions"][version] = entry
        print(f"{version}: .rdata={sizes['.rdata']}, RAM={entry['ui_static_ram']}, "
              f"pages={len(entry['pages'])}, videos={len(entry['videos'])}", flush=True)
    if data["app_sha256"] != digest(app) or data["project_sha256"] != digest(project_path):
        raise ValueError("Input changed during measurement")
    report.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(report)


def compare(paths: list[Path], media_only: bool = False) -> None:
    old, new = (json.loads(path.read_text(encoding="utf-8")) for path in paths)
    for key in ("schema", "display", "rounds", "gcc_sha256", "simulator_sha256",
                "probe_sha256", "lv_conf_sha256", "flags"):
        if old[key] != new[key]:
            raise ValueError("Mismatched " + key)
    if old["project_sha256"] != new["project_sha256"]:
        print("Project bytes differ. Comparing rendered output across samples.")
    print("Project bytes", old["project_bytes"], "->", new["project_bytes"])
    mismatch = []
    for version in VERSIONS:
        a, b = (report["versions"][version] for report in (old, new))
        if a["library_sha256"] != b["library_sha256"]:
            raise ValueError(f"{version}: LVGL libraries differ")
        print(version)
        for key in ("c_bytes", ".text", ".rdata", ".data", ".bss", "ui_flash_proxy", "ui_static_ram"):
            x, y = (entry["sections"][key] if key.startswith(".") else entry[key] for entry in (a, b))
            print(f"  {key}: {x} -> {y} ({y-x:+d})")
        if media_only:
            if not a.get("media") or not b.get("media"):
                raise ValueError("No album detail regions in one or both reports")
            count = sum(len(item["frames"]) for item in b["media"].values())
            print(f"  Comparing {count} media crops only; surrounding UI can differ")
        for group in (("media", "videos") if media_only else ("pages", "gif_frames", "videos")):
            for page in sorted(a[group].keys() | b[group].keys()):
                before, after = a[group].get(page), b[group].get(page)
                if group == "videos" and before and after:
                    print(f"  {page}: LVGL buffer {before['largest_allocation']} -> "
                          f"{after['largest_allocation']}, P95 {before['p95_us']} -> {after['p95_us']} us")
                    keys = ("width", "height", "clip") if media_only else ("width", "height", "clip", "hashes")
                    if all(before[k] == after[k] for k in keys):
                        continue
                if before != after:
                    mismatch.append(f"{version}/{group}/{page}")
        print(f"  {len(b['pages'])} pages, {sum(map(len, b['gif_frames'].values()))} extra GIF frames, "
              f"{len(b['videos'])} videos")
    if mismatch:
        raise SystemExit("Frame differences: " + ", ".join(mismatch))
    print("All media regions match" if media_only else "All sampled RGBA hashes match")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("measure")
    capture.add_argument("--app", type=Path, required=True)
    capture.add_argument("--project", type=Path, required=True)
    capture.add_argument("--run", required=True, help="fresh directory name below build/native-validation")
    capture.add_argument("--rounds", type=int, default=40)
    capture.add_argument("--reuse", action="store_true", help="explicitly reuse known precompiled studio_ui.o files")
    capture.add_argument("--legacy-source", action="store_true", help="measure an older single-source exporter as baseline")
    comparison = commands.add_parser("compare")
    comparison.add_argument("reports", type=Path, nargs=2)
    comparison.add_argument("--media-only", action="store_true", help="compare album detail images, excluding chrome")
    options = parser.parse_args()
    if options.command == "measure":
        measure(options)
    else:
        compare(options.reports, options.media_only)
