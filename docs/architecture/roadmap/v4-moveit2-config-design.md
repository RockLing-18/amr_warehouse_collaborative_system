# V4 P3：`amr_moveit_config` 配置与 named pose 设计

> 文档状态：**Implemented（离线就绪，配置包已创建；未在 ROS 环境实测；凡标「待实测」的数值不得当冻结值使用）**
> 编制日期：2026-12-28；实现日期：2026-12-28
> 依据：`v4-arm-simulation-design.md` §8.1–§8.3 与 §17 P3 验收、ADR-0005 §3.0/§3.0.1、`v4-observe-before-grasp-design.md`（R1–R5、§6、§9）、`v4-grasp-place-lessons.md`（§2、§3、§5）、`v4-open-issues-decision-matrix.md`（B2/B3/C1/C2/C3）。
> 冲突原则（所有者明确）：**有矛盾按最新验证结果与最新需求为准**。本文与设计文档 §8.3（旧版 named pose 清单）有 4 处口径差异，逐条列在 §5.3。

---

## 0. 一页速览

- **新包**：`robot_ws/src/amr_moveit_config/`，数据型 `ament_cmake` 包（SRDF / kinematics / ompl / pilz / moveit_controllers 模板 + Python launch），**不自带 URDF、不自带驱动**。
- **机器人描述单一来源**：move_group 的 `robot_description` 由 `amr_description/urdf/amr.urdf.xacro` 用与 `spawn_amr.launch.py` 完全相同的参数展开（带 `robot01_` 前缀与几何参数），不复制第二份 URDF。
- **按 `robot_id` 渲染**：配置模板里写 `<robot_prefix>` 占位符（先例：`start_nav2.py` 的 `nav2_params.yaml` 模板），`move_group.launch.py` 启动时替换为 `robot01_` 并写到 `/tmp/amr_moveit_{robot_id}/`，`move_group` 跑在 `/robot01` 命名空间。
- **执行链**：MoveIt → `moveit_simple_controller_manager` → 现有 `amr_arm_trajectory_controller`（JTC）。**控制器由 `spawn_amr.launch.py` 激活，MoveIt 只当客户端，`moveit_manage_controllers: false`**。夹爪**不进 MoveIt 执行链**（保留 `gripper_contact_guard.py` 的抢占权）。
- **named pose 只收编「有实测背书 / 有明确几何约束」的位姿**：`home`（实测 `Q_pre`）、`grasp`（实测 `Q_grasp`）、`place_release_ref`（推导、待实测）、`place_retreat`（实测 `Q_up`）、`idle_over_platform`（新增，待 IK）、`observe_dest`（P4 预留，不填值）。**`place` / `place_hover` / `stow` / `unstow` 作为固定关节角一律不进 SRDF**（理由见 §5）。
- **规划管线**：OMPL `RRTConnect` 作转移默认；Pilz `PTP`/`LIN` 作竖直下降/抬升与微调；时间参数化 TOTG（需补加速度限位）。
- **P3 闸门**：G0 环境 → G1 move_group 拉起且场景含整机 → G2 `home` 规划执行到位 → G3 全部 named pose 到位 + TF 复验 → G4 负测试（挡边/激光支架应被拒）→ G5 满载 6 箱 + 激光支架回转扫掠（联动「B · 6 箱满载扫掠清单」）。
- **一个必须先纠正的事实**：`Q_pre` 的 `tool0` 在 `(1.016, 0.004, 0.616)`，位于**车头外侧取货点上方**，不在载货平台投影内（平台 `x ∈ [-0.470, 0.285]`）。ADR/SRS 写的「`IDLE_OVER_PLATFORM` 默认沿用 `Q_pre`」只满足了「夹爪高于箱顶」，**没有满足 R2「空闲时臂在载货平台上方」**。P3 必须新增 `idle_over_platform`（§5.2，TBD-054），`Q_pre` 专职 `home`。

---

## 1. 现状盘点（P3 开工前）

| 项 | 现状 | 可信度 | 对 P3 的影响 |
|---|---|---|---|
| URDF / xacro | `amr_description/urdf/amr.urdf.xacro`，`prefix:=robot01_ namespace:=robot01` 展开；UR 链二级前缀 `${prefix}arm_` | 已实现 | MoveIt 必须用同一份展开，不能另写 URDF |
| UR 关节/连杆名 | 关节 `${prefix}arm_shoulder_pan_joint` … `${prefix}arm_wrist_3_joint`，夹爪 `${prefix}arm_finger_left_joint` / `${prefix}arm_finger_right_joint`；连杆 `${prefix}arm_base_link` … `${prefix}arm_tool0`、`${prefix}arm_gripper_base_link`、`${prefix}arm_finger_*_link` | 已实现（TF 实测 `robot01_arm_tool0`） | SRDF 模板直接按此命名 |
| 车体连杆 | `${prefix}base_footprint`（URDF 根）、`${prefix}base_link`、`${prefix}cargo_platform_link`（含 10 cm 挡边碰撞体）、`${prefix}laser_link`、`${prefix}imu_link`、`${prefix}ballast_link`、轮/脚轮 link | 已实现 | **都在同一 URDF 里**，MoveIt 会自动把它们当机器人自身碰撞体（§7.3） |
| 控制器 | `amr_arm_trajectory_controller`（6 关节 JTC）、`amr_gripper_trajectory_controller`（2 指 JTC），由 `spawn_amr.launch.py` 的 `spawner` 激活，参数文件 `/tmp/{robot_id}_controller.yaml` | 已实现 | MoveIt 以 `FollowJointTrajectory` 客户端接入，不重新 spawn |
| 夹爪保护 | `gripper_contact_guard.py`：订阅 `controller_state`，判定夹到货即向 `follow_joint_trajectory` 发抢占目标 | 已实现 | 夹爪不能走 MoveIt 轨迹（会被抢占而报执行失败） |
| TF / 状态 | `/robot01/tf`、`/robot01/tf_static`（`robot_state_publisher` 的 `('/tf','tf')` 重映射）；`/robot01/joint_states` | 已实现 | move_group 必须 remap 后才能拿到本机状态 |
| MoveIt2 / Pilz | **默认已装（2026-12-28 所有者指示：本轮不实测环境，缺则按 §6 G0 命令安装）** | 假设已装 | 真机首次启动前按 §6 G0 核对；缺包按安装命令补装 |
| `amr_moveit_config` | **已创建**：`robot_ws/src/amr_moveit_config/`（SRDF 模板 + 5 个 config + `move_group.launch.py`），离线语法/结构校验通过 | 已实现，未实测 | 按 §5.4 启动；G1~G5 待 ROS 环境执行 |

