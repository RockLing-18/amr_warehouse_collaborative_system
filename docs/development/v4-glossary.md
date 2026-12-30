# V4 术语速查表（机械臂集成）

> 用途：V4 机械臂相关讨论里高频术语的大白话对照。每条回答三件事：它是什么 / 在本项目对应什么 / 最容易误解成什么。
> 读法：遇到新词先查这里，查不到直接问，不要靠猜。
> 可信度：术语定义为通用 ROS2 / Gazebo / MoveIt2 语义；「本项目」列为 2026-12-28 的实际仓库状态，未实现项标「待」。

## 0. ROS2 通信基础（先过这 7 个，后面都好懂）

| 术语 | 大白话 | 本项目例子 | 常见误解 |
|---|---|---|---|
| node 节点 | 一个在跑的进程，干一件事 | `amr_agent`、`move_group` | 不是「机器人」 |
| topic 话题 | 广播消息，发的人不管谁在听 | `/robot01/joint_states`、`/robot01/odom` | 不是点对点问答 |
| service 服务 | 一问一答，调用后等结果 | `/gazebo_ros2_link_attacher/attach` | 不是持续数据流 |
| action 动作 | 长任务：可反馈进度、可取消 | `follow_joint_trajectory` | 不是 service，它持续回 feedback |
| launch | 一条命令起多个节点 + 参数 | `spawn_amr.launch.py`、`spawn_cargo.launch.py` | 不是 `run` 的别名（`run` 只起单个可执行） |
| namespace 命名空间 | 给话题/服务加前缀，多机隔离 | `/robot01/...`、TF 重映射 `/robot01/tf` | 不是「界面上的分组」 |
| 参数 parameter | 节点启动时的配置值 | `use_sim_time`、`state_publish_rate` | 不是消息 |

## 1. 坐标与位姿

| 术语 | 大白话 | 本项目对应 |
|---|---|---|
| frame 坐标系 | 「从哪看、朝哪算」的参照物 | `base_footprint`（车底）、`arm_tool0`（手腕法兰）、`cargo_platform_link`（车斗） |
| TF | 任意两个 frame 之间的位置 + 朝向换算，实时更新 | `/robot01/tf`、`/robot01/tf_static`；`tf2_echo base_footprint arm_tool0` |
| 6D 位姿 | 3 个位置 + 3 个转角 = 6 个数 | `[1.039, -0.001, 0.173]` + `(-180, 0, -90)°` |
| RPY / 四元数 | 转角的两种写法：roll-pitch-yaw 好读，四元数好算 | TF 同时打印两种：`[0.707, -0.707, 0, 0]` ↔ `(-180, 0, -90)°` |
| yaw | 绕竖直轴（Z）转，决定夹爪「朝哪边」 | `q6=-0.2047` 把 yaw 从 −101.728° 旋到 −90° |
| FK 正解 | 给 6 个关节角 → 算末端位姿 | `Q_grasp` → `[1.039, -0.001, 0.173]` |
| IK 逆解 | 给目标位姿 → 反算 6 个关节角 | 视觉给箱子 6D → 算六个角；`kinematics.yaml` 负责这件事 |

## 2. 规划层（MoveIt2 与 amr_moveit_config）

| 术语 | 大白话 | 本项目对应 |
|---|---|---|
| MoveIt2 | ROS2 的运动规划框架：从当前位置怎么安全走到目标 | 待 P3 接入 |
| move_group | MoveIt2 的核心节点，规划 / IK / 碰撞检查都在里面 | 每台一个 `/robot01/move_group`（待） |
| SRDF | 给 URDF 补「规划规则」：关节分组、命名位姿、哪些部件无需互检碰撞 | `arm`（6 关节）、`gripper`（2 关节）、named pose（待） |
| planning group | 一组一起规划的关节 | `arm`、`gripper`（待） |
| named pose | 给一组关节角起名字，随时调用 | `IDLE_OVER_PLATFORM` = 实测 `Q_pre`（待） |
| kinematics.yaml | 指定 MoveIt2 用哪个 IK 求解器 | KDL 或 `ur_kinematics`（待） |
| OMPL | 路径搜索算法库：在关节空间找一条不碰撞的路线 | `ompl_planning.yaml`（待） |
| planning scene | 规划器眼里的「世界」：哪些是障碍物 | 车体、斗挡边（顶 z≈0.368）、激光支架、满载 6 箱（待） |
| joint_limits.yaml | 关节限位与速度上限，可收紧以排除危险姿态 | 收紧肩/肘，避开倾覆力矩越界（待） |
| Setup Assistant | MoveIt2 图形配置工具，生成 SRDF / kinematics / OMPL 初稿 | P3 可先用它起包 |

