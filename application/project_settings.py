"""Editor commands for project settings, shared components and design review."""
from __future__ import annotations

import copy
import uuid

from application.canvas_scene import build_scene
from application.design_review import compare_designs, instance_counts, review_appearance
from application.dsl_patch import apply_ops
from domain.generation import resolve_generation_target
from domain.lvgl_targets import TARGETS
from domain.project import descendant_ids, validate_spec


class ProjectSettings:
    def _set_presentation(self, payload):
        spec = self._settings_project(payload)
        if spec.get("framework") != "lvgl" or self._edit_scope or payload.get("page") != self.current_page:
            raise ValueError("请在当前 LVGL 页面编辑")
        project = payload.get("project")
        if not isinstance(project, dict) or set(project) - {"themes", "design_tokens", "default_theme", "overlays"}:
            raise ValueError("无效的工程配色或浮层配置")
        for key in ("themes", "design_tokens", "default_theme", "overlays"):
            if key in project:
                spec[key] = project[key]
            else:
                spec.pop(key, None)
        page = next(p for p in spec["pages"] if p["name"] == self.current_page)
        if payload.get("timelines"):
            page["timelines"] = payload["timelines"]
        else:
            page.pop("timelines", None)
        wid = payload.get("widget")
        if wid:
            if self.selected_ids != [wid]:
                raise ValueError("所选控件已改变")
            widget = next(w for w in page["widgets"] if w["id"] == wid)
            allowed = {"style", "styles", "scroll_snap_x", "scroll_snap_y", "scrollbar_mode"}
            allowed.update({"line": ("points",), "spangroup": ("spans",),
                            "spinbox": ("digits", "separator", "step", "min_value", "max_value", "value")}.get(widget["type"], ()))
            settings = payload.get("widget_settings")
            if not isinstance(settings, dict) or set(settings) - allowed:
                raise ValueError("包含当前控件不支持的字段")
            for key in allowed:
                if key in settings:
                    widget[key] = settings[key]
                else:
                    widget.pop(key, None)
        self._commit_project_setting(spec)

    def _settings_project(self, payload: dict) -> dict:
        if self.run_mode:
            raise ValueError("请先返回编辑模式")
        if (payload.get("revision", self._document.revision) != self._document.revision
                or payload.get("asset_context_token", self._resources.token) != self._resources.token):
            raise ValueError("工程已改变，请重新打开设置")
        return self.read_spec()

    def _data_preset(self, payload):
        name = str(payload.get("name", "")).strip()
        if not name or (payload.get("revision"), payload.get("asset_context_token"), payload.get("run_epoch")) != (
                self._document.revision, self._resources.token, self._run_epoch):
            raise ValueError("请填写名称，并在当前工程和运行会话中操作")
        operation = payload.get("operation")
        if operation == "apply":
            values = self._document.spec.get("data_presets", {}).get(name)
            if not self.run_mode or not values:
                raise ValueError("请进入运行模式并选择已保存的数据快照")
            samples = [{"point": key, "value": value} for key, value in values.items()]
            result = self._inject_runtime_data_batch({"samples": samples, "session_id": self._runtime_data.session_id})
            self._push_instant_canvas()
            return result
        spec = self.read_spec()
        presets = spec.setdefault("data_presets", {})
        if operation == "capture":
            if name in presets and not payload.get("replace"):
                raise ValueError("同名数据快照已存在")
            points = self._runtime_data.projection(include_log=False)["points"]
            presets[name] = {p["id"]: p["display_value"] for p in points if p["access"] != "write" and p["display_value"] is not None}
            if not presets[name]:
                raise ValueError("没有可保存的已赋值可读数据点")
        elif operation == "remove" and name in presets:
            del presets[name]
            if not presets:
                del spec["data_presets"]
        else:
            raise ValueError("未知的数据快照或操作")
        self._commit_project_setting(spec)

    def _expose_component_prop(self, payload):
        spec = self._settings_project(payload)
        if not self._edit_scope or self._edit_scope["name"] != payload.get("component") or self.selected_ids != [payload.get("widget")]:
            raise ValueError("请在组件定义中单选目标控件")
        component = next(c for c in spec["components"] if c["name"] == self._edit_scope["name"])
        key = self._ident_name(payload.get("key", ""), "属性名")
        binding = {"type": "asset" if payload["field"] == "asset" else "color",
                   "widget": payload["widget"], "property": payload["field"]}
        props = component.setdefault("props", {})
        bindings = component.setdefault("prop_bindings", {})
        if key in props and bindings.get(key) != binding:
            raise ValueError("属性名已用于其他目标")
        props[key] = payload["default"]
        bindings[key] = binding
        self._commit_project_setting(spec)

    def _commit_project_setting(self, spec: dict) -> None:
        validate_spec(spec)
        resolve_generation_target(spec)
        if spec != self._document.spec:
            self._push_history()
            self._write_spec_to_editor(spec)
            self.render_preview(spec)

    def _get_translations(self) -> dict:
        from domain.translations import string_catalog
        spec = self._document.spec
        return {"ok": True, "sources": string_catalog(spec), "translations": spec.get("translations", {}),
                "revision": self._document.revision, "asset_context_token": self._resources.token}

    def _resource_report(self) -> dict:
        from application.resource_budget import resource_report
        return {"ok": True, **resource_report(self._document.spec, self._resources),
                "revision": self._document.revision, "asset_context_token": self._resources.token}

    def _ai_context(self):
        return (self._document.revision, self._resources.token, self.current_page, tuple(self.selected_ids),
                bool(self.run_mode), bool(self._edit_scope), self._run_epoch)

    def _preview_ai_patch(self, payload: dict) -> dict:
        from application.offline_design import describe_changes, propose
        result = {"command": "preview_ai_patch", "request_id": payload.get("request_id")}
        try:
            with self._command_lock:
                context = self._ai_context()
                if self.run_mode or self._edit_scope or context[:2] != (payload.get("revision"), payload.get("asset_context_token")):
                    raise ValueError("工程已改变，请回到页面编辑模式重新生成")
                if payload.get("page", context[2]) != context[2] or tuple(payload.get("selected_ids", context[3])) != context[3]:
                    raise ValueError("编辑目标已改变，请重新生成")
                snapshot = self._document.spec
                resources, locale = self._resources, self._canvas_locale
                draft_id = uuid.uuid4().hex
                self._ai_draft = draft_id, context, None, None
            # Image analysis and layout must not hold the editor's document lock.
            ops, page = propose(snapshot, context[2], list(context[3]), payload)
            changes = describe_changes(snapshot, ops, page)
            from domain.translations import translated_project
            candidate = apply_ops(snapshot, ops)
            resolve_generation_target(candidate)
            scene = build_scene(translated_project(candidate, locale), page_name=page, asset_url_for=resources.url)
            with self._command_lock:
                if self._ai_context() != context or not self._ai_draft or self._ai_draft[0] != draft_id:
                    raise ValueError("选区或工程在生成期间已改变，请重新生成")
                self._ai_draft = draft_id, context, ops, page
                result.update(ok=True, draft_id=draft_id, patch=copy.deepcopy(ops), changes=changes, page=page, scene=scene)
        except Exception as exc:
            result.update(ok=False, error=str(exc))
        return {"ok": result["ok"], "result": result}

    def _discard_offline_draft(self, payload: dict) -> dict:
        if self._ai_draft and self._ai_draft[0] == payload.get("draft_id"):
            self._ai_draft = None
        return {"ok": True}

    def _apply_ai_patch(self, payload: dict) -> dict:
        draft = self._ai_draft
        if not draft or draft[:2] != (payload.get("draft_id"), self._ai_context()) or draft[2] is None:
            raise ValueError("补丁已过期，请重新预览")
        if not draft[2]:
            raise ValueError("没有需要应用的改动")
        self._commit_project_setting(apply_ops(self._document.spec, draft[2]))
        self._ai_draft = None
        if draft[3] != self.current_page:
            self._select_page(draft[3])
        return {"ok": True, "applied": len(draft[2])}

    def _set_resource_budget(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        spec["resource_budget"] = payload["limits"]
        self._commit_project_setting(spec)

    def _edit_translations(self, payload: dict) -> None:
        from domain.translations import import_strings
        spec = self._settings_project(payload)
        tables = spec.setdefault("translations", {})
        op = payload.get("operation")
        locale = str(payload.get("locale") or "").strip()
        if op == "import":
            tables = spec["translations"] = import_strings(payload["text"], payload["format"])
        elif op == "add" and locale and locale not in tables:
            tables[locale] = {}
        elif op == "delete" and locale in tables:
            del tables[locale]
        elif op == "set" and locale in tables:
            key = payload["key"]
            if payload["value"] is None:
                tables[locale].pop(key, None)
            else:
                tables[locale][key] = payload["value"]
        else:
            raise ValueError("请选择有效的语种，新增语种不能重名")
        if not tables:
            spec.pop("translations", None)
        self._commit_project_setting(spec)

    def _export_translations(self, payload: dict) -> dict:
        from domain.translations import export_strings
        return {"ok": True, "text": export_strings(self._document.spec, payload["format"])}

    def _set_canvas_locale(self, payload: dict) -> None:
        if payload.get("asset_context_token", self._resources.token) != self._resources.token:
            raise ValueError("工程已切换，请重新选择语种")
        locale = payload.get("locale", "")
        if locale and locale not in (self._document.spec.get("translations") or {}):
            raise ValueError("该语种已被移除")
        if self._canvas_locale != locale:
            self._canvas_locale = locale
            self._bump_runtime_state_revision()
            self.render_preview()

    def _preview_design_review(self, payload: dict) -> dict:
        self._design_review = None
        revision, token = self._document.revision, self._resources.token
        if self.run_mode or (payload.get("revision"), payload.get("asset_context_token")) != (revision, token):
            raise ValueError("编辑目标已改变，请在编辑模式下重新比较")
        project = self._document.spec
        if payload.get("appearance_source") is not None:
            scope = ("components", self._edit_scope["name"]) if self._edit_scope else ("pages", self.current_page)
            if list(scope) != payload.get("target_scope") or not self.selected_ids or self.selected_ids != payload.get("target_ids"):
                raise ValueError("选区已改变，请重新选择外观目标")
            review = review_appearance(project, payload["appearance_source"], scope, self.selected_ids)
        else:
            drafts = []
            for key, label in (("original", "原稿"), ("updated", "新稿")):
                try:
                    drafts.append(self._parse_and_validate_project(payload[key]))
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"{label}需要有效的 LVGL 工程 JSON：{exc}") from exc
            review = compare_designs(*drafts, project)
        review_id = uuid.uuid4().hex
        self._design_review = review_id, revision, token, review
        return {"ok": True, "review_id": review_id, "revision": revision, "changes": copy.deepcopy(review.changes),
                "skipped": list(review.skipped), "instances": instance_counts(project)}

    def _discard_design_review(self, payload: dict) -> None:
        if self._design_review and self._design_review[0] == payload.get("review_id"):
            self._design_review = None

    def _apply_design_review(self, payload: dict) -> dict:
        expected = (payload.get("review_id"), self._document.revision, self._resources.token)
        if self.run_mode or not self._design_review or self._design_review[:3] != expected:
            raise ValueError("工程或改稿预览已改变，请重新比较")
        selected = payload.get("selected")
        candidate = self._design_review[3].candidate(self._document.spec, selected)
        self._commit_project_setting(candidate)
        self._design_review = None
        self._set_status(f"已应用 {len(selected)} 项外观改动，可一次撤销")
        return {"ok": True, "applied": len(selected)}

    def _set_display_target(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if "lvgl_release" in payload:
            release = payload["lvgl_release"]
            if not isinstance(release, str) or release not in TARGETS:
                raise ValueError("请选择已注册的 LVGL 目标版本")
            spec.update(lvgl_release=release, lvgl_version=TARGETS[release].major)
            if hasattr(self, "_clear_remembered_lvgl_override"):
                self._clear_remembered_lvgl_override()
        if payload.get("target") is None:
            spec.pop("display_target", None)
        else:
            spec["display_target"] = payload["target"]
        self._commit_project_setting(spec)

    def _save_component_definition(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        definition = copy.deepcopy(payload.get("definition"))
        if not isinstance(definition, dict):
            raise ValueError("需要组件定义")
        name = definition.get("name")
        definitions = spec.setdefault("components", [])
        if not isinstance(name, str) or any(c["name"].casefold() == name.casefold() for c in definitions):
            raise ValueError("组件名为空或与现有组件重名")
        if payload.get("from_selection"):
            root = self._selected_widget_dict(spec)
            if not root or len(self.selected_ids) != 1:
                raise ValueError("请先选择一个控件或容器")
            widgets = self._active_widgets(spec)
            ids = descendant_ids(root["id"], widgets)
            tree = copy.deepcopy([w for w in widgets if w["id"] in ids])
            first = next(w for w in tree if w["id"] == root["id"])
            first.pop("parent", None)
            first.pop("grid", None)
            first.update(x=0, y=0, width="100%", height="100%")
            node = next(n for n in self.build_preview_scene(spec, include_program=False)["nodes"] if n["id"] == root["id"])
            definition.update(width=max(1, node["w"]), height=max(1, node["h"]), plain_root=True, widgets=tree)
        if not isinstance(definition.get("widgets"), list) or any(
            not isinstance(w, dict) or w.get("type") == "component" for w in definition["widgets"]
        ):
            raise ValueError("组件定义需要控件列表，不能嵌套其他组件实例")
        definitions.append(definition)
        validate_spec(spec)
        if any(w.get("events") for w in definition["widgets"]):
            if any(e.get("action") == "callback" for w in definition["widgets"] for e in (w.get("events") or {}).values()):
                raise ValueError("页面专用回调不能直接复用；请将其留在页面，或改用组件命令端口")
            # Instance-local events need the router and user-data storage in v4.
            spec["generator_api_version"] = 4
        self._commit_project_setting(spec)

    def _insert_component_definition(self, payload: dict) -> None:
        spec = self._settings_project(payload)
        if self._edit_scope:
            raise ValueError("请退出组件定义，再向页面插入实例")
        name = payload.get("component")
        if not any(c["name"] == name for c in spec.get("components", [])):
            raise ValueError("组件定义不存在")
        self._insert_placed_widget("component", 0, 0, component=name, parent=self._nest_parent_id(spec))