---

## 2. 设计决策（逐项方案对比）

### D1 包形态：新建 `amr_moveit_config`，只「借鉴」不「复用 launch」

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **D1-1（推荐）** | 新建 `amr_moveit_config`：SRDF / kinematics / ompl / pilz / moveit_controllers 模板 + `move_group.launch.py`；URDF 用 `amr_description` 的整机 xacro | 与 `spawn_amr` / `start_nav2` 的「模板 + 按 robot_id 生成」先例一致；整机（底盘 + 平台 + 激光 + 臂 + 夹爪）在同一模型内，自碰撞天然覆盖 | 要自己写渲染与 wiring；SRDF 的 `disable_collisions` 白名单需生成一次 |
| D1-2 | 直接复用官方 `ur_moveit_config` 的 launch | 省事 | 它的 launch 面向「单 UR + UR driver」，自带 `ur.urdf.xacro` 描述、无 AMR 前缀、无车斗/激光，且会拉起 `ur_robot_driver` 与现有 `gazebo_ros2_control` 冲突 | 不可行 |
| D1-3 | 塞进 `amr_description` | 少一个包 | 描述包与规划配置职责混淆；`amr_description` 已被 V4 多处引用，改动面大 | 不推荐 |

**推荐 D1-1。** 官方 `ur_moveit_config` 只作为字段写法参考（`kinematics.yaml`、`ompl_planning.yaml` 结构）。

### D2 机器人描述的来源：同一份 xacro、同样的参数展开

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **D2-1（推荐）** | `move_group.launch.py` 用与 `spawn_amr.launch.py` 相同的 `Command(['xacro ', model, ' prefix:=… namespace:=…', 全部几何参数])` 生成 `robot_description` 传给 `move_group`（参数复用 `amr_description` 的 `amr_v1.yaml` 读取逻辑） | 与仿真完全同源；不依赖 `spawn_amr` 与 move_group 的启动顺序；几何改动只改一处 | launch 里要维护一份参数注入列表（与 spawn 相同），把「读 spec → 拼 xacro 参数」抽成公共函数可避免漂移（可放 `amr_description` 的 python 模块，P3 实现时定） |
| D2-2 | 从 `/robot01/robot_description` 参数服务读取已发布的 URDF | 不重复展开 | move_group 需要 `robot_description` 作为自身参数，跨节点取参要额外桥接；时序耦合 |
| D2-3 | 复制一份静态 URDF 进 `amr_moveit_config` | launch 最简单 | 两份 URDF 必然漂移，违反「单一来源」 | 禁止 |

### D3 按 `robot_id` 渲染与命名空间 wiring

沿用 `start_nav2.py` 模板替换（`<robot_prefix>` → `robot01_`、`<robot_namespace>` → `robot01`），生成到 `/tmp/amr_moveit_{robot_id}/`（与 `/tmp/{robot_id}_controller.yaml`、`/tmp/amr_nav2_params_{robot_id}.yaml` 同一惯例）。

| 接口 | move_group 侧配置 | 说明 |
|---|---|---|
| 节点命名空间 | `namespace=robot_id` → 节点 `/robot01/move_group` | 与控制器同 ns |
| 规划 action | `/robot01/move_action`（`moveit_msgs/action/MoveGroup`） | 实现者以 `ros2 action list` 实测节点实际暴露名为准 |
| TF | `remappings=[('/tf','/robot01/tf'),('/tf_static','/robot01/tf_static')]` | ROS2 的 tf2 订阅绝对名 `/tf`，**必须重映射**，否则拿不到本机 TF |
| joint_states | `remappings=[('/joint_states','/robot01/joint_states')]` | 控制器/ broadcaster 在 ns 内发布相对名 `joint_states` → 实际 `/robot01/joint_states` |
| 时钟 | `use_sim_time: true` | 与 Gazebo 一致；`allowed_planning_time` 等按仿真钟计 |
| 控制器 action | `moveit_controllers.yaml` 中 `action_ns: follow_joint_trajectory`（相对 move_group 的 ns → `/robot01/amr_arm_trajectory_controller/follow_joint_trajectory`） | 以实际解析结果核对 |

**注意**：UR 链已是二级前缀 `${prefix}arm_`，模板占位符只替换一层 `<robot_prefix>` → `robot01_`，**不得再叠一层 `robot01_`**（设计文档 §8.3 已提醒）。

### D4 SRDF 内容

