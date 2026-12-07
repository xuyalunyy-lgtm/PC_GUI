#!/usr/bin/env python3
"""构建可直接由 WebView2/Node 加载的真实 LVGL WASM 预览内核。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
OUT_DEFAULT = HERE / "dist"
BUILD_DEFAULT = HERE / "build-emscripten"
LOCK_FILE = HERE / "toolchain.lock.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _profile() -> dict[str, str]:
    from infrastructure.lvgl_simulator import find_embedded_runtime

    return find_embedded_runtime() or {}


def find_emsdk() -> Path | None:
    candidates = []
    for raw in (os.environ.get("EMSDK"), ROOT / "runtime" / "emsdk"):
        if raw:
            candidates.append(Path(raw))
    for root in candidates:
        if (root / "emsdk.bat").is_file() and (root / "upstream" / "emscripten" / "emcc.bat").is_file():
            return root.resolve()
    return None


def find_lvgl() -> Path:
    profile = _profile()
    value = profile.get("lvgl_root")
    if value and (Path(value) / "lvgl.h").is_file():
        return Path(value).resolve()
    candidates = sorted((ROOT / "runtime").glob("lvgl-9.*"), reverse=True)
    if candidates:
        return candidates[0].resolve()
    raise SystemExit("未找到随附的 LVGL 9.x 源码")


def _tool(name: str) -> str:
    profile = _profile()
    path = profile.get(name)
    if path and Path(path).is_file():
        return str(Path(path).resolve())
    found = shutil.which(name)
    if found:
        return found
    raise SystemExit(f"未找到构建工具: {name}")


def _run_batch(batch: Path, args: list[str], *, cwd: Path) -> None:
    command = subprocess.list2cmdline([str(batch), *args])
    subprocess.check_call([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command], cwd=cwd)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(out_dir: Path = OUT_DEFAULT, *, clean: bool = False) -> Path:
    emsdk = find_emsdk()
    if emsdk is None:
        raise SystemExit("未找到 emsdk 5.0.0，请先安装到 runtime\\emsdk 或设置 EMSDK")
    emcc = emsdk / "upstream" / "emscripten" / "emcc.bat"
    version = subprocess.check_output(
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(emcc), "--version"],
        text=True,
        errors="replace",
    ).splitlines()[0]
    if "5.0.0" not in version:
        raise SystemExit(f"emsdk 版本不匹配，期望 5.0.0，实际: {version}")

    lvgl = find_lvgl()
    cmake = _tool("cmake")
    ninja = _tool("ninja")
    build_dir = BUILD_DEFAULT
    if clean and build_dir.is_dir():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    emcmake = emsdk / "upstream" / "emscripten" / "emcmake.bat"
    configure = [
        cmake, "-S", str(HERE), "-B", str(build_dir), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DLVGL_DIR={lvgl.as_posix()}",
        f"-DPREVIEW_WASM_OUT_DIR={out_dir.as_posix()}",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    ]
    print("配置 LVGL WASM…")
    _run_batch(emcmake, configure, cwd=ROOT)
    print("编译 LVGL WASM…")
    subprocess.check_call([cmake, "--build", str(build_dir), "--config", "Release", "--parallel"], cwd=ROOT)

    js_out = out_dir / "lvgl_preview.js"
    wasm_out = out_dir / "lvgl_preview.wasm"
    if not js_out.is_file() or not wasm_out.is_file():
        raise SystemExit(
            f"构建完成但未在输出目录生成 lvgl_preview.js/.wasm: {out_dir}"
        )

    runtime_src = HERE / "js" / "lvgl_preview_runtime.js"
    runtime_out = out_dir / "lvgl_preview_runtime.js"
    shutil.copy2(runtime_src, runtime_out)
    lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    metadata = {
        **lock,
        "emcc": version,
        "out_dir": str(out_dir),
        "artifacts": {
            js_out.name: {"bytes": js_out.stat().st_size, "sha256": _sha256(js_out)},
            wasm_out.name: {"bytes": wasm_out.stat().st_size, "sha256": _sha256(wasm_out)},
            runtime_out.name: {"bytes": runtime_out.stat().st_size, "sha256": _sha256(runtime_out)},
        },
    }
    (out_dir / "build-info.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (out_dir / "THIRD_PARTY_LICENSES.txt").write_text(
        "LVGL 9.5.0 — MIT License — https://github.com/lvgl/lvgl\n"
        "Emscripten runtime — MIT License — https://github.com/emscripten-core/emscripten\n",
        encoding="utf-8", newline="\n",
    )
    print(f"已生成 {js_out} ({js_out.stat().st_size} bytes)")
    print(f"已生成 {wasm_out} ({wasm_out.stat().st_size} bytes)")
    print(f"已生成 {runtime_out} ({runtime_out.stat().st_size} bytes)")
    return js_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT_DEFAULT)
    parser.add_argument("--clean", action="store_true")
    args = parser.parse_args(argv)
    build(args.out.resolve(), clean=args.clean)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
