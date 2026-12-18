"""Project fonts: find the bundled Node + lv_font_conv pair and convert font subsets for devices (.c) and the WASM preview (.bin)."""
from __future__ import annotations

import hashlib
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from domain.project import named_font_symbol, project_default_font_size, project_font_sizes, project_font_symbol, project_named_font_pairs, project_named_fonts
from infrastructure.font_subset import _font_range_args, _generation_font_sizes, _patch_converted_font_c, _project_font_header_text, font_text_by_size, project_font_manifest, project_text
from infrastructure.paths import FONT_DIR, runtime_search_roots
from infrastructure.project_assets import ProjectAssets
from infrastructure.tool_runner import ProgressCallback, _check_cancel, _report, _run_cancellable, _sha256_file, _write_text_if_changed


# sha256 of the published archives. Node's is the entry in the release's
# SHASUMS256.txt; lv_font_conv's was computed from the registry tarball whose
# sha512 matches the registry's "integrity" value.
FONT_CONVERTER = {
    "node": {
        "version": "24.11.1",
        "url": "https://nodejs.org/dist/v24.11.1/node-v24.11.1-win-x64.zip",
        "sha256": "5355ae6d7c49eddcfde7d34ac3486820600a831bf81dc3bdca5c8db6a9bb0e76",
        "directory": "node-v24.11.1-win-x64",
        "executable": "node.exe",
    },
    "lv_font_conv": {
        "version": "1.5.3",
        "url": "https://registry.npmjs.org/lv_font_conv/-/lv_font_conv-1.5.3.tgz",
        "sha256": "9f64fb8eb553dbab1990402eae74afbafd80b4f39a8314a01484083b6ed1000d",
        "directory": "lv_font_conv-1.5.3",
        "executable": "lv_font_conv.js",
    },
}


def font_converter_profile_at(root: Path) -> dict[str, str]:
    """Discover font tools independently of the optional native C toolchain."""
    optional = {
        "font_node": root / "font_tools" / str(FONT_CONVERTER["node"]["directory"]) / str(FONT_CONVERTER["node"]["executable"]),
        "font_converter": root / "font_tools" / str(FONT_CONVERTER["lv_font_conv"]["directory"]) / str(FONT_CONVERTER["lv_font_conv"]["executable"]),
    }
    if all(path.is_file() for path in optional.values()):
        return {key: str(path) for key, path in optional.items()}
    return {}


def find_font_converter() -> dict[str, str]:
    for root in runtime_search_roots():
        profile = font_converter_profile_at(root)
        if profile:
            return profile
    return {}


# Bump when the layout or post-processing of generated font files changes, so
# output directories and the export cache written by an older build are redone.
_FONT_OUTPUT_FORMAT = 2


