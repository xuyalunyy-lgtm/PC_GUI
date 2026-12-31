cmake_minimum_required(VERSION 3.21)
project(LVGLStudio VERSION 0.1.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_AUTOMOC ON)
include(CTest)
include(cmake/Studio.cmake)
find_package(Qt6 6.5 REQUIRED COMPONENTS Core Gui Widgets)
add_subdirectory(model)
add_subdirectory(export)

function(studio_module target directory)
  add_library(${target} STATIC ${ARGN})
  target_include_directories(${target} PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/${directory}")
  target_compile_definitions(${target} PRIVATE QT_NO_CAST_TO_ASCII)
  studio_warnings(${target})
endfunction()

studio_module(studio_logging app app/logging.cpp)
target_link_libraries(studio_logging PUBLIC Qt6::Core)
studio_module(studio_resources resources
  resources/resource_monitor.cpp resources/resource_ram.cpp resources/resource_flash.cpp)
target_link_libraries(studio_resources PUBLIC studio_model PRIVATE studio_export)

if(WIN32)
  set(video_backend media/video_reader.cpp)
else()
  set(video_backend media/video_reader_stub.cpp)
endif()
studio_module(studio_media media media/media.cpp media/video_playback.cpp ${video_backend})
target_link_libraries(studio_media PUBLIC studio_model)
if(WIN32)
  target_link_libraries(studio_media PRIVATE mfplat mfreadwrite mfuuid ole32 shlwapi)
endif()

studio_module(studio_toolchain toolchain
  toolchain/preview.cpp toolchain/firmware_build.cpp toolchain/verifier.cpp)
target_link_libraries(studio_toolchain PUBLIC studio_media studio_export)
option(STUDIO_PORTABLE "Use only the offline SDK next to LVGLStudio.exe" OFF)
if(NOT STUDIO_PORTABLE)
  studio_find_c_compiler()
  target_compile_definitions(studio_toolchain PRIVATE
    STUDIO_DEV_CONFIG="${STUDIO_FIRMWARE_DIR}" STUDIO_DEV_CC="${STUDIO_TEST_CC}"
    STUDIO_DEV_LVGL="${STUDIO_LVGL_ROOT}" STUDIO_DEV_84="${STUDIO_LVGL84_ARCHIVE}"
    STUDIO_DEV_95="${STUDIO_LVGL95_ARCHIVE}")
endif()

# The independent simulator has a QWidget front end. Keep it out of the
# verification/compiler library so logic tests never pull in Qt Widgets.
studio_module(studio_ui ui
  ui/appearance.cpp ui/resource_panel.cpp ui/canvas.cpp toolchain/simulator.cpp
  ui/window/window.cpp ui/window/window_components.cpp ui/window/window_edit.cpp
  ui/window/window_files.cpp ui/window/widget_inspector.cpp ui/window/window_navigation.cpp
  ui/window/window_toolbar.cpp ui/window/window_data.cpp
  ui/window/data_table.cpp ui/window/target_table.cpp ui/window/control_dialogs.cpp
  ui/window/widget_library.cpp ui/window/control_list.cpp ui/window/page_inspector.cpp
  ui/window/binding_inspector.cpp ui/window/live_panel.cpp ui/window/delivery.cpp)
target_include_directories(studio_ui PUBLIC ui/window)
target_link_libraries(studio_ui PUBLIC Qt6::Widgets studio_toolchain studio_resources studio_logging)
qt_add_resources(studio_ui "studio_icons" PREFIX "/" BASE "ui" FILES ui/check.xpm ui/up.xpm ui/down.xpm)

add_executable(LVGLStudio WIN32 app/main.cpp)
target_link_libraries(LVGLStudio PRIVATE studio_ui)
studio_warnings(LVGLStudio)
if(WIN32)
  # Explorer and the task bar read the icon from the executable. A separate
  # target keeps the C++ warning flags away from the resource compiler.
  enable_language(RC)
  add_library(studio_icon OBJECT app/studio.rc)
  set_target_properties(studio_icon PROPERTIES AUTOMOC OFF)
  set_source_files_properties(app/studio.rc PROPERTIES
    OBJECT_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/app/studio.ico")
  target_sources(LVGLStudio PRIVATE $<TARGET_OBJECTS:studio_icon>)
endif()

# The command line modes are one library, so the editor and studio-cli give
# the same answers. studio-cli is a console program and never opens a window.
studio_module(studio_commands app app/commands.cpp)
target_link_libraries(studio_commands PUBLIC studio_toolchain studio_resources)
target_link_libraries(LVGLStudio PRIVATE studio_commands)
add_executable(studio-cli app/cli_main.cpp)
set_target_properties(studio-cli PROPERTIES WIN32_EXECUTABLE FALSE)
target_compile_definitions(studio-cli PRIVATE STUDIO_VERSION="${PROJECT_VERSION}")
target_link_libraries(studio-cli PRIVATE studio_commands)
studio_warnings(studio-cli)

if(BUILD_TESTING)
  find_package(Qt6 REQUIRED COMPONENTS Test)
  add_subdirectory(tests/unit)
  add_executable(studio_bench bench/smoke.cpp)
  target_link_libraries(studio_bench PRIVATE studio_ui Qt6::Test)
  studio_warnings(studio_bench)
endif()