```xml
<robot name="amr">
  <group name="arm">
    <chain base_link="<robot_prefix>arm_base_link" tip_link="<robot_prefix>arm_tool0"/>
  </group>
  <group name="gripper">
    <link name="<robot_prefix>arm_gripper_base_link"/>
    <link name="<robot_prefix>arm_finger_left_link"/>
    <link name="<robot_prefix>arm_finger_right_link"/>
    <joint name="<robot_prefix>arm_finger_left_joint"/>
    <joint name="<robot_prefix>arm_finger_right_joint"/>
  </group>
  <!-- arm 的 group_state 见 §5；gripper 只定义开/合两个状态 -->
  <group_state name="open" group="gripper">
    <joint name="<robot_prefix>arm_finger_left_joint" value="0.0"/>
    <joint name="<robot_prefix>arm_finger_right_joint" value="0.0"/>
  </group_state>
  <group_state name="closed" group="gripper">
    <joint name="<robot_prefix>arm_finger_left_joint" value="0.0105"/>
    <joint name="<robot_prefix>arm_finger_right_joint" value="0.0105"/>
  </group_state>
  <disable_collisions link1="..." link2="..." reason="..."/>
  ...
</robot>
```

| 要点 | 决策 | 理由 |
|---|---|---|
| `arm` 链端点 | `arm_base_link` → `arm_tool0` | `arm_base_link` 是 UR 自身基座系（与 `arm_mount_link` 固定相连，等价）；`tool0` 是实测位姿表与夹爪挂载的基准 |
| `gripper` 组状态 | `open [0,0]`、`closed [0.0105,0.0105]` | 与实测闭爪接触位一致；**不写 `0.02`**（`stroke=0.02` 是过驱动位，会弹跳，lessons §3.2） |
| virtual joint | **不设** `world` 虚拟关节 | 底盘会移动、move_group 按机内系规划；规划根系 = URDF 根 `${prefix}base_footprint`（以 `check_urdf` 输出为准） |
| `disable_collisions` 白名单 | 用 `moveit_setup_assistant` 对 `robot01_` 展开后的整机 URDF 生成一次 `default.srdf`，把 `robot01_` 文本回填为 `<robot_prefix>` 占位后入模板 | 手写 100+ 对不现实；白名单必须覆盖相邻对（`reason="Adjacent"`）与永不接触对（`reason="Never"`），否则会大量自碰撞误报（TBD-056） |
| end_effector | 可选：`<end_effector name="gripper_eef" parent_link="<robot_prefix>arm_tool0" group="gripper"/>` | P3 不需要 grasp frame 时才不加；加了不影响执行 |

### D5 关节限位与规划空间：保留官方 ±360°，不提前收紧

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **D5-1（推荐）** | SRDF 不改限位，沿用 `ur_description` 的 `joint_limits.yaml`（六关节 ±2π）；`joint_limits.yaml` 只补 MoveIt 侧的速度/加速度缩放与加速度限位 | 不人为切碎规划空间；`Q_pre`/`Q_grasp`/`Q_place*` 全在范围内；§4.4 的 M_tilt 裁剪等 P0 扫掠数据回来再做 | 规划器可绕远路、可给出接近 ±2π 的姿态 |
| D5-2 | 按官方 `ur_moveit_config` 习惯把 `elbow_joint` 收到 ±π | 规划空间连续、少跨边界 | 可能裁掉合法构型；本项目实测位姿 `q3≈±1.57` 虽在内，但无收益 |
| D5-3 | 立即按 §4.4 倾覆力矩收紧肩/肘 | 理论上更安全 | 判据尚未扫参冻结，现在收紧等于拍脑袋 |

**推荐 D5-1。** 跨 ±π 的处理方式：MoveIt2 在关节空间用当前关节值为 `start_state`、目标在区间内做单区间规划，不靠 `continuous`；180° 级回转是否产生碰撞由 G5 扫掠验收（TBD-047）。收紧与否留作 TBD-047 的后续动作，并在 G5 记录。

### D6 规划管线：OMPL 做转移、Pilz 做竖直段

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **D6-1（推荐）** | 双管线：`ompl_interface/OMPLPlanner`（默认 `RRTConnect`，无目标约束的转移）+ `pilz_industrial_motion_planner`（`PTP` 关节空间直线、`LIN` 笛卡尔直线，用于 `grasp` 的竖直下降/抬起、释放悬停段与 ≤3 次微调） | 转移段要绕障碍 → 采样法；下降/抬升要「竖直」→ 笛卡尔直线，这是 runbook 实测时序的规划版；Pilz 现成实现，不用自写 | 需多装一个 planner 包（apt 名以 `ros2 pkg list \| grep pilz` 核对）；`LIN` 失败率高于采样法，要保留回退 `PTP` |
| D6-2 | 只用 OMPL | 依赖少 | 关节空间轨迹不是直线，下降段末端速度/轨迹形状不可控，容易重演「斜着扫碰挡边」 |
| D6-3 | 只用 `compute_cartesian_path` 自写 | 不装 Pilz | 要自己处理 IK 失败与时间参数化，重复造轮子 |

时间参数化：Humble 在 `ompl_planning.yaml` 的 `response_adapters` 里带 `default_planning_response_adapters/AddTimeOptimalParameterization`（TOTG；注意不是 `request_adapters`，也不是 `default_planner_request_adapters/...`）。**TOTG 需要加速度限位**：若 URDF/UR 官方 yaml 未提供 `max_acceleration`，必须在自己模板的 `joint_limits.yaml` 里写 `has_acceleration_limits: true` + `max_acceleration`（建议初值 5 rad/s²，待实测调），否则等于「无限加速度 → 瞬时起停」（TBD-055）。

速度缩放约定（`max_velocity_scaling_factor`，相对 UR 官方限速）：
- 转移段（含 180° 回转）：`0.3`；
- `grasp` 下降 / 抬升 / 释放悬停最后一段：`0.1`（对应 runbook 的「时长加长到 ~10 s」，**用缩放而不是把目标高度改低**；lessons §3.3 调参纪律：一次只改一个变量）。

