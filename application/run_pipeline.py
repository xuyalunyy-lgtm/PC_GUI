"""Small, UI-agnostic state machine for the LVGL preview run pipeline."""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class RunStage(str, Enum):
    IDLE = "idle"
    PREPARING_RUNTIME = "preparing_runtime"
    PREFLIGHT = "preflight"
    PREPARING_PROJECT = "preparing_project"
    BUILDING = "building"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"


@dataclass(frozen=True)
class RunRequest:
    request_id: int
    spec: dict[str, Any]
    fingerprint: str
    output_dir: Path
    run_after_build: bool
    reason: str = "manual"
    revision: int = 0
    document_open_revision: int = 0
    lvgl_release: str = ""


class RunController:
    """Own one preview job and make all late worker callbacks harmless."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.stage = RunStage.IDLE
        self.current: RunRequest | None = None
        self._sequence = 0
        self._cancel_event: threading.Event | None = None

    @staticmethod
    def fingerprint(spec: dict[str, Any]) -> str:
        payload = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @property
    def busy(self) -> bool:
        return self.stage in {
            RunStage.PREPARING_RUNTIME, RunStage.PREFLIGHT,
            RunStage.PREPARING_PROJECT, RunStage.BUILDING, RunStage.STARTING,
            RunStage.STOPPING,
        }

    @property
    def sequence(self) -> int:
        return self._sequence

    def snapshot(self, revision: int, document_open_revision: int) -> dict[str, Any] | None:
        request = self.current
        if (request is None or not self.is_current(request) or self.stage == RunStage.IDLE
                or request.document_open_revision != document_open_revision):
            return None
        return {"request_id": request.request_id, "revision": request.revision,
                "document_open_revision": request.document_open_revision, "lvgl_release": request.lvgl_release,
                "stale": request.revision != revision}

    def request(self, spec: dict[str, Any], *, run_after_build: bool, reason: str = "manual",
                revision: int = 0, document_open_revision: int = 0, lvgl_release: str = "") -> RunRequest:
        self.cancel_active()
        self._sequence += 1
        request = RunRequest(
            self._sequence, spec, self.fingerprint(spec), self.output_dir,
            run_after_build, reason, revision, document_open_revision, lvgl_release,
        )
        self.current = request
        self._cancel_event = threading.Event()
        self.stage = RunStage.PREFLIGHT
        return request

    def cancel_active(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()

    def cancel(self) -> None:
        self.cancel_active()
        self._sequence += 1  # invalidate every queued callback immediately
        self.current = None
        self._cancel_event = None
        self.stage = RunStage.IDLE

    def is_current(self, request: RunRequest) -> bool:
        return self.current is not None and self.current.request_id == request.request_id and self._cancel_event is not None and not self._cancel_event.is_set()

    def cancel_event_for(self, request: RunRequest) -> threading.Event | None:
        return self._cancel_event if self.is_current(request) else None

    def advance(self, request: RunRequest, stage: RunStage) -> bool:
        if not self.is_current(request):
            return False
        self.stage = stage
        return True

    def fail(self, request: RunRequest) -> bool:
        if not self.is_current(request):
            return False
        self.stage = RunStage.FAILED
        return True

    def complete(self, request: RunRequest, *, running: bool = False) -> bool:
        if not self.is_current(request):
            return False
        self.stage = RunStage.RUNNING if running else RunStage.IDLE
        return True
