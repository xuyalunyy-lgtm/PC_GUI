"""Recording and replay lifecycle, independent of the editor and its UI.

The caller serializes commands. Runtime mutations stay behind explicit callbacks;
this session owns only scenario documents, replay progress and request mappings.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from application.debug_scenario import ScenarioRecorder, compare_results, validate_scenario


@dataclass(frozen=True)
class ScenarioRuntime:
    project: Callable[[], dict[str, Any]]
    current_page: Callable[[], str]
    is_running: Callable[[], bool]
    enter_run_mode: Callable[[], None]
    checkpoint: Callable[[], dict[str, Any]]
    begin_replay: Callable[[str], Any]
    restore_runtime: Callable[[Any], None]
    apply_action: Callable[[dict[str, Any], dict[str, str]], None]
    refresh: Callable[[], None]


@dataclass
class _Replay:
    document: dict[str, Any]
    backup: Any
    index: int = 0
    results: list[dict[str, Any]] = field(default_factory=list)
    difference: dict[str, Any] | None = None
    request_map: dict[str, str] = field(default_factory=dict)


class ScenarioSession:
    def __init__(self, runtime: ScenarioRuntime) -> None:
        self._runtime = runtime
        self._recorder = ScenarioRecorder()
        self._document: dict[str, Any] | None = None
        self._replay: _Replay | None = None
        self._applying_action = False

    def record(self, action: dict[str, Any]) -> None:
        if self._applying_action or not self._runtime.is_running() or self._recorder.state != "recording":
            return
        self._recorder.record(action, checkpoint=self._runtime.checkpoint())

    def status(self) -> dict[str, Any]:
        status = self._recorder.status()
        if self._document is not None and status.get("state") not in {"recording", "paused"}:
            status["action_count"] = len(self._document.get("actions") or [])
            status["duration_ms"] = int(self._document.get("duration_ms") or status.get("duration_ms") or 0)
        replay = self._replay
        status.update({
            "loaded": self._document is not None,
            "replaying": replay is not None,
            "replay_index": replay.index if replay else 0,
            "replay_total": len(replay.document.get("actions") or []) if replay else 0,
            "difference": copy.deepcopy(replay.difference) if replay else None,
        })
        return {"ok": True, **status}

    def start_recording(self) -> dict[str, Any]:
        if not self._runtime.is_running():
            self._runtime.enter_run_mode()
        self._recorder.start(self._runtime.project(), initial_page=self._runtime.current_page())
        return self.status()

    def pause_recording(self) -> dict[str, Any]:
        self._recorder.pause()
        return self.status()

    def resume_recording(self) -> dict[str, Any]:
        self._recorder.resume()
        return self.status()

    def stop_recording(self) -> dict[str, Any]:
        self._document = self._recorder.stop()
        return {**self.status(), "scenario": copy.deepcopy(self._document)}

    def export(self) -> dict[str, Any]:
        document = self._document or self._recorder.document()
        return {
            "ok": True, "filename": "debug-session.agscenario.json",
            "text": json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        }

    def import_text(self, text: str) -> dict[str, Any]:
        try:
            document = json.loads(text)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "error": f"场景 JSON 无效：{exc}"}
        checked = validate_scenario(document, self._runtime.project(), strict=True)
        if not checked.get("ok"):
            return {"ok": False, "error": "；".join(checked.get("errors") or []), **checked}
        self._document = copy.deepcopy(document)
        return {"ok": True, **checked, "scenario": copy.deepcopy(document)}

    def start_replay(self, document: dict[str, Any] | None = None) -> dict[str, Any]:
        document = document if isinstance(document, dict) else self._document
        checked = validate_scenario(document, self._runtime.project(), strict=True)
        if not checked.get("ok"):
            return {"ok": False, "error": "；".join(checked.get("errors") or []), **checked}
        if self._replay is not None:
            self.stop_replay()
        replay_document = copy.deepcopy(document)
        initial_page = str(replay_document.get("initial_page") or self._runtime.current_page())
        backup = self._runtime.begin_replay(initial_page)
        self._replay = _Replay(document=replay_document, backup=backup)
        return self.status()

    def step(self) -> dict[str, Any]:
        replay = self._replay
        if replay is None:
            return {"ok": False, "error": "没有正在重放的场景"}
        actions = replay.document.get("actions") or []
        index = replay.index
        if index >= len(actions):
            return {**self.status(), "complete": True, "results": copy.deepcopy(replay.results)}
        action = actions[index]
        self._applying_action = True
        try:
            self._runtime.apply_action(action, replay.request_map)
        finally:
            self._applying_action = False
        checkpoint = self._runtime.checkpoint()
        actual = {"index": index, "type": action.get("type"), "checkpoint": checkpoint}
        replay.results.append(actual)
        replay.index = index + 1
        expected = action.get("checkpoint")
        if isinstance(expected, dict):
            difference = compare_results({"actions": [{"checkpoint": expected}]}, {"actions": [actual]})
            if not difference.get("ok"):
                difference["index"] = index
                replay.difference = difference
                return {**self.status(), "ok": False, "difference": copy.deepcopy(difference), "stopped_on_difference": True}
        self._runtime.refresh()
        return {**self.status(), "complete": replay.index >= len(actions), "checkpoint": checkpoint}

    def continue_replay(self, max_actions: int = 10_000) -> dict[str, Any]:
        limit = max(1, min(int(max_actions), 10_000))
        result: dict[str, Any] = {"ok": True}
        for _ in range(limit):
            result = self.step()
            if not result.get("ok") or result.get("complete"):
                break
        return result

    def stop_replay(self) -> dict[str, Any]:
        replay = self._replay
        if replay is None:
            return self.status()
        report = {
            "schema": "agent-gui-debug-result-v1", "actions": copy.deepcopy(replay.results),
            "difference": copy.deepcopy(replay.difference),
        }
        self._runtime.restore_runtime(replay.backup)
        self._replay = None
        self._runtime.refresh()
        return {"ok": True, "result": report, **self.status()}
