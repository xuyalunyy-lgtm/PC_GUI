"""Durable, byte-CAS publication for the editor and CLI.

The private per-user registry is independent of the project and of
AGENT_GUI_DATA_DIR. One OS lock covers both discovery and mutation, including
recovery, so overlapping output trees and cross-volume pairs cannot deadlock or
bypass each other's journals. Project-side scratch contains payloads only, not
instructions. A durable commit decision precedes cleanup; everything before
that decision is rolled back.

The lock coordinates this application's publishers, not arbitrary editors.
On Windows replacement/deletion captures the displaced file on the same volume
and checks it; rollback also verifies (and captures) what it displaces. There
is no filesystem primitive that compares a SHA-256 and renames in one operation.
Publishers must not concurrently edit a file through an already-open handle.
On POSIX the portable replacement fallback uses a link plus rename and cannot
capture a writer racing in the interval between its final check and rename.
Unrelated non-cooperating filesystem changes are reported when observable;
recovery does not overwrite a path whose ownership cannot be established.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class PublicationConflict(ValueError):
    """A target was stale, unsafe, or outside the publication scope."""


class RecoveryRequired(OSError):
    """A retained journal needs recovery before this publication can proceed."""


_WORK_PREFIX = ".agent-gui-publication-"
_ID = re.compile(r"[0-9a-f]{32}\Z")
# One fixed-width record per entry about to be applied: "00000007\n".
_PROGRESS = re.compile(rb"([0-9]{8})\n\Z")
_PROGRESS_SIZE = 9
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_BLOCK = 1024 * 1024
_WINDOWS = os.name == "nt"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

if _WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _move_file = _kernel.MoveFileExW
    _move_file.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _move_file.restype = wintypes.BOOL
    _replace_file = _kernel.ReplaceFileW
    _replace_file.argtypes = [wintypes.LPCWSTR] * 3 + [wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    _replace_file.restype = wintypes.BOOL
    _open_dir = _kernel.CreateFileW
    _open_dir.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _open_dir.restype = wintypes.HANDLE
    _close_handle = _kernel.CloseHandle
    _close_handle.argtypes = [wintypes.HANDLE]
    _close_handle.restype = wintypes.BOOL
    _invalid_handle = wintypes.HANDLE(-1).value
else:
    import fcntl


def _absolute(path: Path) -> Path:
    if not path.is_absolute() and path.anchor:
        raise PublicationConflict(f"Drive-relative publication path is ambiguous: {path}")
    result = Path(os.path.abspath(path))
    if _WINDOWS and (
        result.drive.startswith(("\\\\?\\", "\\\\.\\"))
        or any(p.endswith((".", " ")) or any(c in p for c in ':<>"|?*')
               or Path(p).is_reserved() for p in result.parts[1:])
    ):
        raise PublicationConflict(f"Unsafe Windows publication path: {path}")
    return result


def _registry_path() -> Path:
    if _WINDOWS:
        # Ask the shell for an OS-managed user directory, not a workspace or
        # an environment-variable-selected location an unrelated app can seed.
        shell = ctypes.WinDLL("shell32")
        buffer = ctypes.create_unicode_buffer(260)
        if shell.SHGetFolderPathW(None, 0x1C, None, 0, buffer):  # CSIDL_LOCAL_APPDATA
            raise RecoveryRequired("Cannot locate Windows Local AppData for publication")
        base = Path(buffer.value)
    else:
        base = Path.home() / ".local" / "state"
    return base / "LVGLGui" / "publication"


def _kind(path: Path, *, directory: bool = False) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise PublicationConflict(f"Expected an ordinary {'directory' if directory else 'file'}: {path}")
    return info


def _identity(info: os.stat_result | None) -> tuple[int, int] | None:
    return None if info is None else (info.st_dev, info.st_ino)


def _hash_file(file) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: file.read(_BLOCK), b""):
        digest.update(block)
    return digest.hexdigest()


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def file_digest(path: Path) -> str | None:
    """Return the SHA-256 of the raw bytes; only absence returns None."""
    # Check ordinary-file type before opening, including on systems with FIFOs.
    if _kind(path) is None:
        return None
    try:
        with path.open("rb") as file:
            return _hash_file(file)
    except FileNotFoundError:
        if _kind(path) is None:
            return None
        raise


class _Directories:
    """Pin pathname components against rename and junction substitution on Windows."""

    def __init__(self, stack: ExitStack):
        self._stack = stack
        self._seen: dict[Path, tuple[int, int]] = {}

    def check(self, path: Path, *, create: bool = False) -> tuple[int, int] | None:
        if path.parent != path:
            parent = self.check(path.parent, create=create)
            if parent is None and not create:
                return None
        info = _kind(path, directory=True)
        if info is None and create:
            path.mkdir(mode=0o700, exist_ok=True)
            _sync_directory(path.parent)
            info = _kind(path, directory=True)
        current = _identity(info)
        prior = self._seen.get(path)
        if prior is not None:
            if current != prior:
                raise PublicationConflict(f"Publication directory changed: {path}")
        elif current is not None:
            if _WINDOWS:
                # No FILE_SHARE_DELETE. OPEN_REPARSE_POINT prevents following a
                # junction substituted between lstat and CreateFileW.
                handle = _open_dir(_winpath(path), 0x80, 3, None, 3, 0x02200000, None)
                if handle == _invalid_handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                self._stack.callback(_close_handle, handle)
                if _identity(_kind(path, directory=True)) != current:
                    raise PublicationConflict(f"Publication directory changed: {path}")
            self._seen[path] = current
        return current

    def canonical(self, path: Path, *, directory: bool, check_file: bool = True) -> Path:
        base = path if directory else path.parent
        self.check(base)
        if not directory and check_file:
            _kind(path)
        if _WINDOWS:
            if not directory and not check_file and _is_link(path):
                return path.parent.resolve(strict=False) / path.name
            # Resolve DOS short names, letter/UNC aliases that the OS resolves,
            # and case aliases only after rejecting links in every component.
            return path.resolve(strict=False)
        return path


def _winpath(path: Path) -> str:
    text = str(path)
    return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text


def _sync_directory(path: Path) -> None:
    if not _WINDOWS:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    # Windows does not expose a portable directory fsync. MoveFileEx uses
    # WRITE_THROUGH; staged data is flushed before any rename/ReplaceFile call.


def _move(source: Path, target: Path, *, replace: bool = False) -> None:
    if _WINDOWS:
        if not _move_file(_winpath(source), _winpath(target), 8 | int(replace)):
            raise ctypes.WinError(ctypes.get_last_error())
    elif replace:
        os.replace(source, target)
    else:
        # Keep the destination link durable before removing its source name.
        os.link(source, target, follow_symlinks=False)
        _sync_directory(target.parent)
        source.unlink()
    _sync_directory(target.parent)
    if source.parent != target.parent:
        _sync_directory(source.parent)


def _replace(source: Path, target: Path, backup: Path) -> None:
    if _kind(backup) is not None:
        raise PublicationConflict(f"Unexpected backup occupant: {backup}")
    if _WINDOWS:
        if _kind(target) is None:
            raise PublicationConflict(f"Publication target disappeared: {target}")
        if not _replace_file(_winpath(target), _winpath(source), _winpath(backup), 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.link(target, backup, follow_symlinks=False)
        _sync_directory(backup.parent)
        # The hard link guards the bytes but not another editor's pathname.
        if _identity(_kind(target)) != _identity(_kind(backup)):
            raise PublicationConflict(f"Target was replaced: {target}")
        os.replace(source, target)
        _sync_directory(target.parent)


@contextmanager
def _registry(dirs: _Directories):
    registry = dirs.canonical(_absolute(_registry_path()), directory=True)
    dirs.check(registry, create=True)
    info = registry.stat()
    if not _WINDOWS and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise RecoveryRequired(f"Publication registry is not private: {registry}")
    lock = registry / "publish.lock"
    _kind(lock)
    # The lock inode is never replaced or unlinked, even when there is no work.
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if _identity(os.fstat(fd)) != _identity(_kind(lock)):
            raise RecoveryRequired(f"Publication lock was replaced: {lock}")
        if _WINDOWS:
            from errno import EACCES, EAGAIN, EDEADLK

            while True:
                try:
                    # Byte ranges beyond EOF can be locked on Windows.
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (EACCES, EAGAIN, EDEADLK):
                        raise
                    time.sleep(0.05)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
        if _identity(os.fstat(fd)) != _identity(_kind(lock)):
            raise RecoveryRequired(f"Publication lock was replaced: {lock}")
        yield registry
    finally:
        os.close(fd)  # also releases the OS lock on exceptions/process death


def _within(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


@dataclass(frozen=True)
class _Scope:
    document: Path | None
    output: Path | None

    def overlaps(self, other: _Scope) -> bool:
        if self.document is not None and self.document == other.document:
            return True
        if self.output is not None and other.output is not None:
            if _within(self.output, other.output) or _within(other.output, self.output):
                return True
        return bool(
            (self.document is not None and other.output is not None and _within(self.document, other.output))
            or (other.document is not None and self.output is not None and _within(other.document, self.output))
        )

    def allows(self, path: Path) -> bool:
        return path == self.document or (self.output is not None and self.output in path.parents)


def _safe_path(path: Path, registry: Path) -> None:
    if _within(path, registry) or any(part.lower().startswith(_WORK_PREFIX) for part in path.parts[1:]):
        raise PublicationConflict(f"Reserved publication metadata path: {path}")


def _check_scope(scope: _Scope, registry: Path) -> None:
    for path in (scope.document, scope.output):
        if path is not None:
            _safe_path(path, registry)
    if scope.document is not None and scope.output is not None and _within(scope.output, scope.document):
        raise PublicationConflict("The document cannot be the output directory or its ancestor")


def _scope(document: Path | None, output: Path | None, dirs: _Directories, registry: Path) -> _Scope:
    scope = _Scope(
        dirs.canonical(_absolute(document), directory=False, check_file=False) if document is not None else None,
        dirs.canonical(_absolute(output), directory=True) if output is not None else None,
    )
    _check_scope(scope, registry)
    return scope


@dataclass
class _Entry:
    target: Path
    old: str | None
    new: str | None
    staged: tuple[int, int] | None = None
    captured: str | None = None
    restoring: bool = False


@dataclass
class _Journal:
    name: str
    scope: _Scope
    entries: list[_Entry]
    work: dict[Path, tuple[tuple[int, int], tuple[int, int] | None]]
    state: str = "prepare"
    attempt: int = 0

    def directory(self, parent: Path) -> Path:
        return parent / (_WORK_PREFIX + self.name)

    def file(self, entry: _Entry, index: int, name: str) -> Path:
        return self.directory(entry.target.parent) / f"{index}.{name}"

    def progress(self, registry: Path) -> Path:
        return registry / (self.name + ".progress")

    def start_progress(self, registry: Path) -> None:
        """Create the progress log; the next persist() makes its name durable."""
        with self.progress(registry).open("xb") as file:
            os.fsync(file.fileno())

    def advance(self, registry: Path, attempt: int) -> None:
        """Durably record the entry about to be applied with one small append.

        Rewriting the whole journal for every entry made publication O(n^2).
        """
        path = self.progress(registry)
        _kind(path)
        with path.open("ab") as file:
            file.write(b"%08d\n" % attempt)
            file.flush()
            os.fsync(file.fileno())
        self.attempt = attempt

    def persist(self, registry: Path) -> None:
        data = {
            "version": 1,
            "document": str(self.scope.document) if self.scope.document is not None else None,
            "output": str(self.scope.output) if self.scope.output is not None else None,
            "state": self.state,
            "attempt": self.attempt,
            "work": {str(path): ids for path, ids in self.work.items()},
            "entries": [{"target": str(e.target), "old": e.old, "new": e.new,
                         "staged": e.staged, "captured": e.captured, "restoring": e.restoring}
                        for e in self.entries],
        }
        path = registry / (self.name + ".json")
        draft = registry / (self.name + ".draft")
        if _kind(draft) is not None:
            draft.unlink()
        with draft.open("xb") as file:
            file.write(json.dumps(data, ensure_ascii=True).encode("ascii"))
            file.flush()
            os.fsync(file.fileno())
        _move(draft, path, replace=True)


def _recorded_path(value: object) -> Path:
    if not isinstance(value, str):
        raise ValueError("invalid journal path")
    path = Path(value)
    if not path.is_absolute() or path != _absolute(path) or ".." in path.parts:
        raise ValueError("non-canonical journal path")
    return path


def _digest_field(value: object) -> str | None:
    if value is not None and (not isinstance(value, str) or not _SHA.fullmatch(value)):
        raise ValueError("invalid SHA-256 digest")
    return value


def _id_field(value: object) -> tuple[int, int] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2 or any(type(n) is not int or n < 0 for n in value):
        raise ValueError("invalid filesystem identity")
    return value[0], value[1]


def _progress_attempt(path: Path, attempt: int) -> int:
    """Return the last entry recorded in the progress log (or the journal's own attempt)."""
    if _kind(path) is None:
        return attempt  # Journals written before the progress log, or not yet active.
    data = path.read_bytes()
    recorded = 0
    for offset in range(0, len(data), _PROGRESS_SIZE):
        match = _PROGRESS.match(data[offset:offset + _PROGRESS_SIZE])
        if match is None:
            # Only the final append can be torn: its entry was never applied.
            if offset + _PROGRESS_SIZE < len(data):
                raise ValueError("invalid publication progress")
            break
        if int(match.group(1)) != recorded + 1:
            raise ValueError("invalid publication progress")
        recorded += 1
    return max(attempt, recorded)


def _load_journal(path: Path, registry: Path) -> _Journal:
    try:
        _kind(path)
        data = json.loads(path.read_bytes())
        if data["version"] != 1 or data["state"] not in ("prepare", "active", "clean"):
            raise ValueError("unknown journal format")
        scope = _Scope(
            None if data["document"] is None else _recorded_path(data["document"]),
            None if data["output"] is None else _recorded_path(data["output"]),
        )
        _check_scope(scope, registry)
        entries = [_Entry(_recorded_path(e["target"]), _digest_field(e["old"]), _digest_field(e["new"]),
                          _id_field(e["staged"]), _digest_field(e["captured"]), e.get("restoring", False))
                   for e in data["entries"]]
        targets = {e.target for e in entries}
        if not entries or len(targets) != len(entries):
            raise ValueError("duplicate or missing journal targets")
        for e in entries:
            _safe_path(e.target, registry)
            if (not scope.allows(e.target) or e.old == e.new or targets.intersection(e.target.parents)
                    or (scope.output is not None and _within(scope.output, e.target))
                    or type(e.restoring) is not bool or (e.restoring and e.old is None)
                    or (data["state"] == "active" and e.new is not None and e.staged is None)):
                raise ValueError(f"invalid journal target: {e.target}")
        if [e.target for e in entries] != sorted(targets, key=lambda p: (p == scope.document, p)):
            raise ValueError("invalid journal target order")
        work = {}
        for raw, ids in data["work"].items():
            parent = _recorded_path(raw)
            parent_id, work_id = _id_field(ids[0]), _id_field(ids[1])
            if parent_id is None or (work_id is None and data["state"] == "active"):
                raise ValueError("missing workspace identity")
            work[parent] = parent_id, work_id
        if work.keys() != {e.target.parent for e in entries}:
            raise ValueError("invalid journal workspace")
        attempt = data["attempt"]
        if type(attempt) is not int:
            raise ValueError("invalid journal progress")
        if data["state"] == "active":
            attempt = _progress_attempt(registry / (path.stem + ".progress"), attempt)
        if not 0 <= attempt < len(entries):
            raise ValueError("invalid journal progress")
        return _Journal(path.stem, scope, entries, work, data["state"], attempt)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OSError) as exc:
        raise RecoveryRequired(f"Cannot trust publication journal {path}: {exc}") from exc


