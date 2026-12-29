#!/usr/bin/env python3
"""Shared code generation pipeline, ROM const-style tables, and delivery collector.

Unifies the pre-emission target preparation, Flash/ROM const style table emission,
write-if-changed delivery tracking, in-memory source caching, and stale output
cleanup across Generator API v2, v3, and v4.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codegen.cwriter import CWriter
from codegen.preview_hooks import LivePreview, PreviewHooks
from codegen.device_requirements import device_manifest
from codegen.project_files import delivery_files, ordinary_child, write_generated, write_user_files
from domain.display_profile import project_for_display
from domain.lvgl_targets import project_target, unsupported_widget_setting
from domain.project import normalize_project, validate_project, validate_spec
from domain.simulator_data import without_simulator_data
from infrastructure.assets import materialize_dependencies
from infrastructure.project_assets import ProjectAssets

# lv_text_align_t, in declaration order (lv_text.h in LVGL 9.5, lv_txt.h in 8.4).
# The device emitters spell the C token; the WASM preview receives the number.
TEXT_ALIGN_CODES = {"auto": 0, "left": 1, "center": 2, "right": 3}
_TEXT_ALIGN_TOKENS = {name: f"LV_TEXT_ALIGN_{name.upper()}" for name in TEXT_ALIGN_CODES}


def text_align_token(value: Any) -> str:
    token = _TEXT_ALIGN_TOKENS.get(str(value).lower())
    if not token:
        raise ValueError(f"unsupported text_align '{value}'")
    return token


# Local style setters LVGL 9 renamed; LVGL 8.4 only has the old names.
LVGL8_STYLE_SETTERS = {"transform_rotation": "transform_angle", "transform_scale": "transform_zoom"}


def local_style_calls(props: Mapping[str, Any], lvgl_version: str = "9") -> list[tuple[str, str]]:
    """``(property, C value)`` pairs for ``lv_obj_set_style_<property>`` from plain DSL style values.

    Colours, text_align, bg_grad_dir and numbers are converted; LVGL 8 gets its
    own setter names, and its single zoom for transform_scale_x/y (which must
    then be equal).  Callers handle fonts, design tokens and part-specific keys.
    """
    calls = []
    v8 = str(lvgl_version) == "8"
    for key, value in props.items():
        if key.endswith("_color"):
            expr = f"lv_color_hex(0x{str(value)[1:].upper()})"
        elif key == "text_align":
            expr = text_align_token(value)
        elif key == "bg_grad_dir":
            expr = f"LV_GRAD_DIR_{str(value).upper()}"
        else:
            expr = str(int(value))
        if v8 and key in {"transform_scale_x", "transform_scale_y"}:
            if props.get("transform_scale_x", 256) != props.get("transform_scale_y", 256):
                raise ValueError("LVGL 8 仅支持等比缩放，请使用 transform_scale")
            if key == "transform_scale_y" and "transform_scale_x" in props:
                continue
            key = "transform_scale"
        calls.append((LVGL8_STYLE_SETTERS.get(key, key) if v8 else key, expr))
    return calls

_LVGL9_STYLE_PROP_MAP = {
    "shadow_ofs_x": "shadow_offset_x",
    "shadow_ofs_y": "shadow_offset_y",
}


def lvgl_style_prop_name(name: str, lvgl_version: str = "9") -> str:
    """Map canonical DSL style property name to the target LVGL C property name."""
    if str(lvgl_version) != "8":
        return _LVGL9_STYLE_PROP_MAP.get(name, name)
    return name


def _iter_pool_entries(props: Any) -> Iterable[tuple[str, Any]]:
    if isinstance(props, Mapping):
        return props.items()
    return ((prop.name, prop.value) for prop in props)


def _rgb_int(value: Any) -> int:
    rgb = getattr(value, "rgb", None)
    if isinstance(rgb, int):
        return rgb
    text = str(value).strip()
    if text.startswith("#"):
        text = text[1:]
    elif text.lower().startswith("0x"):
        text = text[2:]
    return int(text, 16)


# One const style in flash that centers a child in its parent. Buttons' and
# arcs' labels use it instead of lv_obj_center(), which stores align, x and y
# as three local style properties per label on the LVGL heap (about 28 B each
# on LVGL 9.5, measured). Defined in ui_styles.c, declared in ui_styles.h.
CENTER_STYLE_POOL = {"center": {"align": "center"}}
CENTER_STYLE = "ui_style_center"


def include_styles_header(source: CWriter, at: int, *, pooled: bool) -> None:
    """Include ui_styles.h at ``at`` if the file uses a pooled style or the centering style."""
    if pooled or source.mentions(CENTER_STYLE, since=at):
        source.insert_line(at, '#include "ui_styles.h"')


def emit_gif_source(source: CWriter, obj: str, symbol: str) -> None:
    """Start an LVGL 9 GIF; an opaque one decodes into a half-size RGB565 buffer on 16-bit displays.

    The asset converter marks a GIF that can never show transparency with
    LV_COLOR_FORMAT_RAW and any other with RAW_ALPHA (lvgl_assets.gif_is_opaque).
    """
    source.directive("#if LV_COLOR_DEPTH == 16")
    source.line(f"lv_gif_set_color_format({obj}, {symbol}.header.cf == LV_COLOR_FORMAT_RAW "
                f"? LV_COLOR_FORMAT_RGB565 : LV_COLOR_FORMAT_ARGB8888);")
    source.directive("#else")
    source.line(f"lv_gif_set_color_format({obj}, LV_COLOR_FORMAT_ARGB8888);")
    source.directive("#endif")
    source.line(f"lv_gif_set_src({obj}, &{symbol});")


def center_in_parent(source: CWriter, obj: str) -> None:
    """Center ``obj`` in its parent with the shared const style (no heap)."""
    # LVGL 8 takes a non-const lv_style_t *; the cast is harmless on LVGL 9.
    source.line(f"lv_obj_add_style({obj}, (lv_style_t *)&{CENTER_STYLE}, LV_PART_MAIN);")


def emit_const_style_tables(
    source: CWriter,
    pools: Mapping[str, Any],
    *,
    lvgl_version: str = "9",
    external: bool = False,
    embed_font: bool = False,
    origins: Mapping[str, tuple[str, str]] | None = None,
) -> None:
    """Emit zero-RAM Flash/ROM const LVGL style tables shared by v2/v3/v4.

    Each pool emits a ``static const lv_style_const_prop_t ui_style_<id>_props[]``
    array and ``static LV_STYLE_CONST_INIT(ui_style_<id>, ...)`` declaration so
    pooled styles consume zero heap/BSS RAM and require no runtime init function.
    """
    if not pools:
        return
    is_v8 = str(lvgl_version) == "8"
    source.line("#if LVGL_VERSION_MAJOR == 8 || LV_VERSION_CHECK(9, 2, 0)")
    source.line("#define UI_STYLE_PROPERTY(id) (id)")
    source.line("#else")
    source.comment("LVGL 9.0/9.1 store pointers to property IDs in const styles.")
    source.line("#define UI_STYLE_PROPERTY(id) (&(const lv_style_prop_t){ (id) })")
    source.line("#endif")
    for name, props in pools.items():
        if origins:
            path, widget_id = origins[name]
            source.source_marker(path, entity="style", object_id=widget_id)
        var = f"ui_style_{name}"
        with source.block(f"static const lv_style_const_prop_t {var}_props[] =", suffix=";"):
            for key, value in _iter_pool_entries(props):
                if key == "font_symbol":
                    source.line(f"{{ UI_STYLE_PROPERTY(LV_STYLE_TEXT_FONT), {{ .ptr = &{value} }} }},")
                    continue
                if key == "font_size":
                    size = int(value)
                    if not embed_font:
                        source.line(f"#if defined(LV_FONT_MONTSERRAT_{size}) && LV_FONT_MONTSERRAT_{size}")
                    font = f"ui_project_font_{size}" if embed_font else f"lv_font_montserrat_{size}"
                    source.line(f"{{ UI_STYLE_PROPERTY(LV_STYLE_TEXT_FONT), {{ .ptr = &{font} }} }},")
                    if not embed_font:
                        source.line("#endif")
                    continue
                if key.endswith("_color"):
                    rgb = _rgb_int(value)
                    channels = f"0x{(rgb >> 16) & 255:02X}, 0x{(rgb >> 8) & 255:02X}, 0x{rgb & 255:02X}"
                    field_expr = f".color = LV_COLOR_MAKE({channels})"
                elif key == "bg_grad_dir":
                    field_expr = f".num = LV_GRAD_DIR_{value.upper()}"
                elif key == "align":
                    field_expr = f".num = LV_ALIGN_{str(value).upper()}"
                elif key == "text_align":
                    field_expr = f".num = {text_align_token(value)}"
                else:
                    field_expr = f".num = {int(value)}"
                if key == "pad_all":
                    prop_keys = ("pad_left", "pad_right", "pad_top", "pad_bottom")
                else:
                    prop_keys = (lvgl_style_prop_name(key, lvgl_version),)
                for prop_key in prop_keys:
                    source.line(f"{{ UI_STYLE_PROPERTY(LV_STYLE_{prop_key.upper()}), {{ {field_expr} }} }},")
            if not is_v8:
                source.line("LV_STYLE_CONST_PROPS_END")
        array_expr = f"{var}_props" if is_v8 else f"(void *){var}_props"
        storage = "" if external else "static "
        source.line(f"{storage}LV_STYLE_CONST_INIT({var}, {array_expr});")
    source.line("#undef UI_STYLE_PROPERTY")
    source.blank()


def format_line_array_json(payload: Mapping[str, Any], array_key: str) -> str:
    """Fast, valid, diff-friendly JSON with C-accelerated one-object-per-line arrays.

    Python's ``json.dumps(..., indent=2)`` falls back to the pure-Python encoder
    whenever ``indent`` is set. For artifacts with thousands of small dict items
    (such as ``preview_program.json`` ops or ``ui_source_map.json`` entries),
    encoding each element via the C-accelerated compact encoder cuts serialization
    time by ~10x while keeping the file clean and line-diffable.
    """
    lines: list[str] = ["{"]
    items = list(payload.items())
    last_idx = len(items) - 1
    for idx, (key, value) in enumerate(items):
        comma = "," if idx < last_idx else ""
        key_json = json.dumps(key, ensure_ascii=False)
        if key == array_key and isinstance(value, list):
            if not value:
                lines.append(f"  {key_json}: []{comma}")
            else:
                lines.append(f"  {key_json}: [")
                last_el = len(value) - 1
                encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
                for el_idx, elem in enumerate(value):
                    el_comma = "," if el_idx < last_el else ""
                    lines.append("    " + encode(elem) + el_comma)
                lines.append(f"  ]{comma}")
        else:
            val_json = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            lines.append(f"  {key_json}: {val_json}{comma}")
    lines.append("}")
    return "\n".join(lines) + "\n"


@dataclass
class PreparedGeneration:
    design_spec: dict[str, Any]
    display_spec: dict[str, Any]
    device: dict[str, Any]
    embed_lvgl_font: bool
    package_fonts: bool
    resources: ProjectAssets
    dependency_paths: list[Path] = field(default_factory=list)
    font_sources: list[str] = field(default_factory=list)


def prepare_generation_target(
    spec: dict[str, Any],
    *,
    api_version: int,
    out: Path,
    embed_lvgl_font: bool = False,
    resources: ProjectAssets | None = None,
    validate_v2_spec: bool = False,
) -> PreparedGeneration:
    """Validate, normalize once, scale for display target, and compute device manifest."""
    # Native previews already captured their series in PreviewHooks. Neither the
    # device IR/cache keys nor the project's font subsets should see raw samples.
    spec = without_simulator_data(spec)
    if validate_v2_spec:
        validate_spec(spec)
        design = normalize_project(spec, copy_data=False)
        if str(design.get("lvgl_version")) == "8":
            for scope in [*design["pages"], *design.get("components", [])]:
                for widget in scope.get("widgets", []):
                    unsupported = unsupported_widget_setting("8", widget)
                    if unsupported:
                        raise ValueError(f"{scope['name']}.{widget['id']}: {unsupported[1]}")
    else:
        design = normalize_project(spec, copy_data=False)
        validate_project(design)
        target = project_target(design)
        if api_version > target.max_generator_api:
            raise ValueError(f"LVGL {target.release} 尚不支持生成器 API v{api_version}")
        if api_version not in {3, 4}:
            raise ValueError("Generator API must be v3 or v4")

    package_fonts = bool(design.get("display_target") or design.get("lvgl_release") or design.get("project_font")
                         or design.get("project_fonts"))
    embed_font = embed_lvgl_font or package_fonts
    display_spec = project_for_display(design)
    if display_spec is design:
        # Keep display_spec shallow-copied at root so setting lvgl_version does not mutate caller dict.
        display_spec = dict(design)
    else:
        display_spec = normalize_project(display_spec, copy_data=False)
    if display_spec.get("translations"):
        # A text_key-only button still needs its own LVGL label.
        for collection in ("pages", "components"):
            scopes = display_spec.get(collection, [])
            if any("text_key" in w and "text" not in w for s in scopes for w in s["widgets"]):
                display_spec[collection] = [
                    {**s, "widgets": [{**w, "text": ""} if "text_key" in w and "text" not in w else w
                                      for w in s["widgets"]]} for s in scopes
                ]
    device = device_manifest(design, display_spec, embed_font=embed_font)
    return PreparedGeneration(
        design_spec=design,
        display_spec=display_spec,
        device=device,
        embed_lvgl_font=embed_font,
        package_fonts=package_fonts,
        resources=resources or ProjectAssets(),
    )


def materialize_generation_assets(
    prep: PreparedGeneration,
    out: Path,
    *,
    lvgl_version: str,
    lvgl8_gif_playback: bool = False,
    per_size_fonts: bool = True,
    live_preview: LivePreview = False,
) -> tuple[list[Path], list[str]]:
    """Materialize image/asset dependencies and packaged display fonts into ``out``.

    Device fonts hold per size only the characters that can render at it;
    ``per_size_fonts=False`` keeps every character at every size.
    """
    prep.display_spec["lvgl_version"] = lvgl_version
    dep_paths = list(materialize_dependencies(
        prep.display_spec,
        out,
        resources=prep.resources,
        lvgl8_gif_playback=lvgl8_gif_playback,
    ))
    font_sources: list[str] = []
    if prep.package_fonts:
        from infrastructure.font_tools import materialize_display_fonts
        # Use the same subset as the simulator's final pass so it can reuse the fonts.
        extra = live_preview.default_glyphs if isinstance(live_preview, PreviewHooks) else ""
        fonts = materialize_display_fonts(prep.display_spec, out, resources=prep.resources,
                                          per_size=per_size_fonts, extra_default_glyphs=extra)
        dep_paths.extend(fonts)
        font_sources = [p.relative_to(out).as_posix() for p in fonts if p.suffix == ".c"]
    prep.dependency_paths = dep_paths
    prep.font_sources = font_sources
    return dep_paths, font_sources


class DeliveryCollector:
    """Tracks generated files, preserves unchanged timestamps, and caches emitted text."""

    def __init__(self, out: Path, initial_paths: Iterable[Path] = ()) -> None:
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.paths: list[Path] = list(initial_paths)
        self.user_paths: list[Path] = []
        self.source_texts: dict[str, str] = {}

    def write(self, rel_path: str, content: str, *, cache_text: bool = False) -> Path:
        norm = rel_path.replace("\\", "/")
        if cache_text:
            self.source_texts[norm] = content
        path = write_generated(self.out / norm, content)
        self.paths.append(path)
        return path

    def write_json(self, rel_path: str, payload: Any, *, indent: int | None = 2) -> Path:
        if indent is None:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        else:
            text = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"
        return self.write(rel_path, text)

    def write_user(self, rel_templates: Mapping[str, str], *, preserve: bool) -> list[Path]:
        abs_templates = {self.out / rel: content for rel, content in rel_templates.items()}
        self.user_paths.extend(abs_templates.keys())
        written = write_user_files(abs_templates, preserve=preserve)
        self.paths.extend(written)
        return written

    def inventory(self) -> list[str]:
        return delivery_files(self.out, self.paths, self.user_paths)

    def cleanup_stale(
        self,
        *,
        keep_rel: Iterable[str],
        keep_pages: set[str],
        keep_components: set[str],
    ) -> None:
        """Delete stale generated files from previous runs without touching user files."""
        keep_set = {rel.casefold() for rel in keep_rel}
        old_manifest_path = ordinary_child(self.out, "ui_manifest.json")
        if old_manifest_path and old_manifest_path.is_file():
            try:
                old = json.loads(old_manifest_path.read_text(encoding="utf-8"))
                names = old.get("generated_files") if isinstance(old, dict) else None
                for rel in names if isinstance(names, list) else ():
                    if not isinstance(rel, str):
                        continue
                    key = rel.casefold()
                    if key.startswith("user/") or key == "ui_strings.json" or key in keep_set:
                        continue
                    stale = ordinary_child(self.out, rel)
                    if stale and stale.is_file():
                        stale.unlink(missing_ok=True)
            except (json.JSONDecodeError, UnicodeError, OSError):
                pass
        for folder, legacy, current, keep in (("pages", "page_", "ui_page_", keep_pages),
                                                ("components", "comp_", "ui_component_", keep_components)):
            root = ordinary_child(self.out, folder)
            if not root or not root.is_dir():
                continue
            kept = {stem.casefold() for stem in keep}
            for path in root.iterdir():
                stem = path.stem.casefold()
                if (path.suffix.lower() in {".c", ".h", ".cpp", ".hpp"}
                        and (stem.startswith(legacy) or (stem.startswith(current) and stem not in kept))
                        and ordinary_child(root, path.name) and path.is_file()):
                    path.unlink(missing_ok=True)
