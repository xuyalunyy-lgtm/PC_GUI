cmake_minimum_required(VERSION 3.20)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(StudioExport LANGUAGES CXX)
    include(CTest)
    find_package(Qt6 REQUIRED COMPONENTS Core Gui)
endif()

add_library(studio_export STATIC exporter.cpp publish.cpp font_export.cpp ../src/scene.cpp templates.qrc)
set_target_properties(studio_export PROPERTIES AUTORCC ON)
target_compile_features(studio_export PUBLIC cxx_std_17)
target_include_directories(studio_export PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}")
target_link_libraries(studio_export PUBLIC Qt6::Core PRIVATE Qt6::Gui)

if(BUILD_TESTING)
    add_executable(studio_publish_test tests/publish_test.cpp)
    target_link_libraries(studio_publish_test PRIVATE studio_export)
    add_test(NAME studio_publish COMMAND studio_publish_test)

    add_executable(studio_export_test tests/exporter_test.cpp)
    target_link_libraries(studio_export_test PRIVATE studio_export Qt6::Gui)
    target_compile_definitions(studio_export_test PRIVATE
        STUDIO_TEST_FONT="${CMAKE_CURRENT_SOURCE_DIR}/../../fonts/SourceHanSansSC-Regular.otf")
    set(fixtures "${CMAKE_CURRENT_BINARY_DIR}/generated-fixtures")
    add_test(NAME studio_export COMMAND studio_export_test "${fixtures}")
    set_tests_properties(studio_export PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

    # Compile the generated sources only during CTest, using the same headers,
    # ABI flags and static libraries as the corresponding preview process.
    option(STUDIO_TEST_FIRMWARE "Run firmware checks against both preview SDKs" ${MINGW})
    if(STUDIO_TEST_FIRMWARE)
        get_filename_component(repo "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
        get_filename_component(toolchain "${CMAKE_CXX_COMPILER}" DIRECTORY)
        set(STUDIO_PREVIEW_BUILD_ROOT "${repo}/build" CACHE PATH "Parent of native-preview-qt84 and native-preview-qt95")
        set(STUDIO_LVGL_ROOT "${repo}/runtime" CACHE PATH "Parent of the two LVGL source trees")
        find_program(STUDIO_TEST_CC NAMES gcc clang HINTS "${toolchain}" REQUIRED)
        set_tests_properties(studio_export PROPERTIES FIXTURES_SETUP exported_sources)
        set(sequences "${CMAKE_CURRENT_BINARY_DIR}/sequence-fixtures")
        add_executable(studio_sequence_test tests/sequence_test.cpp)
        target_link_libraries(studio_sequence_test PRIVATE studio_export Qt6::Gui)
        add_test(NAME studio_sequence_export COMMAND studio_sequence_test "${sequences}")
        set_tests_properties(studio_sequence_export PROPERTIES FIXTURES_SETUP sequence_sources)
        set(videos "${CMAKE_CURRENT_BINARY_DIR}/video-fixtures")
        add_executable(studio_video_test tests/video_test.cpp)
        target_link_libraries(studio_video_test PRIVATE studio_export)
        add_test(NAME studio_video_export COMMAND studio_video_test "${videos}")
        set_tests_properties(studio_video_export PROPERTIES FIXTURES_SETUP video_sources)

        function(add_firmware_check name directory fixture check)
            set(layout "${directory}/${version}/firmware")
            set(runner "${CMAKE_CURRENT_BINARY_DIR}/${name}${CMAKE_EXECUTABLE_SUFFIX}")
            # The fixture writes ui_sources.txt during CTest, after configure.
            add_test(NAME ${name}_compile COMMAND "${CMAKE_COMMAND}"
                "-DCC=${STUDIO_TEST_CC}" "-DOPTIONS=${defines};${ARGN}"
                "-DCONFIG=${repo}/native/preview" "-DLVGL_DIR=${STUDIO_LVGL_ROOT}/lvgl-${version}"
                "-DLAYOUT=${layout}" "-DCHECK=${CMAKE_CURRENT_SOURCE_DIR}/tests/${check}"
                "-DARCHIVE=${archive}" "-DRUNNER=${runner}"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/tests/compile.cmake")
            set_tests_properties(${name}_compile PROPERTIES
                FIXTURES_REQUIRED ${fixture} FIXTURES_SETUP ${name}_binary TIMEOUT 120)
            add_test(NAME ${name} COMMAND "${runner}")
            set_tests_properties(${name} PROPERTIES FIXTURES_REQUIRED ${name}_binary TIMEOUT 15)
        endfunction()
        foreach(version IN ITEMS 8.4.0 9.5.0)
            set(defines -DLV_CONF_INCLUDE_SIMPLE -DLV_LVGL_H_INCLUDE_SIMPLE -DLV_KCONFIG_IGNORE)
            if(version STREQUAL "8.4.0")
                set(tag 84)
                set(archive "${STUDIO_PREVIEW_BUILD_ROOT}/native-preview-qt84/lib/liblvgl.a")
                list(APPEND defines -DPREVIEW_LVGL8=1)
            else()
                set(tag 95)
                set(archive "${STUDIO_PREVIEW_BUILD_ROOT}/native-preview-qt95/lvgl/lib/liblvgl.a")
            endif()
            add_firmware_check(studio_runtime${tag} "${fixtures}" exported_sources firmware_check.c)
            add_firmware_check(studio_sequence${tag} "${sequences}" sequence_sources sequence_check.c
                               -Woverlength-strings)
            add_firmware_check(studio_video${tag} "${videos}" video_sources video_check.c)
            add_firmware_check(studio_video_native${tag} "${videos}-native" video_sources video_check.c
                               -DTEST_STUDIO_NATIVE=1)
        endforeach()
    endif()
endif()