## 3. 执行与硬件接口

| 术语 | 大白话 | 本项目对应 |
|---|---|---|
| ros2_control | ROS2 的「控制器 ↔ 硬件」标准接口框架 | 由 `gazebo_ros2_control` 插件加载 |
| controller_manager | 管所有控制器的管家节点：加载、切换、发状态 | `/robot01/controller_manager` |
| joint_trajectory_controller | 收到「关节角 + 时间」序列后按时驱动关节 | `amr_arm_trajectory_controller`、`amr_gripper_trajectory_controller` |
| FollowJointTrajectory | 给控制器发轨迹的 action 名 | `ros2 action send_goal .../follow_joint_trajectory` |
| effort | 关节力矩（仿真里是算出来的），可作接触/碰撞的间接信号 | `grasp_contact=false` 表示未触发保护 |
| gazebo_ros2_control | 把 Gazebo 里的关节接到 ros2_control 的桥 | 已在用 |

## 4. 抓取与物理

| 术语 | 大白话 | 本项目对应 |
|---|---|---|
| attach / detach | 仿真专用：运行时在指尖与货箱间建/断固定关节 | `gazebo_ros2_link_attacher` 服务，四字段 |
| fixed joint | 刚性固定关节，两物体距离朝向锁死 | attach 建的就是它；也是下压时反力顶起 AMR 的根因 |
| 现实对应 | 现实没有 attach：靠夹爪正压力 + 摩擦夹住；平台靠机械锁扣 / 卡槽 | 见 `v4-grasp-place-lessons.md` §3.5 |
| 摩擦系数 μ | 两表面间「多不容易滑」；仿真里可调 | 箱体 `mu1/mu2=0.8` |
| 过驱动 | 命令值超过实际接触位/尺寸，挤压导致弹跳 | `[0.02,0.02]` 对 0.10 m 箱；接触位约 `0.010` |
| sag | 重力造成的实际下垂 / 偏移 | 规划按理想算，实际末端会低几毫米 |
| Δ_safe | 释放时箱底离目标面的安全净空 | ≥ 50 mm；`z_tool0 = z_tray_top + 0.173 + Δ_safe` |
| 转挂 | 仿真里把固定关节从指尖改挂到平台 link，实现「放下即固定」 | 设计 §4.6，待 P5 实现 |
| hybrid 抓取 | 先闭爪建立接触，确认后再 attach 锁定 | 推荐默认模式，见 lessons §3.5 |

## 5. 系统与流程

| 术语 | 大白话 | 本项目对应 |
|---|---|---|
| 行为树 BT | 用树状结构描述任务执行顺序与失败回退 | `carry_tree.xml` |
| 叶节点 | 树上最底层的具体动作 | `GraspStatefulNode` / `PlaceStatefulNode`（当前为计时占位） |
| 停稳互锁 | 车必须停稳、锁止后才允许动臂 | 复用 V2，`cmd_vel` 归零 |
| MODE_ARM_ACTIVE | 电源管理里的「臂在工作」耗电档位，且抓取期间不可被抢占 | 待 P7 |
| 命名空间隔离 | 多台 AMR 各用 `/robot01/...` 前缀，互不干扰 | 已全项目实现 |

## 6. 怎么用这份表

- 遇到新词先查；查不到直接问我。
- 「本项目对应」列随实现推进更新，标「待」的不要当现状用。
- 配套文档：`v4-grasp-place-lessons.md`（为什么翻车、公式）、`v4-grasp-place-runbook.md`（怎么跑）、`v4-observe-before-grasp-design.md`（流程为什么这么设计）。
