"""amr_vision_pose 启动文件.

用法:
  ros2 launch amr_vision vision_pose.launch.py robot_id:=robot01
  ros2 launch amr_vision vision_pose.launch.py robot_id:=robot01 params_file:=/path/vision_params.yaml

约定（与 spawn_amr.launch.py / move_group.launch.py 一致）：
  - 节点命名空间 /<robot_id>，节点名 amr_vision_pose
  - 话题相对名 wrist_camera/{image_raw, depth/image_raw, camera_info} → /<robot_id>/wrist_camera/...
  - 服务相对名 vision/estimate_pose → /<robot_id>/vision/estimate_pose
  - robot_prefix = "<robot_id>_" 覆盖参数文件里的默认前缀
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node


def generate_launch_description():
    default_params = os.path.join(
        get_package_share_directory('amr_vision'), 'config', 'vision_params.yaml')

    robot_id = LaunchConfiguration('robot_id')
    params_file = LaunchConfiguration('params_file')
    use_sim_time = LaunchConfiguration('use_sim_time')

    return LaunchDescription([
        DeclareLaunchArgument('robot_id', default_value='robot01'),
        DeclareLaunchArgument('params_file', default_value=default_params),
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        Node(
            package='amr_vision',
            executable='vision_pose_node',
            name='amr_vision_pose',
            namespace=robot_id,
            output='screen',
            emulate_tty=True,
            parameters=[
                params_file,
                {
                    'robot_prefix': PythonExpression(["'", robot_id, "' + '_'"]),
                    'use_sim_time': use_sim_time,
                },
            ],
        ),
    ])
