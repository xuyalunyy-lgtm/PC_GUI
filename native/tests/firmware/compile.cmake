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
execute_process(
  COMMAND "${CC}" -std=c11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
    "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
    "${CHECK}" "@${RUNNER}.rsp" "${ARCHIVE}" ${libraries} -o "${RUNNER}"
  WORKING_DIRECTORY "${LAYOUT}"
  COMMAND_ERROR_IS_FATAL ANY)
