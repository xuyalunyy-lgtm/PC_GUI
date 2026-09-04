cmake_minimum_required(VERSION 3.20)
project(lvgl_preview_native_capture C)

if(NOT DEFINED LVGL_DIR)
  message(FATAL_ERROR "LVGL_DIR is required")
endif()
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LV_BUILD_CONF_PATH "${CMAKE_CURRENT_LIST_DIR}/../lv_conf.h" CACHE STRING "" FORCE)
add_subdirectory("${LVGL_DIR}" "${CMAKE_BINARY_DIR}/lvgl")

add_executable(preview_native_capture native_capture.c ../kernel/preview_host.c)
target_link_libraries(preview_native_capture PRIVATE lvgl)
target_include_directories(preview_native_capture PRIVATE ../kernel "${LVGL_DIR}" "${LVGL_DIR}/src")
