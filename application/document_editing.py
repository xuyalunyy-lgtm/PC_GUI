"""Document mutations: pages, components scope, widget CRUD, templates, themes, and undo/redo."""
from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, NamedTuple

from application.component_locations import ComponentLocations
from application.document_lifecycle import canonical_dsl_text
from application.dsl_patch import diff_docs
from application.dummy_ui import DummyStatus
from application.project_diagnostics import diagnose_project
from application.editor_core import (
    LANGUAGE_PAIRS,
    PAGE_PARENT_LABEL,
    PLACEHOLDER_IMAGE_NAME,
    WIDGET_TYPE_LABELS,
    localized_text,
)
from application.project_changes import apply_change, plan_prevalidated_change
from domain.generation import resolve_generation_target
from domain.lvgl_targets import project_target
from domain.lvgl_themes import (
    active_theme_id,
    apply_custom_theme_to_spec,
    apply_theme_to_spec,
    build_custom_theme_preset,
    export_theme_document,
    parse_theme_document,
    toggle_theme_polarity,
    apply_theme_to_widget,
    build_composite_template,
    get_theme_preset,
)
from domain.presentation import color_ref
from domain.project import (
    CONTAINER_TYPES,
    descendant_ids,
    locked_widget_holder,
    is_project_spec,
    link_keyboard_and_textarea,
    normalize_project,
    validate_spec,
    widget_abs_xy,
    widget_parent_id,
    widgets_by_id,
)
from domain.widget_content import DEFAULT_SAMPLES, DEFAULT_TABLE
from infrastructure.project_assets import normalize_asset_name


class _EditSnapshot(NamedTuple):
    spec: dict
    page: str
    scope: dict | None
    ids: tuple[str, ...]
    primary: str | None
    image: str | None


