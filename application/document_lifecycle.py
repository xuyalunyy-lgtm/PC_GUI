#!/usr/bin/env python3
"""正式文件写盘、指纹与崩溃恢复草稿。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl


RECOVERY_FORMAT_VERSION = 1
RECOVERY_IDLE_SEC = 2.0
RECOVERY_MAX_INTERVAL_SEC = 10.0
# A session that closed normally is never offered again; keep it a day (for
# diagnosis) and then delete it, so the folder does not grow without bound.
FINISHED_SESSION_RETENTION_SEC = 24 * 3600.0


def content_fingerprint(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical_dsl_text(spec: dict[str, Any]) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2) + "\n"


def spec_fingerprint(spec: dict[str, Any]) -> str:
    return content_fingerprint(canonical_dsl_text(spec))


class DeferredSpecFingerprint:
    """Share one saved revision's canonical digest with its recovery writer."""

    def __init__(self, spec: dict[str, Any]) -> None:
        # Keep top-level fields independent of the editor. All nested branches
        # are immutable after publication, as in the undo history.
        self.spec = spec.copy()
        self._digest: str | None = None
        self._lock = threading.Lock()

    def shares_fields(self, document: dict[str, Any]) -> bool:
        # Identity also distinguishes equal JSON values such as 1 and 1.0.
        return len(self.spec) == len(document) and all(
            key == other_key and value is other_value
            for (key, value), (other_key, other_value) in zip(self.spec.items(), document.items())
        )

    def resolve(self, known_digest: str | None = None) -> str:
        with self._lock:
            if self._digest is None:
                self._digest = known_digest or spec_fingerprint(self.spec)
            return self._digest


