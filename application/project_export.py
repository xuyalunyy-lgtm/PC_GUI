"""Prepare a generator delivery without modifying the existing output tree."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Any

from codegen.c_support import BEGIN, END
from domain.generation import resolve_generation_target
from domain.identifiers import image_symbol
from domain.project import normalize_project
from infrastructure.publication import PublicationConflict, file_digest, recover_publication
from infrastructure.project_assets import iter_asset_refs, normalize_asset_name


_RECEIPT = ".agent-gui/export-ownership.json"
_DELIVERY_RECEIPT = ".agent-gui/firmware-delivery.json"
_RECEIPT_SCHEMA = "agent-gui.export-ownership.v1"
_MANIFEST = "ui_manifest.json"
_USER = ("user/ui_user_hooks.h", "user/ui_user_hooks.c",
         "user/ui_device_data_port.h", "user/ui_device_data_port.c",
         "user/ui_data_port_v2_compat.h", "user/ui_data_port_v2_compat.c", "user/v2_to_v3_migration_report.json")
_CODE = {".c", ".cpp", ".h"}
_LAYOUT = (".agent-gui", "pages", "components", "router", "dependencies", "dependencies/images",
           "dependencies/lvgl_assets", "dependencies/fonts", "data", "preview", "test_support",
           "board", "board/esp_idf", "board/platformio", "board/stm32cubeide", "user", "user/legacy_slots")
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class ProjectOwnershipConflict(PublicationConflict):
    """Raised when an export directory already has an ownership receipt for another project."""

    def __init__(self, message: str, *, owner_project: str = "", owner_id: str = ""):
        super().__init__(message)
        self.owner_project = owner_project
        self.owner_id = owner_id


class ExportVerificationError(ValueError):
    def __init__(self, failed_files: list[str]) -> None:
        self.failed_files = failed_files
        super().__init__("生成结果静态校验失败: " + ", ".join(failed_files))


@dataclass(frozen=True)
class PreparedExport:
    files: dict[Path, tuple[str | None, Path | bytes | None]]
    paths: list[Path]


def _relative(name: object) -> str:
    if not isinstance(name, str) or any(
        part in {"", ".", ".."} or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
        or re.search(r"~[0-9]+(?:\.|$)", part)
        or any(c in '\\:<>"|?*' or ord(c) < 32 for c in part)
        for part in name.split("/")
    ):
        raise PublicationConflict(f"Unsafe export path: {name!r}")
    return name


def _directory(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise PublicationConflict(f"Expected an ordinary export directory: {path}")
    return True


def _parents(path: Path) -> bool:
    for parent in reversed(path.parents):
        if not _directory(parent):
            return False
    return True


def _is_user(name: str) -> bool:
    return name.split("/", 1)[0].casefold() == "user"


def _reserved(name: str) -> bool:
    return any(part.casefold() == ".agent-gui" or part.casefold().startswith(".agent-gui-publication-")
               for part in name.split("/"))


def _mode(info: os.stat_result) -> str:
    if getattr(info, "st_file_attributes", 0) & _REPARSE:
        return "unsafe"
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    if stat.S_ISREG(info.st_mode):
        return "file"
    return "unsafe"


class _Baseline:
    """Names and relevant file bytes observed before invoking the generator."""

    def __init__(self, root: Path, *, folders: tuple[str, ...] = _LAYOUT):
        self.root = root
        self.entries: dict[str, list[tuple[str, str]]] = {}
        self.scanned: set[str] = set()
        self.digests: dict[str, str | None] = {}
        if _parents(root):
            self.scan("")
        else:
            self.scanned.add("")
        for folder in folders:
            self.scan(folder)

    def scan(self, folder: str) -> None:
        if folder in self.scanned:
            return
        if folder:
            parent = folder.rpartition("/")[0]
            self.scan(parent)
            if (folder, "dir") not in self.entries.get(folder.casefold(), ()):
                return
        if _directory(self.root / folder):
            with os.scandir(self.root / folder) as entries:
                for item in entries:
                    name = f"{folder}/{item.name}" if folder else item.name
                    self.entries.setdefault(name.casefold(), []).append((
                        name, _mode(item.stat(follow_symlinks=False)),
                    ))
        self.scanned.add(folder)

    def locate(self, name: str) -> Path | None:
        parts = name.split("/")
        for i in range(len(parts)):
            folder = "/".join(parts[:i])
            if folder not in self.scanned:
                raise PublicationConflict(f"Export target is inside an unowned directory: {self.root / name}")
            prefix = "/".join(parts[:i + 1])
            matches = self.entries.get(prefix.casefold(), ())
            if not matches:
                return None
            expected = "file" if i == len(parts) - 1 else "dir"
            if list(matches) != [(prefix, expected)]:
                raise PublicationConflict(f"Unsafe or colliding export target: {self.root / prefix}")
        return self.root / name

    def digest(self, name: str) -> str | None:
        if name not in self.digests:
            path = self.locate(name)
            if path is None:
                self.digests[name] = None
            else:
                digest = file_digest(path) if _parents(path) else None
                if digest is None:
                    raise PublicationConflict(f"Export target changed during preparation: {path}")
                self.digests[name] = digest
        return self.digests[name]

    def read(self, name: str) -> bytes | None:
        path = self.locate(name)
        if path is None:
            self.digests[name] = None
            return None
        if not _parents(path) or _mode(path.lstat()) != "file":
            raise PublicationConflict(f"Export target changed during preparation: {path}")
        raw = path.read_bytes()
        digest = _sha(raw)
        if self.digests.setdefault(name, digest) != digest:
            raise PublicationConflict(f"Export target changed during preparation: {path}")
        return raw


def _json(raw: bytes | None) -> Any:
    try:
        return json.loads(raw) if raw is not None else None
    except (ValueError, UnicodeError):
        return None


def _json_bytes(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _receipt_metadata(baseline: _Baseline) -> tuple[dict[str, str], str, str]:
    raw = baseline.read(_RECEIPT)
    if raw is None:
        return {}, "", ""
    metadata = _json(raw)
    if not isinstance(metadata, dict) or metadata.get("schema") != _RECEIPT_SCHEMA or not isinstance(metadata.get("files"), dict):
        raise PublicationConflict(f"Unrecognized export ownership receipt: {baseline.root / _RECEIPT}")
    files = metadata["files"]
    seen: set[str] = set()
    for name, digest in files.items():
        if (not (_MODERN_FILE.fullmatch(_relative(name)) or _LEGACY_FILE.fullmatch(name)) or _reserved(name)
                or name.casefold() in seen
                or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
            raise PublicationConflict(f"Invalid export ownership entry: {name!r}")
        seen.add(name.casefold())
        baseline.scan(name.rpartition("/")[0])
    owner_project = str(metadata.get("project") or "").strip()
    owner_id = str(metadata.get("project_id") or "").strip()
    return files, owner_project, owner_id


def _check_project_ownership(
    owner_project: str,
    owner_id: str,
    *,
    current_project: str,
    current_id: str,
    allow_takeover: bool = False,
) -> None:
    if allow_takeover:
        return
    if owner_id and current_id:
        if owner_id == current_id:
            return
        label = owner_project or owner_id
        raise ProjectOwnershipConflict(
            f"目标目录属于其他工程（{label}），请确认接管或另选输出目录",
            owner_project=owner_project,
            owner_id=owner_id,
        )
    if owner_project and current_project and owner_project != current_project:
        raise ProjectOwnershipConflict(
            f"目标目录属于其他工程（{owner_project}），请确认接管或另选输出目录",
            owner_project=owner_project,
            owner_id=owner_id,
        )


def _receipt(baseline: _Baseline) -> dict[str, str]:
    files, _owner_project, _owner_path = _receipt_metadata(baseline)
    return files


_MODERN_FILE = re.compile(
    rf"(?:pages/ui_page_{_IDENT}\.[ch]|components/ui_component_{_IDENT}\.[ch]|router/ui_router\.[ch]|"
    r"dependencies/(?:images/(?:[^/]+/)*[^/]+|lvgl_assets/ui_img_[A-Za-z0-9_]+\.(?:c|meta\.json))|"
    r"dependencies/fonts/(?:ui_project_font(?:_[0-9]+\.c|\.h|\.chars\.txt)|ui_font_[a-z][a-z0-9_]*_[0-9]+\.c)|"
    r"data/ui_data_(?:port\.h|bindings\.[ch])|preview/preview_program\.json|"
    r"test_support/(?:ui_mock_data_port\.[ch]|ui_scenario_runner\.[ch]|ui_data_test_vectors\.json|scenario_to_c\.py)|"
    r"board/esp_idf/(?:CMakeLists\.txt|README_ESP_IDF\.md)|board/platformio/README_PLATFORMIO\.md|"
    r"board/stm32cubeide/(?:ui_board_glue\.[ch]|README_STM32CubeIDE\.md)|idf_component\.yml|library\.json|"
    r"ui_(?:i18n|styles)\.[ch]|lv_conf_ui_requirements\.h|ui_(?:common|controls|generated|hooks|lvgl8|motion)\.h|"
    r"ui_(?:manifest|strings|warnings|budget_report|source_map)\.json|CMakeLists\.txt)\Z"
)


def _manifest(baseline: _Baseline) -> tuple[dict, set[str], bool]:
    info = _json(baseline.read(_MANIFEST))
    if not isinstance(info, dict):
        return {}, set(), False
    version = info.get("generator_api_version")
    if (info.get("generator") == "ui_productivity" and version in (None, 1)
            and isinstance(info.get("pages"), list)):
        return info, {_MANIFEST}, True
    if version not in (2, 3, 4) or info.get("framework") != "lvgl" or not isinstance(info.get("generated_files"), list):
        return {}, set(), False
    owned: set[str] = set()
    seen: set[str] = set()
    for entry in info["generated_files"]:
        name = _relative(entry)
        if _reserved(name) or name.casefold() in seen or (not _is_user(name) and not _MODERN_FILE.fullmatch(name)):
            raise PublicationConflict(f"Invalid delivery manifest entry: {name!r}")
        seen.add(name.casefold())
        # Localizers may edit delivered strings before the first tracked export.
        # Their inventory entry is not proof of ownership; use the receipt or
        # compare the pre-export bytes with the freshly generated strings below.
        if not _is_user(name) and name != "ui_strings.json":
            owned.add(name)
    if _MANIFEST not in owned:
        raise PublicationConflict(f"Delivery manifest does not identify itself: {baseline.root / _MANIFEST}")
    return info, owned, False


_FENCE_PAIRS = {
    "GENERATED": (BEGIN, END),
    "USER_SLOTS": ("/* === USER SLOTS BEGIN === */", "/* === USER SLOTS END === */"),
    "LIFECYCLE": ("/* === USER PAGE LIFECYCLE BEGIN === */", "/* === USER PAGE LIFECYCLE END === */"),
    "CUSTOM": ("/* === USER CUSTOM CODE VIA AGENT BEGIN === */", "/* === USER CUSTOM CODE VIA AGENT END === */"),
}
_TOKENS = {token.encode(): (kind, index == 0)
           for kind, tokens in _FENCE_PAIRS.items() for index, token in enumerate(tokens)}
_FENCE = re.compile(rb"(?m)^[ \t]*(" + b"|".join(map(re.escape, _TOKENS)) + rb")[ \t]*(?=\r?$)")
_LEGACY_FILE = re.compile(
    rf"(?:(?:pages/page_{_IDENT}|components/comp_{_IDENT}|router/ui_router)|{_IDENT})\.(?:c|cpp|h)\Z"
)


@dataclass(frozen=True)
class _Block:
    kind: str
    start: int
    end: int
    inside: bool


def _blocks(raw: bytes, name: str) -> list[_Block]:
    stack: list[tuple[str, int]] = []
    blocks: list[_Block] = []
    for marker in _FENCE.finditer(raw):
        kind, opening = _TOKENS[marker[1]]
        if opening and (not stack or (stack[-1][0] == "GENERATED" and kind != "GENERATED")):
            stack.append((kind, marker.end(1)))
        elif not opening and stack and stack[-1][0] == kind:
            _, start = stack.pop()
            blocks.append(_Block(kind, start, marker.start(1), bool(stack)))
        else:
            raise PublicationConflict(f"Ambiguous generated/user fences: {name}")
    if stack or sum(block.kind == "GENERATED" for block in blocks) > 1:
        raise PublicationConflict(f"Ambiguous generated/user fences: {name}")
    return blocks


def _header_proof(raw: bytes, name: str) -> bool:
    stem = Path(name).stem.encode()
    qt_class = b"".join(part.title() for part in stem.split(b"_"))
    qt_component = (b"".join(part.title() for part in stem[5:].split(b"_")) + b"Component"
                    if stem.startswith(b"comp_") else qt_class)
    return b"#pragma once" in raw and (
        b"UI_EXPORT lv_obj_t *" + stem + b"_create(" in raw
        or b"class UI_EXPORT " + qt_class + b" final : public QWidget" in raw
        or b"class UI_EXPORT " + qt_component + b" final : public QWidget" in raw
        or (name == "router/ui_router.h" and (
            b"UI_EXPORT ui_router_t *ui_router_create(lv_obj_t *parent);" in raw
            or b"class UI_EXPORT UiRouter final : public QWidget" in raw))
    )


@dataclass(frozen=True)
class _Legacy:
    raw: bytes
    blocks: list[_Block]


def _legacy(baseline: _Baseline, flat: set[str], v1: bool, previous: dict[str, str]) -> dict[str, _Legacy]:
    legacy: dict[str, _Legacy] = {}
    for matches in baseline.entries.values():
        for name, kind in matches:
            if kind != "file" or not _LEGACY_FILE.fullmatch(name) or name.endswith(".h"):
                continue
            if "/" not in name and Path(name).stem not in flat and name not in previous:
                continue
            raw = baseline.read(name)
            stem = Path(name).stem.encode()
            if raw is None or BEGIN.encode() not in raw or b'#include "' + stem + b'.h"' not in raw:
                if (raw is not None and name in previous and not _MODERN_FILE.fullmatch(name)
                        and previous[name] != _sha(raw)):
                    raise PublicationConflict(f"Previously generated file no longer has ownership proof: {name}")
                continue
            blocks = _blocks(raw, name)
            if not any(block.kind == "GENERATED" for block in blocks):
                continue
            legacy[name] = _Legacy(raw, blocks)
            header = Path(name).with_suffix(".h").as_posix()
            header_raw = baseline.read(header)
            if header_raw is not None and _header_proof(header_raw, header):
                legacy[header] = _Legacy(header_raw, [])
    # A previous flat export can be missing either half of its source/header pair.
    for matches in baseline.entries.values():
        for name, kind in matches:
            if kind != "file" or name in legacy or not name.endswith(".h") or not _LEGACY_FILE.fullmatch(name):
                continue
            if "/" not in name and Path(name).stem not in flat and name not in previous:
                continue
            if name == "router/ui_router.h" and not v1 and not ("router/ui_router.c" in legacy or "router/ui_router.cpp" in legacy):
                continue
            raw = baseline.read(name)
            if raw is not None and _header_proof(raw, name):
                legacy[name] = _Legacy(raw, [])
    return legacy


def _old_sidecars(baseline: _Baseline, info: dict, legacy_v1: bool) -> set[str]:
    owned: set[str] = set()
    if not legacy_v1:
        return owned
    cmake = baseline.read("CMakeLists.txt")
    if cmake is not None and b"# This package deliberately has no display, input or board dependency." in cmake:
        owned.add("CMakeLists.txt")
    assets = info.get("assets", [])
    if not isinstance(assets, list):
        raise PublicationConflict("Invalid legacy assets list")
    for asset in assets:
        if not isinstance(asset, str) or not asset:
            raise PublicationConflict(f"Invalid legacy asset: {asset!r}")
        asset = _relative(asset.replace("\\", "/"))
        basename = asset.rsplit("/", 1)[-1]
        symbol = image_symbol(asset)
        source = f"dependencies/lvgl_assets/{symbol}.c"
        raw = baseline.read(source)
        if raw is not None and raw.startswith((f"/* Generated from {basename};".encode(),
                                                f"/* Generated from animated {basename};".encode())):
            owned.add(source)
            metadata_name = f"dependencies/lvgl_assets/{symbol}.meta.json"
            metadata = _json(baseline.read(metadata_name))
            if isinstance(metadata, dict) and isinstance(metadata.get("source_hash"), str):
                owned.add(metadata_name)
                image = f"dependencies/images/{asset}"
                baseline.scan(image.rpartition("/")[0])
                if baseline.digest(image) == metadata["source_hash"]:
                    owned.add(image)
    return owned


_LV_CREATE = re.compile(
    rb"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*) = (lv_\w+_create|comp_\w+_create(?:_with_props)?)"
    rb"\(([A-Za-z_][A-Za-z0-9_]*)(?=[,)])"
)
_QT_CREATE = re.compile(rb"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)_ = new QWidget\(")
_ASSET_PREAMBLE = re.compile(
    rb"(?m)^[ \t]*(#define UI_ASSET_[^\r\n]+|LV_(?:IMG|IMAGE)_DECLARE\([^\r\n]+\);|"
    rb"#include <(?:QLabel|QPushButton|QSlider|QPixmap|QMovie)>)[ \t\r]*$"
)


def _custom_ids(raw: bytes, generated: _Block, slots: list[_Block], name: str) -> list[tuple[str, bytes] | None]:
    creates = _QT_CREATE if name.endswith(".cpp") else _LV_CREATE
    start = generated.start
    ids: list[tuple[str, bytes] | None] = []
    for slot in slots:
        if slot.kind != "CUSTOM":
            ids.append(None)
        elif Path(name).stem.startswith("comp_") and slots[-1] == slot:
            # Component generators always emit a final, component-level custom slot.
            ids.append(("component", b""))
        else:
            widget = None
            for match in creates.finditer(raw, start, slot.start):
                widget = match[1]
            ids.append(("widget", widget) if widget else None)
        start = slot.end
    return ids


def _without_slots(raw: bytes, start: int, end: int, slots: list[_Block]) -> bytes:
    chunks = []
    for slot in slots:
        if slot.kind != "GENERATED" and start <= slot.start <= slot.end <= end:
            chunks.append(raw[start:slot.start])
            start = slot.end
    chunks.append(raw[start:end])
    return b"".join(chunks).replace(b"\r\n", b"\n")


def _same_lvgl_scope(old: _Legacy, before: _Block, fresh: bytes, new: list[_Block], after: _Block) -> bool:
    # LVGL v1 emits static widget/style declarations, callbacks and includes
    # before GENERATED, and view assignments, bindings and focus code after it.
    # Keep the old bytes only if that generated scaffold is still present at
    # the fence boundaries, ignoring protected bodies and line endings. User
    # code prepended/appended to the file is not part of the comparison.
    prefix = _without_slots(old.raw, 0, before.start, old.blocks)
    fresh_prefix = _without_slots(fresh, 0, after.start, new)
    if not prefix.endswith(fresh_prefix):
        return False
    offset = len(prefix) - len(fresh_prefix)
    if offset and prefix[offset - 1:offset] != b"\n":
        return False
    if not _without_slots(old.raw, before.end, len(old.raw), old.blocks).startswith(
        _without_slots(fresh, after.end, len(fresh), new)
    ):
        return False
    # Components declare their widgets *inside* the generated region, so the
    # scaffold alone cannot prove widget identity, type and parentage.
    return (
        [slot.kind for slot in old.blocks if slot.inside] == [slot.kind for slot in new if slot.inside]
        and _LV_CREATE.findall(_without_slots(old.raw, before.start, before.end, old.blocks))
        == _LV_CREATE.findall(_without_slots(fresh, after.start, after.end, new))
    )


def _legacy_merge(old: _Legacy, fresh: bytes, new: list[_Block], name: str) -> bytes:
    before = next(block for block in old.blocks if block.kind == "GENERATED")
    after = next(block for block in new if block.kind == "GENERATED")
    old_assets = set(_ASSET_PREAMBLE.findall(old.raw[:before.start]))
    new_assets = set(_ASSET_PREAMBLE.findall(fresh[:after.start]))
    if new_assets - old_assets:
        raise PublicationConflict(f"Cannot add generated image declarations outside the protected region: {name}")
    old_slots = [block for block in old.blocks if block.inside]
    new_slots = [block for block in new if block.inside]
    keep = [(i, old.raw[block.start:block.end]) for i, block in enumerate(old_slots)]
    # A custom region has no ID in its fence. Require the generated widget anchors
    # to agree in order; matching repeated marker kinds by position alone is unsafe.
    if any(raw.strip() for _, raw in keep):
        old_ids = _custom_ids(old.raw, before, old_slots, name)
        new_ids = _custom_ids(fresh, after, new_slots, name)
        if (old_ids != new_ids or [block.kind for block in old_slots] != [block.kind for block in new_slots]
                or any(old_ids[i] is None or old_ids.count(old_ids[i]) != 1 for i, _ in keep)):
            raise PublicationConflict(f"Protected blocks were removed, reordered, or cannot be identified: {name}")
    elif len(old_slots) != len(new_slots) or [block.kind for block in old_slots] != [block.kind for block in new_slots]:
        keep = []
    if name.endswith(".c") and not _same_lvgl_scope(old, before, fresh, new, after):
        raise PublicationConflict(f"Cannot prove matching legacy generated scope: {name}")
    body = []
    cursor = after.start
    crlf = old.raw[before.start:before.start + 2] == b"\r\n"

    def fresh_part(start: int, end: int) -> bytes:
        text = fresh[start:end]
        return text.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if crlf else text

    for i, raw in keep:
        block = new_slots[i]
        body.extend((fresh_part(cursor, block.start), raw))
        cursor = block.end
    body.append(fresh_part(cursor, after.end))
    return b"".join((old.raw[:before.start], *body, old.raw[before.end:]))


def _archive_legacy(name: str, source: _Legacy, pristine: str | None,
                    archives: dict[str, bytes], report: list[dict]) -> None:
    base = f"user/legacy_slots/{Path(name).name}"
    chunks = []
    for block in source.blocks:
        if block.kind == "GENERATED":
            continue
        body = source.raw[block.start:block.end]
        if not body.strip():
            continue
        chunks.append(f"/* exported {block.kind} from {Path(name).name} */".encode() + body + b"\n")
        report.append({"source": name, "type": block.kind, "export": base + ".txt",
                       "lines": len(body.strip(b"\r\n").splitlines()), "needs_manual_migration": True,
                       "suggested_hook": "ui_user_hooks_configure / page hooks"})
    if chunks:
        if base + ".txt" in archives:
            raise PublicationConflict(f"Colliding legacy migration export: {name}")
        archives[base + ".txt"] = b"\n".join(chunks)
    # Older files can also contain edits outside USER blocks. Save the original
    # when no previous receipt proves that the entire file is generator output.
    if pristine != _sha(source.raw):
        if base + ".original" in archives:
            raise PublicationConflict(f"Colliding legacy migration archive: {name}")
        archives[base + ".original"] = source.raw


def _stage_files(stage: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    seen: set[str] = set()

    def visit(folder: Path) -> None:
        for path in sorted(folder.iterdir()):
            name = _relative(path.relative_to(stage).as_posix())
            if _reserved(name) or name.casefold() in seen:
                raise PublicationConflict(f"Reserved or colliding staged export path: {name}")
            seen.add(name.casefold())
            kind = _mode(path.lstat())
            if kind == "dir":
                visit(path)
            elif kind == "file":
                files[name] = path
            else:
                raise PublicationConflict(f"Unsafe staged export path: {name}")

    if not _directory(stage):
        raise PublicationConflict(f"Missing export stage: {stage}")
    visit(stage)
    return files


@contextmanager
def prepare_export(output: Path, spec: dict, *, emit: Callable[[Path], list[Path]],
                   verify: Callable[[Path], int] | None = None,
                   compile_check: Callable[[Path], dict | None] | None = None,
                   allow_takeover: bool = False) -> Iterator[PreparedExport]:
    """Yield byte-CAS intents and final paths; staged files live until context exit."""
    output = Path(os.path.abspath(output))
    recover_publication(output=output)
    baseline = _Baseline(output)
    if baseline.locate(_DELIVERY_RECEIPT) is not None:
        raise PublicationConflict("此目录是固件复制包，请另选完整导出目录")
    previous, owner_project, owner_id = _receipt_metadata(baseline)
    current_project = str(spec.get("project") or "").strip()
    current_id = str(spec.get("project_id") or "").strip()
    _check_project_ownership(
        owner_project,
        owner_id,
        current_project=current_project,
        current_id=current_id,
        allow_takeover=allow_takeover,
    )
    manifest, owned, legacy_v1 = _manifest(baseline)
    owned.update(_old_sidecars(baseline, manifest, legacy_v1))
    project = normalize_project(spec, copy_data=False)
    legacy_strings = (
        baseline.digest("ui_strings.json")
        if project.get("translations") and baseline.digests[_RECEIPT] is None
        and baseline.entries.get("ui_strings.json") == [("ui_strings.json", "file")]
        else None
    )
    for _, _, name in iter_asset_refs(project):
        image = f"dependencies/images/{normalize_asset_name(name)}"
        baseline.scan(image.rpartition("/")[0])
    # Legacy flat emission does not separately validate its input. None of
    # these identifiers are allowed to turn into path components or aliases.
    for scope in (*project["pages"], *(project.get("components") or ())):
        name = scope.get("name")
        if not isinstance(name, str) or not re.fullmatch(_IDENT, name):
            raise PublicationConflict(f"Unsafe generated name: {name!r}")
    api = resolve_generation_target(project)
    # Only claim unlisted root code for the project being exported. Other root
    # exports may belong to a different project that shares the firmware tree.
    flat = {page["name"] for page in project["pages"]}
    flat.update(f"comp_{component['name']}" for component in project.get("components") or ())
    legacy = _legacy(baseline, flat, legacy_v1, previous)
    owned.update(legacy)
    for name, expected in previous.items():
        actual = baseline.digest(name)
        if actual is not None and actual != expected and name not in legacy:
            raise PublicationConflict(f"Previously generated file changed outside its ownership proof: {output / name}")
        if name in legacy or _MODERN_FILE.fullmatch(name):
            owned.add(name)
    for name in owned:
        baseline.scan(name.rpartition("/")[0])
        baseline.digest(name)

    prior_archives = {name: baseline.read(name) for matches in baseline.entries.values() for name, kind in matches
                      if kind == "file" and name.startswith("user/legacy_slots/") and name.endswith((".txt", ".original", "/migration_report.json"))}
    user_names = _USER[:2] if api == 2 else _USER if api >= 3 else ()
    users = {name: raw for name in user_names if (raw := baseline.read(name)) is not None}
    with TemporaryDirectory(prefix="agent-gui-export-") as temporary:
        stage = Path(temporary) / "package"
        stage.mkdir()
        for name, raw in users.items():
            path = stage / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
        returned = emit(stage)
        staged = _stage_files(stage)
        relative_paths = []
        listed: set[str] = set()
        for path in returned:
            try:
                name = _relative(Path(path).relative_to(stage).as_posix())
            except ValueError as exc:
                raise PublicationConflict(f"Generator returned a path outside its stage: {path}") from exc
            if name not in staged or name in listed:
                raise PublicationConflict(f"Missing or duplicate generated file: {name}")
            listed.add(name)
            relative_paths.append(name)

        files: dict[Path, tuple[str | None, Path | bytes | None]] = {}
        managed: dict[str, str] = {}
        archives: dict[str, bytes] = {}
        report: list[dict] = []
        for name, path in staged.items():
            old_path = baseline.locate(name)
            if old_path is not None and _is_user(name):
                if name not in users:
                    raise PublicationConflict(f"Generated file would overwrite user content: {old_path}")
                raw = users[name]
                if file_digest(path) != baseline.digest(name):
                    path.write_bytes(raw)
                files[old_path] = (baseline.digest(name), raw)
                continue
            if not _is_user(name) and not (_MODERN_FILE.fullmatch(name) or _LEGACY_FILE.fullmatch(name)):
                raise PublicationConflict(f"Unrecognized generator output: {name}")
            if not _is_user(name):
                digest = file_digest(path)
                assert digest is not None
                managed[name] = digest
            if old_path is not None and name not in owned:
                # Adopt pre-receipt translations only on exact byte proof.
                if name != "ui_strings.json" or legacy_strings != managed[name]:
                    raise PublicationConflict(f"Generated file would overwrite an unowned file: {old_path}")
            managed_old = legacy.get(name)
            if managed_old is not None and previous.get(name) != baseline.digests[name]:
                fresh = path.read_bytes()
                blocks = _blocks(fresh, name)
                if managed_old.blocks and any(block.kind == "GENERATED" for block in blocks):
                    merged = _legacy_merge(managed_old, fresh, blocks, name)
                    if merged != fresh:
                        path.write_bytes(merged)
                elif managed_old.blocks and api == 1:
                    raise PublicationConflict(f"Cannot replace fenced legacy source with an unfenced file: {name}")
                elif api > 1 or (name.endswith(".h") and managed[name] != baseline.digests[name]):
                    _archive_legacy(name, managed_old, previous.get(name), archives, report)
            files[output / name] = (baseline.digests.get(name), path)

        for name in sorted(owned - staged.keys()):
            if baseline.digests[name] is None:
                continue
            if name in legacy:
                _archive_legacy(name, legacy[name], previous.get(name), archives, report)
            files[output / name] = (baseline.digests[name], None)
        if report:
            archives["user/legacy_slots/migration_report.json"] = _json_bytes(report)
        staged_keys = {name.casefold() for name in staged}
        for name, raw in archives.items():
            if name.casefold() in staged_keys:
                raise PublicationConflict(f"Colliding legacy migration export: {name}")
            staged_keys.add(name.casefold())
            old_path = baseline.locate(name)
            if old_path is not None:
                if prior_archives.get(name) != raw:
                    raise PublicationConflict(f"Legacy migration would overwrite user content: {old_path}")
                files[old_path] = (baseline.digest(name), raw)
                continue
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            files[output / name] = (None, path)

        if verify is not None:
            failed = [name for name in relative_paths if name not in users and staged[name].suffix in _CODE
                      and verify(staged[name]) != 0]
            if failed:
                raise ExportVerificationError(failed)
        if compile_check:
            scope = compile_check(stage)
            manifest_path = staged[_MANIFEST]
            checked = json.loads(manifest_path.read_bytes())
            checked["compile_check"] = "passed"
            if scope:
                checked["compile_scope"] = scope
            raw = _json_bytes(checked)
            manifest_path.write_bytes(raw)
            managed[_MANIFEST] = _sha(raw)
        receipt_payload: dict[str, Any] = {
            "schema": _RECEIPT_SCHEMA,
            "project": current_project,
            "files": dict(sorted(managed.items())),
        }
        if current_id:
            receipt_payload["project_id"] = current_id
        receipt = _json_bytes(receipt_payload)
        files[output / _RECEIPT] = (baseline.digests[_RECEIPT], receipt)
        yield PreparedExport(files, [output / name for name in relative_paths])
