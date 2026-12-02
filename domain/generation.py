"""One generation target policy for CLI, editor, diagnostics and code emission."""
from __future__ import annotations

from typing import Any, Literal

from domain.generator_versions import parse_api_version
from domain.project import normalize_project, requires_data_port, requires_data_port_v4


def resolve_generation_target(spec: dict[str, Any], override: int | str | None = None) -> int:
    """Resolve explicit override, project option, then the framework default.

    Data contracts establish a minimum version; choosing an older API must
    never silently omit the device-data boundary. V4 shares V3's emitters but
    has a distinct public data contract. Qt continues to use the legacy API.
    """
    project = normalize_project(spec, copy_data=False)
    requested = override if override is not None else project.get("generator_api_version")
    version = parse_api_version(requested) if requested is not None else (
        2 if project.get("framework") == "lvgl" and str(project.get("lvgl_version", "9")) == "9" else 1
    )
    minimum = 4 if requires_data_port_v4(project) else 3 if requires_data_port(project) else 1
    if minimum >= 3:
        if project.get("framework") != "lvgl" or str(project.get("lvgl_version", "9")) != "9":
            raise ValueError("数据契约需要 LVGL 9 Generator API v3；请升级项目或移除数据连接")
        version = max(version, minimum)
    if project.get("display_target"):
        version = max(2, version)
    if any(c.get("plain_root") and any(w.get("events") for w in c.get("widgets", ()))
           for c in project.get("components") or () if isinstance(c, dict)):
        version = max(4, version)
    return version if project.get("framework") == "lvgl" else 1


def capability_backend(version: int | str) -> Literal["v2", "v3"]:
    """V3 and V4 use the same widget/property capability implementation."""
    return "v3" if parse_api_version(version) >= 3 else "v2"
