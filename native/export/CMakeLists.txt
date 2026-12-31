cmake_minimum_required(VERSION 3.20)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(StudioExport LANGUAGES C CXX)
    include(CTest)
    include(../cmake/Studio.cmake)
    set(STUDIO_EXPORT_ONLY ON)
    find_package(Qt6 REQUIRED COMPONENTS Core Gui)
    add_subdirectory(../model model)
endif()

configure_file("${STUDIO_FIRMWARE_DIR}/templates.qrc" "${CMAKE_CURRENT_BINARY_DIR}/templates.qrc" @ONLY)
add_library(studio_export STATIC exporter.cpp publish.cpp font_export.cpp integration.cpp lvgl_config.cpp
            "${CMAKE_CURRENT_BINARY_DIR}/templates.qrc")
add_library(studio_lz4 STATIC ../third_party/lz4/lz4.c ../third_party/lz4/lz4hc.c)
set_target_properties(studio_lz4 PROPERTIES AUTOMOC OFF)
target_link_libraries(studio_export PRIVATE studio_lz4)
target_sources(studio_export PRIVATE
    analysis.cpp pages.cpp firmware_assets.cpp image_export.cpp image_storage.cpp
    runtime.cpp templates.cpp dictionary.cpp source_list.cpp notes.cpp integration_notes.cpp)
studio_warnings(studio_export)
set_target_properties(studio_export PROPERTIES AUTORCC ON)
target_compile_features(studio_export PUBLIC cxx_std_17)
target_include_directories(studio_export PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}")
target_link_libraries(studio_export PUBLIC Qt6::Core PRIVATE studio_scene Qt6::Gui)

