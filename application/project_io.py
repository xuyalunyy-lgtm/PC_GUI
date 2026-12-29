"""Open, save, recover and export editor documents and their resources."""
from __future__ import annotations

import base64
import copy
import hashlib
import re
import json
import logging
import secrets
import threading
import time
import uuid
from tempfile import TemporaryDirectory
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from application.document_lifecycle import (
    DeferredSpecFingerprint,
    canonical_dsl_text,
    content_fingerprint,
    spec_fingerprint,
)
from application.dsl_patch import diff_docs
from application.firmware_delivery import publish_firmware_delivery
from application.editor_core import (
    CONTROL_GALLERY_EXAMPLE,
    EXAMPLE,
    ProjectDocument,
    empty_project,
)
from application.project_assets import migrate_legacy_assets, portable_asset_intents
from application.project_changes import apply_change, plan_prevalidated_change
from application.project_diagnostics import diagnose_project, has_errors
from application.compile_check import CompileCheckError, CompileSdkUnavailable, check_generated_c, compile_scope
from application.project_export import ExportVerificationError, ProjectOwnershipConflict, prepare_export
from application.project_starters import starter_project
from domain.display_profile import project_for_display
from domain.generation import resolve_generation_target
from domain.lvgl_targets import project_target, unsupported_widget_setting
from domain.project import (
    normalize_project,
    ensure_page_keyboard_links,
    validate_spec,
    widget_parent_id,
)
from infrastructure.project_assets import AssetConflict, ProjectAssets, import_project_mp4, iter_asset_refs, normalize_asset_name
from infrastructure.publication import PublicationConflict, file_digest, publish_files, recover_publication
from codegen.api import generate, verify_source


@dataclass(frozen=True)
class _ExportRequest:
    output: Path
    document: ProjectDocument
    revision: int
    spec: dict[str, Any]
    path: Path | None
    disk_digest: str | None
    resources: ProjectAssets
    compile_check: bool = False
    explicit_lvgl_release: str | None = None
    takeover_output: bool = False


@dataclass(frozen=True)
class _PreflightRequest:
    payload: dict[str, Any]
    spec: dict[str, Any]
    revision: int
    open_revision: int
    resources: ProjectAssets
    has_draft: bool
    cancelled: threading.Event


