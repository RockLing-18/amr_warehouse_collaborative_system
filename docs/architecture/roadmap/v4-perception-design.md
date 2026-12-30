# V4 P4 视觉感知设计与 `amr_vision` 包设计

> 文档状态：**Partially Implemented（2026-12-29：`amr_vision` 包 + `EstimatePose.srv` 已落地，V0 离线单测 40 项通过；V1–V5 未执行，节点未在 ROS/Gazebo 运行；凡标「待实测」的数值不得当冻结值使用）**
> 编制日期：2026-12-29（V0 实现记录见 §14）
> 口径变更（2026-12-29）：视觉节点 `amr_vision_pose` 由 `amr_manipulation` 包内**独立为 `amr_vision` 包**（已同步 `v4-arm-simulation-design.md` §9.3 / §10.1 / §16、`v4-open-issues-decision-matrix.md` D1、`v4-observe-before-grasp-design.md` §9）。
> 实现语言选型（2026-12-29 拍板）：**Python 先行、瓶颈后迁 C++**。V0–V3 保持 `ament_python`（算法迭代快、纯函数离线可单测）；仅当 Gazebo 实测单帧耗时成为抓取节拍瓶颈、需连续高频视频流/多帧滑窗、需 CUDA/TensorRT 或部署到算力受限工控机时，才将热点计算段迁到 C++（可先以 pybind11 局部加速，节点与 `EstimatePose.srv` 接口不变，P5 调用方无感）。换语言只改善耗时，不解决识别率/噪声/光照问题，因此不作为 V1–V3 的前置条件。
> 关联：`v4-observe-before-grasp-design.md`（R1 单路腕部 / R5 纯视觉 / Q2 缓存 / §7 缓存接口）、`v4-open-issues-decision-matrix.md`（D2-1 / D3 / D4）、`v4-moveit2-config-design.md`（观察位姿 named pose）、`v4-full-load-sweep-checklist.md`（观察位姿净空验算方法）。

---

## 0. 结论先行

1. P4 的第一目标不是写包，是**量出三个数**：腕部相机看不看得见目标、6D 重复精度够不够 ≤2 cm/5°、观察位姿 IK 与净空过不过。包只是载体。
2. `amr_vision` 是**纯感知包**：输入一帧 RGB-D，输出 `base_link` 下的目标 6D 位姿 + 置信度 + reason。**不做状态机、不做缓存、不做占用表、不调 MoveIt、不碰 attach**（这些全归 P5 `amr_manipulation`）。
3. 相机 `<sensor>` **已经存在**（`gazebo_sensor_plugin.xacro` 里的 `wrist_camera_sensor`，type=depth），P4 不需要再补插件，但**从未实测出图**、话题名未核对、外参是示意值（TBD-049）。这是 P4 的 V1 第一批动作。
4. 上游对 `amr_vision` 的依赖只有一条：P5 通过 **service `EstimatePose`** 调用，逐次验收，不让视觉逻辑渗进状态机。

---

## 1. P4 要回答的三个问题（先定判据，再写代码）

| # | 问题 | 判据（怎么算过） | 怎么量 | 现状 |
|---|---|---|---|---|
| Q1 | 腕部相机看不看得见目标箱 | 目标箱距相机 0.35~0.8 m 时，颜色掩膜有效像素数 ≥ 阈值（待整定，建议 ≥ 300 px）、不被夹爪/柜体遮挡、`depth` 有效点占比 ≥ 80% | Gazebo 出图 → `rqt_image_view` / 掩膜可视化 / 点数统计 | **未测**（连一张图都没出过） |
| Q2 | 纯视觉 6D 重复精度够不够 | 位置 ≤ **2 cm**、姿态 ≤ **5°**（取货，D2-1/D3 已拍板）；放货几何基准 ≤ **0.5 cm**（目标值，是否可达待测）；重复性（同一位姿 N 帧标准差）位置 ≤ 0.5 cm、姿态 ≤ 1° | 固定箱位、已知 spawn 位姿作真值，N 帧统计误差（见 §8 V3） | **未测**（TBD-060） |
| Q3 | 观察位姿可不可达、安不安全 | `observe_dest` / 逐 WORK 点 `observe_src` IK 可解；MoveIt `check_collisions` 通过（不碰激光支架/挡边/已放箱）；空爪指尖最低 ≥ 箱顶 + 50 mm | 复用 `v4-full-load-sweep-checklist.md` 的 FK 净空方法 + MoveIt 复核 | 候选位姿未定（TBD-061） |

