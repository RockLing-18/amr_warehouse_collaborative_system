# V4 抓取—放置完整执行步骤（Runbook，2026-12-25 定稿）

## 0. 文档定位与配套关系

本文档收录 2026-12-25 实测联调时逐步执行的**完整命令行步骤**（Step 0 ～ Step 13，每条均为可直接复制的 `ros2 action send_goal` / `ros2 service call` / `ros2 launch` 完整指令，不使用脚本），供复现与写代码时对照。

| 文档 | 用途 |
|---|---|
| 本文档 `v4-grasp-place-runbook.md` | **怎么执行**：逐步命令、每关独立判据、异常速查 |
| [`v4-grasp-place-lessons.md`](v4-grasp-place-lessons.md) | **为什么这么执行**：下落高度定量账、释放高度公式、禁止项、视觉闭环方向 |
| [`build-run.md`](build-run.md) §9 | 系统级 attach 插件安装、world 插件配置、故障排查与位姿表 |

> **重要修订提示**：本文档 Step 11 的 `Q_place_hover`（箱底距斗底 +21 mm）是当时的完整执行版本。实测该步仍使 AMR 跳动，后续结论要求**释放净空 `Δ_safe ≥ 50 mm`**，即 `z_tool0_release = 0.269 + 0.173 + Δ_safe ≥ 0.492 m`，参考关节角 `[0.2168, -2.0787, -1.7365, -0.8973, 1.5709, -1.3541]`（推导值，待实测标定）。**若按本文档复现，请优先采用该修订值替代 Step 11 的 `Q_place_hover`**，详见 lessons 文档 §2～§3。以下仍完整保留原步骤，便于追溯实测现象与误差来源。

**安全前置（动臂前必须确认）**：
- 清空机械臂前方约 1.2 m 与车斗上方空间；手放在 Gazebo 暂停/急停上。
- 全程**不要发 `cmd_vel`**；RTF 低时把 `sec` 适量加大。
- **一次只发一条**，等到位并通过判据再发下一条；不要叠加下发。
- 以下命令已去除 `user@host` 提示符。对外分享日志/截图前，需替换主机名、用户名与内网 IP，截图需人工逐张检查。

**已废止参数（禁止混用旧文本）**：

| 项目 | 旧版（废止） | 定稿（实测确认） |
|---|---|---|
| Q_pre / Q_grasp 第 6 位 | `0.0` | **`-0.2047`**（yaw = -90.000°） |
| TF 期望 RPY | `(-180, 0, -101.728)°` | **`(-180, 0, -90.000)°`** |
| 红箱 spawn yaw | `-1.775` | **`0.0`**（箱子摆正） |
| Step 11 放置目标 + 补下行 | `Q_place` 及 z = 0.42 / 0.40 补偿位 | **只发悬停位，任何补下行命令全部删除** |
| 开爪目标 | `[0.02, 0.02]` | **`[0.0, 0.0]`** |

---

## Step 0 · 重启后自检

```bash
ros2 control list_controllers -c /robot01/controller_manager
ros2 service list | grep -i attach
ros2 topic echo --once /robot01/odom --field pose.pose
gz model -m amr_robot01_00001 -p
```

判据：控制器 active；有 `/gazebo_ros2_link_attacher/attach` 与 `/detach`；`odom.x ≈ -0.008`（Step 5 要用）；AMR 未翻倒。若残留旧箱：

```bash
ros2 service call /delete_entity gazebo_msgs/srv/DeleteEntity "{name: 'cargo_red_01'}"
```

## Step 1 · 夹爪全开

```bash
ros2 action send_goal /robot01/amr_gripper_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_finger_left_joint', 'robot01_arm_finger_right_joint'], points: [{positions: [0.0, 0.0], time_from_start: {sec: 2, nanosec: 0}}]}}" --feedback
```

## Step 2 · 抬臂到 Q_pre（q6 = -0.2047）

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047], time_from_start: {sec: 4, nanosec: 0}}]}}" --feedback
```

## Step 3 · 空手下探 Q_grasp，实测 tool0 复核

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 1.085, -1.5708, -1.085, -1.5708, -0.2047], time_from_start: {sec: 4, nanosec: 0}}]}}" --feedback
```

等 1~2 s 稳定后读 TF（首行 `Invalid frame ID` 是首帧缓存等待，忽略；读到两帧后 Ctrl-C）：

