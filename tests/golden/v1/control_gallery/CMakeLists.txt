cmake_minimum_required(VERSION 3.20)
project(lvgl_control_gallery C)

# This package deliberately has no display, input or board dependency.
add_library(ui_generated STATIC
    pages/page_basic.c
    pages/page_input.c
    pages/page_data.c
    pages/page_extra.c
    router/ui_router.c
    components/comp_status_card.c
    dependencies/lvgl_assets/ui_img_demo.c
    dependencies/lvgl_assets/ui_img_placeholder.c
)
target_include_directories(ui_generated PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/pages
    ${CMAKE_CURRENT_SOURCE_DIR}/components
    ${CMAKE_CURRENT_SOURCE_DIR}/router
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
