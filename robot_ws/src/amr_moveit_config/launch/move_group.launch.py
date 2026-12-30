"""启动指定 AMR 的 MoveIt2 move_group（V4 P3）。

启动顺序：spawn_amr.launch.py（模型 + Gazebo + 控制器激活）→ 本 launch。

做三件事：
1. 读 amr_description/config/amr_v1.yaml，用与 spawn_amr.launch.py 完全相同的参数展开
   amr_description/urdf/amr.urdf.xacro，保证 robot_description 单一来源；
2. 把 config/ 与 srdf/ 模板中的 <robot_prefix> / <robot_namespace> 替换为
   robot_id_ / robot_id，渲染到 /tmp/amr_moveit_{robot_id}/（沿用 start_nav2.py 惯例）；
3. 在 /robot01 命名空间起 move_group，并重映射 /tf、/tf_static、/joint_states。

依赖：MoveIt2 / OMPL / Pilz（缺环境时的安装命令见
docs/architecture/roadmap/v4-moveit2-config-design.md §6 G0）。
"""

import os
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import Command, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def load_yaml(path):
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def render_template(src_path, dst_path, robot_id):
    content = Path(src_path).read_text(encoding='utf-8')
    content = content.replace('<robot_prefix>', f'{robot_id}_')
    content = content.replace('<robot_namespace>', robot_id)
    Path(dst_path).write_text(content, encoding='utf-8')
    return dst_path


