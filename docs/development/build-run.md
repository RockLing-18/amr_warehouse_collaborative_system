# 构建与启动说明

## 1. 环境要求

- Ubuntu 22.04
- ROS2 Humble
- Gazebo 11 / `gazebo_ros`
- Nav2
- EMQX
- C++17、CMake
- Paho MQTT C++ **>= 1.2**（V3 起使用 MQTT 5.0：`mqtt::properties`、`set_clean_start`、`will_options(..., properties)` 都是 1.2 才有的 API；Ubuntu 22.04 的 `libpaho-mqttpp3-dev` 是 1.2.0，满足要求）
- OpenSSL **>= 3.0**（`third_party` 的 cpp-httplib 0.25 用它做 HTTPS；paho 的 `ssl://` 也依赖它。Ubuntu 22.04 为 3.0.2）
- yaml-cpp
- libwebsockets
- libzip
- SQLite

```bash
# 确认 Paho 版本（低于 1.2 时 CMake 会直接报错，不会放行到编译期）
pkg-config --modversion paho-mqttpp3
# Ubuntu 22.04
sudo apt install libpaho-mqttpp3-dev libssl-dev
```

## 2. Edge Server 构建

```bash
cd /home/zyr/code/amr_warehouse_collaborative_system/edge_server
cmake -S . -B build
cmake --build build -j2
```

## 3. ROS2 Workspace 构建

### robot_ws

```bash
source /opt/ros/humble/setup.bash
cd /home/zyr/code/amr_warehouse_collaborative_system/robot_ws

rm -rf build install log
colcon build --merge-install --symlink-install
source install/setup.bash
```

### simulation_ws

```bash
source /opt/ros/humble/setup.bash
cd /home/zyr/code/amr_warehouse_collaborative_system/simulation_ws

rm -rf build install log
colcon build --merge-install --symlink-install
source install/setup.bash
```

### tool_ws

```bash
source /opt/ros/humble/setup.bash
cd /home/zyr/code/amr_warehouse_collaborative_system/tool/tool_ws

rm -rf build install log
colcon build --merge-install --symlink-install
source install/setup.bash
```

## 4. 启动 EMQX

根据实际安装方式启动两个 Broker：

- Cloud-side EMQX：后续版本使用。
- Edge-side EMQX：V1 使用。

示例：

```bash
emqx start
```

## 5. 启动 Edge Server

### 5.1 首次配置（凭据外置）

MQTT 密码不写入仓库，由环境变量注入。

**推荐：跑一次一次性配置脚本**（固化密码到 `.env`、同步 EMQX 的 `edge_amr` 用户、
安装 systemd 让 EMQX + Edge 开机自启）。适合每天关机、重启虚拟机后直接 `ros2 run amr_agent`
的场景，避免 `CONNACK return code 4`：

```bash
cd /home/zyr/code/amr_warehouse_collaborative_system
bash edge_server/scripts/setup_local_broker.sh
# 若 EMQX 管理口令不是 admin/public：EMQX_ADMIN_PASSWORD=xxx bash ...
```

脚本幂等，重复执行只会让 `.env` 与 EMQX 用户密码重新对齐。之后每次开机 Edge 自动就绪。

**手动配置（不用 systemd 时）**：

```bash
cp .env.example .env
# 编辑 .env，把 AMR_MQTT_PASSWORD 改为本地 EMQX 的密码
```

`edge_server/config/edge_server.yaml` 中的 `password: "${AMR_MQTT_PASSWORD}"` 只是占位符，
由 `ConfigManager::load()` 在启动时展开为同名环境变量的值。若未设置或仍是 `__CHANGE_ME__`，
`run_edge_server.sh` 会直接拒绝启动——因为这个值会被 bootstrap 下发给 amr_agent，
空密码会让 AMR 报 `CONNACK return code 4`（MQTT 认证失败）。`.env` 已被 `.gitignore` 忽略，请勿提交。

### 5.2 启动