def _workspace(journal: _Journal, parent: Path, dirs: _Directories, *, required: bool) -> Path | None:
    expected_parent, expected_work = journal.work[parent]
    if dirs.check(parent) != expected_parent:
        raise RecoveryRequired(f"Publication directory moved or changed: {parent}")
    path = journal.directory(parent)
    current = _identity(_kind(path, directory=True))
    if current is None and not required:
        return None
    if current is None or current != expected_work:
        raise RecoveryRequired(f"Publication backup directory moved or changed: {path}")
    return path


def _stage(source: Path | bytes, dest: Path) -> str:
    digest = hashlib.sha256()
    with dest.open("xb") as file:
        if isinstance(source, bytes):
            digest.update(source)
            file.write(source)
        else:
            with source.open("rb") as input_file:
                for block in iter(lambda: input_file.read(_BLOCK), b""):
                    digest.update(block)
                    file.write(block)
        file.flush()
        os.fsync(file.fileno())
    return digest.hexdigest()


def _verify(target: Path, expected: str | None) -> None:
    if file_digest(target) != expected:
        raise PublicationConflict(f"Publication target changed: {target}")


def _apply(journal: _Journal, entry: _Entry, index: int, registry: Path) -> None:
    target = entry.target
    staged = journal.file(entry, index, "new")
    backup = journal.file(entry, index, "old")
    if entry.new is not None:
        _verify(staged, entry.new)
        if _identity(_kind(staged)) != entry.staged:
            raise PublicationConflict(f"Staged publication file was replaced: {staged}")
    _verify(target, entry.old)
    if entry.old is None:
        _move(staged, target)
    elif entry.new is None:
        _move(target, backup)
    else:
        _replace(staged, target, backup)
    if entry.old is not None:
        captured = file_digest(backup)
        if captured != entry.old:
            if captured is not None:
                # If an external editor won the final check/rename race, recover
                # the bytes actually displaced, not the stale expected content.
                entry.captured = captured
                journal.persist(registry)
            raise PublicationConflict(f"Publication target changed during commit: {target}")


