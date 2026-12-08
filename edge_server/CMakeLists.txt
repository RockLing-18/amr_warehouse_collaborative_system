cmake_minimum_required(VERSION 3.16)

project(edge_server)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()


find_package(Threads REQUIRED)
find_package(PkgConfig REQUIRED)
find_package(yaml-cpp REQUIRED)
# MQTT 5.0 需要 paho.mqtt.cpp >= 1.2：
#   mqtt::properties、connect_options::set_clean_start / set_session_expiry_interval、
#   will_options(..., const properties&) 都是 1.2 起才有的 API。
# 低于此版本时不要让它报一屏模板错误，就在这里停下并说清原因。
# Ubuntu 22.04 的 libpaho-mqttpp3-dev 为 1.2.0，可直接满足。
find_package(PahoMqttCpp 1.2 REQUIRED)

pkg_check_modules(
    LIBWEBSOCKETS
    REQUIRED
    IMPORTED_TARGET
    libwebsockets
)

pkg_check_modules(
    LIBZIP
    REQUIRED
    IMPORTED_TARGET
    libzip
)

# ===============================
# source files
# ===============================
file(GLOB_RECURSE SOURCES
    CONFIGURE_DEPENDS
    ${PROJECT_SOURCE_DIR}/src/*.cpp
    ${PROJECT_SOURCE_DIR}/third_party/sqlite/sqlite3.c
)

message(STATUS "Sources:")
foreach(src ${SOURCES})
    message(STATUS ${src})
endforeach()


set(CMAKE_RUNTIME_OUTPUT_DIRECTORY
    ${PROJECT_SOURCE_DIR}/bin
)

# ===============================
# executable
# ===============================
add_executable(
    edge_server
    ${SOURCES}
)

# ===============================
# include
# ===============================
target_include_directories(
    edge_server
    PRIVATE
    ${PROJECT_SOURCE_DIR}/src
    ${PROJECT_SOURCE_DIR}/third_party
    ${PROJECT_SOURCE_DIR}/../common
)

# ===============================
# link
# ===============================
target_link_libraries(
    edge_server
    PRIVATE
    Threads::Threads
    PkgConfig::LIBWEBSOCKETS
    PkgConfig::LIBZIP
    yaml-cpp
    PahoMqttCpp::paho-mqttpp3
)

file(COPY ${PROJECT_SOURCE_DIR}/config
     DESTINATION ${CMAKE_RUNTIME_OUTPUT_DIRECTORY})