> 可信度标注：Q1/Q2/Q3 的判据来自已拍板文档（**决策口径**），数值本身**全部未实测**。

---

## 2. 包边界与目录

### 2.1 归属矩阵（谁做什么）

| 能力 | 归属包 | 说明 |
|---|---|---|
| 腕部相机 link / TF / Gazebo 插件 | `amr_description` | **已有**：`wrist_camera.urdf.xacro`（link/TF）、`gazebo_sensor_plugin.xacro`（sensor+plugin）、`amr_v1.yaml`（外参示意值） |
| 目标颜色选择 + 6D 拟合 + 置信度 | **`amr_vision`**（P4 新建） | 节点 `amr_vision_pose` |
| `EstimatePose` 服务定义 | `amr_interfaces`（新增 1 个 `.srv`） | 接口定义与实现分离 |
| 观察位姿（车斗槽位 / 车外货架） | `amr_moveit_config` + 参数表 | `observe_dest` / `observe_src`（TBD-061），归 P3 已建的 named pose 机制 |
| 观察流程、`destination_cache`、占用表、`MICRO_ADJUST` 收敛、attach 转挂 | `amr_manipulation`（P5 新建） | `amr_vision` **不碰** |
| 货箱模型与颜色材质 | `cargo_description` | **已有**，P4 不改（R5：不加任何标记） |

### 2.2 `amr_vision` 目录（已落地，`ament_python`，2026-12-29）

```
robot_ws/src/amr_vision/
├── package.xml, setup.py, setup.cfg, resource/amr_vision/
├── amr_vision/
│   ├── __init__.py
│   ├── params.py               # VisionParams / reason 码 / YAML 读取与默认值单一来源
│   ├── color_selector.py       # HSV 阈值 + 连通域 + 面积/长宽比过滤 + 选候选（纯函数）
│   ├── depth_roi.py            # 掩膜腐蚀 → 反投影 → 点数/有效率检查 → 裁剪 → voxel（纯函数）
│   ├── pose_fitter.py          # 平面 RANSAC → 内点去离群 → 最小外接矩形 → 6D（纯函数）
│   ├── pipeline.py             # estimate_pose()：一帧 RGB-D → PoseEstimate（V0 端到端入口）
│   └── vision_pose_node.py     # 节点 amr_vision_pose：订阅图像、查 TF、提供 EstimatePose 服务
├── config/vision_params.yaml   # 算法参数（与 VisionParams 默认值一致性由单测保证）
├── launch/vision_pose.launch.py
└── test/
    ├── conftest.py             # 未 colcon install 时直接跑 pytest 的 sys.path 注入
    ├── synthetic_scene.py      # 合成 RGB-D 渲染器（射线-AABB、look-at 相机、深度噪声）
    ├── test_color_selector.py
    ├── test_pose_fitter.py
    ├── test_pipeline_synthetic.py  # V0 端到端：检测 → 反投影 → 拟合 → 精度
    └── test_params_config.py   # YAML↔默认值一致性、源码可编译、srv 注册检查
```

**为什么用纯 Python + numpy/OpenCV，而不是 PCL C++**：0.10 m 立方体的 6D 只需「平面 + 最小外接矩形 + 已知边长」三样，`cv2.minAreaRect`、`numpy.linalg.svd`、少量 RANSAC 即可；`python-pcl` 在 Humble 下安装麻烦，PCL C++ 又会把包拖成 `ament_cmake`。若后续性能不够，再把 `pose_fitter` 换 C++ 实现，接口不变。

---

## 3. 接口（新增 `amr_interfaces/srv/EstimatePose.srv`，TBD-059）