if(BUILD_TESTING)
    add_executable(studio_template_test "../tests/export/template_tests.cpp")
    studio_warnings(studio_template_test)
    target_link_libraries(studio_template_test PRIVATE studio_export)
    add_test(NAME studio_templates COMMAND studio_template_test)

    add_executable(studio_unpack_test ../tests/firmware/unpack_check.c)
    set_target_properties(studio_unpack_test PROPERTIES AUTOMOC OFF C_STANDARD 99)
    add_test(NAME studio_unpack COMMAND studio_unpack_test)
    add_executable(studio_publish_test "${STUDIO_TEST_DIR}/export/publish_tests.cpp")
    studio_warnings(studio_publish_test)
    target_link_libraries(studio_publish_test PRIVATE studio_export)
    add_test(NAME studio_publish COMMAND studio_publish_test)

    add_executable(studio_export_test "${STUDIO_TEST_DIR}/export/exporter_tests.cpp")
    studio_warnings(studio_export_test)
    target_link_libraries(studio_export_test PRIVATE studio_export studio_scene Qt6::Gui)
    target_compile_definitions(studio_export_test PRIVATE
        STUDIO_TEST_FONT="${STUDIO_FONT_DIR}/SourceHanSansSC-Regular.otf")
    set(fixtures "${CMAKE_CURRENT_BINARY_DIR}/generated-fixtures")
    add_test(NAME studio_export COMMAND studio_export_test "${fixtures}")
    set_tests_properties(studio_export PROPERTIES ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

    # Compile the generated sources only during CTest, using the same headers,
    # ABI flags and static libraries as the corresponding preview process.
    # The host Qt C++ compiler need not be the C compiler used for the
    # generated firmware. Keep these checks on for GCC and Clang hosts too.
    option(STUDIO_TEST_FIRMWARE "Run firmware checks against both preview SDKs" ON)
    if(STUDIO_TEST_FIRMWARE)
        studio_find_c_compiler()
        set_tests_properties(studio_export PROPERTIES FIXTURES_SETUP exported_sources)
        set(sequences "${CMAKE_CURRENT_BINARY_DIR}/sequence-fixtures")
        add_executable(studio_sequence_test "${STUDIO_TEST_DIR}/export/sequence_tests.cpp")
        studio_warnings(studio_sequence_test)
        target_link_libraries(studio_sequence_test PRIVATE studio_export studio_scene Qt6::Gui)
        add_test(NAME studio_sequence_export COMMAND studio_sequence_test "${sequences}")
        set_tests_properties(studio_sequence_export PROPERTIES FIXTURES_SETUP sequence_sources)
        set(datas "${CMAKE_CURRENT_BINARY_DIR}/data-fixtures")
        add_executable(studio_data_test "${STUDIO_TEST_DIR}/export/data_tests.cpp")
        studio_warnings(studio_data_test)
        target_link_libraries(studio_data_test PRIVATE studio_export studio_scene Qt6::Gui)
        target_compile_definitions(studio_data_test PRIVATE
            STUDIO_TEST_FONT="${STUDIO_FONT_DIR}/SourceHanSansSC-Regular.otf")
        add_test(NAME studio_data_export COMMAND studio_data_test "${datas}")
        set_tests_properties(studio_data_export PROPERTIES
            ENVIRONMENT "QT_QPA_PLATFORM=offscreen" FIXTURES_SETUP data_sources)
        set(videos "${CMAKE_CURRENT_BINARY_DIR}/video-fixtures")
        add_executable(studio_video_test "${STUDIO_TEST_DIR}/export/video_tests.cpp")
        studio_warnings(studio_video_test)
        target_link_libraries(studio_video_test PRIVATE studio_export)
        add_test(NAME studio_video_export COMMAND studio_video_test "${videos}")
        set_tests_properties(studio_video_export PROPERTIES FIXTURES_SETUP video_sources)

        function(add_firmware_check name directory fixture check)
            set(layout "${directory}/${version}/firmware")
            set(runner "${CMAKE_CURRENT_BINARY_DIR}/${name}${CMAKE_EXECUTABLE_SUFFIX}")
            # The fixture writes ui_sources.txt during CTest, after configure.
            add_test(NAME ${name}_compile COMMAND "${CMAKE_COMMAND}"
                "-DCC=${STUDIO_TEST_CC}" "-DOPTIONS=${defines};${ARGN}"
                "-DCONFIG=${STUDIO_FIRMWARE_DIR}" "-DLVGL_DIR=${STUDIO_LVGL_ROOT}/lvgl-${version}"
                "-DLAYOUT=${layout}" "-DCHECK=${STUDIO_TEST_DIR}/firmware/${check}"
                "-DARCHIVE=${archive}" "-DRUNNER=${runner}"
                -P "${STUDIO_TEST_DIR}/firmware/compile.cmake")
            set_tests_properties(${name}_compile PROPERTIES
                FIXTURES_REQUIRED ${fixture} FIXTURES_SETUP ${name}_binary TIMEOUT 120)
            add_test(NAME ${name} COMMAND "${runner}")
            set_tests_properties(${name} PROPERTIES FIXTURES_REQUIRED ${name}_binary TIMEOUT 15)
        endfunction()
        foreach(version IN ITEMS 8.4.0 9.5.0)
            set(defines -DLV_CONF_INCLUDE_SIMPLE -DLV_LVGL_H_INCLUDE_SIMPLE -DLV_KCONFIG_IGNORE)
            if(version STREQUAL "8.4.0")
                set(tag 84)
                set(archive "${STUDIO_LVGL84_ARCHIVE}")
                list(APPEND defines -DPREVIEW_LVGL8=1)
            else()
                set(tag 95)
                set(archive "${STUDIO_LVGL95_ARCHIVE}")
            endif()
            add_firmware_check(studio_runtime${tag} "${fixtures}" exported_sources firmware_check.c)
            # The project with 4-bit glyphs: every glyph through the font
            # callbacks, and its pages drawn.
            add_firmware_check(studio_glyphs${tag} "${fixtures}-font4" exported_sources glyph_check.c)
            # Data points, bindings and events of every kind.
            add_firmware_check(studio_data${tag} "${datas}" data_sources data_check.c)
            add_firmware_check(studio_states${tag} "${datas}-states" data_sources state_check.c)
            add_firmware_check(studio_rows${tag} "${datas}-rows" data_sources rows_check.c)
            add_firmware_check(studio_simulated_rows${tag} "${datas}-rows" data_sources simulated_rows_check.c)
            add_firmware_check(studio_simulated_states${tag} "${datas}-states" data_sources simulated_states_check.c)
            # The log and the counters: the same project exported with the
            # option, and the storage of the projects that read their images
            # with the compiler option alone.
            add_firmware_check(studio_diagnostics${tag} "${datas}-diagnostics" data_sources
                               diagnostics_check.c)
            foreach(kind IN ITEMS read ahead)
                add_firmware_check(studio_diagnostics_${kind}${tag} "${sequences}-${kind}" sequence_sources
                                   diagnostics_read_check.c -DSTUDIO_DIAGNOSTICS=1)
                set_tests_properties(studio_diagnostics_${kind}${tag} PROPERTIES
                    WORKING_DIRECTORY "${sequences}-${kind}/${version}/firmware")
            endforeach()
            # The same for the video functions and for the requests of
            # buttons, in the projects that have them.
            add_firmware_check(studio_diagnostics_video${tag} "${videos}-read" video_sources
                               diagnostics_video_check.c -DSTUDIO_DIAGNOSTICS=1)
            set_tests_properties(studio_diagnostics_video${tag} PROPERTIES
                WORKING_DIRECTORY "${videos}-read/${version}/firmware")
            add_firmware_check(studio_diagnostics_confirm${tag} "${fixtures}" exported_sources
                               diagnostics_confirm_check.c -DSTUDIO_DIAGNOSTICS=1)
            # What the simulator of the editor leaves on stderr when it gives
            # up, for a project without the option and for one with it.
            add_firmware_check(studio_simulator_log${tag} "${datas}" data_sources simulator_log_check.c)
            add_firmware_check(studio_simulator_log_diagnostics${tag} "${datas}-diagnostics" data_sources
                               simulator_log_check.c)
            foreach(kind IN ITEMS list textarea table)
                set(single "${datas}/${version}-${kind}/firmware")
                add_test(NAME studio_${kind}_only${tag}
                    COMMAND "${STUDIO_TEST_CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror
                        ${defines} "-I${STUDIO_FIRMWARE_DIR}" -isystem "${STUDIO_LVGL_ROOT}/lvgl-${version}"
                        "-I${single}" -fsyntax-only "${single}/components/studio_widgets.c")
                set_tests_properties(studio_${kind}_only${tag} PROPERTIES FIXTURES_REQUIRED data_sources)
            endforeach()
            foreach(kind IN ITEMS text_map color_map enabled frame_map rows)
                set(single "${datas}/${version}-${kind}/firmware")
                foreach(mode IN ITEMS only trimmed)
                    set(trim)
                    if(mode STREQUAL "trimmed")
                        set(trim -DSTUDIO_LV_CONF_TRIM=1)
                    endif()
                    add_test(NAME studio_${kind}_${mode}${tag}
                        COMMAND "${STUDIO_TEST_CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror
                            ${defines} ${trim} "-I${STUDIO_FIRMWARE_DIR}" -isystem "${STUDIO_LVGL_ROOT}/lvgl-${version}"
                            "-I${single}" -fsyntax-only "${single}/studio_ui_all.c")
                    set_tests_properties(studio_${kind}_${mode}${tag} PROPERTIES FIXTURES_REQUIRED data_sources)
                endforeach()
            endforeach()
            # The data dictionary: lookups by name and by code, values that
            # arrive as text, and both bridge examples at run time. Then the
            # dictionary of a project that has no data point of its own.
            add_firmware_check(studio_dictionary${tag} "${datas}-dictionary" data_sources dictionary_check.c)
            set(bare "${datas}-dictionary/${version}-bare/firmware")
            add_test(NAME studio_dictionary_bare${tag}
                COMMAND "${STUDIO_TEST_CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror
                    ${defines} "-I${STUDIO_FIRMWARE_DIR}" -isystem "${STUDIO_LVGL_ROOT}/lvgl-${version}"
                    "-I${bare}" -fsyntax-only "${bare}/studio_ui_all.c" "${bare}/examples/bridge_text.c"
                    "${bare}/examples/bridge_binary.c")
            set_tests_properties(studio_dictionary_bare${tag} PROPERTIES FIXTURES_REQUIRED data_sources)
            # Every option at once: the same project with the dictionary, the
            # log and the counters, and 4-bit glyphs. dictionary_check.c holds
            # for it and then also runs its part for diagnostics. The checks
            # of the diagnostics and of the glyphs expect the data points and
            # the fonts of their own projects. First the files of the source
            # list, then the single file with the check and both bridge
            # examples, compiled, linked and run.
            add_firmware_check(studio_all${tag} "${datas}-all" data_sources dictionary_check.c)
            set(whole "${datas}-all/${version}/firmware")
            set(whole_runner "${CMAKE_CURRENT_BINARY_DIR}/studio_all_single${tag}${CMAKE_EXECUTABLE_SUFFIX}")
            set(whole_libraries "")
            if(CMAKE_HOST_UNIX)
                set(whole_libraries -lm)
            endif()
            add_test(NAME studio_all_single${tag}_compile
                COMMAND "${STUDIO_TEST_CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror
                    ${defines} "-I${STUDIO_FIRMWARE_DIR}" -isystem "${STUDIO_LVGL_ROOT}/lvgl-${version}"
                    "-I${whole}" "${STUDIO_TEST_DIR}/firmware/dictionary_check.c" "${whole}/studio_ui_all.c"
                    "${archive}" ${whole_libraries} -o "${whole_runner}")
            set_tests_properties(studio_all_single${tag}_compile PROPERTIES
                FIXTURES_REQUIRED data_sources FIXTURES_SETUP studio_all_single${tag}_binary TIMEOUT 120)
            add_test(NAME studio_all_single${tag} COMMAND "${whole_runner}")
            set_tests_properties(studio_all_single${tag} PROPERTIES
                FIXTURES_REQUIRED studio_all_single${tag}_binary TIMEOUT 15)
            add_firmware_check(studio_sequence${tag} "${sequences}" sequence_sources sequence_check.c
                               -Woverlength-strings)
            add_firmware_check(studio_video${tag} "${videos}" video_sources video_check.c)
            add_firmware_check(studio_video_native${tag} "${videos}-native" video_sources video_check.c
                               -DTEST_STUDIO_NATIVE=1)
            if(version STREQUAL "9.5.0")
                # The other image layouts of LVGL 9: alpha behind the colours
                # of a frame, and opaque frames at three bytes a pixel.
                add_firmware_check(studio_video_565a8${tag} "${videos}-565a8" video_sources video_check.c
                                   -DTEST_STUDIO_PLANAR=1)
                add_firmware_check(studio_video_rgb888${tag} "${videos}-rgb888" video_sources video_check.c
                                   -DTEST_STUDIO_RGB888=1)
                # The simulator hands its RGBA frames over in the layout of the project.
                foreach(layout IN ITEMS 565a8 rgb888)
                    add_test(NAME studio_simulator_${layout}${tag}
                        COMMAND "${STUDIO_TEST_CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror
                            ${defines} "-I${STUDIO_FIRMWARE_DIR}" -isystem "${STUDIO_LVGL_ROOT}/lvgl-${version}"
                            "-I${videos}-${layout}/${version}/firmware" -fsyntax-only
                            "${STUDIO_FIRMWARE_DIR}/hosts/simulator_main.c")
                    set_tests_properties(studio_simulator_${layout}${tag} PROPERTIES
                        FIXTURES_REQUIRED video_sources)
                endforeach()
            endif()
            # These projects read their images. The checks open the delivered
            # assets/studio_assets.bin relative to the firmware directory.
            foreach(kind IN ITEMS lz4 lz4-inplace lz4-ahead)
                set(check read_check.c)
                if(kind STREQUAL "lz4-ahead")
                    set(check ahead_check.c)
                endif()
                add_firmware_check(studio_${kind}_${tag} "${sequences}-${kind}" sequence_sources
                                   ${check} -DTEST_STUDIO_PACKED=1)
                set_tests_properties(studio_${kind}_${tag} PROPERTIES
                    WORKING_DIRECTORY "${sequences}-${kind}/${version}/firmware")
            endforeach()
            add_firmware_check(studio_lz4_video${tag} "${videos}-lz4" video_sources video_check.c
                               -DTEST_STUDIO_READ=1)
            set_tests_properties(studio_lz4_video${tag} PROPERTIES
                WORKING_DIRECTORY "${videos}-lz4/${version}/firmware")
            add_firmware_check(studio_sequence_read${tag} "${sequences}-read" sequence_sources read_check.c)
            add_firmware_check(studio_video_read${tag} "${videos}-read" video_sources video_check.c
                               -DTEST_STUDIO_READ=1)
            set_tests_properties(studio_sequence_read${tag} PROPERTIES
                WORKING_DIRECTORY "${sequences}-read/${version}/firmware")
            # The same project with frames read ahead: once with a reader
            # task, and once without, where it must behave like the plain one.
            add_firmware_check(studio_sequence_ahead${tag} "${sequences}-ahead" sequence_sources
                               ahead_check.c)
            add_firmware_check(studio_sequence_ahead_plain${tag} "${sequences}-ahead" sequence_sources
                               read_check.c)
            set_tests_properties(studio_sequence_ahead${tag} studio_sequence_ahead_plain${tag} PROPERTIES
                WORKING_DIRECTORY "${sequences}-ahead/${version}/firmware")
            set_tests_properties(studio_video_read${tag} PROPERTIES
                WORKING_DIRECTORY "${videos}-read/${version}/firmware")
            # RAM first: the same two projects with frames and posters read
            # over the pixels on screen instead of through a staging buffer.
            add_firmware_check(studio_sequence_inplace${tag} "${sequences}-read" sequence_sources read_check.c
                               -DSTUDIO_IMAGE_INPLACE=1)
            add_firmware_check(studio_video_inplace${tag} "${videos}-read" video_sources video_check.c
                               -DTEST_STUDIO_READ=1 -DSTUDIO_IMAGE_INPLACE=1)
            set_tests_properties(studio_sequence_inplace${tag} PROPERTIES
                WORKING_DIRECTORY "${sequences}-read/${version}/firmware")
            set_tests_properties(studio_video_inplace${tag} PROPERTIES
                WORKING_DIRECTORY "${videos}-read/${version}/firmware")
        endforeach()
    endif()
endif()
