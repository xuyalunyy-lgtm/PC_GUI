"""Text of a generated native simulator project (CMakeLists.txt, lv_conf.h, main.c) and the settings baked into it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, TYPE_CHECKING

from domain.display_profile import project_for_display
from domain.generation import resolve_generation_target
from domain.lvgl_targets import project_target
from domain.project import CONTAINER_TYPES, normalize_project, project_font_sizes, project_font_symbol

if TYPE_CHECKING:
    from infrastructure.lvgl_simulator import SimulatorProject


PREVIEW_BACKEND_SDL = "sdl"
PREVIEW_BACKEND_WINDOWS = "windows_legacy"
DEFAULT_PREVIEW_BACKEND = PREVIEW_BACKEND_SDL


LIVE_GEOMETRY_FIELDS = {"x", "y", "width", "height"}
LIVE_HOT_FIELDS = LIVE_GEOMETRY_FIELDS | {"text", "style", "styles", "min_value", "max_value", "value"}


def normalize_preview_backend(value: str | None) -> str:
    raw = str(value or DEFAULT_PREVIEW_BACKEND).strip().lower()
    if raw in {"windows", "windows_legacy", "win32", "windows_driver"}:
        return PREVIEW_BACKEND_WINDOWS
    if raw in {"sdl", "sdl2"}:
        return PREVIEW_BACKEND_SDL
    return raw


def live_hot_fields_for(widget: dict[str, Any]) -> set[str]:
    """Fields that leaf widgets may mutate over IPC.  Containers rebuild instead."""
    if widget.get("type") in CONTAINER_TYPES:
        return LIVE_HOT_FIELDS - LIVE_GEOMETRY_FIELDS
    return LIVE_HOT_FIELDS


def lvgl_structure_key(spec: dict[str, Any]) -> str:
    """Fingerprint generated C structure; hot leaf fields stay out of the hash."""
    project = normalize_project(project_for_display(spec))
    pages = []
    for page in project.get("pages", []):
        widgets = [{key: widget.get(key) for key in widget if key not in live_hot_fields_for(widget)} for widget in page.get("widgets", [])]
        pages.append({"name": page.get("name"), "widgets": widgets})
    relevant = {
        "lvgl_target": project_target(project).release,
        "screen": project.get("screen"),
        "components": project.get("components"),
        "pages": pages,
        "font_sizes": project_font_sizes(project),
    }
    return hashlib.sha256(json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def dsl_ipc_fingerprint(spec: dict[str, Any]) -> str:
    return lvgl_structure_key(spec)[:16]


def _cmake_text(project: SimulatorProject, profile: dict[str, Any], sources: list[Path], include_dirs: list[Path],
                *, interlude: bool = False) -> str:
    lvgl_root = Path(str(profile["lvgl_root"])).as_posix()
    compiler_line = f'set(CMAKE_C_COMPILER "{Path(str(profile["compiler"])).as_posix()}")\n' if profile.get("compiler") and Path(str(profile["compiler"])).exists() else ""
    source_lines = "\n    ".join(f'"{path.relative_to(project.root).as_posix()}"' for path in sources)
    include_lines = "\n    ".join(f'"${{CMAKE_CURRENT_SOURCE_DIR}}/{path.relative_to(project.root).as_posix()}"'
                                  for path in include_dirs)
    backend = normalize_preview_backend(str(profile.get("backend", DEFAULT_PREVIEW_BACKEND)))
    extra_includes = ""
    extra_defs = "UI_LIVE_PREVIEW=1"
    extra_libs = "lvgl ws2_32 user32"
    post_build = ""
    if backend == PREVIEW_BACKEND_SDL or interlude:
        include = Path(str(profile.get("sdl_include", ""))).as_posix()
        import_lib = Path(str(profile.get("sdl_import", ""))).as_posix()
        dll = Path(str(profile.get("sdl_dll", ""))).as_posix()
        extra_includes = f'\n    "{include}"'
        extra_libs = f'lvgl "{import_lib}" ws2_32 user32'
        post_build = f'''
add_custom_command(TARGET {project.executable_name[:-4]} POST_BUILD
    COMMAND ${{CMAKE_COMMAND}} -E copy_if_different "{dll}" "$<TARGET_FILE_DIR:{project.executable_name[:-4]}>")
'''
    if backend == PREVIEW_BACKEND_SDL:
        # The display driver belongs to lvgl; the video scaler only needs SDL
        # in the simulator executable, including with the legacy Windows driver.
        lvgl_sdl_includes = f'target_include_directories(lvgl PUBLIC "{include}")\n'
        extra_defs += " SDL_MAIN_HANDLED=1 UI_PREVIEW_SDL=1"
    else:
        lvgl_sdl_includes = ""
        extra_defs += " UI_PREVIEW_WINDOWS=1"
    v8 = profile.get("lvgl_major") == "8"
    languages = "C"
    video_source = ""
    if interlude:
        languages = "C CXX"
        compiler = Path(str(profile.get("compiler") or "clang"))
        if compiler.name == "clang.exe" and compiler.with_name("clang++.exe").is_file():
            compiler_line += f'set(CMAKE_CXX_COMPILER "{compiler.with_name("clang++.exe").as_posix()}")\n'
        video_source = " simulator_mp4.cpp"
        extra_defs += " UI_PREVIEW_MP4=1"
        extra_libs += " mfreadwrite mfplat mfuuid ole32"
        post_build += f'''
target_compile_features({project.executable_name[:-4]} PRIVATE cxx_std_17)
if(MINGW)
    target_link_options({project.executable_name[:-4]} PRIVATE -static)
endif()
'''
    config = 'set(LV_CONF_PATH "${CMAKE_CURRENT_SOURCE_DIR}/lv_conf.h" CACHE FILEPATH "" FORCE)' if v8 else ""
    return f'''cmake_minimum_required(VERSION 3.20)
{compiler_line}project(ui_lvgl_simulator {languages})
{config}
set(LV_BUILD_CONF_PATH "${{CMAKE_CURRENT_SOURCE_DIR}}/lv_conf.h")
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "Simulator does not build LVGL demos" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "Simulator does not build LVGL examples" FORCE)
add_subdirectory("{lvgl_root}" lvgl_build EXCLUDE_FROM_ALL)
{lvgl_sdl_includes}set(UI_GENERATED_SOURCES
    {source_lines}
)
add_executable({project.executable_name[:-4]} simulator_main.c{video_source} ${{UI_GENERATED_SOURCES}})
target_include_directories({project.executable_name[:-4]} PRIVATE
    {include_lines}{extra_includes})
target_compile_definitions({project.executable_name[:-4]} PRIVATE {extra_defs})
target_link_libraries({project.executable_name[:-4]} PRIVATE {extra_libs})
{post_build}'''


def simulator_memory_budget(width: int, height: int) -> int:
    """Return simulator heap bytes for double buffering plus GIF/layer headroom."""
    frame_bytes = max(1, int(width)) * max(1, int(height)) * 4  # XRGB/ARGB8888
    double_buffer_bytes = frame_bytes * 2
    # Snapshot needs a full extra frame plus layer scratch; Windows driver
    # already keeps two display buffers.  Never use less than 8 MiB.
    return max(8 * 1024 * 1024, double_buffer_bytes + frame_bytes * 3 + 4 * 1024 * 1024)


def _lv_conf_text(width: int, height: int, backend: str = DEFAULT_PREVIEW_BACKEND) -> str:
    frame_bytes = width * height * 4
    memory_bytes = simulator_memory_budget(width, height)
    backend = normalize_preview_backend(backend)
    if backend == PREVIEW_BACKEND_SDL:
        driver = '''#define LV_USE_SDL 1
#define LV_SDL_INCLUDE_PATH <SDL2/SDL.h>
#define LV_SDL_RENDER_MODE LV_DISPLAY_RENDER_MODE_DIRECT
#define LV_SDL_BUF_COUNT 1
#define LV_SDL_ACCELERATED 1
#define LV_SDL_FULLSCREEN 0
#define LV_SDL_DIRECTEXIT 0
#define LV_USE_WINDOWS 0
#define LV_USE_OS LV_OS_NONE'''
    else:
        driver = '''#define LV_USE_WINDOWS 1
#define LV_USE_OS LV_OS_WINDOWS
#define LV_USE_SDL 0'''
    return f'''#ifndef LV_CONF_H
#define LV_CONF_H
{driver}
/* Generated from the configured {width} x {height} screen.
 * The heap covers display buffers, snapshot/GIF frames, and UI headroom. */
#define UI_SIMULATOR_FRAME_BYTES ({frame_bytes}U)
#define UI_SIMULATOR_DOUBLE_BUFFER_BYTES ({frame_bytes * 2}U)
#define LV_USE_STDLIB_MALLOC LV_STDLIB_BUILTIN
#define LV_MEM_SIZE ({memory_bytes}U)
#define LV_USE_GIF 1
#define LV_USE_SNAPSHOT 1
/* Match the desktop preview's bundled Source Han Sans family.  LVGL ships
 * this compact CJK subset, so no filesystem font loading is needed at run time. */
#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1
#define LV_FONT_MONTSERRAT_14 1
#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#endif
'''


def _main_text(project: dict[str, Any], backend: str = DEFAULT_PREVIEW_BACKEND) -> str:
    width, height = int(project["screen"]["width"]), int(project["screen"]["height"])
    font_cases = "\n".join(f"    case {size}: return &{project_font_symbol(size)};" for size in project_font_sizes(project))
    fingerprint = dsl_ipc_fingerprint(project)
    backend_name = normalize_preview_backend(backend)
    api = resolve_generation_target(project)
    includes = '#include "ui_generated.h"\n#include "ui_user_hooks.h"'
    if api == 1:
        includes = '#include "ui_router.h"\n#define ui_router_current_root ui_router_current'
        router_startup = """    ui_router_t *router = ui_router_create(lv_display_get_screen_active(display));
    ui_live_router = router;"""
    elif api >= 3:
        router_startup = """    ui_project_t project;
    ui_project_hooks_t hooks;
    memset(&project, 0, sizeof(project));
    ui_project_hooks_init(&hooks);
    if (!ui_project_init(&project, lv_display_get_screen_active(display), &hooks, NULL)) {
        lv_unlock();
        return 4;
    }
    ui_router_t *router = &project.router;
    ui_live_router = router;"""
    else:
        router_startup = """    ui_project_hooks_t hooks;
    memset(&hooks, 0, sizeof(hooks));
    ui_user_hooks_configure(&hooks);
    ui_router_t *router = ui_router_create(lv_display_get_screen_active(display), &hooks, NULL);
    ui_live_router = router;"""
    return f'''#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef UI_PREVIEW_SDL
#ifndef SDL_MAIN_HANDLED
#define SDL_MAIN_HANDLED
#endif
#include <SDL2/SDL.h>
#endif
#include "lvgl.h"
{includes}
#include "ui_project_font.h"
#ifdef UI_PREVIEW_MP4
#include "video_target.h"
#endif

#define UI_LIVE_MAX_OBJECTS 128
#define UI_FRAME_MAGIC 0x55494652U
#define UI_IPC_QUEUE 64
#define UI_IPC_HISTORY 32
#define UI_DSL_FINGERPRINT "{fingerprint}"
#define UI_PREVIEW_BACKEND "{backend_name}"
typedef struct {{ char id[64]; lv_obj_t *obj; }} ui_live_object_t;
typedef struct {{
    uint32_t magic, width, height, stride, sequence, data_size;
    uint8_t pixels[{width * height * 4}];
}} ui_frame_mapping_t;
typedef struct {{
    char sequence[16];
    char fingerprint[24];
    uint32_t page_gen;
    char op[16];
    char id[64];
    char args[768];
    struct sockaddr_in peer;
    int peer_size;
}} ui_ipc_job_t;
static ui_live_object_t ui_live_objects[UI_LIVE_MAX_OBJECTS];
static unsigned ui_live_object_count = 0;
static SOCKET ui_live_socket = INVALID_SOCKET;
static HANDLE ui_frame_handle = NULL;
static ui_frame_mapping_t *ui_frame_mapping = NULL;
static ui_router_t *ui_live_router = NULL;
static uint32_t ui_page_generation = 1;
static ui_ipc_job_t ui_ipc_queue[UI_IPC_QUEUE];
static unsigned ui_ipc_qhead = 0, ui_ipc_qcount = 0;
static char ui_cmd_hist[UI_IPC_HISTORY][192];
static unsigned ui_cmd_hist_n = 0;
static char ui_last_command[192] = "none";
static const char *ui_current_page_name = "";
static volatile uint32_t ui_crash_frame = 0;

static void ui_cmd_remember(const char *line) {{
    if (!line) return;
    strncpy(ui_last_command, line, sizeof(ui_last_command) - 1);
    ui_last_command[sizeof(ui_last_command) - 1] = '\\0';
    strncpy(ui_cmd_hist[ui_cmd_hist_n % UI_IPC_HISTORY], line, 191);
    ui_cmd_hist[ui_cmd_hist_n % UI_IPC_HISTORY][191] = '\\0';
    ui_cmd_hist_n++;
}}

static LONG WINAPI ui_crash_filter(EXCEPTION_POINTERS *info) {{
    FILE *file = fopen("crash.json", "w");
    if (file) {{
        unsigned code = info && info->ExceptionRecord ? info->ExceptionRecord->ExceptionCode : 0;
        fprintf(file, "{{\\n  \\"exception\\": \\"0x%08X\\",\\n  \\"backend\\": \\"%s\\",\\n  \\"last_command\\": \\"%s\\",\\n  \\"page\\": \\"%s\\",\\n  \\"frame\\": %u\\n}}\\n",
                code, UI_PREVIEW_BACKEND, ui_last_command, ui_current_page_name, ui_crash_frame);
        fclose(file);
    }}
    return EXCEPTION_EXECUTE_HANDLER;
}}

static const lv_font_t *ui_live_font_for_size(int size) {{
    switch (size) {{
{font_cases}
    default: return &ui_project_font;
    }}
}}

static void ui_live_apply_font_tree(lv_obj_t *obj, const lv_font_t *font) {{
    if (!obj) return;
    if (!font) font = &ui_project_font;
    lv_obj_set_style_text_font(obj, font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_apply_font_tree(lv_obj_get_child(obj, (int32_t)index), font);
    }}
}}

/* Give the project font only to objects that would draw with no font or LV_FONT_DEFAULT,
   keeping fonts the generated code set (component widgets, keyboards, theme-styled widgets). */
static void ui_live_fill_font_tree(lv_obj_t *obj, const lv_font_t *font) {{
    if (!obj) return;
    const lv_font_t *own = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
    if (!own || own == LV_FONT_DEFAULT) {{
        lv_obj_set_style_text_font(obj, font, LV_PART_MAIN);
        own = font;
    }}
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_fill_font_tree(lv_obj_get_child(obj, (int32_t)index), own);
    }}
}}

static void ui_live_ensure_font_tree(lv_obj_t *obj) {{
    if (!obj) return;
    const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
    if (!font) lv_obj_set_style_text_font(obj, &ui_project_font, LV_PART_MAIN);
    lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_MAIN);
    uint32_t child_count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < child_count; index++) {{
        ui_live_ensure_font_tree(lv_obj_get_child(obj, (int32_t)index));
    }}
}}

static void ui_live_fix_dropdown_fonts(lv_obj_t *obj) {{
    if (!obj) return;
    if (lv_obj_check_type(obj, &lv_dropdown_class)) {{
        lv_obj_t *list = lv_dropdown_get_list(obj);
        const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
        if (list) ui_live_apply_font_tree(list, font ? font : &ui_project_font);
    }}
    uint32_t count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < count; index++)
        ui_live_fix_dropdown_fonts(lv_obj_get_child(obj, (int32_t)index));
}}

static void ui_live_fix_overlay_fonts(void) {{
    /* Dropdown lists live on the top layer and otherwise use LV_FONT_DEFAULT. */
    lv_obj_t *top = lv_layer_top();
    lv_obj_t *sys = lv_layer_sys();
    if (top) lv_obj_set_style_text_font(top, &ui_project_font, LV_PART_MAIN);
    if (sys) lv_obj_set_style_text_font(sys, &ui_project_font, LV_PART_MAIN);
    ui_live_fix_dropdown_fonts(lv_screen_active());
}}

static void ui_on_dropdown_font(lv_event_t *event) {{
    lv_obj_t *obj = lv_event_get_current_target(event);
    if (!obj || !lv_obj_check_type(obj, &lv_dropdown_class)) return;
    lv_obj_t *list = lv_dropdown_get_list(obj);
    const lv_font_t *font = lv_obj_get_style_text_font(obj, LV_PART_MAIN);
    if (list) {{
        lv_obj_set_style_text_font(list, font ? font : &ui_project_font, LV_PART_MAIN);
        lv_obj_set_style_text_opa(list, LV_OPA_COVER, LV_PART_MAIN);
    }}
}}

void ui_live_register(const char *id, lv_obj_t *obj) {{
    if (!id || !obj) return;
    /* Prefer the project subset font where LVGL would fall back to LV_FONT_DEFAULT
       (compact CJK, missing many UI glyphs); like the device, keep fonts the
       generated code set, keyboards included (their symbols fall back per glyph). */
    ui_live_fill_font_tree(obj, &ui_project_font);
    if (lv_obj_check_type(obj, &lv_keyboard_class)) lv_obj_set_style_text_opa(obj, LV_OPA_COVER, LV_PART_ITEMS);
    if (lv_obj_check_type(obj, &lv_dropdown_class)) {{
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_CLICKED, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_PRESSED, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_READY, NULL);
        lv_obj_add_event_cb(obj, ui_on_dropdown_font, LV_EVENT_VALUE_CHANGED, NULL);
    }}
    for (unsigned index = 0; index < ui_live_object_count; index++) {{
        if (strcmp(ui_live_objects[index].id, id) == 0) {{ ui_live_objects[index].obj = obj; return; }}
    }}
    if (ui_live_object_count >= UI_LIVE_MAX_OBJECTS) return;
    strncpy(ui_live_objects[ui_live_object_count].id, id, sizeof(ui_live_objects[0].id) - 1);
    ui_live_objects[ui_live_object_count].id[sizeof(ui_live_objects[0].id) - 1] = '\\0';
    ui_live_objects[ui_live_object_count++].obj = obj;
}}

static lv_obj_t *ui_live_find(const char *id) {{
    for (unsigned index = 0; index < ui_live_object_count; index++) {{
        if (strcmp(ui_live_objects[index].id, id) == 0) {{
            lv_obj_t *obj = ui_live_objects[index].obj;
            if (obj && lv_obj_is_valid(obj)) return obj;
            return NULL;
        }}
    }}
    return NULL;
}}

static bool ui_live_allows(lv_obj_t *obj, const char *op) {{
    if (!obj || !op) return false;
    bool layout_host = lv_obj_check_type(obj, &lv_obj_class) && lv_obj_get_style_layout(obj, LV_PART_MAIN) != 0;
    bool complex = lv_obj_check_type(obj, &lv_list_class) || lv_obj_check_type(obj, &lv_tabview_class)
        || lv_obj_check_type(obj, &lv_tileview_class) || lv_obj_check_type(obj, &lv_table_class);
    if (strcmp(op, "GEOMETRY") == 0) return !layout_host && !complex;
    if (strcmp(op, "STYLE") == 0 || strcmp(op, "STYLE_CLEAR") == 0) return !layout_host && !complex;
    if (strcmp(op, "TEXT") == 0)
        return lv_obj_check_type(obj, &lv_label_class) || lv_obj_check_type(obj, &lv_button_class)
            || lv_obj_check_type(obj, &lv_checkbox_class) || lv_obj_check_type(obj, &lv_textarea_class);
    if (strcmp(op, "SLIDER") == 0) return lv_obj_check_type(obj, &lv_slider_class);
    if (strcmp(op, "ARC") == 0) return lv_obj_check_type(obj, &lv_arc_class);
    if (strcmp(op, "VALUE") == 0)
        return lv_obj_check_type(obj, &lv_slider_class) || lv_obj_check_type(obj, &lv_arc_class) || lv_obj_check_type(obj, &lv_bar_class);
    return false;
}}

static void ui_live_set_text(lv_obj_t *obj, const char *text) {{
    if (!obj) return;
    text = text ? text : "";
    if (lv_obj_check_type(obj, &lv_label_class)) {{
        lv_label_set_text(obj, text);
        return;
    }}
    uint32_t count = lv_obj_get_child_count(obj);
    for (uint32_t index = 0; index < count; index++) {{
        lv_obj_t *child = lv_obj_get_child(obj, (int32_t)index);
        if (lv_obj_check_type(child, &lv_label_class)) {{
            lv_label_set_text(child, text);
            return;
        }}
    }}
}}

static uint32_t ui_live_color(const char *value) {{
    if (!value) return 0;
    return (uint32_t)strtoul(value[0] == '#' ? value + 1 : value, NULL, 16);
}}

static lv_style_selector_t ui_live_selector(const char *part, const char *state) {{
    lv_part_t p = LV_PART_MAIN;
    lv_state_t s = LV_STATE_DEFAULT;
    if (part && strcmp(part, "indicator") == 0) p = LV_PART_INDICATOR;
    else if (part && strcmp(part, "knob") == 0) p = LV_PART_KNOB;
    else if (part && strcmp(part, "items") == 0) p = LV_PART_ITEMS;
    else if (part && strcmp(part, "selected") == 0) p = LV_PART_SELECTED;
    else if (part && strcmp(part, "cursor") == 0) p = LV_PART_CURSOR;
    else if (part && strcmp(part, "scrollbar") == 0) p = LV_PART_SCROLLBAR;
    if (state && strcmp(state, "pressed") == 0) s = LV_STATE_PRESSED;
    else if (state && strcmp(state, "focused") == 0) s = LV_STATE_FOCUSED;
    else if (state && strcmp(state, "checked") == 0) s = LV_STATE_CHECKED;
    else if (state && strcmp(state, "disabled") == 0) s = LV_STATE_DISABLED;
    else if (state && strcmp(state, "edited") == 0) s = LV_STATE_EDITED;
    return p | s;
}}

static void ui_live_set_style(lv_obj_t *obj, const char *property, const char *value) {{
    if (!obj || !property || !value) return;
    char token[96]; strncpy(token, property, sizeof(token) - 1); token[sizeof(token) - 1] = '\\0';
    char *part = strchr(token, ':'); char *state = NULL;
    if (part) {{ *part++ = '\\0'; state = strchr(part, ':'); if (state) *state++ = '\\0'; }}
    lv_style_selector_t selector = ui_live_selector(part, state);
    if (strcmp(token, "bg_color") == 0) lv_obj_set_style_bg_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "text_color") == 0) lv_obj_set_style_text_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "border_color") == 0) lv_obj_set_style_border_color(obj, lv_color_hex(ui_live_color(value)), selector);
    else if (strcmp(token, "border_width") == 0) lv_obj_set_style_border_width(obj, atoi(value), selector);
    else if (strcmp(token, "radius") == 0) lv_obj_set_style_radius(obj, atoi(value), selector);
    else if (strcmp(token, "opa") == 0) lv_obj_set_style_opa(obj, (lv_opa_t)atoi(value), selector);
    else if (strcmp(token, "pad_all") == 0) lv_obj_set_style_pad_all(obj, atoi(value), selector);
    else if (strcmp(token, "font_size") == 0) lv_obj_set_style_text_font(obj, ui_live_font_for_size(atoi(value)), selector);
}}

static void ui_live_clear_style(lv_obj_t *obj, const char *property) {{
    if (!obj || !property) return;
    char token[96]; strncpy(token, property, sizeof(token) - 1); token[sizeof(token) - 1] = '\\0';
    char *part = strchr(token, ':'); char *state = NULL;
    if (part) {{ *part++ = '\\0'; state = strchr(part, ':'); if (state) *state++ = '\\0'; }}
    lv_style_selector_t selector = ui_live_selector(part, state);
    if (strcmp(token, "bg_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, selector);
    else if (strcmp(token, "text_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_COLOR, selector);
    else if (strcmp(token, "border_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_COLOR, selector);
    else if (strcmp(token, "border_width") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BORDER_WIDTH, selector);
    else if (strcmp(token, "radius") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_RADIUS, selector);
    else if (strcmp(token, "opa") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_OPA, selector);
    else if (strcmp(property, "pad_all") == 0) {{
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_TOP, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_BOTTOM, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_LEFT, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(obj, LV_STYLE_PAD_RIGHT, LV_PART_MAIN);
    }}
    else if (strcmp(property, "indicator_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_INDICATOR);
    else if (strcmp(property, "knob_color") == 0) lv_obj_remove_local_style_prop(obj, LV_STYLE_BG_COLOR, LV_PART_KNOB);
    else if (strcmp(property, "font_size") == 0) {{
        lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_FONT, LV_PART_MAIN);
        ui_live_apply_font_tree(obj, lv_obj_get_style_text_font(obj, LV_PART_MAIN));
    }}
}}

static void ui_frame_open(const char *name) {{
    if (!name || !name[0]) return;
    wchar_t wide_name[160];
    if (!MultiByteToWideChar(CP_UTF8, 0, name, -1, wide_name, (int)(sizeof(wide_name) / sizeof(wide_name[0])))) return;
    ui_frame_handle = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, wide_name);
    if (!ui_frame_handle)
        ui_frame_handle = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(ui_frame_mapping_t), wide_name);
    if (!ui_frame_handle) return;
    ui_frame_mapping = (ui_frame_mapping_t *)MapViewOfFile(ui_frame_handle, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(ui_frame_mapping_t));
}}

static bool ui_frame_commit(const uint8_t *src, uint32_t src_stride, uint32_t w, uint32_t h) {{
    if (!src || w == 0 || h == 0) return false;
    if (w > {width}U) w = {width}U;
    if (h > {height}U) h = {height}U;
    const uint32_t dst_stride = {width}U * 4U;
    for (uint32_t row = 0; row < h; row++)
        memcpy(ui_frame_mapping->pixels + row * dst_stride, src + row * src_stride, w * 4U);
    ui_frame_mapping->width = w;
    ui_frame_mapping->height = h;
    ui_frame_mapping->stride = dst_stride;
    ui_frame_mapping->data_size = dst_stride * h;
    ui_frame_mapping->sequence++;
    MemoryBarrier();
    ui_frame_mapping->magic = UI_FRAME_MAGIC;
    return true;
}}

static lv_obj_t *ui_live_snapshot_target(void) {{
    if (ui_live_router) {{
        lv_obj_t *page = ui_router_current_root(ui_live_router);
        if (page) return page;
    }}
    return lv_screen_active();
}}

static bool ui_frame_publish(void) {{
    if (!ui_frame_mapping) return false;
    lv_refr_now(NULL);
    lv_obj_t *screen = ui_live_snapshot_target();
    lv_draw_buf_t *snapshot = screen ? lv_snapshot_take(screen, LV_COLOR_FORMAT_XRGB8888) : NULL;
    if (!snapshot && screen) snapshot = lv_snapshot_take(screen, LV_COLOR_FORMAT_ARGB8888);
    if (snapshot && snapshot->data && snapshot->header.w && snapshot->header.h) {{
        bool ok = ui_frame_commit(snapshot->data, snapshot->header.stride, snapshot->header.w, snapshot->header.h);
        lv_draw_buf_destroy(snapshot);
        return ok;
    }}
    if (snapshot) lv_draw_buf_destroy(snapshot);
    /* Do not copy lv_display_get_buf_active: after Windows double-buffer it is
       often the cleared back buffer (black) while the HWND still shows UI. */
    return false;
}}

static void ui_live_open(unsigned short port) {{
    if (!port || WSAStartup(MAKEWORD(2, 2), &(WSADATA){{0}}) != 0) return;
    ui_live_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (ui_live_socket == INVALID_SOCKET) return;
    u_long nonblocking = 1;
    ioctlsocket(ui_live_socket, FIONBIO, &nonblocking);
    struct sockaddr_in address = {{0}};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(port);
    if (bind(ui_live_socket, (struct sockaddr *)&address, sizeof(address)) == SOCKET_ERROR) {{ closesocket(ui_live_socket); ui_live_socket = INVALID_SOCKET; }}
}}

static void ui_live_reply(const struct sockaddr_in *peer, int peer_size, const char *state, const char *sequence) {{
    char reply[96];
    _snprintf_s(reply, sizeof(reply), _TRUNCATE, "%s %s", state, sequence ? sequence : "0");
    sendto(ui_live_socket, reply, (int)strlen(reply), 0, (const struct sockaddr *)peer, peer_size);
}}

static bool ui_ipc_enqueue(const ui_ipc_job_t *job) {{
    if (ui_ipc_qcount >= UI_IPC_QUEUE) return false;
    ui_ipc_queue[(ui_ipc_qhead + ui_ipc_qcount) % UI_IPC_QUEUE] = *job;
    ui_ipc_qcount++;
    return true;
}}

static int ui_ipc_dequeue(ui_ipc_job_t *job) {{
    if (ui_ipc_qcount == 0) return 0;
    *job = ui_ipc_queue[ui_ipc_qhead];
    ui_ipc_qhead = (ui_ipc_qhead + 1) % UI_IPC_QUEUE;
    ui_ipc_qcount--;
    return 1;
}}

static void ui_live_recv_enqueue(void) {{
    if (ui_live_socket == INVALID_SOCKET) return;
    char buffer[1024];
    while (1) {{
        ui_ipc_job_t job = {{0}};
        job.peer_size = sizeof(job.peer);
        int length = recvfrom(ui_live_socket, buffer, sizeof(buffer) - 1, 0, (struct sockaddr *)&job.peer, &job.peer_size);
        if (length <= 0) break;
        buffer[length] = '\\0';
        char *context = NULL;
        char *sequence = strtok_s(buffer, " \\t\\r\\n", &context);
        char *fingerprint = strtok_s(NULL, " \\t\\r\\n", &context);
        char *page_gen = strtok_s(NULL, " \\t\\r\\n", &context);
        char *op = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!sequence || !fingerprint || !page_gen || !op) continue;
        strncpy(job.sequence, sequence, sizeof(job.sequence) - 1);
        strncpy(job.fingerprint, fingerprint, sizeof(job.fingerprint) - 1);
        job.page_gen = (uint32_t)strtoul(page_gen, NULL, 10);
        strncpy(job.op, op, sizeof(job.op) - 1);
        char *id = strtok_s(NULL, " \\t\\r\\n", &context);
        if (id) strncpy(job.id, id, sizeof(job.id) - 1);
        if (context) {{
            while (*context == ' ' || *context == '\\t') context++;
            strncpy(job.args, context, sizeof(job.args) - 1);
        }}
        if (!ui_ipc_enqueue(&job)) ui_live_reply(&job.peer, job.peer_size, "ERR", job.sequence);
    }}
}}

static void ui_show_simulator(lv_display_t *display) {{
#ifdef UI_PREVIEW_SDL
    SDL_Window *window = lv_sdl_window_get_window(display);
    if (!window) return;
    SDL_RestoreWindow(window);
    SDL_ShowWindow(window);
    SDL_RaiseWindow(window);
#else
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (!hwnd) return;
    ShowWindow(hwnd, SW_RESTORE);
    SetForegroundWindow(hwnd);
#endif
}}

static bool ui_live_apply_job(ui_ipc_job_t *job) {{
    char history[192];
    _snprintf_s(history, sizeof(history), _TRUNCATE, "#%s %s %s %s", job->sequence, job->op, job->id, job->args);
    ui_cmd_remember(history);
    if (strcmp(job->fingerprint, UI_DSL_FINGERPRINT) != 0 && strcmp(job->fingerprint, "*") != 0) return false;
    if (job->page_gen != 0 && job->page_gen != ui_page_generation) return false;
    if (strcmp(job->op, "FRAME") == 0) return ui_frame_publish();
    if (strcmp(job->op, "SNAPSHOT_GEOMETRY") == 0) {{
        FILE *file = fopen("geometry_snapshot.json", "w");
        if (!file) return false;
        fprintf(file, "{{\\n");
        unsigned written = 0;
        for (unsigned index = 0; index < ui_live_object_count; index++) {{
            lv_obj_t *item = ui_live_objects[index].obj;
            if (!item || !lv_obj_is_valid(item)) continue;
            if (written) fprintf(file, ",\\n");
            fprintf(file,
                "  \\"%s\\": {{\\"x\\": %d, \\"y\\": %d, \\"w\\": %d, \\"h\\": %d}}",
                ui_live_objects[index].id,
                (int)lv_obj_get_x(item), (int)lv_obj_get_y(item),
                (int)lv_obj_get_width(item), (int)lv_obj_get_height(item));
            written++;
        }}
        fprintf(file, "\\n}}\\n");
        fclose(file);
        return true;
    }}
    if (strcmp(job->op, "WINDOW") == 0) {{
        lv_display_t *display = lv_display_get_default();
        if (!display) return false;
        if (strcmp(job->id, "show") == 0) {{
            ui_show_simulator(display);
        }} else {{
#ifdef UI_PREVIEW_SDL
            SDL_HideWindow(lv_sdl_window_get_window(display));
#else
            ShowWindow(lv_windows_get_display_window_handle(display), SW_HIDE);
#endif
        }}
        return true;
    }}
    lv_obj_t *obj = job->id[0] ? ui_live_find(job->id) : NULL;
    if (!obj || !ui_live_allows(obj, job->op)) return false;
    char args[768];
    strncpy(args, job->args, sizeof(args) - 1);
    args[sizeof(args) - 1] = '\\0';
    char *context = NULL;
    if (strcmp(job->op, "TEXT") == 0) {{
        ui_live_set_text(obj, args);
    }} else if (strcmp(job->op, "GEOMETRY") == 0) {{
        char *x = strtok_s(args, " \\t\\r\\n", &context);
        char *y = strtok_s(NULL, " \\t\\r\\n", &context);
        char *w = strtok_s(NULL, " \\t\\r\\n", &context);
        char *h = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!x || !y || !w || !h) return false;
        lv_obj_set_pos(obj, atoi(x), atoi(y));
        lv_obj_set_size(obj, atoi(w), atoi(h));
    }} else if (strcmp(job->op, "STYLE") == 0) {{
        char *prop = strtok_s(args, " \\t\\r\\n", &context);
        char *value = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!prop || !value) return false;
        ui_live_set_style(obj, prop, value);
    }} else if (strcmp(job->op, "STYLE_CLEAR") == 0) {{
        char *prop = strtok_s(args, " \\t\\r\\n", &context);
        if (!prop) return false;
        ui_live_clear_style(obj, prop);
    }} else if (strcmp(job->op, "SLIDER") == 0 || strcmp(job->op, "ARC") == 0 || strcmp(job->op, "VALUE") == 0) {{
        char *first = strtok_s(args, " \\t\\r\\n", &context);
        char *second = strtok_s(NULL, " \\t\\r\\n", &context);
        char *third = strtok_s(NULL, " \\t\\r\\n", &context);
        if (!first || !second || !third) return false;
        if (lv_obj_check_type(obj, &lv_slider_class)) {{
            lv_slider_set_range(obj, atoi(first), atoi(second));
            lv_slider_set_value(obj, atoi(third), LV_ANIM_OFF);
        }} else if (lv_obj_check_type(obj, &lv_arc_class)) {{
            lv_arc_set_range(obj, atoi(first), atoi(second));
            lv_arc_set_value(obj, atoi(third));
        }} else if (lv_obj_check_type(obj, &lv_bar_class)) {{
            lv_bar_set_range(obj, atoi(first), atoi(second));
            lv_bar_set_value(obj, atoi(third), LV_ANIM_OFF);
        }} else return false;
    }} else return false;
    lv_obj_invalidate(obj);
    return true;
}}

static void ui_live_run_queue(void) {{
    ui_ipc_job_t job;
    while (ui_ipc_dequeue(&job)) {{
        bool ok = ui_live_apply_job(&job);
        ui_live_reply(&job.peer, job.peer_size, ok ? "ACK" : "ERR", job.sequence);
    }}
}}

static void ui_simulator_write_diagnostics(ui_router_t *router) {{
    FILE *file = fopen("diagnostic.log", "w");
    if (!file) return;
    lv_obj_t *page = ui_router_current_root(router);
    fprintf(file, "page=%p children=%d\\n", (void *)page, page ? (int)lv_obj_get_child_count(page) : 0);
    const lv_font_t *page_font = page ? lv_obj_get_style_text_font(page, LV_PART_MAIN) : NULL;
    lv_font_glyph_dsc_t glyph = {{0}};
    bool glyph_d = page_font && lv_font_get_glyph_dsc(page_font, &glyph, 'D', 0);
    fprintf(file, "font_project=%p font_simulator=%p page_font=%p glyph_D=%d glyph_box=%dx%d\\n",
            (void *)&ui_project_font, (void *)LV_FONT_DEFAULT, (void *)page_font, (int)glyph_d,
            glyph_d ? (int)glyph.box_w : 0, glyph_d ? (int)glyph.box_h : 0);
#if LV_USE_GIF
    if (page) {{
        uint32_t count = lv_obj_get_child_count(page);
        for (uint32_t index = 0; index < count; index++) {{
            lv_obj_t *child = lv_obj_get_child(page, (int32_t)index);
            if (lv_obj_check_type(child, &lv_gif_class)) {{
                fprintf(file, "gif[%u]: loaded=%d frames=%d frame=%d\\n", (unsigned)index,
                        (int)lv_gif_is_loaded(child), (int)lv_gif_get_frame_count(child),
                        (int)lv_gif_get_current_frame_index(child));
            }}
        }}
    }}
#endif
    fclose(file);
}}

int main(int argc, char **argv) {{
    unsigned short ipc_port = 0;
    const char *frame_map_name = NULL;
    for (int index = 1; index + 1 < argc; index++) {{
        if (strcmp(argv[index], "--ipc-port") == 0) ipc_port = (unsigned short)atoi(argv[++index]);
        else if (strcmp(argv[index], "--frame-map") == 0) frame_map_name = argv[++index];
    }}
    SetUnhandledExceptionFilter(ui_crash_filter);
    const bool background = ipc_port != 0 || frame_map_name != NULL;
    lv_init();
#ifdef UI_PREVIEW_SDL
    lv_display_t *display = lv_sdl_window_create({width}, {height});
    if (!display) return 2;
    lv_sdl_window_set_title(display, "UI Productivity LVGL Simulator ({width}x{height})");
    lv_sdl_window_set_resizeable(display, false);
    if (background) SDL_HideWindow(lv_sdl_window_get_window(display));
    lv_lock();
    lv_display_set_default(display);
    lv_indev_t *pointer = lv_sdl_mouse_create();
    lv_indev_t *keypad = lv_sdl_keyboard_create();
    lv_indev_t *encoder = lv_sdl_mousewheel_create();
#else
    lv_display_t *display = lv_windows_create_display(L"UI Productivity LVGL Simulator ({width}x{height})", {width}, {height}, 100, false, false);
    if (!display) return 2;
    HWND hwnd = lv_windows_get_display_window_handle(display);
    if (hwnd) {{
        LONG_PTR style = GetWindowLongPtr(hwnd, GWL_STYLE);
        SetWindowLongPtr(hwnd, GWL_STYLE, style & ~(WS_THICKFRAME | WS_MAXIMIZEBOX));
        SetWindowPos(hwnd, NULL, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
        if (background) ShowWindow(hwnd, SW_HIDE);
    }}
    lv_lock();
    lv_display_set_default(display);
    lv_indev_t *pointer = lv_windows_acquire_pointer_indev(display);
    lv_indev_t *keypad = lv_windows_acquire_keypad_indev(display);
    lv_indev_t *encoder = lv_windows_acquire_encoder_indev(display);
#endif
    if (!pointer || !keypad || !encoder) {{
        lv_unlock();
        return 3;
    }}
{router_startup}
    ui_page_generation = 1;
    if (router) {{
        ui_live_ensure_font_tree(lv_display_get_screen_active(display));
        ui_live_fix_overlay_fonts();
        lv_obj_invalidate(ui_router_current_root(router));
        lv_refr_now(display);
        ui_simulator_write_diagnostics(router);
    }}
    lv_unlock();
    if (!router) return 4;
    if (!background) ui_show_simulator(display);
    ui_frame_open(frame_map_name);
    ui_live_open(ipc_port);
    uint32_t frame_tick = lv_tick_get();
    while (1) {{
        ui_live_recv_enqueue();
        lv_lock();
        ui_live_run_queue();
        lv_unlock();
        uint32_t delay = lv_timer_handler();
#ifdef UI_PREVIEW_MP4
        lv_lock();
        if (!lv_display_get_default()) {{
            lv_unlock();
            break;
        }}
        const char *file = NULL;
        lv_obj_t *box = video_target(router, &file);
        if (ui_video_tick(box, file, &delay)) ui_router_back(router);
        lv_unlock();
#endif
        if (lv_tick_elaps(frame_tick) >= 80) {{
            lv_lock();
            ui_live_fix_dropdown_fonts(lv_screen_active());
            ui_frame_publish();
            if (ui_frame_mapping) ui_crash_frame = ui_frame_mapping->sequence;
            lv_unlock();
            frame_tick = lv_tick_get();
        }}
        if (delay == LV_NO_TIMER_READY) delay = LV_DEF_REFR_PERIOD;
#ifdef UI_PREVIEW_SDL
        SDL_Delay(delay);
#else
        Sleep(delay);
#endif
    }}
    return 0;
}}
'''
