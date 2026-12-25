"""Copyable firmware inputs of one completed LVGL export."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

from application.project_export import (
    PreparedExport, _Baseline, _DELIVERY_RECEIPT as _RECORD, _MANIFEST, _MODERN_FILE, _RECEIPT, _SHA256,
    _USER, _check_project_ownership, _json_bytes, _relative, _sha,
)
from infrastructure.publication import PublicationConflict, file_digest, publish_files, recover_publication

_SCHEMA = "agent-gui.firmware-delivery.v1"
_GUIDE = "更新清单.md"
_FOLDERS = (".agent-gui", "board", "board/stm32cubeide", "user_template", "firmware",
            "firmware/data", "firmware/pages", "firmware/router", "firmware/components",
            "firmware/dependencies/fonts", "firmware/dependencies/lvgl_assets")
# Copy board/ contents to the UI root. Only ship the chosen build system.
_BOARDS = {
    "generic_cmake": {"CMakeLists.txt": "CMakeLists.txt"},
    "esp_idf": {"CMakeLists.txt": "board/esp_idf/CMakeLists.txt", "idf_component.yml": "idf_component.yml"},
    "platformio": {"library.json": "library.json"},
    "stm32cubeide": {f"stm32cubeide/ui_board_glue.{s}": f"board/stm32cubeide/ui_board_glue.{s}" for s in ("c", "h")},
}
_NOTES = {
    "generic_cmake": "将 UI 根目录作为 CMake 子目录加入，链接 ui_generated 和 lvgl::lvgl。",
    "esp_idf": "UI 根目录放在 ESP-IDF 工程的 components/ 下。使用本包的组件 CMakeLists.txt，勿混用通用版本。",
    "platformio": "UI 根目录放在 PlatformIO 工程的 lib/ 下，由 library.json 选择源码。",
    "stm32cubeide": "在 CubeIDE 中按清单加入源码和头文件目录，含 stm32cubeide 内的启动代码。",
}
_BOARD_FILES = {"board/" + dest for files in _BOARDS.values() for dest in files}
_TEMPLATE_FILES = {"user_template/" + name.removeprefix("user/") for name in _USER if name.endswith((".c", ".h"))}


def _templates(api: int) -> dict[str, bytes]:
    # Full exports preserve business code. Emit clean templates independently.
    if api == 2:
        from codegen.generate_v2 import emit_user_hooks_stub
        modules = {"ui_user_hooks": emit_user_hooks_stub()}
    elif api in (3, 4):
        from codegen.v3.generate_v3 import emit_user_hooks_stub, emit_device_port_stub, emit_v2_compat_adapter
        modules = {"ui_user_hooks": emit_user_hooks_stub(), "ui_device_data_port": emit_device_port_stub(),
                   "ui_data_port_v2_compat": emit_v2_compat_adapter()}
    else:
        raise ValueError(f"未支持的生成器 API v{api}")
    return {f"user/{name}.{ext}": text.encode("utf-8")
            for name, pair in modules.items() for ext, text in zip(("h", "c"), pair)}


def _allowed(name: str) -> bool:
    if _relative(name) == _GUIDE or name in _TEMPLATE_FILES or name in _BOARD_FILES:
        return True
    prefix, _, rel = name.partition("/")
    return bool(prefix == "firmware" and rel.endswith((".c", ".h")) and _MODERN_FILE.fullmatch(rel)
                and not rel.startswith(("board/", "test_support/", "dependencies/images/")))


def _payload(manifest: dict, stage: Path, owner: dict) -> dict[str, bytes | Path]:
    build = manifest["build"]
    templates = _templates(manifest["generator_api_version"])
    board = manifest.get("board_target", "generic_cmake")
    names = set(manifest["generated_files"])
    sources = build["sources"]
    if len(set(sources)) != len(sources) or not all(s.endswith(".c") for s in sources):
        raise ValueError("构建清单包含重复或无效的源码")
    headers = {name for name in names if name.endswith(".h")
               and str(PurePosixPath(name).parent) in build["include_dirs"]}
    inputs = headers | set(sources)
    if build["entry_header"] not in headers or not templates.keys() <= inputs:
        raise ValueError("构建清单缺少入口头文件或用户接口")

    def generated(name: str) -> Path:
        if _relative(name) not in names or name not in owner["files"]:
            raise ValueError(f"无法取得本次导出文件 {name}")
        return stage / name

    result: dict[str, bytes | Path] = {}
    for name in sorted(inputs):
        if name in templates:
            result["user_template/" + name.removeprefix("user/")] = templates[name]
        else:
            result["firmware/" + name] = generated(name)
    for dest, source in _BOARDS[board].items():
        result["board/" + dest] = generated(source)
    for name in result:
        if not _allowed(name):
            raise ValueError(f"不支持的固件文件 {name}")
    return result


def _destination(name: str) -> str:
    prefix, _, rel = name.partition("/")
    return ("user/" if prefix == "user_template" else "") + rel


def _guide(manifest: dict, current: dict[str, str], previous: dict[str, str] | None) -> bytes:
    build = manifest["build"]
    board = manifest.get("board_target", "generic_cmake")
    macros = ", ".join(f"`{m}=1`" for m in manifest["required_lvgl_config"]) or "无"
    sources = list(build["sources"]) + [dest for dest in _BOARDS[board] if dest.endswith(".c")]
    includes = list(build["include_dirs"]) + (["stm32cubeide"] if board == "stm32cubeide" else [])
    headers = sorted(_destination(name) for name in current if name.endswith(".h"))
    scope = manifest.get("compile_scope", {}).get("summary")
    check = "完整导出预检通过 · " + scope if scope else "未预检。请在目标工程编译链接并上板验证。"
    lines = [
        "# 固件更新清单", "",
        f"{manifest['project']} · LVGL {manifest['lvgl_release']} · API v{manifest['generator_api_version']} · {board}",
        "", check, "", "## 复制步骤", "",
        "1. 将 firmware/ 的内容按相对路径复制到固件的 UI 根目录，保留原有 user/。",
        "2. 首次接入时把 user_template/ 内的文件放入 UI 根目录下的 user/。更新时仅补缺失文件，已有业务代码手动核对，勿覆盖。",
        "3. 将 board/ 的内容复制到 UI 根目录。若已自定义板级文件，请手动合并。",
        "4. " + _NOTES[board],
        "5. 每个源文件只编译一次。不要同时加入完整导出目录、复制包目录或 user_template/。",
        "", "生成复制包不会自动同步固件。桌面版经确认后可同步 firmware/ 中的 LVGL 文件，业务和板级代码仍需手动核对。",
        "手动复制时若跳过中间版本，请按下方完整清单逐项核对。",
        "", "## 本版完整构建清单", "",
        f"入口头文件 `{build['entry_header']}`，以下路径均相对 UI 根目录。",
        "", "头文件搜索目录 " + "、".join(f"`{d}`" for d in includes),
        "", "lv_conf.h 必需宏 " + macros,
    ]

    def section(title: str, items) -> None:
        lines.extend(["", "### " + title, ""])
        lines.extend([f"- {item}" for item in items] or ["无"])

    section("源文件", (f"`{s}`" for s in sources))
    section("头文件", (f"`{h}`" for h in headers))
    section("业务模板落点", (f"`{n}` → `{_destination(n)}`" for n in current if n.startswith("user_template/")))
    section("板级文件落点", (f"`board/{n}` → `{n}`" for n in _BOARDS[board]))
    if previous is None:
        lines += ["", "尚无上次成功交付记录，请按完整清单接入。"]
    else:
        lines += ["", "## 与上次成功生成交付目录相比", "",
                  "以下变化仅反映复制包内容，不代表设备已更新。模板变化需手动合并，移出构建时请保留手写文件。"]
        old = previous.keys() - {_GUIDE}
        for title, names in (("新增", current.keys() - old),
                             ("变化", {n for n in current.keys() & old if current[n] != previous[n]}),
                             ("建议移出构建", old - current.keys())):
            section(title, (f"`{n}` → `{_destination(n)}`" for n in sorted(names)))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _previous(baseline: _Baseline, owner: dict) -> dict[str, str] | None:
    raw = baseline.read(_RECORD)
    if raw is None:
        return None
    return _validated_record(json.loads(raw), owner)


def _validated_record(record: dict, owner: dict) -> dict[str, str]:
    if (not isinstance(record, dict) or record.get("schema") != _SCHEMA
            or not isinstance(record.get("files"), dict) or _GUIDE not in record["files"]
            or not isinstance(record.get("project"), str) or not record["project"].strip()
            or not isinstance(record.get("project_id", ""), str)):
        raise PublicationConflict("复制目录缺少有效的归属记录，请另选输出目录")
    _check_project_ownership(record["project"], record.get("project_id", ""),
                             current_project=owner["project"], current_id=owner.get("project_id", ""))
    for name, digest in record["files"].items():
        if not _allowed(name) or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise PublicationConflict(f"复制目录的文件记录无效：{name}")
    return record["files"]


def _publish(output: Path, manifest: dict, stage: Path, receipt: bytes) -> Path:
    destination = output.with_name(output.name + "-delivery")
    owner = json.loads(receipt)
    # The original single-page DSL uses "page" instead of "project". Its
    # normalized name lives in the generated manifest, even for API v2.
    owner["project"] = owner.get("project") or manifest["project"]
    payload = _payload(manifest, stage, owner)
    recover_publication(output=destination)
    baseline = _Baseline(destination, folders=_FOLDERS)
    previous = _previous(baseline, owner)
    owned = previous or {}
    # Refuse stray files instead of offering a contaminated copy tree. Empty
    # managed directories left behind after board/API switches are harmless.
    for matches in baseline.entries.values():
        for name, kind in matches:
            if kind == "dir" and name in baseline.scanned:
                continue
            if kind != "file" or (name not in owned and name != _RECORD):
                raise PublicationConflict(f"复制目录含未管理的文件或目录，已保留：{destination / name}")
    for name, digest in owned.items():
        if baseline.digest(name) not in (None, digest):
            raise PublicationConflict(f"复制目录中的文件已被修改，已保留：{destination / name}")

    hashes = {name: _sha(data) if isinstance(data, bytes) else owner["files"][data.relative_to(stage).as_posix()]
              for name, data in payload.items()}
    payload[_GUIDE] = _guide(manifest, hashes, previous)
    hashes[_GUIDE] = _sha(payload[_GUIDE])
    payload[_RECORD] = _json_bytes({"schema": _SCHEMA, "project": owner["project"],
                                     "project_id": owner.get("project_id", ""), "files": hashes})
    files = {destination / name: (baseline.digest(name), payload.get(name))
             for name in owned.keys() | payload.keys()}
    pinned = {destination / name: hashes[name] for name, data in payload.items() if isinstance(data, Path)}

    def still_current() -> None:
        if file_digest(output / _RECEIPT) != _sha(receipt):
            raise PublicationConflict("完整导出已更新，未发布过期的复制目录")

    publish_files(files, output=destination, guard=still_current, source_digests=pinned)
    return destination


def publish_firmware_delivery(output: Path, prepared: PreparedExport) -> dict[str, str]:
    """Call only after the full export committed, while its private stage is alive."""
    try:
        output = Path(os.path.abspath(output))
        _, path = prepared.files.get(output / _MANIFEST, (None, None))
        if not isinstance(path, Path):
            return {}
        manifest = json.loads(path.read_bytes())
        if not manifest.get("build"):  # Legacy v1 and Qt keep their existing entry points.
            return {}
        receipt = prepared.files[output / _RECEIPT][1]
        if not isinstance(receipt, bytes):
            raise PublicationConflict("缺少完整导出记录")
        return {"delivery_path": str(_publish(output, manifest, path.parent, receipt))}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return {"delivery_error": str(exc)}
