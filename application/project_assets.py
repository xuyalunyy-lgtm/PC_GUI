"""Prepare project-owned asset transfers without mutating the current document."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from infrastructure.assets import missing_image_message
from infrastructure.project_assets import AssetConflict, ProjectAssets, iter_asset_refs, normalize_asset_name, project_mp4_path
from infrastructure.publication import file_digest, publish_files


class AssetIntents(dict[Path, tuple[str | None, bytes | Path | None]]):
    """Publication intents plus the prepared SHA-256 for each Path-backed target."""

    def __init__(self, resolve_source: Callable[[str], Path | None]) -> None:
        super().__init__()
        self.source_digests: dict[Path, str] = {}
        self._resolve_source = resolve_source
        self._origins: dict[str, Path] = {}

    def transfer(self, name: str, target: Path, old: str | None, source: Path, digest: str) -> None:
        self[target] = old, source
        self.source_digests[target] = digest
        self._origins[name] = source

    def publish(self, *, document: Path | None = None, output: Path) -> None:
        def guard() -> None:
            # A new project-local override can change which file a name means
            # without changing either the old source's bytes or its path.
            for name, source in self._origins.items():
                if self._resolve_source(name) != source:
                    raise AssetConflict(f"图片来源在准备后已改变：{name}（原来源：{source}）")

        publish_files(self, document=document, output=output, source_digests=self.source_digests, guard=guard)


def _check_layout(name: str, seen: dict[str, tuple[str, bool]]) -> None:
    parts = name.split("/")
    prefix = ""
    for index, part in enumerate(parts):
        prefix = f"{prefix}/{part}" if prefix else part
        directory = index < len(parts) - 1
        previous, was_directory = seen.setdefault(prefix.casefold(), (prefix, directory))
        if previous != prefix or directory != was_directory:
            raise AssetConflict(f"图片资源路径冲突: {name} ({previous} / {prefix})")


def project_font_sources(spec: dict) -> list[str]:
    """Project-local font files: the default project font and every named font, once each."""
    sources = [(spec.get("project_font") or {}).get("source")]
    sources += [entry.get("source") for entry in spec.get("project_fonts") or [] if isinstance(entry, dict)]
    return list(dict.fromkeys(str(source) for source in sources if source))


def portable_asset_intents(spec: dict, resources: ProjectAssets, target: ProjectAssets) -> AssetIntents:
    """Prepare referenced images and original MP4 sidecars for one guarded publication.

    The caller adds the DSL intent and publishes both together. Identical target
    bytes (including when saving in place) remain CAS checks, not rewrites.
    """
    intents = AssetIntents(resources.resolve)
    seen: set[str] = set()
    layout: dict[str, tuple[str, bool]] = {}
    for scope, widget_id, raw_name in iter_asset_refs(spec):
        location = f"{scope}.{widget_id}.asset"
        try:
            name = normalize_asset_name(raw_name)
            if name in seen:
                continue
            seen.add(name)
            _check_layout(name, layout)
            source = resources.resolve(name)
            digest = None if source is None else file_digest(source)
            if digest is None:
                raise AssetConflict(missing_image_message(resources, scope, widget_id, name).removeprefix(f"{location}: "))
            destination = target.target(name)
            old = digest if destination == source else file_digest(destination)
            if old is not None and old != digest:
                raise AssetConflict(f"保存目标已有不同内容的同名图片: {name} ({destination})")
            intents.transfer(name, destination, old, source, digest)
        except (OSError, ValueError) as exc:
            raise AssetConflict(f"{location}: {exc}") from exc
    for font in project_font_sources(spec):
        source, destination = resources.font_path(font), target.font_path(font, must_exist=False)
        if destination in intents:
            continue
        digest, old = file_digest(source), file_digest(destination)
        if digest is None or old is not None and old != digest:
            raise AssetConflict(f"源字体已消失或目标已有不同内容的字体：{font}")
        intents[destination] = old, source
        intents.source_digests[destination] = digest
    for page in spec.get("pages", [spec]):
        for widget in page.get("widgets", ()):
            if "native_mp4" not in widget:
                continue
            name = widget["native_mp4"]
            try:
                source = project_mp4_path(resources.project_dir, name)
                destination = project_mp4_path(target.project_dir, name, must_exist=False)
                if destination in intents:
                    continue
                digest = file_digest(source)
                old = digest if source == destination else file_digest(destination)
                if digest is None or (old is not None and old != digest):
                    raise AssetConflict(f"源视频已消失或目标已有不同内容的视频: {name}")
                # Video paths always resolve inside one project; there is no builtin fallback.
                intents[destination] = old, source
                intents.source_digests[destination] = digest
            except (OSError, ValueError) as exc:
                raise AssetConflict(f"{page.get('name', '')}.{widget['id']}.native_mp4: {exc}") from exc
    return intents


def _reference_locations(spec: dict) -> dict[str, list[dict[str, str]]]:
    refs: dict[str, list[dict[str, str]]] = {}
    for scope, widget_id, raw_name in iter_asset_refs(spec):
        try:
            name = normalize_asset_name(raw_name)
        except ValueError:
            continue  # Unsafe references are reported by validation, not offered for migration.
        refs.setdefault(name, []).append({"scope": scope, "widget_id": widget_id})
    return refs


def legacy_candidates(spec: dict, resources: ProjectAssets) -> list[dict]:
    """List unresolved shared files and their exact approval fingerprints."""
    rows = []
    for name, locations in _reference_locations(spec).items():
        try:
            source = resources.legacy_source(name)
            digest = None if source is None else file_digest(source)
        except AssetConflict:
            continue  # An unsafe source is ineligible even with approval.
        if digest is not None:
            rows.append({"asset": name, "source": str(source), "digest": digest, "locations": locations})
    return rows


def migrate_legacy_assets(spec: dict, resources: ProjectAssets, confirmed: list[dict]) -> None:
    """Migrate only approved, unchanged candidates via one non-overwriting CAS."""
    if not isinstance(confirmed, list):
        raise AssetConflict("无效的共享图片迁入确认")
    if not confirmed:
        return
    refs = _reference_locations(spec)
    intents = AssetIntents(resources.legacy_source)
    layout: dict[str, tuple[str, bool]] = {}
    for row in confirmed:
        if not isinstance(row, dict) or not isinstance(row.get("asset"), str):
            raise AssetConflict("无效的共享图片迁入确认")
        name = row["asset"]
        if name not in refs:
            raise AssetConflict(f"迁入确认不属于当前工程: {name}")
        location = refs[name][0]
        try:
            _check_layout(name, layout)
            destination = resources.target(name)
            if destination in intents:
                raise AssetConflict(f"重复确认迁入图片: {name}")
            if file_digest(destination) is not None:
                raise AssetConflict(f"迁入目标已存在，不能覆盖图片: {name} ({destination})")
            source = resources.legacy_source(name)
            if source is None or row.get("source") != str(source):
                raise AssetConflict(f"共享图片迁入来源无效或已经改变: {name}")
            digest = file_digest(source)
            if digest is None or row.get("digest") != digest:
                raise AssetConflict(f"共享图片自确认后已改变: {name} ({source})")
            intents.transfer(name, destination, None, source, digest)
        except (OSError, ValueError) as exc:
            raise AssetConflict(f"{location['scope']}.{location['widget_id']}.asset: {exc}") from exc
    intents.publish(output=resources.image_dir)
