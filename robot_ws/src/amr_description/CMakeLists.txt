cmake_minimum_required(VERSION 3.8)
project(amr_description)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# find dependencies
find_package(ament_cmake REQUIRED)
# uncomment the following section in order to fill in
# further dependencies manually.
# find_package(<dependency> REQUIRED)

if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  # the following line skips the linter which checks for copyrights
  # comment the line when a copyright and license is added to all source files
  set(ament_cmake_copyright_FOUND TRUE)
  # the following line skips cpplint (only works in a git repo)
  # comment the line when this package is in a git repo and when
  # a copyright and license is added to all source files
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

install(DIRECTORY launch urdf rviz config DESTINATION share/${PROJECT_NAME}
)

# P4：夹爪接触保护节点（位置误差等效力反馈）
if(UNIX)
  # 跨平台同步可能丢失可执行位（git 100644）；symlink-install 下权限跟随源文件，
  # 这里在配置阶段补 +x，避免 ros2 launch 报 executable not found
  execute_process(COMMAND chmod +x ${CMAKE_CURRENT_SOURCE_DIR}/scripts/gripper_contact_guard.py)
endif()
install(PROGRAMS scripts/gripper_contact_guard.py DESTINATION lib/${PROJECT_NAME}
)


ament_package()