```bash
ros2 run tf2_ros tf2_echo robot01_base_footprint robot01_arm_tool0 --ros-args -r /tf:=/robot01/tf -r /tf_static:=/robot01/tf_static
```

判据：`Translation [1.039, -0.001, 0.173]`、`RPY (-180.000, 0.000, -90.000)`。据此 `x = 1.039 + odom_x ≈ 1.031`，`y ≈ -0.001`。若明显不符，按 `x = TF_x + odom_x` 重算 Step 5。

两个易错点：Humble 的可执行文件是 `tf2_ros/tf2_echo`（`tf2_tools echo` 报 `No executable found`）；frame 参数必须在 `--ros-args` **之前**，否则报 `UnknownROSArgsError`。

## Step 4 · 抬回 Q_pre（给生成箱子让路）

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047], time_from_start: {sec: 4, nanosec: 0}}]}}" --feedback
```

## Step 5 · 生成红色货箱（yaw := 0.0 摆正）

```bash
ros2 launch cargo_description spawn_cargo.launch.py color:=red box_id:=cargo_red_01 x:=1.031 y:=-0.001 surface_z:=0.0 yaw:=0.0
gz model -m cargo_red_01 -p
```

判据：`1.031 -0.001 0.05 0 0 0` 附近、静止不弹。`yaw:=0.0` 必须与 Step 3 的 -90° 配对：开口方向与世界 X 轴平行，下探投影宽 100 mm，两侧各余 10 mm。

## Step 6 · 张爪下探 Q_grasp（套住箱子）

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 1.085, -1.5708, -1.085, -1.5708, -0.2047], time_from_start: {sec: 4, nanosec: 0}}]}}" --feedback
```

## Step 7 · 闭爪到接触位（1 mm 预紧，3 s）

```bash
ros2 action send_goal /robot01/amr_gripper_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_finger_left_joint', 'robot01_arm_finger_right_joint'], points: [{positions: [0.0105, 0.0105], time_from_start: {sec: 3, nanosec: 0}}]}}" --feedback
```

## Step 8 · 夹持验证（不通过就不要 attach）

```bash
ros2 topic echo --once /robot01/amr_gripper_trajectory_controller/controller_state --field actual.positions
gz model -m cargo_red_01 -p
```

三条同时满足才进 Step 9：
1. 两指 ≈ `[0.0095~0.0105, 0.0095~0.0105]`，左右差 < 1 mm；
2. 箱位 ≈ `(1.031~1.041, -0.014~0.010, 0.05)`；
3. 连续 2~3 次 `gz model -p` xyz 不抖动、不位移（rpy 绕夹持轴缓慢自转属立方体几何等价，不影响）。

`grasp_contact=false` 正常（误差 < 2 mm 不触发接触保护），不作判据。仍弹则降 `[0.0102, 0.0102]`；提起打滑则升 `[0.011, 0.011]`；**不要回 0.02**。

## Step 9 · attach（箱子锁到左手指）

```bash
ros2 service call /gazebo_ros2_link_attacher/attach gazebo_ros2_link_attacher/srv/Attach "{model_name_1: 'amr_robot01_00001', link_name_1: 'robot01_arm_finger_left_link', model_name_2: 'cargo_red_01', link_name_2: 'cargo_link'}"
```

期望 `ok = True`。原样记住四个字段与顺序，Step 12 的 detach 必须完全一致。

## Step 10 · 提起到 Q_pre ——「抓到了」的独立判据

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047], time_from_start: {sec: 4, nanosec: 0}}]}}" --feedback
gz model -m cargo_red_01 -p
```

判据：箱 z 从 0.05 升到 **≈0.49**（Q_pre 相对 Q_grasp 抬高 0.443 m），xy 跟手。若仍在地上 → attach 未生效，重做 Step 9，**不要继续搬运**。

## Step 11 · 越顶转移到安全悬停位 Q_place_hover（唯一放置指令）

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [0.2167, -2.1204, -1.7669, -0.8251, 1.5708, -1.3541], time_from_start: {sec: 10, nanosec: 0}}]}}" --feedback
gz model -m cargo_red_01 -p
```

中途不要打断（tool0 最高约 1.11 m，越过自身后落到车斗上方）。到位判据：箱中心约 `(-0.25, 0, 0.338)`（世界坐标，含 `odom_x≈-0.008`），此时**箱底距斗底 +21 mm**。