def launch_setup(context, *args, **kwargs):
    robot_id = LaunchConfiguration('robot_id').perform(context)
    spec_path = LaunchConfiguration('spec').perform(context)
    use_sim_time = LaunchConfiguration('use_sim_time').perform(context).lower() == 'true'

    amr_desc_share = get_package_share_directory('amr_description')
    moveit_share = get_package_share_directory('amr_moveit_config')
    model = os.path.join(amr_desc_share, 'urdf', 'amr.urdf.xacro')

    spec = load_yaml(spec_path)['robot']
    chassis = spec['chassis']
    wheel = spec['wheel']
    caster = spec['caster']
    arm_mount = spec['arm_mount']
    platform = spec['cargo_platform']
    ballast = spec['ballast']
    laser = spec['sensors']['laser']
    gripper = spec['gripper']
    gripper_base = gripper['base']
    gripper_finger = gripper['finger']
    wrist_camera = spec['sensors']['wrist_camera']

    # 与 spawn_amr.launch.py 生成的控制器参数文件保持一致（若已存在）
    controller_params = f'/tmp/{robot_id}_controller.yaml'
    if not os.path.exists(controller_params):
        controller_params = os.path.join(
            amr_desc_share, 'config', 'amr_ros2_controller.yaml'
        )

    # 与 spawn_amr.launch.py 完全相同的 xacro 参数列表
    robot_description = ParameterValue(
        Command([
            'xacro ', model,
            ' prefix:=', f'{robot_id}_',
            ' namespace:=', robot_id,
            ' car_length:=', str(chassis['length']),
            ' car_width:=', str(chassis['width']),
            ' car_height:=', str(chassis['height']),
            ' wheel_radius:=', str(wheel['radius']),
            ' wheel_length:=', str(wheel['width']),
            ' wheel_mass:=', str(wheel['mass']),
            ' car_mass:=', str(chassis['mass']),
            ' caster_x:=', str(caster['x']),
            ' caster_y:=', str(caster['y']),
            ' arm_mount_x:=', str(arm_mount['x']),
            ' arm_mount_z:=', str(arm_mount['z']),
            ' platform_x:=', str(platform['x']),
            ' platform_z:=', str(platform['z']),
            ' platform_length:=', str(platform['length']),
            ' platform_width:=', str(platform['width']),
            ' platform_mass:=', str(platform['mass']),
            ' platform_wall_height:=', str(platform.get('wall_height', 0.10)),
            ' platform_wall_thickness:=', str(platform.get('wall_thickness', 0.01)),
            ' ballast_mass:=', str(ballast['mass']),
            ' ballast_x:=', str(ballast['x']),
            ' ballast_z:=', str(ballast['z']),
            ' laser_x:=', str(laser['x']),
            ' laser_z:=', str(laser['z']),
            ' gripper_base_x:=', str(gripper_base['x']),
            ' gripper_base_y:=', str(gripper_base['y']),
            ' gripper_base_z:=', str(gripper_base['z']),
            ' gripper_base_mass:=', str(gripper_base['mass']),
            ' gripper_finger_x:=', str(gripper_finger['x']),
            ' gripper_finger_y:=', str(gripper_finger['y']),
            ' gripper_finger_z:=', str(gripper_finger['z']),
            ' gripper_finger_mass:=', str(gripper_finger['mass']),
            ' gripper_open_width:=', str(gripper['open_width']),
            ' gripper_stroke:=', str(gripper['stroke']),
            ' cam_x:=', str(wrist_camera['xyz'][0]),
            ' cam_y:=', str(wrist_camera['xyz'][1]),
            ' cam_z:=', str(wrist_camera['xyz'][2]),
            ' cam_roll_deg:=', str(wrist_camera.get('roll_deg', 0.0)),
            ' cam_pitch_deg:=', str(wrist_camera['pitch_deg']),
            ' cam_yaw_deg:=', str(wrist_camera.get('yaw_deg', 0.0)),
            ' cam_size_x:=', str(wrist_camera['size'][0]),
            ' cam_size_y:=', str(wrist_camera['size'][1]),
            ' cam_size_z:=', str(wrist_camera['size'][2]),
            ' cam_mass:=', str(wrist_camera['mass']),
            ' controller_params:=', controller_params,
        ]),
        value_type=str,
    )

    # 渲染配置模板（只替换一层 <robot_prefix>，不叠 robot01_robot01_）
    out_dir = Path('/tmp') / f'amr_moveit_{robot_id}'
    out_dir.mkdir(parents=True, exist_ok=True)
    srdf_file = render_template(
        os.path.join(moveit_share, 'srdf', 'amr.srdf.template'),
        out_dir / 'amr.srdf',
        robot_id,
    )
    joint_limits_file = render_template(
        os.path.join(moveit_share, 'config', 'joint_limits.yaml'),
        out_dir / 'joint_limits.yaml',
        robot_id,
    )
    controllers_file = render_template(
        os.path.join(moveit_share, 'config', 'moveit_controllers.yaml'),
        out_dir / 'moveit_controllers.yaml',
        robot_id,
    )
    kinematics_file = os.path.join(moveit_share, 'config', 'kinematics.yaml')
    ompl_file = os.path.join(moveit_share, 'config', 'ompl_planning.yaml')
    pilz_file = os.path.join(moveit_share, 'config', 'pilz_planning.yaml')

    move_group = Node(
        package='moveit_ros_move_group',
        executable='move_group',
        namespace=robot_id,
        output='screen',
        remappings=[
            ('/tf', f'/{robot_id}/tf'),
            ('/tf_static', f'/{robot_id}/tf_static'),
            ('/joint_states', f'/{robot_id}/joint_states'),
        ],
        parameters=[
            {'robot_description': robot_description},
            {'robot_description_semantic': Path(srdf_file).read_text(encoding='utf-8')},
            load_yaml(kinematics_file),
            load_yaml(joint_limits_file),
            load_yaml(controllers_file),
            {'ompl': load_yaml(ompl_file)},
            {'pilz_industrial_motion_planner': load_yaml(pilz_file)},
            {
                'planning_pipelines': {
                    'pipeline_names': ['ompl', 'pilz_industrial_motion_planner'],
                },
                'use_sim_time': use_sim_time,
                'moveit_manage_controllers': False,
                'trajectory_execution': {
                    'allowed_execution_duration_scaling': 1.2,
                    'allowed_goal_duration_margin': 2.0,
                    'execution_duration_monitoring': True,
                },
            },
        ],
    )
    return [move_group]


def generate_launch_description():
    amr_desc_share = get_package_share_directory('amr_description')
    return LaunchDescription([
        DeclareLaunchArgument('robot_id', default_value='robot01'),
        DeclareLaunchArgument(
            'spec',
            default_value=os.path.join(amr_desc_share, 'config', 'amr_v1.yaml'),
        ),
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        OpaqueFunction(function=launch_setup),
    ])
