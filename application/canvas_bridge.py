#!/usr/bin/env python3
"""Revisioned Python ↔ WebView canvas bridge protocol."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class CanvasState(str, Enum):
    LOADING = "loading"
    READY = "ready"
    UNAVAILABLE = "unavailable"


IntentHandler = Callable[[dict[str, Any]], None]
StateHandler = Callable[[CanvasState, str], None]
OutboundHandler = Callable[[dict[str, Any]], None]


@dataclass
class CanvasBridge:
    """Owns revision continuity between ProjectDocument and the Web canvas."""

    state: CanvasState = CanvasState.LOADING
    revision: int = 0
    snapshot: dict[str, Any] = field(default_factory=dict)
    last_error: str = ""
    on_intent: IntentHandler | None = None
    on_state: StateHandler | None = None
    on_outbound: OutboundHandler | None = None
    _expected_web_revision: int = 0
    protocol_version: int = 2
    supports_preview_edits: bool = False
    omit_property_capabilities: bool = False

    def set_state(self, state: CanvasState, detail: str = "") -> None:
        self.state = state
        if detail:
            self.last_error = detail
        elif state == CanvasState.READY:
            self.last_error = ""
        if self.on_state is not None:
            self.on_state(state, detail)

    def mark_unavailable(self, reason: str) -> None:
        self.set_state(CanvasState.UNAVAILABLE, reason)

    def mark_loading(self, detail: str = "正在加载即时预览内核") -> None:
        self.set_state(CanvasState.LOADING, detail)

    def mark_ready(self) -> None:
        self.set_state(CanvasState.READY)

    def load(self, snapshot: dict[str, Any], revision: int, *, published: bool = False) -> dict[str, Any]:
        # Only the editor's copy-on-write document can share its published
        # root. The public API still isolates ordinary mutable inputs.
        self.snapshot = snapshot if published else copy.deepcopy(snapshot)
        self.revision = int(revision)
        self._expected_web_revision = self.revision
        message = {
            "type": "load",
            "protocol": self.protocol_version,
            "revision": self.revision,
            "base_revision": None,
            "snapshot": self.snapshot,
        }
        self._emit(message)
        return message

    def patch(
        self,
        operations: list[dict[str, Any]],
        revision: int,
        *,
        change_set: dict[str, Any] | None = None,
        scene_delta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        revision = int(revision)
        if revision != self.revision + 1:
            return self.request_full_sync()
        from application.dsl_patch import apply_ops

        self.snapshot = apply_ops(self.snapshot, operations)
        self.revision = revision
        self._expected_web_revision = revision
        message = {
            "type": "patch",
            "protocol": self.protocol_version,
            "base_revision": revision - 1,
            "revision": revision,
            "operations": operations,
            "change_set": dict(change_set or {}),
            "scene_delta": scene_delta,
        }
        self._emit(message)
        return message

    def sync_from_document(
        self,
        snapshot: dict[str, Any],
        revision: int,
        *,
        change_set: dict[str, Any] | None = None,
        scene_delta: dict[str, Any] | None = None,
        operations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Push document changes: patch when continuous, otherwise full load."""
        revision = int(revision)
        if revision == self.revision and snapshot == self.snapshot:
            return {"type": "noop", "revision": revision}
        if revision == self.revision + 1:
            if operations is None:
                from application.dsl_patch import diff_docs

                ops = diff_docs(self.snapshot, snapshot)
            else:
                ops = list(operations)
            # Opening another file can advance identity without changing a
            # single field. The WebView still needs the new base revision.
            return self.patch(ops, revision, change_set=change_set, scene_delta=scene_delta)
        return self.load(snapshot, revision)

    def request_full_sync(self) -> dict[str, Any]:
        message = {
            "type": "load",
            "protocol": self.protocol_version,
            "revision": self.revision,
            "base_revision": None,
            "snapshot": copy.deepcopy(self.snapshot),
        }
        self._emit(message)
        return message

    def post_intent(self, intent: dict[str, Any]) -> None:
        if self.on_intent is not None:
            self.on_intent(intent)

    def handle_web_message(self, raw: str | dict[str, Any]) -> None:
        if isinstance(raw, str):
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                return
        else:
            message = raw
        kind = str(message.get("type", ""))
        if kind == "ready":
            self.supports_preview_edits = message.get("preview_op_edits") is True
            self.omit_property_capabilities = message.get("omit_property_capabilities") is True
            self.mark_ready()
            self.request_full_sync()
            return
        if kind == "request_full_sync":
            self.request_full_sync()
            return
        if kind == "ack":
            try:
                self._expected_web_revision = int(message.get("revision", self._expected_web_revision))
            except (TypeError, ValueError):
                pass
            return
        if kind == "intent":
            self.post_intent(message.get("intent") or message)
            return
        if kind in {"select", "move", "resize", "reparent", "context_action"}:
            self.post_intent(message)

    def _emit(self, message: dict[str, Any]) -> None:
        if self.on_outbound is not None:
            self.on_outbound(message)