def _owned_new(path: Path, entry: _Entry) -> bool:
    return _identity(_kind(path)) == entry.staged and file_digest(path) == entry.new


def _rollback_raced(journal: _Journal, entry: _Entry, index: int) -> None:
    target = entry.target
    undo = journal.file(entry, index, "undo")
    if _kind(target) is None:
        _move(undo, target)
    # If target is occupied, preserve both paths instead of trying a second
    # speculative replacement in the face of a non-cooperating writer.
    raise RecoveryRequired(f"External edit captured during rollback of {target}")


def _rollback_entry(journal: _Journal, entry: _Entry, index: int, registry: Path) -> None:
    target = entry.target
    pending = journal.file(entry, index, "new")
    backup = journal.file(entry, index, "old")
    undo = journal.file(entry, index, "undo")
    restore = journal.file(entry, index, "restore")
    if _kind(undo) is not None and not _owned_new(undo, entry):
        _rollback_raced(journal, entry, index)
    current = file_digest(target)
    if entry.old is None:
        if current is None or _kind(undo) is not None:
            return
        if _owned_new(target, entry):
            _move(target, undo)
            if not _owned_new(undo, entry):
                _rollback_raced(journal, entry, index)
        elif _kind(pending) is None:
            raise RecoveryRequired(f"External edit prevents rollback of {target}")
        return
    expected = entry.captured or entry.old
    saved = file_digest(backup)
    if saved is None:
        if entry.restoring:
            if current != expected:
                raise RecoveryRequired(f"Restored publication target changed: {target}")
            return
        if (entry.new is not None and _kind(pending) is None
                or entry.new is None and current is None):
            raise RecoveryRequired(f"Missing publication backup for {target}")
        return
    if saved != expected:
        # A normal commit records the digest of a raced replacement before
        # rollback; abrupt death between the two leaves an explicit conflict.
        raise RecoveryRequired(f"Publication backup bytes differ from the journal for {target}")
    if current == saved:
        return
    if current is not None and (entry.new is None or not _owned_new(target, entry)):
        raise RecoveryRequired(f"External edit prevents rollback of {target}")
    if _WINDOWS:
        # MoveFileEx/ReplaceFile can consume the displaced file without a hard
        # link. Persist that intent first so a missing backup is tolerable only
        # when the original (possibly externally edited) bytes are back in place.
        if not entry.restoring:
            entry.restoring = True
            journal.persist(registry)
        _verify(backup, saved)
        restore = backup
    else:
        # Keep the durable backup while the POSIX link/rename can be in flight.
        if _kind(restore) is None:
            os.link(backup, restore, follow_symlinks=False)
            _sync_directory(restore.parent)
        if _identity(_kind(restore)) != _identity(_kind(backup)) or file_digest(restore) != saved:
            raise RecoveryRequired(f"Publication backup changed during rollback of {target}")
    if current is None:
        _move(restore, target)
    else:
        if not _owned_new(target, entry):
            raise RecoveryRequired(f"External edit prevents rollback of {target}")
        _replace(restore, target, undo)
        if not _owned_new(undo, entry):
            _rollback_raced(journal, entry, index)
    if _WINDOWS and file_digest(target) != saved:
        raise RecoveryRequired(f"Restored publication target changed: {target}")


