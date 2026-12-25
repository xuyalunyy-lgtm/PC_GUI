"""Read-only validation of the publishables already present in a checkout."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ("lvgl_preview.js", "lvgl_preview.wasm", "lvgl_preview_runtime.js")
PUBLISHABLES = frozenset((*ARTIFACTS, "build-info.json", "THIRD_PARTY_LICENSES.txt"))


def validate_dist(dist: Path, runtime_source: Path) -> list[str]:
    """Validate both release trees without treating an absent 8.4 build as a fallback."""
    errors = _validate_release(dist, runtime_source, "9.5.0", "createLvglPreview")
    errors.extend(f"lvgl8/{error}" for error in _validate_release(
        dist / "lvgl8", runtime_source, "8.4.0", "createLvglPreview8"
    ))
    return errors


def _validate_release(dist: Path, runtime_source: Path, release: str, factory: str) -> list[str]:
    errors: list[str] = []
    if not dist.is_dir():
        return [f"Missing publishable directory: {dist}"]
    names = {path.name for path in dist.iterdir()}
    for name in sorted(PUBLISHABLES - names):
        errors.append(f"Missing publishable: {name}")
    if release == "9.5.0":
        names.discard("lvgl8")
    for name in sorted(names - PUBLISHABLES):
        errors.append(f"Unexpected publishable: {name}")
    for name in sorted(PUBLISHABLES & names):
        if not (dist / name).is_file():
            errors.append(f"Publishable is not a file: {name}")

    info_path = dist / "build-info.json"
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        artifacts = info["artifacts"]
        if info.get("lvgl_version") != release or info.get("factory") != factory:
            errors.append(f"Expected LVGL {release} ({factory}) in build-info.json")
        if info.get("color_depth") != 16 or info.get("display_format") != "RGB565":
            errors.append(f"Expected RGB565 display for LVGL {release} in build-info.json")
        if not isinstance(artifacts, dict):
            raise ValueError("artifacts must be an object")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        errors.append(f"Invalid build-info.json: {exc}")
        artifacts = {}
    for name in ARTIFACTS:
        path = dist / name
        if not path.is_file():
            continue
        entry = artifacts.get(name)
        if not isinstance(entry, dict):
            errors.append(f"Missing artifact metadata: {name}")
            continue
        data = path.read_bytes()
        if entry.get("sha256") != hashlib.sha256(data).hexdigest():
            errors.append(f"Artifact hash mismatch: {name}")
        if entry.get("bytes") != len(data):
            errors.append(f"Artifact size mismatch: {name}")

    runtime_dist = dist / "lvgl_preview_runtime.js"
    if not runtime_source.is_file():
        errors.append(f"Missing runtime source: {runtime_source}")
    elif runtime_dist.is_file() and runtime_source.read_bytes() != runtime_dist.read_bytes():
        errors.append("Runtime source and dist differ; rebuild and commit the publishables")
    return errors


def main() -> int:
    errors = validate_dist(ROOT / "preview_wasm" / "dist", ROOT / "preview_wasm" / "js" / "lvgl_preview_runtime.js")
    if errors:
        print("Committed dist validation failed:\n" + "\n".join(f"- {error}" for error in errors))
        return 1
    print("Committed dist: publishables, hashes, sizes and runtime source match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
