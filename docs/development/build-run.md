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

# 除插件本体外，srv 生成的 rosidl typesupport 库也必须一起拷；否则 gzserver 报
# libgazebo_ros2_link_attacher__rosidl_typesupport_cpp.so: cannot open shared object file
sudo cp -a install/lib/libgazebo_ros2_link_attacher* /opt/ros/humble/lib/
sudo ldconfig
sudo cp -r install/share/gazebo_ros2_link_attacher /opt/ros/humble/share/
# srv 的 Python 绑定（ros2 service call 走 Python importlib 加载，缺了会报
# "The passed service type is invalid"，而 ros2 interface show 只读 .srv 文本文件仍会通过）
# 注意：colcon --merge-install 时绑定落在 install/local/lib/python3.10/dist-packages/，
# 不是 install/lib/python*/site-packages/；先用 find 定位实际目录再整目录拷
find ~/ros2_third_party_ws/install -path "*gazebo_ros2_link_attacher/srv/__init__.py"
# 实测输出：~/ros2_third_party_ws/install/local/lib/python3.10/dist-packages/gazebo_ros2_link_attacher/srv/__init__.py
sudo cp -a ~/ros2_third_party_ws/install/local/lib/python3.10/dist-packages/gazebo_ros2_link_attacher \
  /opt/ros/humble/lib/python3.10/site-packages/
# ament 包索引标记，ros2 pkg / ros2 interface / ros2 service call 解析 srv 类型时必需
sudo install -m 644 /dev/null /opt/ros/humble/share/ament_index/resource_index/packages/gazebo_ros2_link_attacher
```

装完验证（只 source ROS，不 source `~/ros2_third_party_ws`）：

```bash
source /opt/ros/humble/setup.bash
ros2 pkg prefix gazebo_ros2_link_attacher      # 期望输出 /opt/ros/humble
ros2 interface show gazebo_ros2_link_attacher/srv/Attach
python3 -c "from gazebo_ros2_link_attacher.srv import Attach; print(Attach)"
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
- gzserver 报 `libgazebo_ros2_link_attacher__rosidl_typesupport_cpp.so: cannot open shared object file`（只拷了插件本体、漏了 rosidl 库）：按 §9.2 用 `sudo cp -a install/lib/libgazebo_ros2_link_attacher* /opt/ros/humble/lib/ && sudo ldconfig` 补齐后重启 Gazebo。
- `ros2 service call` 报 `The passed service type is invalid`：服务类型本身没问题，是漏拷了 srv 的 Python 绑定。`ros2 interface show` 只读 `share` 下的 `.srv` 文本所以仍通过，但 `ros2 service call` 走 `importlib.import_module('gazebo_ros2_link_attacher.srv')`。按 §9.2 先用 `find ~/ros2_third_party_ws/install -path "*gazebo_ros2_link_attacher/srv/__init__.py"` 定位实际目录（通常为 `install/local/lib/python3.10/dist-packages/gazebo_ros2_link_attacher`），整目录拷到 `/opt/ros/humble/lib/python3.10/site-packages/`，再用 `python3 -c "from gazebo_ros2_link_attacher.srv import Attach; print(Attach)"` 验证，无需重启 Gazebo。
- `attach` 返回 `ok=False`：model 或 link 名与 Gazebo 内实际不一致，用 Gazebo 左侧模型树或 `gz model -m <name> -p` 核对。

### 9.5 放置顺序与翻车防护（实测教训，必须遵守）

`attach` 建立的是刚性 fixed joint：箱子接触车斗后若臂继续下压，反作用力会经 fixed joint 直接顶起 AMR 底盘，导致整车跳跃甚至翻车。因此**顺序不能颠倒**：

```text
闭爪 [0.0105,0.0105] → attach → 回 Q_pre（抬高越障，确认箱 z 上升）
  → 直达 Q_place_hover（箱底距斗底 +21 mm，不要用 Q_up→Q_place 下压）
  → detach → 箱自由落体落斗底 → 开爪 [0.0,0.0] → Q_up（垂直撤离）→ Q_pre
```