def _clean(journal: _Journal, dirs: _Directories, registry: Path) -> None:
    members: dict[Path, dict[str, str | None]] = {parent: {} for parent in journal.work}
    for i, e in enumerate(journal.entries):
        old = e.captured or e.old
        members[e.target.parent].update({f"{i}.new": e.new, f"{i}.undo": e.new,
                                         f"{i}.old": old, f"{i}.restore": old})
    for parent, names in members.items():
        path = journal.directory(parent)
        if journal.work[parent][1] is None:
            # A crash may occur between mkdir and recording its identity. Never
            # delete contents of a workspace whose creation was not recorded.
            if dirs.check(parent) != journal.work[parent][0]:
                raise RecoveryRequired(f"Publication directory moved or changed: {parent}")
            if _kind(path, directory=True) is not None:
                path.rmdir()
                _sync_directory(parent)
            continue
        if _workspace(journal, parent, dirs, required=False) is None:
            continue
        with ExitStack() as stack:
            pinned = _Directories(stack)
            if pinned.check(path) != journal.work[parent][1]:
                raise RecoveryRequired(f"Publication backup directory moved or changed: {path}")
            contents = tuple(path.iterdir())
            for child in contents:
                if child.name not in names or _kind(child) is None:
                    raise RecoveryRequired(f"Unexpected object in publication workspace: {child}")
                if journal.state == "clean" and (names[child.name] is None or file_digest(child) != names[child.name]):
                    raise RecoveryRequired(f"Unexpected bytes in publication workspace: {child}")
            for child in contents:
                child.unlink()
        path.rmdir()
        _sync_directory(parent)
    # The journal goes last: until it is gone, recovery can still finish this cleanup.
    for suffix in (".progress", ".draft", ".json"):
        path = registry / (journal.name + suffix)
        if _kind(path) is not None:
            path.unlink()
    _sync_directory(registry)


