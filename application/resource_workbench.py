"""Resource analysis, reversible trials and verified, desktop-only LVGL delivery."""
from __future__ import annotations

import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from domain.generation import resolve_generation_target
from domain.lvgl_targets import project_target
from domain.project import project_named_fonts
from infrastructure.project_assets import iter_asset_refs
from infrastructure.publication import file_digest

RESOURCE_QUERIES = frozenset({
    "resource_overview", "resource_trial", "resource_preview", "discard_resource_trial",
    "pick_firmware_target", "pick_firmware_receipt", "firmware_preview", "firmware_commit",
})


def _inputs(spec, resources):
    """Include on-disk changes which do not bump the document revision."""
    files = {}
    for asset in {a for _, _, a in iter_asset_refs(spec)}:
        try:
            path = resources.resolve(asset)
            files[("image", asset)] = file_digest(path) if path else None
        except (ValueError, OSError):
            files[("image", asset)] = None
    for font in [spec.get("project_font") or {}, *project_named_fonts(spec).values()]:
        if source := font.get("source"):
            try:
                files[("font", source)] = file_digest(resources.font_path(source))
            except (ValueError, OSError):
                files[("font", source)] = None
    return files


def _profile(spec, payload):
    depth = payload.get("color_depth", 16)
    if depth not in (16, 32):
        raise ValueError("仅支持 16 或 32 位色深")
    return depth, bool(payload.get("keep_page")) and resolve_generation_target(spec) >= 3


def _key(profile):
    return f"{profile[0]}-{'keep' if profile[1] else 'replace'}"


def _measure(spec, resources, profile, baseline=None):
    from application.resource_budget import detailed_resource_report
    # Desktop exports resolve major-only projects to the device target and
    # generate its font subsets. Keep the legacy CLI's separate policy intact.
    if "lvgl_release" not in spec and resolve_generation_target(spec) >= 2:
        spec = {**spec, "lvgl_release": project_target(spec).release}
    return detailed_resource_report(spec, resources, color_depth=profile[0], keep_page=profile[1],
                                    baseline=(baseline or {}).get(_key(profile)))


def _baselines(spec, resources):
    from application.resource_budget import resource_baseline
    return {_key((depth, keep)): resource_baseline(_measure(spec, resources, (depth, keep)))
            for depth in (16, 32)
            for keep in ((False, True) if resolve_generation_target(spec) >= 3 else (False,))}


def _sync_summary(summary):
    # Historical rankings are needed on disk only. The webview reads deltas
    # through resource_overview and never needs all four baseline profiles.
    return {key: value for key, value in summary.items() if key not in {"resources", "baseline"}}


