"""Portable semantic recorder format for Agent GUI runtime sessions."""
from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any

from domain.data_contract import canonical_data_points, declared_commands

SCENARIO_SCHEMA = "agent-gui-debug-scenario-v1"
ALLOWED_ACTIONS = frozenset({
    "data", "connection", "write_confirmation", "widget_event", "key",
    "navigate", "back", "wait", "checkpoint", "command", "command_confirmation",
})


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def project_fingerprints(project: dict[str, Any]) -> dict[str, str]:
    structure: list[Any] = []
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        widget_rows = []
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            row = {"id": widget.get("id"), "type": widget.get("type"),
                   "parent": widget.get("parent"), "component": widget.get("component")}
            if widget.get("data_bindings") is not None:
                row["data_bindings"] = widget.get("data_bindings")
            widget_rows.append(row)
        structure.append({
            "page": page.get("name"),
            "widgets": widget_rows,
        })
    for component in project.get("components") or []:
        if not isinstance(component, dict):
            continue
        widget_rows = []
        for widget in component.get("widgets") or []:
            if not isinstance(widget, dict):
                continue
            row = {"id": widget.get("id"), "type": widget.get("type"), "parent": widget.get("parent")}
            if widget.get("binding") is not None:
                row["binding"] = widget.get("binding")
            widget_rows.append(row)
        row = {"component": component.get("name"), "widgets": widget_rows}
        if component.get("data_ports") is not None:
            row["data_ports"] = component.get("data_ports")
        structure.append(row)
    contract = project.get("data_contract") if isinstance(project.get("data_contract"), dict) else {}
    return {"project": _digest(structure), "data_contract": _digest(contract)}


