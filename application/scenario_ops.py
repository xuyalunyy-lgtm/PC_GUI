"""Interactive scenario recording, checkpointing, and deterministic replay."""
from __future__ import annotations

import copy
from typing import Any

from application.scenario_session import ScenarioRuntime
from application.runtime_commands import RuntimeCommandSession
from application.runtime_data import RuntimeDataSession


class ScenarioOpsMixin:
    def _scenario_checkpoint(self) -> dict[str, Any]:
        spec = self._runtime_project_view(self._document.spec, mutable_page=str(self.current_page or ""))
        self._apply_runtime_data_to_project(spec)
        controls: dict[str, dict[str, Any]] = {}
        for widget in self._runtime_page_widgets(spec):
            if not isinstance(widget, dict) or not widget.get("id"):
                continue
            values = {field: copy.deepcopy(widget.get(field)) for field in self._runtime_fields() if field in widget}
            if values:
                controls[str(widget.get("id"))] = values
            if str(widget.get("type") or "") != "component":
                continue
            component = next(
                (item for item in spec.get("components") or []
                 if isinstance(item, dict) and str(item.get("name") or "") == str(widget.get("component") or "")),
                None,
            )
            for child in (component or {}).get("widgets") or []:
                if not isinstance(child, dict) or not child.get("id"):
                    continue
                child_id = f"{widget.get('id')}/{child.get('id')}"
                effective, target = self._runtime_target_widget(spec, child_id)
                if effective is None:
                    continue
                values = {field: copy.deepcopy(effective.get(field)) for field in self._runtime_fields() if field in effective}
                if values:
                    controls[child_id] = values
        points = {
            str(row.get("id")): {
                "value": copy.deepcopy(row.get("display_value")), "source": row.get("source"),
                "device_value": copy.deepcopy(row.get("data_value")),
                "user_value": copy.deepcopy(row.get("local_value")),
                "pending": bool(row.get("pending")), "failed": copy.deepcopy(row.get("failed_value")),
            }
            for row in self._runtime_data.projection().get("points") or []
        }
        return {
            "page": str(self.current_page or ""), "focus": self._run_focus_id,
            "controls": controls, "data_points": points,
        }

    def _record_scenario_action(self, action: dict[str, Any]) -> None:
        self._scenario_session.record(action)

    def _scenario_status(self) -> dict[str, Any]:
        return self._scenario_session.status()

    def _scenario_record_start(self) -> dict[str, Any]:
        return self._scenario_session.start_recording()

    def _scenario_record_pause(self) -> dict[str, Any]:
        return self._scenario_session.pause_recording()

    def _scenario_record_resume(self) -> dict[str, Any]:
        return self._scenario_session.resume_recording()

    def _scenario_record_stop(self) -> dict[str, Any]:
        return self._scenario_session.stop_recording()

    def _scenario_export(self) -> dict[str, Any]:
        return self._scenario_session.export()

    def _scenario_import(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.import_text(str(payload.get("text") or ""))

    def _scenario_replay_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.start_replay(payload.get("scenario"))

    def _begin_scenario_replay(self, initial_page: str) -> dict[str, Any]:
        # This adapter owns runtime objects; ScenarioSession keeps the snapshot
        # opaque and controls when it is restored.
        backup = {
            "runtime_data": copy.deepcopy(self._runtime_data), "page_state": copy.deepcopy(self._runtime_page_state),
            "component_state": copy.deepcopy(self._runtime_component_state),
            "runtime_commands": copy.deepcopy(self._runtime_commands),
            "page": self.current_page, "history": list(self._runtime_history), "focus": self._run_focus_id,
            "run_mode": self.run_mode,
        }
        self._runtime_data = RuntimeDataSession(write_timeout_seconds=backup["runtime_data"].write_timeout_seconds)
        self._runtime_data.configure(self._document.spec, preserve=False)
        self._runtime_commands = RuntimeCommandSession()
        self._runtime_commands.configure(self._document.spec, preserve=False)
        self._runtime_page_state = {}
        self._runtime_component_state = {}
        self._runtime_history = []
        self._run_focus_id = None
        self.run_mode = True
        self._select_page(initial_page)
        return backup

    def _restore_scenario_runtime(self, backup: dict[str, Any]) -> None:
        self._runtime_data = backup["runtime_data"]
        self._runtime_commands = backup["runtime_commands"]
        self._runtime_page_state = backup["page_state"]
        self._runtime_component_state = backup["component_state"]
        self.current_page = backup["page"]
        self._runtime_history = backup["history"]
        self._run_focus_id = backup["focus"]
        self.run_mode = backup["run_mode"]

    def _refresh_scenario_runtime(self) -> None:
        self._bump_runtime_state_revision()
        self.render_preview()

    def _apply_scenario_action(self, action: dict[str, Any], request_map: dict[str, str]) -> None:
        kind = str(action.get("type") or "")
        if kind == "data":
            self._runtime_data.receive(
                str(action.get("point") or ""), action.get("value"), sequence=action.get("sequence"),
                timestamp_ms=action.get("timestamp_ms"), quality=str(action.get("quality") or "good"),
                connected=bool(action.get("connected", True)),
                write_request_id=str(action.get("write_request_id") or "") or None,
                session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "connection":
            self._runtime_data.set_connected(str(action.get("point") or ""), bool(action.get("connected")))
        elif kind == "write_confirmation":
            write_request_id = str(action.get("write_request_id") or "")
            # Request IDs are session-local.  If the replayed widget event
            # created a new pending write, bind the recorded confirmation to
            # that live request instead of treating it as stale.
            point_row = next(
                (row for row in self._runtime_data.projection().get("points") or []
                 if str(row.get("id") or "") == str(action.get("point") or "")),
                None,
            )
            pending = point_row.get("pending") if isinstance(point_row, dict) else None
            if isinstance(pending, dict) and pending.get("write_request_id"):
                write_request_id = str(pending.get("write_request_id"))
            self._runtime_data.confirm(
                str(action.get("point") or ""), write_request_id,
                accepted=bool(action.get("accepted")), value=action.get("value"), sequence=action.get("sequence"),
                reason=str(action.get("reason") or ""), session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "command":
            result = self._runtime_commands.invoke(
                str(action.get("command") or ""), copy.deepcopy(action.get("payload"))
            )
            if result.get("ok") and action.get("command_request_id"):
                request_map[str(action.get("command_request_id"))] = str(result.get("command_request_id") or "")
            if result.get("ok") and action.get("command_request_id") and action.get("accepted") is not None:
                self._runtime_commands.confirm(
                    str(result.get("command_request_id") or ""),
                    accepted=bool(action.get("accepted")),
                    result=copy.deepcopy(action.get("result")),
                    reason=str(action.get("reason") or ""),
                )
        elif kind == "command_confirmation":
            request_id = request_map.get(
                str(action.get("command_request_id") or ""),
                str(action.get("command_request_id") or ""),
            )
            self._runtime_commands.confirm(
                str(request_id),
                accepted=bool(action.get("accepted")),
                result=copy.deepcopy(action.get("result")),
                reason=str(action.get("reason") or ""),
                session_id=str(action.get("session_id") or "") or None,
            )
        elif kind == "navigate":
            self._select_page(str(action.get("page") or ""))
        elif kind == "back":
            target = str(action.get("page") or "")
            if not target:
                target = str(
                    self._runtime_history.pop()
                    if self._runtime_history
                    else self._document.spec.get("initial_page") or ""
                )
            self._select_page(target)
        elif kind in {"widget_event", "key"}:
            target = action.get("target") if isinstance(action.get("target"), dict) else {}
            widget_id = str(target.get("widget_id") or "")
            instance_path = str(target.get("instance_path") or "").strip("/")
            # The portable scenario format stores component instance and
            # child IDs separately.  Runtime hit testing still consumes its
            # compact instance/child form, so compose it only at dispatch.
            if instance_path and widget_id and "/" not in widget_id:
                widget_id = f"{instance_path}/{widget_id}"
            if kind == "key":
                self._apply_run_key(widget_id, str(action.get("key") or ""))
            else:
                self._run_canvas_event(widget_id, str(action.get("event") or "clicked"), action.get("value"),
                                       click_source=str(action.get("click_source") or "direct"))
        elif kind == "wait":
            self._runtime_data.tick()
            self._runtime_commands.tick()

    def _scenario_replay_step(self) -> dict[str, Any]:
        return self._scenario_session.step()

    def _scenario_replay_continue(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._scenario_session.continue_replay(int(payload.get("max_actions") or 10_000))

    def _scenario_replay_stop(self) -> dict[str, Any]:
        return self._scenario_session.stop_replay()
