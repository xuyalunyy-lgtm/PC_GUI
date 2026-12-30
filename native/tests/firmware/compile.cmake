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
# The integration starter ships switched off. Compile the form that a user
# enables in a copy outside the generated directory.
set(starter "${LAYOUT}/port/studio_app_template.c")
if(EXISTS "${starter}")
  file(READ "${starter}" text)
  string(REPLACE "\n#if 0\n" "\n#if 1\n" enabled "${text}")
  if(enabled STREQUAL text)
    message(FATAL_ERROR "The integration starter has no switch: ${starter}")
  endif()
  file(REMOVE_RECURSE "${RUNNER}.starter")
  function(compile_starter tag source)
    set(copy "${RUNNER}.starter/${tag}")
    file(WRITE "${copy}/studio_app_template.c" "${source}")
    file(COPY "${LAYOUT}/port/studio_app_template.h" DESTINATION "${copy}")
    execute_process(
      COMMAND "${CC}" -std=c11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
        "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}" "-I${CMAKE_CURRENT_LIST_DIR}/stubs"
        -c "${copy}/studio_app_template.c" -o "${copy}/studio_app_template.o"
      COMMAND_ERROR_IS_FATAL ANY)
  endfunction()
  set(access "#define STUDIO_APP_ASSET_ACCESS 0\n")
  string(FIND "${enabled}" "${access}" reads)
  if(reads EQUAL -1)
    compile_starter(plain "${enabled}")
  else()
    # A project that reads its images: the reader the user fills in, once
    # whole and once in parts, and the two finished readers.
    set(todo "#error \"Fill in the three functions below, then remove this line.\"\n")
    string(REPLACE "${todo}" "" own "${enabled}")
    if(own STREQUAL enabled)
      message(FATAL_ERROR "The image reader does not ask to be filled in: ${starter}")
    endif()
    compile_starter(own "${own}")
    string(REPLACE "#define STUDIO_APP_ASSET_CHUNK 0\n" "#define STUDIO_APP_ASSET_CHUNK 4096\n" parts "${own}")
    compile_starter(parts "${parts}")
    string(REPLACE "${access}" "#define STUDIO_APP_ASSET_ACCESS 1\n" stdio "${enabled}")
    compile_starter(stdio "${stdio}")
    string(REPLACE "${access}" "#define STUDIO_APP_ASSET_ACCESS 2\n" fatfs "${enabled}")
    if(CHECK MATCHES "ahead_check[.]c$")
      # Exercise the actual template with a mock SD card. A chunk shorter
      # than the file header verifies that reopening obeys the driver limit.
      string(REPLACE "#define STUDIO_APP_ASSET_CHUNK 0\n" "#define STUDIO_APP_ASSET_CHUNK 7\n" fatfs "${fatfs}")
      set(asset_reader_object "${RUNNER}.starter/fatfs/studio_app_template.o")
    endif()
    compile_starter(fatfs "${fatfs}")
    set(task "#define STUDIO_APP_ASSET_TASK 0\n")
    string(FIND "${enabled}" "${task}" ahead)
    if(NOT ahead EQUAL -1)
      # Animation frames read by a task of the application.
      string(REPLACE "${task}" "#define STUDIO_APP_ASSET_TASK 1\n" tasks "${own}")
      string(REPLACE "#define STUDIO_APP_USE_TASKS 0\n" "#define STUDIO_APP_USE_TASKS 1\n" tasks "${tasks}")
      foreach(todo IN ITEMS "#error \"Fill in the four functions below, then remove this line.\"\n"
              "#error \"Fill in the three frame task functions below, then remove this line.\"\n")
        string(REPLACE "${todo}" "" filled "${tasks}")
        if(filled STREQUAL tasks)
          message(FATAL_ERROR "The frame task does not ask to be filled in: ${starter}")
        endif()
        set(tasks "${filled}")
      endforeach()
      compile_starter(tasks "${tasks}")
    endif()
  endif()
endif()

execute_process(
  COMMAND "${CC}" -std=c11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
    "${CHECK}" ${asset_reader_object} "@${RUNNER}.rsp" "${ARCHIVE}" ${libraries} -o "${RUNNER}"
  WORKING_DIRECTORY "${LAYOUT}"
  COMMAND_ERROR_IS_FATAL ANY)