```
# 请求
string goods_id        # 目标货物类别，用于颜色选目标；"" = 不限定颜色（调试）
string camera_source   # 固定 "wrist"（V0.11 唯一有效值，其他值直接失败）
string target_ref      # 已知大致位置/槽位/取货点 id（三重约束之一），可空
geometry_msgs/Pose hint  # 粗位姿（可选，来自任务/缓存），用于限定 ROI 与选候选
---
# 响应
bool success
string reason          # OK | NO_FRAME | NO_BOX_IN_VIEW | COLOR_AMBIGUOUS | DEPTH_INVALID | LOW_CONFIDENCE | UNKNOWN_GOODS | UNSUPPORTED_SOURCE
string goods_id        # 实际选中的颜色对应 goods_id
geometry_msgs/PoseStamped pose   # frame_id 固定 "base_link"
float32 confidence     # 0~1
uint32 inlier_count    # 参与拟合的点数（诊断用）
string method          # PLANE_RECT（当前唯一实现；PCA_AABB 未实现）
```

- 服务名约定：节点在 `/robot_id` 命名空间下，相对名 `vision/estimate_pose`（如 `/robot01/vision/estimate_pose`）；P5 调用时把常量加进 `amr_common`，**不得硬编码字符串**（AGENTS §3）。
- `pose` 固定输出 `base_link`，不做 `base_footprint` 换算（缓存与 MoveIt 都用 `base_link` 系）。
- 不做流式 topic 发布（`destination_cache` 只存 6D 不存点云/图片，Q2）；调试期可选发布 `/robot01/vision/debug/*`，不入契约。
- 是否要加 `frame_id` 请求字段或改为 action（长任务可取消）留 TBD-059，P5 联调冻结。
- **已落地**：`robot_ws/src/amr_interfaces/srv/EstimatePose.srv` 按上述字段生成（含 `UNKNOWN_GOODS` / `UNSUPPORTED_SOURCE` 两个实现补充的 reason：前者是 `goods_id` 无 HSV 配置，后者是 `camera_source` 非 `wrist`）。

---

## 4. 相机现状核对（2026-12-29 读文件结论，非实测）

| 项 | 值 | 来源 |
|---|---|---|
| 传感器 | `<sensor name="wrist_camera_sensor" type="depth">`，plugin `libgazebo_ros_camera.so` | `gazebo_sensor_plugin.xacro` L119–149 |
| 帧名 | `${prefix}arm_wrist_camera_optical_link`（`robot01_arm_wrist_camera_optical_link`） | 同上；link 由 `wrist_camera.urdf.xacro` 建 |
| 命名空间 | `/<namespace>`（`/robot01`） | plugin `<ros><namespace>` |
| 帧率 / 分辨率 / FOV / 裁剪 | 10 Hz / 800×600 / 1.50098 rad ≈ 86.0° / near 0.05 m、far 8.0 m；无畸变参数 | 同上 |
| 安装偏置（示意值） | `tool0` 下 `xyz=[-0.042, 0, 0.030]`、`pitch=-70°`、`roll=yaw=0`；外壳 `[0.022, 0.055, 0.025]`、0.1 kg | `amr_v1.yaml` `wrist_camera:`（TBD-049） |
| TF 链 | `tool0 → wrist_camera_link → wrist_camera_lens_link`；`wrist_camera_link → wrist_camera_optical_link`（REP-103：z 前 / x 右 / y 下） | `wrist_camera.urdf.xacro` |
| 话题名 | **未实测**；按 `libgazebo_ros_camera` 常见输出预期为 `/robot01/wrist_camera/{image_raw, camera_info, depth/image_raw, points}`，**以 `ros2 topic list \| grep wrist` 为准** | 待 V1 确认 |
| 点云 | `points` 话题输出 `PointCloud2`（optical 系） | 待 V1 确认 |

**推导（非实测）**：`fx ≈ (800/2) / tan(86°/2) ≈ 429 px`；像素物理尺度 @0.35 m ≈ 0.82 mm/px、@0.80 m ≈ 1.86 mm/px；0.10 m 箱宽在 0.35 m 处约 122 px、0.80 m 处约 54 px。**深度噪声大小与是否有边缘 mixed pixel 需实测（TBD-060）**。

