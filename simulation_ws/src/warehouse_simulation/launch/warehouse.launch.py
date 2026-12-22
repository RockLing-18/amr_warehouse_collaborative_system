import os
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch.actions import OpaqueFunction, SetEnvironmentVariable
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
import yaml

def load_yaml(path):

    with open(path, "r") as f:
        return yaml.safe_load(f)

def launch_setup(context):

    pkg_dir = get_package_share_directory(
        "warehouse_simulation"
    )

    # Gazebo Classic 只从 GAZEBO_RESOURCE_PATH 下的 media/materials/scripts 加载 OGRE 材质。
    # 把 amr_description 的 share 目录加入资源路径，使其中的 amr.material 生效
    # （车斗浅棕色 amr/LightBrown）。必须在启动 Gazebo 之前设置。
    amr_desc_dir = get_package_share_directory("amr_description")
    existing_resource_path = os.environ.get("GAZEBO_RESOURCE_PATH", "")
    gazebo_resource_path = os.pathsep.join(
        [p for p in [amr_desc_dir, existing_resource_path] if p]
    )
    set_gazebo_resource_path = SetEnvironmentVariable(
        name="GAZEBO_RESOURCE_PATH",
        value=gazebo_resource_path
    )

    config_name = LaunchConfiguration(
        "config"
    ).perform(context)

    config_file = os.path.join(
        pkg_dir,
        "config",
        config_name
    )

    config = load_yaml(config_file)
    simulation = config["simulation"]

    world_file = simulation["world"]["file"]
    if not os.path.isabs(world_file):
        world_file = os.path.join(
            pkg_dir,
            world_file
        )

    gazebo_config = simulation["gazebo_config"]

    gazebo = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                get_package_share_directory(
                    "gazebo_ros"
                ),
                "launch",
                "gazebo.launch.py"
            )
        ),
        launch_arguments={
            "world": world_file,
            "verbose": str(gazebo_config["verbose"]).lower()
        }.items()
    )

    edge_server_config = simulation["edge_server"]

    simulation_manager = Node(
        package="simulation_manager",
        executable="simulation_manager",
        name="simulation_manager",
        parameters=[
            {
                "warehouse_id":simulation["warehouse_id"],
                "websocket_url":edge_server_config["websocket"]["url"],
                "update_gazebo_models_interval":simulation["robot_models_update"]["interval"]
            }
        ],
        output="screen"
    )

    return [
        set_gazebo_resource_path,
        gazebo,
        simulation_manager
    ]

def generate_launch_description():

    return LaunchDescription([
        DeclareLaunchArgument(
            "config",
            default_value="simulation.yaml",
            description="simulation config file"
        ),
        OpaqueFunction(
            function=launch_setup
        )
    ])