"""Compile and cache the active page's WASM program and matching subset fonts."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from domain.display_profile import project_for_display
from domain.lvgl_targets import project_target
from domain.project import normalize_project, project_default_font_size, project_font_sizes, project_named_font_pairs
from infrastructure.paths import FONT_DIR, PREVIEW_CACHE_DIR
from infrastructure.project_assets import ProjectAssets
from infrastructure.publication import file_digest


@lru_cache(maxsize=2)
def _bundled_digest(path: Path, size: int, mtime_ns: int) -> str | None:
    """Hash the packaged 16 MB font once, not on every edit."""
    return file_digest(path)


def _bundled_font_digest() -> str | None:
    path = FONT_DIR / "SourceHanSansSC-Regular.otf"
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return _bundled_digest(path, st.st_size, st.st_mtime_ns)


@dataclass
class _FontSubset:
    root: Path
    profile: str
    text: str
    resources: ProjectAssets
    cancelled: threading.Event = field(default_factory=threading.Event)
    assets: list[dict] | None = None
    error: str | None = None

    def compatible(self, other: _FontSubset) -> bool:
        return (self.resources is other.resources and self.profile == other.profile
                and self.root.parent == other.root.parent and not self.cancelled.is_set())

    def available(self, required: set[tuple]) -> bool:
        if not self.assets:
            return False
        try:
            if not all(a.get("digest") and a["path"].is_file() and a["path"].stat().st_size for a in self.assets):
                return False
            return required.issubset((a["family"], a["size"], a["bpp"]) for a in self.assets)
        except OSError:
            return False


def _required_faces(sizes, bpp, named, pairs):
    faces = {("cjk", size, bpp) for size in sizes}
    faces.update((f"font:{fid}", size, depth) for fid, _, depth, *_ in named for size in pairs.get(fid, ()))
    return faces


def _named_font_signature(spec: dict[str, Any], resources: ProjectAssets) -> list[list[Any]]:
    """Identify each registered project font by id, settings and file content."""
    from domain.project import project_named_fonts

    rows: list[list[Any]] = []
    for font_id, entry in sorted(project_named_fonts(spec).items()):
        try:
            digest = file_digest(resources.font_path(str(entry.get("source") or "")))
        except (OSError, ValueError):
            digest = None
        rows.append([font_id, str(entry.get("source") or ""), entry.get("bpp", 4),
                     str(entry.get("characters") or ""), digest])
    return rows


def _pixel_edits(spec, page_name, operations):
    """Direct design edits only. Text also needs a separate glyph coverage check."""
    axes = {"x": "x", "y": "y", "width": "w", "height": "h"}
    edits = {}
    for op in operations or ():
        path = op["path"].split("/")
        if (len(path) != 6 or path[1] != "pages" or path[3] != "widgets"
                or not path[2].isdecimal() or not path[4].isdecimal()
                or op["op"] not in ("add", "replace")):
            return None
        page = spec["pages"][int(path[2])]
        if page["name"] != page_name:
            return None
        widget = page["widgets"][int(path[4])]
        if path[5] == "text":
            if (op["op"] != "replace" or widget.get("type") not in {"button", "label"}
                    or not isinstance(op.get("value"), str) or widget.get("text") != op["value"]
                    or spec.get("project_font") or spec.get("project_fonts")
                    or spec.get("translations") or spec.get("i18n")):
                return None
            edits.setdefault(widget["id"], {})["text"] = op["value"]
            continue
        if path[5] not in axes or type(op.get("value")) is not int:
            return None
        if path[5] == "width" and widget["type"] == "table":
            return None  # set_table also encodes a width per column
        edits.setdefault(widget["id"], {})[axes[path[5]]] = op["value"]
    return edits or None


class _PreviewRequest(NamedTuple):
    snapshot: dict
    revision: int
    page: str | None
    runtime_revision: int
    input_sequence: int
    resources: ProjectAssets
    release: str
    font_design: dict | None
    context: tuple | None
    edits: dict | None
    base_revision: int
    page_preview: bool


def _merge_pixel_edits(earlier, later):
    """Compose absolute property replacements without changing an in-flight frame."""
    merged = dict(earlier)
    for widget_id, changes in later.items():
        merged[widget_id] = {**merged.get(widget_id, {}), **changes}
    return merged


_MAX_SKIPPED_SLOTS = 128
_MAX_RETURN_PAGE_OPS = 8192


class _PreviewSlots(NamedTuple):
    """Only retain indices across skipped frames, never another program."""
    published: tuple
    compiled: tuple
    indices: tuple[int, ...]

    def extend(self, base, current, edits):
        if self.compiled != base or self.published[0] != current[0]:
            return None
        indices = set(self.indices)
        indices.update(index for index, _ in edits)
        if len(indices) > _MAX_SKIPPED_SLOTS:
            return None  # Large batches use the ordinary full program.
        return _PreviewSlots(self.published, current, tuple(sorted(indices)))

    def wire(self, program, delta):
        # Text and geometry ops are absolute. Read the final version at
        # each index, including fresh generation markers, in program order.
        edits = [(index, program["ops"][index]) for index in self.indices]
        ops = [op for _, op in edits if op["op"] in {"set_geometry", "set_text"}]
        return edits, {**delta, "base_generation": self.published[2], "ops": ops,
                       "reasons": sorted({op["op"] for op in ops})}


class PreviewCompiler:
    _skipped_preview_slots: _PreviewSlots | None = None
    _published_design_snapshot: dict | None = None
    _return_page: tuple[dict, _FontSubset, Path | None] | None = None
    _fallback_font_target: tuple[int, Path] | None = None

    def _reuse_return_page(self, request: _PreviewRequest) -> dict | None:
        """Swap a single published design page on A -> B -> A navigation."""
        cached, self._return_page = self._return_page, None
        snapshot, self._published_design_snapshot = self._published_design_snapshot, None
        frame = self._previous_design_frame
        # Localized views have their own immutable identity. A different
        # revision, a skipped frame or a runtime view breaks the chain.
        if (not request.page_preview or snapshot is not request.snapshot or not frame
                or not frame[0] or frame[1] != request.revision or not frame[2]
                or frame[0][0] == request.page or frame[0][1] != request.resources.token
                or frame[0][-1] != request.release
                or (*frame[:2], frame[2]["generation"]) != self._published_preview_base):
            return None
        mounted = getattr(self, "_preview_mounted_subset", None)
        if (not mounted or mounted.resources is not request.resources or mounted.error
                or mounted.cancelled.is_set() or frame[2] is not self._last_preview_program):
            return None
        if len(frame[2]["ops"]) <= _MAX_RETURN_PAGE_OPS:
            target = self._fallback_font_target
            required = target[1] if target and target[0] == frame[2]["generation"] else None
            self._return_page = (frame[2], mounted, required)
        if not cached:
            return None
        program, prior, expected_root = cached
        # A page can render with a covering subset while a newly typed glyph
        # on another page is being converted. Only promote it to the exact
        # full project subset requested by that generation. Its key covers
        # glyphs, faces, sizes, source digests and converter settings.
        promote = prior is not mounted
        if promote and (expected_root != mounted.root or not prior.compatible(mounted)
                        or not mounted.assets or prior.error):
            return None
        if (program.get("initial_page") != request.page or program.get("lvgl_release") != request.release
                or program.get("resource_scope") != request.resources.token
                or (mounted.assets and not mounted.available(set()))):
            return None
        # A file may change on disk even when the document has not changed.
        design = request.font_design or request.snapshot
        source = design.get("project_font", {}).get("source")
        digest = file_digest(request.resources.font_path(source)) if source else _bundled_font_digest()
        if (digest != self._preview_font_source_digest
                or _named_font_signature(design, request.resources) != self._preview_named_font_signature):
            return None
        generation = self._wasm_preview_generation + 1
        ops = [{**op, "generation": generation} if op["op"] in ("reset", "begin_page") else op
               for op in program["ops"]]
        if promote:
            # Both programs share the same immutable document. Take the
            # mounted frame's font preamble including all new asset digests.
            def font_end(items):
                end = 1  # reset, load_font*, set_default_font, ...
                while end < len(items) and items[end]["op"] == "load_font":
                    end += 1
                return end

            current = frame[2]["ops"]
            end = font_end(current)
            if end == 1:
                return None
            ops[1:font_end(ops)] = current[1:end]
        program = {**program, "generation": generation, "ops": ops}
        with self._preview_cache_lock:
            self._wasm_preview_generation = generation
            # Both pages can share the fallback while a third page's glyphs
            # are being built. Preserve its exact target across another swap.
            self._fallback_font_target = ((generation, expected_root)
                                          if expected_root is not None and not promote else None)
            self._preview_program_key = self._preview_edit_slots = self._last_preview_delta = None
            self._last_preview_program = program
        self._ensure_preview_font_mount()
        return {"preview_program": program, "preview_fonts": self._last_preview_fonts}

    def _convert_preview_fonts(self, batch: _FontSubset, design: dict) -> None:
        """One converter at a time. Completing a subset never mounts or publishes it."""
        from infrastructure.font_tools import prune_preview_font_cache
        from infrastructure.lvgl_simulator import generate_preview_font_bins

        while True:
            try:
                self._preview_font_converter.set_scope((batch.resources.token, batch.root.parent, batch.profile))
                assets = generate_preview_font_bins(design, batch.root, resources=batch.resources,
                                                    cancel_event=batch.cancelled,
                                                    preview_converter=self._preview_font_converter)
                mounted = getattr(self, "_last_preview_font_dir", None)
                prune_preview_font_cache(batch.root, mounted=mounted.parents[1] if mounted else None)
                error = None
            except Exception as exc:
                assets, error = [], str(exc) or type(exc).__name__
            with self._preview_compile_state_lock:
                batch.assets, batch.error = assets, error
                if assets and not batch.cancelled.is_set() and not self._closing:
                    self._preview_font_ready = batch
                self._preview_font_changed.notify_all()
                following = self._preview_font_next
                self._preview_font_next = None
                if not following or self._closing:
                    self._preview_font_running = None
                    return
                batch, design = following
                self._preview_font_running = batch

    def _prepare_preview_fonts(self, wanted: _FontSubset, design: dict, page_view: dict,
                               material: dict, interruptible: bool) -> _FontSubset | None:
        """Reuse complete page coverage while the full project subset catches up.

        The preview compiler is the only consumer. A newer page wakes its wait
        immediately without killing a conversion that a return visit can use.
        """
        from infrastructure.lvgl_simulator import project_text

        mounted = getattr(self, "_preview_mounted_subset", None)
        ready = getattr(self, "_preview_font_ready", None)
        bpp, named = material["bpp"], material["named"]
        required = _required_faces(material["sizes"], bpp, named, material["named_pairs"])
        fallback = None
        if interruptible:
            # The page view retains components, translations and bindings. A
            # different page may have added a new size as well as new text.
            candidates = [c for c in (mounted, ready) if c and c.compatible(wanted) and c.root != wanted.root]
            if candidates:
                page_text = set(project_text(page_view))
                page_faces = _required_faces(project_font_sizes(page_view), bpp, named,
                                             project_named_font_pairs(page_view))
                fallback = next((c for c in candidates if page_text.issubset(c.text) and c.available(page_faces)), None)
        with self._preview_compile_state_lock:
            if not hasattr(self, "_preview_font_changed"):
                from infrastructure.font_tools import PreviewFontConverter
                self._preview_font_converter = PreviewFontConverter()
                self._preview_font_changed = threading.Condition(self._preview_compile_state_lock)
                self._preview_font_running = self._preview_font_next = self._preview_font_ready = None
            if self._closing or (interruptible and self._preview_compile_pending is not None):
                return None
            running = self._preview_font_running
            if running and not running.compatible(wanted):
                running.cancelled.set()
            self._preview_font_next = None
            for cached in (self._preview_font_ready, mounted):
                if (cached and cached.compatible(wanted) and cached.root == wanted.root
                        and cached.available(required)):
                    return cached
            if running is None:
                self._preview_font_running = wanted
                threading.Thread(target=self._convert_preview_fonts, args=(wanted, design),
                                 name="preview-fonts", daemon=True).start()
            elif running.compatible(wanted) and running.root == wanted.root:
                wanted = running
            else:
                self._preview_font_next = (wanted, design)
            if fallback is not None:
                return fallback
            while wanted.assets is None and not self._closing:
                if interruptible and self._preview_compile_pending is not None:
                    return None
                self._preview_font_changed.wait()
            if self._closing or wanted.cancelled.is_set() or (interruptible and self._preview_compile_pending is not None):
                return None
            return wanted

    def _build_preview_program(self, preview_source: dict[str, Any], selected_page: str | None,
                               resources: ProjectAssets, *, font_design: dict | None = None,
                               interruptible: bool = False) -> dict[str, Any] | None:
        target = project_target(preview_source)
        if not target.wasm_preview:
            return {}
        scene: dict[str, Any] = {}
        # Web 端不再自行猜测 LVGL 行为；预览命令和交付 C 共用 v3 Typed IR。
        try:
            from codegen.v3.lower import lower_project
            from codegen.v3.preview_program import emit_preview_program
            from infrastructure.font_tools import FONT_CONVERTER, _FONT_OUTPUT_FORMAT
            from infrastructure.lvgl_simulator import project_text

            # Normalize legacy pages without copying published document roots.
            preview_spec = normalize_project(preview_source, copy_data=False)
            preview_spec["framework"] = "lvgl"
            # 仅文档内容 / 当前页变化时重建 PreviewProgram；选中、网格、辅助线不 bump generation，
            # 避免切页后点选触发整帧重同步（图片/GIF 失败会误报「同步失败 · 保留上一帧」）。
            pages = preview_spec.get("pages") or []
            wanted_page = selected_page or preview_spec.get("initial_page")
            active_page = next(
                (page for page in pages if isinstance(page, dict) and page.get("name") == wanted_page),
                pages[0] if pages else {},
            )
            # 页面级内容指纹：修改其他页面时不让当前预览做无意义 lowering / apply。
            preview_payload = {
                "lvgl_release": target.release,
                "lvgl8_gif_mode": preview_spec.get("lvgl8_gif_mode", "animate"),
                "image_format": preview_spec.get("image_format", "ARGB8888"),
                "image_formats": preview_spec.get("image_formats") or {},
                "assets_scope": resources.token,
                "screen": preview_spec.get("screen"),
                "style": preview_spec.get("style"),
                "page": active_page,
                "page_names": [page.get("name") for page in pages],
                "components": preview_spec.get("components") or [],
                "translations": preview_spec.get("translations") or preview_spec.get("i18n") or {},
                **{k: preview_spec[k] for k in ("overlays", "design_tokens", "themes", "default_theme") if k in preview_spec},
            }
            font_settings = preview_spec.get("project_font", {})
            font_design = font_design or preview_spec
            named_fonts = _named_font_signature(font_design, resources)
            if named_fonts:
                # Which ids are registered changes the program; their files change the font bins.
                preview_payload["project_fonts"] = named_fonts
            if font_settings:
                preview_payload["font"] = font_settings
                preview_payload["glyphs"] = project_text(font_design)
                preview_payload["sizes"] = project_font_sizes(font_design)
            source = font_settings.get("source")
            preview_payload["font_digest"] = file_digest(resources.font_path(source)) if source else _bundled_font_digest()
            preview_key = hashlib.sha256(
                json.dumps(preview_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            with self._preview_cache_lock:
                cached_key = getattr(self, "_preview_program_key", None)
                cached_program = getattr(self, "_last_preview_program", None)
                cached_fonts = getattr(self, "_last_preview_fonts", None)
                cached_delta = getattr(self, "_last_preview_delta", None)
            if cached_key == preview_key and isinstance(cached_program, dict):
                scene["preview_program"] = cached_program
                if cached_fonts:
                    scene["preview_fonts"] = cached_fonts
                # 缓存命中也要重新 mount：否则首次 host 未就绪 / 重启 HTTP 后字库 404 → 缺字方框。
                self._ensure_preview_font_mount()
                if isinstance(cached_delta, dict):
                    scene["preview_delta"] = cached_delta
            else:
                font_material = {
                    "lvgl_release": target.release,
                    "default_size": project_default_font_size(font_design),
                    "bpp": font_settings.get("bpp", 4),
                    "source": preview_payload.get("font_digest"),
                    "settings": font_settings,
                    "named": named_fonts,
                    "format": _FONT_OUTPUT_FORMAT,
                    "converter": FONT_CONVERTER["lv_font_conv"]["version"],
                }
                profile = json.dumps(font_material, ensure_ascii=False, sort_keys=True)
                text = preview_payload["glyphs"] if font_settings else project_text(preview_spec)
                sizes = preview_payload["sizes"] if font_settings else project_font_sizes(preview_spec)
                font_material.update(text=text, sizes=sizes, named_pairs=project_named_font_pairs(font_design))
                font_key = hashlib.sha256(
                    json.dumps(font_material, ensure_ascii=False, sort_keys=True).encode("utf-8")
                ).hexdigest()
                required_root = PREVIEW_CACHE_DIR / "font-subsets" / font_key
                subset = self._prepare_preview_fonts(
                    _FontSubset(required_root, profile, text, resources),
                    font_design, {**preview_spec, "pages": [active_page]}, font_material, interruptible)
                if subset is None:
                    return None if interruptible else {}
                if subset.error:
                    if font_settings:
                        raise ValueError(subset.error)
                    scene["preview_font_error"] = subset.error
                font_assets = subset.assets or []
                self._wasm_preview_generation = int(getattr(self, "_wasm_preview_generation", 0)) + 1
                project_ir = lower_project(preview_spec, preview_page=active_page.get("name"))
                previous_program = cached_program if isinstance(cached_program, dict) else None
                program = emit_preview_program(
                    project_ir,
                    generation=self._wasm_preview_generation,
                    page_name=wanted_page,
                    fonts=[
                        {
                            "size": item["size"],
                            "asset": item["asset"],
                            "family": item.get("family", "cjk"),
                            "digest": item.get("digest") or "",
                            "bpp": item.get("bpp", 4),
                        }
                        for item in font_assets
                    ],
                )
                scene["preview_program"] = program.to_dict()
                scene["preview_program"]["lvgl_release"] = target.release
                scene["preview_program"]["resource_scope"] = resources.token
                # Scope only the editor wire program. Portable generated
                # source and the saved DSL retain their logical references.
                for op in scene["preview_program"]["ops"]:
                    if op.get("op") == "load_image":
                        if (target.major == "8" and preview_payload["lvgl8_gif_mode"] == "first_frame"
                                and op["asset"].lower().endswith(".gif")):
                            op["first_frame"] = True
                        op["asset"] = resources.wire_name(op["asset"])
                if (previous_program and previous_program.get("initial_page") == active_page.get("name")
                        and previous_program.get("lvgl_release") == target.release
                        and previous_program.get("resource_scope") == resources.token):
                    from codegen.v3.preview_delta import build_preview_delta

                    delta = build_preview_delta(previous_program, scene["preview_program"])
                    if delta["kind"] in {"hot", "resource"}:
                        scene["preview_delta"] = {key: delta[key] for key in (
                            "kind", "generation", "base_generation", "screen", "ops", "reasons")}
                preview_fonts = [
                    {"size": item["size"], "asset": item["asset"], "url": "/assets/preview_fonts/" + item["asset"]}
                    for item in font_assets
                ] if font_assets else []
                if preview_fonts:
                    scene["preview_fonts"] = preview_fonts
                with self._preview_cache_lock:
                    self._preview_program_key = None if subset.error else preview_key
                    self._preview_mounted_subset = subset
                    self._fallback_font_target = ((self._wasm_preview_generation, required_root)
                                                  if subset.root != required_root else None)
                    self._last_preview_font_dir = subset.root / "dependencies" / "fonts" if font_assets else None
                    self._preview_font_source_digest = preview_payload.get("font_digest")
                    self._preview_named_font_signature = named_fonts
                    self._preview_font_text = None if subset.error else subset.text
                    self._preview_edit_slots = None
                    self._last_preview_program = scene["preview_program"]
                    self._last_preview_delta = scene.get("preview_delta")
                    self._last_preview_fonts = preview_fonts
                self._ensure_preview_font_mount()
        except Exception as exc:  # 无效编辑内容仍保留 DOM 降级画面和明确原因。
            scene["preview_error"] = str(exc)
        return scene

    def _schedule_preview_compile(self, spec: dict[str, Any], revision: int, *, operations=None) -> None:
        """合并高频文档更新；后台只编译最新页面，旧结果绝不覆盖当前画面。"""
        if self._closing:
            return
        requested_page = self.current_page
        requested_run_mode = bool(self.run_mode)
        requested_runtime_revision = int(self._runtime_state_revision)
        requested_input_sequence = self._run_input_sequence
        release = project_target(spec).release
        context = None
        if not requested_run_mode and not self._edit_scope and self.preview_state_mode == "default":
            context = (requested_page, self._resources.token, requested_runtime_revision, self._run_epoch, release)
        edits = _pixel_edits(spec, requested_page, operations) if context else None
        font_design = (project_for_display(spec) if requested_run_mode else spec) if spec.get("project_font") else None
        prepared = self._preview_source(spec, requested_page, requested_run_mode)
        with self._preview_compile_state_lock:
            base_revision = int(revision) - 1
            pending = self._preview_compile_pending
            if (edits and pending and pending.revision == base_revision and pending.resources is self._resources
                    and pending.context == context and pending.edits):
                edits = _merge_pixel_edits(pending.edits, edits)
                base_revision = pending.base_revision
            self._preview_compile_pending = _PreviewRequest(
                prepared,
                int(revision),
                requested_page,
                requested_runtime_revision,
                requested_input_sequence,
                self._resources,
                release,
                font_design,
                context,
                edits,
                base_revision,
                operations is None and context is not None,
            )
            if changed := getattr(self, "_preview_font_changed", None):
                changed.notify_all()
        previous = self._preview_compile_timer
        if previous is not None:
            previous.cancel()

        def start_worker() -> None:
            def worker() -> None:
                while True:
                    with self._preview_compile_state_lock:
                        pending = self._preview_compile_pending
                        self._preview_compile_pending = None
                        if pending is None or self._closing:
                            self._preview_compile_thread = None
                            return
                    (snapshot, requested_revision, requested_page, requested_runtime_revision,
                     requested_input_sequence, resources, requested_release, font_design, context, edits,
                     base_revision, page_preview) = pending
                    skipped = self._skipped_preview_slots
                    self._skipped_preview_slots = None
                    started = time.perf_counter()
                    try:
                        with self._preview_compile_lock:
                            compiled = self._reuse_return_page(pending)
                            if compiled is None:
                                compiled = self._reuse_pixel_preview(context, requested_revision, edits, snapshot, resources,
                                                                     base_revision=base_revision)
                            if compiled is None:
                                compiled = self._build_preview_program(snapshot, requested_page, resources,
                                                                       font_design=font_design, interruptible=True)
                                if compiled is None:
                                    continue  # A later page interrupted the wait for fonts.
                            self._previous_design_frame = (context, requested_revision, compiled.get("preview_program"))
                    except Exception as exc:  # noqa: BLE001
                        # A failed background build must not leave the worker
                        # pointer wedged or silently strand a later page task.
                        self.logger.exception("后台预览编译失败")
                        compiled = {"preview_error": str(exc)}
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    self._record_runtime_metric("preview_compile_ms", elapsed_ms)
                    with self._preview_compile_state_lock:
                        has_newer_request = self._preview_compile_pending is not None
                    direct = False
                    slots = None
                    op_edits = compiled.get("op_edits")
                    if op_edits and context and self._canvas_bridge.supports_preview_edits:
                        base = (context, base_revision, compiled["preview_delta"]["base_generation"])
                        current = (context, requested_revision, compiled["preview_program"]["generation"])
                        direct = base == self._published_preview_base
                        if not direct and skipped and skipped.published == self._published_preview_base:
                            slots = skipped.extend(base, current, op_edits)
                    current_runtime_revision = int(self._runtime_state_revision)
                    if (self._closing or
                        requested_revision != int(self._document.revision)
                        or resources is not self._resources
                        or requested_release != project_target(self._document.spec).release
                        or requested_page != self.current_page
                        or requested_runtime_revision != current_runtime_revision
                        or has_newer_request
                    ):
                        if direct and len(op_edits) <= _MAX_SKIPPED_SLOTS:
                            slots = _PreviewSlots(base, current, tuple(index for index, _ in op_edits))
                        self._skipped_preview_slots = slots
                        continue
                    payload = {
                        "type": "preview_program",
                        "protocol": 2,
                        "lvgl_release": requested_release,
                        "document_revision": requested_revision,
                        "runtime_revision": requested_runtime_revision,
                        "run_input_sequence": requested_input_sequence,
                        "page": requested_page,
                        "page_preview": page_preview,
                        "preview_generation": (compiled.get("preview_program") or {}).get("generation"),
                        "program": compiled.get("preview_program"),
                        "preview_delta": compiled.get("preview_delta"),
                        "preview_fonts": compiled.get("preview_fonts") or [],
                        "error": compiled.get("preview_error") or compiled.get("preview_font_error") or "",
                        "metrics": {"preview_compile_ms": round(elapsed_ms, 3)},
                    }
                    if slots:
                        op_edits, payload["preview_delta"] = slots.wire(payload["program"], payload["preview_delta"])
                        base_revision = slots.published[1]
                    if direct or slots:
                        payload.pop("program")
                        payload.update(op_edits=op_edits, resource_scope=resources.token,
                                       preview_base_revision=base_revision)
                    if self._canvas_host is not None:
                        self._canvas_host.post_json(payload)
                        self._published_preview_base = (context, requested_revision, payload["preview_generation"])
                        if context and not payload["error"] and compiled.get("preview_program"):
                            self._published_design_snapshot = snapshot

            with self._preview_compile_state_lock:
                if self._closing or self._preview_compile_timer is not timer:
                    return
                self._preview_compile_timer = None
                running = self._preview_compile_thread
                if running is not None and running.is_alive():
                    return
                self._preview_compile_thread = threading.Thread(
                    target=worker,
                    name="preview-program",
                    daemon=True,
                )
                self._preview_compile_thread.start()

        # A page change has no keystrokes to debounce. Start the program while
        # WebView2 is installing its scene, before the first selection arrives.
        geometry_only = edits and all("text" not in changes for changes in edits.values())
        timer = threading.Timer(0 if geometry_only or operations is None else 0.04, start_worker)
        timer.daemon = True
        with self._preview_compile_state_lock:
            if self._closing:
                self._preview_compile_pending = None
                return
            self._preview_compile_timer = timer
            timer.start()

    def _reuse_pixel_preview(self, context, revision, edits, spec, resources, *, base_revision=None):
        if not edits or getattr(self, "_preview_font_text", None) is None:
            return None
        from codegen.v3.preview_delta import index_edit_ops, update_indexed_ops
        previous = self._previous_design_frame
        if base_revision is None:
            base_revision = revision - 1
        if not previous or previous[:2] != (context, base_revision) or not previous[2]:
            return None
        if any("text" in changes for changes in edits.values()):
            # A new character may require a different font subset. Never reuse
            # bins on that path, even when the object's geometry is unchanged.
            from infrastructure.lvgl_simulator import project_text
            if project_text(spec) != getattr(self, "_preview_font_text", None):
                return None
        with self._preview_cache_lock:
            if previous[2] is not self._last_preview_program:
                return None
            if _named_font_signature(spec, resources) != self._preview_named_font_signature:
                return None
            # A local font can change without a DSL edit.
            source = spec.get("project_font", {}).get("source")
            digest = file_digest(resources.font_path(source)) if source else _bundled_font_digest()
            if digest != self._preview_font_source_digest:
                return None
            generation = self._wasm_preview_generation + 1
            if self._preview_edit_slots is None:
                self._preview_edit_slots = index_edit_ops(previous[2])
            result = update_indexed_ops(previous[2], edits, generation, self._preview_edit_slots)
            if result is None:
                return None
            program, delta, op_edits = result
            self._wasm_preview_generation = generation
            self._preview_program_key = None
            self._last_preview_program, self._last_preview_delta = program, delta
            return {"preview_program": program, "preview_delta": delta, "preview_fonts": self._last_preview_fonts,
                    "op_edits": op_edits}

    def _ensure_preview_font_mount(self) -> None:
        """Ensure WASM can fetch subset bins at /assets/preview_fonts/."""
        with self._preview_cache_lock:
            font_dir = getattr(self, "_last_preview_font_dir", None)
        if not font_dir:
            return
        host = self._canvas_host
        if host is not None and hasattr(host, "set_preview_font_root"):
            host.set_preview_font_root(Path(font_dir))