---

## 5. 外参校验与冻结（TBD-049）

不引入手眼标定工具（Gazebo 中 TF 与模型位姿都是真值，没必要），用**已知真值对拍**：

1. Gazebo 在 3 个已知位置 spawn 红/黄/绿箱各 1 个（`cargo_description` 的 spawn 参数给出 x/y/yaw，箱心 z = 地面 + 0.05 已知）；
2. 臂停在观察位姿，`EstimatePose` 输出 6D，与 spawn 真值相减 = 系统误差 + 随机误差；
3. 判断：
   - 同一距离重复 N 帧的**标准差** → 随机误差（判据见 Q2）；
   - 多位置/多距离的**均值偏差** → 系统误差；若 |均值偏差| > 5 mm 或 > 1°，先查 TF 链（optical frame 轴向、pitch 符号、link 名）再调 `amr_v1.yaml` 的 xyz/pitch，**不允许靠算法补偿掩盖外参错**；
4. 冻结：把实测确认的外参写回 `amr_v1.yaml`，在本文档与 `v4-perception-design.md` 的 TBD-049 记录"冻结值 + 复测日期"。

`wrist_camera.urdf.xacro` 注释写光轴在 `tool0` 下约 `(0.342, 0, +0.940)`、`amr_v1.yaml` 写 `pitch=-70°`，两者是否自洽未在 TF 上实测过——V1 第一步先用 `tf2_echo` 核对方向。

---

## 6. 视觉流水线（R5 纯视觉，无 AprilTag/色标）

```
[RGB(BGR)] → BGR2HSV → 三色阈值（红跨 0/180 双区间 OR） → 开闭运算 → 连通域
       → 面积/长宽比过滤 → 候选 2D 掩膜
[depth + camera_info] → hint 投影到像素辅助选候选 → 掩膜腐蚀 2~3 px → 反投影（fx/fy/cx/cy）
       → 有效深度过滤 [d_min, d_max] → 点数/有效率检查 → 点云（optical）
       → tf2: optical → base_link → 可选 hint 球裁剪 → voxel 下采样
       → RANSAC 平面（主面）→ SVD 精修法向、朝相机定向 → 判面型（侧面 / 顶面）
       → 中位数中心 + 0.9×box_size 门限剥离线内杂点 → 平面内 minAreaRect
       → 边长 vs 0.10 m 一致性、面中心沿法向退 0.05 m → 6D（base_link，z=up）
[输出] EstimatePose: success + reason + pose + confidence + inlier_count + method
```

要点（逐条可判定）：

| 环节 | 做法 | 失败映射 |
|---|---|---|
| 选帧 | 请求到来时用最新帧；`now - header.stamp > max_frame_age_ms`（建议 500 ms）丢弃 | `NO_FRAME` |
| 颜色 | HSV 阈值表按 `goods_id` 查（红需双 `inRange` 再 `bitwise_or`）；`goods_id` 未知 → 失败；多候选同色时按 hint/距离选最近；`camera_source` 非 `wrist` → 失败 | `COLOR_AMBIGUOUS` / `NO_BOX_IN_VIEW` / `UNKNOWN_GOODS` / `UNSUPPORTED_SOURCE` |
| 深度 | 掩膜腐蚀后反投影；`d` 为 0/NaN/超出 `[depth_min, depth_max]`（默认 0.05~1.5 m）剔除；有效点数 < 150 或掩膜内无效占比 > 20% | `DEPTH_INVALID` |
| 目标簇 | 2D 颜色连通域已天然分簇（不另做 3D 聚类）；可选 hint 球裁剪（`hint_crop_radius`，默认 0 关闭）；`target_ref` 目前仅透传不参与计算 | — |
| 6D | 主面 RANSAC（内点阈值 5 mm、SVD 精修）；**面型二选一**：侧面（法向水平，`tilt ≤ 10°`，基底 `u=水平、v=up`）或顶面（法向≈+z，基底 `u=x、v=y`），介于两者之间判斜视拒绝；内点再按中位数中心 `±0.9×box_size` 剥离平面厚度带内的杂点，然后 `minAreaRect`；边长与 0.10 m 偏差 ≤ 10%；面中心沿法向退 `0.05 m` 得箱心；z 轴=up，绕 z 四重对称按 hint yaw 取最近（无 hint 取确定性轴） | `LOW_CONFIDENCE` |
| 置信度 | `confidence = 0.4·min(1, inliers/800) + 0.3·平面内点率 + 0.3·(1 − 边长相对误差/0.10)`，低于 0.50 → 失败；平面内点率下限 0.45（斜视时可见 2~3 个面，主面占比常为 0.45~0.7；V0 前的 0.7 初值不可行，已改，TBD-060 继续整定） | `LOW_CONFIDENCE` |
| 多帧 | 单帧不稳时取 `multi_frame`（建议 5）帧中位数；帧间离散度超阈值视为不稳并降置信度 | 同上 |
| 姿态约束 | 箱体竖直放置（世界 z 轴已知 = base_link +z，拟合前已把点云变到 base_link）：侧面法向投影到水平面后作为箱体一个水平轴，z 轴 = up；绕 z 有 4 重对称，用 hint yaw 取最近者 | — |
| 多帧 | **本版未实现**（单帧）；V3 若单帧不稳再在节点层加 N 帧中位数（不改接口） | — |

