"""Confirmed synchronization of LVGL delivery inputs into an independent UI root.

The caller holds the editor revision and keeps the plan private. Only the plan's
summary crosses the UI boundary. A private, per-target archive doubles as the
last successful receipt and one-step undo. Publication stages this archive away
from the firmware, then replaces it last, in the same journal as the C files.
"""
from __future__ import annotations

import io
import json
import os
import zipfile
import zlib
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from application import firmware_delivery as delivery
from application.project_export import (
    _Baseline, _DELIVERY_RECEIPT, _MANIFEST, _RECEIPT, _SHA256, _directory, _json_bytes,
    _manifest, _mode, _parents, _receipt_metadata, _sha,
)
from infrastructure import publication
from infrastructure.publication import PublicationConflict, file_digest, publish_files, recover_publication

_SCHEMA = "agent-gui.firmware-sync.v1"


def _storage() -> Path:
    return publication._registry_path().parent / "firmware-sync"


def _canonical(path: Path, *, exists: bool = False) -> Path:
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or path == path.parent:
        raise PublicationConflict(f"请选择独立目录的完整路径：{path}")
    path = publication._absolute(path)
    present = _parents(path) and _directory(path)
    if exists and not present:
        raise PublicationConflict(f"目录不存在：{path}")
    return path.resolve(strict=False)


def _separate(root: Path, *others: Path) -> None:
    for other in others:
        if root.is_relative_to(other) or other.is_relative_to(root):
            raise PublicationConflict(f"固件 UI、导出与本地备份目录不能重叠：{root} / {other}")


def validate_sync_target(target: Path, *, require_target: bool = True) -> Path:
    """Validate a desktop picker result even before the first full export."""
    target = _canonical(target, exists=require_target)
    if target.name.casefold() in {"user", "user_template", "board", ".agent-gui", ".git"}:
        raise PublicationConflict("请选择独立的固件 UI 根目录，不能使用业务、板级或内部目录")
    _separate(target, _canonical(_storage()), _canonical(publication._registry_path()))
    if (_regular(target / _RECEIPT) or _regular(target / _DELIVERY_RECEIPT)
            or (target.name.casefold() == "firmware" and _regular(target.parent / _DELIVERY_RECEIPT))):
        raise PublicationConflict("固件 UI 目录不能是生成目录或复制包")
    return target


def validate_sync_paths(output: Path, target: Path, *, require_target: bool = True) -> None:
    """Check before generation, even if the remembered firmware drive is offline."""
    output = _canonical(output)
    package = _canonical(output.with_name(output.name + "-delivery"))
    try:
        target = validate_sync_target(target, require_target=require_target)
    except OSError:
        if require_target:
            raise
        target = publication._absolute(target)
    _separate(target, output, package)
    _separate(_canonical(_storage()), output, package)


def _regular(path: Path) -> bool:
    if not _parents(path):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if _mode(info) != "file" or info.st_nlink != 1:
        raise PublicationConflict(f"文件不是独立的普通文件：{path}")
    return True


def _inventory(files: dict, *, missing: bool = False) -> None:
    if not isinstance(files, dict) or "ui_generated.h" not in files:
        raise PublicationConflict("同步清单缺少 LVGL 入口文件")
    seen = set()
    for name, digest in files.items():
        if (not delivery._allowed("firmware/" + name) or name.casefold() in seen
                or not ((missing and digest is None) or isinstance(digest, str) and _SHA256.fullmatch(digest))):
            raise PublicationConflict(f"同步清单含无效文件：{name}")
        seen.add(name.casefold())


def _read_receipt(path: Path, owner: dict, pins: dict) -> dict:
    if not _regular(path):
        raise PublicationConflict(f"未找到复制包归属记录：{path}")
    raw = path.read_bytes()
    record = json.loads(raw)
    files = delivery._validated_record(record, owner)
    if record.get("project_id") != owner["project_id"]:
        raise PublicationConflict("复制包与当前工程标识不匹配")
    pins[path] = _sha(raw)
    inputs = {name.removeprefix("firmware/"): value for name, value in files.items()
              if name.startswith("firmware/")}
    _inventory(inputs)
    return inputs


