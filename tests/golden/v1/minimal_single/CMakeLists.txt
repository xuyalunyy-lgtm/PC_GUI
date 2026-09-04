cmake_minimum_required(VERSION 3.20)
project(minimal C)

# This package deliberately has no display, input or board dependency.
add_library(ui_generated STATIC
    pages/page_main.c
    router/ui_router.c
    
)
target_include_directories(ui_generated PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/pages
    ${CMAKE_CURRENT_SOURCE_DIR}/components
    ${CMAKE_CURRENT_SOURCE_DIR}/router
)
target_link_libraries(ui_generated PUBLIC lvgl::lvgl)