**若失败**：不返回"看起来合理"的猜测，只回 reason；重试/降级的决策权在调用方（P5 状态机）。

---

## 7. 误差预算（给判据分配，标注推导）

| 来源 | 估计量级 | 说明 |
|---|---|---|
| 像素量化 | 0.8–1.9 mm/px（0.35–0.8 m） | 箱宽 50–120 px，对中心位置影响 < 1 mm；边缘点影响大（用腐蚀规避） |
| 深度噪声/量化 | **未知（待测 TBD-060）** | 面内噪声拉偏平面法向 → 直接影响姿态误差；边缘 mixed pixel → 用掩膜腐蚀 |
| 外参/TF | 1 mm 偏置 → 1 mm；1° pitch 误差 @0.5 m ≈ 8.7 mm | **系统误差主项**，必须按 §5 对拍冻结 |
| 拟合（RANSAC+矩形） | 与点数相关，待测 | 点数越多法向越稳 |
| 夹爪遮挡 | 取决于观察位姿 | 归 Q1/Q3 |

判据分配（建议）：位置 2 cm = 外参 ≤ 5 mm + 拟合/深度 ≤ 10 mm + 余量 5 mm；姿态 5° 主要看深度噪声下的法向稳定性。**任何一项方差超标先降观察距离或加多帧，不引入标记（R5）**。

---

## 8. 验证闸门 V0–V5（P4 验收）

| 闸门 | 做什么 | 判过标准 | 观测证据 |
|---|---|---|---|
| **V0** 离线单测（**已通过**） | 纯函数 + pipeline 对合成 RGB-D | 合成深度图（已知 6D + 高斯深度噪声 1.5 mm）误差 ≤ 1 cm / 1°；4 mm 噪声下 ≤ 2 cm / 5°；HSV 边界与失败路径全过 | `pytest`：40 passed（详见 §14） |
| **V1** 相机出图 | 起 Gazebo（`spawn_amr.launch.py`）+ 检查 topics | `ros2 topic list \| grep wrist` 有四类话题；`ros2 topic hz` ≥ 8 Hz；`timestamp` 递增；`camera_info` 的 K 矩阵与 800×600/FOV 一致；`tf2_echo` 确认 optical frame 朝向与光轴 | topic/hz/echo 截图或日志 |
| **V2** 颜色选择 | 红/黄/绿各 10 帧 + 同色多箱 + 阴影 | 分类正确率 ≥ 95%（10/10 为佳）；同色多箱时按 hint 选对目标；无法区分时返回 `COLOR_AMBIGUOUS` | 掩膜图 + 服务响应日志 |
| **V3** 6D 精度 | 3 个已知箱位 × 3 个距离（0.35/0.50/0.70 m）× 10 帧；真值取 spawn 参数 | 均值误差 ≤ **2 cm** / **5°**；标准差 ≤ 0.5 cm / 1°；放货基准 ≤ 0.5 cm 是目标，达不到记 TBD-060 并写明原因 | 误差表（下表格式） |
| **V4** 观察位姿 | 用 P3 的 `home` 位与 `idle_over_platform` 候选（`tool0=(-0.09,0,0.62)`）各测一次相机看到什么；再对每类目标补算候选观察位 | 目标在 0.35~0.8 m 内、掩膜像素 ≥ 阈值、不遮挡；IK 可解 + 净空 ≥ 50 mm（FK 胶囊法或 MoveIt `check_collisions`） | 图像 + IK/净空结果 |
| **V5** 失败路径 | 注入：遮挡目标、同色邻箱、深度盲区（物体 < 0.05 m 或在视野边缘）、无帧 | 必须返回对应 reason，**不能返回错误位姿**；`LOW_CONFIDENCE` / `DEPTH_INVALID` / `NO_BOX_IN_VIEW` 可被分别触发 | 注入清单 + 响应记录 |

