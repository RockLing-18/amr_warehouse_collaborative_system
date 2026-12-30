cmake_minimum_required(VERSION 3.8)
project(amr_interfaces)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(builtin_interfaces REQUIRED)
find_package(rosidl_default_generators REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "action/AmrNavigateToPose.action"
  "srv/GetRobotPose.srv"
  "srv/EstimatePose.srv"
  "msg/NavigationState.msg"
  "msg/MapInfo.msg"
  "msg/RobotPose.msg"
  "msg/RobotStatus.msg"
  "msg/ComponentStatus.msg"
  "msg/TaskStatus.msg"
  "msg/TaskGoods.msg"
  "msg/TaskGoodsStatus.msg"
  "msg/TaskCommand.msg"
  "msg/TaskEvent.msg"
  "msg/EdgeStatus.msg"
  "msg/InitialPose.msg"
  "msg/TrafficRequest.msg"
  "msg/TrafficResponse.msg"
  "msg/PowerMode.msg"
  "msg/BatteryState.msg"
  DEPENDENCIES geometry_msgs builtin_interfaces
)

if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  set(ament_cmake_copyright_FOUND TRUE)
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

ament_package()
