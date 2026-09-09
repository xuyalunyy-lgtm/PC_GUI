"""Session-scoped data arbitration shared by editor previews and test hosts.

The DSL describes data points and bindings, but it never stores changing device
values.  ``RuntimeDataSession`` owns those values for one editor run session so
WebView reconnects, preview rebuilds and page navigation see the same result.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import copy
import time
import uuid
from typing import Any

from data_contract import canonical_data_points


DATA_STRING_CAPACITY = 256
DEFAULT_WRITE_TIMEOUT_SECONDS = 3.0
LOG_CAPACITY = 1000


@dataclass
class PendingWrite:
    request_id: str
    value: Any
    previous_value: Any
    created_at: float
    sequence: int


@dataclass
class RuntimeDataPoint:
    point_id: str
    value_type: str
    access: str
    ownership: str
    default: Any
    data_value: Any = None
    data_sequence: int = 0
    local_value: Any = None
    local_sequence: int = 0
    pending: PendingWrite | None = None
    queued_value: Any = None
    queued_sequence: int = 0
    failed_value: Any = None
    failure_reason: str = ""
    connected: bool = True
    last_effective_sequence: int = 0


class RuntimeDataSession:
    """Mutable, non-persistent data/session state for one open project."""

    def __init__(
        self,
        *,
        write_timeout_seconds: float = DEFAULT_WRITE_TIMEOUT_SECONDS,
        string_capacity: int = DATA_STRING_CAPACITY,
        log_capacity: int = LOG_CAPACITY,
    ) -> None:
        self.write_timeout_seconds = max(0.1, float(write_timeout_seconds))
        self.string_capacity = max(2, int(string_capacity))
        self.session_id = uuid.uuid4().hex
        self.revision = 0
        self._sequence = 0
        self._points: dict[str, RuntimeDataPoint] = {}
        self._log: deque[dict[str, Any]] = deque(maxlen=max(1, int(log_capacity)))

    def reset(self) -> None:
        self.session_id = uuid.uuid4().hex
        self.revision += 1
        self._sequence = 0
        self._points.clear()
        self._log.clear()

    def configure(self, project: dict[str, Any], *, preserve: bool = True) -> None:
        """Reconcile the session with the current contract without touching DSL."""
        next_points: dict[str, RuntimeDataPoint] = {}
        changed = False
        for point in canonical_data_points(project):
            prior = self._points.get(point.point_id) if preserve else None
            compatible = prior is not None and prior.value_type == point.value_type
            state = prior if compatible else RuntimeDataPoint(
                point_id=point.point_id,
                value_type=point.value_type,
                access=point.access,
                ownership=point.ownership,
                default=copy.deepcopy(point.default),
            )
            changed = changed or not compatible
            if compatible and (
                state.access != point.access
                or state.ownership != point.ownership
                or state.default != point.default
            ):
                changed = True
            state.value_type = point.value_type
            state.access = point.access
            state.ownership = point.ownership
            state.default = copy.deepcopy(point.default)
            next_points[point.point_id] = state
        if changed or set(next_points) != set(self._points):
            self.revision += 1
        self._points = next_points

    @staticmethod
    def _is_number(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    def _coerce(self, state: RuntimeDataPoint, value: Any) -> Any:
        if state.value_type == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in {0, 1}:
                return bool(value)
            raise ValueError(f"数据点 {state.point_id} 需要布尔值")
        if state.value_type == "number":
            if not self._is_number(value):
                raise ValueError(f"数据点 {state.point_id} 需要数值")
            return float(value) if isinstance(value, float) else int(value)
        if not isinstance(value, str):
            raise ValueError(f"数据点 {state.point_id} 需要文本")
        if len(value.encode("utf-8")) >= self.string_capacity:
            raise ValueError(
                f"数据点 {state.point_id} 文本超过 {self.string_capacity - 1} 字节上限"
            )
        return value

    def _next_sequence(self, supplied: Any = None) -> int:
        """Allocate a local sequence or preserve an explicit device sequence.

        Device adapters own their point sequence.  Turning a stale supplied
        sequence into a new local one would make a late callback look newer,
        precisely the race this session is intended to prevent.
        """
        try:
            candidate = int(supplied)
        except (TypeError, ValueError):
            candidate = 0
        if candidate > 0:
            self._sequence = max(self._sequence, candidate)
            return candidate
        self._sequence += 1
        return self._sequence

    def _record(self, event: str, point_id: str, **detail: Any) -> None:
        self._log.append({
            "sequence": self._sequence,
            "at": round(time.monotonic(), 6),
            "event": event,
            "point": point_id,
            **detail,
        })

    def _state(self, point_id: str) -> RuntimeDataPoint:
        state = self._points.get(str(point_id))
        if state is None:
            raise ValueError(f"未知数据点：{point_id}")
        return state

    def _effective(self, state: RuntimeDataPoint, *, include_write_local: bool = True) -> tuple[Any, str]:
        if include_write_local and state.local_value is not None:
            if state.ownership == "ui":
                return state.local_value, "session"
            if state.ownership == "last_write_wins" and state.local_sequence >= state.data_sequence:
                return state.local_value, "session"
            if state.pending is not None:
                return state.local_value, "pending"
        if state.data_value is not None:
            return state.data_value, "data"
        return copy.deepcopy(state.default), "design"

    def receive(
        self,
        point_id: str,
        value: Any,
        *,
        sequence: Any = None,
        connected: bool = True,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Accept a device value, discarding stale callbacks deterministically."""
        state = self._state(point_id)
        value = self._coerce(state, value)
        order = self._next_sequence(sequence)
        if order < state.data_sequence:
            self._record("data_stale", state.point_id, request_id=request_id or "")
            return {"ok": True, "stale": True, "point": state.point_id}
        if request_id and state.pending and request_id == state.pending.request_id:
            # A push carrying this request id is an asynchronous acceptance.
            # Let confirm perform the ordering check before mutating the cache.
            return self.confirm(state.point_id, request_id, accepted=True, value=value, sequence=order)
        state.data_value = value
        state.data_sequence = order
        state.connected = bool(connected)
        if state.ownership == "external" and state.pending is None:
            state.local_value = None
            state.failure_reason = ""
        self.revision += 1
        self._record("data", state.point_id, value=value, connected=state.connected)
        return {"ok": True, "point": state.point_id, "sequence": order}

    def request_write(self, point_id: str, value: Any, *, sequence: Any = None) -> dict[str, Any]:
        """Start or coalesce one UI-originated write for a data point."""
        state = self._state(point_id)
        if state.access not in {"write", "read_write"}:
            raise ValueError(f"数据点 {state.point_id} 未声明为可写")
        value = self._coerce(state, value)
        order = self._next_sequence(sequence)
        if not state.connected:
            state.failed_value = value
            state.failure_reason = "设备离线，未发送写入"
            state.local_value = None
            state.local_sequence = 0
            self.revision += 1
            self._record("write_offline", state.point_id, value=value)
            return {"ok": False, "offline": True, "point": state.point_id, "value": value}
        if state.pending is not None:
            state.queued_value = value
            state.queued_sequence = order
            state.local_value = value
            state.local_sequence = order
            state.failed_value = None
            state.failure_reason = ""
            self.revision += 1
            self._record("write_queued", state.point_id, value=value, request_id=state.pending.request_id)
            return {"ok": True, "queued": True, "request_id": state.pending.request_id, "point": state.point_id}
        previous, _source = self._effective(state)
        request_id = f"{self.session_id[:8]}-{order}"
        state.pending = PendingWrite(request_id, value, copy.deepcopy(previous), time.monotonic(), order)
        state.local_value = value
        state.local_sequence = order
        state.failed_value = None
        state.failure_reason = ""
        state.last_effective_sequence = max(state.last_effective_sequence, order)
        self.revision += 1
        self._record("write_requested", state.point_id, value=value, request_id=request_id)
        return {
            "ok": True,
            "point": state.point_id,
            "request_id": request_id,
            "session_id": self.session_id,
            "sequence": order,
            "value": value,
        }

    def confirm(
        self,
        point_id: str,
        request_id: str,
        *,
        accepted: bool,
        value: Any = None,
        reason: str = "",
        sequence: Any = None,
    ) -> dict[str, Any]:
        """Apply an asynchronous device acknowledgement and launch queued work."""
        state = self._state(point_id)
        pending = state.pending
        if pending is None or str(request_id) != pending.request_id:
            self._record("ack_stale", state.point_id, request_id=str(request_id))
            return {"ok": True, "stale": True, "point": state.point_id}
        # An acknowledgement inherits the request ordering when its adapter
        # cannot provide a separate device sequence (the v1 port case).
        try:
            supplied_order = int(sequence)
        except (TypeError, ValueError):
            supplied_order = 0
        order = self._next_sequence(supplied_order or pending.sequence)
        if accepted:
            confirmed = pending.value if value is None else self._coerce(state, value)
            if order >= state.data_sequence:
                state.data_value = confirmed
                state.data_sequence = order
            else:
                # A newer telemetry value is already authoritative.  The old
                # confirmation only completes the transport request.
                self._record("ack_value_stale", state.point_id, request_id=pending.request_id)
            state.connected = True
            if state.ownership != "ui":
                state.local_value = None
            state.failed_value = None
            state.failure_reason = ""
            self._record("write_confirmed", state.point_id, value=confirmed, request_id=pending.request_id)
        else:
            state.failed_value = pending.value
            state.failure_reason = str(reason or "设备拒绝写入")
            # A rejected write is never a valid UI-owned override.  Restore
            # the previously effective value (normally the newest data value)
            # while retaining failed_value for an explicit retry.
            state.local_value = None
            state.local_sequence = 0
            self._record("write_rejected", state.point_id, value=pending.value, request_id=pending.request_id, reason=state.failure_reason)
        state.pending = None
        next_write = None
        if state.queued_value is not None:
            queued_value, queued_sequence = state.queued_value, state.queued_sequence
            state.queued_value, state.queued_sequence = None, 0
            # Clear the current overlay only long enough for request_write to
            # create a new pending record from the latest queued value.
            if state.ownership != "ui":
                state.local_value = None
            next_write = self.request_write(state.point_id, queued_value, sequence=queued_sequence)
        else:
            self.revision += 1
        return {"ok": True, "point": state.point_id, "accepted": bool(accepted), "next_write": next_write}

    def release(self, point_id: str) -> dict[str, Any]:
        """Release an explicit UI ownership override back to the latest data."""
        state = self._state(point_id)
        state.local_value = None
        state.local_sequence = 0
        state.failed_value = None
        state.failure_reason = ""
        state.pending = None
        state.queued_value = None
        state.queued_sequence = 0
        self._next_sequence()
        self.revision += 1
        self._record("override_released", state.point_id)
        return {"ok": True, "point": state.point_id}

    def reset_overrides(self) -> None:
        """Clear transient UI ownership without discarding the latest device data."""
        changed = False
        for state in self._points.values():
            if state.local_value is None and state.pending is None and state.failed_value is None:
                continue
            state.local_value = None
            state.local_sequence = 0
            state.pending = None
            state.queued_value = None
            state.queued_sequence = 0
            state.failed_value = None
            state.failure_reason = ""
            changed = True
        if changed:
            self._next_sequence()
            self.revision += 1
            self._record("session_overrides_reset", "*")

    def retry(self, point_id: str) -> dict[str, Any]:
        state = self._state(point_id)
        if state.failed_value is None:
            return {"ok": False, "error": "没有可重试的失败写入"}
        value = state.failed_value
        state.failed_value = None
        state.failure_reason = ""
        return self.request_write(state.point_id, value)

    def set_connected(self, point_id: str, connected: bool) -> dict[str, Any]:
        state = self._state(point_id)
        state.connected = bool(connected)
        self._next_sequence()
        self.revision += 1
        self._record("connected" if state.connected else "disconnected", state.point_id)
        return {"ok": True, "point": state.point_id, "connected": state.connected}

    def tick(self, *, now: float | None = None) -> list[str]:
        current = time.monotonic() if now is None else float(now)
        expired: list[str] = []
        for state in self._points.values():
            pending = state.pending
            if pending is None or current - pending.created_at < self.write_timeout_seconds:
                continue
            self.confirm(state.point_id, pending.request_id, accepted=False, reason="等待设备确认超时")
            expired.append(state.point_id)
        return expired

    def value_for(self, point_id: str, mode: str) -> tuple[bool, Any, str]:
        """Return the visible value for a binding without exposing mutable state."""
        state = self._points.get(str(point_id))
        if state is None:
            return False, None, "unknown"
        if mode == "write" and state.local_value is None:
            return False, None, "design"
        value, source = self._effective(state)
        return value is not None, copy.deepcopy(value), source

    def projection(self) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for state in self._points.values():
            visible, source = self._effective(state)
            rows.append({
                "id": state.point_id,
                "type": state.value_type,
                "access": state.access,
                "ownership": state.ownership,
                "connected": state.connected,
                "default_value": copy.deepcopy(state.default),
                "display_value": copy.deepcopy(visible),
                "data_value": copy.deepcopy(state.data_value),
                "data_sequence": state.data_sequence,
                "local_value": copy.deepcopy(state.local_value),
                "local_sequence": state.local_sequence,
                "source": source,
                "pending": {
                    "request_id": state.pending.request_id,
                    "value": copy.deepcopy(state.pending.value),
                    "sequence": state.pending.sequence,
                } if state.pending else None,
                "queued_value": copy.deepcopy(state.queued_value),
                "failed_value": copy.deepcopy(state.failed_value),
                "failure_reason": state.failure_reason,
                "has_ui_override": state.local_value is not None and state.ownership == "ui",
            })
        return {
            "session_id": self.session_id,
            "revision": self.revision,
            "write_timeout_ms": int(round(self.write_timeout_seconds * 1000)),
            "points": rows,
            "log": list(self._log),
        }
