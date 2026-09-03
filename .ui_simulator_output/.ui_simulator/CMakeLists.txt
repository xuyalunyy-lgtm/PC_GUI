cmake_minimum_required(VERSION 3.20)
set(CMAKE_C_COMPILER "C:/Users/Administrator/Desktop/Agent_GUI/runtime/toolchain/llvm-mingw-20260616-ucrt-x86_64/bin/clang.exe")
project(ui_lvgl_simulator C)
set(LV_BUILD_CONF_PATH "${CMAKE_CURRENT_SOURCE_DIR}/lv_conf.h")
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "Simulator does not build LVGL demos" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "Simulator does not build LVGL examples" FORCE)
add_subdirectory("C:/Users/Administrator/Desktop/Agent_GUI/runtime/lvgl-9.5.0" lvgl_build)
target_include_directories(lvgl PUBLIC "C:/Users/Administrator/Desktop/Agent_GUI/.ui_dependencies/sdl2/SDL2-2.32.10/x86_64-w64-mingw32/include")
set(UI_GENERATED_SOURCES
    "generated/pages/page_basic.c"
    "generated/pages/page_dashboard.c"
    "generated/pages/page_data.c"
    "generated/pages/page_input.c"
    "generated/pages/page_main.c"
    "generated/components/comp_meter.c"
    "generated/router/ui_router.c"
    "generated/dependencies/fonts/ui_project_font_14.c"
)
set(UI_ASSET_SOURCES
    "C:/Users/Administrator/Desktop/Agent_GUI/.ui_simulator_output/.ui_simulator/generated/dependencies/lvgl_assets/ui_img_gif.c"
)
add_executable(ui_lvgl_simulator simulator_main.c ${UI_GENERATED_SOURCES} ${UI_ASSET_SOURCES})
target_include_directories(ui_lvgl_simulator PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/generated/pages"
    "${CMAKE_CURRENT_SOURCE_DIR}/generated/components"
    "${CMAKE_CURRENT_SOURCE_DIR}/generated/router"
    "${CMAKE_CURRENT_SOURCE_DIR}/generated/dependencies/fonts"
    "C:/Users/Administrator/Desktop/Agent_GUI/.ui_simulator_output/.ui_simulator/generated/dependencies/lvgl_assets"
    "C:/Users/Administrator/Desktop/Agent_GUI/.ui_dependencies/sdl2/SDL2-2.32.10/x86_64-w64-mingw32/include")
target_compile_definitions(ui_lvgl_simulator PRIVATE UI_LIVE_PREVIEW=1 SDL_MAIN_HANDLED=1 UI_PREVIEW_SDL=1)
target_link_libraries(ui_lvgl_simulator PRIVATE lvgl "C:/Users/Administrator/Desktop/Agent_GUI/.ui_dependencies/sdl2/SDL2-2.32.10/x86_64-w64-mingw32/lib/libSDL2.dll.a" ws2_32 user32)

add_custom_command(TARGET ui_lvgl_simulator POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy_if_different "C:/Users/Administrator/Desktop/Agent_GUI/.ui_dependencies/sdl2/SDL2-2.32.10/x86_64-w64-mingw32/bin/SDL2.dll" "$<TARGET_FILE_DIR:ui_lvgl_simulator>")