- `Q_up [0.217, -1.912, -1.615, -1.186, 1.571, -1.354]` 是**放置后垂直撤离位**（tool0 z≈0.620），不是放置前的过渡位；从 Q_up 下压到 Q_place 的关节线性插值并非垂直下降，且 Q_place 箱底距斗底仅 3 mm，极易压碰翻车。
- `Q_place [0.2167, -2.1572, -1.7937, -0.7614, 1.5708, -1.3541]`（tool0 z≈0.437，箱底 z≈0.264，已比斗底 0.269 低约 5 mm）为贴底极限位，**不要直接下发**。
- **安全悬停位 `Q_place_hover` `[0.2167, -2.1204, -1.7669, -0.8251, 1.5708, -1.3541]`**（tool0 z≈0.463，箱底 z≈0.290，距斗底 +21 mm）：先到该位，detach 后让箱自由落体 21 mm 落到斗底，再开爪撤离。
- 12-24 记录的「备用 z=0.42 `[0.2167,-2.1875,-1.8002,-0.7247,1.5708,-1.3541]` / z=0.40」是**重力下垂导致末端偏高时用于进一步压低**的补偿位（箱底分别低于斗底 22 / 42 mm），绝不可当安全抬高位使用——曾误用导致压翻 AMR。
- 开爪目标是 `[0.0, 0.0]`（全张开、净开口 120 mm）；`[0.02, 0.02]` 是闭合过驱动位，绝不能用于开爪。
- 放置段必须沿 `Q_pre → Q_place_hover` 的已扫掠路径执行（关节线性插值，最高 tool0 1.11 m、箱底最低 0.290 m，不与车斗挡边/斗底/地面碰撞）。

### 9.6 夹爪偏航对齐（下探碰箱侧的根因与修正）

原 Q_grasp `[-0.2047, 1.085, -1.5708, -1.085, -1.5708, 0.0]` 实测 TF 为 `RPY=(-180, 0, -101.728)°`：tool0 Z 轴严格竖直（夹爪轴线不倾斜），但绕竖直轴偏转 11.728°，开口方向（tool0 Y 轴）与世界 X/Y 轴斜交。箱子按世界轴摆正（`yaw=0`，0.10 m 边）时，下探投影宽达 `100×(cos11.728°+sin11.728°)≈118.2 mm`，对张开净距 120 mm 仅剩不足 1 mm 单侧余量，靠近 AMR 一侧的指尖会先顶到箱角/侧面。

修正：只改 `wrist_3_joint`（q6），因该关节绕 tool0 Z 轴自转，**不改变 tool0 位置 `[1.039, -0.001, 0.173]`、不改变竖直度**，仅把 yaw 旋到 -90°：

- 正确值 **`q6 = -0.2047 rad`**（UR5e 标准 DH 复核：q6 从 0 改为 +0.2047 会使 yaw 变为 -113.457°，偏角加倍到 23.456°、投影宽 131.5 mm > 张开净距 120 mm，必然碰侧；改为 -0.2047 才得 yaw=-90°）。
- 对齐后 Q_pre `[-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047]`、Q_grasp `[-0.2047, 1.085, -1.5708, -1.085, -1.5708, -0.2047]`；红箱 spawn `yaw:=0.0` 即可摆正，下探投影宽 100 mm，两侧各留 10 mm 余量。
- 空手验证命令：发 Q_grasp(q6=-0.2047) 后读 `ros2 run tf2_ros tf2_echo robot01_base_footprint robot01_arm_tool0 --ros-args -r /tf:=/robot01/tf -r /tf_static:=/robot01/tf_static`。**2026-12-25 实测确认**：`Translation [1.039, -0.001, 0.173]`、`RPY (-180.000, 0.000, -90.000)`、四元数 `[0.707, -0.707, 0, 0]`，与 DH 推导逐位一致。两个易错点：Humble 的可执行文件是 `tf2_ros/tf2_echo`（`tf2_tools echo` 报 `No executable found`）；frame 参数必须在 `--ros-args` 之前，否则报 `UnknownROSArgsError`。

