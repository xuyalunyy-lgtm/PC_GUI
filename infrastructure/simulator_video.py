"""Bind project-local video to the active page of the Windows native simulator."""
from pathlib import Path

from codegen.c_support import c_utf8_string
from codegen.names import CNameRegistry
from infrastructure.project_assets import project_mp4_path


def interlude_dispatch(project: dict, directory: Path | None, api: int) -> str:
    bindings = []
    declarations = ["bool ui_video_tick(lv_obj_t *box, const char *file, uint32_t *delay_ms);"]
    for component in project.get("components", ()):
        if any("native_mp4" in w for w in component.get("widgets", ())):
            raise ValueError("请在播放页的 container 上指定 native_mp4")
    for page in project["pages"]:
        widgets = [w for w in page.get("widgets", ()) if "native_mp4" in w]
        if not widgets:
            continue
        if len(widgets) != 1 or widgets[0]["type"] != "container":
            raise ValueError(f"{page['name']}: 每个播放页只能在一个 container 上指定 native_mp4")
        widget = widgets[0]
        path = project_mp4_path(directory, widget["native_mp4"])
        name = page["name"]
        if api == 1:
            # Legacy pages expose no router view. Their preview-only getter is
            # NULL before creation and is cleared by LVGL on page deletion.
            target = f"page_{name}_preview_video()"
            declarations.append(f"lv_obj_t *page_{name}_preview_video(void);")
            condition = target
        else:
            member = CNameRegistry().sanitize(widget["id"])
            fields = "widgets." if api >= 3 else ""
            target = f"ui_router_page_{name}(router)->{fields}{member}"
            condition = f"ui_router_current_page(router) == UI_PAGE_ID_{name.upper()}"
        bindings.append(f"""    if ({condition}) {{
        *file = {c_utf8_string(path.as_posix())};
        return {target};
    }}""")
    if not bindings:
        return ""
    return "\n".join([*declarations, "static lv_obj_t *video_target(ui_router_t *router, const char **file) {",
                      *bindings, "    return NULL;", "}", ""])