class DocumentEditingMixin:
    def _nest_parent_id(self, spec: dict) -> str | None:
        selected = self._selected_widget_dict(spec)
        if not selected:
            return None
        if selected.get("type") in CONTAINER_TYPES:
            return str(selected.get("id"))
        parent = widget_parent_id(selected)
        if not parent:
            return None
        host = widgets_by_id(self._active_widgets(spec)).get(parent)
        if host and host.get("type") in CONTAINER_TYPES:
            return parent
        return None

    def _place_asset_for(self, widget_type: str, asset: str | None = None) -> str | None:
        if widget_type == "image":
            return asset or PLACEHOLDER_IMAGE_NAME
        return asset

    def _component_name_for(self, spec: dict, component: str | None = None) -> str:
        if component:
            return str(component)
        names = [str(item.get("name") or "") for item in spec.get("components") or [] if item.get("name")]
        if not names:
            raise ValueError("请先在工程 DSL 的 components 中定义组件，再添加组件实例")
        return names[0]

    def _log(self, message: str, level: int = logging.INFO) -> None:
        self.logger.log(level, message)
        self.log_view.configure(state="normal")
        self.log_view.insert("end", message + "\n")
        self.log_view.configure(state="disabled")

    def log(self, message: str, level: int = logging.INFO) -> None:
        self._log(message, level)

    def _definition_locations(self) -> ComponentLocations:
        cached = getattr(self, "_definition_location_cache", None)
        if cached is None or cached[0] is not self._edit_scope:
            index = ComponentLocations(self._document.spec, self._edit_scope["name"])
            self._definition_location_cache = self._edit_scope, index
            return index
        return cached[1]

    def _component_locations(self, payload: dict[str, Any]) -> dict[str, Any]:
        if (not self._edit_scope or self.run_mode
                or payload.get("definition") != self._edit_scope.get("name")
                or payload.get("revision") != self._document.revision
                or payload.get("document_open_revision") != self._document_open_revision):
            return {"ok": False, "error": "工程或组件已变化，请重新展开引用位置。"}
        return self._definition_locations().batch(int(payload.get("offset", 0)))

    def _command_focus_issue(self, payload: dict[str, Any]) -> dict[str, Any]:
        page_id = str(payload.get("page_id") or "")
        widget_id = str(payload.get("widget_id") or "")
        prop = str(payload.get("property") or "")
        if "definition" in payload:
            result = self._component_locations(payload)
            if not result["ok"]:
                return result
            rows = result["rows"]
            if not rows or rows[0] != {"page": page_id, "widget": widget_id, "path": payload.get("path")}:
                return {"ok": False, "error": "实例位置已变化，请重新展开引用位置。"}
        if page_id.startswith("component:"):
            name = page_id.split(":", 1)[1]
            self._enter_component_definition(name)
        elif page_id:
            if self._edit_scope:
                self.exit_edit_scope()
            self._select_page(page_id)
        if widget_id:
            self._select_ids([widget_id])
        if "definition" in payload:
            self._set_status("已定位 " + " › ".join([page_id, *payload["path"]]))
        focus_property = prop
        if prop in {"events", "event"} or prop.startswith("events."):
            focus_property = "event_action"
        elif prop in {"page", "event_page"}:
            focus_property = "event_page"
        elif prop in {"target", "event_target"}:
            focus_property = "event_target"
        return {
            "ok": True,
            "page_id": page_id,
            "widget_id": widget_id,
            "property": prop,
            "focus_property": focus_property,
        }

    def _enter_component_definition(self, component_name: str) -> None:
        """按组件定义名进入编辑作用域（问题定位用，可不依赖当前选中实例）。"""
        name = str(component_name or "")
        spec = self._document.spec
        if not name or not any(
            isinstance(item, dict) and str(item.get("name") or "") == name
            for item in (spec.get("components") or [])
        ):
            self._set_status(f"未找到组件定义: {name or '?'}")
            return
        instance_id = ""
        for page in spec.get("pages") or []:
            if str(page.get("name") or "") != str(self.current_page or ""):
                continue
            for widget in page.get("widgets") or []:
                if (
                    isinstance(widget, dict)
                    and widget.get("type") == "component"
                    and str(widget.get("component") or "") == name
                ):
                    instance_id = str(widget.get("id") or "")
                    break
            if instance_id:
                break
        self._end_edit_group()
        self._edit_scope = {
            "kind": "component",
            "name": name,
            "instance_id": instance_id,
            "label": f"组件 {name}" + (f"（实例 {instance_id}）" if instance_id else ""),
        }
        self.selected_ids = []
        self.selected_widget = None
        self._show_definition_impact()
        self.render_preview()

    def _show_definition_impact(self) -> None:
        usage = self._definition_locations().summary
        self._set_status(f"正在编辑组件定义 {usage['definition']}，修改将影响 "
                         f"{usage['page_count']} 个页面的 {usage['instance_count']} 个实例")

    def _schedule_auto_preview(self) -> None:
        # 编辑路径会调用此方法；未保存标记以内容基线为准，但调度本身表示有待提交编辑。
        self._set_dirty(True)
        self._preview_job = object()

    def _choose_language(self, language: str) -> None:
        self.language_var.set(language)
        self._set_language()

    def _set_language(self) -> None:
        language = str(self.language_var.get())
        if language == "English":
            self.mode_combo.configure(values=("Design", "Run"))
            self.mode_var.set("Run" if self.run_mode else "Design")
        else:
            self.mode_combo.configure(values=("设计模式", "运行模式"))
            self.mode_var.set("运行模式" if self.run_mode else "设计模式")
        self._set_status(localized_text("就绪", language))

    def _walk_widgets(self, _root: object) -> list:
        open_btn = DummyStatus()
        open_btn.configure(text=localized_text("打开", str(self.language_var.get())))
        save_btn = DummyStatus()
        save_btn.configure(text=localized_text("保存 DSL", str(self.language_var.get())))
        return [open_btn, save_btn, self.status, self.chrome_summary, self.widget_list_hint]

    def _project_page(self, project: dict) -> dict:
        if not is_project_spec(project):
            return project
        pages = project.get("pages") or []
        page = next((item for item in pages if item.get("name") == self.current_page), None)
        if page is None:
            page = pages[0] if pages else {"name": "main", "widgets": []}
            self.current_page = page.get("name")
        return {
            "page": f"page_{page['name']}",
            "framework": "lvgl",
            "lvgl_version": project["lvgl_version"],
            "screen": copy.deepcopy(project["screen"]),
            "components": copy.deepcopy(project.get("components", [])),
            "widgets": page.get("widgets", []),
        }

    def _active_widgets(self, spec: dict) -> list:
        # ui_state/build-preview repeatedly asks for the active page. Avoid
        # rebuilding page projections and component copies on every field.
        if spec is self._document.spec:
            scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
            scope_key = str(scope.get("name") or "") if scope and scope.get("kind") == "component" else ""
            key = (int(self._document.revision), str(self.current_page), scope_key, id(spec))
            if getattr(self, "_active_widget_cache_key", None) == key:
                return getattr(self, "_active_widget_cache", [])
            if scope_key:
                widgets = []
                for component in spec.get("components") or []:
                    if isinstance(component, dict) and str(component.get("name") or "") == scope_key:
                        widgets = list(component.get("widgets") or [])
                        break
            else:
                pages = spec.get("pages") or []
                page = next((item for item in pages if item.get("name") == self.current_page), None)
                if page is None and pages:
                    page = pages[0]
                widgets = list((page or {}).get("widgets") or [])
            self._active_widget_cache_key = key
            self._active_widget_cache = widgets
            self._active_widget_indices = {str(w["id"]): i for i, w in enumerate(widgets) if w.get("id")}
            self._active_widget_by_id = {wid: widgets[i] for wid, i in self._active_widget_indices.items()}
            self._active_parent_ids = {str(parent) for w in widgets if (parent := widget_parent_id(w))}
            self._active_container_ids = tuple(wid for wid, w in self._active_widget_by_id.items()
                                               if w.get("type") in CONTAINER_TYPES)
            return widgets
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component in spec.get("components") or []:
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    # This is a detached edit candidate. Structural edits must
                    # update its real collection, just as they do on a page.
                    return component.get("widgets", [])
            return []
        return self._project_page(spec).get("widgets", [])

    def _advance_widget_index(self, previous: dict, indices: list[int]) -> None:
        """Carry the active collection's topology across a non-structural COW commit."""
        key = self._active_widget_cache_key
        self._active_widget_cache_key = None
        if not indices or not key or key[3] != id(previous) or key[0] + 1 != self._document.revision:
            return
        current = self._document.spec
        path = self._active_collection_path(current)
        if path is None:
            return
        bucket, slot, _ = path
        widgets = current[bucket][slot]["widgets"]
        old = self._active_widget_cache
        if len(widgets) != len(old):
            return
        changed = {}
        for i in indices:
            if not 0 <= i < len(old) or old[i].get("id") != widgets[i].get("id"):
                return
            if old[i].get("type") != widgets[i].get("type") or widget_parent_id(old[i]) != widget_parent_id(widgets[i]):
                return
            changed[str(widgets[i]["id"])] = widgets[i]
        # Keep the old list immutable: the UI row cache uses list identity.
        self._active_widget_cache = list(widgets)
        self._active_widget_by_id = self._active_widget_by_id | changed
        self._active_widget_cache_key = (self._document.revision, *key[1:3], id(current))

    def _write_project_page_widgets(self, spec: dict, widgets: list) -> None:
        scope = self._edit_scope if isinstance(self._edit_scope, dict) else None
        if scope and scope.get("kind") == "component":
            name = str(scope.get("name") or "")
            for component in spec.get("components") or []:
                if isinstance(component, dict) and str(component.get("name") or "") == name:
                    component["widgets"] = widgets
                    return
            raise ValueError(f"未找到组件定义: {name}")
        if is_project_spec(spec):
            for page in spec.get("pages", []):
                if page.get("name") == self.current_page:
                    page["widgets"] = widgets
                    return
        spec["widgets"] = widgets

    def enter_component_scope(self, instance_id: str | None = None) -> None:
        if self.run_mode:
            return
        spec = self.read_spec()
        widget_id = str(instance_id or self.selected_widget or "")
        widget = next((item for item in self._active_widgets(spec) if item.get("id") == widget_id), None)
        if not widget or widget.get("type") != "component":
            raise ValueError("请先选中组件实例，再双击进入定义编辑")
        name = str(widget.get("component") or "")
        if not name:
            raise ValueError("组件实例缺少 component 名称")
        if not any(str(item.get("name") or "") == name for item in (spec.get("components") or []) if isinstance(item, dict)):
            raise ValueError(f"未找到组件定义: {name}")
        # Nested definitions still return to the actual instance on the page.
        root_instance = (self._edit_scope or {}).get("instance_id", widget_id)
        self._end_edit_group()
        self._edit_scope = {
            "kind": "component",
            "name": name,
            "instance_id": root_instance,
            "label": f"组件 {name}（实例 {widget_id}）",
        }
        self.selected_ids = []
        self.selected_widget = None
        self._show_definition_impact()
        self.render_preview()

    def exit_edit_scope(self) -> bool:
        if not self._edit_scope:
            return False
        instance_id = str(self._edit_scope.get("instance_id") or "")
        self._end_edit_group()
        self._edit_scope = None
        self._definition_location_cache = None
        self.selected_ids = [instance_id] if instance_id else []
        self.selected_widget = instance_id or None
        self._set_status("已退出组件定义编辑")
        self.render_preview()
        return True

    def read_spec(self) -> dict:
        spec = copy.deepcopy(self._document.spec)
        spec["framework"] = "lvgl"
        spec.pop("qt_version", None)
        if not isinstance(spec.get("screen"), dict):
            w, h = self._screen_size(self._document.spec)
            spec["screen"] = {"width": w, "height": h}
        validate_spec(spec)
        return spec

    @staticmethod
    def _derive_change_set(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
        """Describe the smallest affected scopes for diagnostics/preview.

        The editor still accepts whole-spec mutations from legacy Tk handlers;
        this adapter turns those mutations into a compact ChangeSet so newer
        workers can avoid treating a one-field edit as a project-wide change.
        Unknown top-level changes remain conservative and are marked structural.
        """
        hot_fields = {
            "x", "y", "width", "height", "text", "value", "min_value", "max_value",
            "checked", "visible", "locked", "bg_color", "text_color", "border_color",
            "border_width", "radius", "opa", "font_size", "font_family", "pad_all",
            "external_control",
        }
        pages: set[str] = set()
        widget_ids: set[str] = set()
        kinds: set[str] = set()
        structural = False
        data_changed = False

        def compare_scope(scope_name: str, old_items: Any, new_items: Any, *, component: bool = False) -> None:
            nonlocal structural, data_changed
            old_order = [str(item.get("name")) for item in (old_items or []) if isinstance(item, dict) and item.get("name") is not None]
            new_order = [str(item.get("name")) for item in (new_items or []) if isinstance(item, dict) and item.get("name") is not None]
            if old_order != new_order:
                structural = True
                kinds.add("structure")
            old_map = {
                str(item.get("name")): item
                for item in (old_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            } if component else {
                str(item.get("name")): item
                for item in (old_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            }
            new_map = {
                str(item.get("name")): item
                for item in (new_items or [])
                if isinstance(item, dict) and item.get("name") is not None
            }
            for name in set(old_map) | set(new_map):
                old_scope = old_map.get(name)
                new_scope = new_map.get(name)
                scope_id = f"component:{name}" if component else name
                if old_scope == new_scope:
                    continue
                pages.add(scope_id)
                old_widgets = (old_scope or {}).get("widgets") or []
                new_widgets = (new_scope or {}).get("widgets") or []
                old_by_id = {str(w.get("id")): w for w in old_widgets if isinstance(w, dict) and w.get("id")}
                new_by_id = {str(w.get("id")): w for w in new_widgets if isinstance(w, dict) and w.get("id")}
                if (list(old_by_id) != list(new_by_id)
                        or {k: v for k, v in (old_scope or {}).items() if k != "widgets"}
                        != {k: v for k, v in (new_scope or {}).items() if k != "widgets"}):
                    structural = True
                    kinds.add("structure")
                for wid in set(old_by_id) | set(new_by_id):
                    left, right = old_by_id.get(wid), new_by_id.get(wid)
                    if left == right:
                        continue
                    widget_ids.add(wid)
                    if left is None or right is None:
                        structural = True
                        kinds.add("structure")
                        continue
                    changed = set(left) | set(right)
                    changed_fields = {key for key in changed if left.get(key) != right.get(key)}
                    # style values are exposed as flat Inspector fields.
                    if "style" in changed_fields:
                        old_style = left.get("style") if isinstance(left.get("style"), dict) else {}
                        new_style = right.get("style") if isinstance(right.get("style"), dict) else {}
                        changed_fields.discard("style")
                        changed_fields.update({key for key in set(old_style) | set(new_style) if old_style.get(key) != new_style.get(key)})
                    if "external_control" in changed_fields or "binding" in changed_fields or "data_bindings" in changed_fields:
                        data_changed = True
                    if changed_fields and changed_fields.issubset(hot_fields):
                        kinds.add("hot")
                    else:
                        structural = True
                        kinds.add("structure")
            if set(old_map) != set(new_map):
                structural = True
                kinds.add("structure")

        compare_scope("pages", before.get("pages"), after.get("pages"))
        compare_scope("components", before.get("components"), after.get("components"), component=True)
        ignored = {"pages", "components"}
        if any(before.get(key) != after.get(key) for key in set(before) | set(after) if key not in ignored):
            # Screen and generator changes affect the active scene/diagnostics;
            # keep the normal structural path for correctness.
            structural = True
            kinds.add("structure")
        if not kinds:
            kinds.add("hot")
        return {
            "kinds": sorted(kinds),
            "pages": sorted(pages),
            "widget_ids": sorted(widget_ids),
            "hot": kinds == {"hot"},
            "structural": structural,
            "data_changed": data_changed or structural,
        }

    def _write_spec_to_editor(
        self,
        spec: dict,
        *,
        mark_dirty: bool = True,
        change_set: dict[str, Any] | None = None,
        sync_editor: bool | None = None,
    ) -> None:
        before = self._document.spec
        spec = {**spec, "framework": "lvgl"}
        resolve_generation_target(spec)
        spec.pop("qt_version", None)
        self._last_change_set = dict(change_set or self._derive_change_set(before, spec))
        proposal = plan_prevalidated_change(self._document, diff_docs(before, spec))
        self._last_transaction = apply_change(self._document, proposal, change_set=self._last_change_set)
        if self._edit_scope and self._last_change_set.get("structural", True):
            self._definition_location_cache = None
        spec = self._document.spec
        self.target_version_var.set(f"LVGL {project_target(spec).release}")
        # Reconcile contract edits while retaining valid live data.  Removed
        # points and type changes are discarded by the session; its values are
        # never written back to the immutable document.
        needs_data_reconfigure = (
            bool(self._last_change_set.get("structural", True))
            or bool(self._last_change_set.get("data_changed", True))
            or before.get("data_contract") != spec.get("data_contract")
            or before.get("model") != spec.get("model")
        )
        if needs_data_reconfigure:
            self._runtime_data.configure(spec, preserve=True)
            self._runtime_commands.configure(spec, preserve=True)
            self._runtime_data.set_active_page(spec, str(self.current_page or ""))
            self._prune_runtime_page_state_for_bindings(spec)
        elif self._ui_contract_cache is not None and self._ui_contract_cache[0] is before:
            self._ui_contract_cache = spec, self._ui_contract_cache[1]
        self._invalidate_runtime_page_state(before, spec)
        self._sync_screen_state(spec)
        if hasattr(self.editor, "invalidate"):
            self.editor.invalidate()
        elif sync_editor:
            canonical_text = canonical_dsl_text(spec)
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", canonical_text)
        if mark_dirty:
            if sync_editor is True or self._last_transaction is None:
                self._cached_spec_fingerprint = None
                self._refresh_dirty_from_baseline()
            else:
                # Avoid pretty-printing the whole project on every edit.
                self._dirty = True
                self._schedule_recovery_draft()
        else:
            self._capture_save_baseline(path=self._document_path)

    def _snapshot(self) -> _EditSnapshot:
        # ProjectDocument revisions are immutable after publication: edit
        # paths operate on a copy before replacing the root.  Keep the root
        # reference in history so a one-field edit does not clone a 2,000
        # widget project.
        # Widget IDs are only unique within a page or a component definition.
        # Keep their owner and the primary selection together across history.
        return _EditSnapshot(self._document.spec, self.current_page,
                             dict(self._edit_scope) if self._edit_scope else None,
                             tuple(self.selected_ids), self.selected_widget, self.selected_image_widget)

    def _restore_snapshot(self, snapshot: _EditSnapshot) -> None:
        self._history_suspended = True
        try:
            spec, page, scope, ids, primary, image = snapshot
            # project_id is the document's identity, not undoable content: an
            # undo after Save As must not hand the copy its original's ID back.
            current_id = str(self._document.spec.get("project_id") or "").strip()
            if current_id and isinstance(spec, dict) and spec.get("project_id") != current_id:
                spec = {**spec, "project_id": current_id}
            if self.current_page != page or self._edit_scope != scope:
                self._run_epoch += 1
                self._bump_runtime_state_revision()
            self.current_page = page
            self._edit_scope = scope
            self._definition_location_cache = None
            self.selected_ids = list(ids)
            self.selected_widget = primary
            self.selected_image_widget = image
            self._sync_screen_state(spec)
            self._write_spec_to_editor(spec, sync_editor=True)
            self._runtime_data.set_active_page(self._document.spec, str(page or ""))
            self.render_preview(spec)
        finally:
            self._history_suspended = False

    def _end_edit_group(self) -> None:
        """A target change ends the gesture even when the user switches back."""
        self._nudge_group = None
        self._property_interaction_id = ""
        self._ai_draft = None

    def _push_history(self, snapshot: _EditSnapshot | None = None) -> None:
        if not self._history_suspended:
            self._end_edit_group()
            self._history.append(snapshot if snapshot is not None else self._snapshot())
            self._history = self._history[-50:]
            self._redo_history.clear()

    def _undo_edit(self, event: Any | None = None) -> str | dict[str, Any] | None:
        if event is not None and getattr(event, "widget", None) is self.editor:
            return "break"
        if not self._history:
            return {"ok": True, "skipped": True}
        self._end_edit_group()
        self._redo_history.append(self._snapshot())
        self._restore_snapshot(self._history.pop())
        self._set_status("已撤销操作")
        # A keyboard binding needs Tk's ``break`` sentinel, but the WebView2
        # command protocol needs a request-id-bearing object. Returning the
        # latter here lets commandAsync resolve instead of waiting forever.
        return {"ok": True}

    def _redo_edit(self) -> str | dict[str, Any] | None:
        if not self._redo_history:
            return {"ok": True, "skipped": True}
        self._end_edit_group()
        self._history.append(self._snapshot())
        self._restore_snapshot(self._redo_history.pop())
        self._set_status("已重做操作")
        return {"ok": True}

    def create_page_template(self, template: str) -> None:
        templates = {
            "home": [("title", "label", "主页", 16, 12, 180, 28), ("settings", "button", "设置", 16, 52, 120, 36)],
            "settings": [("title", "label", "设置", 16, 12, 180, 28), ("back", "button", "返回", 16, 52, 120, 36)],
            "list": [("title", "label", "列表", 16, 12, 180, 28), ("list_panel", "container", "", 16, 50, 240, 130)],
            "dialog": [("dialog", "container", "", 30, 40, 240, 140)],
        }
        if template not in templates:
            return

        def action(project):
            names = {page["name"] for page in project["pages"]}
            name, index = template, 2
            while name in names:
                name = f"{template}_{index}"
                index += 1
            widgets = []
            for wid, typ, text, x, y, width, height in templates[template]:
                item = {"id": wid, "type": typ, "x": x, "y": y, "width": width, "height": height}
                if text:
                    item["text"] = text
                widgets.append(item)
            project["pages"].append({"name": name, "widgets": widgets})
            self.current_page = name

        self._page_mutation(action)

    def _page_mutation(self, action) -> None:  # noqa: ANN001
        # Page management is a design-time document change.  It must start
        # from an owned copy, never the copy-on-write view used by Run mode.
        project = normalize_project(self.read_spec())
        snapshot = self._snapshot()
        # Page actions also change navigation. A rejected rename/delete must
        # leave the existing redo branch and selection intact.
        old_history, old_state = self._runtime_history, self._runtime_component_state
        try:
            action(project)
            validate_spec(project)
        except Exception:
            self.current_page = snapshot.page
            self.selected_ids = list(snapshot.ids)
            self.selected_widget = snapshot.primary
            self._runtime_history, self._runtime_component_state = old_history, old_state
            raise
        if project == self._document.spec:
            return
        self._push_history(snapshot)
        if self.current_page != snapshot.page:
            self._edit_scope = None
            self._definition_location_cache = None
            self.selected_ids = []
            self.selected_widget = None
            self.selected_image_widget = None
        self._write_spec_to_editor(project)
        self.render_preview(project)

    def _new_page(self) -> None:
        def action(project):
            names = {page["name"] for page in project["pages"]}
            name = "page_2"
            index = 2
            while name in names:
                index += 1
                name = f"page_{index}"
            project["pages"].append({"name": name, "widgets": []})
            self.current_page = name
        self._page_mutation(action)

    def _duplicate_page(self, page: str = "") -> None:
        source_name = str(page or self.current_page or "")
        if not source_name:
            return
        created_name = ""

        def action(project):
            nonlocal created_name
            pages = project.get("pages") or []
            src_idx = next((idx for idx, item in enumerate(pages) if item.get("name") == source_name), None)
            if src_idx is None:
                raise ValueError(f"未找到页面：{source_name}")
            existing = {item.get("name") for item in pages}
            base = f"{source_name}_copy"
            candidate = base
            suffix = 2
            while candidate in existing:
                candidate = f"{base}{suffix}"
                suffix += 1
            cloned = copy.deepcopy(pages[src_idx])
            cloned["name"] = candidate
            pages.insert(src_idx + 1, cloned)
            self.current_page = candidate
            created_name = candidate

        self._page_mutation(action)
        if created_name:
            self._set_status(f"已复制页面：{source_name} → {created_name}")

    def _subtree_indices(self, widgets: list[dict], root_id: str) -> list[int]:
        """Return indices of root_id and all its descendants in list order."""
        by_parent: dict[str, list[str]] = {}
        for item in widgets:
            pid = widget_parent_id(item)
            if pid:
                by_parent.setdefault(pid, []).append(str(item.get("id") or ""))
        subtree_ids: set[str] = {root_id}
        stack = [root_id]
        while stack:
            cur = stack.pop()
            for child_id in by_parent.get(cur, ()):
                if child_id not in subtree_ids:
                    subtree_ids.add(child_id)
                    stack.append(child_id)
        return [idx for idx, item in enumerate(widgets) if str(item.get("id") or "") in subtree_ids]

    def _reparent_widget(
        self,
        widget_id: str,
        new_parent: str | None = None,
        *,
        before_id: str | None = None,
        after_id: str | None = None,
    ) -> dict:
        if self.run_mode:
            raise ValueError("运行模式为只读，请切换到设计模式")
        wid = str(widget_id or "").strip()
        if not wid:
            raise ValueError("缺少控件 ID")
        target_parent = str(new_parent or "").strip() or None
        before = str(before_id or "").strip() or None
        after = str(after_id or "").strip() or None
        if before == wid:
            before = None
        if after == wid:
            after = None

        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        if wid not in by_id:
            raise ValueError(f"未找到控件：{wid}")
        holder = locked_widget_holder(wid, by_id)
        if holder is not None:
            raise ValueError(f"{wid} 已锁定，请先解锁再移动" if holder == wid
                             else f"{wid} 位于已锁定的 {holder} 中，请先解锁")
        subtree_idx = self._subtree_indices(widgets, wid)
        subtree_ids = {str(widgets[i].get("id") or "") for i in subtree_idx}
        if target_parent is not None:
            if target_parent not in by_id:
                raise ValueError(f"目标父容器不存在：{target_parent}")
            if target_parent in subtree_ids:
                raise ValueError("不能将容器移入自身或其子控件中")
            if str(by_id[target_parent].get("type") or "") not in CONTAINER_TYPES:
                raise ValueError(f"目标控件 {target_parent} 不是容器")
        if before and before in subtree_ids:
            raise ValueError("不能将控件排序到自身子树内")
        if after and after in subtree_ids:
            raise ValueError("不能将控件排序到自身子树内")

        self._push_history()
        # Compute absolute position before parent change so visual position stays stable.
        abs_x, abs_y = widget_abs_xy(by_id[wid], widgets, self._geometry_screen())
        old_parent = widget_parent_id(by_id[wid])
        if target_parent != old_parent:
            if target_parent:
                px, py = widget_abs_xy(by_id[target_parent], widgets, self._geometry_screen())
                new_x, new_y = int(round(abs_x - px)), int(round(abs_y - py))
            else:
                new_x, new_y = int(round(abs_x)), int(round(abs_y))
            by_id[wid]["x"] = new_x
            by_id[wid]["y"] = new_y
            if target_parent:
                by_id[wid]["parent"] = target_parent
            else:
                by_id[wid].pop("parent", None)

        block = [widgets[i] for i in subtree_idx]
        remaining = [item for idx, item in enumerate(widgets) if idx not in set(subtree_idx)]

        insert_at = len(remaining)
        if before:
            pos = next((i for i, item in enumerate(remaining) if str(item.get("id") or "") == before), None)
            if pos is not None:
                insert_at = pos
        elif after:
            after_sub = self._subtree_indices(remaining, after)
            if after_sub:
                insert_at = after_sub[-1] + 1
        elif target_parent:
            parent_sub = self._subtree_indices(remaining, target_parent)
            if parent_sub:
                insert_at = parent_sub[-1] + 1

        # Guarantee parent always precedes its children for valid C creation order.
        if target_parent:
            parent_idx = next((i for i, item in enumerate(remaining) if str(item.get("id") or "") == target_parent), -1)
            if insert_at <= parent_idx:
                insert_at = parent_idx + 1

        widgets[:] = remaining[:insert_at] + block + remaining[insert_at:]
        self._write_spec_to_editor(spec)
        self.selected_ids = [wid]
        self.render_preview(spec)
        if target_parent != old_parent:
            dest_label = target_parent or "页面根"
            self._set_status(f"已将 {wid} 移入 {dest_label}")
        else:
            self._set_status(f"已调整 {wid} 层级顺序")
        return {"ok": True, "id": wid, "parent": target_parent}

    def _reorder_widget(self, widget_id: str, direction: str) -> dict:
        if self.run_mode:
            raise ValueError("运行模式为只读，请切换到设计模式")
        wid = str(widget_id or "").strip()
        mode = str(direction or "forward").strip().lower()
        if mode not in {"front", "back", "forward", "backward"}:
            raise ValueError(f"不支持的层级方向：{mode}")
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        if wid not in by_id:
            raise ValueError(f"未找到控件：{wid}")
        parent = widget_parent_id(by_id[wid])
        parent_type = str(((by_id.get(parent) or {}).get("layout") or {}).get("type") or "absolute")
        if parent_type in {"flex", "grid"}:
            # In a Flex/Grid container the sibling order is the layout order, so
            # "bring to front" would silently move the control to the end of the row.
            raise ValueError("Flex/Grid 容器按顺序排列子控件，调整层级会改变它们的位置；请在控件树中拖动来调整顺序")
        siblings = [str(item.get("id") or "") for item in widgets if widget_parent_id(item) == parent]
        if wid not in siblings or len(siblings) < 2:
            return {"ok": True, "id": wid, "changed": False}
        pos = siblings.index(wid)
        if mode == "front":
            if pos == len(siblings) - 1:
                return {"ok": True, "id": wid, "changed": False}
            return self._reparent_widget(wid, parent, after_id=siblings[-1])
        if mode == "back":
            if pos == 0:
                return {"ok": True, "id": wid, "changed": False}
            return self._reparent_widget(wid, parent, before_id=siblings[0])
        if mode == "forward":
            if pos == len(siblings) - 1:
                return {"ok": True, "id": wid, "changed": False}
            return self._reparent_widget(wid, parent, after_id=siblings[pos + 1])
        if pos == 0:
            return {"ok": True, "id": wid, "changed": False}
        return self._reparent_widget(wid, parent, before_id=siblings[pos - 1])

    def _set_initial_page(self, page: str = "") -> None:
        name = str(page or self.current_page or "")
        if not name:
            return
        self._page_mutation(lambda project: project.__setitem__("initial_page", name))

    def _ident_name(self, value: str, kind: str) -> str:
        name = str(value or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"{kind}必须是字母或下划线开头的标识符，例如 home 或 title_2")
        return name

    def _rewrite_page_refs(self, project: dict, old: str, new: str | None) -> None:
        if new and project.get("initial_page") == old:
            project["initial_page"] = new
        for overlay in project.get("overlays", ()):
            for key in ("buttons", "show_on"):
                if key not in overlay:
                    continue
                if new is None:
                    overlay[key] = [ref for ref in overlay[key] if ref.get("page") != old]
                else:
                    for ref in overlay[key]:
                        if ref.get("page") == old:
                            ref["page"] = new
        for page in (*project.get("pages", ()), *project.get("components", ())):
            for widget in page.get("widgets") or []:
                events = widget.get("events")
                if not isinstance(events, dict):
                    continue
                drop: list[str] = []
                for event_name, event in events.items():
                    if not isinstance(event, dict) or event.get("action") != "navigate" or event.get("page") != old:
                        continue
                    if new:
                        event["page"] = new
                    else:
                        drop.append(event_name)
                for event_name in drop:
                    events.pop(event_name, None)
                if not events:
                    widget.pop("events", None)

    def _rewrite_widget_ids(self, spec: dict, widgets: list, old: str, new: str) -> None:
        if self._edit_scope:
            definition = next(c for c in spec["components"] if c["name"] == self._edit_scope["name"])
            refs = definition.get("prop_bindings", {}).values()
        else:
            page = next((p for p in spec.get("pages", ()) if p["name"] == self.current_page), spec)
            refs = [ref for t in page.get("timelines", ()) for ref in (t["trigger"], *t["tracks"])]
            refs.extend(ref for o in spec.get("overlays", ()) for ref in o.get("show_on", ()) if ref["page"] == self.current_page)
        for ref in refs:
            if ref.get("widget") == old:
                ref["widget"] = new
        for widget in widgets:
            if widget.get("id") == old:
                widget["id"] = new
            if widget.get("parent") == old:
                widget["parent"] = new
            if widget.get("target") == old:
                widget["target"] = new
            events = widget.get("events")
            if isinstance(events, dict):
                for event in events.values():
                    if isinstance(event, dict) and event.get("target") == old:
                        event["target"] = new

    def _rename_page(self, page: str, name: str) -> None:
        old = str(page or self.current_page or "")
        new = self._ident_name(name, "页面名")
        if old == new:
            return

        def action(project):
            names = {item.get("name") for item in project.get("pages") or []}
            if old not in names:
                raise ValueError(f"找不到页面: {old}")
            if new in names:
                raise ValueError(f"页面名已存在: {new}")
            for item in project.get("pages") or []:
                if item.get("name") == old:
                    item["name"] = new
                    break
            self._rewrite_page_refs(project, old, new)
            self.current_page = new if self.current_page == old else self.current_page
            self._runtime_history = [new if item == old else item for item in self._runtime_history]
            remapped: dict[str, dict[str, Any]] = {}
            for target, fields in self._runtime_component_state.items():
                remapped[target.replace(old + "/", new + "/", 1) if target.startswith(old + "/") else target] = fields
            self._runtime_component_state = remapped

        self._page_mutation(action)
        self._set_status(f"页面已重命名为 {new}")

    def _delete_page(self, page: str) -> None:
        old = str(page or self.current_page or "")

        def action(project):
            pages = list(project.get("pages") or [])
            if len(pages) <= 1:
                raise ValueError("至少保留一个页面")
            if not any(item.get("name") == old for item in pages):
                raise ValueError(f"找不到页面: {old}")
            project["pages"] = [item for item in pages if item.get("name") != old]
            remaining = [str(item.get("name")) for item in project["pages"]]
            self._rewrite_page_refs(project, old, None)
            if project.get("initial_page") == old:
                project["initial_page"] = remaining[0]
            if self.current_page == old:
                self.current_page = str(project.get("initial_page") or remaining[0])
            self._runtime_history = [item for item in self._runtime_history if item != old]
            self._runtime_component_state = {
                target: fields for target, fields in self._runtime_component_state.items()
                if not target.startswith(old + "/")
            }
            self.selected_widget = None
            self.selected_ids = []

        self._page_mutation(action)
        self._set_status(f"已删除页面 {old}")

    def _rename_widget(self, widget_id: str, name: str) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
            return
        old = str(widget_id or self.selected_widget or "")
        new = self._ident_name(name, "控件 ID")
        if not old or old == new:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        if not any(item.get("id") == old for item in widgets):
            raise ValueError(f"找不到控件: {old}")
        if any(item.get("id") == new for item in widgets):
            raise ValueError(f"控件 ID 已存在: {new}")
        self._rewrite_widget_ids(spec, widgets, old, new)
        validate_spec(spec)
        self._push_history()
        self.selected_widget = new
        self.selected_ids = [new]
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"控件已重命名为 {new}")

    def _refresh_page_list(self, spec: dict | None = None) -> None:
        return None

    def validate(self) -> None:
        try:
            spec = self.read_spec()
        except ValueError as exc:
            self._set_status(f"校验失败: {exc}")
            self._log(f"校验失败: {exc}")
            return
        issues = diagnose_project(
            spec,
            resources=self._resources,
            generator=self._generator_api_version(spec),
            revision=int(self._document.revision),
        )
        errors = sum(1 for item in issues if item.level == "error")
        warnings = sum(1 for item in issues if item.level == "warning")
        self._ui_analysis_cache = self._compute_ui_analysis(spec, int(self._document.revision))
        if errors:
            self._set_status(f"校验失败：{errors} 个错误，{warnings} 个警告")
        elif warnings:
            self._set_status(f"校验通过（有 {warnings} 个警告）")
        else:
            self._set_status("DSL 校验通过")
        self._log(self._status_text())

    def _widget_place_defaults(self, widget_type: str, spec: dict, asset: str | None = None) -> tuple[str, str, int, int]:
        screen = spec.get("screen", {"width": 320, "height": 240})
        defaults = {
            "spinbox": ("setpoint", "", 130, 42), "line": ("line", "", 120, 8),
            "spangroup": ("rich_text", "", 150, 40),
            "label": ("label", "新文本", 120, 28),
            "button": ("button", "按钮", 112, 36),
            "slider": ("slider", "", 180, 10),
            "container": ("container", "", 180, 100),
            "custom_container": ("custom_container", "", 200, 100),
            "image": ("image", "", min(100, int(screen["width"])), min(80, int(screen["height"]))),
            "component": ("component", "", 120, 48),
            "switch": ("switch", "", 50, 26), "checkbox": ("checkbox", "选项", 110, 26),
            "bar": ("bar", "", 180, 10), "arc": ("arc", "", 108, 108),
            "dropdown": ("dropdown", "标准模式\n节能模式\n性能模式", 140, 36), "roller": ("roller", "低速\n中速\n高速\n自动", 112, 96),
            "textarea": ("textarea", "输入文本", 160, 44), "keyboard": ("keyboard", "", 240, 120),
            "list": ("list", "", 180, 120), "table": ("table", DEFAULT_TABLE, 200, 112),
            "tabview": ("tabview", "概览\n参数\n日志", 240, 150),
            "tileview": ("tileview", "", 220, 140), "chart": ("chart", "", 200, 120), "scale": ("scale", "", 160, 40),
            "meter": ("meter", "", 120, 120), "spinner": ("spinner", "", 56, 56), "led": ("led", "", 24, 24),
        }
        if widget_type not in defaults:
            raise ValueError(f"未知控件类型: {widget_type}")
        prefix, text, width, height = defaults[widget_type]
        if widget_type == "image":
            asset = self._place_asset_for(widget_type, asset)
            if not asset:
                raise ValueError("图片控件需要 asset")
        return prefix, text, width, height

    @staticmethod
    def _board_targets_catalog() -> list[dict[str, str]]:
        from codegen.board_scaffolds import board_targets_catalog
        return board_targets_catalog()

    def _widget_type_caption(self, widget_type: str) -> str:
        return WIDGET_TYPE_LABELS.get(widget_type, widget_type)

    def _set_page_background(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if self._edit_scope or payload.get("page") != self.current_page:
            raise ValueError("当前页面已改变，请重新选择背景色")
        page = next(p for p in spec["pages"] if p["name"] == self.current_page)
        color = payload.get("color")
        if color != "" and not color_ref(color):
            raise ValueError("页面背景色必须是 #RRGGBB 或工程配色令牌")
        style = page.setdefault("style", {})
        if color:
            style["bg_color"] = color if color.startswith("$") else color.upper()
        else:
            theme = get_theme_preset(page.get("theme") or "")
            if theme:
                style["bg_color"] = theme.screen_bg
            else:
                style.pop("bg_color", None)
                if not style:
                    page.pop("style")
        self._commit_project_setting(spec)

    @staticmethod
    def _theme_kept_note(kept: list[str]) -> str:
        if not kept:
            return ""
        shown = "、".join(kept[:3]) + (" 等" if len(kept) > 3 else "")
        return f"；保留了 {len(kept)} 个控件的手工配色（{shown}），如需一并替换请勾选“覆盖手工配色”后重新套用"

    def _command_apply_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            message = "运行模式为只读，请切换到设计模式"
            self._set_status(message)
            return {"ok": False, "error": message}
        theme_id = str(payload.get("theme_id") or "").strip()
        scope = str(payload.get("scope") or "page").strip()
        spec = self.read_spec()
        kept: list[str] = []
        theme, pages_updated, widgets_updated = apply_theme_to_spec(
            spec,
            theme_id,
            scope=scope,
            page_name=self.current_page,
            keep_edits=not payload.get("overwrite_custom"),
            kept=kept,
        )
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        scope_label = f"全工程（{pages_updated} 页）" if scope == "project" else f"当前页（{self.current_page}）"
        self._set_status(f"已将主题「{theme.name}」套用到{scope_label}，共更新 {widgets_updated} 个控件" + self._theme_kept_note(kept))
        return {"ok": True, "theme_id": theme.id, "scope": scope, "pages": pages_updated, "widgets": widgets_updated,
                "kept_manual": len(kept)}

    def _command_apply_custom_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            raise ValueError("运行模式为只读，请切换到设计模式")
        scope = str(payload.get("scope") or "project").strip()
        tokens = payload.get("tokens") if isinstance(payload.get("tokens"), dict) else payload
        spec = self.read_spec()
        theme = build_custom_theme_preset(tokens, base_theme_id=str(spec.get("theme") or "lvgl9_light"))
        kept: list[str] = []
        theme, pages_updated, widgets_updated = apply_custom_theme_to_spec(
            spec, theme, scope=scope, page_name=self.current_page, keep_edits=not payload.get("overwrite_custom"), kept=kept,
        )
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"已应用自定义主题「{theme.name}」（更新 {pages_updated} 页 / {widgets_updated} 控件）" + self._theme_kept_note(kept))
        return {"ok": True, "theme": theme.name, "mode": theme.mode, "pages": pages_updated, "widgets": widgets_updated,
                "kept_manual": len(kept)}

    def _command_toggle_theme_polarity(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            raise ValueError("运行模式为只读，请切换到设计模式")
        scope = str(payload.get("scope") or "project").strip()
        spec = self.read_spec()
        flipped = toggle_theme_polarity(spec)
        kept: list[str] = []
        theme, pages_updated, widgets_updated = apply_custom_theme_to_spec(
            spec, flipped, scope=scope, page_name=self.current_page, keep_edits=not payload.get("overwrite_custom"), kept=kept,
        )
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        label = "深色夜间" if theme.mode == "dark" else "浅色日间"
        self._set_status(f"已将工程主题切换为{label}皮肤（保留品牌主色与圆角）" + self._theme_kept_note(kept))
        return {"ok": True, "mode": theme.mode, "pages": pages_updated, "widgets": widgets_updated,
                "kept_manual": len(kept)}

    def _command_export_theme_json(self) -> dict[str, Any]:
        return {"ok": True, "document": export_theme_document(self.read_spec())}

    def _command_import_theme_json(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            raise ValueError("运行模式为只读，请切换到设计模式")
        raw = payload.get("document")
        if isinstance(raw, str):
            raw = json.loads(raw)
        theme = parse_theme_document(raw)
        scope = str(payload.get("scope") or "project").strip()
        spec = self.read_spec()
        kept: list[str] = []
        theme, pages_updated, widgets_updated = apply_custom_theme_to_spec(
            spec, theme, scope=scope, page_name=self.current_page, keep_edits=not payload.get("overwrite_custom"), kept=kept,
        )
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"已导入并应用主题「{theme.name}」" + self._theme_kept_note(kept))
        return {"ok": True, "theme": theme.name, "mode": theme.mode, "pages": pages_updated, "widgets": widgets_updated,
                "kept_manual": len(kept)}

    def _command_insert_template(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.run_mode:
            message = "运行模式为只读，请切换到设计模式"
            self._set_status(message)
            return {"ok": False, "error": message}
        template_id = str(payload.get("template_id") or "").strip()
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        screen = spec.get("screen") or {"width": 320, "height": 240}
        existing_ids = {str(item.get("id")) for item in widgets}
        parent = None if template_id == "top_nav" else self._nest_parent_id(spec)
        parent_w = None
        parent_h = None
        if parent:
            host = widgets_by_id(widgets).get(parent) or {}
            parent_w = int(host.get("width") or 0) or None
            parent_h = int(host.get("height") or 0) or None
        same_prefix = sum(1 for item in widgets if str(item.get("id") or "").startswith(template_id))
        root_id, created = build_composite_template(
            template_id,
            existing_ids,
            int(screen.get("width") or 320),
            int(screen.get("height") or 240),
            parent=parent,
            parent_width=parent_w,
            parent_height=parent_h,
            theme_id=active_theme_id(spec, self.current_page) or None,
            offset_index=same_prefix,
        )
        widgets.extend(created)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_widget = root_id
        self.selected_ids = [root_id]
        self.selected_image_widget = None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        self._set_status(f"已插入组合模板（{len(created)} 个控件），可直接拖动整体位置")
        return {"ok": True, "template_id": template_id, "root_id": root_id, "count": len(created)}

    def _add_standard_widget(self, widget_type: str, *, x: float | None = None, y: float | None = None) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        screen = spec["screen"]
        asset = self._place_asset_for(widget_type)
        component = self._component_name_for(spec) if widget_type == "component" else None
        _prefix, _text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        if x is not None and y is not None:
            parent, placed_x, placed_y, _ax, _ay = self._resolve_place_parent(spec, float(x), float(y), width, height)
            self._insert_placed_widget(widget_type, placed_x, placed_y, asset=asset, parent=parent, component=component)
        else:
            parent = self._nest_parent_id(spec)
            if parent:
                siblings = [item for item in widgets if widget_parent_id(item) == parent]
                host = widgets_by_id(widgets).get(parent) or {}
                placed_x = min(8 + ((len(siblings) % 3) * 12), max(0, int(host.get("width") or width) - width))
                placed_y = min(8 + ((len(siblings) // 3) * 28), max(0, int(host.get("height") or height) - height))
            else:
                placed_x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
                placed_y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
            self._insert_placed_widget(widget_type, placed_x, placed_y, asset=asset, parent=parent, component=component)
        caption = self._widget_type_caption(widget_type)
        if parent:
            self._set_status(f"已在 {parent} 中添加「{caption}」")
        else:
            self._set_status(f"已添加「{caption}」；选中容器后再添加可成为子控件")

    def _arm_place(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
            return
        asset = self._place_asset_for(widget_type, asset)
        self._start_widget_placement(widget_type, asset)
        self._set_status(f"点击画布放置「{self._widget_type_caption(widget_type)}」；Esc 取消")

    def _start_widget_placement(self, widget_type: str, asset: str | None = None) -> None:
        if self.run_mode:
            return
        self._place_tool = {"type": widget_type, "asset": self._place_asset_for(widget_type, asset)}

    def _cancel_widget_placement(self, silent: bool = False) -> None:
        self._place_tool = None
        self._place_hover = None
        if not silent:
            self._set_status("已取消放置")

    def _resolve_place_parent(self, spec: dict, x: float, y: float, width: int, height: int):
        widgets = self._active_widgets(spec)
        host = self._deepest_container_at(widgets, x, y)
        if host:
            px, py = widget_abs_xy(host, widgets, self._geometry_screen())
            rel_x = self._snap(int(round(x - px)))
            rel_y = self._snap(int(round(y - py)))
            return str(host.get("id")), rel_x, rel_y, px + rel_x, py + rel_y
        placed_x = max(0, min(int(spec["screen"]["width"]) - width, self._snap(int(round(x)))))
        placed_y = max(0, min(int(spec["screen"]["height"]) - height, self._snap(int(round(y)))))
        return None, placed_x, placed_y, placed_x, placed_y

    def _place_widget_at(self, x: float, y: float) -> None:
        tool = self._place_tool
        if not tool:
            return
        spec = self.read_spec()
        asset = self._place_asset_for(tool["type"], tool.get("asset"))
        component = self._component_name_for(spec) if tool["type"] == "component" else None
        _prefix, _text, width, height = self._widget_place_defaults(tool["type"], spec, asset)
        parent, placed_x, placed_y, _ax, _ay = self._resolve_place_parent(spec, x, y, width, height)
        self._insert_placed_widget(tool["type"], placed_x, placed_y, asset=asset, parent=parent, component=component)
        self._cancel_widget_placement(silent=True)

    def _insert_placed_widget(self, widget_type: str, x: int, y: int, asset: str | None = None, parent: str | None = None, component: str | None = None) -> None:
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        prefix, text, width, height = self._widget_place_defaults(widget_type, spec, asset)
        if widget_type == "component":
            if self._edit_scope:
                raise ValueError("不能在组件定义内嵌套组件实例")
            definition = next((c for c in spec.get("components", []) if c["name"] == component), None)
            if not definition:
                raise ValueError("组件定义不存在")
            width = int(definition.get("width") or width)
            height = int(definition.get("height") or height)
        existing = {str(item.get("id")) for item in widgets}
        index = 1
        widget_id = prefix
        while widget_id in existing:
            index += 1
            widget_id = f"{prefix}_{index}"
        widget = {"id": widget_id, "type": widget_type, "x": x, "y": y, "width": width, "height": height}
        if parent:
            widget["parent"] = parent
        if text:
            widget["text"] = text
        if widget_type == "chart":
            widget["samples"] = list(DEFAULT_SAMPLES)
        if widget_type == "image":
            widget["asset"] = normalize_asset_name(asset or "")
        if widget_type == "component":
            widget["component"] = component or ""
        if widget_type in {"slider", "bar", "arc"}:
            widget["min_value"] = 0
            widget["max_value"] = 100
            widget["value"] = 65 if widget_type == "arc" else 50
        if widget_type == "dropdown":
            widget["value"] = 0
        if widget_type == "roller":
            widget["value"] = 1
        if widget_type == "led":
            widget["checked"] = True
        active_theme = get_theme_preset(active_theme_id(spec, self.current_page))
        if active_theme is not None:
            apply_theme_to_widget(widget, active_theme, screen_width=int(spec.get("screen", {}).get("width") or 320))
        widgets.append(widget)
        link_keyboard_and_textarea(widgets, widget)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_widget = widget_id
        self.selected_ids = [widget_id]
        self.selected_image_widget = widget_id if widget_type == "image" else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)

    def _delete_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self.selected_widget:
            return "break" if self.run_mode else None
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        drop: set[str] = set()
        for widget_id in self.selected_ids or [self.selected_widget]:
            if widget_id not in drop:
                drop.update(descendant_ids(widget_id, widgets))
        remaining = [item for item in widgets if item["id"] not in drop]
        if len(remaining) == len(widgets):
            return None
        self._write_project_page_widgets(spec, remaining)
        # Reject dangling references before changing selection or undo/redo.
        validate_spec(spec)
        self._push_history()
        self.selected_widget = None
        self.selected_ids = []
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _selection_subtree(self, spec: dict) -> list[dict]:
        selected = self._selected_widgets(spec)
        widgets = self._active_widgets(spec)
        selected_ids = {item["id"] for item in selected}
        roots = [item for item in selected if widget_parent_id(item) not in selected_ids]
        ids: set[str] = set()
        for root in roots:
            ids.update(descendant_ids(str(root.get("id")), widgets))
        return [item for item in widgets if item["id"] in ids]

    def _copy_selected(self, event: Any | None = None) -> str | None:
        source = self._selection_subtree(self._document.spec)
        if not source:
            return None
        self._clipboard_widgets = copy.deepcopy(source)
        return "break"

    def _duplicate_selected(self) -> str | None:
        if self.run_mode:
            return None
        spec = self.read_spec()
        source = self._selection_subtree(spec)
        return self._insert_copies(spec, source, keep_parent=True) if source else None

    def _paste_selected(self, event: Any | None = None) -> str | None:
        if self.run_mode or not self._clipboard_widgets:
            return None
        return self._insert_copies(self.read_spec(), self._clipboard_widgets, keep_parent=False)

    def _insert_copies(self, spec: dict, source: list[dict], *, keep_parent: bool) -> str:
        widgets = self._active_widgets(spec)
        by_id = widgets_by_id(widgets)
        existing = set(by_id)
        mapping: dict[str, str] = {}
        for item in source:
            old = str(item["id"])
            candidate = old + "_copy"
            n = 2
            while candidate in existing:
                candidate = f"{old}_copy_{n}"
                n += 1
            mapping[old] = candidate
            existing.add(candidate)
        copies = []
        scene = None
        for item in source:
            duplicate = copy.deepcopy(item)
            old = str(duplicate["id"])
            duplicate["id"] = mapping[old]
            parent = widget_parent_id(duplicate)
            if parent in mapping:
                duplicate["parent"] = mapping[parent]
            else:
                if not keep_parent:
                    duplicate.pop("parent", None)
                host = by_id.get(duplicate.get("parent"), {})
                if (host.get("layout") or {}).get("type") not in {"flex", "grid"}:
                    for axis, size, dimension in (("x", "w", "width"), ("y", "h", "height")):
                        offset = duplicate.get(axis, 0)
                        if isinstance(offset, str) and offset.endswith("%"):
                            if scene is None:
                                scene = self.build_preview_scene(spec, include_program=False)
                            box = next((n for n in scene["nodes"] if n["id"] == host.get("id")), None)
                            extent = box[size] if box else scene["screen"][dimension]
                            offset = round(float(offset[:-1]) * extent / 100)
                        duplicate[axis] = int(offset if offset not in ("content", "auto") else 0) + 8
            target = duplicate.get("target")
            if isinstance(target, str) and target in mapping:
                duplicate["target"] = mapping[target]
            for binding in (duplicate.get("events") or {}).values():
                target = binding.get("target")
                if isinstance(target, str) and target in mapping:
                    binding["target"] = mapping[target]
            copies.append(duplicate)
        widgets.extend(copies)
        for item in copies:
            link_keyboard_and_textarea(widgets, item)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        self._push_history()
        self.selected_ids = [mapping[item["id"]] for item in source if widget_parent_id(item) not in mapping]
        self.selected_widget = self.selected_ids[-1] if self.selected_ids else None
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _group_selected(self, _event: Any | None = None) -> str | None:
        spec = self.read_spec()
        widgets = self._selected_widgets(spec)
        if len(widgets) < 2:
            raise ValueError("组合至少需要选择两个控件")
        all_widgets = self._active_widgets(spec)
        roots = [item for item in widgets if not any(
            str(item.get("id")) in descendant_ids(str(other.get("id")), all_widgets) - {str(other.get("id"))} for other in widgets
        )]
        parent_ids = {widget_parent_id(item) for item in roots}
        if len(parent_ids) != 1:
            raise ValueError("组合的控件必须位于同一父容器")
        boxes = self._geometry_boxes(all_widgets)
        bounds = [boxes[item["id"]] for item in roots]
        left = min(box.x for box in bounds)
        top = min(box.y for box in bounds)
        right = max(box.x + box.w for box in bounds)
        bottom = max(box.y + box.h for box in bounds)
        existing = {str(item.get("id")) for item in all_widgets}
        index = 1
        group_id = "group"
        while group_id in existing:
            index += 1
            group_id = f"group_{index}"
        group = {"id": group_id, "type": "container", "x": left, "y": top, "width": right - left, "height": bottom - top}
        parent = parent_ids.pop()
        if parent:
            group["parent"] = parent
            self._set_abs_xy(group, all_widgets, left, top)
        all_widgets.append(group)
        for item in roots:
            box = boxes[item["id"]]
            item.update(parent=group_id, x=box.x - left, y=box.y - top)
            for key, pixels in (("width", box.w), ("height", box.h)):
                if str(item.get(key)).endswith("%"):
                    item[key] = pixels
        validate_spec(spec)
        self._push_history()
        self.selected_widget = group_id
        self.selected_ids = [group_id]
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _ungroup_selected(self, _event: Any | None = None) -> str | None:
        spec = self.read_spec()
        all_widgets = self._active_widgets(spec)
        group = next(item for item in all_widgets if item.get("id") == self.selected_widget)
        if group.get("type") != "container":
            raise ValueError("请选择容器")
        children = [item for item in all_widgets if widget_parent_id(item) == str(group.get("id"))]
        if not children:
            raise ValueError("该容器没有直接子控件")
        parent = widget_parent_id(group) or None
        for child in children:
            self._set_parent_keeping_abs(child, all_widgets, parent)
        all_widgets.remove(group)
        validate_spec(spec)
        self._push_history()
        self.selected_ids = [str(item["id"]) for item in children]
        self.selected_widget = self.selected_ids[-1]
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
        return "break"

    def _reorder_sibling(self, to_front: bool) -> None:
        if self.run_mode or not self.selected_widget:
            return
        spec = self.read_spec()
        widgets = self._active_widgets(spec)
        widget = next(item for item in widgets if item.get("id") == self.selected_widget)
        parent = widget_parent_id(widget)
        previous = widgets.index(widget)
        widgets.remove(widget)
        indexes = [i for i, item in enumerate(widgets) if widget_parent_id(item) == parent]
        insert_at = (indexes[-1] + 1 if indexes else len(widgets)) if to_front else (indexes[0] if indexes else 0)
        if insert_at == previous:
            return
        widgets.insert(insert_at, widget)
        validate_spec(spec)
        self._push_history()
        self._write_spec_to_editor(spec)
        self.render_preview(spec)
