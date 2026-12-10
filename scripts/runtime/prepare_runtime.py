#!/usr/bin/env python3
"""Prepare the sidecar runtime shipped with UI Productivity Tool releases."""
from __future__ import annotations

import argparse
from pathlib import Path

from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS
from infrastructure.lvgl_simulator import (
    bundled_runtime_directory,
    download_font_converter,
    prepare_embedded_runtime,
    prepare_target_sdk,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载并准备应用内置的 LVGL 编辑器/模拟器运行环境")
    parser.add_argument("--output", type=Path, default=bundled_runtime_directory(), help="运行环境输出目录（默认：应用目录/runtime）")
    parser.add_argument(
        "--profile",
        choices=("editor", "full"),
        default="full",
        help="editor 仅准备离线编辑与中文字体工具（轻量）；full 同时准备原生模拟器工具链与双版本 LVGL SDK",
    )
    args = parser.parse_args(argv)
    if args.profile == "editor":
        profile, status = download_font_converter(args.output / "font_tools")
        print("编辑器基础运行环境已准备（未下载原生编译工具链）:")
        print("\n".join(status))
        for key, value in profile.items():
            print(f"{key}: {value}")
        return 0
    profile, status = prepare_embedded_runtime(args.output)
    for release in TARGETS:
        if release != DEFAULT_RELEASE:
            sdk = prepare_target_sdk(args.output, release, reuse_installed=False)
            status.append(f"LVGL {release}: {sdk}")
    print("内置完整运行环境已准备:")
    print("\n".join(status))
    for key, value in profile.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