### D7 执行链：arm 走 MoveIt，gripper 不走

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **D7-1（推荐）** | `moveit_controllers.yaml` 只登记 `amr_arm_trajectory_controller`（`FollowJointTrajectory`，`default: true`）；`moveit_manage_controllers: false`；夹爪合/开仍由 `amr_manipulation`（P5）直发 `amr_gripper_trajectory_controller`，受 `gripper_contact_guard.py` 保护 | arm 有完整规划（主诉求）；夹爪保留「接触立刻抢占停住」语义，不会因抢占被 MoveIt 判执行失败；夹爪 `closed` 只是 SRDF 里的状态参考，不参与执行 | arm 与 gripper 两条执行路径，要在 `amr_manipulation` 里统一封装 |
| D7-2 | arm + gripper 都走 MoveIt simple controller manager | 统一 | `gripper_contact_guard` 抢占后 MoveIt 收到 `GOAL_ABORTED`/结果不一致；且闭爪要「3 s + 位置到位 + attach」的复合判据，MoveIt 动作不适合 |
| D7-3 | 不接 MoveIt，继续直发 JTC（当前 runbook 做法） | 已跑通 | 违背 TBD-030「直接上 MoveIt2」；无避障、无可变目标位姿 |

`moveit_controllers.yaml` 形状（示意，joint 名由 `<robot_prefix>` 模板生成）：

```yaml
moveit_controller_manager: moveit_simple_controller_manager/MoveItSimpleControllerManager
moveit_simple_controller_manager:
  controller_names:
    - amr_arm_trajectory_controller
  amr_arm_trajectory_controller:
    type: FollowJointTrajectory
    action_ns: follow_joint_trajectory
    default: true
    joints:
      - <robot_prefix>arm_shoulder_pan_joint
      - <robot_prefix>arm_shoulder_lift_joint
      - <robot_prefix>arm_elbow_joint
      - <robot_prefix>arm_wrist_1_joint
      - <robot_prefix>arm_wrist_2_joint
      - <robot_prefix>arm_wrist_3_joint
```

**JTC 侧核对项（不改控制器类型，只核对参数）**：
- `joints` 顺序与 `amr_arm_trajectory_controller` 生成的一致（`shoulder_pan → … → wrist_3`）；
- `goal_time` 给 ≥ 0.5 s 容差，否则仿真重力下垂导致末端误差可能让 JTC 在终点 `ABORTED`，MoveIt 侧误判执行失败（TBD-055，待实测确认 JTC 默认值）；
- `state_publish_rate: 50` 已有（夹爪保护依赖），arm 不需要改。
- **单客户端约束**：同一个 `follow_joint_trajectory` action 同时只能有一个活跃 goal。P3 起 arm 手动联调改由 MoveIt 下发（RViz 面板或 `move_action`）；直发 JTC 的 runbook 命令（`v4-grasp-place-runbook.md` Step 4~13）降为「MoveIt 未起 / 回归对照」的调试档，两者不能同时操作。

### D8 规划场景与碰撞对象

| 对象 | 来源 | 进 MoveIt 的方式 | 说明 |
|---|---|---|---|
| 车体、轮子、脚轮、配重、车斗底板与挡边、臂安装座、激光、IMU、UR 链、夹爪、腕相机 | `amr.urdf.xacro` 同一份展开 | **自动**（MoveIt 对 URDF 全部 link 做自碰撞检查，靠 SRDF 白名单去除合法的相邻/永不接触对） | 所以「planning scene 含平台挡边与激光支架」不必额外 add；G1/G4 就是验这一点 |
| 斗内货箱（0~6 箱） | 占用快照 / 槽位坐标（C3-1：`X∈{-0.18,-0.03}, Y∈{-0.20,0,+0.20}`，`base_footprint` 系） | `ApplyPlanningScene` 加 0.10 m 立方 `CollisionObject`（`header.frame_id = robot01_base_footprint`） | 空爪往平台上方回转/抓取时避免扫到已放箱；P5 由 `amr_manipulation` 按占用表维护 |
| 车外货架 | `stations.yaml` / 货架几何（**尚缺**，TBD-057） | 停稳后用 `base_link` 相对坐标加为 `CollisionObject` | 只在本 WORK 点工作期间有效；导航后场景按新停位重建 |
| 带箱规划时的货箱 | attach 后箱子随 `finger_left_link` 走 | `AttachedCollisionObject`（attach 到 `<robot_prefix>arm_finger_left_link`，shape 为 0.10 m 立方，位置按夹持实测 `grip_offset`） | 不带 attached object 时 MoveIt 会认为夹爪之间是空的，可能规划出「箱体穿过挡边/货架」的轨迹（P5 用） |
| 外部障碍（其他 AMR 等） | 本场景不做（Q5 时空互斥假设） | 不加 | 记录为设计边界 |

场景生命周期：**只在停稳互锁之后建立/刷新、机械臂规划前检查**；导航中不维护（底盘移动后 `base_link` 系障碍全部作废）。

### D9 安全过滤预留（P3 不做，接口留位）

§4.4 的 `M_tilt`/支撑多边形裁剪计划以 `amr_safety/trajectory_safety_filter`（planning request adapter 或前置过滤节点）接入。P3 只保证：规划请求都经 MoveIt `move_action`，未来可在 `request_adapters` 或 move_group 前置挂过滤；**不在 P3 里写任何倾覆力矩硬编码**（判据未冻结）。

### D10 构建与启动接线

- 包类型：`ament_cmake`，仅 `install(DIRECTORY config launch srdf DESTINATION share/${PROJECT_NAME})`；Python launch 文件无需编译。
- `package.xml` 运行依赖：`moveit_ros_move_group`、`moveit_simple_controller_manager`、`moveit_kinematics`、`moveit_planners_ompl`、Pilz planner 包（名待核对）、`xacro`、`amr_description`。
- **启动顺序**：`spawn_amr.launch.py`（起模型 + 激活控制器）→ 再起 `move_group.launch.py robot_id:=robot01`。P3 接受「单独终端手动起」，不强行挂进 spawn 事件链；`move_group` 未起不影响原有 Q_pre→Q_grasp 调试。
- 环境前置：`sudo apt install ros-humble-moveit`（未装时）；装完 `ros2 pkg list | grep -E "moveit|pilz"` 确认 `moveit_ros_move_group`、`moveit_planners_ompl`、`moveit_simple_controller_manager`、Pilz 均在。