**V3 误差记录表（模板）**：

| 箱位（spawn x,y,z,yaw） | 距离 | 帧数 | Δx/Δy/Δz 均值 (mm) | Δyaw 均值 (°) | 位置标准差 (mm) | 姿态标准差 (°) | 结论 |
|---|---|---|---|---|---|---|---|
| — | — | — | — | — | — | — | 待测 |

**V1 命令（预期，话题名以实测为准）**：

```bash
ros2 topic list | grep -i wrist
ros2 topic hz /robot01/wrist_camera/image_raw
ros2 topic echo --once /robot01/wrist_camera/camera_info
ros2 run tf2_ros tf2_echo robot01_base_link robot01_arm_wrist_camera_optical_link \
  --ros-args -r /tf:=/robot01/tf -r /tf_static:=/robot01/tf_static
```

---

## 9. 与 P5 的边界与调用约定

- P5 的 `GraspServer`（或状态机）在需要时调 `vision/estimate_pose`：请求带 `goods_id` + `hint`/`target_ref`；拿到 `PoseStamped` 后做缓存/微调/轨迹，**视觉不知道状态机，也不知道缓存**。
- 观察动作本身（臂移到 `observe_*`、停稳互锁）由 P5 驱动，`amr_vision` 只消费该姿态下相机帧。
- P4 **不做**：不带箱视觉、不做 `MICRO_ADJUST`、不做 `RE_OBSERVE_DEST` 判定（这些 P5 用同一个服务验证）。

---

## 10. 文件级改动清单（P4 范围）

| 路径 | 类型 | 说明 |
|---|---|---|
| `robot_ws/src/amr_vision/`（见 §2.2） | **已新增**（`ament_python`，2026-12-29） | 节点、纯函数模块、`config/vision_params.yaml`、19 个文件；V0 通过、V1–V5 待测 |
| `robot_ws/src/amr_interfaces/srv/EstimatePose.srv` + `CMakeLists.txt` | **已新增**（2026-12-29） | 字段见 §3；`rosidl` 注册行已加（TBD-059 未冻结） |
| `robot_ws/src/amr_description/config/amr_v1.yaml` | 修改 | 外参冻结后回写 `wrist_camera` 数值（TBD-049） |
| `robot_ws/src/amr_description/urdf/plugins/gazebo_sensor_plugin.xacro` | 可能修改 | 仅在 V1 发现话题名/remap 需显式指定时；**不改 sensor 类型/分辨率/帧率** |
| `robot_ws/src/amr_moveit_config/srdf/amr.srdf.template` | 修改 | V4 通过后补 `observe_dest` / `observe_src` 的 named pose（TBD-061；P4 之前可先不填） |
| `robot_ws/src/amr_manipulation/` | **不动** | P5 才新建；P4 只冻结接口 |
| `docs/architecture/roadmap/v4-perception-design.md`（本文） | 新增 | P4 开工依据 |
| `docs/README.md`、`v4-moveit2-config-design.md`、`v4-observe-before-grasp-design.md` 等 | 修改 | 索引与口径同步（已同步拆包口径） |