```bash
cd /home/zyr/code/amr_warehouse_collaborative_system
./edge_server/scripts/run_edge_server.sh

# 或手动注入后直接启动
# set -a; source .env; set +a; ./edge_server/bin/edge_server
```

默认读取配置：

```text
edge_server/config/edge_server.yaml
```

注意：`CMakeLists.txt` 会把 `config/` 拷贝到 `bin_dir/config/`，修改 yaml 后需重新执行
`cmake --build build`；也可用 `--config <path>` 显式指定配置文件路径。

## 6. 启动 AMR

```bash
source /opt/ros/humble/setup.bash
source /home/zyr/code/amr_warehouse_collaborative_system/robot_ws/install/setup.bash

ros2 launch amr_bringup amr_bringup.launch.py \
  robot_id:=robot_01 \
  use_sim_time:=true
```

`amr_bringup` 默认只启动 `amr_agent`、`amr_behavior_manager`、`navigation_server`，
`navigation_server` 收到 `amr_agent` 发布的 `MapInfo` 后，会用其中的 `map_yaml`
自动调用 `scripts/start_nav2.py`，该脚本按 `robot_id` 生成
`/tmp/amr_nav2_params_{robot_id}.yaml`，并在新开终端中运行
`ros2 launch amr_navigation navigation2.launch.py`。因此启动顺序与旧版本一致，
Nav2 日志又与 `navigation_server` 日志分离。

如新终端未自动弹出，可手动触发一次（地图路径由 `navigation_server` 给出）：

```bash
source /opt/ros/humble/setup.bash
source /home/zyr/code/amr_warehouse_collaborative_system/robot_ws/install/setup.bash

ros2 run amr_navigation start_nav2.py robot_01 \
  --map /opt/amr/data/amr_runtime/map/map.yaml
```

调试时如果希望 `amr_agent`、`amr_behavior_manager`、`navigation_server` 也各自
独立终端显示日志，加 `separate_terminals:=true`：

```bash
ros2 launch amr_bringup amr_bringup.launch.py \
  robot_id:=robot01 \
  use_sim_time:=true \
  separate_terminals:=true
```

默认 `separate_terminals:=false` 时，三个节点仍共用执行 `ros2 launch` 的终端。

如需恢复由 `navigation_server` 在本进程内 fork 拉起 Nav2 的旧行为：

```bash
ros2 launch amr_bringup amr_bringup.launch.py \
  robot_id:=robot_01 \
  launch_nav2:=true
```

多 AMR 时，分别启动对应机器人：

```bash
ros2 launch amr_bringup amr_bringup.launch.py robot_id:=robot_02
```

## 7. 启动 Simulation

```bash
source /opt/ros/humble/setup.bash
source /home/zyr/code/amr_warehouse_collaborative_system/simulation_ws/install/setup.bash

ros2 launch warehouse_simulation warehouse.launch.py
```

V4 抓取闭环还需先完成 §9 的 `gazebo_ros2_link_attacher` 安装（缺少时 attach/detach 服务不存在，货箱不会被夹住带走）。

## 8. 关键参数

### amr_agent

```text
robot.id
edge_server.host
edge_server.port
map.path
pending_report_path
```

### amr_behavior_manager

```text
robot_id
status_publish_rate_hz
task_status_period_s
grasp_simulate_seconds
place_simulate_seconds
carry_capacity
```

### amr_navigation

```text
pose_publish_rate_hz
use_sim_time
```

## 9. V4 抓取闭环：gazebo_ros2_link_attacher（系统级第三方插件）

### 9.1 解决什么问题

V4 仿真中夹爪抓到货箱后要随机械臂抬升、搬移、放到车斗，依赖 Gazebo 在运行时用 fixed joint 把「货箱 `cargo_link`」与「指尖 link」临时锁定。该能力由第三方插件 `gazebo_ros2_link_attacher`（ROS2 Humble 移植版 `yliu213/gazebo_ros2_link_attacher`）提供：

- 服务 `/gazebo_ros2_link_attacher/attach`、`/gazebo_ros2_link_attacher/detach`
- 服务类型 `gazebo_ros2_link_attacher/srv/Attach`（请求 `model_name_1`、`link_name_1`、`model_name_2`、`link_name_2`；响应 `bool ok`）