---

## 3. 目标包结构与文件清单

```text
robot_ws/src/amr_moveit_config/
├── CMakeLists.txt
├── package.xml
├── srdf/
│   └── amr.srdf.template         # 纯文本模板（<robot_prefix> 占位），含 arm/gripper 组、named poses、临时 disable_collisions
├── config/
│   ├── kinematics.yaml           # arm: KDL；gripper: 不需要（无 IK 需求，仅组状态）
│   ├── joint_limits.yaml         # 缩放默认值 + 加速度限位（TOTG/Pilz 用）+ Pilz cartesian_limits
│   ├── ompl_planning.yaml        # RRTConnect 默认 + response_adapters 含 TOTG
│   ├── pilz_planning.yaml        # CommandPlanner + PTP/LIN capabilities
│   └── moveit_controllers.yaml   # 仅 arm JTC
└── launch/
    └── move_group.launch.py      # 读 amr_v1.yaml → 渲染模板到 /tmp/amr_moveit_{robot_id}/ → 起 move_group
```

> 扩展名说明：SRDF 是 `<robot_prefix>` 字符串替换的**纯文本模板**、不经过 xacro 执行（`<` 在 XML 属性中不合法），故用 `.template` 而非 §3 初稿的 `.xacro`。

| 文件 | 静态/渲染 | 内容要点 |
|---|---|---|
| `amr.srdf.template` | 渲染 | D4 + §5.2 named pose 表；`disable_collisions` 现为 33 对临时白名单（TBD-056），须 setup assistant 生成后回填 |
| `kinematics.yaml` | 渲染（组名不随 robot_id 变，可静态，joint/link 名不含在 KDL 配置里） | `arm: {kinematics_solver: kdl_kinematics_plugin/KDLKinematicsPlugin, kinematics_solver_search_resolution: 0.005, kinematics_solver_timeout: 0.05}`；如需解析解可换 `ur_kinematics` 插件（可选，P3 不做） |
| `joint_limits.yaml` | 渲染（joint 名带前缀） | `robot_description_planning` 下含 `default_velocity_scaling_factor: 0.3`、`default_acceleration_scaling_factor: 0.3`；逐关节 `has_acceleration_limits: true`、`max_acceleration: 5.0`；`cartesian_limits`（Pilz LIN 读取） |
| `ompl_planning.yaml` | 静态（group 名 `arm` 不含前缀） | `planning_plugins: [ompl_interface/OMPLPlanner]`；`arm.default_planner_config: RRTConnect`；`longest_valid_segment_fraction: 0.005`；`response_adapters` 含 `AddTimeOptimalParameterization`（TOTG） |
| `pilz_planning.yaml` | 静态 | `planning_plugins: [pilz_industrial_motion_planner/CommandPlanner]`；`default_planner_config: PTP`；`MoveGroupSequenceAction/Service` capabilities（Humble 插件名，非 ROS1 的 `PlannerDispatcher`） |
| `move_group.launch.py` | — | ① 读 `amr_description/config/amr_v1.yaml`；② 与 `spawn_amr.launch.py` 同参展开 xacro 得 `robot_description`；③ 渲染 `/tmp/amr_moveit_{robot_id}/`；④ 组 move_group 参数（`robot_description`、`robot_description_semantic`、`robot_description_kinematics`、`robot_description_planning`、`moveit_controllers`、`planning_pipelines`、`use_sim_time`、`moveit_manage_controllers:false`）；⑤ `namespace=robot_id` + 3 条 remapping |

**move_group 关键参数（示意）**：

```yaml
robot_description: <同一份展开>
robot_description_semantic: <渲染后的 amr.srdf.xacro>
robot_description_kinematics: <kinematics.yaml>
robot_description_planning: <joint_limits.yaml + pilz_planning.yaml>
moveit_controllers: <moveit_controllers.yaml>
planning_pipelines:
  pipeline_names: ["ompl", "pilz_industrial_motion_planner"]
ompl: <ompl_planning.yaml>
pilz_industrial_motion_planner: <pilz_planning.yaml>
use_sim_time: true
moveit_manage_controllers: false
```

---

## 4. 实现者检查清单

1. `robot01_` 只替换一层 `<robot_prefix>`，不出现 `robot01_robot01_` 或 `robot01_arm_robot01_`。
2. SRDF 里 `arm` 链端点、gripper 关节/link 名与 `xacro amr.urdf.xacro prefix:=robot01_` 展开结果逐字一致（可用 `check_urdf` / `grep` 对拍）。
3. 不设 `world` virtual joint；规划根系是 `${prefix}base_footprint`。
4. `moveit_manage_controllers: false`；不要用 `spawner` 在 move_group launch 里重复起控制器。
5. `/tf`、`/tf_static`、`/joint_states` 三条 remap 必须写；否则 TF/状态拿不到会表现为「current state unknown」。
6. named pose 里**不得出现**贴合位 `[0.2167,-2.1572,-1.7937,-0.7614,1.5708,-1.3541]`、压低补偿位 `-2.1875/-1.8002/-0.7247`、`-2.2243/-1.8055/-0.6825`、`Q_place_hover`（+21 mm）、夹爪 `[0.02,0.02]`。
7. `gripper` 组不进 `moveit_controllers.yaml`。

---

## 5. named pose 治理（核心）

### 5.1 命名分层（先消除歧义）

