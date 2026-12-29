"""Project fonts: find the bundled Node + lv_font_conv pair and convert font subsets for devices (.c) and the WASM preview (.bin)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from domain.asset_settings import project_font_compression
from domain.project import named_font_symbol, project_default_font_size, project_font_sizes, project_font_symbol, project_named_font_pairs, project_named_fonts
from infrastructure.font_subset import _font_range_args, _generation_font_sizes, _patch_converted_font_c, _project_font_header_text, font_text_by_size, project_font_manifest, project_text
from infrastructure.paths import FONT_DIR, runtime_search_roots
from infrastructure.processes import consoleless_process_options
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
_FONT_OUTPUT_FORMAT = 3
# Export cache entries (one converted file each) kept by most recent use.
_FONT_CACHE_ENTRIES = 256
# Preview glyph sets (PREVIEW_CACHE_DIR/font-subsets/<key>) kept by most recent use.
_PREVIEW_FONT_CACHE_ENTRIES = 32

# Runs lv_font_conv's own CLI entry (lib/cli.js run()) once per job in one node
# process, so the font file is parsed once instead of once per size and format
# (about 0.3 s and 360 MB for the bundled Source Han Sans).  process.argv is
# set as the CLI would see it: lvgl output records it in its "Opts:" comment.
_BATCH_DRIVER_JS = r"""'use strict';
// usage: node <this file> <lv_font_conv.js> <jobs.json> [bundled preview font]
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const converter = process.argv[2];
const previewFont = process.argv[4];
const root = path.dirname(converter);
const opentype = require(path.join(root, 'node_modules', 'opentype.js'));
const AppError = require(path.join(root, 'lib', 'app_error'));
const cli = require(path.join(root, 'lib', 'cli'));
const parse = opentype.parse;
let parsed = null;  // jobs arrive grouped by font: keep only the last parsed font
let lowMemory = false;
let previewBytes = null;
opentype.parse = function (buffer, options) {
  if (previewBytes && buffer === previewBytes) buffer = previewBytes.buffer;
  const digest = crypto.createHash('sha256').update(new Uint8Array(buffer)).digest('hex');
  if (!parsed || parsed.digest !== digest || parsed.options !== options || parsed.lowMemory !== lowMemory) {
    parsed = null;
    // Only the bundled preview face uses lazy CFF glyph loading.
    const opts = lowMemory ? { ...options, lowMemory: true } : options;
    parsed = { digest, options, lowMemory, font: parse.call(this, buffer, opts) };
  }
  return parsed.font;
};
async function run(jobs) {
  const node = process.argv[0];
  for (const argv of jobs) {
    lowMemory = Boolean(previewFont && argv[argv.indexOf('--font') + 1] === previewFont);
    process.argv = [node, converter, ...argv];
    await cli.run(argv);
  }
}
const describe = err => err instanceof AppError ? err.message.trim() : String(err.stack || err);
(async () => {
  if (process.argv[3] !== '--preview') {
    return run(JSON.parse(fs.readFileSync(process.argv[3], 'utf8')));
  }
  // lv_font_conv copies a Node Buffer into an ArrayBuffer for each size. Give
  // FreeType a Uint8Array and OpenType its backing store instead. Jobs in this
  // worker are sequential, so refill the same storage before each conversion.
  // Always hash the new bytes, even if the file size and timestamp are unchanged.
  const readFile = fs.readFileSync;
  fs.readFileSync = function (file, ...options) {
    if (!lowMemory || file !== previewFont || options.length) return readFile(file, ...options);
    const fd = fs.openSync(file, 'r');
    try {
      const size = fs.fstatSync(fd).size;
      if (!previewBytes || previewBytes.length !== size) previewBytes = new Uint8Array(size);
      let offset = 0;
      while (offset < size) {
        const n = fs.readSync(fd, previewBytes, offset, size - offset, null);
        if (!n) break;
        offset += n;
      }
      if (offset === size && fs.fstatSync(fd).size === size) return previewBytes;
    } finally {
      fs.closeSync(fd);
    }
    // A concurrent replacement or truncation needs a fresh read.
    previewBytes = null;
    parsed = null;
    return readFile(file);
  };
  // Sequential requests only. Retain the last parsed face between keystrokes,
  // and release it even if the editor never sends another request.
  const idleMs = Number(process.argv[5]);
  const lines = require('readline').createInterface({ input: process.stdin });
  let timer;
  for await (const line of lines) {
    clearTimeout(timer);
    try {
      await run(JSON.parse(line));
      console.log(JSON.stringify({ ok: true, rss: process.memoryUsage().rss }));
    } catch (err) {
      console.log(JSON.stringify({ error: describe(err) }));
      break;
    }
    timer = setTimeout(() => process.exit(0), idleMs);
  }
  clearTimeout(timer);
})().catch(err => {
  console.error(describe(err));
  process.exitCode = 1;
});
"""


@dataclass
class _FontJob:
    """One lv_font_conv run: ``args`` follow the converter path on its command line."""

    label: str
    font: Path
    output: Path
    args: list[str]
    error: str

    @property
    def is_c(self) -> bool:
        return self.output.suffix == ".c"


class PreviewFontConverter:
    """One short-lived Node process owned by a single editor's serial font queue."""

    IDLE_MS = 8000
    TIMEOUT = 8.0
    MAX_BATCHES = 64
    MAX_RSS = 320 * 1024 * 1024

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._process = None
        self._scope = self._tools = None
        self._batches = 0

    def _stop(self) -> None:
        proc, self._process = self._process, None
        if proc is not None:
            # The bundled driver runs all work in this Node process, without a shell.
            if proc.poll() is None:
                with suppress(OSError):
                    proc.kill()
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=2)
            for stream in (proc.stdin, proc.stdout):
                with suppress(OSError):
                    stream.close()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            self._stop()

    def set_scope(self, scope: tuple) -> None:
        with self._lock:
            if self._scope != scope:
                self._stop()
                self._scope = scope

    def _exchange(self, proc, jobs, cancel_event):
        # Either pipe can block on Windows. Killing Node wakes both the write
        # and the read, without leaving a reader competing for the next reply.
        done = threading.Event()

        def watchdog():
            deadline = time.monotonic() + self.TIMEOUT
            while not done.wait(0.05):
                if self._closed.is_set() or (cancel_event and cancel_event.is_set()) or time.monotonic() >= deadline:
                    with suppress(OSError):
                        proc.kill()
                    return

        threading.Thread(target=watchdog, name="preview-font-timeout", daemon=True).start()
        try:
            proc.stdin.write(json.dumps([job.args for job in jobs]) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())
        finally:
            done.set()

    def convert(self, jobs: list[_FontJob], node: str, converter: str, cancel_event) -> bool:
        """Return False for a broken transport so the one-shot CLI can retry."""
        with self._lock:
            try:
                _check_cancel(self._closed)
                _check_cancel(cancel_event)
                tools = (node, converter, Path(node).stat().st_mtime_ns, _sha256_file(Path(converter)))
                if self._process is None or self._process.poll() is not None or tools != self._tools:
                    self._stop()
                    self._tools, self._batches = tools, 0
                    self._process = subprocess.Popen(
                        [node, "-e", _BATCH_DRIVER_JS, "preview.js", converter, "--preview",
                         str(jobs[0].font), str(self.IDLE_MS)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace", **consoleless_process_options())
                reply = self._exchange(self._process, jobs, cancel_event)
                _check_cancel(self._closed)
                _check_cancel(cancel_event)
                if not isinstance(reply, dict):
                    raise ValueError("invalid preview font response")
                if "error" in reply:
                    failed = next((job for job in jobs if not job.output.is_file()), jobs[-1])
                    raise RuntimeError(failed.error + str(reply["error"]))
                if (reply.get("ok") is not True or type(reply.get("rss")) is not int
                        or not all(j.output.stat().st_size for j in jobs)):
                    raise ValueError("incomplete preview font response")
                self._batches += 1
                if self._batches >= self.MAX_BATCHES or reply["rss"] >= self.MAX_RSS:
                    self._stop()
                return True
            except (OSError, ValueError):
                self._stop()
                _check_cancel(self._closed)
                _check_cancel(cancel_event)
                return False
            except Exception:
                self._stop()
                raise


def _conversion_args(font: Path, size: int, bpp: str, fmt: str, output: Path, ranges: list[str], *,
                     named: bool, compress: bool) -> list[str]:
    """lv_font_conv arguments, in the order earlier builds used (lvgl output records them)."""
    no_compress = [] if compress and fmt == "lvgl" else ["--no-compress"]
    if named:
        include = ["--lv-include", "lvgl.h"] if fmt == "lvgl" else []
        return ["--font", str(font), "--size", str(size), "--bpp", bpp, "--format", fmt, *no_compress, *include,
                "-o", str(output), *ranges]
    return ["--font", str(font), "--size", str(size), "--bpp", bpp, *no_compress, "--format", fmt,
            "-o", str(output), *ranges]


def _run_font_jobs(jobs: list[_FontJob], node: str, converter: str, *, preview: bool = False,
                   preview_converter: PreviewFontConverter | None = None,
                   cancel_event: threading.Event | None = None) -> None:
    """Convert every job; several jobs share one node process that parses each font once."""
    if not jobs:
        return
    for job in jobs:
        job.output.unlink(missing_ok=True)
    bundled = FONT_DIR / "SourceHanSansSC-Regular.otf"
    lazy_font = [str(bundled)] if preview and any(job.font == bundled for job in jobs) else []
    if preview_converter and lazy_font and all(j.font == bundled and j.output.suffix == ".bin" for j in jobs):
        if preview_converter.convert(jobs, node, converter, cancel_event):
            return
        for job in jobs:
            job.output.unlink(missing_ok=True)
    if len(jobs) == 1 and not lazy_font:
        result = _run_cancellable([node, converter, *jobs[0].args], cancel_event=cancel_event)
        failed = jobs[0] if result.returncode or not jobs[0].output.is_file() else None
    else:
        with tempfile.TemporaryDirectory(prefix="ui_font_jobs_") as folder:
            driver, job_file = Path(folder) / "batch.js", Path(folder) / "jobs.json"
            driver.write_text(_BATCH_DRIVER_JS, encoding="utf-8")
            job_file.write_text(json.dumps([job.args for job in jobs], ensure_ascii=False), encoding="utf-8")
            result = _run_cancellable([node, str(driver), converter, str(job_file), *lazy_font], cancel_event=cancel_event)
        # Jobs run in order: the first one without output is the one that failed.
        failed = next((job for job in jobs if not job.output.is_file()), None)
        if result.returncode and failed is None:
            failed = jobs[-1]
    if failed is not None:
        raise RuntimeError(failed.error + (result.stderr or result.stdout or "").strip())


class _FontCache:
    """Export cache of converted font files, one entry per file.

    An entry is keyed by everything that decides the file's bytes: the font's
    and converter's sha256, the converter arguments (size, bpp, format,
    compression, glyph ranges), the output name and _FONT_OUTPUT_FORMAT.  So
    a text edit only converts again the sizes whose characters changed.
    """

    def __init__(self, root: Path, converter: Path) -> None:
        self.root = root
        self.converter_digest = _sha256_file(converter)
        self._font_digests: dict[Path, str] = {}

    def _material(self, job: _FontJob) -> str:
        font = job.font
        if font not in self._font_digests:
            self._font_digests[font] = _sha256_file(font)
        args = [font.name if arg == str(font) else job.output.name if arg == str(job.output) else arg
                for arg in job.args]
        return json.dumps({"output_format": _FONT_OUTPUT_FORMAT, "converter_sha256": self.converter_digest,
                           "font_sha256": self._font_digests[font], "output": job.output.name, "args": args},
                          ensure_ascii=False, indent=0) + "\n"

    def _entry(self, material: str) -> Path:
        return self.root / hashlib.sha256(material.encode("utf-8")).hexdigest()

    def restore(self, job: _FontJob) -> bool:
        try:
            material = self._material(job)
            entry = self._entry(material)
            record, cached = entry / "job.json", entry / job.output.name
            if not (record.is_file() and cached.is_file() and record.read_text(encoding="utf-8") == material):
                return False
            shutil.copy2(cached, job.output)
            os.utime(entry, None)
            return True
        except OSError:
            return False

    def store(self, job: _FontJob) -> None:
        try:
            material = self._material(job)
            entry = self._entry(material)
            entry.mkdir(parents=True, exist_ok=True)
            partial = entry / (job.output.name + ".partial")
            shutil.copy2(job.output, partial)
            os.replace(partial, entry / job.output.name)
            # The record is written last: an entry without it is never used.
            _write_text_if_changed(entry / "job.json", material)
        except OSError:
            pass

    def prune(self, limit: int | None = None) -> None:
        _prune_cache_dirs(self.root, _FONT_CACHE_ENTRIES if limit is None else limit)


def _prune_cache_dirs(root: Path, limit: int, *, keep: Path | None = None, mounted: Path | None = None) -> None:
    """Keep the ``limit`` most recently used entry directories of ``root`` (and ``keep``)."""
    try:
        entries = sorted((entry for entry in root.iterdir() if entry.is_dir()),
                         key=lambda entry: entry.stat().st_mtime, reverse=True)
    except OSError:
        return
    protected = {keep, mounted}
    limit -= sum(entry in protected for entry in entries)
    entries = [entry for entry in entries if entry not in protected]
    for stale in entries[max(limit, 0):]:
        shutil.rmtree(stale, ignore_errors=True)


def _export_font_cache(converter: str) -> _FontCache | None:
    setting = os.environ.get("AGENT_GUI_EXPORT_CACHE_DIR")
    if setting == "0":
        return None
    from infrastructure.paths import PREVIEW_CACHE_DIR
    base = Path(setting) if setting else PREVIEW_CACHE_DIR / "export_cache"
    try:
        return _FontCache(base / "fonts", Path(converter))
    except OSError:
        return None


def generate_project_font(spec: dict[str, Any], generated_dir: Path, profile: dict[str, str], *, cancel_event: threading.Event | None = None, progress_callback: ProgressCallback | None = None, formats: tuple[str, ...] = ("lvgl",), sizes: list[int] | None = None, resources: ProjectAssets | None = None, per_size: bool = False, export_cache: bool = True, preview_converter: PreviewFontConverter | None = None, extra_default_glyphs: str = "") -> Path | None:
    """Convert DSL characters at every requested pixel size with lv_font_conv.

    ``formats`` may include ``\"lvgl\"`` (``.c`` for delivery/simulator) and/or
    ``\"bin\"`` (``.bin`` for WASM ``load_font`` / ``lv_binfont_create_from_buffer``).
    ``per_size`` gives each size only the characters that can render at it
    (font_text_by_size); previews keep every character at every size.
    ``export_cache=False`` neither reads nor fills the shared export cache.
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
    compress = project_font_compression(spec)
    font_dir = generated_dir / "dependencies" / "fonts"
    font_dir.mkdir(parents=True, exist_ok=True)
    header = font_dir / "ui_project_font.h"
    sizes = sizes if sizes is not None else _generation_font_sizes(spec, generated_dir)
    dest_c_files = [font_dir / f"{project_font_symbol(size)}.c" for size in sizes]
    dest_bin_files = [font_dir / f"{project_font_symbol(size)}.bin" for size in sizes]
    by_size = font_text_by_size(spec, sizes) if per_size else None
    if by_size and extra_default_glyphs:
        default = project_default_font_size(spec)
        by_size[default] = "".join(sorted(set(by_size[default] + extra_default_glyphs)))
    manifest = project_font_manifest(spec, sizes, by_size)
    # Cache key includes requested output formats so enabling bin does not reuse a C-only tree.
    cache_manifest = manifest + (f"# formats: {','.join(wanted_formats)}\n# default: {project_default_font_size(spec)}\n"
                                 f"# output_format: {_FONT_OUTPUT_FORMAT}\n")
    if settings:
        cache_manifest += f"# bpp: {bpp}\n# font: {font.name}\n# sha256: {_sha256_file(font)}\n"
    if compress and "lvgl" in wanted_formats:
        cache_manifest += "# compress: rle (.c)\n"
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
    if manifest_ok and header_ok and required and all(path.is_file() and path.stat().st_size for path in required):
        if need_c:
            # The header is derived text: write it from the current generator
            # instead of trusting a copy left by an older build.
            _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
        return (dest_c_files[0] if need_c else dest_bin_files[0])
    converter_ready = bool(node and converter and Path(node).is_file() and Path(converter).is_file() and font.is_file())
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
    jobs: list[_FontJob] = []
    formats_wanted = [fmt for fmt, wanted in (("lvgl", need_c), ("bin", need_bin)) if wanted]
    for fmt in formats_wanted:
        for size, destination in zip(sizes, dest_c_files if fmt == "lvgl" else dest_bin_files):
            text = by_size.get(size, union) if by_size else union
            if text not in ranges_by_text:
                ranges_by_text[text] = _font_range_args(text, font)
            error = (f"LVGL 字体转换失败（{size}px）: " if fmt == "lvgl"
                     else f"LVGL 预览字体 bin 转换失败（{size}px）: ")
            jobs.append(_FontJob(f"{size}px", font, destination,
                                 _conversion_args(font, size, bpp, fmt, destination, ranges_by_text[text],
                                                  named=False, compress=compress), error))
    named_jobs, wanted_named = _named_font_jobs(spec, font, named_reg, named_pairs, formats_wanted,
                                                font_dir, resources=resources, compress=compress)
    jobs.extend(named_jobs)
    cache = _export_font_cache(converter) if export_cache else None
    pending = [job for job in jobs if cache is None or not cache.restore(job)]
    for fmt, kind in (("lvgl", "项目字体"), ("bin", "预览字体 bin")):
        labels = [job.label for job in pending if (job.output.suffix == ".c") == (fmt == "lvgl")]
        if labels:
            _report(progress_callback, f"生成 {'、'.join(labels)} {kind}")
    _check_cancel(cancel_event)
    # Grouped by font so the batch keeps only one parsed font in memory.
    pending.sort(key=lambda job: str(job.font))
    _run_font_jobs(pending, str(node), str(converter), cancel_event=cancel_event,
                   preview=not export_cache and wanted_formats == ("bin",), preview_converter=preview_converter)
    for job in pending:
        if job.is_c:
            job.output.write_text(_patch_converted_font_c(job.output.read_text(encoding="utf-8"), job.font, job.output),
                                  encoding="utf-8", newline="\n")
        if cache is not None:
            cache.store(job)
    leftover = font_dir / "ui_project_font.c"
    if leftover.is_file():
        leftover.unlink()
    for fmt, project_files in (("lvgl", dest_c_files), ("bin", dest_bin_files)):
        if fmt not in formats_wanted:
            continue
        suffix = "c" if fmt == "lvgl" else "bin"
        wanted = {path.name for path in project_files}
        for stale in font_dir.glob(f"ui_project_font_*.{suffix}"):
            if stale.name not in wanted:
                stale.unlink()
        for stale in font_dir.glob(f"ui_font_*.{suffix}"):
            if stale.name not in wanted_named:
                stale.unlink()
    if need_c:
        _write_text_if_changed(header, _project_font_header_text(spec, converted=True, sizes=sizes))
    _write_text_if_changed(chars_path, cache_manifest)
    if cache is not None and pending:
        cache.prune()
    if need_c:
        return dest_c_files[0]
    return dest_bin_files[0] if dest_bin_files else None


def _named_font_jobs(spec, default_font, named_reg, named_pairs, formats, font_dir, *, resources,
                     compress: bool) -> tuple[list[_FontJob], set[str]]:
    """Jobs converting each named project font at its used sizes: .c for devices, .bin for the WASM preview.

    Also returns the file names the font directory should keep.
    """
    jobs: list[_FontJob] = []
    wanted_files: set[str] = set()
    for fid, nf_sizes in named_pairs.items():
        entry = named_reg.get(fid) or {}
        try:
            nf_path = (resources or ProjectAssets()).font_path(entry["source"]) if entry.get("source") else default_font
        except (OSError, ValueError):
            if "lvgl" in formats:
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
                jobs.append(_FontJob(f"{fid} {sz}px", nf_path, dest_nf,
                                     _conversion_args(nf_path, sz, nf_bpp, fmt, dest_nf, nf_ranges,
                                                      named=True, compress=compress),
                                     f"命名字体 {fid}({sz}px) 转换失败: "))
    return jobs, wanted_files


def materialize_display_fonts(spec: dict, out: Path, *, resources: ProjectAssets | None = None,
                              per_size: bool = True, extra_default_glyphs: str = "") -> list[Path]:
    """Include the same exact bitmap sizes used by interactive preview in a hardware export."""
    sizes = project_font_sizes(spec)
    if generate_project_font(spec, out, find_font_converter(), sizes=sizes, resources=resources,
                             per_size=per_size, extra_default_glyphs=extra_default_glyphs) is None:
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
    preview_converter: PreviewFontConverter | None = None,
) -> list[dict[str, Any]]:
    """Build WASM-loadable project subset fonts; returns ``[{size, asset, path}, ...]``."""
    selected_profile = find_font_converter()
    if profile:
        selected_profile.update(profile)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Reuse the simulator layout: out_dir/dependencies/fonts/ui_project_font_N.bin
    if profile or spec.get("project_fonts") or spec.get("project_font", {}).get("source"):
        preview_converter = None
    try:
        generate_project_font(
            spec,
            out_dir,
            selected_profile,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            formats=("bin",),
            resources=resources,
            # Preview bins live in out_dir; in the export cache they would evict device fonts.
            export_cache=False,
            preview_converter=preview_converter,
        )
    except Exception:
        # The editor worker must see a cancellation or failed conversion so
        # it cannot publish an empty set as a successful cache entry.
        if spec.get("project_font") or cancel_event is not None:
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


def prune_preview_font_cache(entry: Path, limit: int | None = None, *, mounted: Path | None = None) -> None:
    """Mark ``entry``, one glyph set of the preview font cache, as just used and
    keep only the ``limit`` most recently used entries of its parent, ``entry`` included."""
    entry = Path(entry)
    try:
        os.utime(entry, None)
    except OSError:
        return
    _prune_cache_dirs(entry.parent, _PREVIEW_FONT_CACHE_ENTRIES if limit is None else limit,
                      keep=entry, mounted=mounted)