def validate_scenario(document: Any, project: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    if not isinstance(document, dict) or document.get("schema") != SCENARIO_SCHEMA:
        return {"ok": False, "errors": ["不是受支持的 Agent GUI 调试场景"]}
    actions = document.get("actions")
    if not isinstance(actions, list):
        return {"ok": False, "errors": ["场景 actions 必须是数组"]}
    errors: list[str] = []
    page_widgets: dict[str, set[str]] = {}
    for page in project.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_name = str(page.get("name") or "")
        ids = {str(widget.get("id") or "") for widget in page.get("widgets") or [] if isinstance(widget, dict)}
        components = {str(component.get("name") or ""): component for component in project.get("components") or []
                      if isinstance(component, dict)}
        for widget in page.get("widgets") or []:
            if not isinstance(widget, dict) or str(widget.get("type") or "") != "component":
                continue
            component = components.get(str(widget.get("component") or ""))
            for child in (component or {}).get("widgets") or []:
                if isinstance(child, dict) and child.get("id"):
                    ids.add(f"{widget.get('id')}/{child.get('id')}")
        page_widgets[page_name] = ids
    point_ids = {point.point_id for point in canonical_data_points(project)}
    command_ids = {command.command_id for command in declared_commands(project)[0]}
    incompatibilities: list[dict[str, Any]] = []
    for index, action in enumerate(actions):
        if not isinstance(action, dict) or action.get("type") not in ALLOWED_ACTIONS:
            errors.append(f"动作 {index + 1} 的类型无效")
            continue
        target = action.get("target") if isinstance(action.get("target"), dict) else {}
        target_page = str(target.get("page") or action.get("page") or "")
        widget_id = str(target.get("widget_id") or "")
        instance_path = str(target.get("instance_path") or "").strip("/")
        # New recordings keep the instance path separate from the child ID;
        # accept the legacy combined spelling during the compatibility
        # window, too.
        effective_widget_id = (
            f"{instance_path}/{widget_id}"
            if instance_path and widget_id and "/" not in widget_id
            else widget_id
        )
        if target_page and target_page not in page_widgets:
            incompatibilities.append({"index": index, "kind": "page", "id": target_page})
        elif effective_widget_id and effective_widget_id not in page_widgets.get(target_page, set()):
            incompatibilities.append({"index": index, "kind": "widget", "page": target_page, "id": effective_widget_id})
        point_id = str(action.get("point") or "")
        if point_id and point_id not in point_ids:
            incompatibilities.append({"index": index, "kind": "data_point", "id": point_id})
        command_id = str(action.get("command") or "")
        if command_id and command_id not in command_ids:
            incompatibilities.append({"index": index, "kind": "command", "id": command_id})
    expected = project_fingerprints(project)
    actual = document.get("fingerprints") if isinstance(document.get("fingerprints"), dict) else {}
    mismatches = [key for key in expected if actual.get(key) != expected[key]]
    if strict and mismatches:
        errors.append("工程或数据契约已变化：" + "、".join(mismatches))
    if incompatibilities:
        errors.append("场景包含当前工程不存在的页面、控件或数据点")
    return {"ok": not errors, "errors": errors, "fingerprint_mismatches": mismatches, "incompatibilities": incompatibilities, "action_count": len(actions)}


class ScenarioRecorder:
    def __init__(self, *, max_actions: int = 10_000) -> None:
        self.max_actions = max(1, int(max_actions))
        self.state = "idle"
        self._started = 0.0
        self._elapsed_before_pause = 0.0
        self._actions: list[dict[str, Any]] = []
        self._header: dict[str, Any] = {}

    def start(self, project: dict[str, Any], *, initial_page: str) -> None:
        self.state = "recording"
        self._started = time.monotonic()
        self._elapsed_before_pause = 0.0
        self._actions = []
        self._header = {
            "schema": SCENARIO_SCHEMA,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "initial_page": str(initial_page),
            "fingerprints": project_fingerprints(project),
        }

    def pause(self) -> None:
        if self.state == "recording":
            self._elapsed_before_pause += time.monotonic() - self._started
            self.state = "paused"

    def resume(self) -> None:
        if self.state == "paused":
            self._started = time.monotonic()
            self.state = "recording"

    def stop(self) -> dict[str, Any]:
        if self.state == "recording":
            self._elapsed_before_pause += time.monotonic() - self._started
        self.state = "stopped"
        return self.document()

    def record(self, action: dict[str, Any], *, checkpoint: dict[str, Any] | None = None) -> bool:
        if self.state != "recording" or len(self._actions) >= self.max_actions:
            return False
        action_type = str(action.get("type") or "")
        if action_type not in ALLOWED_ACTIONS:
            return False
        elapsed = self._elapsed_before_pause + (time.monotonic() - self._started)
        row = copy.deepcopy(action)
        row["at_ms"] = max(0, int(round(elapsed * 1000)))
        if checkpoint is not None:
            row["checkpoint"] = copy.deepcopy(checkpoint)
        self._actions.append(row)
        return True

    def status(self) -> dict[str, Any]:
        elapsed = self._elapsed_before_pause
        if self.state == "recording":
            elapsed += time.monotonic() - self._started
        return {"state": self.state, "action_count": len(self._actions), "duration_ms": int(round(elapsed * 1000))}

    def document(self) -> dict[str, Any]:
        result = copy.deepcopy(self._header)
        result["actions"] = copy.deepcopy(self._actions)
        result["duration_ms"] = self.status()["duration_ms"]
        return result


def compare_results(expected: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any]:
    """Return the first semantic checkpoint difference across two targets."""
    left = expected.get("actions") if isinstance(expected, dict) else None
    right = actual.get("actions") if isinstance(actual, dict) else None
    if not isinstance(left, list) or not isinstance(right, list):
        return {"ok": False, "index": 0, "field": "actions", "expected": left, "actual": right}
    for index in range(max(len(left), len(right))):
        if index >= len(left) or index >= len(right):
            return {"ok": False, "index": index, "field": "action_count", "expected": len(left), "actual": len(right)}
        a = left[index].get("checkpoint") or {}
        b = right[index].get("checkpoint") or {}
        for field in sorted(set(a) | set(b)):
            if a.get(field) != b.get(field):
                return {"ok": False, "index": index, "field": field, "expected": a.get(field), "actual": b.get(field)}
    return {"ok": True}