def _recover(journal: _Journal, dirs: _Directories, registry: Path) -> None:
    if journal.state == "active":
        errors = []
        with ExitStack() as stack:
            pinned = _Directories(stack)
            for parent, (_, expected_work) in journal.work.items():
                path = _workspace(journal, parent, dirs, required=True)
                if pinned.check(path) != expected_work:
                    raise RecoveryRequired(f"Publication backup directory moved or changed: {path}")
            for i in range(journal.attempt, -1, -1):
                try:
                    entry = journal.entries[i]
                    dirs.check(entry.target.parent)
                    pinned.check(journal.directory(entry.target.parent))
                    _rollback_entry(journal, entry, i, registry)
                except (OSError, ValueError) as exc:
                    errors.append(exc)
        if errors:
            raise RecoveryRequired("; ".join(str(exc) for exc in errors)) from errors[0]
        journal.state = "clean"
        journal.persist(registry)
    _clean(journal, dirs, registry)


def _recover_scope(scope: _Scope, dirs: _Directories, registry: Path) -> None:
    for pattern in ("*.draft", "*.progress"):
        for draft in registry.glob(pattern):
            if _ID.fullmatch(draft.stem) and _kind(draft.with_suffix(".json")) is None and _kind(draft) is not None:
                draft.unlink()
    for path in sorted(registry.glob("*.json")):
        if not _ID.fullmatch(path.stem):
            raise RecoveryRequired(f"Unrecognized publication journal: {path}")
        journal = _load_journal(path, registry)
        if not scope.overlaps(journal.scope):
            continue
        try:
            _recover(journal, dirs, registry)
        except (ValueError, OSError) as exc:
            raise RecoveryRequired(f"Publication recovery required ({path}): {exc}") from exc


