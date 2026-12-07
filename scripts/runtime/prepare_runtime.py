#!/usr/bin/env python3
"""Prepare the sidecar runtime shipped with UI Productivity Tool releases."""
from __future__ import annotations

import argparse
from pathlib import Path

from domain.lvgl_targets import DEFAULT_RELEASE, TARGETS
from infrastructure.lvgl_simulator import bundled_runtime_directory, prepare_embedded_runtime, prepare_target_sdk


def main() -> int:
    parser = argparse.ArgumentParser(description="下载并准备应用内置的 LVGL 模拟器运行环境")
    parser.add_argument("--output", type=Path, default=bundled_runtime_directory(), help="运行环境输出目录（默认：应用目录/runtime）")
    args = parser.parse_args()
    profile, status = prepare_embedded_runtime(args.output)
    for release in TARGETS:
        if release != DEFAULT_RELEASE:
            sdk = prepare_target_sdk(args.output, release, reuse_installed=False)
            status.append(f"LVGL {release}: {sdk}")
    print("内置运行环境已准备:")
    print("\n".join(status))
    for key, value in profile.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
