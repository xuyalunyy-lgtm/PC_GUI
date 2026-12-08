"""Production build inputs for a generated LVGL project (Generator API v2–v4)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from codegen.ir import ProjectIR as V2Project
from codegen.component_props import instance_assets
from domain.identifiers import image_symbol

if TYPE_CHECKING:
    from codegen.v3.ir import ProjectIR as V3Project


@dataclass(frozen=True)
class DeviceBuild:
    sources: tuple[str, ...]
    include_dirs: tuple[str, ...]

    def manifest(self) -> dict:
        return {"target": "ui_generated", "entry_header": "ui_generated.h",
                "sources": list(self.sources), "include_dirs": list(self.include_dirs)}

    def cmake(self, name: str) -> str:
        name = name.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
        sources = "\n".join(f'    "{source}"' for source in self.sources)
        includes = "\n".join(
            '    "${CMAKE_CURRENT_SOURCE_DIR}"' if folder == "." else f'    "${{CMAKE_CURRENT_SOURCE_DIR}}/{folder}"'
            for folder in self.include_dirs
        )
        return f'''cmake_minimum_required(VERSION 3.20)
project("{name}" LANGUAGES C)

# Portable LVGL UI package; no display, input or board dependency.
add_library(ui_generated STATIC
{sources}
)
target_include_directories(ui_generated PUBLIC
{includes}
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
'''


def device_build(project: V2Project | V3Project, font_sources: Iterable[str] = ()) -> DeviceBuild:
    sources = [f"pages/ui_page_{page.name}.c" for page in project.pages]
    sources.extend(f"components/ui_component_{component.name}.c" for component in project.components)
    sources.extend(("router/ui_router.c", "user/ui_user_hooks.c"))
    if project.translations:
        sources.append("ui_i18n.c")
    includes = [".", "pages", "components", "router", "user"]
    widgets = (widget for scope in (*project.pages, *project.components) for widget in scope.widgets)
    if isinstance(project, V2Project):
        images = (w.props["asset"] for w in widgets if w.type == "image" and w.props.get("asset"))
    else:
        images = (w.asset for w in widgets if w.kind.value == "image" and w.asset)
        sources.append("ui_styles.c")
        sources.extend(("data/ui_data_bindings.c", "user/ui_device_data_port.c", "user/ui_data_port_v2_compat.c"))
        includes.append("data")
    image_names = set(images)
    for scope in (*project.pages, *project.components):
        image_names.update(asset for _, asset in instance_assets(project, scope.widgets))
    image_names.update(p.default for c in project.components for p in c.visual_props if p.kind == "asset")
    sources.extend(sorted({f"dependencies/lvgl_assets/{image_symbol(asset)}.c" for asset in image_names}))
    fonts = sorted(set(font_sources))
    if fonts:
        sources.extend(fonts)
        includes.append("dependencies/fonts")
    return DeviceBuild(tuple(sources), tuple(includes))


def emit_cmake(project: V2Project | V3Project, font_sources: Iterable[str] = ()) -> str:
    """Standalone emitter, also available through codegen.emitters."""
    return device_build(project, font_sources).cmake(project.project)
