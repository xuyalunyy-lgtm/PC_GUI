#ifndef LV_CONF_H
#define LV_CONF_H
#define LV_USE_SDL 1
#define LV_SDL_INCLUDE_PATH <SDL2/SDL.h>
#define LV_SDL_RENDER_MODE LV_DISPLAY_RENDER_MODE_DIRECT
#define LV_SDL_BUF_COUNT 1
#define LV_SDL_ACCELERATED 1
#define LV_SDL_FULLSCREEN 0
#define LV_SDL_DIRECTEXIT 0
#define LV_USE_WINDOWS 0
#define LV_USE_OS LV_OS_NONE
/* Generated from the configured 480 x 320 screen.
 * The heap covers display buffers, snapshot/GIF frames, and UI headroom. */
#define UI_SIMULATOR_FRAME_BYTES (614400U)
#define UI_SIMULATOR_DOUBLE_BUFFER_BYTES (1228800U)
#define LV_USE_STDLIB_MALLOC LV_STDLIB_BUILTIN
#define LV_MEM_SIZE (8388608U)
#define LV_USE_GIF 1
#define LV_USE_SNAPSHOT 1
/* Match the desktop preview's bundled Source Han Sans family.  LVGL ships
 * this compact CJK subset, so no filesystem font loading is needed at run time. */
#define LV_FONT_SOURCE_HAN_SANS_SC_14_CJK 1
#define LV_FONT_DEFAULT &lv_font_source_han_sans_sc_14_cjk
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#endif
