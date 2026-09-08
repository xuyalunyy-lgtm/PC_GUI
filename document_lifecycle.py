#!/usr/bin/env python3
"""正式文件写盘、指纹与崩溃恢复草稿。"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


RECOVERY_FORMAT_VERSION = 1
RECOVERY_IDLE_SEC = 2.0
RECOVERY_MAX_INTERVAL_SEC = 10.0


def content_fingerprint(text: str) -> str:
    data = text.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical_dsl_text(spec: dict[str, Any]) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2) + "\n"


def spec_fingerprint(spec: dict[str, Any]) -> str:
    return content_fingerprint(canonical_dsl_text(spec))


def file_fingerprint(path: Path | str | None) -> str | None:
    if path is None:
        return None
    target = Path(path)
    if not target.is_file():
        return None
    try:
        return content_fingerprint(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return None


def read_text_if_exists(path: Path | str | None) -> str | None:
    if path is None:
        return None
    target = Path(path)
    if not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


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
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("HOME") or str(Path.home())
    return Path(local) / "LVGLGui" / "recovery"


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
        )


@dataclass
class RecoveryStore:
    """每个会话独立目录；串行写入并按版本号丢弃过期任务。"""

    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    root: Path = field(default_factory=default_recovery_root)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _write_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _version: int = 0
    _written_version: int = 0
    _idle_timer: threading.Timer | None = field(default=None, repr=False)
    _deadline_timer: threading.Timer | None = field(default=None, repr=False)
    _pending: dict[str, Any] | None = field(default=None, repr=False)
    _last_write_at: float = 0.0
    _first_pending_at: float = 0.0
    _write_active: bool = False
    _clean_shutdown: bool = False

    @property
    def session_dir(self) -> Path:
        return self.root / self.session_id

    def _session_folder(self, session_id: str) -> Path:
        """Resolve a recovery session without allowing root escape."""
        root = self.root.resolve()
        candidate = (root / str(session_id)).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("非法恢复会话 ID") from exc
        if candidate == root:
            raise ValueError("恢复会话 ID 不能为空")
        return candidate

    def mark_clean_shutdown(self) -> None:
        self._clean_shutdown = True
        marker = self.session_dir / "clean_shutdown"
        try:
            self.session_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text("1", encoding="utf-8")
        except OSError:
            pass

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
        saved_fingerprint: str | None,
        idle_sec: float = RECOVERY_IDLE_SEC,
        max_interval_sec: float = RECOVERY_MAX_INTERVAL_SEC,
    ) -> None:
        if not dirty and not dsl_draft:
            return
        # 仅保存引用；真正写盘时再 deepcopy，避免每次按键都复制整份文档。
        payload = {
            "document": document,
            "dsl_draft": dsl_draft,
            "document_path": str(document_path) if document_path else None,
            "current_page": current_page,
            "dirty": dirty,
            "saved_fingerprint": saved_fingerprint,
        }
        with self._lock:
            now = time.monotonic()
            starting_burst = self._pending is None
            if starting_burst:
                self._first_pending_at = now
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
        """同步落盘并报告结果；超时不得被误认为已经持久化。"""
        deadline = time.monotonic() + max(0.0, float(timeout_sec))
        while time.monotonic() < deadline:
            with self._lock:
                self._cancel_idle_timer_locked()
                version = self._version
                has_pending = self._pending is not None
                writing = self._write_active
            if has_pending:
                self._flush_version(version)
                continue
            if writing:
                with self._write_lock:
                    pass
                continue
            return True
        return False

    def _flush_version(self, version: int) -> None:
        with self._lock:
            if self._pending is None:
                return
            # 过期 idle 定时器：不清掉更新的 pending，仅返回。
            if version != self._version:
                return
            payload = dict(self._pending)
            write_ver = self._version
            self._pending = None
            self._cancel_idle_timer_locked()
            self._cancel_deadline_timer_locked()
            self._first_pending_at = 0.0
        with self._write_lock:
            with self._lock:
                if write_ver < self._written_version:
                    return
                self._write_active = True
            try:
                self._write_payload(payload)
            except OSError:
                with self._lock:
                    self._write_active = False
                return
            with self._lock:
                self._write_active = False
                if write_ver >= self._written_version:
                    self._written_version = write_ver
                    self._last_write_at = time.monotonic()
                needs_again = self._pending is not None
                again_ver = self._version
        if needs_again:
            self._flush_version(again_ver)

    def _write_payload(self, payload: dict[str, Any]) -> None:
        document = copy.deepcopy(payload["document"])
        text = canonical_dsl_text(document)
        draft = RecoveryDraft(
            format_version=RECOVERY_FORMAT_VERSION,
            session_id=self.session_id,
            document_path=payload.get("document_path"),
            content_fingerprint=content_fingerprint(text),
            document=document,
            dsl_draft=payload.get("dsl_draft"),
            current_page=payload.get("current_page"),
            timestamp=time.time(),
            dirty=bool(payload.get("dirty")),
            saved_fingerprint=payload.get("saved_fingerprint"),
        )
        folder = self.session_dir
        folder.mkdir(parents=True, exist_ok=True)
        current = folder / "draft.json"
        previous = folder / "draft.prev.json"
        if current.is_file():
            try:
                os.replace(current, previous)
            except OSError:
                pass
        atomic_write_text(current, json.dumps(draft.to_dict(), ensure_ascii=False, indent=2) + "\n")

    def clear_if_matches(self, fingerprint: str) -> None:
        """正式保存成功后清理与该指纹一致的草稿。"""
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
                self._first_pending_at = 0.0
            folder = self.session_dir
            current = folder / "draft.json"
            if not current.is_file():
                return
            try:
                data = json.loads(current.read_text(encoding="utf-8"))
                if str(data.get("content_fingerprint") or "") == fingerprint:
                    current.unlink(missing_ok=True)
                    prev = folder / "draft.prev.json"
                    if prev.is_file():
                        prev.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass

    def delete_session(self, session_id: str) -> None:
        folder = self._session_folder(session_id)
        if not folder.is_dir():
            return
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
            if not path.is_file():
                continue
            try:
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
        if not root.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        try:
            folders = list(root.iterdir())
        except OSError:
            return []
        for folder in folders:
            if not folder.is_dir():
                continue
            if folder.name == self.session_id:
                continue
            if (folder / "clean_shutdown").is_file():
                continue
            if (folder / "ignored").is_file():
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

    def ignore_session(self, session_id: str) -> None:
        """标记会话为已忽略，下次启动不再提示（草稿文件仍保留至手动清理）。"""
        folder = self._session_folder(str(session_id))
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
        return self.load_draft(session_id)


def pick_open_json_file(*, title: str = "打开", initialdir: Path | str | None = None) -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:  # noqa: BLE001
        return None
    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    try:
        root.attributes("-topmost", True)
    except Exception:  # noqa: BLE001
        pass
    try:
        chosen = filedialog.askopenfilename(
            parent=root,
            title=title,
            initialdir=str(initialdir) if initialdir else str(Path.home()),
            filetypes=[("JSON", "*.json"), ("All files", "*.*")],
        )
    finally:
        try:
            root.destroy()
        except Exception:  # noqa: BLE001
            pass
    return Path(chosen) if chosen else None


def pick_save_json_file(
    *,
    title: str = "保存",
    initialdir: Path | str | None = None,
    initialfile: str | None = None,
) -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:  # noqa: BLE001
        return None
    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    try:
        root.attributes("-topmost", True)
    except Exception:  # noqa: BLE001
        pass
    try:
        chosen = filedialog.asksaveasfilename(
            parent=root,
            title=title,
            initialdir=str(initialdir) if initialdir else str(Path.home()),
            initialfile=initialfile or "project.json",
            defaultextension=".json",
            filetypes=[("JSON", "*.json"), ("All files", "*.*")],
        )
    finally:
        try:
            root.destroy()
        except Exception:  # noqa: BLE001
            pass
    return Path(chosen) if chosen else None
