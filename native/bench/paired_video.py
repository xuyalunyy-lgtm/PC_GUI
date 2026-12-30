"""Interleave two generated firmware video ports, reusing existing measured binaries."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import subprocess
import threading
import time

from ..tools.firmware_resources import TOOLS, VERSIONS, WORK, digest, summarize


def run_pair(before: str, after: str, version: str, rounds: int, relinked: bool = False) -> dict:
    if not 1 <= rounds <= 500:
        raise ValueError("Choose 1 to 500 pairs per clip")
    roots = [(WORK / name).resolve() for name in (before, after)]
    if roots[0] == roots[1] or any(root.parent != WORK.resolve() for root in roots):
        raise ValueError("Expected two different run names under build/native-validation")
    reports = [json.loads((root / ("reference.json" if i and relinked else "resources.json"))
                          .read_text(encoding="utf-8")) for i, root in enumerate(roots)]
    if not relinked and reports[0]["simulator_sha256"] != reports[1]["simulator_sha256"]:
        raise ValueError("Different simulator sources")
    for key in ("display", "flags", "gcc_sha256", "probe_sha256", "lv_conf_sha256"):
        if reports[0][key] != reports[1][key]:
            raise ValueError(f"Different {key}")
    ui = [report["versions"][version] for report in reports]
    if (not ui[0]["videos"] or ui[0]["videos"].keys() != ui[1]["videos"].keys()
            or ui[0]["library_sha256"] != ui[1]["library_sha256"]):
        raise ValueError("Need matching videos and LVGL libraries")
    width, height = reports[0]["display"]
    frame_bytes = width * height * 4
    env = dict(os.environ, PATH=str(TOOLS) + os.pathsep + os.environ["PATH"])
    runners = [root / version / "probe.exe" for root in roots]
    output = {"version": version, "pairs_per_clip": rounds, "order": "AB BA", "relinked": relinked,
              "runs": [before, after], "simulator_sha256": [item["simulator_sha256"] for item in reports],
              "runner_sha256": [digest(exe) for exe in runners], "clips": {}}
    for side, entry in enumerate(ui):
        if "runner_sha256" in entry and output["runner_sha256"][side] != entry["runner_sha256"]:
            raise ValueError("Simulator binary changed")
    totals = [[], []]
    with ExitStack() as stack:
        ports = []
        for exe in runners:
            child = stack.enter_context(subprocess.Popen(
                [exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=exe.parent, env=env, bufsize=4 << 20))
            ports.append(child)
            timeout = threading.Timer(180, child.kill)
            timeout.start()
            stack.callback(timeout.cancel)
            stack.callback(child.kill)

        def exchange(side: int, command: bytes, index: int):
            port = ports[side]
            start = time.perf_counter_ns()
            port.stdin.write(command)
            port.stdin.flush()
            header = port.stdout.readline(256).decode("ascii").split()
            if len(header) != 8 or header[:4] != ["FRAME", str(frame_bytes), str(index), "1"]:
                raise RuntimeError(f"Invalid frame header: {header}")
            frame = port.stdout.read(frame_bytes)
            elapsed = (time.perf_counter_ns() - start) // 1000
            if len(frame) != frame_bytes:
                raise RuntimeError("Incomplete RGBA frame")
            return header, frame, elapsed

        for key in ui[0]["videos"]:
            indexes, requests, tokens = [], [], []
            clips = [entry["videos"][key] for entry in ui]
            if any(clips[0][field] != clips[1][field] for field in ("width", "height", "clip")):
                raise ValueError(f"Different dimensions or clip on {key}")
            for side in range(2):
                index = list(ui[side]["pages"]).index(key)
                indexes.append(index)
                head, poster, _ = exchange(side, f"page {index}\n".encode("ascii"), index)
                if hashlib.sha256(poster).hexdigest() != ui[side]["pages"][key]:
                    raise ValueError(f"Different poster for {key}")
                token, clip, w, h = head[4:]
                if (clip, int(w), int(h)) != (clips[side]["clip"], clips[side]["width"], clips[side]["height"]):
                    raise ValueError(f"Wrong video for {key}")
                tokens.append(token)
                count = int(w) * int(h)
                prefix = f"video {token} {count * 4}\n".encode("ascii")
                requests.append([prefix + bytes.fromhex(c) * count for c in
                                 ("ff0000ff", "00ff00ff", "213375ff", "f5bf5dff")])
            values = [[], []]
            for n in range(4 + rounds):
                for side in ((0, 1) if n % 2 == 0 else (1, 0)):
                    head, frame, elapsed = exchange(side, requests[side][n % 4], indexes[side])
                    if head[4] != tokens[side]:
                        raise ValueError(f"Stale frame on {key}")
                    if n < 4:
                        if hashlib.sha256(frame).hexdigest() != clips[side]["hashes"][n]:
                            raise ValueError(f"Changed video frame on {key}")
                    else:
                        values[side].append(elapsed)
                        totals[side].append(elapsed)
            output["clips"][key] = [dict(token=t, **summarize(v)) for t, v in zip(tokens, values)]
        for side, port in enumerate(ports):
            port.stdin.write(b"quit\n")
            port.stdin.flush()
            if port.wait(timeout=10):
                raise RuntimeError("Simulator failed")
            logs = port.stderr.read().decode("ascii").splitlines()
            for key, results in output["clips"].items():
                events = [line for line in logs if line.startswith(f"ALLOC {results[side]['token']} ")]
                if len(events) != 1:
                    raise ValueError(f"Missing or repeated allocations for {key}")
                _, _, source, largest, total = events[0].split()
                results[side].update(input_bytes=int(source), largest_allocation=int(largest),
                                     total_allocation=int(total))
    output["aggregate"] = list(map(summarize, totals))
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--version", choices=VERSIONS, required=True)
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--relinked", action="store_true",
                        help="use the new host with original object and hashes pinned in reference.json")
    args = parser.parse_args()
    report = run_pair(args.before, args.after, args.version, args.rounds, args.relinked)
    dest = WORK / args.after / f"paired-{args.version}-{time.time_ns()}.json"
    dest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for page, rows in report["clips"].items():
        print(page, "allocation bytes", [row["largest_allocation"] for row in rows],
              "P95 us", [row["p95_us"] for row in rows])
    for name, row in zip((args.before, args.after), report["aggregate"]):
        print(name, len(row["samples_us"]), "frames, mean / P95 / max (us):",
              row["mean_us"], row["p95_us"], row["max_us"])
    print(dest)