**缺少它时**：夹爪闭合仍会触发接触保护（`gripper_contact_guard` 只是位置误差等效力反馈），但货箱不受约束，机械臂抬起后箱子仍留原地，抓取-放置闭环不成立。

该插件是仿真环境的第三方依赖，不放入 `robot_ws`，按系统级方式装入 `/opt/ros/humble`。

### 9.2 安装（每台新机器 / 新环境一次）

```bash
source /opt/ros/humble/setup.bash
mkdir -p ~/ros2_third_party_ws/src
cd ~/ros2_third_party_ws/src
git clone https://github.com/yliu213/gazebo_ros2_link_attacher.git
cd ~/ros2_third_party_ws
colcon build --packages-select gazebo_ros2_link_attacher --merge-install

sudo cp install/lib/libgazebo_ros2_link_attacher_plugin.so /opt/ros/humble/lib/
sudo cp -r install/share/gazebo_ros2_link_attacher /opt/ros/humble/share/
# ament 包索引标记，ros2 pkg / ros2 interface / ros2 service call 解析 srv 类型时必需
sudo install -m 644 /dev/null /opt/ros/humble/share/ament_index/resource_index/packages/gazebo_ros2_link_attacher
```

装完验证（只 source ROS，不 source `~/ros2_third_party_ws`）：

```bash
source /opt/ros/humble/setup.bash
ros2 pkg prefix gazebo_ros2_link_attacher      # 期望输出 /opt/ros/humble
ros2 interface show gazebo_ros2_link_attacher/srv/Attach
```

### 9.3 world 插件声明（仓库已带，部署副本需确认）

`simulation.yaml` 加载的 world 是 `/opt/amr/data/warehouses/warehouse_01/world/custom_room.world`。仓库真源 `data/warehouse_01/world/custom_room.world`（及镜像 `simulation_ws/src/warehouse_simulation/warehouses/warehouse_01/world/custom_room.world`）已在 `<world name='default'>` 下声明：

```xml
<plugin name="gazebo_ros2_link_attacher" filename="libgazebo_ros2_link_attacher_plugin.so"/>
```

迁移/部署后必须确认实际加载的那份 world 也含该行：

```bash
grep -n "link_attacher" /opt/amr/data/warehouses/warehouse_01/world/custom_room.world
```

缺失时把上面的 `<plugin .../>` 补进该文件并重启 Gazebo（插件只在 gzserver 启动时加载）。

### 9.4 启动后验证与用法

```bash
ros2 service list | grep -i attach
# 期望：/gazebo_ros2_link_attacher/attach 与 /gazebo_ros2_link_attacher/detach
```

抓取时调用 attach（指尖 link 名称以 Gazebo 内实际为准，URDF 中为 `robot01_arm_finger_left_link`）：

```bash
ros2 service call /gazebo_ros2_link_attacher/attach gazebo_ros2_link_attacher/srv/Attach \
  "{model_name_1: 'amr_robot01_00001', link_name_1: 'robot01_arm_finger_left_link', model_name_2: 'cargo_red_01', link_name_2: 'cargo_link'}"
```

释放时调用 `/detach`，四个字段及顺序与 attach 完全一致。

排查提示：
- Gazebo 内 model 名带 `_<instance_id>` 后缀（`amr_robot01_00001`）；`/gazebo/model_states` 当前 world 不存在属正常（未加载 `libgazebo_ros_state.so`），位姿用 `gz model -m <model_name> -p` 查。
- 服务不存在：world 缺 `<plugin>`、未重启 Gazebo，或终端未 source `/opt/ros/humble`（确认 `echo $GAZEBO_PLUGIN_PATH` 含 `/opt/ros/humble/lib`）。
- `attach` 返回 `ok=False`：model 或 link 名与 Gazebo 内实际不一致，用 Gazebo 左侧模型树或 `gz model -m <name> -p` 核对。
