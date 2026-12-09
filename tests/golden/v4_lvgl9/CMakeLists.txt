cmake_minimum_required(VERSION 3.20)
project("industrial_panel" LANGUAGES C)

# Portable LVGL UI package; no display, input or board dependency.
add_library(ui_generated STATIC
    "pages/ui_page_main.c"
    "pages/ui_page_detail.c"
    "components/ui_component_metric_badge.c"
    "router/ui_router.c"
    "user/ui_user_hooks.c"
    "ui_styles.c"
    "data/ui_data_bindings.c"
    "user/ui_device_data_port.c"
    "user/ui_data_port_v2_compat.c"
    "dependencies/fonts/ui_project_font_14.c"
)
target_include_directories(ui_generated PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${CMAKE_CURRENT_SOURCE_DIR}/pages"
    "${CMAKE_CURRENT_SOURCE_DIR}/components"
    "${CMAKE_CURRENT_SOURCE_DIR}/router"
    "${CMAKE_CURRENT_SOURCE_DIR}/user"
    "${CMAKE_CURRENT_SOURCE_DIR}/data"
    "${CMAKE_CURRENT_SOURCE_DIR}/dependencies/fonts"
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