def generate_project_font(spec: dict[str, Any], generated_dir: Path, profile: dict[str, str], *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None, formats: tuple[str, ...] = ("lvgl",), sizes: list[int] | None = None, resources: ProjectAssets | None = None, per_size: bool = False) -> Path | None:
    """Convert DSL characters at every requested pixel size with lv_font_conv.

    ``formats`` may include ``\"lvgl\"`` (``.c`` for delivery/simulator) and/or
    ``\"bin\"`` (``.bin`` for WASM ``load_font`` / ``lv_binfont_create_from_buffer``).
    ``per_size`` gives each size only the characters that can render at it
    (font_text_by_size); previews keep every character at every size.
    """
    wanted_formats = tuple(dict.fromkeys(formats))  # preserve order, drop dupes
    if not wanted_formats:
        wanted_formats = ("lvgl",)
    unknown = [item for item in wanted_formats if item not in {"lvgl", "bin"}]
    if unknown:
        raise ValueError(f"unsupported font formats: {unknown}")

    node, converter = profile.get("font_node"), profile.get("font_converter")
    settings = spec.get("project_font", {})
    font = (resources or ProjectAssets()).font_path(settings["source"]) if settings.get("source") else FONT_DIR / "SourceHanSansSC-Regular.otf"
    bpp = str(settings.get("bpp", 4))
    font_dir = generated_dir / "dependencies" / "fonts"
    font_dir.mkdir(parents=True, exist_ok=True)
    header = font_dir / "ui_project_font.h"
    sizes = sizes if sizes is not None else _generation_font_sizes(spec, generated_dir)
    dest_c_files = [font_dir / f"{project_font_symbol(size)}.c" for size in sizes]
    dest_bin_files = [font_dir / f"{project_font_symbol(size)}.bin" for size in sizes]
    by_size = font_text_by_size(spec, sizes) if per_size else None
    manifest = project_font_manifest(spec, sizes, by_size)
    # Cache key includes requested output formats so enabling bin does not reuse a C-only tree.
    cache_manifest = manifest + (f"# formats: {','.join(wanted_formats)}\n# default: {project_default_font_size(spec)}\n"
                                 f"# output_format: {_FONT_OUTPUT_FORMAT}\n")
    if settings:
        cache_manifest += f"# bpp: {bpp}\n# font: {font.name}\n# sha256: {_sha256_file(font)}\n"
    named_reg = project_named_fonts(spec)
    named_pairs = project_named_font_pairs(spec)
    dest_named_c_files = [
        font_dir / f"{named_font_symbol(fid, sz)}.c"
        for fid, nf_sizes in named_pairs.items()
        for sz in nf_sizes
    ]
    dest_named_bin_files = [path.with_suffix(".bin") for path in dest_named_c_files]
    for fid, nf_sizes in named_pairs.items():
        entry = named_reg.get(fid) or {}
        # The file's bytes and its character set decide the output, not its name.
        try:
            nf_digest = _sha256_file((resources or ProjectAssets()).font_path(entry["source"]))
        except (KeyError, OSError, ValueError):
            nf_digest = "missing"
        nf_charset = hashlib.sha256(str(entry.get("characters") or "").encode("utf-8")).hexdigest()[:16]
        cache_manifest += (f"# named_font: {fid} {entry.get('source', '')} bpp={entry.get('bpp', 4)} "
                           f"sizes={','.join(str(s) for s in nf_sizes)} sha256={nf_digest} characters={nf_charset}\n")
    chars_path = header.with_suffix(".chars.txt")
    need_c = "lvgl" in wanted_formats
    need_bin = "bin" in wanted_formats
    required = (([] if not need_c else [*dest_c_files, *dest_named_c_files])
                + ([] if not need_bin else [*dest_bin_files, *dest_named_bin_files]))
    manifest_ok = chars_path.is_file() and chars_path.read_text(encoding="utf-8") == cache_manifest
    header_ok = (not need_c) or header.is_file()
    if manifest_ok and header_ok and required and all(path.is_file() for path in required):
        if need_c:
            # The header is derived text: write it from the current generator
            # instead of trusting a copy left by an older build.
            _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
        return (dest_c_files[0] if need_c else dest_bin_files[0])
    converter_ready = bool(node and converter and Path(node).is_file() and Path(converter).is_file() and font.is_file())
    font_cache_dir: Path | None = None
    if converter_ready and os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR") != "0":
        from infrastructure.paths import PREVIEW_CACHE_DIR
        cache_base = Path(os.environ["AGENT_GUI_EXPORT_CACHE_DIR"]) if os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR") else (PREVIEW_CACHE_DIR / "export_cache")
        try:
            font_digest = _sha256_file(font)
            conv_digest = _sha256_file(Path(converter))
            cache_key = hashlib.sha256((cache_manifest + f"# font_sha256: {font_digest}\n# conv_sha256: {conv_digest}\n").encode("utf-8")).hexdigest()
            font_cache_dir = cache_base / "fonts" / cache_key
            cached_manifest_file = font_cache_dir / "ui_project_font.chars.txt"
            cached_expected = [font_cache_dir / p.name for p in required]
            if (cached_manifest_file.is_file()
                    and cached_manifest_file.read_text(encoding="utf-8") == cache_manifest
                    and all(p.is_file() for p in cached_expected)):
                for src_f, dst_f in zip([font_cache_dir / p.name for p in required], required):
                    shutil.copy2(src_f, dst_f)
                if need_c:
                    # Only converter output is cached; the header is always regenerated.
                    _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
                _write_text_if_changed(chars_path, cache_manifest)
                try:
                    os.utime(font_cache_dir, None)
                except OSError:
                    pass
                return (dest_c_files[0] if need_c else dest_bin_files[0])
        except OSError:
            pass
    if not converter_ready:
        if settings:
            raise ValueError("生成工程自定义字库需要字体文件和随包 lv_font_conv")
        # Nothing was converted: mark the manifest so a later run with the
        # converter never pairs it with fonts converted for older text.
        _write_text_if_changed(chars_path, cache_manifest + "# converted: no\n")
        if need_c:
            _write_text_if_changed(header, _project_font_header_text(spec, converted=False, sizes=sizes))
        return None
    union = project_text(spec)
    ranges_by_text: dict[str, list[str]] = {}
    chars_path.unlink(missing_ok=True)
    for size, destination_c, destination_bin in zip(sizes, dest_c_files, dest_bin_files):
        _check_cancel(cancel_event)
        text = by_size.get(size, union) if by_size else union
        if text not in ranges_by_text:
            ranges_by_text[text] = _font_range_args(text, font)
        range_args = ranges_by_text[text]
        if need_c:
            _report(progress_callback, f"生成 {size}px 项目字体")
            command = [node, converter, "--font", str(font), "--size", str(size), "--bpp", bpp, "--no-compress", "--format", "lvgl", "-o", str(destination_c), *range_args]
            result = _run_cancellable(command, cancel_event=cancel_event)
            if result.returncode:
                raise RuntimeError(f"LVGL 字体转换失败（{size}px）: " + (result.stderr or result.stdout).strip())
            destination_c.write_text(_patch_converted_font_c(destination_c.read_text(encoding="utf-8"), font, destination_c), encoding="utf-8", newline="\n")
        if need_bin:
            _report(progress_callback, f"生成 {size}px 预览字体 bin")
            command = [node, converter, "--font", str(font), "--size", str(size), "--bpp", bpp, "--no-compress", "--format", "bin", "-o", str(destination_bin), *range_args]
            result = _run_cancellable(command, cancel_event=cancel_event)
            if result.returncode:
                raise RuntimeError(f"LVGL 预览字体 bin 转换失败（{size}px）: " + (result.stderr or result.stdout).strip())
    leftover = font_dir / "ui_project_font.c"
    if leftover.is_file():
        leftover.unlink()
    if need_c:
        wanted = {path.name for path in dest_c_files}
        for stale in font_dir.glob("ui_project_font_*.c"):
            if stale.name not in wanted:
                stale.unlink()
        _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
    _convert_named_fonts(spec, font_dir, font, node, converter, named_reg, named_pairs,
                         need_c=need_c, need_bin=need_bin, resources=resources, cancel_event=cancel_event)
    if need_bin:
        wanted_bins = {path.name for path in dest_bin_files}
        for stale in font_dir.glob("ui_project_font_*.bin"):
            if stale.name not in wanted_bins:
                stale.unlink()
    _write_text_if_changed(chars_path, cache_manifest)
    if font_cache_dir is not None:
        try:
            font_cache_dir.mkdir(parents=True, exist_ok=True)
            for dst_f in required:
                if dst_f.is_file():
                    shutil.copy2(dst_f, font_cache_dir / dst_f.name)
            _write_text_if_changed(font_cache_dir / "ui_project_font.chars.txt", cache_manifest)
            fonts_root = font_cache_dir.parent
            entries = sorted(
                (entry for entry in fonts_root.iterdir() if entry.is_dir()),
                key=lambda entry: entry.stat().st_mtime,
                reverse=True,
            )
            for stale_dir in entries[64:]:
                shutil.rmtree(stale_dir, ignore_errors=True)
        except OSError:
            pass
    if need_c:
        return dest_c_files[0]
    return dest_bin_files[0] if dest_bin_files else None