| 层 | 词 | 含义 | 出处 |
|---|---|---|---|
| 任务层 | `STOW` / `UNSTOW` | 车外货架 ↔ 车斗 的搬运任务类型 | observe-before-grasp design Q1 |
| 关节 named pose | `home` / `grasp` / … | SRDF `group_state`，一组 6 关节角 | 本文 §5.2 |
| MoveIt 语义 | `goal_constraints[].name` | 下发时引用 named pose 名 | MoveIt |

**结论**：旧版设计文档 §8.3 的关节位 `stow`（槽位上方）/`unstow` **取消该命名**——它和任务层 `STOW`/`UNSTOW` 撞名，且 R2 已把空闲位放到平台上、两场景均只需 1 次导航（observe-before-grasp §2），收臂位不再是必选项。若 G5 扫掠不通过，再新增收臂位并命名 `transit`（避免用 `stow`）。

### 5.2 冻结的表（arms；单位 rad）

| named pose | 关节角 | 状态 / 来源 | 语义与用途 | tool0 复核 |
|---|---|---|---|---|
| `home` | `[-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047]` | **实测**（`Q_pre`，lessons §5） | 车外取货预位 / 抓后抬升越障位 / 夹爪全开时的外部安全位；等效原 `pre_grasp`、`retreat`，**不另设别名** | `(1.0157, 0.0042, 0.6160)`，z 轴朝下，yaw = −90° |
| `grasp` | `[-0.2052, -0.0754, 0.6862, 0.9600, 1.5708, 2.9364]` | **离线候选 D（SRDF 已写入，待 G1 `check_collisions` + Gazebo 实抓复验，TBD-058）**；原实测 `Q_grasp=[-0.2047, 1.085, -1.5708, -1.085, -1.5708, -0.2047]` 与激光干涉 ~45 mm，**禁止作为规划目标** | 车外货架面取货位（0.10 m 箱贴地、箱 z=0.05）；与实测 `Q_grasp` 同 tool0 目标位姿、同夹爪朝向，对激光静态净空 +437 mm | `(1.039, -0.001, 0.173)`，RPY `(-180, 0, -90)°` |
| `place_release_ref` | `[0.2168, -2.0787, -1.7365, -0.8973, 1.5709, -1.3541]` | **推导、待实测**（lessons §3.1，`z_tool0≈0.494`，`Δ_safe≈+52 mm`） | 只作 **IK 种子 + 回归基准**；运行期释放位必须由公式 `z_tool0 = z_tray_top + grip_offset + Δ_safe` 求 IK，**禁止把它当固定释放目标下发** | 箱底 `z ≈ 0.321`，相对斗底 +52 mm（待实测确认不跳动） |
| `place_retreat` | `[0.217, -1.912, -1.615, -1.186, 1.571, -1.354]` | **实测**（`Q_up`） | 释放后垂直抬升撤离位（`z_tool0≈0.620`，箱底 +178 mm） | 实测安全 |
| `idle_over_platform` | `[0.2876, -1.5661, -2.0264, -1.1199, 1.5708, -1.2832]` | **离线 IK 候选（SRDF 已写入，待 G3 五条约束复核后冻结，TBD-054）** | 满足 R2「空闲/导航时臂在载货平台上方」；单次导航后等待时的默认位 | `tool0=(-0.09, 0, 0.62)`（约束 `x∈[-0.25,-0.09], y=0, z≥0.55`），指尖最低 0.475 m ≥ 0.471，净空 80.8 mm |
| `observe_dest` | **不填值（TBD-049/052）** | P4 预留名 | 抓前空爪观察目标平台的观察位；车斗与逐 WORK 点货架可见性未验，P4 实测后按 `observe_<target>` 命名或收编 | — |

**`idle_over_platform` 的硬约束（P3 冻结前必须逐条校核）**：
1. 水平投影在车斗内：`x ∈ [-0.25, -0.09]`、`y ∈ [-0.20, 0.20]`（推荐居中 `(-0.09, 0)` 正上方，偏离臂基座最近，回转半径最短）；
2. `tool0` z 轴朝下；空爪指尖最低点 = `z_tool0 − 0.145`（指尖长实测）**≥ 0.471 m**，即相对满载箱顶 0.368 留 ≥ 100 mm（沿用 observe design §6 的净空口径）；
3. 从 `home` 到 `idle_over_platform` 的回转（约 180°）须无碰撞（G4/G5 验）；
4. 过渡：`home` ↔ `idle_over_platform` 用 OMPL 转移，经过顶区时收臂；若扫掠不通过，按 §5.1 引入 `transit`，不靠硬抬 `arm_z` 绕过去（要改几何须回 ADR）。
5. 冻结后**才**更新 observe design §6 / ADR §3.0.1 的「`IDLE_OVER_PLATFORM` 默认 `Q_pre`」表述（见 §8 的待同步项）。

### 5.3 不进 SRDF 的旧名字及与设计文档 §8.3 的偏差

| 旧名（§8.3） | 处置 | 理由 |
|---|---|---|
| `pre_grasp` | 合并进 `home`（同值） | 同一组关节角不维护两份常量，避免漂移 |
| `grasp` | 保留 | 实测 |
| `place` | **取消固定关节角** | ① 释放高度必须由公式 + IK 求（lessons §3.1），不是设备常量；② 6 个槽位 + `MICRO_ADJUST` ≤3 次带箱位姿闭环，目标位姿运行期可变；③ 固定 `place` 角极易被误用成「贴合下压目标」，是 12-25 两次翻车事故的复发点 |
| `stow`（槽位上方） | **改名 `place_release_ref`**，且只作 IK 种子 | 避免与任务层 `STOW` 撞名；只保留语义「释放参考悬停位」 |
| `unstow` | **删除** | 原义是「平台→末端」逆转挂的关节位；新流程里 `GRASP_FROM_TRAY` 的取箱位由槽位坐标 + IK 求，不是一个固定关节位 |
| `home` | 保留 | 实测 `Q_pre` |
| （新增）`idle_over_platform` | 新增，待 IK（TBD-054） | 落实 R2；`Q_pre` 几何上不在平台上方（§0 末条） |

