"""Offline C99 syntax check of the actual firmware translation units."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

from codegen.device_requirements import required_lvgl_config
from infrastructure.lvgl_simulator import find_embedded_runtime


class CompileCheckError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(issues[0]["message"])


_ERROR = re.compile(r"^(.+?):(\d+):(\d+): (?:fatal )?error: (.*)$")


class CompileSdkUnavailable(ValueError):
    """Optional local dependencies are absent or unreadable."""


def compile_scope(release: str, config: Path | None) -> dict:
    source = "输出目录的 lv_conf.h" if config else "默认宏（LV_CONF_SKIP + 工程必需宏）"
    return {"lvgl_release": release, "kind": "clang_c99_syntax",
            "config": "lv_conf.h" if config else "required_lvgl_config",
            "link": "not_run", "device": "not_run",
            "summary": f"LVGL {release} · clang C99 语法检查 · {source} · 未编译链接 · 未在设备运行"}


def check_generated_c(root: Path, spec: dict, *, config: Path | None = None,
                      cancel_event: threading.Event | None = None) -> None:
    def check_cancelled():
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("已取消编译预检")

    check_cancelled()
    manifest = json.loads((root / "ui_manifest.json").read_bytes())
    if not manifest.get("build"):
        raise ValueError("编译预检需要 LVGL 设备生成器 v2、v3 或 v4")
    release = manifest["lvgl_release"]
    try:
        profile = find_embedded_runtime(release)
    except OSError as exc:
        raise CompileSdkUnavailable(f"无法读取 LVGL {release} SDK，请检查 runtime 目录的访问权限。{exc}") from exc
    if not profile or not profile.get("compiler"):
        raise CompileSdkUnavailable(
            f"未找到随包 LVGL {release} SDK / clang。请安装完整运行环境，源码版可运行 "
            "python -m scripts.runtime.prepare_runtime --profile full。也可取消勾选预检后导出。"
        )
    build = manifest["build"]
    flags = ["-std=c99", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", "-fno-color-diagnostics",
             "-isystem", profile["lvgl_root"]]
    if config is None:
        flags += ["-DLV_CONF_SKIP", *(f"-D{macro}=1" for macro in manifest["required_lvgl_config"])]
    else:
        path = config.resolve().as_posix()
        # 8.x stringifies this macro itself; 9.x includes its value directly.
        flags.append(f"-DLV_CONF_PATH={path}" if release.startswith("8.") else f'-DLV_CONF_PATH="{path}"')
    flags += [f"-I{directory}" for directory in build["include_dirs"]]
    sources = list(build["sources"])
    sources.extend(p.relative_to(root).as_posix() for p in sorted(root.glob("board/*/ui_board_glue.c")))

    def compile_one(source):
        # A superseded dialog check must not launch any more clang jobs.
        # Already running jobs retain the same 30 s per-file timeout.
        check_cancelled()
        try:
            result = subprocess.run([profile["compiler"], *flags, source], cwd=root, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=30,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (subprocess.TimeoutExpired, OSError) as exc:
            return [(source, 1, f"无法完成 clang 检查：{exc}")]
        if not result.returncode:
            return []
        diagnostics = []
        for line in result.stderr.splitlines():
            match = _ERROR.match(line)
            if match:
                file, number, _, reason = match.groups()
                path = (root / file).resolve()
                name = path.relative_to(root.resolve()).as_posix() if path.is_relative_to(root.resolve()) else path.as_posix()
                diagnostics.append((name, int(number), reason))
        return diagnostics or [(source, 1, result.stderr.strip() or "clang 未返回诊断")]

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        errors = dict.fromkeys(item for batch in pool.map(compile_one, sources) for item in batch)
    check_cancelled()
    if not errors:
        return
    issues = []
    for file, line, reason in errors:
        page_id = widget_id = ""
        path = "/board_target" if file.startswith(("board/", "user/")) else "/lvgl_release"
        if file.startswith("data/"):
            path = "/data_contract"
        if file.startswith("ui_i18n"):
            path = "/translations"
        if file.startswith("router/"):
            path = "/initial_page"
        macro = re.search(r"requires (LV_(?:USE|FONT)_\w+)=1", reason) if file == "lv_conf_ui_requirements.h" else None
        if macro and macro[1] == "LV_USE_FONT_COMPRESSED":
            path = "/project_font"  # project_font.compress, not a widget
        elif macro:
            for collection in ("pages", "components"):
                for i, scope in enumerate(spec.get(collection, ())):
                    for widget in scope["widgets"]:
                        one = {**spec, "pages": [{"widgets": [widget]}], "components": []}
                        if macro[1] in required_lvgl_config(one):
                            widget_id = widget["id"]
                            page_id = ("component:" if collection == "components" else "") + scope["name"]
                            path = f"/{collection}/{i}/widgets/{widget_id}"
                            break
                    if widget_id:
                        break
                if widget_id:
                    break
        scope_file = re.match(r"(pages/ui_page_|components/ui_component_)(\w+)\.[ch]$", file)
        if scope_file:
            group = file.split("/")[0]
            name = scope_file[2]
            page_id = ("component:" if group == "components" else "") + name
            index = next(i for i, scope in enumerate(spec[group]) if scope["name"] == name)
            path = f"/{group}/{index}"
        if file.endswith(".c") and (scope_file or file == "ui_styles.c"):
            marker = "/* @ui-source "
            for text in reversed((root / file).read_text(encoding="utf-8").splitlines()[:line]):
                if text.lstrip().startswith(marker):
                    origin = json.loads(text.strip()[len(marker):-3])
                    path, widget_id = origin["dsl_path"], origin["object_id"]
                    parts = path.strip("/").split("/")
                    if parts[0] in ("pages", "components"):
                        name = spec[parts[0]][int(parts[1])]["name"]
                        page_id = ("component:" if parts[0] == "components" else "") + name
                    break
        issues.append(dict(level="error", stage="compile", code="compile.clang", file=file, line=line,
                           message=f"{file}:{line}: {reason}", dsl_path=path, page_id=page_id, widget_id=widget_id))
    raise CompileCheckError(issues)
