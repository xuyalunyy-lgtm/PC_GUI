cmake_minimum_required(VERSION 3.20)
include("${CMAKE_CURRENT_LIST_DIR}/sources.cmake")
studio_source_list("${LAYOUT}" sources)
set(response "")
foreach(path IN LISTS sources)
  file(RELATIVE_PATH source "${LAYOUT}" "${path}")
  string(APPEND response "${source}\n")
endforeach()
file(WRITE "${RUNNER}.rsp" "${response}")
if(CMAKE_HOST_UNIX)
  # GCC on ELF hosts needs libm after the static LVGL archive.
  list(APPEND libraries -lm)
endif()
# Fail only the staging allocation in the compressed sequence test.
if(RUNNER MATCHES "/studio_lz4_(84|95)([.]exe)?$")
  list(APPEND OPTIONS -DTEST_STUDIO_STAGING=1 -DSTUDIO_DIAGNOSTICS=1)
  if("-DPREVIEW_LVGL8=1" IN_LIST OPTIONS)
    list(APPEND libraries -Wl,--wrap=lv_mem_alloc)
  else()
    list(APPEND libraries -Wl,--wrap=lv_malloc)
  endif()
endif()
# The examples are not part of the UI, and must still follow it: every one
# that an export writes compiles as it is. Strict C99, as the UI itself.
set(examples "${RUNNER}.examples")
file(REMOVE_RECURSE "${examples}")
file(MAKE_DIRECTORY "${examples}")
file(GLOB example_sources "${LAYOUT}/examples/*.c")
if(NOT EXISTS "${LAYOUT}/examples/app_example.c" OR NOT EXISTS "${LAYOUT}/examples/port_posix.c")
  message(FATAL_ERROR "The export has no examples: ${LAYOUT}/examples")
endif()
foreach(example IN LISTS example_sources)
  get_filename_component(name "${example}" NAME_WE)
  execute_process(
    COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
      "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" "-I${CMAKE_CURRENT_LIST_DIR}/stubs"
      -c "${example}" -o "${examples}/${name}.o"
    COMMAND_ERROR_IS_FATAL ANY)
endforeach()
if(CHECK MATCHES "ahead_check[.]c$")
  # The FatFs reader runs against a mock SD card.
  set(asset_reader_object "${examples}/storage_fatfs.o")
endif()

# One translation unit instead of the source list: the same code, for an IDE
# project that lists a single file.
execute_process(
  COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" -fsyntax-only "${LAYOUT}/studio_ui_all.c"
  COMMAND_ERROR_IS_FATAL ANY)

# Other compilers, where this machine has them: the UI is standard C99 and
# does not depend on GCC. The public headers are also valid C++.
foreach(other IN ITEMS clang arm-none-eabi-gcc tcc)
  find_program(compiler_${other} NAMES ${other})
  if(compiler_${other})
    set(strict -std=c99 -Wall -Wextra)
    if(NOT other STREQUAL "tcc")
      list(APPEND strict -pedantic-errors -Werror)
    endif()
    if(other STREQUAL "arm-none-eabi-gcc")
      list(APPEND strict -mcpu=cortex-m4 -mthumb)
    endif()
    if(other STREQUAL "tcc")
      set(mode -c -o "${examples}/tcc.o" "-I${LVGL_DIR}")
    else()
      set(mode -fsyntax-only -isystem "${LVGL_DIR}")
    endif()
    execute_process(
      COMMAND "${compiler_${other}}" ${strict} ${OPTIONS} "-I${CONFIG}" "-I${LAYOUT}" ${mode}
        "${LAYOUT}/studio_ui_all.c"
      COMMAND_ERROR_IS_FATAL ANY)
    # The same with the log and the counters, switched on by the compiler option.
    execute_process(
      COMMAND "${compiler_${other}}" ${strict} ${OPTIONS} -DSTUDIO_DIAGNOSTICS=1 "-I${CONFIG}" "-I${LAYOUT}"
        ${mode} "${LAYOUT}/studio_ui_all.c"
      COMMAND_ERROR_IS_FATAL ANY)
  endif()
endforeach()
find_program(compiler_cxx NAMES g++ c++)
if(compiler_cxx)
  file(WRITE "${examples}/headers.cpp"
    "#include \"studio_ui.h\"\n#include \"examples/app_example.h\"\nint main() { return STUDIO_PAGE_COUNT > 0 ? 0 : 1; }\n")
  execute_process(
    COMMAND "${compiler_cxx}" -std=c++11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
      "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" -fsyntax-only "${examples}/headers.cpp"
    COMMAND_ERROR_IS_FATAL ANY)
