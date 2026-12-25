#!/usr/bin/env python3
"""CLI entrypoint for native Qt/LVGL UI generator and tuner (library API lives in codegen.api)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from codegen.api import *  # noqa: F401, F403
from codegen.api import (
    _collect_widget_font_sizes,
    _generate_project_v1,
    _lvgl_code,
    _lvgl_dimension,
    _lvgl_part,
    _lvgl_router_code,
    _lvgl_state,
    _lvgl_widget_names,
    _main_style_items,
    _normalize_font_size,
    _project_page_spec,
    _qt_router_code,
    _qt_widget_body,
    _remove_stale_generated,
    _source_verification_errors,
    _validate_event,
    _validate_widget_parents,
    _verify_staged_source,
    _write_if_changed,
)


def doctor() -> int:
    """Report local runtime/toolchain capabilities without changing the machine."""
    print(f"python: {sys.version.split()[0]}")
    try:
        from desktop.webview2_embed import detect_evergreen_webview2, host_executable_path
        host = host_executable_path()
        evergreen = detect_evergreen_webview2()
        if host.is_file() or evergreen:
            print(f"webview2: available ({evergreen or host})")
        else:
            print("webview2: missing")
    except Exception as exc:  # noqa: BLE001
        print(f"webview2: missing ({exc})")
    found = []
    for name in ("cl", "clang-cl", "clang", "gcc", "g++", "c++", "cc"):
        path = shutil.which(name)
        if path:
            found.append(f"{name}={path}")
    print("compilers: " + (", ".join(found) if found else "none"))
    try:
        from infrastructure.native_sdk import inspect_native_sdk
        sdk_info = inspect_native_sdk(verify_all_files=False)
        print(f"native-sdk: {sdk_info['state']}" + (f" ({sdk_info['root']})" if sdk_info.get("root") else ""))
    except Exception as exc:  # noqa: BLE001
        print(f"native-sdk: error ({exc})")
    print("static-verify: available")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Native Qt/LVGL UI productivity tool")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate"); gen.add_argument("spec", type=Path); gen.add_argument("-o", "--output", type=Path, required=True)
    gen.add_argument("--strict", action="store_true", help="将缺失图片等资源问题升级为错误并阻断生成")
    from codegen.board_scaffolds import BOARD_TARGET_IDS
    gen.add_argument("--board-target", choices=sorted(BOARD_TARGET_IDS))
    gen.add_argument("--compile-check", action="store_true",
                     help="随包 clang C99 语法检查，优先用输出目录的 lv_conf.h，否则用默认宏。失败不发布，未编译链接或上板")
    for action in ("pack", "unpack"):
        archive = sub.add_parser(action, help="打包或展开 .lvglproj.zip")
        archive.add_argument("source", type=Path)
        archive.add_argument("-o", "--output", type=Path, required=True)
    tune = sub.add_parser("tune"); tune.add_argument("spec", type=Path); tune.add_argument("--set", dest="changes", action="append", required=True); tune.add_argument("-o", "--output", type=Path, required=True)
    tune.add_argument("--strict", action="store_true", help="将缺失图片等资源问题升级为错误并阻断生成")
    migrate = sub.add_parser("migrate-assets", help="列出可从旧共享目录显式迁入的图片")
    migrate.add_argument("spec", type=Path)
    migrate.add_argument("--apply", action="store_true", help="确认将列出的图片复制到工程 images 目录")
    syn = sub.add_parser("sync", help="仅支持旧版 v1 单文件输出：从 C/C++ 反向提取 JSON（不支持 v2/v3/v4）")
    syn.add_argument("source", type=Path); syn.add_argument("-o", "--output", type=Path, required=True)
    comp = sub.add_parser("compile-verify"); comp.add_argument("source", type=Path); comp.add_argument("--compiler"); comp.add_argument("-I", "--include-dir", action="append", default=[]); comp.add_argument("-D", "--define", action="append", default=[])
    ver = sub.add_parser("verify"); ver.add_argument("source", type=Path)
    sdk_install = sub.add_parser("install-sdk", help="从离线 Native SDK 压缩包安装到可写用户目录")
    sdk_install.add_argument("archive", type=Path, help="LVGLGui-native-sdk-windows-x64.zip 路径")
    sdk_install.add_argument("--target", type=Path, default=None, help="安装目标 runtime 目录（默认：用户数据目录/runtime）")
    sdk_install.add_argument("--sha256", default=None, help="压缩包 SHA-256 校验值（默认读取压缩包旁的 .sha256 文件）")
    sdk_install.add_argument("--allow-unverified", action="store_true",
                             help="没有校验值时也安装（包内文件仍按清单逐一校验）")
    sdk_install.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON 格式结果")
    sdk_stat = sub.add_parser("sdk-status", help="检查配套 Windows Native SDK 的安装与校验状态")
    sdk_stat.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON 格式结果")
    sub.add_parser("doctor")
    resources = sub.add_parser("resource-report", help="只读输出 LVGL 资源估算 JSON")
    resources.add_argument("spec", type=Path)
    resources.add_argument("-o", "--output", type=Path, help="写入新的报告文件，已有文件不会被覆盖")
    resources.add_argument("--color-depth", type=int, choices=(16, 32), default=16)
    resources.add_argument("--keep-page", action="store_true", help="模拟 API v3/v4 在切页时保留旧页")
    args = parser.parse_args()
    try:
        if args.command == "resource-report":
            from application.resource_budget import detailed_resource_report
            from domain.project import validate_spec
            from infrastructure.project_assets import ProjectAssets as ReportAssets
            source = Path(os.path.abspath(args.spec))
            project = json.loads(source.read_text(encoding="utf-8-sig"))
            validate_spec(project)
            if project.get("framework") != "lvgl":
                raise ValueError("仅支持 LVGL 工程")
            report = detailed_resource_report(project, ReportAssets(source.parent / "images"),
                                              color_depth=args.color_depth, keep_page=args.keep_page)
            result = json.dumps(report, ensure_ascii=False, indent=2)
            if args.output:
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(result + "\n")
            else:
                print(result)
            return 0
        if args.command in ("pack", "unpack"):
            from application.project_archive import pack_project, unpack_project
            if args.command == "pack":
                source = Path(os.path.abspath(args.source))  # '..' folded like generate/tune
                print(pack_project(json.loads(source.read_bytes()), ProjectAssets(source.parent / "images"), args.output))
            else:
                print(unpack_project(args.source, args.output))
            return 0
        if args.command == "sync":
            sync(args.source, args.output)
            print(args.output)
            return 0
        if args.command == "compile-verify":
            return compile_verify(args.source, args.compiler, args.include_dir, args.define)
        if args.command == "verify":
            return verify_source(args.source)
        if args.command == "install-sdk":
            from infrastructure.native_sdk import install_native_sdk_archive
            result = install_native_sdk_archive(args.archive, args.target, expected_sha256=args.sha256,
                                                require_checksum=not args.allow_unverified)
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"Native SDK 已安装到: {result['installed_dir']} (compat={result['sdk_compat_id']}, files={result['file_count']})")
            return 0
        if args.command == "sdk-status":
            from infrastructure.native_sdk import inspect_native_sdk, read_package_manifest
            pkg_manifest = read_package_manifest() or {}
            info = inspect_native_sdk(expected_compat_id=pkg_manifest.get("expected_sdk_compat_id"), verify_all_files=True)
            if args.as_json:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                print(f"state: {info['state']}")
                print(f"message: {info['message']}")
                if info.get("root"):
                    print(f"root: {info['root']}")
                for err in info.get("errors", []):
                    print(f"error: {err}", file=sys.stderr)
            return 0 if info["state"] in ("installed", "not_installed") else 1
        if args.command == "doctor":
            return doctor()
        if args.command == "migrate-assets":
            from application.cli_export import migrate_cli_assets
            return migrate_cli_assets(args)
        from application.cli_export import publish_cli_project
        return publish_cli_project(args, generate=generate, set_property=set_property, verify=_verify_staged_source)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
