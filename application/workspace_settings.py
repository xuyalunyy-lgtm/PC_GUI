"""Workspace preferences, recent projects, and per-project export settings."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from application.document_lifecycle import atomic_write_text
from domain.lvgl_targets import project_target


class WorkspaceSettingsMixin:
    @staticmethod
    def _normalize_page_panel_height(value: Any, default: int = 260) -> int:
        if isinstance(value, bool):
            return default
        try:
            return max(180, min(1200, int(value)))
        except (TypeError, ValueError, OverflowError):
            return default

    def _load_workspace_settings(self) -> None:
        try:
            if not self._settings_path().is_file():
                return
            data = json.loads(self._settings_path().read_text(encoding="utf-8"))
            layout = data.get("workspace_layout") if isinstance(data, dict) else None
            if isinstance(data, dict):
                targets = data.get("firmware_targets")
                if isinstance(targets, dict):
                    self._firmware_targets = {k: v for k, v in list(targets.items())[-32:]
                                              if isinstance(v, str) and Path(v).is_absolute()}
                raw_recent = data.get("recent_projects")
                if isinstance(raw_recent, list):
                    self.recent_projects = self._normalize_recent_projects(raw_recent)
                raw_project_exports = data.get("project_exports")
                if isinstance(raw_project_exports, dict):
                    cleaned_map: dict[str, dict[str, Any]] = {}
                    for raw_key, raw_entry in list(raw_project_exports.items())[:32]:
                        if not isinstance(raw_entry, dict):
                            continue
                        folder_raw = str(raw_entry.get("folder") or "").strip()
                        entry: dict[str, Any] = {"folder": folder_raw} if folder_raw else {}
                        if raw_entry.get("board_target"):
                            entry["board_target"] = str(raw_entry["board_target"])
                        if raw_entry.get("lvgl_release"):
                            entry["lvgl_release"] = str(raw_entry["lvgl_release"])
                        if raw_entry.get("project_lvgl_release"):
                            entry["project_lvgl_release"] = str(raw_entry["project_lvgl_release"])
                        if isinstance(raw_entry.get("compile_check"), bool):
                            entry["compile_check"] = raw_entry["compile_check"]
                        if entry.get("folder") or entry.get("board_target"):
                            cleaned_map[str(raw_key).casefold()] = entry
                    self.project_export_settings = cleaned_map
            if isinstance(layout, dict):
                # v1 stored the old two-side layout directly and could leave the
                # inspector collapsed (or a 480px tree) after the v2 migration.
                # Do not carry those stale values into the canvas-first layout.
                try:
                    incoming_version = int(layout.get("layout_version", 1) or 1)
                except (TypeError, ValueError):
                    incoming_version = 1
                if incoming_version < 2:
                    migrated = dict(layout)
                    migrated.update({
                        "layout_version": 2,
                        "left_width": 240,
                        "right_width": 300,
                        "left_collapsed": False,
                        "right_collapsed": False,
                        "drawer_open": False,
                        "drawer_panel": "issues",
                        "drawer_height": 240,
                    })
                    layout = migrated
                self._workspace_layout.update({key: layout[key] for key in self._workspace_layout if key in layout})
                self._workspace_layout["theme"] = "light" if layout.get("theme") == "light" else "dark"
                self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
                    self._workspace_layout.get("page_panel_height", 260)
                )
                if not isinstance(self._workspace_layout.get("page_panel_collapsed"), bool):
                    self._workspace_layout["page_panel_collapsed"] = False
                self._workspace_layout["show_welcome"] = bool(self._workspace_layout.get("show_welcome", True))
                # Normalize values loaded from hand-edited/older settings so a
                # malformed width cannot make the inspector disappear or starve
                # the canvas.  Persist once so the next launch is deterministic.
                self._workspace_layout["left_width"] = max(200, min(360, int(self._workspace_layout.get("left_width", 240))))
                self._workspace_layout["right_width"] = max(280, min(440, int(self._workspace_layout.get("right_width", 300))))
                self._workspace_layout["layout_version"] = 2
                self._workspace_layout["right_collapsed"] = bool(self._workspace_layout.get("right_collapsed", False))
                if incoming_version < 2:
                    self._save_workspace_settings()
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    def _save_workspace_settings(self, *, report_errors: bool = False) -> None:
        self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
            self._workspace_layout.get("page_panel_height", 260)
        )
        if not isinstance(self._workspace_layout.get("page_panel_collapsed"), bool):
            self._workspace_layout["page_panel_collapsed"] = False
        self._workspace_layout["show_welcome"] = bool(self._workspace_layout.get("show_welcome", True))
        payload = {
            "workspace_layout": dict(self._workspace_layout),
            "recent_projects": list(self.recent_projects),
            "project_exports": dict(list(self.project_export_settings.items())[-32:]),
            "firmware_targets": dict(list(getattr(self, "_firmware_targets", {}).items())[-32:]),
        }
        try:
            atomic_write_text(
                self._settings_path(),
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            )
        except OSError:
            if report_errors:
                raise

    @staticmethod
    def _normalize_recent_projects(items: list[Any], *, limit: int = 10) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            text = str(item or "").strip()
            if not text:
                continue
            key = text.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(text)
            if len(result) >= limit:
                break
        return result

    def _project_export_key(self, path: Path | None = None) -> str | None:
        target = self._document_path if path is None else path
        if target is None:
            return None
        return str(Path(target).absolute()).casefold()

    @property
    def last_export_settings(self) -> dict[str, Any]:
        key = self._project_export_key()
        if key is None:
            if self._session_export_settings.get("_doc_open_rev") != self._document_open_revision:
                return {}
            entry = dict(self._session_export_settings)
        else:
            entry = dict(self.project_export_settings.get(key) or {})
        # The SDK can also change outside the editor. Opening or cancelling
        # the dialog must not mutate the persisted preferences.
        if entry.get("project_lvgl_release") and entry["project_lvgl_release"] != project_target(self._document.spec).release:
            entry.pop("lvgl_release", None)
            entry.pop("project_lvgl_release")
        return entry

    def _recent_projects_payload(self) -> list[dict[str, Any]]:
        # Avoid touching disk / disconnected network shares on every ui_state projection.
        return [{"path": raw, "name": Path(raw).name} for raw in self.recent_projects]

    def _command_open_recent(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "缺少工程路径"}
        if raw_path not in self.recent_projects:
            return {"ok": False, "error": "该文件不在最近工程中，请使用“打开”选择工程"}
        target = Path(raw_path)
        if not target.is_file():
            key = raw_path.casefold()
            self.recent_projects = [item for item in self.recent_projects if item.casefold() != key]
            self._save_workspace_settings()
            msg = f"最近工程文件不存在，已从列表移除：{raw_path}"
            self._set_status(msg)
            return {"ok": False, "severity": "error", "error": msg}
        return self._command_open_file({"path": raw_path, "discard": payload.get("discard")})

    def _record_recent_project(self, path: Path | None) -> None:
        if path is None:
            return
        resolved = str(Path(path).absolute())
        self.recent_projects = self._normalize_recent_projects([resolved, *self.recent_projects])
        self._save_workspace_settings()

    def _migrate_session_export_settings(self, path: Path | None) -> None:
        if path is None:
            return
        if self._session_export_settings.get("_doc_open_rev") != self._document_open_revision:
            return
        migrated = {k: v for k, v in self._session_export_settings.items() if k != "_doc_open_rev"}
        # A board chosen in the new-project wizard is worth keeping before any export.
        if not (migrated.get("folder") or migrated.get("board_target")):
            return
        key = self._project_export_key(path)
        if key is None:
            return
        self._session_export_settings = {}
        self.project_export_settings.pop(key, None)
        self.project_export_settings[key] = migrated
        if len(self.project_export_settings) > 32:
            oldest = next(iter(self.project_export_settings))
            self.project_export_settings.pop(oldest, None)
        self._save_workspace_settings()

    def _clear_remembered_lvgl_override(self) -> None:
        key = self._project_export_key()
        if key is None:
            if self._session_export_settings.get("_doc_open_rev") == self._document_open_revision:
                self._session_export_settings.pop("lvgl_release", None)
                self._session_export_settings.pop("project_lvgl_release", None)
            return
        entry = self.project_export_settings.get(key)
        if entry and ("lvgl_release" in entry or "project_lvgl_release" in entry):
            entry.pop("lvgl_release", None)
            entry.pop("project_lvgl_release", None)
            self._save_workspace_settings()

    def _record_export_settings(
        self,
        *,
        folder: Path,
        board_target: str | None = None,
        lvgl_release: str | None = None,
        project_lvgl_release: str | None = None,
        compile_check: bool = False,
        document_path: Path | None = None,
    ) -> None:
        resolved_folder = Path(folder).absolute()
        self.last_generated_dir = resolved_folder
        settings: dict[str, Any] = {
            "folder": str(resolved_folder),
            "compile_check": bool(compile_check),
        }
        if board_target:
            settings["board_target"] = str(board_target)
        if lvgl_release and lvgl_release != project_lvgl_release:
            settings["lvgl_release"] = str(lvgl_release)
            if project_lvgl_release:
                settings["project_lvgl_release"] = str(project_lvgl_release)
        key = self._project_export_key(document_path)
        if key is None:
            self._session_export_settings = {**settings, "_doc_open_rev": self._document_open_revision}
        else:
            self.project_export_settings.pop(key, None)
            self.project_export_settings[key] = settings
            if len(self.project_export_settings) > 32:
                oldest = next(iter(self.project_export_settings))
                self.project_export_settings.pop(oldest, None)
            self._save_workspace_settings()

    def _command_regenerate_last(self, payload: dict[str, Any]) -> dict[str, Any]:
        remembered = self.last_export_settings
        folder = str(remembered.get("folder") or "").strip()
        if not folder:
            return {"ok": False, "needs_export_dialog": True, "error": "当前工程尚未记住生成目录，请先使用“生成 LVGL 源文件”选择输出目录"}
        merged = dict(payload)
        merged["folder"] = folder
        if "board_target" not in merged and remembered.get("board_target"):
            merged["board_target"] = remembered["board_target"]
        if "lvgl_release" not in merged and remembered.get("lvgl_release"):
            merged["lvgl_release"] = remembered["lvgl_release"]
        if "compile_check" not in merged and "compile_check" in remembered:
            merged["compile_check"] = bool(remembered["compile_check"])
        return self._start_generate_async(merged)

    def _set_workspace_layout(self, payload: dict) -> None:
        layout = payload.get("workspace_layout") if isinstance(payload.get("workspace_layout"), dict) else payload
        if not isinstance(layout, dict):
            return
        if layout.get("theme") in ("dark", "light"):
            self._workspace_layout["theme"] = layout["theme"]
        if "page_panel_height" in layout:
            self._workspace_layout["page_panel_height"] = self._normalize_page_panel_height(
                layout["page_panel_height"], self._workspace_layout["page_panel_height"]
            )
        if isinstance(layout.get("page_panel_collapsed"), bool):
            self._workspace_layout["page_panel_collapsed"] = layout["page_panel_collapsed"]
        if "show_welcome" in layout:
            self._workspace_layout["show_welcome"] = bool(layout["show_welcome"])
        for key in ("left_width", "right_width", "zoom", "drawer_height", "layout_version"):
            if key in layout:
                try:
                    self._workspace_layout[key] = int(layout[key])
                except (TypeError, ValueError):
                    pass
        for key in ("left_collapsed", "right_collapsed"):
            if key in layout:
                self._workspace_layout[key] = bool(layout[key])
        if "drawer_open" in layout:
            self._workspace_layout["drawer_open"] = bool(layout["drawer_open"])
        if "drawer_panel" in layout:
            panel = str(layout["drawer_panel"] or "issues")
            self._workspace_layout["drawer_panel"] = panel if panel in {"issues", "code", "data", "dsl", "log", "i18n", "budget"} else "issues"
        if "zoom_mode" in layout:
            mode = str(layout["zoom_mode"] or "fit")
            self._workspace_layout["zoom_mode"] = mode if mode in {"fit", "manual"} else "fit"
            self._canvas_scale_mode = "fit" if self._workspace_layout["zoom_mode"] == "fit" else "manual"
        self._save_workspace_settings(report_errors=True)