def _convert_named_fonts(spec, font_dir, default_font, node, converter, named_reg, named_pairs, *,
                         need_c: bool, need_bin: bool, resources, cancel_event) -> None:
    """Convert each named project font at its used sizes: .c for devices, .bin for the WASM preview."""
    formats = [fmt for fmt, wanted in (("lvgl", need_c), ("bin", need_bin)) if wanted]
    wanted_files: set[str] = set()
    for fid, nf_sizes in named_pairs.items():
        entry = named_reg.get(fid) or {}
        try:
            nf_path = (resources or ProjectAssets()).font_path(entry["source"]) if entry.get("source") else default_font
        except (OSError, ValueError):
            if need_c:
                raise  # device code references this font: the export must not pass silently
            continue  # preview only: diagnostics report the missing file
        nf_bpp = str(entry.get("bpp", 4))
        nf_chars = entry.get("characters") or project_text(spec)
        if entry.get("characters"):
            from domain.asset_settings import subset_characters
            nf_chars = subset_characters(entry["characters"])
        nf_ranges = _font_range_args(nf_chars, nf_path)
        for sz in nf_sizes:
            sym = named_font_symbol(fid, sz)
            for fmt in formats:
                dest_nf = font_dir / f"{sym}.{'c' if fmt == 'lvgl' else 'bin'}"
                wanted_files.add(dest_nf.name)
                if not nf_path.is_file():
                    continue
                _check_cancel(cancel_event)
                include = ["--lv-include", "lvgl.h"] if fmt == "lvgl" else []
                cmd = [str(node), str(converter), "--font", str(nf_path), "--size", str(sz), "--bpp", nf_bpp,
                       "--format", fmt, "--no-compress", *include, "-o", str(dest_nf), *nf_ranges]
                res = _run_cancellable(cmd, cancel_event=cancel_event)
                if res.returncode != 0 or not dest_nf.is_file():
                    raise RuntimeError(f"命名字体 {fid}({sz}px) 转换失败: {(res.stderr or res.stdout or '').strip()}")
                if fmt == "lvgl":
                    dest_nf.write_text(_patch_converted_font_c(dest_nf.read_text(encoding="utf-8"), nf_path, dest_nf), encoding="utf-8")
    for fmt in formats:
        for stale in font_dir.glob("ui_font_*." + ("c" if fmt == "lvgl" else "bin")):
            if stale.name not in wanted_files:
                stale.unlink()