class ResourceWorkbench:
    def _init_workbench(self):
        self._firmware_targets = {}
        self._sync_plan = self._fresh_delivery = self._resource_trial = None
        self._resource_pool = None
        self._overview_inputs = None
        self._resource_gate = threading.Lock()

    def _dispatch_resource_query(self, message, host):
        def work():
            response = self.handle_command(message, for_host=True)
            if not self._closing:
                host.post_json({"type": "command_result", "result": response["result"]})
        with self._command_lock:
            if not self._closing:
                if self._resource_pool is None:
                    self._resource_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lvgl-resources")
                self._resource_pool.submit(work)

    def _shutdown_workbench(self):
        if self._resource_pool:
            self._resource_pool.submit(self._discard_trial)
            self._resource_pool.shutdown(wait=False)
            self._resource_pool = None
        else:
            self._discard_trial()

    def _discard_trial(self):
        if self._resource_trial:
            self._resource_trial["trial"].close()
            self._resource_trial = None

    def _sync_target(self):
        key = self._project_export_key()
        value = self._firmware_targets.get(key) if key and self._desktop_file_io else None
        return Path(value) if value else None

    def _start_workbench_export(self, request):
        with self._command_lock:
            self._fresh_delivery = None
            target = self._sync_target()
        if target:
            from application.firmware_sync import validate_sync_paths
            validate_sync_paths(request.output, target, require_target=False)
        return _inputs(request.spec, request.resources)

    def _remember_workbench_export(self, request, inputs, delivery):
        from application.project_export import _RECEIPT, _sha
        entry = delivery.files.get(request.output / _RECEIPT)
        if entry and request.path and self._resources is request.resources and request.path == self._document_path:
            self._fresh_delivery = (request, inputs, _sha(entry[1]))

    def _workbench_context(self):
        return (id(self._document), self._document.revision, self._resources.token, self._document_path,
                self._document_open_revision, self._canvas_locale, bool(self._edit_scope), self._run_epoch)

    def _check_workbench(self, context):
        if self._closing or self._workbench_context() != context or self._dsl_draft is not None:
            raise ValueError("工程或编辑状态已改变，请刷新资源分析")

    def _resource_query(self, name, payload):
        result = {"command": name, "request_id": payload.get("request_id")}
        try:
            with self._resource_gate:
                with self._command_lock:
                    context = self._workbench_context()
                    spec, resources = self._document.spec, self._resources
                    result.update(revision=context[1], asset_context_token=context[2])
                    if name == "discard_resource_trial":
                        self._discard_trial()
                        self._sync_plan = None
                        return {"ok": True, "result": dict(result, ok=True)}
                    self._check_workbench(context)
                    if name != "resource_overview" and (payload.get("revision"), payload.get("asset_context_token")) != context[1:3]:
                        raise ValueError("资源分析已过期，请刷新")
                    target = self._sync_target()
                    delivery = self._fresh_delivery
                    if delivery:
                        request = delivery[0]
                        if (request.document is not self._document or request.revision != context[1]
                                or request.resources is not resources or context[3] != request.path):
                            delivery = None
                if name in {"resource_trial", "resource_preview"}:
                    data = self._trial_query(name, payload, context, spec, resources)
                else:
                    data = self._delivery_query(name, payload, context, spec, resources, target, delivery)
                if name != "firmware_commit":
                    with self._command_lock:
                        self._check_workbench(context)
                result.update(data, ok=True)
        except Exception as exc:
            result.update(ok=False, error=str(exc) or type(exc).__name__)
        return {"ok": result["ok"], "result": result}

    def _trial_query(self, name, payload, context, spec, resources):
        from application.resource_preview import comparison_frame, image_pair
        from application.resource_trial import prepare_resource_trial
        if self.run_mode or self._edit_scope:
            raise ValueError("请退出运行模式和组件编辑后试算")
        if name == "resource_preview":
            draft = self._checked_trial(payload)
            trial = draft["trial"]
            if payload.get("asset"):
                return {"pair": image_pair(trial, payload["asset"])}
            page, sample = payload.get("page"), payload.get("sample")
            if sample is not None and (not isinstance(sample, dict) or not sample):
                raise ValueError("请选择试算字库")
            if not sample and page not in trial.pages:
                raise ValueError("请选择受影响的页面")
            return {side: comparison_frame(design, assets, page, context[5], draft["fonts"], side, trial.resources, sample)
                    for side, design, assets in [("before", spec, trial.original_preview_resources),
                                                 ("after", trial.spec, trial.preview_resources)]}
        self._discard_trial()
        profile = _profile(spec, payload)
        inputs = _inputs(spec, resources)
        if self._overview_inputs and self._overview_inputs[0] == context and inputs != self._overview_inputs[1]:
            raise ValueError("图片或字体已变化，请刷新资源分析")
        changes = payload.get("changes")
        if not isinstance(changes, list) or not changes:
            raise ValueError("请至少添加一项调整")
        trial = prepare_resource_trial(spec, resources, changes, color_depth=profile[0])
        try:
            report = _measure(trial.spec, trial.resources, profile)
            for font in report["fonts"]:
                origin = font["origins"]
                if origin["missing"]:
                    trial.warnings.append(f'{font["font_id"]} · {font["size"]} px 可能缺少 {origin["missing"]} 个字形'
                                          f'，例如 {origin["missing_sample"]}')
            if inputs != _inputs(spec, resources):
                raise ValueError("试算时资源已改变，请刷新")
            token = secrets.token_hex(16)
            self._resource_trial = dict(trial=trial, token=token, context=context, inputs=inputs, fonts={})
            return dict(trial_id=token, report=report, pages=trial.pages, warnings=trial.warnings, impacts=trial.impacts)
        except Exception:
            trial.close()
            raise

    def _checked_trial(self, payload):
        draft = self._resource_trial
        if not draft or payload.get("trial_id") != draft["token"]:
            raise ValueError("试算已失效，请重新试算")
        with self._command_lock:
            self._check_workbench(draft["context"])
            spec, resources = self._document.spec, self._resources
        if draft["inputs"] != _inputs(spec, resources):
            raise ValueError("试算后图片或字体已改变，请刷新")
        return draft

    def _apply_resource_trial(self, payload):
        # The editor command lock is already held. Never wait here on a query
        # which may itself be about to capture a document snapshot.
        if not self._resource_gate.acquire(blocking=False):
            raise ValueError("正在试算，请稍后再应用")
        try:
            draft = self._checked_trial(payload)
            trial = draft["trial"]
            if self.run_mode or self._edit_scope:
                raise ValueError("请先返回页面编辑模式")
            if not self._desktop_file_io and any(op["kind"] == "image" for op in trial.impacts):
                raise ValueError("浏览器调试模式不能发布派生图片，请使用桌面编辑器")
            trial.publish(self._resources)
            self._commit_project_setting(trial.spec)
            self._discard_trial()
            return {"ok": True, "revision": self._document.revision}
        finally:
            self._resource_gate.release()

    def _delivery_query(self, name, payload, context, spec, resources, target, delivery):
        project_id = str(spec.get("project_id") or "").strip()
        desktop = bool(context[3] and self._desktop_file_io and project_id)
        if name == "resource_overview":
            from application.resource_trial import available_trial_options
            self._discard_trial()
            self._sync_plan = None
            status = {"target": str(target or ""), "can_rollback": False}
            if target and desktop:
                from application.firmware_sync import sync_status
                try:
                    status = sync_status(target, project_id)
                except (ValueError, OSError) as exc:
                    status["error"] = str(exc)
            baseline = status.pop("baseline", None)
            status["initial"] = baseline is None and not status.get("error")
            profile = _profile(spec, payload)
            self._overview_inputs = (context, _inputs(spec, resources))
            report = _measure(spec, resources, profile, baseline)
            if self._overview_inputs[1] != _inputs(spec, resources):
                raise ValueError("分析过程中资源已改变，请刷新")
            return dict(report=report, options=available_trial_options(spec), sync=status,
                        can_sync=desktop, release=project_target(spec).release, api=resolve_generation_target(spec),
                        output=str(delivery[0].output) if delivery else "",
                        delivery_release=project_target(delivery[0].spec).release if delivery else "")
        if not desktop:
            raise ValueError("请先在桌面版保存工程，再同步固件")
        from application.firmware_sync import (apply_sync, preview_rollback, preview_sync,
                                               validate_sync_paths, validate_sync_target)
        if name == "pick_firmware_target":
            raw = payload.get("_picked_firmware_target")
            if not raw or not Path(raw).is_absolute() or not Path(raw).is_dir():
                raise ValueError("请使用桌面选择器选择现有 UI 目录")
            chosen = validate_sync_target(Path(raw))
            if context[3].resolve().is_relative_to(chosen.resolve()):
                raise ValueError("固件 UI 目录不能包含当前工程文件")
            if delivery:
                validate_sync_paths(delivery[0].output, chosen)
            with self._command_lock:
                self._check_workbench(context)
                if self._generate_thread is not None:
                    raise ValueError("正在生成，请等待生成完成后再选择固件 UI 目录")
                key = self._project_export_key()
                self._firmware_targets.pop(key, None)
                self._firmware_targets[key] = str(chosen)
                self._sync_plan = None
                self._save_workspace_settings()
            return {"target": str(chosen)}
        if not target:
            raise ValueError("请先选择固件 UI 目录")
        if name == "firmware_commit":
            pending = self._sync_plan
            self._sync_plan = None
            if (not pending or pending["id"] != payload.get("plan_id") or pending["context"] != context
                    or pending["target"] != target or payload.get("confirm") is not True):
                raise ValueError("请重新预览并确认本次操作")

            def guard():
                # The publication lock is already held during the final guard.
                # Other commands can publish while holding the editor lock.
                if not self._command_lock.acquire(blocking=False):
                    raise ValueError("编辑器正在处理其他操作，请重新预览差异")
                try:
                    self._check_workbench(context)
                    if pending["delivery"] and self._fresh_delivery is not pending["delivery"]:
                        raise ValueError("生成记录已失效，请重新生成")
                finally:
                    self._command_lock.release()
                if pending["delivery"]:
                    request, inputs, _ = pending["delivery"]
                    if file_digest(request.path) != request.disk_digest or inputs != _inputs(request.spec, resources):
                        raise ValueError("工程文件或资源已改变，请重新生成")
            guard()
            return {"sync": _sync_summary(apply_sync(pending["plan"], guard=guard))}
        self._sync_plan = None
        if payload.get("rollback") and name == "firmware_preview":
            plan = preview_rollback(target, project_id)
            delivery = None
        else:
            if not delivery:
                raise ValueError("请先为当前工程生成独立的 LVGL 复制目录")
            request, inputs, receipt = delivery
            if file_digest(request.path) != request.disk_digest or inputs != _inputs(request.spec, resources):
                raise ValueError("工程文件或资源已改变，请重新生成")
            prior = None
            if name == "pick_firmware_receipt":
                raw = payload.get("_picked_firmware_receipt")
                if not raw or not Path(raw).is_absolute():
                    raise ValueError("请选择旧复制包的交付清单")
                prior = Path(raw)
            plan = preview_sync(request.output, target, project_id, _baselines(request.spec, resources),
                                prior_receipt=prior, export_receipt_sha256=receipt)
        summary = plan.summary()
        token = secrets.token_hex(16) if summary["can_apply"] else None
        if token:
            self._sync_plan = dict(id=token, plan=plan, context=context, target=target, delivery=delivery)
        return {"sync": _sync_summary(summary), "plan_id": token}
