cmake_minimum_required(VERSION 3.21)
project(LVGLStudio VERSION 0.1.0 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
if(MSVC)
  add_compile_options(/utf-8)
endif()
find_package(Qt6 6.5 REQUIRED COMPONENTS Core Widgets)
include(CTest)
add_subdirectory(export)
add_library(studio_core STATIC
  src/appearance.cpp
  src/resource_monitor.cpp
  src/resource_panel.cpp
  src/resource_flash.cpp
  src/resource_ram.cpp
  src/project_store.cpp
  src/document.cpp
  src/catalog.cpp
  src/media.cpp
  src/video_reader.cpp
  src/video_playback.cpp
  src/structure.cpp
  src/library.cpp
  src/preview.cpp
  src/firmware_build.cpp
  src/simulator.cpp
  src/verifier.cpp
  src/canvas.cpp
  src/window.cpp
)
target_include_directories(studio_core PUBLIC src)
target_link_libraries(studio_core PUBLIC Qt6::Widgets studio_export)
if(MINGW)
  target_link_libraries(studio_core PRIVATE z)
else()
  find_package(ZLIB REQUIRED)
  target_link_libraries(studio_core PRIVATE ZLIB::ZLIB)
endif()
if(WIN32)
  target_link_libraries(studio_core PRIVATE mfplat mfreadwrite mfuuid ole32 shlwapi)
endif()
target_compile_definitions(studio_core PRIVATE QT_NO_CAST_TO_ASCII)
option(STUDIO_PORTABLE "Use only the offline SDK next to LVGLStudio.exe" OFF)
if(NOT STUDIO_PORTABLE)
  get_filename_component(STUDIO_DEV_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/.." ABSOLUTE)
  set_source_files_properties(src/firmware_build.cpp PROPERTIES COMPILE_DEFINITIONS "STUDIO_DEV_ROOT=\"${STUDIO_DEV_ROOT}\"")
endif()
add_executable(LVGLStudio WIN32 src/main.cpp)
target_link_libraries(LVGLStudio PRIVATE studio_core)
if(BUILD_TESTING)
  find_package(Qt6 REQUIRED COMPONENTS Test)
  foreach(suite IN ITEMS resource_flash resource_ram compiled_size resource_panel)
    add_executable(studio_${suite}_tests tests/${suite}_tests.cpp)
    target_link_libraries(studio_${suite}_tests PRIVATE studio_core Qt6::Test)
    add_test(NAME studio_${suite}_tests COMMAND studio_${suite}_tests)
    set_tests_properties(studio_${suite}_tests PROPERTIES
      ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_FONTDIR=${CMAKE_BINARY_DIR}/fonts" TIMEOUT 120)
  endforeach()
  # The optional HD album test builds and verifies the generated module for both LVGL releases.
  set_tests_properties(studio_resource_panel_tests PROPERTIES TIMEOUT 1080)
  add_executable(studio_bench validation/smoke.cpp)
  target_link_libraries(studio_bench PRIVATE studio_core Qt6::Test)
  add_executable(studio_tests tests/studio_tests.cpp)
  add_executable(studio_album_tests tests/album_tests.cpp)
  add_executable(studio_simulator_tests tests/simulator_tests.cpp)
  target_link_libraries(studio_simulator_tests PRIVATE studio_core Qt6::Test)
  add_test(NAME studio_simulator_tests COMMAND studio_simulator_tests)
  set_tests_properties(studio_simulator_tests PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_FONTDIR=${CMAKE_BINARY_DIR}/fonts" TIMEOUT 300)
  target_link_libraries(studio_album_tests PRIVATE studio_core Qt6::Test)
  add_test(NAME studio_album_tests COMMAND studio_album_tests)
  set_tests_properties(studio_album_tests PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_FONTDIR=${CMAKE_BINARY_DIR}/fonts" TIMEOUT 180)
  add_executable(studio_structure_tests tests/structure_tests.cpp)
  target_link_libraries(studio_structure_tests PRIVATE studio_core Qt6::Test)
  add_test(NAME studio_structure_tests COMMAND studio_structure_tests)
  set_tests_properties(studio_structure_tests PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_FONTDIR=${CMAKE_BINARY_DIR}/fonts" TIMEOUT 90)
  target_link_libraries(studio_tests PRIVATE studio_core Qt6::Test)
  add_test(NAME studio_tests COMMAND studio_tests)
  set_tests_properties(studio_tests PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen;QT_QPA_FONTDIR=${CMAKE_BINARY_DIR}/fonts" TIMEOUT 180)
endif()