def recover_publication(*, document: Path | None = None, output: Path | None = None) -> None:
    """Recover an interrupted transaction overlapping either supplied anchor."""
    if document is None and output is None:
        return
    with ExitStack() as stack:
        dirs = _Directories(stack)
        with _registry(dirs) as registry:
            _recover_scope(_scope(document, output, dirs, registry), dirs, registry)
            if document is not None and _is_link(_absolute(document)):
                raise PublicationConflict(f"Unsafe publication document: {document}")


def publish_files(
    files: dict[Path, tuple[str | None, Path | bytes | None]],
    *,
    document: Path | None = None,
    output: Path | None = None,
    guard: Callable[[], None] | None = None,
    source_digests: Mapping[Path, str] | None = None,
    verify_written: bool = False,
) -> None:
    """Publish expected-old -> staged-new intents; None as new means deletion.

    Equal-content intents are checked but not written. Generated files must be
    strictly below output; the explicit document may be inside it and always
    commits last. The guard runs under the OS lock before any visible writes.
    source_digests pins approved copy inputs by destination. A file can be
    its own source only for a pinned, check-only intent, never a rewrite.
    With verify_written, read back every intent (including unchanged files)
    before committing the durable decision so a failed read can still undo it.
    A destination's newly created empty parents may remain after an I/O error;
    rollback never removes a user-visible directory.
    """
    with ExitStack() as stack:
        dirs = _Directories(stack)
        with _registry(dirs) as registry:
            scope = _scope(document, output, dirs, registry)
            _recover_scope(scope, dirs, registry)
            if document is not None and _is_link(_absolute(document)):
                raise PublicationConflict(f"Unsafe publication document: {document}")
            intents: dict[Path, tuple[str | None, Path | bytes | None]] = {}
            expected_sources: dict[Path, str] = {}
            if source_digests is not None and not source_digests.keys() <= files.keys():
                raise PublicationConflict("Resource fingerprint without a publication target")
            for raw, (old, source) in files.items():
                path = dirs.canonical(_absolute(raw), directory=False)
                _safe_path(path, registry)
                if (not scope.allows(path) or path in intents
                        or (scope.output is not None and _within(scope.output, path))):
                    raise PublicationConflict(f"Duplicate or out-of-scope publication target: {path}")
                if isinstance(source, Path):
                    source = dirs.canonical(_absolute(source), directory=False)
                    _safe_path(source, registry)
                if source_digests is not None and raw in source_digests:
                    digest = _digest_field(source_digests[raw])
                    if not isinstance(source, Path) or digest is None:
                        raise PublicationConflict(f"Expected a file source and SHA-256 for {path}")
                    expected_sources[path] = digest
                intents[path] = _digest_field(old), source
            if expected_sources:
                previous_guard = guard

                def guard() -> None:
                    if previous_guard is not None:
                        previous_guard()
                    for dest, digest in expected_sources.items():
                        source = intents[dest][1]
                        if source != dest:
                            _verify(source, digest)

            entries = []
            paths = sorted(intents, key=lambda path: (path == scope.document, path))
            for path in paths:
                if any(parent in intents for parent in path.parents):
                    raise PublicationConflict(f"Publication targets overlap: {path}")
                old, source = intents[path]
                _verify(path, old)
                if isinstance(source, Path):
                    if source == path and path in expected_sources and expected_sources[path] == old:
                        continue  # Same project/root: _verify above checked these exact bytes.
                    if source in intents:
                        raise PublicationConflict(f"Staged source is also a publication target: {source}")
                    new = file_digest(source)
                    if new is None:
                        raise FileNotFoundError(f"Staged publication source is missing: {source}")
                    if path in expected_sources and new != expected_sources[path]:
                        raise PublicationConflict(f"Resource changed since preparation: {source}")
                else:
                    new = None if source is None else hashlib.sha256(source).hexdigest()
                if new != old:
                    entries.append(_Entry(path, old, new))
            if not entries:
                if guard is not None:
                    guard()
                for path, (old, _) in intents.items():
                    dirs.check(path.parent)
                    _verify(path, old)
                return
            work = {e.target.parent: (dirs.check(e.target.parent), None) for e in entries}
            # The guard below also runs after staging, immediately before
            # commit. Do not create a new tree for an already-stale request.
            if guard is not None and any(value[0] is None for value in work.values()):
                guard()
                for path, (old, _) in intents.items():
                    dirs.check(path.parent)
                    _verify(path, old)
            for parent, (parent_id, _) in work.items():
                if parent_id is None:
                    work[parent] = dirs.check(parent, create=True), None
            journal = _Journal(uuid.uuid4().hex, scope, entries, work)
            try:
                journal.persist(registry)
                _commit(journal, intents, guard, dirs, registry, verify_written)
            except Exception:
                # A durable journal transition may have completed before a flush
                # error. Reload the persisted decision instead of guessing.
                path = registry / (journal.name + ".json")
                if _kind(path) is not None:
                    try:
                        _recover(_load_journal(path, registry), dirs, registry)
                    except (OSError, ValueError) as exc:
                        raise RecoveryRequired(f"Publication recovery required ({path}): {exc}") from exc
                else:
                    draft = path.with_suffix(".draft")
                    if _kind(draft) is not None:
                        draft.unlink()
                raise
            try:
                _clean(journal, dirs, registry)
            except (ValueError, OSError) as exc:
                raise RecoveryRequired(f"Publication committed; cleanup required ({journal.name}): {exc}") from exc