class ProjectIO:
    def _needs_file_dialog(self, title: str) -> dict[str, Any]:
        """Every file dialog belongs to the desktop host, which adds the choice to the payload."""
        message = f"{title}：没有收到文件对话框的选择，请重新操作"
        self._set_status(message)
        return {"ok": False, "needs_file_dialog": True, "error": message}

    def _project_archive(self, payload, *, unpack):
        from application.project_archive import pack_project, unpack_project
        if not self._desktop_file_io:
            raise ValueError("工程归档需要桌面文件访问")
        if unpack:
            blocked = self._guard_dirty_replace(payload)
            if blocked:
                return blocked
            if not (payload.get("_picked_archive_src") and payload.get("_picked_archive_dest")):
                return self._needs_file_dialog("导入工程包")
            src = Path(str(payload["_picked_archive_src"]))
            dest = Path(str(payload["_picked_archive_dest"]))
            return self._command_open_file({**payload, "path": str(unpack_project(src, dest))})
        flushed = self._flush_pending_edits(payload)
        if not flushed.get("ok"):
            return flushed
        if not payload.get("_picked_archive_dst"):
            return self._needs_file_dialog("导出工程包")
        dst = Path(str(payload["_picked_archive_dst"]))
        return {"ok": True, "path": str(pack_project(self._document.spec, self._resources, dst))}

    def _install_native_sdk(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Install the companion Native SDK from the archive the host's file dialog picked.

        Installing without a checksum is never a page flag: it needs the one-time
        token this kernel issued for the archive whose checksum it found missing.
        """
        if not self._desktop_file_io:
            raise ValueError("安装 Native SDK 需要桌面编辑器")
        token = str(payload.get("unverified_token") or "")
        archive = "" if token else str(payload.get("_picked_sdk_archive") or "").strip()
        if not token and not archive:
            return {"ok": False, "cancelled": True}
        if getattr(self, "_sdk_install_thread", None) is not None:
            return {"ok": False, "busy": True, "error": "Native SDK 正在安装，请稍候"}
        allow_unverified = bool(token)
        if token:
            archive = str(self._redeem_unverified_sdk_grant(token))
        if self._on_ui is None:
            result = self._grant_unverified_sdk(self._run_native_sdk_install(Path(archive), allow_unverified), Path(archive))
            if result.get("ok"):
                self._native_sdk_missing = False
            return result
        # Extracting and hashing a few hundred MB takes a while: never under the command lock.
        self._set_status("正在校验并安装 Native SDK，可能需要一两分钟…")
        worker = threading.Thread(target=self._finish_native_sdk_install,
                                  args=(payload.get("request_id"), Path(archive), allow_unverified),
                                  name="native-sdk-install", daemon=True)
        self._sdk_install_thread = worker
        try:
            worker.start()
        except RuntimeError:
            self._sdk_install_thread = None
            raise
        return {"ok": True, "pending": True, "_defer_command_result": True}

    @staticmethod
    def _archive_fingerprint(archive: Path) -> tuple[int, int] | None:
        try:
            stat = archive.stat()
        except OSError:
            return None
        return stat.st_size, stat.st_mtime_ns

    def _grant_unverified_sdk(self, result: dict[str, Any], archive: Path) -> dict[str, Any]:
        """Let the user's "install anyway" apply to exactly this unchanged archive, once."""
        self._sdk_unverified_grant = None
        if result.get("checksum_missing"):
            token = secrets.token_urlsafe(24)
            self._sdk_unverified_grant = token, archive, self._archive_fingerprint(archive)
            result["unverified_token"] = token
        return result

    def _redeem_unverified_sdk_grant(self, token: str) -> Path:
        grant = getattr(self, "_sdk_unverified_grant", None)
        self._sdk_unverified_grant = None
        if grant is None or not secrets.compare_digest(grant[0], token):
            raise ValueError("未校验安装的确认已失效，请重新选择 Native SDK 离线包")
        _, archive, fingerprint = grant
        if fingerprint is None or self._archive_fingerprint(archive) != fingerprint:
            raise ValueError(f"Native SDK 离线包在确认后已改变，请重新选择：{archive}")
        return archive

    @staticmethod
    def _run_native_sdk_install(archive: Path, allow_unverified: bool) -> dict[str, Any]:
        from infrastructure.native_sdk import NativeSdkChecksumMissing, install_native_sdk_archive
        try:
            result = install_native_sdk_archive(archive, require_checksum=not allow_unverified)
        except NativeSdkChecksumMissing as exc:
            return {"ok": False, "checksum_missing": True, "archive": str(archive), "error": str(exc)}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "installed_dir": result["installed_dir"], "targets": result["targets"],
                "file_count": result["file_count"]}

    def _finish_native_sdk_install(self, request_id: Any, archive: Path, allow_unverified: bool) -> None:
        try:
            result = self._run_native_sdk_install(archive, allow_unverified)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("安装 Native SDK 失败")
            result = {"ok": False, "error": str(exc)}
        with self._command_lock:
            self._sdk_install_thread = None
            self._grant_unverified_sdk(result, archive)
            if result.get("ok"):
                self._native_sdk_missing = False
                self._set_status("Native SDK 已安装，可以重新执行原生验证")
            elif not result.get("checksum_missing"):
                self._set_status(f"安装 Native SDK 失败: {result.get('error')}")
            if self._closing or self._on_ui is None:
                return
            result.update(command="install_native_sdk", request_id=request_id)
            self._on_ui({"type": "command_result", "result": result})
            self._on_ui(self.format_ui_message(self.ui_state(include_scene=False, include_code=False)))

    def _asset_settings(self, payload):
        spec = self._settings_project(payload)
        if "image_format" in payload:
            if name := payload.get("asset"):
                overrides = spec.setdefault("image_formats", {})
                if payload["image_format"] == "inherit":
                    overrides.pop(name, None)
                else:
                    overrides[name] = payload["image_format"]
            else:
                spec["image_format"] = payload["image_format"]
        if "font" in payload:
            font = dict(payload["font"])
            if payload.get("import_font"):
                if not self._desktop_file_io or not self._resources.project_dir:
                    raise ValueError("请先保存工程，再导入本地字体")
                if not payload.get("_picked_font"):
                    return self._needs_file_dialog("导入项目字体")
                src = Path(str(payload["_picked_font"]))
                from PIL import ImageFont
                ImageFont.truetype(str(src), 14)
                digest = file_digest(src)
                name = "fonts/" + src.name
                dest = self._resources.font_path(name, must_exist=False)
                if (old := file_digest(dest)) not in (None, digest):
                    name = f"fonts/{src.stem}-{digest[:12]}{src.suffix.lower()}"
                    dest = self._resources.font_path(name, must_exist=False)
                    old = file_digest(dest)
                    if old not in (None, digest):
                        raise ValueError(f"已存在不同内容的字体：{name}")
                font["source"] = name
                validate_spec({**spec, "project_font": font})
                publish_files({dest: (old, src)}, output=dest.parent, source_digests={dest: digest})
            elif font.get("source"):
                self._resources.font_path(font["source"])
            if font:
                spec["project_font"] = font
            else:
                spec.pop("project_font", None)
        self._commit_project_setting(spec)
        return self._resource_report()

    def _add_project_font(self, payload: dict[str, Any]) -> dict[str, Any]:
        spec = self.read_spec()
        if not self._desktop_file_io or not self._resources.project_dir:
            raise ValueError("请先保存工程，再导入命名字体")
        if not payload.get("_picked_font"):
            return self._needs_file_dialog("添加工程字体")
        src = Path(str(payload["_picked_font"]))
        from PIL import ImageFont
        ImageFont.truetype(str(src), 14)
        digest = file_digest(src)
        name = "fonts/" + src.name
        dest = self._resources.font_path(name, must_exist=False)
        if (old := file_digest(dest)) not in (None, digest):
            name = f"fonts/{src.stem}-{digest[:12]}{src.suffix.lower()}"
            dest = self._resources.font_path(name, must_exist=False)
            old = file_digest(dest)
            if old not in (None, digest):
                raise ValueError(f"已存在不同内容的字体：{name}")
        raw_id = str(payload.get("id") or src.stem).strip().lower()
        fid = re.sub(r"[^a-z0-9_]+", "_", raw_id).strip("_")
        if not fid or not fid[0].isalpha():
            fid = "f_" + (fid or "custom")
        fid = fid[:32]
        fonts = list(spec.get("project_fonts") or [])
        existing_ids = {str(e.get("id")) for e in fonts if isinstance(e, dict)}
        base_fid = fid
        idx = 2
        while fid in existing_ids:
            fid = f"{base_fid[:28]}_{idx}"
            idx += 1
        bpp = int(payload.get("bpp", 4))
        label = str(payload.get("label") or src.stem).strip() or fid
        entry = {"id": fid, "label": label, "source": name, "bpp": bpp}
        fonts.append(entry)
        validate_spec({**spec, "project_fonts": fonts})
        publish_files({dest: (old, src)}, output=dest.parent, source_digests={dest: digest})
        spec["project_fonts"] = fonts
        self._commit_project_setting(spec)
        self._set_status(f"已添加字体：{label} ({fid})")
        return self._resource_report()

    def _remove_project_font(self, payload: dict[str, Any]) -> dict[str, Any]:
        fid = str(payload.get("id") or "").strip()
        if not fid:
            raise ValueError("缺少字体 ID")
        spec = self.read_spec()
        fonts = [e for e in (spec.get("project_fonts") or []) if not (isinstance(e, dict) and e.get("id") == fid)]
        if fonts:
            spec["project_fonts"] = fonts
        else:
            spec.pop("project_fonts", None)
        for scope_key in ("pages", "components"):
            for scope in spec.get(scope_key) or []:
                for widget in scope.get("widgets") or []:
                    if isinstance(widget.get("style"), dict) and widget["style"].get("font_id") == fid:
                        widget["style"].pop("font_id", None)
                    for entry in widget.get("styles") or []:
                        rule_props = entry.get("props") if isinstance(entry, dict) else None
                        if isinstance(rule_props, dict) and rule_props.get("font_id") == fid:
                            rule_props.pop("font_id", None)
        self._commit_project_setting(spec)
        self._set_status(f"已移除字体：{fid}")
        return self._resource_report()

    def _start_generate_async(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._generate_thread is not None:
            return {"ok": False, "error": "生成正在进行，请稍候", "busy": True}
        request = self._capture_export(payload.get("folder"), payload)
        if isinstance(request, dict):
            return request
        if self._on_ui is None:
            return self._publish_export(request)

        request_id = str(payload.get("request_id") or f"generate-{time.monotonic_ns()}")
        self._set_status("正在生成文件…")
        worker = threading.Thread(target=self._run_generate_async, args=(request_id, request),
                                  name="editor-generate", daemon=True)
        self._generate_thread = worker
        try:
            worker.start()
        except RuntimeError:
            self._generate_thread = None
            raise
        return {"ok": True, "pending": True, "_defer_command_result": True}

    def _run_generate_async(self, request_id: str, request: _ExportRequest) -> None:
        try:
            result = self._publish_export(request)
        except Exception as exc:
            self.logger.exception("异步生成失败")
            result = {"ok": False, "error": str(exc), "open_issues": True}
        with self._command_lock:
            self._generate_thread = None
            if self._closing or self._on_ui is None:
                return
            result.update(command="generate", request_id=request_id)
            # Always resolve the request, even if the user opened another
            # project. Never attach the old export's issues to the new one.
            self._on_ui({"type": "command_result", "result": result})
            if (self._document is request.document and self._document.revision == request.revision
                    and self._resources is request.resources):
                self._last_command_result = result
                state = self.ui_state(include_scene=False, include_analysis=True, include_code=False)
                self._on_ui(self.format_ui_message(state))

    def _import_video(self, payload: dict) -> dict:
        if not self._desktop_file_io:
            raise ValueError("请使用桌面编辑器选择本地 MP4 文件")
        spec = self._settings_project(payload)
        if spec.get("framework") != "lvgl":
            raise ValueError("视频播放需要 LVGL 工程")
        if self._edit_scope or payload.get("page", self.current_page) != self.current_page:
            raise ValueError("请在当前页面中添加视频")
        widgets = self._active_widgets(spec)
        replace_id = payload.get("replace_id")
        if replace_id:
            video = next((w for w in widgets if w["id"] == replace_id and "native_mp4" in w), None)
            if video is None or self.selected_ids != [replace_id]:
                raise ValueError("请重新选中要更换的视频")
        else:
            if any("native_mp4" in w for w in widgets):
                raise ValueError("每页只能添加一个视频；选中已有视频，在属性中点「更换视频」")
            parent = self._nest_parent_id(spec)
            if parent:
                from domain.layout_engine import resolve_page_layout
                geometry = resolve_page_layout(spec, self.current_page, copy_data=False).widgets[parent]
                area_width, area_height = max(1, geometry.w), max(1, geometry.h)
            else:
                area_width, area_height = int(spec["screen"]["width"]), int(spec["screen"]["height"])
            width = max(1, min(300, area_width, area_height * 16 // 9))
            height = max(1, width * 9 // 16)
            ids = {w["id"] for w in widgets}
            name = "video"
            index = 1
            while name in ids:
                index += 1
                name = f"video_{index}"
            video = {"id": name, "type": "container", "width": width, "height": height,
                     "x": (area_width - width) // 2, "y": (area_height - height) // 2,
                     "style": {"bg_color": "#000000", "border_width": 0, "pad_all": 0}}
            if parent:
                video["parent"] = parent
            widgets.append(video)
        target = project_target(spec)
        if target.major == "8":
            # A legacy V8 project without a pinned SDK otherwise defaults to
            # generator v1; the V8 native driver needs the v2 page API.
            spec.setdefault("lvgl_release", target.release)
            for scope in [*spec["pages"], *spec.get("components", ())]:
                for widget in scope.get("widgets", ()):
                    unsupported = unsupported_widget_setting(target.major, widget)
                    if unsupported:
                        raise ValueError(f"{scope['name']}.{widget['id']}: {unsupported[1]}")
        resolve_generation_target(spec)
        self._write_project_page_widgets(spec, widgets)
        validate_spec(spec)
        if not payload.get("_picked_video"):
            return self._needs_file_dialog("选择 MP4 视频")
        chosen = Path(str(payload["_picked_video"]))
        video["native_mp4"] = import_project_mp4(self._resources.project_dir, chosen)
        self.selected_widget = video["id"]
        self.selected_ids = [video["id"]]
        self.selected_image_widget = None
        self._commit_project_setting(spec)
        self._set_status(f"视频：{chosen.name}。可调整播放区域，点「原生验证」播放。")
        return {"ok": True}

    def _import_image(self, payload: dict) -> None:
        if "density" in payload:
            spec = self._settings_project(payload)
            density = str(payload["density"])
            widget = self._selected_widget_dict(spec)
            base = payload.get("base_asset")
            if density not in {"2", "3", "4"} or not widget or widget.get("asset") != base or not base:
                raise ValueError("请选择对应的图片控件及有效的倍率")
            base = normalize_asset_name(base)
            if payload.get("remove"):
                versions = spec.get("image_variants", {}).get(base, {})
                versions.pop(density, None)
                if not versions and base in spec.get("image_variants", {}):
                    del spec["image_variants"][base]
                if not spec.get("image_variants"):
                    spec.pop("image_variants", None)
            else:
                raw = base64.b64decode(payload["data"], validate=True)
                from io import BytesIO
                from PIL import Image
                original = self._resources.resolve(base)
                if original is None:
                    raise ValueError(f"缺少 1× 图片：{base}")
                with Image.open(original) as image, Image.open(BytesIO(raw)) as variant:
                    expected = tuple(n * int(density) for n in image.size)
                    if variant.size != expected:
                        raise ValueError(f"{density}× 图片应为 {expected[0]}×{expected[1]}，并保留相同裁切和透明边距")
                asset = self._resources.import_image(str(payload["filename"]), raw)
                spec.setdefault("image_variants", {}).setdefault(base, {})[density] = asset
            self._commit_project_setting(spec)
            return
        if self.run_mode:
            self._set_status("运行模式为只读，请切换到设计模式")
            return
        # FileReader returns asynchronously. Verify the original destination
        # before writing a file, even when both documents use the same IDs.
        scope = (self._edit_scope or {}).get("name", "")
        if (payload.get("document_open_revision", self._document_open_revision) != self._document_open_revision
                or payload.get("asset_context_token", self._resources.token) != self._resources.token
                or payload.get("target_page", self.current_page) != self.current_page
                or payload.get("target_scope", scope) != scope
                or payload.get("target_ids", self.selected_ids) != self.selected_ids):
            raise ValueError("图片导入已过期：工程、页面或选区已切换，请重新选择图片")
        filename = str(payload.get("filename") or payload.get("name") or "image.png")
        raw = payload.get("data") or payload.get("bytes") or ""
        if isinstance(raw, str):
            raw = base64.b64decode(raw)
        else:
            raw = bytes(raw or b"")
        spec = self.read_spec()
        selected = self._selected_widget_dict(spec)
        replacing = bool(payload.get("replace"))
        if replacing and (not selected or selected.get("type") != "image"
                          or (payload.get("target_widget_id") and payload["target_widget_id"] != selected["id"])):
            raise ValueError("要替换的图片已变更，请重新选择图片控件")
        asset = self._resources.import_image(filename, raw)
        if replacing:
            # A missing file may have been restored with the same name or
            # replaced externally. Its DSL reference is still identical.
            if selected.get("asset") == asset:
                self._set_project_assets(replace(self._resources, token=uuid.uuid4().hex))
                self.render_preview()
            else:
                self.apply_widget_patch({"asset": asset})
            self._set_status(f"已导入图片 {asset}")
            return
        widgets = self._active_widgets(spec)
        screen = spec["screen"]
        _prefix, _text, width, height = self._widget_place_defaults("image", spec, asset)
        parent = self._nest_parent_id(spec)
        if parent:
            from domain.layout_engine import resolve_page_layout
            siblings = [item for item in widgets if widget_parent_id(item) == parent]
            host = resolve_page_layout(spec, {"widgets": widgets}, copy_data=False).widgets[parent]
            x = min(8 + ((len(siblings) % 3) * 12), max(0, host.w - width))
            y = min(8 + ((len(siblings) // 3) * 28), max(0, host.h - height))
        else:
            x = min(8 + ((len(widgets) % 3) * 12), max(0, int(screen["width"]) - width))
            y = min(8 + ((len(widgets) // 3) * 42), max(0, int(screen["height"]) - height))
        self._insert_placed_widget("image", x, y, asset=asset, parent=parent)
        self._set_status(f"已导入并添加图片 {asset}")

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)
        self._schedule_recovery_draft()

    def _document_title(self) -> str:
        if self._document_path is not None:
            return self._document_path.name
        return "未命名工程"

    def _current_fingerprint(self, *, canonical_text: str | None = None) -> str:
        doc_rev = self._document.revision
        cached = getattr(self, "_cached_spec_fingerprint", None)
        if canonical_text is None and cached is not None and cached[0] == doc_rev and cached[1] is self._document.spec:
            return cached[2]
        if canonical_text is not None:
            digest = content_fingerprint(canonical_text)
        else:
            digest = spec_fingerprint(self._document.spec)
        self._cached_spec_fingerprint = (doc_rev, self._document.spec, digest)
        return digest

    def _refresh_dirty_from_baseline(self, *, canonical_text: str | None = None) -> None:
        # Undo/redo shares immutable branches with the saved document. A
        # different value proves an edit without formatting the whole DSL.
        # Equal values still require the byte check (key order, 1 vs 1.0).
        was_dirty = self._dirty
        saved = self._saved_spec
        baseline = self._saved_fingerprint
        if canonical_text is None and saved is not None and saved != self._document.spec:
            self._dirty = True
        elif canonical_text is None and isinstance(baseline, DeferredSpecFingerprint) and baseline.shares_fields(self._document.spec):
            self._dirty = bool(self._dsl_draft)
        else:
            if isinstance(baseline, DeferredSpecFingerprint):
                baseline = baseline.resolve()
            current = self._current_fingerprint(canonical_text=canonical_text)
            self._dirty = current != baseline or bool(self._dsl_draft)
        if was_dirty and not self._dirty:
            self._recovery.discard_current_draft()
        else:
            self._schedule_recovery_draft()

    def _capture_save_baseline(self, *, path: Path | None, disk_digest: str | None = None) -> None:
        if self._dirty or self._dsl_draft:
            self._recovery.discard_current_draft()
        self._document_path = Path(path).absolute() if path else None
        # Opening a project need not pretty-print the entire DSL. A pending
        # draft retains this baseline even if another project is opened.
        self._cached_spec_fingerprint = None
        self._saved_fingerprint = DeferredSpecFingerprint(self._document.spec)
        self._saved_spec = self._saved_fingerprint.spec
        self._disk_fingerprint = disk_digest if disk_digest is not None or path is None else file_digest(path)
        self._dsl_draft = None
        self._dirty = False

    def _schedule_recovery_draft(self) -> bool:
        recovery = getattr(self, "_recovery", None)
        if recovery is None:
            return False
        try:
            recovery.schedule(
                document=self._document.spec,
                dsl_draft=self._dsl_draft,
                document_path=self._document_path,
                current_page=self.current_page,
                dirty=bool(self._dirty),
                saved_fingerprint=self._saved_fingerprint or None,
                disk_fingerprint=self._disk_fingerprint,
                asset_workspace=(self._resources.image_dir.parent.name if self._document_path is None else None),
            )
        except (OSError, RuntimeError, ValueError):
            self.logger.exception("无法安排恢复草稿写盘")
            return False
        return True

    def _flush_pending_edits(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        dsl_text = payload.get("dsl_text")
        user_edited = payload.get("dsl_user_edited")
        base_rev = payload.get("dsl_base_revision")
        if dsl_text is not None and user_edited is True and base_rev is not None:
            try:
                current_revision = int(base_rev) == self._document.revision
            except (ValueError, TypeError):
                current_revision = False
            if not current_revision:
                self._dsl_draft = str(dsl_text)
                self._set_dirty(True)
                return {"ok": False, "dsl_error": True, "conflict": True, "error": "DSL 草稿基于过期版本，请先比较当前工程"}
        # lean ui_state 可能不刷新前端 DSL：未声明“用户改过 DSL”且版本落后时，忽略过期回传。
        if dsl_text is not None and user_edited is False:
            dsl_text = None
        elif dsl_text is not None and user_edited is not True and base_rev is not None:
            try:
                if int(base_rev) < int(getattr(self._document, "revision", 0) or 0):
                    dsl_text = None
            except (TypeError, ValueError):
                pass
        if dsl_text is not None:
            text = str(dsl_text)
            current = self.editor.get("1.0", "end")
            if user_edited is True or text != current:
                try:
                    project = self._parse_and_validate_project(text)
                except json.JSONDecodeError as exc:
                    self._dsl_draft = text
                    self._dirty = True
                    self._schedule_recovery_draft()
                    line = getattr(exc, "lineno", None)
                    col = getattr(exc, "colno", None)
                    where = f" 第 {line} 行第 {col} 列" if line else ""
                    message = f"DSL 语法错误{where}: {exc.msg}"
                    self._set_status(message)
                    return {"ok": False, "error": message, "dsl_error": True, "line": line, "column": col}
                except ValueError as exc:
                    self._dsl_draft = text
                    self._dirty = True
                    self._schedule_recovery_draft()
                    self._set_status(f"DSL 校验失败: {exc}")
                    return {"ok": False, "error": str(exc), "dsl_error": True}
                # Deleting project_id from the DSL text must not silently give the
                # document a new identity; an explicitly edited ID is kept as typed.
                current_id = str(self._document.spec.get("project_id") or "").strip()
                if current_id and not str(project.get("project_id") or "").strip():
                    project["project_id"] = current_id
                self._apply_validated_project(project, keep_history=True)
            self._dsl_draft = None
        elif self._dsl_draft is not None:
            return {"ok": False, "dsl_error": True, "error": "尚有未解决的 DSL 草稿，请先修正或明确放弃"}
        self._refresh_dirty_from_baseline()
        return {"ok": True}

    @staticmethod
    def _check_project_framework(data: dict[str, Any], *, allow_qt_template: bool = False) -> None:
        # Older bundled templates are deliberately imported as untitled copies.
        # Never reinterpret a file, recovery snapshot or user-edited DSL as LVGL.
        framework = data.get("framework", "lvgl")
        if "format" in data and "initialPage" in data and "lvgl" in data:
            raise ValueError("这是原生 Qt 编辑器工程，请使用 LVGLStudio 打开。")
        if framework != "lvgl" and not (allow_qt_template and framework == "qt"):
            raise ValueError(f"该工程的 framework 为 {framework!r}，此编辑器只支持 LVGL 工程。")

    def _parse_and_validate_project(self, content: str, *, allow_qt_template: bool = False) -> dict[str, Any]:
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("DSL 根节点必须是对象")
        self._check_project_framework(data, allow_qt_template=allow_qt_template)
        data["framework"] = "lvgl"
        data.setdefault("lvgl_version", project_target(data).major)
        if str(data["lvgl_version"]) == "8":
            data.setdefault("lvgl_release", project_target(data).release)
        if data.get("pages") and not data.get("initial_page"):
            data["initial_page"] = str(data["pages"][0].get("name") or "main")
        # json.loads created a private tree. No published state aliases it.
        project = normalize_project(data, copy_data=False)
        project.pop("qt_version", None)  # The shared legacy normalizer also serves Qt projects.
        for page in project.get("pages") or []:
            ensure_page_keyboard_links(list(page.get("widgets") or []))
        screen = project.get("screen", {"width": 320, "height": 240})
        project["screen"] = {**screen, "width": int(screen.get("width", 320)), "height": int(screen.get("height", 240))}
        validate_spec(project)
        # Validate target policy while this is still a private candidate. A
        # rejected target must not replace the document and then break ui_state.
        resolve_generation_target(project)
        return project

    def _apply_validated_project(self, project: dict[str, Any], *, keep_history: bool = False) -> None:
        if keep_history:
            operations = diff_docs(self._document.spec, project)
            if not operations:
                return
            proposal = plan_prevalidated_change(self._document, operations)
            self._push_history()
            self._last_transaction = apply_change(self._document, proposal)
        else:
            if self._preflight_request is not None:
                self._preflight_request.cancelled.set()
            if self._run_controller.current is not None or self._simulator_process is not None:
                self._reset_lvgl_validation()
            self._end_edit_group()
            self._history.clear()
            self._redo_history.clear()
            # Opening a file changes its identity without breaking revision
            # continuity on the existing connection.
            self._document = ProjectDocument(project, revision=self._document.revision + 1)
            self._cached_spec_fingerprint = None
            self._document_open_revision = self._document.revision
            self._design_review = None
            self._canvas_locale = ""
            self._locale_cache = None
            self._last_transaction = None
            # A different project: drop the old one's generated code and the
            # generator's content-keyed caches instead of keeping them around.
            self._code_files_cache = None
            from codegen.v3.page_cache import clear_all_caches
            clear_all_caches()
        self._last_change_set = None
        self.current_page = project.get("initial_page") or (project.get("pages") or [{"name": "main"}])[0].get("name") or "main"
        self.selected_ids = []
        self.selected_widget = None
        self.selected_image_widget = None
        self._edit_scope = None
        self._definition_location_cache = None
        self.framework_var.set("lvgl")
        self.target_version_var.set(f"LVGL {project_target(project).release}")
        screen = project.get("screen", {"width": 320, "height": 240})
        self._sync_screen_state(project)
        # Opening/replacing a project starts a new runtime session.  This is
        # deliberately separate from ordinary document edits: device values
        # never become DSL content or undo history.
        self._runtime_data.reset()
        self._runtime_data.configure(project, preserve=False)
        self._runtime_commands.reset()
        self._runtime_commands.configure(project, preserve=False)
        self._runtime_data.set_active_page(project, str(self.current_page or ""))
        self._arm_runtime_timeout()
        if hasattr(self.editor, "invalidate"):
            self.editor.invalidate()
        else:
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", canonical_dsl_text(project))
        self._run_focus_id = None
        self._clear_runtime_page_state()
        self.render_preview()

    def _guard_dirty_replace(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        if self._dirty and not bool(payload.get("discard")):
            return {"ok": False, "needs_confirm": "dirty", "dirty": True}
        return None

    def _command_new_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        starter = str(payload.get("starter", "blank"))
        has_wizard_opts = any(
            payload.get(key) not in (None, "")
            for key in ("project_name", "width", "height", "lvgl_release", "board_target")
        )
        if starter == "blank" and not has_wizard_opts:
            self.new_blank_project()
        else:
            project = starter_project(
                starter,
                project_name=payload.get("project_name"),
                width=payload.get("width"),
                height=payload.get("height"),
                lvgl_release=payload.get("lvgl_release"),
            )
            self._load_text(canonical_dsl_text(project), path=None, mark_saved=True)
            board_target = str(payload.get("board_target") or "").strip()
            if board_target:
                self._session_export_settings = {"board_target": board_target, "_doc_open_rev": self._document_open_revision}
            self._set_status("已从向导新建工程" if has_wizard_opts else "已从模板新建工程")
        return {"ok": True}

    def _command_open_example(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        path = CONTROL_GALLERY_EXAMPLE if CONTROL_GALLERY_EXAMPLE.is_file() else EXAMPLE
        self._load_text(path.read_text(encoding="utf-8"), path=None, mark_saved=True)
        if payload.get("guide") and path == CONTROL_GALLERY_EXAMPLE:
            target = next((w for w in self._active_widgets(self._document.spec) if w["id"] == "save"), None)
            if target and not target.get("parent") and not target.get("locked"):
                self._select_ids([target["id"]])
                self._set_status("示例已打开，拖动「保存参数」或用方向键微调。")
                return {"ok": True, "guide": {
                    "page": self.current_page, "id": target["id"], "x": target["x"], "y": target["y"],
                    "document_open_revision": self._document_open_revision,
                }}
        self._set_status("已加载示例")
        return {"ok": True}

    def _command_open_text(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        text = str(payload.get("text") or "")
        path_raw = payload.get("path")
        path = Path(str(path_raw)).absolute() if path_raw and self._desktop_file_io else None
        digest = None
        try:
            if path is not None:
                recover_publication(document=path)
                try:
                    raw = path.read_bytes()
                except FileNotFoundError:
                    pass
                else:
                    digest = hashlib.sha256(raw).hexdigest()
                    # The page's file reader drops a UTF-8 BOM, so compare without one.
                    if raw.decode("utf-8-sig").replace("\r\n", "\n") != text.replace("\r\n", "\n"):
                        raise PublicationConflict("导入的内容与磁盘文件不同，请重新打开工程")
            self._load_text(text, path=path, mark_saved=True, disk_digest=digest, allow_qt_template=False)
            if path is not None:
                self._record_recent_project(path)
        except (ValueError, OSError) as exc:
            self._set_status(f"打开失败: {exc}")
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(path) if path else None}

    def _command_open_file(self, payload: dict[str, Any]) -> dict[str, Any]:
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式请使用“打开”导入 JSON 文件"}
        path_raw = payload.get("path")
        if not path_raw:
            return self._needs_file_dialog("打开 DSL")
        path = Path(str(path_raw))
        try:
            recover_publication(document=path)
            raw = path.read_bytes()
            # Accept a BOM (PowerShell 5, old Notepad); the CAS digest stays over the raw bytes.
            self._load_text(raw.decode("utf-8-sig"), path=path, mark_saved=True,
                            disk_digest=hashlib.sha256(raw).hexdigest())
            self._record_recent_project(path)
        except (ValueError, OSError) as exc:
            self._set_status(f"打开失败: {exc}")
            return {"ok": False, "error": str(exc)}
        self._set_status(f"已打开 {path.name}")
        return {"ok": True, "path": str(path)}

    def _command_export_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        """浏览器调试：仅导出，不视为已确认写盘。"""
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return flush
        text = canonical_dsl_text(self._document.spec)
        self._set_status("已导出（浏览器下载，未确认写盘）")
        return {"ok": True, "exported": True, "text": text, "filename": self._document_title() if self._document_path else "project.json"}

    def _set_project_assets(self, resources: ProjectAssets) -> None:
        self._resources = resources
        self._ui_analysis_cache = None
        self._ui_analysis_spec = None
        self._code_files_cache = None
        self._last_bridge_scene = None
        if self._canvas_host is not None:
            self._canvas_host.set_project_assets(resources)

    def _migrate_legacy_assets(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能迁入本地文件"}
        if payload.get("token") != self._resources.token or payload.get("base_revision") != self._document.revision:
            return {"ok": False, "error": "工程已切换或修改，请重新核对资源来源", "asset_conflict": True}
        try:
            migrate_legacy_assets(self._document.spec, self._resources, payload.get("confirmed"))
        except (ValueError, OSError) as exc:
            self._set_status(f"资源迁入失败: {exc}")
            return {"ok": False, "error": str(exc), "asset_conflict": True}
        # The DSL did not change. Rotate the resource namespace so a cached
        # missing/previous image cannot survive the confirmed migration.
        self._set_project_assets(replace(self._resources, token=uuid.uuid4().hex))
        self.render_preview()
        self._set_status("已将确认的图片迁入工程")
        return {"ok": True, "revision": self._document.revision}

    def _command_save(self, payload: dict[str, Any], *, save_as: bool) -> dict[str, Any]:
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return flush
        if not self._desktop_file_io:
            return self._command_export_download(payload)

        path = self._document_path
        if save_as or path is None:
            if not payload.get("_picked_save_path"):
                return self._needs_file_dialog("另存为")
            path = Path(str(payload["_picked_save_path"]))

        path = path.absolute()
        revision = self._document.revision
        prev_path = self._document_path
        is_save_as_copy = bool(save_as and prev_path is not None and path != prev_path)
        existing_id = str(self._document.spec.get("project_id") or "").strip()
        new_project_id: str | None = None
        spec_to_save = self._document.spec
        if is_save_as_copy or not existing_id:
            new_project_id = uuid.uuid4().hex[:16]
            spec_to_save = {**self._document.spec, "project_id": new_project_id}
        data = canonical_dsl_text(spec_to_save).encode("utf-8")
        fingerprint_before_write = hashlib.sha256(data).hexdigest()
        target = self._resources if path == self._document_path else replace(
            self._resources, image_dir=path.parent / "images", token=uuid.uuid4().hex,
        )
        try:
            recover_publication(document=path, output=path.parent)
            expected = file_digest(path)
            if path == self._document_path and not payload.get("force_overwrite") and expected != self._disk_fingerprint:
                conflict_msg = self._set_status("外部文件已变化，请选择覆盖、另存为或取消")
                return {"ok": False, "conflict": True, "path": str(path), "message": conflict_msg}
            files = portable_asset_intents(spec_to_save, self._resources, target)
            if path in files:
                raise AssetConflict(f"工程路径与图片冲突: {path}")
            files[path] = (expected, data)
            files.publish(document=path, output=path.parent)
        except AssetConflict as exc:
            self._set_status(f"保存失败: {exc}")
            return {"ok": False, "asset_conflict": True, "error": str(exc)}
        except PublicationConflict as exc:
            self._set_status(f"保存冲突: {exc}")
            return {"ok": False, "asset_conflict": True, "error": str(exc)}
        except (OSError, ValueError) as exc:
            self._set_status(f"保存失败: {exc}")
            return {"ok": False, "error": str(exc)}

        # 保存期间若文档又变了，基线只对齐已写入内容，保留未保存标记。
        # The file on disk now carries new_project_id; the in-memory document must
        # carry it too, or the next save would write the previous ID back.
        if new_project_id is not None:
            # Replace the root instead of mutating it: preview and code workers may
            # still be reading the previous root. The ID is not an edit, so the
            # revision stays and no undo step is recorded.
            self._document.spec = {**self._document.spec, "project_id": new_project_id}
            self._cached_spec_fingerprint = None
            if hasattr(self.editor, "invalidate"):
                self.editor.invalidate()
            else:
                self.editor.delete("1.0", "end")
                self.editor.insert("1.0", canonical_dsl_text(self._document.spec))
        self._document_path = path
        if target is not self._resources:
            self._set_project_assets(target)
            self.render_preview()
        self._disk_fingerprint = fingerprint_before_write
        self._saved_spec = spec_to_save
        self._saved_fingerprint = fingerprint_before_write
        self._dsl_draft = None
        current = self._current_fingerprint()
        self._dirty = current != self._saved_fingerprint
        if not self._dirty:
            self._end_edit_group()
            self._recovery.discard_current_draft()
        else:
            self._schedule_recovery_draft()
        self._set_status(f"已保存 {path.name}" + ("（仍有新修改未保存）" if self._dirty else ""))
        if path != prev_path:
            # A first save or a copy may reuse an old path. Only the current
            # unsaved document's own wizard/export choices may migrate.
            self.project_export_settings.pop(self._project_export_key(path), None)
        self._migrate_session_export_settings(path)
        self._record_recent_project(path)
        self._log(f"已保存: {path}")
        return {"ok": True, "path": str(path), "dirty": self._dirty, "revision": revision}

    def _command_request_close(self, payload: dict[str, Any]) -> dict[str, Any]:
        close_id = str(payload.get("close_request_id") or "")
        self._close_request_id = None
        self._close_snapshot = None
        if not close_id:
            return {"ok": False, "allow": False, "error": "缺少窗口关闭请求标识"}
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return {"ok": False, "allow": False, "error": flush.get("error")}
        if self._dirty:
            self._close_request_id = close_id
            self._close_snapshot = self._document, self._document.revision
            return {"ok": True, "allow": False, "needs_confirm": "dirty", "close_request_id": close_id}
        self._recovery.mark_clean_shutdown()
        return {"ok": True, "allow": True, "close_request_id": close_id}

    def _command_confirm_close(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "cancel")
        close_id = str(payload.get("close_request_id") or "")
        if close_id != self._close_request_id or self._close_snapshot is None:
            return {"ok": False, "allow": False, "error": "关闭确认已过期"}
        document, revision = self._close_snapshot
        self._close_request_id = None
        self._close_snapshot = None
        if self._document is not document or self._document.revision != revision:
            return {"ok": False, "allow": False, "error": "工程已改变，请重新关闭"}
        if action not in {"save", "discard", "cancel"}:
            return {"ok": False, "allow": False, "error": "未知的关闭操作"}
        if action == "cancel":
            return {"ok": True, "allow": False}
        if action == "save":
            saved = self._command_save(payload, save_as=False)
            if not saved.get("ok"):
                return {**saved, "allow": False}
            if self._dirty:
                return {"ok": False, "allow": False, "error": "保存后仍有未保存修改"}
        else:
            # Explicit discard supersedes pending recovery writes. Saving has
            # already cleared the draft after successful publication.
            self._recovery.discard_current_draft()
        self._recovery.mark_clean_shutdown()
        return {"ok": True, "allow": True, "close_request_id": close_id}

    def _command_restore_recovery(self, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = str(payload.get("session_id") or "")
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能恢复本地工程草稿"}
        blocked = self._guard_dirty_replace(payload)
        if blocked:
            return blocked
        try:
            draft = self._recovery.load_session_draft(session_id)
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": f"恢复草稿不可用: {exc}"}
        try:
            self._check_project_framework(draft.document)
            project = normalize_project(draft.document)
            validate_spec(project)
            path = Path(draft.document_path).absolute() if draft.document_path else None
            self._ensure_project_id(project, path)
            if path is not None:
                recover_publication(document=path)
            resources = self._resources_for_document(path)
            if path is None and draft.asset_workspace:
                # Recover ALL session originals, including a reference present
                # only in the (possibly invalid) DSL text draft.
                self._recovery.restore_asset_workspace(session_id, draft.asset_workspace, resources.image_dir)
        except (ValueError, TypeError, OSError) as exc:
            return {"ok": False, "error": f"草稿无法恢复: {exc}"}
        self._set_project_assets(resources)
        self._apply_validated_project(project, keep_history=False)
        if draft.current_page and draft.current_page != self.current_page and any(
                page.get("name") == draft.current_page for page in project.get("pages", [])):
            self._select_page(draft.current_page)
        self._document_path = path
        self._saved_spec = None  # A recovery draft carries the saved digest, not the saved root.
        self._saved_fingerprint = str(draft.saved_fingerprint or "")
        # Restoring unsaved work must not bless an external edit made since
        # the crash. Older drafts have no raw digest: require confirmation
        # before replacing an existing file rather than guessing its base.
        self._disk_fingerprint = draft.disk_fingerprint
        self._dsl_draft = draft.dsl_draft
        self._dirty = True
        durable = self._schedule_recovery_draft() and self._recovery.flush_now()
        if durable:
            self._recovery.delete_session(session_id)
            self._recovery_prompt = [item for item in (self._recovery_prompt or []) if item.get("session_id") != session_id]
            message = "已恢复草稿（未保存，不会自动覆盖原文件）"
        else:
            message = "草稿已恢复到编辑器，但新恢复副本未写入；原恢复会话已保留"
            self._log(message, logging.WARNING)
        self._set_status(message)
        self.render_preview()
        return {"ok": True, "dirty": True, "recovery_persisted": durable}

    def _command_discard_recovery(self, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = str(payload.get("session_id") or "")
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不能删除本地工程草稿"}
        try:
            self._recovery.delete_session(session_id)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"恢复会话不可用: {exc}"}
        self._recovery_prompt = [item for item in (self._recovery_prompt or []) if item.get("session_id") != session_id]
        return {"ok": True}

    def _command_dismiss_recovery(self) -> dict[str, Any]:
        # 全部忽略必须持久化，否则下次启动仍会弹出同一批草稿。
        ids = [str(item.get("session_id") or "") for item in (self._recovery_prompt or [])]
        self._recovery.ignore_sessions(ids)
        self._recovery_prompt = []
        return {"ok": True, "ignored": [item for item in ids if item]}

    def shutdown_lifecycle(self) -> None:
        with self._command_lock:
            self._closing = True
            self._shutdown_workbench()
            if self._preflight_request is not None:
                self._preflight_request.cancelled.set()
            if self._run_controller.current is not None or self._simulator_process is not None:
                self._reset_lvgl_validation()
            if self._ui_analysis_timer is not None:
                self._ui_analysis_timer.cancel()
                self._ui_analysis_timer = None
            if self._analysis_pool is not None:
                self._analysis_pool.shutdown(wait=False, cancel_futures=True)
                self._analysis_pool = None
            with self._preview_compile_state_lock:
                if self._preview_compile_timer is not None:
                    self._preview_compile_timer.cancel()
                    self._preview_compile_timer = None
                self._preview_compile_pending = None
                if changed := getattr(self, "_preview_font_changed", None):
                    self._preview_font_next = None
                    if self._preview_font_running:
                        self._preview_font_running.cancelled.set()
                    changed.notify_all()
        if converter := getattr(self, "_preview_font_converter", None):
            converter.close()
        with self._runtime_timeout_lock:
            timer = self._runtime_timeout_timer
            self._runtime_timeout_timer = None
            if timer is not None:
                timer.cancel()
        try:
            flushed = self._recovery.flush_now()
            if flushed and not self._dirty and not self._dsl_draft:
                self._recovery.mark_clean_shutdown()
            elif not flushed:
                self._log("恢复草稿写盘失败或尚未完成，未标记正常退出", logging.WARNING)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._recovery.end_session()

    def _resources_for_document(self, path: Path | None) -> ProjectAssets:
        folder = path.absolute().parent / "images" if path is not None else self._recovery.asset_workspace(uuid.uuid4().hex)
        return replace(self._resources, image_dir=folder, token=uuid.uuid4().hex)

    @staticmethod
    def _ensure_project_id(project: dict[str, Any], path: Path | None) -> None:
        if str(project.get("project_id") or "").strip():
            return
        if path is not None:
            # A legacy file on disk keeps the same ID on every reopen until it is saved.
            resolved = Path(path).resolve().as_posix().casefold()
            project["project_id"] = hashlib.sha256(f"legacy-project:{resolved}".encode("utf-8")).hexdigest()[:16]
        else:
            # Path-less content (examples, pasted JSON) must not share an ID derived
            # from its bytes, or two copies saved from one example would collide.
            project["project_id"] = uuid.uuid4().hex[:16]

    def _load_text(self, content: str, *, path: Path | None = None, mark_saved: bool = True,
                   disk_digest: str | None = None, allow_qt_template: bool = True) -> None:
        # 先读取校验，再替换文档；失败不得清空现有工程。
        project = self._parse_and_validate_project(content, allow_qt_template=allow_qt_template and path is None)
        self._ensure_project_id(project, path)
        self._set_project_assets(self._resources_for_document(path))
        self._apply_validated_project(project, keep_history=False)
        if mark_saved:
            self._capture_save_baseline(path=path, disk_digest=disk_digest)
        else:
            self._document_path = Path(path) if path else self._document_path
            self._dirty = True
            self._schedule_recovery_draft()
        self._log("已加载 DSL 内容" + (f": {path}" if path else ""))
        self._document.json_error = None

    def new_blank_project(self) -> None:
        project = {**empty_project(), "project_id": uuid.uuid4().hex[:16]}
        self._load_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", path=None, mark_saved=True)
        self._set_status("已新建空白工程")

    def _import_json_from_editor(self) -> None:
        self._import_json_from_text(self.editor.get("1.0", "end"))

    def _import_json_from_text(self, text: str) -> None:
        try:
            project = self._parse_and_validate_project(text)
        except json.JSONDecodeError as exc:
            self._document.json_error = str(exc)
            self._dsl_draft = text
            self._dirty = True
            self._schedule_recovery_draft()
            self._set_status(f"DSL 语法错误: {exc.msg}")
            return
        except ValueError as exc:
            self._document.json_error = str(exc)
            self._dsl_draft = text
            self._dirty = True
            self._schedule_recovery_draft()
            self._set_status(f"DSL 校验失败: {exc}")
            return
        self._apply_validated_project(project, keep_history=True)
        self._dsl_draft = None
        self._refresh_dirty_from_baseline()
        self._set_status("已应用 DSL")

    @staticmethod
    def _export_target_spec(spec: dict, payload: dict) -> dict:
        updated = spec
        if "lvgl_release" in payload and payload["lvgl_release"]:
            target = project_target({"lvgl_release": payload["lvgl_release"]})
            updated = {**updated, "lvgl_release": target.release, "lvgl_version": target.major}
        if payload.get("board_target"):
            from codegen.board_scaffolds import normalize_board_target
            board = normalize_board_target(payload.get("board_target"))
            updated = {**updated, "board_target": board}
        return updated

    def _preflight_export(self, payload: dict) -> dict:
        """Synchronous adapter for clients without a host message loop."""
        return self._handle_preflight_command(payload, synchronous=True)["result"]

    def _handle_preflight_command(self, payload: dict, *, cancel: bool = False, synchronous: bool = False) -> dict:
        with self._timed_command_lock("preflight_export.capture"):
            previous = self._preflight_request
            if cancel:
                key = payload.get("preflight_id")
                if previous is not None and key and key == previous.payload.get("preflight_id"):
                    previous.cancelled.set()
                return {"ok": True, "result": {"ok": True, "command": "cancel_preflight_export",
                                               "request_id": payload.get("request_id")}}
            if payload.get("document_open_revision", self._document_open_revision) != self._document_open_revision:
                return {"ok": False, "result": {"ok": False, "cancelled": True, "error": "工程已切换，请重新检查",
                                                "command": "preflight_export", "request_id": payload.get("request_id")}}
            if previous is not None:
                previous.cancelled.set()
            # Published document roots are replaced on edit. Copy the captured
            # root and perform all validation, generation and clang work off-lock.
            request = _PreflightRequest(dict(payload), self._document.spec, self._document.revision,
                                        self._document_open_revision, self._resources,
                                        self._dsl_draft is not None, threading.Event())
            self._preflight_request = request
            if self._on_ui is not None and not synchronous:
                try:
                    threading.Thread(target=self._run_preflight, args=(request, True),
                                     name="editor-preflight", daemon=True).start()
                except RuntimeError as exc:
                    self._preflight_request = None
                    return {"ok": False, "result": {"ok": False, "error": str(exc), "command": "preflight_export",
                                                    "request_id": payload.get("request_id")}}
                return {"ok": True, "result": None, "_defer_command_result": True}
        return self._run_preflight(request, False)

    def _run_preflight(self, request: _PreflightRequest, notify: bool) -> dict:
        try:
            result = self._check_preflight_snapshot(request)
        except Exception as exc:  # Always settle the client's request, including file and SDK failures.
            result = {"ok": False, "error": str(exc)}
        with self._timed_command_lock("preflight_export.publish"):
            if (request.cancelled.is_set() or self._preflight_request is not request
                    or self._document_open_revision != request.open_revision
                    or self._document.revision != request.revision or self._resources is not request.resources):
                result = {"ok": False, "cancelled": True, "error": "检查已取消或工程已修改，请重新检查"}
            if self._preflight_request is request:
                self._preflight_request = None
            result.update(command="preflight_export", request_id=request.payload.get("request_id"),
                          revision=request.revision, document_open_revision=request.open_revision)
            # A preflight belongs to its dialog only. Never publish issues or
            # status through ui_state, even on failure or after a project switch.
            if notify and not self._closing and self._on_ui is not None:
                self._on_ui({"type": "command_result", "result": result})
        return {"ok": result["ok"], "result": result}

    def _check_preflight_snapshot(self, request: _PreflightRequest) -> dict:
        payload = request.payload
        try:
            if payload.get("dsl_user_edited"):
                if payload.get("dsl_base_revision") != request.revision:
                    return {"ok": False, "error": "DSL 草稿基于过期版本，请先比较当前工程"}
                spec = self._parse_and_validate_project(payload["dsl_text"])
            elif request.has_draft:
                return {"ok": False, "error": "尚有未解决的 DSL 草稿，请先修正或放弃"}
            else:
                spec = copy.deepcopy(request.spec)
            spec = self._export_target_spec(spec, payload)
            release = project_target(spec).release
            issues = [item.to_dict() for item in diagnose_project(spec, resources=request.resources)
                      if item.level in {"error", "warning"}]
            if release == "8.4.0":
                for scope, widget, asset in iter_asset_refs(project_for_display(spec)):
                    if asset.lower().endswith(".gif"):
                        detail = ("按工程设置导出为静态首帧" if spec.get("lvgl8_gif_mode") == "first_frame"
                                  else "保留 GIF 播放，设备需启用 LV_USE_GIF=1")
                        issues.append({"level": "warning", "page_id": scope,
                                       "widget_id": widget, "message": f"{asset}：{detail}"})
            result = {"ok": True, "issues": issues, "lvgl_release": release}
            if (payload.get("compile_check") and not request.cancelled.is_set()
                    and not any(i["level"] == "error" for i in issues)):
                spec = {**spec, "lvgl_release": release}
                with TemporaryDirectory(prefix="ui-compile-") as folder:
                    root = Path(folder)
                    generate(spec, root, preserve=False, resources=request.resources)
                    result["compile_scope"] = compile_scope(release, None)
                    try:
                        check_generated_c(root, normalize_project(spec, copy_data=False), cancel_event=request.cancelled)
                    except CompileCheckError as exc:
                        issues.extend(exc.issues)
                        result["compile_check"] = "failed"
                    except CompileSdkUnavailable as exc:
                        result.update(compile_check="unavailable", compile_message=str(exc))
                    else:
                        result["compile_check"] = "passed"
            return result
        except (ValueError, TypeError, KeyError) as exc:
            return {"ok": False, "error": str(exc)}

    def _capture_export(self, folder: str | None, payload: dict[str, Any]) -> _ExportRequest | dict[str, Any]:
        """Called under the command lock, before the worker can see a newer document."""
        self._fresh_delivery = None
        if not self._desktop_file_io:
            return {"ok": False, "error": "浏览器调试模式不写入生成目录，请使用桌面编辑器或 CLI 生成"}
        flush = self._flush_pending_edits(payload)
        if not flush.get("ok"):
            return {**flush, "open_issues": True}
        if not folder:
            # The page asks the host for a folder (pick_output_folder) first.
            return {"ok": False, "requires_folder": True, "error": "请先选择生成文件的存放目录"}
        spec = self._export_target_spec(self._document.spec, payload)
        if "lvgl_release" in payload:
            resolve_generation_target(spec)
        project_rel = project_target(self._document.spec).release
        requested_rel = str(payload.get("lvgl_release") or "").strip() or None
        explicit_rel = requested_rel if (requested_rel and requested_rel != project_rel) else None
        return _ExportRequest(Path(folder).absolute(), self._document, self._document.revision,
                               spec, self._document_path, self._disk_fingerprint, self._resources,
                               bool(payload.get("compile_check")), explicit_rel,
                               bool(payload.get("takeover_output")))

    def _publish_export(self, request: _ExportRequest) -> dict[str, Any]:
        release = project_target(request.spec).release
        scope = None
        project_issues_apply = project_target(request.document.spec).release == release
        def current() -> None:
            # The command lock spans the version check and commit. The input
            # file may still change independently until the publication guard.
            if request.path is not None and file_digest(request.path) != request.disk_digest:
                raise PublicationConflict("磁盘上的工程已改变；请重新打开或保存后再生成")

        try:
            inputs = self._start_workbench_export(request)
            recover_publication(document=request.path, output=request.output)
            issues = diagnose_project(request.spec, resources=request.resources,
                                      generator=self._generator_api_version(request.spec), revision=request.revision)
            warnings = sum(issue.level == "warning" for issue in issues)
            if has_errors(issues):
                errors = sum(issue.level == "error" for issue in issues)
                first = next(issue for issue in issues if issue.level == "error")
                message = f"生成 LVGL {release} 已阻止：{errors} 个错误（警告 {warnings}）。{first.message}"
                result = {"ok": False, "blocked": True, "error": message, "open_issues": project_issues_apply,
                          "errors": errors, "warnings": warnings}
            else:
                spec = request.spec
                if spec.get("framework") == "lvgl" and "lvgl_release" not in spec and resolve_generation_target(spec) >= 2:
                    # The picker also resolves major-only projects to a device SDK.
                    # Give the emitter the same target so it includes the device fonts.
                    spec = {**spec, "lvgl_release": release}
                def compile_stage(stage):
                    nonlocal scope
                    board_config = request.output / "lv_conf.h"
                    config = board_config if board_config.is_file() else None
                    scope = compile_scope(release, config)
                    check_generated_c(stage, normalize_project(spec, copy_data=False), config=config)
                    return scope
                proj_rel = project_target(request.document.spec).release
                with prepare_export(request.output, spec,
                                    emit=lambda stage: generate(spec, stage, preserve=True, resources=request.resources),
                                    verify=verify_source, compile_check=compile_stage if request.compile_check else None,
                                    allow_takeover=request.takeover_output) as delivery:
                    with self._command_lock:
                        if (self._closing or self._document is not request.document or self._resources is not request.resources
                                or self._document.revision != request.revision or self._document_path != request.path):
                            raise PublicationConflict("工程在生成期间已更改；未发布旧版本")
                        if request.path in delivery.files:
                            raise PublicationConflict("导出文件与工程 JSON 路径重叠")
                        publish_files(delivery.files, document=request.path, output=request.output, guard=current)
                        self._record_export_settings(
                            folder=request.output,
                            board_target=request.spec.get("board_target"),
                            lvgl_release=request.explicit_lvgl_release,
                            project_lvgl_release=proj_rel,
                            compile_check=request.compile_check,
                            document_path=request.path,
                        )
                        self.generation_view.delete("1.0", "end")
                        self.generation_view.insert("1.0", "\n".join(str(p.relative_to(request.output)) for p in delivery.paths))
                        override_note = f"（按覆盖版本，工程为 {proj_rel}）" if release != proj_rel else ""
                        warn_note = f"（含 {warnings} 个警告）" if warnings else ""
                    # The primary output has committed. A separate copy package
                    # owns its rollback boundary and may be retried independently.
                    copy_result = publish_firmware_delivery(request.output, delivery)
                    message = f"已生成文件：LVGL {release}{override_note}{warn_note}"
                    if "delivery_error" in copy_result:
                        message += " · 复制目录未更新：" + copy_result["delivery_error"]
                    elif "delivery_path" in copy_result:
                        message += " · 复制目录 " + copy_result["delivery_path"]
                    if scope:
                        message += " · " + scope["summary"]
                    with self._command_lock:
                        if self._document is request.document and self._document.revision == request.revision:
                            if "delivery_path" in copy_result and "delivery_error" not in copy_result:
                                self._remember_workbench_export(request, inputs, delivery)
                            self._set_status(message)
                return {"ok": True, "path": str(request.output), "revision": request.revision, "lvgl_release": release,
                        **copy_result,
                        **({"project_lvgl_release": proj_rel} if release != proj_rel else {}),
                        **({"compile_check": "passed", "compile_scope": scope} if scope else {}),
                        "warnings": warnings, "open_issues": bool(warnings) and project_issues_apply}
        except (OSError, ValueError) as exc:
            result = {"ok": False, "error": str(exc), "open_issues": project_issues_apply}
            if scope:
                result["compile_scope"] = scope
                if isinstance(exc, (CompileCheckError, CompileSdkUnavailable)):
                    result["compile_check"] = "unavailable" if isinstance(exc, CompileSdkUnavailable) else "failed"
            if isinstance(exc, ExportVerificationError):
                result["failed_files"] = exc.failed_files
            if isinstance(exc, CompileCheckError):
                result.update(issues=exc.issues, open_issues=True)
            if isinstance(exc, ProjectOwnershipConflict):
                result.update(
                    project_mismatch=True,
                    needs_export_dialog=True,
                    owner_project=exc.owner_project,
                    output_folder=str(request.output),
                )
            if isinstance(exc, PublicationConflict):
                result["conflict"] = True
        with self._command_lock:
            if self._document is request.document and self._document.revision == request.revision:
                self._set_status(f"生成失败: {result['error']}")
            self._log(f"生成失败: {result['error']}")
        return result

    def generate_files(self, folder: str | None = None, *, dsl_text: str | None = None) -> dict[str, Any]:
        with self._command_lock:
            request = self._capture_export(folder, {"dsl_text": dsl_text})
        return request if isinstance(request, dict) else self._publish_export(request)