### 9.7 定稿位姿表与完整操作序列（实测 TF 基准）

冻结关节位姿（rad，臂关节名依次为 `robot01_arm_shoulder_pan_joint` … `wrist_3_joint`）：

| 名称 | 关节角 | 说明 |
|---|---|---|
| Q_pre | `[-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047]` | 待抓取/越障抬高位，yaw=-90° |
| Q_grasp | `[-0.2047, 1.085, -1.5708, -1.085, -1.5708, -0.2047]` | 抓取位，实测 tool0 `[1.039,-0.001,0.173]` / `(-180,0,-90)°` |
| Q_place_hover | `[0.2167, -2.1204, -1.7669, -0.8251, 1.5708, -1.3541]` | **安全悬停位**，tool0 z≈0.463，箱底距斗底 +21 mm，放置用此位 |
| Q_place | `[0.2167, -2.1572, -1.7937, -0.7614, 1.5708, -1.3541]` | 贴底极限位，tool0 z≈0.437，箱底低于斗底 5 mm，禁直接下发 |
| Q_up | `[0.217, -1.912, -1.615, -1.186, 1.571, -1.354]` | 放置后垂直撤离位，tool0 z≈0.620 |

夹爪：`[0.0,0.0]` 全张开（净开口 120 mm）；`[0.0105,0.0105]` 接触微预紧（净开口 99 mm，1 mm 预紧）；`[0.02,0.02]` 过驱动闭合位，禁用于开爪。

标准序列（world 重启后从空手开始，完整 `ros2 action send_goal` 命令见对话记录，轨迹时长臂 4~5 s / 夹爪 2~3 s）：

```text
0. 核对 attach/detach 服务、3 个控制器 active、AMR 未翻倒
1. 空手 Q_grasp → tf2_echo 核对 (-180,0,-90)° 与 [1.039,-0.001,0.173]
2. Q_pre + 张爪 [0.0,0.0]
3. spawn_cargo.launch.py color:=red box_id:=cargo_red_01 x:=1.031 y:=-0.001 surface_z:=0.0 yaw:=0.0
   （x = 1.039 + odom_x；odom 变化时按此重算）
4. Q_grasp → 闭爪 [0.0105,0.0105]/3s → gz model -m cargo_red_01 -p 连续两次 z≈0.05 不跳动
5. /gazebo_ros2_link_attacher/attach（四元组见 §9.4）→ ok=True
6. Q_pre 抬升 → gz model 确认箱 z 明显 >0.05（抓取独立判据）
7. Q_place_hover（5s，箱底距斗底 +21 mm，不要下探到 Q_place）
8. /detach（同四元组同顺序）→ 箱自由落体 21 mm 落斗底 → 开爪 [0.0,0.0]/2s → Q_up → Q_pre
9. gz model -m cargo_red_01 -p 验收箱子静止在车斗内

**已废止的旧参数（禁止再使用，均来自历史试错版本）**：

| 废止项 | 旧值 | 废止原因 |
|---|---|---|
| Q_pre / Q_grasp 第 6 位 | `0.0` | yaw=-101.728°，下探碰箱侧；实测确认改为 `-0.2047`（yaw=-90°） |
| 红箱 spawn yaw | `-1.775` | 将就旧夹爪偏角；对齐后改 `0.0`，箱子与车斗边平行 |
| 放置目标及补下行位 | `[...,-2.1572,-1.7937,-0.7614,...]`、`[...,-2.1875,-1.8002,-0.7247,...]`、`[...,-2.2243,-1.8055,-0.6825,...]` | 箱底分别低于斗底 5 / 22 / 42 mm，刚性 attach 下压翻 AMR；改用 `Q_place_hover` + 自由落体 |
| 闭爪 / 开爪目标 | `[0.02,0.02]` | 闭爪 20 mm 过驱动挤出箱体；开爪应为 `[0.0,0.0]` |
| TF 回显命令 | `tf2_tools echo`、frame 放 `--ros-args` 后 | 分别报 `No executable found` / `UnknownROSArgsError` |

```



