cmake_minimum_required(VERSION 3.19)
project(AriadnaRuntime VERSION 0.1.0 LANGUAGES C CXX)

get_filename_component(PLANNER_SOURCE_ROOT "${CMAKE_CURRENT_LIST_DIR}/../../.." ABSOLUTE)
set(ARIADNA_SOURCE_DIR "${PLANNER_SOURCE_ROOT}/external/astrometry/interferometer_delay_model" CACHE PATH "Upstream ARIADNA checkout")
find_package(Git REQUIRED)
execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${ARIADNA_SOURCE_DIR}" rev-parse HEAD
  OUTPUT_VARIABLE ARIADNA_COMMIT OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${ARIADNA_SOURCE_DIR}" status --porcelain --untracked-files=no
  OUTPUT_VARIABLE ARIADNA_EDITS OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
if(NOT ARIADNA_COMMIT STREQUAL "1eb9cb7688c433254627fb32331122c5ac2b3c6a" OR ARIADNA_EDITS)
  message(FATAL_ERROR "ARIADNA requires the clean pinned upstream revision")
endif()
find_package(Python COMPONENTS Interpreter Development.Module REQUIRED)
find_package(pybind11 CONFIG REQUIRED)

# The original Python build uses every src/*.cpp and the supplied DEPHEM/SOFA.
execute_process(COMMAND "${Python_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/source_list.py"
  "${ARIADNA_SOURCE_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/upstream_sources.cmake"
  COMMAND_ERROR_IS_FATAL ANY)
include("${CMAKE_CURRENT_BINARY_DIR}/upstream_sources.cmake")
if(NOT ARIADNA_MODEL OR NOT SOFA_MODEL)
  message(FATAL_ERROR "The complete pinned Interferometer_Delay_Model checkout is required")
endif()
add_library(ariadna_sofa STATIC ${SOFA_MODEL})
set_target_properties(ariadna_sofa PROPERTIES POSITION_INDEPENDENT_CODE ON)

pybind11_add_module(ariadna NO_EXTRAS
  "${ARIADNA_SOURCE_DIR}/python/ariadna_pybind.cpp"
  ${ARIADNA_MODEL}
  "${ARIADNA_SOURCE_DIR}/external/dephem-master/include/dephem/EphemerisRelease.cpp")
target_compile_features(ariadna PRIVATE cxx_std_17)
target_include_directories(ariadna PRIVATE
  "${ARIADNA_SOURCE_DIR}/external/eigen"
  "${ARIADNA_SOURCE_DIR}/external"
  "${ARIADNA_SOURCE_DIR}/external/dephem-master/include"
  "${ARIADNA_SOURCE_DIR}/external/sofa/20190722/c/src")
target_link_libraries(ariadna PRIVATE ariadna_sofa)
set_target_properties(ariadna PROPERTIES INTERPROCEDURAL_OPTIMIZATION OFF)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(ariadna PRIVATE -O2)
endif()
install(TARGETS ariadna LIBRARY DESTINATION . RUNTIME DESTINATION .)
install(DIRECTORY "${ARIADNA_SOURCE_DIR}/external/catalogs/" DESTINATION ariadna_data/catalogs)
