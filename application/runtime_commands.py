"""One-shot command channel kept separate from state-point arbitration."""
from __future__ import annotations

from dataclasses import dataclass
import copy
import math
import time
import uuid
from typing import Any

from domain.data_contract import declared_commands


@dataclass
class PendingCommand:
    request_id: str
    command_id: str
    payload: Any
    created_at: float


class RuntimeCommandSession:
    """Session-local command requests; commands are never coalesced/retried."""

    def __init__(self) -> None:
        self.session_id = uuid.uuid4().hex
        self.revision = 0
        # Request IDs must remain unique for the whole session.  The command
        # log is intentionally bounded, so deriving the ID from ``len(log)``
        # would reuse IDs as soon as old entries are evicted.
        self._next_request_id = 1
        self._commands: dict[str, Any] = {}
        self._pending: dict[str, PendingCommand] = {}
        self._log: list[dict[str, Any]] = []

    def configure(self, project: dict[str, Any], *, preserve: bool = True) -> None:
        commands, _issues = declared_commands(project)
        self._commands = {item.command_id: item for item in commands}
        if not preserve:
            self._pending.clear()
            self._log.clear()
        else:
            self._pending = {
                key: value for key, value in self._pending.items()
                if value.command_id in self._commands
            }
        self.revision += 1

    def reset(self) -> None:
        self.session_id = uuid.uuid4().hex
        self.revision += 1
        self._next_request_id = 1
        self._pending.clear()
        self._log.clear()

    def invoke(self, command_id: str, payload: Any = None) -> dict[str, Any]:
        command = self._commands.get(str(command_id))
        if command is None:
            return {"ok": False, "error": "unknown_command", "command": str(command_id)}
        if command.payload_type == "none" and payload is not None:
            return {"ok": False, "error": "payload_not_allowed", "command": command.command_id}
        try:
            finite_number = (
                isinstance(payload, (int, float))
                and not isinstance(payload, bool)
                and math.isfinite(float(payload))
            )
        except (OverflowError, TypeError, ValueError):
            finite_number = False
        valid = {
            "number": finite_number,
            "boolean": isinstance(payload, bool),
            "string": isinstance(payload, str),
            "color": (
                isinstance(payload, str)
                and len(payload) == 7
                and payload.startswith("#")
                and all(char in "0123456789abcdefABCDEF" for char in payload[1:])
            ),
        }
        if command.payload_type != "none" and not valid.get(command.payload_type, False):
            return {"ok": False, "error": "payload_type", "command": command.command_id}
        request_id = f"{self.session_id[:8]}-{self._next_request_id}"
        self._next_request_id += 1
        pending = PendingCommand(request_id, command.command_id, copy.deepcopy(payload), time.monotonic())
        if command.requires_confirmation:
            self._pending[request_id] = pending
        self.revision += 1
        self._record(
            "command_requested" if command.requires_confirmation else "command_dispatched",
            pending,
            payload=pending.payload,
        )
        return {
            "ok": True, "command": command.command_id, "command_request_id": request_id,
            "session_id": self.session_id, "pending": bool(command.requires_confirmation),
            "requires_confirmation": command.requires_confirmation,
        }

    def confirm(self, request_id: str, *, accepted: bool, result: Any = None, reason: str = "", session_id: str | None = None) -> dict[str, Any]:
        if session_id and str(session_id) != self.session_id:
            return {"ok": True, "stale": True, "old_session": True, "command_request_id": str(request_id)}
        pending = self._pending.pop(str(request_id), None)
        if pending is None:
            return {"ok": True, "stale": True, "command_request_id": str(request_id)}
        self.revision += 1
        self._record("command_confirmed" if accepted else "command_rejected", pending, result=copy.deepcopy(result), reason=str(reason or ""))
        return {"ok": True, "command": pending.command_id, "command_request_id": pending.request_id, "accepted": bool(accepted), "result": copy.deepcopy(result), "reason": str(reason or "")}

    def tick(self, *, now: float | None = None) -> list[str]:
        """Expire one-shot confirmations without retrying or coalescing them."""
        current = time.monotonic() if now is None else float(now)
        expired: list[str] = []
        for request_id, pending in list(self._pending.items()):
            command = self._commands.get(pending.command_id)
            timeout_ms = int(getattr(command, "timeout_ms", 3000) or 3000) if command else 3000
            if timeout_ms > 0 and (current - pending.created_at) * 1000.0 >= timeout_ms:
                self._pending.pop(request_id, None)
                self.revision += 1
                self._record("command_timeout", pending, reason="timeout")
                expired.append(request_id)
        return expired

    def next_timeout_delay(self, *, now: float | None = None) -> float | None:
        current = time.monotonic() if now is None else float(now)
        delays: list[float] = []
        for pending in self._pending.values():
            command = self._commands.get(pending.command_id)
            timeout_ms = int(getattr(command, "timeout_ms", 3000) or 3000) if command else 3000
            if timeout_ms > 0:
                delays.append(max(0.0, timeout_ms / 1000.0 - (current - pending.created_at)))
        return min(delays) if delays else None

    def projection(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "revision": self.revision,
            "commands": [
                {"id": item.command_id, "payload_type": item.payload_type,
                 "requires_confirmation": item.requires_confirmation, "timeout_ms": item.timeout_ms,
                 "description": item.description, "result_type": item.result_type}
                for item in self._commands.values()
            ],
            "pending": [
                {"command_request_id": item.request_id, "command": item.command_id, "payload": copy.deepcopy(item.payload)}
                for item in self._pending.values()
            ],
            "log": copy.deepcopy(self._log[-100:]),
        }

    def _record(self, event: str, pending: PendingCommand, **detail: Any) -> None:
        self._log.append({"event": event, "command": pending.command_id, "command_request_id": pending.request_id, "at": round(time.monotonic(), 6), **detail})
        del self._log[:-100]