**严禁发任何「补下行」命令**，包括旧版的 `-2.1572/-1.7937/-0.7614`、`-2.1875/-1.8002/-0.7247`、`-2.2243/-1.8055/-0.6825` —— 它们会让箱底穿进斗底 5 / 22 / 42 mm，是两次翻车的直接原因。

**实测反馈**：即使 +21 mm，这一步仍让 AMR 跳动（重力下垂、ODE 接触穿透、箱体姿态误差、轨迹惯性吃掉名义净空）。写代码时按文档开头提示把释放净空抬到 ≥ 50 mm，即 `Q_place_hover` 换成 `[0.2168, -2.0787, -1.7365, -0.8973, 1.5709, -1.3541]`（推导值，待实测标定）。

## Step 12 · detach → 箱自由落体 21 mm → 开爪

```bash
ros2 service call /gazebo_ros2_link_attacher/detach gazebo_ros2_link_attacher/srv/Attach "{model_name_1: 'amr_robot01_00001', link_name_1: 'robot01_arm_finger_left_link', model_name_2: 'cargo_red_01', link_name_2: 'cargo_link'}"

ros2 action send_goal /robot01/amr_gripper_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_finger_left_joint', 'robot01_arm_finger_right_joint'], points: [{positions: [0.0, 0.0], time_from_start: {sec: 2, nanosec: 0}}]}}" --feedback

gz model -m cargo_red_01 -p
```

判据：detach `ok=True`，箱 z 由 ≈0.338 落到 **≈0.319**（斗底 0.269 + 半高 0.05），xy 基本不变。若采用 ≥50 mm 修订释放位，落体距离相应增大，落底值仍为 ≈0.319。

## Step 13 · 垂直撤离 + 回前方高位

```bash
ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [0.217, -1.912, -1.615, -1.186, 1.571, -1.354], time_from_start: {sec: 3, nanosec: 0}}]}}" --feedback

ros2 action send_goal /robot01/amr_arm_trajectory_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: ['robot01_arm_shoulder_pan_joint', 'robot01_arm_shoulder_lift_joint', 'robot01_arm_elbow_joint', 'robot01_arm_wrist_1_joint', 'robot01_arm_wrist_2_joint', 'robot01_arm_wrist_3_joint'], points: [{positions: [-0.2047, 0.300, -1.5708, -0.300, -1.5708, -0.2047], time_from_start: {sec: 5, nanosec: 0}}]}}" --feedback

gz model -m cargo_red_01 -p
```

最终判据：箱仍在车斗内、z≈0.319、不随夹爪走，AMR 不倾倒，闭环成立。

---

## 关卡判据与异常速查

| 关卡 | 独立判据（不看指令回显） |
|---|---|
| Step 3 | TF 必须为 `[1.039,-0.001,0.173]` / `(-180,0,-90)°` |
| Step 8 | 两指 ≈0.0105 且差 <1 mm；箱 xyz 连续 2~3 次不抖 |
| Step 10 | 箱 z 由 0.05 → ≈0.49 |
| Step 11 | 箱中心 ≈(-0.25, 0, 0.338)，AMR 不跳动（修订后约 0.367） |
| Step 13 | 箱留在斗内 z≈0.319，不随爪走 |

| 现象 | 处理（一次只改一处） |
|---|---|
| Step 8 仍跳动/被推出 | 先降 `[0.0102,0.0102]`；不加闭爪深度、不用 0.02 |
| Step 9 `ok=False` | 用 `gz model -p` 与 Gazebo Links 面板核对 model/link 名 |
| Step 10 箱不随升 | attach 未生效，重做 Step 9，别继续 |
| Step 11 撞挡边/卡住 | 暂停 → detach → 发 Step 13 第一条撤离 → 把 Step 11 `sec: 10` 改 14 重试 |
| Step 11 仍有轻微压碰 | 只调释放净空 `Δ_safe`（抬高 `z_tool0`），不要同时改时长、闭爪深度或 spawn 位置 |

---

## 可信度标注

- **实测**：Step 3 TF、Step 5/8/9/10/12/13 全链路；Step 11 的 +21 mm 悬停位仍致 AMR 跳动。
- **推导**：UR5e DH 高度账、各关节角对应 tool0 高度、≥50 mm 修订参考关节角。
- **经验**：`Δ_safe ≥ 50 mm` 建议值，需按实际 sag 复测标定。
