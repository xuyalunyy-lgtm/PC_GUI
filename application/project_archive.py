"""An editable project snapshot: project.json and precisely its portable resources."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import shutil
import zipfile

from application.project_assets import portable_asset_intents
from domain.project import validate_spec
from infrastructure.project_assets import ProjectAssets, iter_asset_refs, normalize_asset_name
from infrastructure.publication import file_digest, publish_files, recover_publication


def pack_project(spec, resources, archive):
    validate_spec(spec)
    archive = Path(archive).absolute()
    if not archive.name.lower().endswith(".lvglproj.zip"):
        raise ValueError("工程归档扩展名应为 .lvglproj.zip")
    old = file_digest(archive)
    with TemporaryDirectory() as folder:
        root = Path(folder)
        intents = portable_asset_intents(spec, resources, ProjectAssets(root / "images"))
        candidate = root / "archive.zip"
        with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED) as out:
            out.writestr("project.json", json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
            for target, (_, source) in intents.items():
                name = target.relative_to(root).as_posix()
                with source.open("rb") as src, out.open(name, "w", force_zip64=True) as dst:
                    digest = hashlib.sha256()
                    while block := src.read(1024 * 1024):
                        digest.update(block)
                        dst.write(block)
                if digest.hexdigest() != intents.source_digests[target]:
                    raise ValueError(f"打包时资源已改变：{name}")
        publish_files({archive: (old, candidate)}, output=archive.parent)
    return archive


def unpack_project(archive, directory):
    directory = Path(directory).absolute()
    document = directory / "project.json"
    recover_publication(document=document, output=directory)
    with TemporaryDirectory() as folder:
        root = Path(folder)
        try:
            with zipfile.ZipFile(archive) as src:
                names = [item.filename for item in src.infolist() if not item.is_dir()]
                if "project.json" not in names or len({n.casefold() for n in names}) != len(names):
                    raise ValueError("工程归档缺少 project.json 或存在重复文件名")
                raw = src.read("project.json")
                spec = json.loads(raw.decode("utf-8-sig"))
                validate_spec(spec)
                expected = {"images/" + normalize_asset_name(n) for _, _, n in iter_asset_refs(spec)}
                for entry in spec.get("project_fonts") or []:
                    if isinstance(entry, dict) and entry.get("source"):
                        fp = resources.font_path(str(entry["source"]))
                        archive.write(fp, str(entry["source"]))
                if font := spec.get("project_font", {}).get("source"):
                    expected.add(font)
                for page in spec.get("pages", [spec]):
                    expected.update(w["native_mp4"] for w in page.get("widgets", []) if "native_mp4" in w)
                if set(names) != expected | {"project.json"}:
                    raise ValueError("归档文件与工程资源引用不一致：" + ", ".join(sorted(set(names) ^ (expected | {"project.json"}))))
                for name in sorted(expected):
                    if normalize_asset_name(name) != name:
                        raise ValueError(f"无效归档路径：{name}")
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with src.open(name) as inp, path.open("xb") as out:
                        shutil.copyfileobj(inp, out)
        except zipfile.BadZipFile as exc:
            raise ValueError("工程 ZIP 损坏") from exc
        intents = portable_asset_intents(spec, ProjectAssets(root / "images", bundled_dir=None),
                                         ProjectAssets(directory / "images"))
        old = file_digest(document)
        if old is not None and old != hashlib.sha256(raw).hexdigest():
            raise ValueError(f"目标已有不同的工程：{document}")
        intents[document] = old, raw
        intents.publish(document=document, output=directory)
    return document
