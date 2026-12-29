#!/usr/bin/env python3
"""构建可直接由 WebView2/Node 加载的真实 LVGL WASM 预览内核。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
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


def find_lvgl(release: str = "9.5.0") -> Path:
    from infrastructure.lvgl_simulator import find_embedded_runtime

    profile = find_embedded_runtime(release) or {}
    path = Path(profile.get("lvgl_root") or ROOT / "runtime" / f"lvgl-{release}")
    if not (path / "lvgl.h").is_file():
        raise SystemExit(f"未找到 LVGL {release} 源码")
    return path.resolve()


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


def build(out_dir: Path = OUT_DEFAULT, *, clean: bool = False, release: str = "9.5.0") -> Path:
    lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    expected_version = lock["emsdk_version"]
    emsdk = find_emsdk()
    if emsdk is None:
        raise SystemExit(f"未找到 emsdk {expected_version}，请先安装到 runtime\\emsdk 或设置 EMSDK")
    git = ["git", "-C", str(emsdk)]
    if (not (emsdk / ".git").exists() or
            subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != lock["emsdk_revision"] or
            subprocess.run([*git, "diff", "--quiet", "HEAD", "--"]).returncode):
        raise SystemExit("emsdk 提交与锁文件不符或存在本地修改，请检查后运行 bootstrap_runtime.ps1")
    emcc = emsdk / "upstream" / "emscripten" / "emcc.bat"
    version = subprocess.check_output(
        [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(emcc), "--version"],
        text=True,
        errors="replace",
    ).splitlines()[0]
    if not re.search(rf"(?<![\d.]){re.escape(expected_version)}(?![\d.])", version):
        raise SystemExit(f"emsdk 版本不匹配，期望 {expected_version}，实际: {version}")

    if release not in lock["lvgl_versions"]:
        raise ValueError(f"不支持的 LVGL 版本 {release}")
    lvgl = find_lvgl(release)
    factory = "createLvglPreview8" if release == "8.4.0" else "createLvglPreview"
    cmake = _tool("cmake")
    ninja = _tool("ninja")
    build_dir = BUILD_DEFAULT / release
    if clean and build_dir.is_dir():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    # emcc writes an intermediate module, then optimises it in place. Never
    # expose that intermediate to a running editor or a verification job.
    stage = build_dir / "publish"

    emcmake = emsdk / "upstream" / "emscripten" / "emcmake.bat"
    configure = [
        cmake, "-S", str(HERE), "-B", str(build_dir), "-G", "Ninja",
        f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}",
        f"-DPREVIEW_RELEASE={release}", f"-DPREVIEW_FACTORY={factory}",
        f"-DLVGL_DIR={lvgl.as_posix()}",
        f"-DPREVIEW_WASM_OUT_DIR={stage.as_posix()}",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    ]
    print("配置 LVGL WASM…")
    _run_batch(emcmake, configure, cwd=ROOT)
    print("编译 LVGL WASM…")
    jobs = os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL") or "6"
    subprocess.check_call([cmake, "--build", str(build_dir), "--config", "Release", "--parallel", jobs], cwd=ROOT)

    js_out = stage / "lvgl_preview.js"
    wasm_out = stage / "lvgl_preview.wasm"
    if not js_out.is_file() or not wasm_out.is_file():
        raise SystemExit(
            f"构建完成但未在输出目录生成 lvgl_preview.js/.wasm: {stage}"
        )

    runtime_src = HERE / "js" / "lvgl_preview_runtime.js"
    runtime_out = stage / "lvgl_preview_runtime.js"
    shutil.copy2(runtime_src, runtime_out)
    metadata = {
        **lock,
        "emcc": version,
        "lvgl_version": release,
        "color_depth": 16,
        "display_format": "RGB565",
        "factory": factory,
        "flags": [flag.replace("createLvglPreview", factory) for flag in lock["flags"]],
        "artifacts": {
            js_out.name: {"bytes": js_out.stat().st_size, "sha256": _sha256(js_out)},
            wasm_out.name: {"bytes": wasm_out.stat().st_size, "sha256": _sha256(wasm_out)},
            runtime_out.name: {"bytes": runtime_out.stat().st_size, "sha256": _sha256(runtime_out)},
        },
    }
    (stage / "build-info.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (stage / "THIRD_PARTY_LICENSES.txt").write_text(
        f"LVGL {release} — MIT License — https://github.com/lvgl/lvgl\n"
        "Emscripten runtime — MIT License — https://github.com/emscripten-core/emscripten\n",
        encoding="utf-8", newline="\n",
    )
    # Copy across volumes first. Each final file replacement is local and
    # atomic; the metadata is published last so readers can check the set.
    _publish_files(stage, out_dir, [*metadata["artifacts"], "THIRD_PARTY_LICENSES.txt", "build-info.json"])
    for name, info in metadata["artifacts"].items():
        print(f"已生成 {out_dir / name} ({info['bytes']} bytes)")
    return out_dir / js_out.name


def _publish_files(stage: Path, out_dir: Path, names: list[str]) -> None:
    # On Windows a private TemporaryDirectory passes its owner-only ACL to
    # moved files. Public build outputs should inherit the destination ACL.
    temp = out_dir / f".lvgl-preview-{uuid.uuid4().hex}"
    temp.mkdir()
    try:
        for name in names:
            shutil.copy2(stage / name, temp / name)
        for name in names:
            (temp / name).replace(out_dir / name)
    finally:
        for name in names:
            (temp / name).unlink(missing_ok=True)
        temp.rmdir()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT_DEFAULT)
    parser.add_argument("--clean", action="store_true")
    releases = json.loads(LOCK_FILE.read_text(encoding="utf-8"))["lvgl_versions"]
    parser.add_argument("--release", choices=releases, help="仅构建指定版本，默认构建两版")
    args = parser.parse_args(argv)
    for release in ([args.release] if args.release else releases):
        directory = args.out.resolve()
        if release == "8.4.0":
            directory /= "lvgl8"
        build(directory, clean=args.clean, release=release)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
