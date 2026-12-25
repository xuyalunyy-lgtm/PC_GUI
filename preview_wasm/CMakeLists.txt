cmake_minimum_required(VERSION 3.20)
project(lvgl_preview_wasm C)

if(NOT DEFINED LVGL_DIR)
  message(FATAL_ERROR "LVGL_DIR is required")
endif()

if(NOT DEFINED PREVIEW_WASM_OUT_DIR)
  set(PREVIEW_WASM_OUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/dist")
endif()
file(MAKE_DIRECTORY "${PREVIEW_WASM_OUT_DIR}")

set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LV_CONF_BUILD_DISABLE_EXAMPLES ON CACHE BOOL "" FORCE)
set(LV_CONF_BUILD_DISABLE_DEMOS ON CACHE BOOL "" FORCE)
set(LV_BUILD_CONF_PATH "${CMAKE_CURRENT_SOURCE_DIR}/lv_conf.h" CACHE STRING "" FORCE)

if(PREVIEW_RELEASE STREQUAL "8.4.0")
  set(LV_CONF_PATH "${CMAKE_CURRENT_SOURCE_DIR}/lv_conf.h" CACHE FILEPATH "" FORCE)
  set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
  add_compile_definitions(PREVIEW_LVGL8=1)
endif()
add_subdirectory("${LVGL_DIR}" "${CMAKE_BINARY_DIR}/lvgl" EXCLUDE_FROM_ALL)

add_executable(lvgl_preview kernel/preview_host.c)
target_link_libraries(lvgl_preview PRIVATE lvgl)
target_include_directories(lvgl_preview PRIVATE
  "${CMAKE_CURRENT_SOURCE_DIR}/kernel"
  "${LVGL_DIR}"
  "${LVGL_DIR}/src"
)

set_target_properties(lvgl_preview PROPERTIES
  OUTPUT_NAME "lvgl_preview"
  SUFFIX ".js"
  RUNTIME_OUTPUT_DIRECTORY "${PREVIEW_WASM_OUT_DIR}"
)

target_link_options(lvgl_preview PRIVATE
  -O3
  "SHELL:-s MODULARIZE=1"
  "SHELL:-s EXPORT_NAME=${PREVIEW_FACTORY}"
  "SHELL:-s ENVIRONMENT=web,node"
  "SHELL:-s ALLOW_MEMORY_GROWTH=1"
  "SHELL:-s FILESYSTEM=0"
  "SHELL:-s ASSERTIONS=0"
  "SHELL:-s EXPORTED_FUNCTIONS=['_malloc','_free','_js_preview_host_create','_js_preview_host_destroy','_js_preview_host_reset','_js_preview_host_adopt_generation','_js_preview_host_create_object','_js_preview_host_attach','_js_preview_host_set_geometry','_js_preview_host_set_text','_js_preview_host_set_value','_js_preview_host_set_options','_js_preview_host_set_placeholder','_js_preview_host_set_keyboard_target','_js_preview_host_set_scrollable','_js_preview_host_set_image_rgba','_js_preview_host_set_image_gif','_js_preview_host_set_image_png','_js_preview_host_load_font','_js_preview_host_set_checked','_js_preview_host_set_style','_js_preview_host_configure_flex','_js_preview_host_configure_grid','_js_preview_host_set_grid_cell','_js_preview_host_set_visible','_js_preview_host_delete_object','_js_preview_host_commit','_js_preview_host_tick','_js_preview_host_take_dirty','_js_preview_host_dirty_x','_js_preview_host_dirty_y','_js_preview_host_dirty_width','_js_preview_host_dirty_height','_js_preview_host_rgba','_js_preview_host_stride','_js_preview_host_width','_js_preview_host_height','_js_preview_host_get_coords','_js_preview_host_set_pointer','_js_preview_host_set_key','_js_preview_host_add_wheel','_js_preview_host_poll_event','_js_preview_host_get_value','_js_preview_host_get_text','_js_preview_host_begin_transient_edit','_js_preview_host_set_transient_geometry','_js_preview_host_set_transient_property','_js_preview_host_set_transient_visible','_js_preview_host_set_transient_checked','_js_preview_host_commit_transient_edit','_js_preview_host_rollback_transient_edit','_js_preview_host_object_count','_js_preview_host_buffer_bytes']"
  "SHELL:-s EXPORTED_RUNTIME_METHODS=['UTF8ToString','HEAPU8','HEAP32']"
)
