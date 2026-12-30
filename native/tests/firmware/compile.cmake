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

# The integration starter ships switched off. Compile the form that a user
# enables in a copy outside the generated directory.
set(starter "${LAYOUT}/port/studio_app_template.c")
if(EXISTS "${starter}")
  file(READ "${starter}" text)
  string(REPLACE "\n#if 0\n" "\n#if 1\n" enabled "${text}")
  if(enabled STREQUAL text)
    message(FATAL_ERROR "The integration starter has no switch: ${starter}")
  endif()
  set(copy "${RUNNER}.starter")
  file(REMOVE_RECURSE "${copy}")
  file(WRITE "${copy}/studio_app_template.c" "${enabled}")
  file(COPY "${LAYOUT}/port/studio_app_template.h" DESTINATION "${copy}")
  execute_process(
    COMMAND "${CC}" -std=c11 -Wall -Wextra -Wpedantic -Werror ${OPTIONS}
      "-I${CONFIG}" -isystem "${LVGL_DIR}" "-I${LAYOUT}"
      -c "${copy}/studio_app_template.c" -o "${copy}/studio_app_template.o"
    COMMAND_ERROR_IS_FATAL ANY)
endif()