def materialize_display_fonts(spec: dict, out: Path, *, resources: ProjectAssets | None = None,
                              per_size: bool = True) -> list[Path]:
    """Include the same exact bitmap sizes used by interactive preview in a hardware export."""
    sizes = project_font_sizes(spec)
    if generate_project_font(spec, out, find_font_converter(), sizes=sizes, resources=resources, per_size=per_size) is None:
        raise ValueError("等比适配导出需要项目字体与 lv_font_conv 转换工具")
    root = out / "dependencies" / "fonts"
    named_files = [
        root / f"{named_font_symbol(fid, sz)}.c"
        for fid, nf_sizes in project_named_font_pairs(spec).items()
        for sz in nf_sizes
        if (root / f"{named_font_symbol(fid, sz)}.c").is_file()
    ]
    return [root / "ui_project_font.h", root / "ui_project_font.chars.txt",
            *(root / f"{project_font_symbol(size)}.c" for size in sizes), *named_files]


def generate_preview_font_bins(
    spec: dict[str, Any],
    out_dir: Path,
    profile: dict[str, str] | None = None,
    *,
    resources: ProjectAssets | None = None,
    cancel_event: threading.Event | None = None,
    progress_callback: ProgressCallback | None = None,
) -> list[dict[str, Any]]:
    """Build WASM-loadable project subset fonts; returns ``[{size, asset, path}, ...]``."""
    selected_profile = find_font_converter()
    if profile:
        selected_profile.update(profile)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Reuse the simulator layout: out_dir/dependencies/fonts/ui_project_font_N.bin
    try:
        generate_project_font(
            spec,
            out_dir,
            selected_profile,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            formats=("bin",),
            resources=resources,
        )
    except Exception:
        if spec.get("project_font"):
            raise
        return []
    sizes = project_font_sizes(spec)
    fonts: list[dict[str, Any]] = []
    font_dir = out_dir / "dependencies" / "fonts"
    for size in sizes:
        path = font_dir / f"{project_font_symbol(size)}.bin"
        if path.is_file() and path.stat().st_size > 0:
            fonts.append({
                "size": int(size),
                "asset": path.name,
                "path": path,
                "family": "cjk",
                "digest": _sha256_file(path),
                "bpp": spec.get("project_font", {}).get("bpp", 4),
            })
    named_reg = project_named_fonts(spec)
    for fid, nf_sizes in project_named_font_pairs(spec).items():
        for size in nf_sizes:
            path = font_dir / f"{named_font_symbol(fid, size)}.bin"
            if path.is_file() and path.stat().st_size > 0:
                fonts.append({
                    "size": int(size),
                    "asset": path.name,
                    "path": path,
                    "family": f"font:{fid}",
                    "digest": _sha256_file(path),
                    "bpp": (named_reg.get(fid) or {}).get("bpp", 4),
                })
    return fonts