---

## 11. 依赖与安装（缺环境时）

```bash
sudo apt install -y ros-humble-cv-bridge ros-humble-vision-opencv \
  python3-opencv python3-numpy ros-humble-tf2-ros ros-humble-tf2-geometry-msgs
```

- 已有 `ros-humble-desktop` / `gazebo_ros` 即可出图，不需要 `moveit`（V0~V3 不依赖 MoveIt；V4 净空复核才用）。
- 不用 `python-pcl`；若后续要换 C++ PCL，另评估。

---

## 12. TBD

| 编号 | 事项 | 关闭方式 |
|---|---|---|
| TBD-045 | HSV 阈值（红/黄/绿 lower/upper） | V2 整定后写入 `vision_params.yaml` |
| TBD-049 | 腕部相机外参冻结 | V1 核方向 + V3 对拍系统误差 ≤ 5 mm/1° 后回写 `amr_v1.yaml` |
| TBD-059 | `EstimatePose.srv` 字段与是否改 action | P5 联调时冻结 |
| TBD-060 | 深度噪声、6D 重复精度、置信度/点数阈值、深度盲区 | V3 实测填表 |
| TBD-061 | `observe_dest` / `observe_src` 位姿表（逐 WORK 点 + 车斗槽位） | V4 实测 + IK/净空复核后写入 SRDF/参数表 |

---

## 13. 可信度分层

- **文件核对（2026-12-29 读代码，非运行实测）**：`wrist_camera_sensor` 已存在及其 10 Hz/800×600/FOV/裁剪参数；link/TF 命名；外参示意值来自 `amr_v1.yaml`。
- **设计推导**：fx≈429 px 与像素尺度、误差预算分配、`EstimatePose` 字段、包目录与模块划分。
- **已拍板口径**：单路腕部相机（R1）、纯视觉无标记（R5）、≤2 cm/5° 取货 / ≤2 cm 落位验收（D2-1/D3/D4）。
- **未验证**：出图与话题名、遮挡情况、6D 精度、外参正确性、观察位姿可达性——全部列入 V0–V5 与 TBD-045/049/059/060/061。

---

## 14. 实现与 V0 执行记录（2026-12-29）

### 14.1 已落地内容

- `robot_ws/src/amr_vision/`（`ament_python`，入口 `vision_pose_node`，节点名 `amr_vision_pose`，命名空间 `/<robot_id>`）；
- `robot_ws/src/amr_interfaces/srv/EstimatePose.srv` + `CMakeLists.txt` 注册（`amr_vision` 与 `amr_interfaces` 需一起 `colcon build`，因为 srv 变了）；
- 关键实现细节（与 §6 一致，补实现层口径）：
  - **输入约定**：pipeline 吃 OpenCV **BGR** 图（节点 `cv_bridge` 用 `desired_encoding='bgr8'`）与 **米制 float** 深度（节点用 `depth_to_meters`：`uint16` 自动 ×0.001，`float32/64` 按米，`depth_scale>0` 强制覆盖）；
  - **拟合在 base_link 进行**：optical 点云先乘 `T_base_optical`（节点从 `/robot01/tf` 查 `base_link ← wrist_camera_optical_link`），从而可直接用「世界 up = +z」约束；
  - **面型分支**：主面可能是**侧面**（法向水平）或**顶面**（法向 ≈ +z，腕部相机俯视时通常是顶面）——两种都支持；夹在中间（斜视面）拒绝为 `LOW_CONFIDENCE`；
  - **平面内杂点剥离**：RANSAC 内点中会混入落在 5 mm 平面厚度带里的随机点，直接 `minAreaRect` 会被拉爆（V0 实测 0.189×0.252 m 的假矩形）→ 以中位数中心 ±`0.9×box_size` 门限剥离后再拟合（旋转方块在该基底上的最大半展宽 0.0707 m < 0.09 m，不误伤箱面）；
  - **确定性**：RANSAC 固定种子（`ransac_seed`），同帧重复调用结果一致；
  - **未实现**：多帧中位数、PCA_AABB 备选方法、`target_ref` 参与计算、`/vision/debug/*` 发布、点云簇 3D 聚类。