endif()

# The data dictionary, where the export has one. studio_dictionary.h beside
# firmware/ is for the firmware at the other end of a link: it compiles on
# its own as C99 and as C++11, with nothing of LVGL or of the UI in reach.
# The header of the bridge examples is valid C++ like the public ones.
if(EXISTS "${LAYOUT}/../studio_dictionary.h")
  # Twice: the second time its guard has to hold.
  set(alone "#include \"studio_dictionary.h\"\n#include \"studio_dictionary.h\"\nint main(void) { return 0; }\n")
  file(WRITE "${examples}/dictionary.c" "${alone}")
  execute_process(
    COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror "-I${LAYOUT}/.."
      -fsyntax-only "${examples}/dictionary.c"
    COMMAND_ERROR_IS_FATAL ANY)
  if(compiler_cxx)
    file(WRITE "${examples}/dictionary.cpp" "${alone}")
    execute_process(
      COMMAND "${compiler_cxx}" -std=c++11 -Wall -Wextra -Wpedantic -Werror "-I${LAYOUT}/.."
        -fsyntax-only "${examples}/dictionary.cpp"
      COMMAND_ERROR_IS_FATAL ANY)
    file(WRITE "${examples}/bridge.cpp"
      "#include \"examples/bridge.h\"\nint main() { return STUDIO_TYPE_TEXT == 2 ? 0 : 1; }\n")
    execute_process(
      COMMAND "${compiler_cxx}" -std=c++11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
        "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" -fsyntax-only "${examples}/bridge.cpp"
      COMMAND_ERROR_IS_FATAL ANY)
  endif()
endif()

# The POSIX example is a whole program. Build and run it where threads exist.
if(CMAKE_HOST_UNIX)
  set(posix "${examples}/port_posix.o" "${examples}/app_example.o")
  if(EXISTS "${examples}/storage_stdio.o")
    # The path is fixed at compile time: the file of this fixture.
    execute_process(
      COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
        "-DSTUDIO_ASSET_PATH=\"assets/studio_assets.bin\""
        "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
        -c "${LAYOUT}/examples/storage_stdio.c" -o "${examples}/storage_here.o"
      COMMAND_ERROR_IS_FATAL ANY)
    list(APPEND posix "${examples}/storage_here.o")
  endif()
  execute_process(
    COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
      "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
      ${posix} "${LAYOUT}/studio_ui_all.c" "${ARCHIVE}" -lpthread -lm -o "${examples}/port_posix"
    WORKING_DIRECTORY "${LAYOUT}"
    COMMAND_ERROR_IS_FATAL ANY)
  execute_process(
    COMMAND "${examples}/port_posix"
    WORKING_DIRECTORY "${LAYOUT}"
    OUTPUT_VARIABLE posix_output
    COMMAND_ERROR_IS_FATAL ANY)
  if(NOT posix_output MATCHES "on the stack")
    message(FATAL_ERROR "The POSIX example did not finish: ${posix_output}")
  endif()
endif()

# With the LVGL switches the export recommends for this project, the headers
# must still declare every LVGL function the generated code calls.
execute_process(
  COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS} -DSTUDIO_LV_CONF_TRIM=1
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" -fsyntax-only "@${RUNNER}.rsp"
  WORKING_DIRECTORY "${LAYOUT}"
  COMMAND_ERROR_IS_FATAL ANY)

# With the log and the counters, switched on by the compiler option as an
# integrator may do it without exporting again: every source alone, and all
# of them as one translation unit.
execute_process(
  COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS} -DSTUDIO_DIAGNOSTICS=1
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" -fsyntax-only "@${RUNNER}.rsp" studio_ui_all.c
  WORKING_DIRECTORY "${LAYOUT}"
  COMMAND_ERROR_IS_FATAL ANY)

execute_process(
  COMMAND "${CC}" -std=c99 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
    "${CHECK}" ${asset_reader_object} "@${RUNNER}.rsp" "${ARCHIVE}" ${libraries} -o "${RUNNER}"
  WORKING_DIRECTORY "${LAYOUT}"
  COMMAND_ERROR_IS_FATAL ANY)