def _delivery(output: Path, project_id: str, expected: str | None, pins: dict) -> tuple[dict, dict]:
    package = output.with_name(output.name + "-delivery")
    recover_publication(output=output)
    recover_publication(output=package)
    source = _Baseline(output)
    files, project, owner_id = _receipt_metadata(source)
    if owner_id != project_id:
        raise PublicationConflict("完整导出与当前工程标识不匹配，请重新生成")
    receipt_hash = source.digests[_RECEIPT]
    if expected is not None and expected != receipt_hash:
        raise PublicationConflict("生成目录已经变化，请重新生成并核对")
    manifest, _, _ = _manifest(source)
    if not manifest.get("build") or source.digests[_MANIFEST] != files.get(_MANIFEST):
        raise PublicationConflict("缺少有效的 LVGL 生成清单，请重新生成")
    owner = {"project": project or manifest["project"], "project_id": project_id, "files": files}
    try:
        payload = delivery._payload(manifest, output, owner)
    except (TypeError, KeyError, AttributeError) as exc:
        raise PublicationConflict("LVGL 生成清单格式无效") from exc
    inputs = _read_receipt(package / _DELIVERY_RECEIPT, owner, pins)
    wanted = {name.removeprefix("firmware/"): files[path.relative_to(output).as_posix()]
              for name, path in payload.items() if name.startswith("firmware/")}
    if inputs != wanted:
        raise PublicationConflict("LVGL 复制包与本次生成不一致，请重新生成")
    pins[output / _RECEIPT] = receipt_hash
    pins[output / _MANIFEST] = files[_MANIFEST]
    staged = _Baseline(package, folders=delivery._FOLDERS)
    for name, digest in inputs.items():
        if (source.digest(name) != digest or staged.digest("firmware/" + name) != digest
                or not _regular(output / name) or not _regular(package / "firmware" / name)):
            raise PublicationConflict(f"生成文件或复制包不完整，请重新生成：{name}")
        pins[output / name] = digest
    return inputs, owner


def _sources(files: dict) -> list[str]:
    return sorted(name for name, digest in files.items() if digest and name.endswith(".c"))


