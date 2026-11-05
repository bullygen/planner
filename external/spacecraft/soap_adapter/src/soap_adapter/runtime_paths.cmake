# Upstream не изменяется: только compiled default paths переключаются со staging
# на постоянный runtime root. Так после атомарной активации не остаются ссылки
# на удалённый build sandbox или исходный старый workspace.
function(aps_set_soap_runtime_paths)
  if(NOT TARGET soap OR NOT DEFINED APS_SOAP_RUNTIME_ROOT OR NOT DEFINED APS_SOAP_DATA_ROOT)
    message(FATAL_ERROR "SOAP runtime root/target отсутствует")
  endif()
  get_target_property(definitions soap COMPILE_DEFINITIONS)
  list(FILTER definitions EXCLUDE REGEX "^SOAP_(DATA|SOURCE)_DIR=")
  list(APPEND definitions "SOAP_DATA_DIR=\"${APS_SOAP_DATA_ROOT}/Files\""
                          "SOAP_SOURCE_DIR=\"${APS_SOAP_RUNTIME_ROOT}/source\"")
  set_property(TARGET soap PROPERTY COMPILE_DEFINITIONS "${definitions}")
endfunction()
cmake_language(DEFER CALL aps_set_soap_runtime_paths)
