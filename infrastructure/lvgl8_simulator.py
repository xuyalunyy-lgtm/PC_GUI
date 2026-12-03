"""SDL display and pointer driver for the LVGL 8 native preview."""
from pathlib import Path

from codegen.c_support import c_utf8_string
from codegen.names import CNameRegistry
from domain.lvgl_targets import project_target
from infrastructure.project_assets import project_mp4_path


def interlude_dispatch(project: dict, directory: Path | None) -> str:
    """Bind video to generated page objects, without running code from the project."""
    bindings = []
    for component in project.get("components", ()):
        if any("native_mp4" in w for w in component.get("widgets", ())):
            raise ValueError("请在播放页的 container 上指定 native_mp4")
    for page in project["pages"]:
        widgets = [w for w in page.get("widgets", ()) if "native_mp4" in w]
        if not widgets:
            continue
        if project_target(project).major != "8":
            raise ValueError("MP4 插播需要 LVGL 8.4.0 原生验证")
        if len(widgets) != 1 or widgets[0]["type"] != "container":
            raise ValueError(f"{page['name']}: 每个播放页只能在一个 container 上指定 native_mp4")
        widget = widgets[0]
        path = project_mp4_path(directory, widget["native_mp4"])
        name = page["name"]
        member = CNameRegistry().sanitize(widget["id"])
        bindings.append(f"""    if (ui_router_current_page(router) == UI_PAGE_ID_{name.upper()}) {{
        *file = {c_utf8_string(path.as_posix())};
        return ui_router_page_{name}(router)->{member};
    }}""")
    if not bindings:
        return ""
    return ("static lv_obj_t *video_target(ui_router_t *router, const char **file) {\n"
            + "\n".join(bindings) + "\n    return NULL;\n}\n")


def config(width: int, height: int, memory_bytes: int) -> str:
    return f"""#ifndef LV_CONF_H
#define LV_CONF_H
#define LV_COLOR_DEPTH 32
#define LV_USE_GIF 1
#define LV_MEM_SIZE ({memory_bytes}U)
#define UI_WIDTH {width}
#define UI_HEIGHT {height}
#define LV_FONT_MONTSERRAT_14 1
#endif
"""


MAIN = '''#include <SDL2/SDL.h>
#include "ui_generated.h"
#include "ui_user_hooks.h"
#ifdef UI_PREVIEW_MP4
#include "video_target.h"
bool ui_video_tick(lv_obj_t *box, const char *file);
#endif

static SDL_Texture *texture;
static SDL_Renderer *renderer;
static lv_color_t pixels[UI_WIDTH * 16];
static lv_disp_draw_buf_t buffer;
static lv_disp_drv_t display;
static lv_indev_drv_t pointer;

static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *colors) {
    SDL_Rect rect = {area->x1, area->y1, lv_area_get_width(area), lv_area_get_height(area)};
    SDL_UpdateTexture(texture, &rect, colors, rect.w * sizeof(*colors));
    if (lv_disp_flush_is_last(drv)) {
        SDL_RenderCopy(renderer, texture, NULL, NULL);
        SDL_RenderPresent(renderer);
    }
    lv_disp_flush_ready(drv);
}

static void read_pointer(lv_indev_drv_t *drv, lv_indev_data_t *data) {
    (void)drv;
    int x, y;
    uint32_t buttons = SDL_GetMouseState(&x, &y);
    data->point.x = x;
    data->point.y = y;
    data->state = buttons & SDL_BUTTON_LMASK ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
}

int main(void) {
    SDL_SetMainReady();
    if (SDL_Init(SDL_INIT_VIDEO) != 0) return 1;
    SDL_Window *window = SDL_CreateWindow("LVGL 8 native preview", SDL_WINDOWPOS_CENTERED,
        SDL_WINDOWPOS_CENTERED, UI_WIDTH, UI_HEIGHT, 0);
    if (!window) return 1;
    renderer = SDL_CreateRenderer(window, -1, 0);
    if (!renderer) return 1;
    texture = SDL_CreateTexture(renderer, SDL_PIXELFORMAT_ARGB8888, SDL_TEXTUREACCESS_STREAMING,
                                UI_WIDTH, UI_HEIGHT);
    if (!texture) return 1;
    lv_init();
    lv_disp_draw_buf_init(&buffer, pixels, NULL, UI_WIDTH * 16);
    lv_disp_drv_init(&display);
    display.hor_res = UI_WIDTH;
    display.ver_res = UI_HEIGHT;
    display.draw_buf = &buffer;
    display.flush_cb = flush;
    if (!lv_disp_drv_register(&display)) return 1;
    lv_indev_drv_init(&pointer);
    pointer.type = LV_INDEV_TYPE_POINTER;
    pointer.read_cb = read_pointer;
    if (!lv_indev_drv_register(&pointer)) return 1;
    ui_project_hooks_t hooks = {0};
    ui_user_hooks_configure(&hooks);
    ui_router_t *router = ui_router_create(lv_scr_act(), &hooks, NULL);
    if (!router) return 1;
    uint32_t last = SDL_GetTicks();
    bool running = true;
    while (running) {
        SDL_Event event;
        while (SDL_PollEvent(&event)) if (event.type == SDL_QUIT) running = false;
        uint32_t now = SDL_GetTicks();
        lv_tick_inc(now - last);
        last = now;
        lv_timer_handler();
#ifdef UI_PREVIEW_MP4
        const char *file = NULL;
        lv_obj_t *box = video_target(router, &file);
        if (ui_video_tick(box, file)) ui_router_back(router);
        SDL_Delay(box ? 1 : 5);
#else
        SDL_Delay(5);
#endif
    }
#ifdef UI_PREVIEW_MP4
    ui_video_tick(NULL, NULL);
#endif
    ui_router_destroy(router);
    SDL_DestroyTexture(texture);
    SDL_DestroyRenderer(renderer);
    SDL_DestroyWindow(window);
    SDL_Quit();
    return 0;
}
'''