### 14.2 V0 实测数据（离线合成，非 Gazebo）

命令（本机无 ROS，使用临时 `numpy/pytest/opencv` 进行离线验证）：

```bash
cd robot_ws/src/amr_vision
PYTHONPATH=<site-packages>:$PWD pytest test -q     # 40 passed in ~3.2 s
```

合成条件：针孔 `fx=fy≈428.95 px`、`cx=400, cy=300`（800×600、FOV 86°）；相机位于箱体侧上方（视线俯角约 59°），箱心 `(0.55,0,0.05)`，距离 0.35/0.50/0.70 m，yaw 0°/+15°/−25°；只加高斯深度噪声（无边缘 mixed pixel、无遮挡、无外参误差）：

| 噪声 σ | 距离 | 位置误差范围 | yaw 误差范围 |
|---|---|---|---|
| 1.5 mm | 0.35 m | 0.97~1.61 mm | 0.00~0.68° |
| 1.5 mm | 0.50 m | 2.57~2.93 mm | 0.24~0.74° |
| 1.5 mm | 0.70 m | 3.36~4.24 mm | 0.03~0.71° |
| 4.0 mm | 0.35 m | 2.27~2.85 mm | 0.06~0.65° |
| 4.0 mm | 0.50 m | 2.81~4.07 mm | 0.21~0.74° |
| 4.0 mm | 0.70 m | 3.89~4.57 mm | 0.52~0.98° |

单帧耗时 35~66 ms（本机 Python + numpy/opencv，未做优化）。40 项单测覆盖：三色 HSV 掩膜与红跨 0/180、面积/长宽比过滤、候选选择（无 hint 面积比、hint 在框内、hint 邻近、hint 过远 → 歧义）、侧面/顶面拟合、离群点、错误边长、点太少/共线、9 组端到端精度、错颜色、未知 goods、无帧、全零深度、目标不在视野、同色双箱 + hint、hint yaw 消歧、`hint_max_offset` 拒绝、4 mm 噪声容差、YAML↔默认值一致性、源码可编译、srv 注册。

**V0 通过的含义与边界**：证明算法链路在「无噪声模型误差、目标面完整可见」的理想数据上数学正确、误差远小于判据（1 cm/1° 余量 2~6 倍）。**不能**外推到 Gazebo：真实深度图的边缘 mixed pixel、深度量化/离群、夹爪与邻箱遮挡、外参误差、俯角下顶面被邻箱挡住、表面颜色受 Ogre 光照影响导致 HSV 漂移——全部留给 V1–V3（TBD-045/049/060）。

### 14.3 下一步（V1 起，需要 ROS 环境）

```bash
# 编包（srv 变更必须把 amr_interfaces 一起编）
cd robot_ws && colcon build --packages-select amr_interfaces amr_vision && source install/setup.bash
# 起仿真（另一终端）+ 起视觉节点
ros2 launch amr_vision vision_pose.launch.py robot_id:=robot01
# V1：确认话题/帧率/TF
ros2 topic list | grep -i wrist
ros2 service list | grep estimate_pose
# 试调一次（goods_id=red；hint 可省）
ros2 service call /robot01/vision/estimate_pose amr_interfaces/srv/EstimatePose \
  "{goods_id: 'red', camera_source: 'wrist', target_ref: '', hint: {position: {x: 0.0, y: 0.0, z: 0.0}, orientation: {x: 0.0, y: 0.0, z: 0.0, w: 0.0}}}"
```

V1 第一个要核对的是**话题名**（设计 §4 预期 `/robot01/wrist_camera/{image_raw, camera_info, depth/image_raw, points}`，`gazebo_sensor_plugin.xacro` 的 `wrist_camera_sensor` 没有显式 remapping）；若实测话题名不同，只改 `vision_params.yaml` 的 `image_topic/depth_topic/camera_info_topic`，不改代码。