### 5.4 手动下发命令（P3 闸门用；不写脚本）

```bash
# 终端 A：先起仿真（已含 spawn_amr 激活控制器）
# 终端 B：起 move_group
source /opt/ros/humble/setup.bash
source <robot_ws>/install/setup.bash
ros2 launch amr_moveit_config move_group.launch.py robot_id:=robot01
```

```yaml
# /tmp/move_home_goal.yaml —— 字段以 ros2 interface show moveit_msgs/action/MoveGroup 现场输出为准
request:
  group_name: arm
  pipeline_id: ""
  planner_id: ""
  num_planning_attempts: 1
  allowed_planning_time: 5.0
  max_velocity_scaling_factor: 0.3
  max_acceleration_scaling_factor: 0.3
  goal_constraints:
    - name: home
planning_options:
  plan_only: false
  replan: true
```

```bash
ros2 action send_goal /robot01/move_action moveit_msgs/action/MoveGroup @/tmp/move_home_goal.yaml
# 到位独立判据（不依赖 action 返回）：
ros2 run tf2_ros tf2_echo robot01_base_footprint robot01_arm_tool0 \
  --ros-args -r /tf:=/robot01/tf -r /tf_static:=/robot01/tf_static
```

图形方式：RViz2 + MotionPlanning 面板，Fixed Frame `robot01_base_footprint`，Planning Group `arm`，Goal State 选 named pose → Plan & Execute。**P3 推荐 RViz 做演示、`move_action` 做可复现记录**，两条路径不混用。

---

## 6. P3 闸门验证计划（每关独立判据）

| 关 | 内容 | 通过判据 | 观测命令（关键） |
|---|---|---|---|
| **G0** 环境 | 装/核对 MoveIt2 与 Pilz；能 `ros2 pkg prefix moveit_ros_move_group` | 包均可解析；`ros2 interface show moveit_msgs/action/MoveGroup` 可读、字段与 §5.4 一致 | `ros2 pkg list \| grep -E "moveit\|pilz"`；**缺包时按下方安装命令** |
| **G1** 拉起 | 起 `move_group.launch.py robot_id:=robot01`（Gazebo + AMR 已起） | `/robot01/move_group` 存活；日志无 `current state unknown` / 无 TF 超时；`get_planning_scene` 返回的 `robot_model` 含 `robot01_cargo_platform_link`、`robot01_laser_link`、`robot01_arm_tool0`；URDF 与仿真 TF 一致 | `ros2 node list \| grep move_group`；`ros2 service call /robot01/get_planning_scene moveit_msgs/srv/GetPlanningScene "{components: {components: [1]}}"` |
| **G2** `home` 闭环 | 用 `move_action` 从 `grasp` 或任意当前态规划到 `home`，执行 | 规划成功（`error_code.val=1`）；`follow_joint_trajectory` 返回 `SUCCEEDED`；`tf2_echo robot01_base_footprint robot01_arm_tool0` 落到 `(1.0157±0.003, 0.004±0.003, 0.616±0.005)`、z 轴近似 `(0,0,-1)`；AMR 不跳 | 上面 §5.4 命令 |
| **G3** 全 named pose | 逐个到 `/robot01/joint_states` 读 6 关节，与表 §5.2 对比 | 每个 pose 6 关节误差 ≤ 0.01 rad（JTC 收敛后）；`grasp` 的 TF 复现 `[1.039,-0.001,0.173]` / `(-180,0,-90)°`；`idle_over_platform` 满足 §5.2 五条约束（含空爪指尖 z ≥ 0.471） | `ros2 topic echo /robot01/joint_states --once` |
| **G4** 负测试 | ① 目标故意穿过激光支架/挡边（如给一个低于挡边高度的槽位目标）② 从 `home` 直接到平台上方不收起 | 规划器拒绝或规划出绕行轨迹（不出现直穿）；`check_collisions`/执行前可看到拒绝原因 | `move_action` 返回 `error_code` 非 1；RViz 显示碰撞 |
| **G5** 满载扫掠（联动 B 项） | 车斗放满 6 箱（`X∈{-0.18,-0.03}, Y∈{-0.20,0,0.20}`，单层）+ 激光支架在位；`home → idle_over_platform` 与 `idle_over_platform → home` 各 5 次，含带箱位形（`AttachedCollisionObject`） | 10 次均规划成功、执行无碰撞；记录耗时/最大关节速度；决定 `transit` 是否需要（TBD-047） | move_group 日志 + 执行轨迹 + Gazebo 观察 |

> **2026-12-28 离线扫掠验算补充（TBD-058，影响 G2/G3 的 `grasp`）**：用已对拍 UR5e FK 做胶囊净空核算发现，实测 `Q_grasp` 及其 `home↔grasp` 关节直线段中，**上臂中心线距激光轴仅 20.3 mm（z≈0.27–0.37），按等效半径估算侵入 ≈45 mm**；Gazebo 因不做同模型自碰撞未暴露，MoveIt 会判碰撞。P3 开工须先对 `Q_grasp` 做 `check_collisions`，若确认则按扫掠清单 §5.3/§6 改抓取构型（**D 首选 +437 mm / A 近枝 +348 mm**，均经旋转对数严格校验姿态；初版 B/C 因腕部翻转 180° 已作废）或将激光横向移至 `y=±0.10 m`（+53.2 mm，保留现 `Q_grasp`）。详见 `docs/development/v4-full-load-sweep-checklist.md`。

### 6.1 环境缺失时的安装备注（2026-12-28 所有者指示：默认已装，本轮不执行 G0/G1）

在 Ubuntu 22.04 + ROS 2 Humble 上，若 `ros2 pkg list \| grep -E "moveit\|pilz"` 缺包，执行：