def _commit(journal: _Journal, intents: dict[Path, tuple[str | None, Path | bytes | None]],
            guard: Callable[[], None] | None, dirs: _Directories, registry: Path,
            verify_written: bool) -> None:
    with ExitStack() as stack:
        pinned = _Directories(stack)
        for parent, (parent_id, _) in journal.work.items():
            workspace = journal.directory(parent)
            workspace.mkdir(mode=0o700)
            work_id = pinned.check(workspace)
            journal.work[parent] = parent_id, work_id
            _sync_directory(parent)
        # One record for all workspaces: until it is durable they are empty, and
        # recovery removes an empty workspace whose identity was not recorded.
        journal.persist(registry)
        for i, entry in enumerate(journal.entries):
            if entry.new is not None:
                staged = journal.file(entry, i, "new")
                if _stage(intents[entry.target][1], staged) != entry.new:
                    raise PublicationConflict(f"Staged publication input changed for {entry.target}")
                entry.staged = _identity(_kind(staged))
        for parent in journal.work:
            _sync_directory(journal.directory(parent))
        if guard is not None:
            guard()
        for path, (old, _) in intents.items():
            dirs.check(path.parent)
            _verify(path, old)
        journal.start_progress(registry)
        journal.state = "active"
        journal.persist(registry)
        for i, entry in enumerate(journal.entries):
            if i:
                journal.advance(registry, i)
            dirs.check(entry.target.parent)
            if pinned.check(journal.directory(entry.target.parent)) != journal.work[entry.target.parent][1]:
                raise RecoveryRequired(f"Publication workspace changed: {entry.target.parent}")
            _apply(journal, entry, i, registry)
        if verify_written:
            changed = {entry.target: entry.new for entry in journal.entries}
            for path, (old, _) in intents.items():
                dirs.check(path.parent)
                _verify(path, changed.get(path, old))
        journal.state = "clean"
        journal.persist(registry)
