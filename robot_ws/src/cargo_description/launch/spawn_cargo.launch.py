from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, LogInfo, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory

import os
import subprocess
import yaml


def launch_cargo(context, *args, **kwargs):
    """按 color 从 cargo_boxes.yaml 取规格 -> xacro 渲染 -> spawn_entity 生成单个货箱"""
    pkg_dir = get_package_share_directory('cargo_description')
    xacro_path = os.path.join(pkg_dir, 'urdf', 'cargo_box.urdf.xacro')

    spec_path = LaunchConfiguration('spec').perform(context)
    color = LaunchConfiguration('color').perform(context)
    box_id = LaunchConfiguration('box_id').perform(context).strip()
    if not box_id:
        box_id = f'cargo_{color}_01'

    x = float(LaunchConfiguration('x').perform(context))
    y = float(LaunchConfiguration('y').perform(context))
    yaw = float(LaunchConfiguration('yaw').perform(context))
    surface_z = float(LaunchConfiguration('surface_z').perform(context))

    with open(spec_path, 'r', encoding='utf-8') as f:
        boxes = yaml.safe_load(f).get('boxes', {})
    if color not in boxes:
        raise RuntimeError(
            f"[spawn_cargo] unknown color='{color}', valid={sorted(boxes.keys())}"
        )

    box = boxes[color]
    sx, sy, sz = [float(v) for v in box['size']]
    mass = float(box['mass'])
    mu = float(box.get('mu', 0.8))
    gz_material = str(box['gz_material'])

    # surface_z 是支撑面高度；link 原点在箱体中心，spawn 中心 = 支撑面 + 半高
    z_center = surface_z + sz / 2.0

    # xacro 渲染到 /tmp/<box_id>.urdf，供 spawn_entity.py -file 使用（不占 robot_description 话题）
    urdf_path = os.path.join('/tmp', f'{box_id}.urdf')
    cmd = [
        'xacro', xacro_path,
        f'name:={box_id}',
        f'size_x:={sx}', f'size_y:={sy}', f'size_z:={sz}',
        f'mass:={mass}',
        f'gz_material:={gz_material}',
        f'mu:={mu}',
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"[spawn_cargo] xacro failed: {' '.join(cmd)}\n{proc.stderr}"
        )
    with open(urdf_path, 'w', encoding='utf-8') as f:
        f.write(proc.stdout)

    spawn = Node(
        package='gazebo_ros',
        executable='spawn_entity.py',
        arguments=[
            '-file', urdf_path,
            '-entity', box_id,
            '-x', f'{x:.4f}',
            '-y', f'{y:.4f}',
            '-z', f'{z_center:.4f}',
            '-Y', f'{yaw:.4f}',
        ],
        output='screen',
    )

    return [
        LogInfo(msg=(
            f"[spawn_cargo] entity={box_id} color={color} material={gz_material} "
            f"size=({sx},{sy},{sz}) mass={mass} mu={mu} "
            f"center=({x:.3f},{y:.3f},{z_center:.3f}) yaw={yaw:.3f} urdf={urdf_path}"
        )),
        spawn,
    ]


def generate_launch_description():
    """按需生成单个彩色货箱（需 Gazebo world 已启动）。

    用法（可重复调用，每次给不同 box_id）：
      ros2 launch cargo_description spawn_cargo.launch.py color:=red x:=0.6 y:=0.0 surface_z:=0.0
      ros2 launch cargo_description spawn_cargo.launch.py color:=yellow box_id:=cargo_yellow_01 x:=0.7 y:=0.2 surface_z:=0.0
    参数：
      color      red / yellow / green（规格见 config/cargo_boxes.yaml）
      box_id     Gazebo model/entity 名，缺省 cargo_<color>_01；attach 时用的就是这个名字
      x/y        箱体中心在 world 中的 x / y（m）
      surface_z  支撑面高度（m），箱子底面贴在此高度；spawn 中心 = surface_z + size_z/2
      yaw        绕 Z 轴朝向（rad）
      spec       规格文件，默认本包 config/cargo_boxes.yaml
    """
    pkg_dir = get_package_share_directory('cargo_description')
    default_spec = os.path.join(pkg_dir, 'config', 'cargo_boxes.yaml')

    return LaunchDescription([
        DeclareLaunchArgument('box_id', default_value='',
                              description='Gazebo model/entity 名，空则 cargo_<color>_01'),
        DeclareLaunchArgument('color', default_value='red',
                              description='red / yellow / green'),
        DeclareLaunchArgument('spec', default_value=default_spec),
        DeclareLaunchArgument('x', default_value='0.0'),
        DeclareLaunchArgument('y', default_value='0.0'),
        DeclareLaunchArgument('surface_z', default_value='0.0',
                              description='支撑面高度（m），脚本自动加箱体半高'),
        DeclareLaunchArgument('yaw', default_value='0.0'),
        OpaqueFunction(function=launch_cargo),
    ])