```bash
sudo apt update
sudo apt install -y ros-humble-moveit ros-humble-moveit-ros-move-group \
  ros-humble-moveit-planners-ompl ros-humble-pilz-industrial-motion-planner \
  ros-humble-moveit-simple-controller-manager ros-humble-moveit-kinematics \
  ros-humble-moveit-setup-assistant
source /opt/ros/humble/setup.bash
ros2 pkg list | grep -E "moveit|pilz"
```

- `ros-humble-moveit` 是元包，通常会连带装齐 `moveit_planners`（含 Pilz）；若旧版 apt 报 `ros-humble-pilz-industrial-motion-planner` 与 `ros-humble-joint-limits` 争抢 `joint_limits.hpp`（moveit2#1442），执行 `sudo apt --fix-broken install` 或按报错提示 `dpkg -i --force-overwrite` 后重试。
- `ros-humble-moveit-setup-assistant` 仅用于生成/回填 TBD-056 的 `disable_collisions` 白名单，不是运行 `move_group` 的必需项。
- 装完后仍需 `cd robot_ws && colcon build --packages-select amr_moveit_config && source install/setup.bash`，再按 §5.4 启动。

**不做的事**：P3 不调优 OMPL 参数、不做 `M_tilt` 过滤、不接 BT（P6）、不接视觉（P4）。

---

## 7. 风险与未验证项

| 编号 | 事项 | 现状 | 处置 / 判据 |
|---|---|---|---|
| **TBD-054** | `idle_over_platform` 的关节角 | 仅给了 `tool0` 目标约束（§5.2），无实测关节值；且与 ADR/SRS「默认 `Q_pre`」不一致 | P3 求 IK → 仿真验证五条约束 → 冻结后同步修正 observe design §6 / ADR §3.0.1 / SRS §8.5 的表述 |
| **TBD-055** | TOTG 加速度限位与 JTC `goal_time`/容差 | UR 官方 yaml 是否含加速度未知；JTC 默认容差未核对 | G1 前读 `ros2 param get` / 检查安装的 `ur_description/config/ur5e/joint_limits.yaml`；写入模板后 G2/G3 验证不 ABORT |
| **TBD-056** | `disable_collisions` 白名单 | 未生成；整机（含脚轮、配重、挡边、激光）link 多 | setup assistant 生成后 G4 负测试 + G1 正常位姿不报自碰撞；若误报按「Adjacent / Never」补 |
| **TBD-057** | 车外货架 `CollisionObject` 几何来源 | `stations.yaml` 只有点位，无货架几何 | P5 前补货架规格（或先用占位包围盒做 G4/G5 的负测试）；不影响 P3 G0–G3 |
| 环境 | MoveIt2 / Pilz 是否已装 | 按所有者指示默认已装，本轮未核对 | 首次进 ROS 环境按 §6.1 安装/核对命令执行 |
| TBD-058 | SRDF `grasp` 暂用离线候选 D | 已写入，未实测 | G1 `check_collisions` + Gazebo 实抓复验；若失败试候选 A 或 P2 横移激光 |
| TBD-056 | SRDF 临时白名单 33 对 | 已写入，未实测 | setup assistant 对 `robot01_` 展开整生成完整白名单后回填；严禁忽略激光-臂段 |
| 风险 | 夹爪保护抢占与 MoveIt 的单客户端约束 | 已识别 | 设计上不让夹爪走 MoveIt（D7）；arm 与 gripper 是不同控制器，互不抢占 |
| 风险 | `move_action` 的 YAML 字段与 Humble 版本差异 | 字段按 Humble 文档给出，未在本机 `ros2 interface show` 核对 | §5.4 已写「以现场输出为准」；G0 顺带核对 |

---

## 8. 后续待同步项（不在本文范围）

1. P3 实现完成、TBD-054 冻结后：更新 `v4-observe-before-grasp-design.md` §6 与 ADR-0005 §3.0.1、SRS §8.5 中「`IDLE_OVER_PLATFORM` 默认沿用 `Q_pre`」的表述（改为「`home` = `Q_pre`；`idle_over_platform` = 待冻结值」）。
2. 新 TBD-054~057 并入 SRS §9 编号边界说明 / `version-roadmap.md` 的 TBD 登记表（延续现有最大号 TBD-053）。
3. `v4-open-issues-decision-matrix.md` C1 状态可在 P3 实现后由 `Planned` 改 `Partial`/`Implemented`。
4. G5 若判定需要 `transit`，同步设计文档 §4.8.7 / TBD-047。

---

## 9. 可信度分层

- **实测确认（前序联调）**：`Q_pre` tool0 `(1.0157, 0.0042, 0.6160)`、`Q_grasp` TF `[1.039,-0.001,0.173]` / `(-180,0,-90)°`、`Q_up` tool0 z≈0.620、`Q_place_hover` +21 mm 仍导致跳动、贴合位低于斗底 5 mm、夹爪指尖长 0.145 m、斗底 z≈0.268/0.269、箱顶与挡边顶 z≈0.368、pin `[0.0105,0.0105]`、开爪 `[0,0]`、`[0,0.02]` 过驱动弹跳、`gripper_contact_guard` 抢占语义、控制器/命名空间/行动名现状。
- **推导（未实测）**：`place_release_ref`（Δ_safe≈+52 mm）、`idle_over_platform` 的约束数值（含空爪指尖 0.471 与 +103 mm 净空沿用 observe design §6 口径）、跨 ±π 行为与 Pilz LIN 可用性、TOTG 需加速度限位、`AttachedCollisionObject` 的必要性、JTC goal_time 风险。
- **未核对**：MoveIt2/Pilz 安装与 apt 包名、`move_action` 精确字段、UR 官方 `joint_limits.yaml` 是否含加速度限位、`disable_collisions` 实际列表。
