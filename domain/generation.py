"""One generation target policy for CLI, editor, diagnostics and code emission."""
from __future__ import annotations

from typing import Any, Literal

from domain.generator_versions import parse_api_version
from domain.lvgl_targets import project_target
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
        2 if project.get("framework") == "lvgl" and ("lvgl_release" in project or str(project.get("lvgl_version", "9")) == "9") else 1
    )
    if project.get("framework") == "lvgl" and "lvgl_release" in project and version == 1:
        raise ValueError(f"LVGL {project_target(project).release} 设备目标需要生成器 API v2 或更高版本")
    minimum = 4 if requires_data_port_v4(project) else 3 if requires_data_port(project) else 1
    if project.get("data_presets"):
        minimum = max(minimum, 3)
    if minimum >= 3:
        if project.get("framework") != "lvgl" or str(project.get("lvgl_version", "9")) != "9":
            raise ValueError("数据契约需要 LVGL 9 Generator API v3；请升级项目或移除数据连接")
        version = max(version, minimum)
    if (project.get("display_target") or project.get("project_font") or
            project.get("themes") or project.get("design_tokens") or project.get("overlays") or
            any(p.get("timelines") for p in project["pages"]) or
            any(c.get("prop_bindings") for c in project.get("components", ()))):
        version = max(2, version)
    if version == 1 and project.get("framework") == "lvgl":
        # The frozen v1 emitter has no series, multi-cell/tab or page backdrop
        # setters. Resolve these designs to the device emitter without migrating
        # the saved JSON or changing the output of existing v1 designs.
        scopes = [*project["pages"], *project.get("components", [])]
        if any((page.get("style") or {}).get("bg_color") for page in project["pages"]) or any(
            (w["type"] == "chart" and w.get("samples"))
            or w["type"] in {"line", "spangroup", "spinbox"} or {"scroll_snap_x", "scroll_snap_y", "scrollbar_mode"}.intersection(w)
            or w.get("animation") or any(e.get("transition") for e in (w.get("events") or {}).values())
            or any({"transform_scale", "outline_color", "shadow_color", "bg_grad_color", "bg_grad_dir", "line_color", "line_width", "font_id"}.intersection(props)
                   for props in [w.get("style", {}), *(r.get("props", {}) for r in w.get("styles", []))])
            or (w["type"] == "table" and w.get("text"))
            or (w["type"] == "tabview" and any(sep in str(w.get("text", "")) for sep in ("\n", "\r")))
            for scope in scopes for w in scope.get("widgets", [])
        ):
            version = 2
    if any((c.get("plain_root") and any(w.get("events") for w in c.get("widgets", ())))
           or any(e.get("transition") for w in c.get("widgets", ()) for e in (w.get("events") or {}).values())
           for c in project.get("components") or () if isinstance(c, dict)):
        version = max(4, version)
    if project.get("framework") != "lvgl":
        return 1
    target = project_target(project)
    if target.major == "8" and "lvgl_release" in project:
        if any(w.get("events") for c in project.get("components") or () for w in c.get("widgets") or ()):
            raise ValueError("LVGL 8 后端尚不支持组件内部事件")
    if version > target.max_generator_api:
        raise ValueError(f"LVGL {target.release} 尚不支持生成器 API v{version}，请选择 LVGL 9 或调整工程功能")
    return version


def capability_backend(version: int | str) -> Literal["v2", "v3"]:
    """V3 and V4 use the same widget/property capability implementation."""
    return "v3" if parse_api_version(version) >= 3 else "v2"