def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> None:
    """先写临时文件再 replace，失败时保留原文件。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.is_file():
                tmp.unlink()
        except OSError:
            pass
        raise


def default_recovery_root() -> Path:
    from infrastructure.paths import RECOVERY_ROOT

    return RECOVERY_ROOT


@dataclass
class RecoveryDraft:
    format_version: int
    session_id: str
    document_path: str | None
    content_fingerprint: str
    document: dict[str, Any]
    dsl_draft: str | None
    current_page: str | None
    timestamp: float
    dirty: bool
    saved_fingerprint: str | None = None
    disk_fingerprint: str | None = None
    asset_workspace: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_version": self.format_version,
            "session_id": self.session_id,
            "document_path": self.document_path,
            "content_fingerprint": self.content_fingerprint,
            "document": self.document,
            "dsl_draft": self.dsl_draft,
            "current_page": self.current_page,
            "timestamp": self.timestamp,
            "dirty": self.dirty,
            "saved_fingerprint": self.saved_fingerprint,
            "disk_fingerprint": self.disk_fingerprint,
            "asset_workspace": self.asset_workspace,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecoveryDraft":
        return cls(
            format_version=int(data.get("format_version") or RECOVERY_FORMAT_VERSION),
            session_id=str(data.get("session_id") or ""),
            document_path=data.get("document_path"),
            content_fingerprint=str(data.get("content_fingerprint") or ""),
            document=dict(data.get("document") or {}),
            dsl_draft=data.get("dsl_draft"),
            current_page=data.get("current_page"),
            timestamp=float(data.get("timestamp") or 0.0),
            dirty=bool(data.get("dirty")),
            saved_fingerprint=data.get("saved_fingerprint"),
            disk_fingerprint=data.get("disk_fingerprint"),
            asset_workspace=data.get("asset_workspace"),
        )


@dataclass
class RecoveryStore:
    """每个会话独立目录；串行写入并按版本号丢弃过期任务。"""

    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    root: Path = field(default_factory=default_recovery_root)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _write_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _version: int = 0
    _idle_timer: threading.Timer | None = field(default=None, repr=False)
    _deadline_timer: threading.Timer | None = field(default=None, repr=False)
    _retry_sec: float = field(default=RECOVERY_MAX_INTERVAL_SEC, init=False, repr=False)
    _pending: dict[str, Any] | None = field(default=None, repr=False)
    _lease: int | None = field(default=None, init=False, repr=False)

    @property
    def session_dir(self) -> Path:
        return self.root / self.session_id

    def _session_folder(self, session_id: str) -> Path:
        """Recovery operations accept one real session directory, never a subpath."""
        if (not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", session_id)
                or Path(session_id).is_reserved()):
            raise ValueError("非法恢复会话 ID")
        folder = self.root.resolve() / session_id
        if folder.resolve() != folder:
            raise ValueError("恢复会话目录不可为链接")
        return folder

    @staticmethod
    def _lock_session(fd: int) -> None:
        if os.name == "nt":
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def start_session(self) -> None:
        """Hold the OS lease for the actual window lifetime, including abnormal exit."""
        if self._lease is not None:
            return
        folder = self._session_folder(self.session_id)
        folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(folder / "owner.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            self._lock_session(fd)
        except BaseException:
            os.close(fd)
            raise
        self._lease = fd

    def end_session(self) -> None:
        # The final flush is owned by shutdown_lifecycle. Do not let a failed
        # write retry after another editor has acquired the recovery folder.
        with self._lock:
            self._cancel_idle_timer_locked()
            self._cancel_deadline_timer_locked()
            self._pending = None
        if self._lease is not None:
            os.close(self._lease)
            self._lease = None

    @classmethod
    def _in_use(cls, folder: Path) -> bool:
        try:
            fd = os.open(folder / "owner.lock", os.O_RDWR)
        except FileNotFoundError:
            return False  # Older recovery drafts have no lease file.
        except OSError:
            return True
        try:
            cls._lock_session(fd)
            return False
        except OSError:
            return True  # Fail closed for a live owner or inaccessible filesystem.
        finally:
            os.close(fd)

    def _inactive_folder(self, session_id: str) -> Path:
        folder = self._session_folder(session_id)
        if folder == self.session_dir.resolve() or self._in_use(folder):
            raise ValueError("恢复会话仍在使用中")
        return folder

    def asset_workspace(self, workspace: str, *, session_id: str | None = None) -> Path:
        if not isinstance(workspace, str) or not re.fullmatch(r"[0-9a-f]{32}", workspace):
            raise ValueError("非法恢复资源标识")
        return self._session_folder(session_id or self.session_id) / "assets" / workspace / "images"

    def restore_asset_workspace(self, session_id: str, workspace: str, destination: Path) -> None:
        from infrastructure.project_assets import ProjectAssets
        from infrastructure.publication import file_digest, publish_files, recover_publication

        # An unsaved project may have both images/ and videos/ under its own workspace.
        source = ProjectAssets(self.asset_workspace(workspace, session_id=session_id).parent)
        target = ProjectAssets(destination.parent)
        recover_publication(output=source.image_dir)
        intents = {}
        digests = {}
        for path in source.image_dir.rglob("*"):
            if path.is_file():
                relative = path.relative_to(source.image_dir).as_posix()
                origin, dest = source.target(relative), target.target(relative)
                digests[dest] = file_digest(origin)
                intents[dest] = (None, origin)
        if intents:
            publish_files(intents, output=destination.parent, source_digests=digests)

    def mark_clean_shutdown(self) -> None:
        marker = self.session_dir / "clean_shutdown"
        try:
            self.session_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
        else:
            self._remove_asset_workspaces(self.session_dir)

    @staticmethod
    def _remove_asset_workspaces(folder: Path) -> None:
        assets = folder / "assets"
        if assets.is_dir():
            shutil.rmtree(assets, ignore_errors=True)

    def _cancel_idle_timer_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _cancel_deadline_timer_locked(self) -> None:
        if self._deadline_timer is not None:
            self._deadline_timer.cancel()
            self._deadline_timer = None

    def _arm_deadline_locked(self, max_interval_sec: float) -> None:
        """本轮 dirty burst 的截止定时器只武装一次，不被后续输入推迟。"""
        if self._deadline_timer is not None:
            return
        delay = max(0.05, float(max_interval_sec))
        timer = threading.Timer(delay, self._on_deadline)
        timer.daemon = True
        self._deadline_timer = timer
        timer.start()

    def _on_deadline(self) -> None:
        with self._lock:
            self._deadline_timer = None
            if self._pending is None:
                return
            version = self._version
        self._flush_version(version)

    def schedule(
        self,
        *,
        document: dict[str, Any],
        dsl_draft: str | None,
        document_path: Path | str | None,
        current_page: str | None,
        dirty: bool,
        saved_fingerprint: str | DeferredSpecFingerprint | None,
        disk_fingerprint: str | None = None,
        asset_workspace: str | None = None,
        idle_sec: float = RECOVERY_IDLE_SEC,
        max_interval_sec: float = RECOVERY_MAX_INTERVAL_SEC,
    ) -> None:
        if not dirty and not dsl_draft:
            return
        # ProjectDocument publishes copy-on-write roots. Retain this revision
        # until the writer serializes it, just as the undo history does.
        payload = {
            "document": document,
            "dsl_draft": dsl_draft,
            "document_path": str(document_path) if document_path else None,
            "current_page": current_page,
            "dirty": dirty,
            "saved_fingerprint": saved_fingerprint,
            "disk_fingerprint": disk_fingerprint,
            "asset_workspace": asset_workspace,
        }
        with self._lock:
            self._retry_sec = max_interval_sec
            self._arm_deadline_locked(max_interval_sec)
            self._version += 1
            version = self._version
            self._pending = payload
            self._cancel_idle_timer_locked()
            idle_timer = threading.Timer(max(0.05, float(idle_sec)), self._flush_version, args=(version,))
            idle_timer.daemon = True
            self._idle_timer = idle_timer
            idle_timer.start()

    def flush_now(self, *, timeout_sec: float = 30.0) -> bool:
        """Drain pending writes; never acknowledge a failed or still-in-flight draft."""
        timeout = max(0.0, float(timeout_sec))
        deadline = time.monotonic() + timeout
        if not self._write_lock.acquire(timeout=timeout):
            return False
        try:
            while self._write_pending():
                with self._lock:
                    if self._pending is None:
                        return True
                if time.monotonic() >= deadline:
                    break
            return False
        finally:
            self._write_lock.release()

    def _flush_version(self, version: int) -> None:
        with self._write_lock:
            self._write_pending(version)

    def _write_pending(self, version: int | None = None) -> bool:
        # Caller owns the writer lock. Keep the payload pending until the
        # atomic replace succeeds, and never clear an edit made during I/O.
        with self._lock:
            payload = self._pending
            if payload is None or (version is not None and version != self._version):
                return True
            self._cancel_idle_timer_locked()
            self._cancel_deadline_timer_locked()
        try:
            self._write_payload(payload)
        except OSError:
            with self._lock:
                if self._pending is payload:
                    self._arm_deadline_locked(self._retry_sec)
            return False
        with self._lock:
            if self._pending is payload:
                self._pending = None
        return True

    def _write_payload(self, payload: dict[str, Any]) -> None:
        document = payload["document"]
        saved = payload.get("saved_fingerprint")
        # Release the saved revision's temporary JSON before formatting an
        # edited revision. A DSL-only draft can reuse its own digest instead.
        if isinstance(saved, DeferredSpecFingerprint) and not saved.shares_fields(document):
            saved = saved.resolve()
        text = canonical_dsl_text(document)
        digest = content_fingerprint(text)
        if isinstance(saved, DeferredSpecFingerprint):
            saved = saved.resolve(digest)
        draft = RecoveryDraft(
            format_version=RECOVERY_FORMAT_VERSION,
            session_id=self.session_id,
            document_path=payload.get("document_path"),
            content_fingerprint=digest,
            document=document,
            dsl_draft=payload.get("dsl_draft"),
            current_page=payload.get("current_page"),
            timestamp=time.time(),
            dirty=bool(payload.get("dirty")),
            saved_fingerprint=saved,
            disk_fingerprint=payload.get("disk_fingerprint"),
            asset_workspace=payload.get("asset_workspace"),
        )
        # Embed the exact snapshot used for the fingerprint. Walking large
        # projects twice here competes with selection requests for the GIL.
        fields = []
        for key, value in draft.to_dict().items():
            encoded = text.removesuffix("\n") if key == "document" else json.dumps(value, ensure_ascii=False, indent=2)
            fields.append(f"  {json.dumps(key)}: " + encoded.replace("\n", "\n  "))
        draft_text = "{\n" + ",\n".join(fields) + "\n}\n"
        folder = self.session_dir
        folder.mkdir(parents=True, exist_ok=True)
        current = folder / "draft.json"
        previous = folder / "draft.prev.json"
        if current.is_file():
            try:
                os.replace(current, previous)
            except OSError:
                pass
        atomic_write_text(current, draft_text)

    def clear_if_matches(self, fingerprint: str) -> None:
        """正式保存成功后清理与该指纹一致的草稿。"""
        self._clear_draft(fingerprint)

    def discard_current_draft(self) -> None:
        """A confirmed save, discard or undo to clean supersedes even an older on-disk draft."""
        self._clear_draft(None)

    def _clear_draft(self, fingerprint: str | None) -> None:
        # Serialize cleanup with the writer.  Otherwise a save can delete the
        # current draft while an older recovery write is still in flight, and
        # that writer can recreate the stale draft immediately afterwards.
        # Keep the write lock outermost: _flush_version releases _lock before
        # acquiring it, so this ordering cannot deadlock with the write path.
        with self._write_lock:
            with self._lock:
                self._cancel_idle_timer_locked()
                self._cancel_deadline_timer_locked()
                self._pending = None
            folder = self.session_dir
            current = folder / "draft.json"
            try:
                if fingerprint is not None:
                    data = json.loads(current.read_text(encoding="utf-8"))
                    if str(data.get("content_fingerprint") or "") != fingerprint:
                        return
                (folder / "draft.prev.json").unlink(missing_ok=True)
                current.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass

    def delete_session(self, session_id: str) -> None:
        folder = self._inactive_folder(session_id)
        if not folder.is_dir():
            return
        self._remove_asset_workspaces(folder)
        for path in folder.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            folder.rmdir()
        except OSError:
            pass

    @staticmethod
    def _read_draft_dict(folder: Path) -> dict[str, Any] | None:
        """主草稿损坏时回退 draft.prev.json。"""
        for name in ("draft.json", "draft.prev.json"):
            path = folder / name
            try:
                if not path.is_file():
                    continue
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(data, dict) or not data.get("document"):
                continue
            try:
                draft = RecoveryDraft.from_dict(data)
            except (TypeError, ValueError, KeyError):
                continue
            return draft.to_dict()
        return None

    def list_recoverable_sessions(self) -> list[dict[str, Any]]:
        root = self.root
        try:
            if not root.is_dir():
                return []
            folders = list(root.iterdir())
        except OSError:
            return []
        rows: list[dict[str, Any]] = []
        for folder in folders:
            try:
                if not folder.is_dir():
                    continue
                if folder.name == self.session_id:
                    continue
                if (folder / "clean_shutdown").is_file():
                    self._discard_finished(folder)
                    continue
                if (folder / "ignored").is_file():
                    continue
            except OSError:
                continue
            try:
                self._inactive_folder(folder.name)
            except (OSError, ValueError, RuntimeError):
                continue
            data = self._read_draft_dict(folder)
            if data is None:
                continue
            try:
                draft = RecoveryDraft.from_dict(data)
            except (TypeError, ValueError, KeyError):
                # A truncated/hand-edited recovery file must not prevent the
                # editor from starting; the previous valid file can still be
                # selected by _read_draft_dict on the next pass.
                continue
            rows.append({
                "session_id": folder.name,
                "document_path": draft.document_path,
                "timestamp": draft.timestamp,
                "dirty": draft.dirty,
                "content_fingerprint": draft.content_fingerprint,
            })
        rows.sort(key=lambda item: float(item.get("timestamp") or 0.0), reverse=True)
        return rows

    def _discard_finished(self, folder: Path) -> None:
        try:
            closed_at = (folder / "clean_shutdown").stat().st_mtime
            if time.time() - closed_at >= FINISHED_SESSION_RETENTION_SEC:
                self.delete_session(folder.name)
        except (OSError, ValueError):
            pass  # In use, or already gone.

    def ignore_session(self, session_id: str) -> None:
        """标记会话为已忽略，下次启动不再提示（草稿文件仍保留至手动清理）。"""
        folder = self._inactive_folder(session_id)
        if not folder.is_dir():
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "ignored").write_text("1", encoding="utf-8")
        except OSError:
            pass

    def ignore_sessions(self, session_ids: list[str]) -> None:
        for session_id in session_ids:
            if session_id:
                try:
                    self.ignore_session(str(session_id))
                except ValueError:
                    continue

    def load_draft(self, session_id: str) -> RecoveryDraft:
        data = self._read_draft_dict(self._session_folder(session_id))
        if data is None:
            raise ValueError("找不到可用恢复草稿")
        return RecoveryDraft.from_dict(data)

    def load_session_draft(self, session_id: str) -> RecoveryDraft:
        self._inactive_folder(session_id)
        return self.load_draft(session_id)