def _decode(source: io.BytesIO | Path, project_id: str, target: Path) -> dict:
    try:
        with zipfile.ZipFile(source) as archive:
            record = json.loads(archive.read("state.json"))
        if record["schema"] != _SCHEMA or Path(record["target"]) != target:
            raise PublicationConflict("本地同步记录与目标不符")
        if record["project_id"] != project_id:
            raise PublicationConflict("此固件 UI 目录已经绑定其他工程")
        if not isinstance(record["current"]["resources"], dict):
            raise PublicationConflict("本地资源记录不完整")
        _inventory(record["current"]["files"])
        undo = record["rollback"]
        if undo is not None:
            _inventory(undo["before"], missing=True)
            if not record["current"]["files"].keys() <= undo["before"].keys():
                raise PublicationConflict("本地回滚记录不完整")
            if undo["previous"] is not None:
                _inventory(undo["previous"]["files"])
                if not isinstance(undo["previous"]["resources"], dict):
                    raise PublicationConflict("本地资源回滚记录不完整")
            if not set(undo["sources"]) <= {n for n in undo["before"] if n.endswith(".c")}:
                raise PublicationConflict("回滚源码清单不完整")
        return record
    except (zipfile.BadZipFile, zlib.error, KeyError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise PublicationConflict("本地同步记录已损坏，未改动固件") from exc


@dataclass(frozen=True)
class _Binding:
    target: Path
    identity: tuple[int, int]
    path: Path
    raw: bytes | None
    record: dict | None

    def status(self) -> dict:
        return {"target": str(self.target), "can_rollback": bool(self.record and self.record["rollback"]),
                "baseline": self.record["current"]["resources"] if self.record else None}


def _binding(target: Path, project_id: str, *, metadata_only: bool = False) -> _Binding:
    if not project_id.strip():
        raise PublicationConflict("请先保存具有独立标识的工程")
    target = validate_sync_target(target)
    # A target has one owner. Different roots have independent histories even
    # when the document and generator release are the same.
    key = _sha(os.fsencode(os.path.normcase(target)))
    path = _storage() / (key + ".zip")
    recover_publication(document=path, output=target)
    info = target.stat()
    raw = record = None
    if _regular(path):
        if metadata_only:
            # Reading the resource baseline should not load large asset backups.
            record = _decode(path, project_id, target)
        else:
            raw = path.read_bytes()
            record = _decode(io.BytesIO(raw), project_id, target)
    return _Binding(target, (info.st_dev, info.st_ino), path, raw, record)


def sync_status(target: Path, project_id: str) -> dict:
    return _binding(target, project_id, metadata_only=True).status()


def _observe(target: Path, names: set[str]) -> dict:
    view = _Baseline(target, folders=())
    result = {}
    for name in sorted(names):
        view.scan(name.rpartition("/")[0])
        if view.locate(name) is not None:
            _regular(target / name)
        result[name] = view.digest(name)
    _inventory(result, missing=True)
    return result


def _change(name: str, actual: str | None, desired: str | None,
            known: str | None, rollback: bool) -> dict:
    if rollback and actual != known:
        kind, why = "conflict", "同步后文件被修改、增加或删除，已保留"
    elif actual == desired:
        kind, why = "same", "内容一致" if desired else "文件已不存在"
    elif actual is None:
        kind, why = ("repair", "补齐已在清单中的文件") if known else ("add", "从备份恢复" if rollback else "新文件")
    elif actual != known:
        kind, why = "conflict", "已手动修改，保留原文件" if known else "同名文件归属不明，保留原文件"
    elif desired is None:
        kind, why = "remove", "移出上次新增文件" if rollback else "旧生成文件未被修改，备份后移出"
    else:
        kind, why = "update", "恢复同步前版本" if rollback else "备份并更新生成文件"
    return {"path": name, "kind": kind, "reason": why}


@dataclass(frozen=True)
class SyncPlan:
    binding: _Binding
    before: dict
    desired: dict
    changes: list[dict]
    sources_before: list[str]
    sources_after: list[str]
    next_record: dict | None
    firmware: Path | None
    pins: dict

    def summary(self) -> dict:
        old, new = set(self.sources_before), set(self.sources_after)
        return deepcopy({
            **self.binding.status(), "mode": "sync" if self.firmware else "rollback",
            "initial": self.binding.record is None, "changes": self.changes,
            "can_apply": not any(change["kind"] == "conflict" for change in self.changes),
            "add_sources": sorted(new - old), "remove_sources": sorted(old - new),
            "sources": self.sources_after,
            "resources": self.next_record["current"]["resources"] if self.next_record else None,
        })


def preview_sync(output: Path, target: Path, project_id: str, resources: dict, *,
                 prior_receipt: Path | None = None, export_receipt_sha256: str | None = None) -> SyncPlan:
    """Compare a completed export against actual files and last *synchronized* hashes."""
    if not isinstance(resources, dict):
        raise ValueError("请先生成资源分析记录")
    validate_sync_paths(output, target)
    output = _canonical(output, exists=True)
    binding = _binding(target, project_id)
    pins = {}
    desired, owner = _delivery(output, project_id, export_receipt_sha256, pins)
    current = binding.record["current"] if binding.record else None
    known = current["files"] if current else {}
    if prior_receipt is not None:
        if current:
            raise PublicationConflict("只有首次绑定可以核对历史复制包")
        if not Path(prior_receipt).is_absolute() or ".." in Path(prior_receipt).parts:
            raise PublicationConflict("请选择历史复制包的完整路径")
        path = publication._absolute(Path(prior_receipt))
        if path.is_dir():
            path = _canonical(path, exists=True) / _DELIVERY_RECEIPT
        _separate(binding.target, path)
        known = _read_receipt(path, owner, pins)
    actual = _observe(binding.target, desired.keys() | known.keys())
    changes = [_change(n, value, desired.get(n), known.get(n), False) for n, value in actual.items()]
    sources_before = _sources(known or actual)
    snapshot = {"files": desired, "resources": json.loads(json.dumps(resources, allow_nan=False))}
    if current == snapshot and all(c["kind"] == "same" for c in changes):
        # Reconfirming an unchanged delivery must not discard the last useful undo.
        record = binding.record
    else:
        record = {"schema": _SCHEMA, "project_id": project_id, "target": str(binding.target),
                  "current": snapshot, "rollback": {"previous": current, "before": actual,
                                                    "sources": sources_before}}
    return SyncPlan(binding, actual, desired, changes, sources_before, _sources(desired), record,
                    output.with_name(output.name + "-delivery") / "firmware", pins)


def preview_rollback(target: Path, project_id: str) -> SyncPlan:
    binding = _binding(target, project_id)
    if not binding.record or not binding.record["rollback"]:
        raise PublicationConflict("没有可回滚的同步记录")
    undo = binding.record["rollback"]
    known = binding.record["current"]["files"]
    actual = _observe(binding.target, set(undo["before"]))
    desired = undo["before"]
    changes = [_change(n, value, desired[n], known.get(n), True) for n, value in actual.items()]
    previous = undo["previous"]
    record = {**binding.record, "current": previous, "rollback": None} if previous else None
    return SyncPlan(binding, actual, desired, changes, _sources(known), undo["sources"], record, None, {})


def _archive(plan: SyncPlan) -> bytes | None:
    if plan.next_record is None:
        return None
    if plan.next_record is plan.binding.record:
        return plan.binding.raw
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("state.json", _json_bytes(plan.next_record))
        if plan.firmware:
            for name, digest in plan.before.items():
                if digest is None or plan.desired.get(name) == digest:
                    continue
                path = plan.binding.target / name
                raw = path.read_bytes() if _regular(path) else None
                if raw is None or _sha(raw) != digest:
                    raise PublicationConflict(f"预览后文件已经变化，请重新核对：{name}")
                archive.writestr("backup/" + name, raw)
    return data.getvalue()


def _restore(plan: SyncPlan) -> dict:
    restored = {}
    try:
        with zipfile.ZipFile(io.BytesIO(plan.binding.raw)) as archive:
            for name, digest in plan.desired.items():
                if digest is None or digest == plan.before[name]:
                    continue
                raw = archive.read("backup/" + name)
                if _sha(raw) != digest:
                    raise PublicationConflict(f"备份与同步记录不一致：{name}")
                restored[name] = raw
    except (zipfile.BadZipFile, zlib.error, KeyError) as exc:
        raise PublicationConflict("备份不完整，未改动固件") from exc
    return restored


def apply_sync(plan: SyncPlan, *, guard: Callable[[], None] | None = None) -> dict:
    """Publish an approved preview, including its receipt, or restore the prior set."""
    summary = plan.summary()
    if not summary["can_apply"]:
        raise PublicationConflict("存在冲突，本次操作已暂停")
    binding = plan.binding

    def check() -> None:
        if guard:
            guard()
        info = validate_sync_target(binding.target).stat()
        if (info.st_dev, info.st_ino) != binding.identity:
            raise PublicationConflict("预览后固件 UI 目录已被替换")
        if _observe(binding.target, set(plan.before)) != plan.before:
            raise PublicationConflict("预览后固件文件已经变化，请重新核对")
        for path, digest in plan.pins.items():
            if not _regular(path) or file_digest(path) != digest:
                raise PublicationConflict(f"生成文件或归属记录已变化，请重新核对：{path.name}")

    check()
    restored = {} if plan.firmware else _restore(plan)
    files = {binding.path: (_sha(binding.raw) if binding.raw is not None else None, _archive(plan))}
    pins = {}
    for name, old in plan.before.items():
        path = binding.target / name
        new = plan.desired.get(name)
        source = None
        if new is not None:
            if plan.firmware:
                source = plan.firmware / name
                pins[path] = new
            elif new == old:
                source = path
                pins[path] = new
            else:
                source = restored[name]
        files[path] = (old, source)
    publish_files(files, output=binding.target, document=binding.path,
                  source_digests=pins, guard=check, verify_written=True)
    return {**summary, "can_apply": False, "can_rollback": bool(plan.next_record and plan.next_record["rollback"]),
            "baseline": summary["resources"]}
