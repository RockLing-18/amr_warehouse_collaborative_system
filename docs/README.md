# 项目文档索引

## 文档状态标注

- `Implemented`：代码中已存在并可验证。
- `Partial`：已有骨架或部分实现，尚未完整满足需求。
- `Planned`：目标架构或后续版本规划，当前未实现。

| 文档 | 当前状态 |
| --- | --- |
| SRS | Draft |
| System Architecture | Target Architecture |
| AMR Internal Architecture | Partial |
| AMR Application Design | Draft |
| Edge Server Architecture | Partial |
| Edge Data Model | Draft |
| Task State Machine | Draft |
| HTTP Error Codes | Draft |
| AMR Pending Reports Format | Draft |
| Simulation Architecture | Partial |
| Interface Contract | Draft |
| V2 Traffic Control Chain | Planned（设计已冻结） |
| V2 Implementation Spec | Planned（设计已冻结） |
| V3 Cloud & Web Implementation Spec | Implemented（2026-12-17 结案；规格、代码、实机验收均完成） |
| V3 Web Frontend | Implemented（`cloud_platform/web/`：页面、REST/WS 适配、地图渲染、任务交互全部实现并实机联调） |
| V3 Cloud REST / WS Contract | Implemented（字段已冻结，Cloud 与 Web 客户端均已实现并联调） |

## 权威需求

- [软件需求规格说明书](requirements/srs.md)：V1 需求、范围、验收标准和 TBD。
- [接口契约](requirements/interface-contract.md)：Edge HTTP、MQTT 任务消息、ROS2 接口名称和 QoS/幂等规则（§9 为 V3 Cloud ↔ Edge 公网链路）。
- [V3 Cloud REST / WebSocket 契约](requirements/openapi-v3.yaml)：**字段级单一来源** —— 21 个路径 / 23 个操作的请求体、响应体、错误码枚举、`edge_token` 与 MQTT 凭据的区别，以及 `x-ws-events` 里 10 个服务端推送事件的 payload。前后端并行开工前必须以此对齐。
- [HTTP 错误码](requirements/http-error-codes.md)：Edge HTTP API 的统一响应和错误码。
- [AMR 待补报文件格式](requirements/pending-task-reports-format.md)：`pending_task_reports.json` 结构、写入和清理规则。
- [项目待办与交付清单](TODO.md)：后续开发、测试和验收的工作清单。
- [构建与启动说明](development/build-run.md)：Edge、ROS2 workspace、AMR 启动命令；§9 为 V4 抓取闭环安装与定稿操作步骤。
- [V4 抓取—放置联调结论与实现约束](development/v4-grasp-place-lessons.md)：下落高度定量账、释放高度公式、禁止项与视觉闭环方向。
- [V4 抓取—放置完整执行步骤（Runbook）](development/v4-grasp-place-runbook.md)：Step 0～13 完整 `ros2` 指令、每关独立判据与异常速查（附释放高度修订提示）。
- [V4 术语速查表（机械臂集成）](development/v4-glossary.md)：ROS2 基础 / 坐标与 TF / MoveIt2 规划层 / 执行接口 / 抓取物理 / 系统流程六类术语的大白话对照与本项目对应项。
- [V4 开放问题分类与方案评估矩阵](architecture/roadmap/v4-open-issues-decision-matrix.md)：A–G 七类 22 个问题的现状、可选方案与优缺点、推荐默认及 10 项待拍板决策清单。
- [V4 抓前空爪观察目标平台方案（Proposed）](architecture/roadmap/v4-observe-before-grasp-design.md)：单路 Eye-in-Hand 下「观察与夹持解耦」流程、状态机草案、缓存参考系/三次微调/空闲位评估、冲突处置与 6 个待确认问题。
- [V4 P3 `amr_moveit_config` 配置与 named pose 设计（Implemented，未实测）](architecture/roadmap/v4-moveit2-config-design.md)：包形态与按 `robot_id` 渲染、SRDF/规划管线/控制器接线、named pose 冻结表（含取消 `place`/`stow` 固定角与新增 `idle_over_platform`）、P3 闸门 G0–G5、缺环境时的安装命令与 TBD-054~057；配置包已落地于 `robot_ws/src/amr_moveit_config/`。
- [V4 回转扫掠验算清单：6 箱满载 + 激光支架（Planned）](development/v4-full-load-sweep-checklist.md)：UR5e FK 对拍后的离线净空核算——**实测 `Q_grasp` 上臂与激光干涉 ~45 mm（阻断级，TBD-058）**、六槽两段式放置净空、`idle_over_platform` 候选与 G4/G5 逐项验收清单。
- [V4 P4 视觉感知设计与 `amr_vision` 包设计（Partially Implemented：V0 离线通过）](architecture/roadmap/v4-perception-design.md)：视觉节点独立为 `amr_vision` 包（`EstimatePose` 服务、纯函数模块 params/color_selector/depth_roi/pose_fitter/pipeline、`vision_params.yaml`）；**包与 `EstimatePose.srv` 已落地于 `robot_ws/src/amr_vision/`，V0 合成场景单测 40 项通过（1.5 mm 噪声下位置 ≤4.3 mm、yaw ≤0.74°）**；V1–V5（Gazebo 出图/实测 6D/观察位姿/失败注入）与 TBD-045/049/059/060/061 仍待 ROS 环境执行。
- [导航地图/代价图排查记录](development/troubleshooting-navigation.md)：namespace、TF、lifecycle、initialpose 时序的分层排查案例。

## 架构文档

- [系统总体架构](architecture/system.md)
- [AMR 内部架构](architecture/amr.md)
- [AMR Application 设计](architecture/amr-application-design.md)
- [Edge Server 架构](architecture/edge_server.md)
- [Edge 数据模型与 SQLite Schema](architecture/edge-data-model.md)
- [任务状态机与 AMR 行为状态机](architecture/task-state-machine.md)
- [Simulation 架构](architecture/simulation.md)
- [架构决策记录](architecture/adr/README.md)
- [多版本开发路线图与版本边界](architecture/version-roadmap.md)：V1.5 / V2 / V3 / V4 范围、边界、功能细节与验收（内部开发任务书）
- [V2 交通路权控制链](architecture/roadmap/v2-traffic-control-chain.md)：`amr_behavior_manager`(TrafficGate) / `amr_agent`(TrafficBridge) / Edge 的进程边界、逐跳数据链路、取消导航调用链、五场景时序与实现者检查项（**模块归属与 topic 命名已于 2026-11-20 定案；几何与判据于 2026-11-22 按 V0.20 定案改写为 4 点通行控制区 + 中心点进出边沿 + 无 `plan` 订阅**）
  - 配套图（人类阅读版）：[进程边界与数据流](assets/v2-traffic-dataflow.svg) · [五场景时序](assets/v2-traffic-sequence.svg)
  - **[图的可读文字版](architecture/roadmap/v2-traffic-diagrams.md)**：两张 SVG 的 mermaid 纯文字转写，**供写代码的 agent / 纯文本工具读取**（`flowchart` + 4 张 `sequenceDiagram` + `stateDiagram-v2`）；语义真值仍是控制链文档 §4 逐跳表 / §6 五场景
- [V2 实现规格与功能流程](architecture/roadmap/v2-implementation-spec.md)：**给实现者直接照着写代码的开工依据** —— 已冻结命名与消息字段表、模块/类清单、`TrafficGate` 状态机、逐步伪代码、Edge 仲裁伪代码、全场景功能流程、配置项、错误与竞态处理、实现顺序与自检清单
- [V3 云端平台与 Web 看板 · 版本任务书](architecture/roadmap/v3-cloud-web.md)：V3 范围与边界（只加通道与观察层）、交付批次 M0–M3、Edge 侧配合清单、契约不变式、文件级改动清单、TBD 关闭情况
- [V3 云端与 Web · 需求基线与实现规格](architecture/roadmap/v3-cloud-web-implementation-spec.md)：**V3 实现者的开工依据** —— FR/NFR 与验收标准、公网部署拓扑、两段式接入（enroll + presence）、判活三层、1 Hz 位姿通道、地图双向同步、数据表、broker 安全配置、存储选型判定
  - 决策依据：[ADR-0004 Cloud 部署在公网、Edge 单向出站](architecture/adr/0004-cloud-public-deployment-and-edge-outbound.md)
  - **字段级契约**：[`openapi-v3.yaml`](requirements/openapi-v3.yaml)（REST + `x-ws-events`）；DTO → 前端 ViewModel 的字段名映射见实现规格 §7.14
  - [V3 Web 看板可交互原型](assets/prototype/v3-web-prototype.html)：单文件 HTML（内嵌真实 `warehouse_01` 栅格地图），演示仓库切换、按比例的地图俯视图、1 Hz 位姿与插值帧、AMR 详情与 `goods_status` 四量、任务创建/进度/取消（搬运中二次确认）、离线降级。**静态模拟数据，不连接真实服务**

## 已确认关键决策

- 需求权威文档为 `docs/requirements/srs.md`。
- README 采用“V1 当前范围 + 未来愿景”结构。
- V1 暂不实现 Cloud Platform，采用 Edge 侧任务注入；**V3 起实现公网 Cloud Platform + Web 看板，规则见根目录 `AGENTS.md` §4**（单向出站、Edge 不新增监听端口、凭据不下发客户端）。
- 仿真实例字段统一使用 `instance_id`。
- V2 路权逻辑并入 `amr_behavior_manager`（**不设独立模块、不新建 ROS2 包**）；`amr_power_manager` 为 V2 独立模块。
- V2 路权专用 ROS2 topic 为 `traffic_request` / `traffic_response`；MQTT 为 `amr/{robot_id}/traffic_rights/request` / `response`，动作由 payload `op` 承载。
- V2 需求已纳入 [SRS](requirements/srs.md) 第 4.10 / 4.11 节（V0.20）。
- Cloud → Edge 任务使用 `robot_ids` 指定参与 AMR；Edge → AMR 只下发总量和货物列表。
- Edge → AMR 任务 Topic 为 `amr/{robot_id}/task`，共享进度 Topic 为 `warehouse/{warehouse_id}/task/{task_id}/state`。
- 共享进度消息必须包含 `goods_status`，按货物拆分搬运进度。
- AMR 搬运前通过 `amr/{robot_id}/task/goods/request` 申请，等待响应成功；正在搬运货物的 AMR 列表仅保存在 Edge 内部。
- AMR 通过 `amr/{robot_id}/task/status` 上报状态、完成和放弃；全部 AMR 异常时 Edge 上报任务级 `INTERRUPTED`。
- AMR 任务状态消息使用 `goods` 数组，支持一趟搬运多类货物。
- Edge HTTP 任务注入无鉴权；AMR 心跳 5 秒，Edge 超时判定 5 分钟。
- Edge 异常时 AMR 完成当前已获批搬运后停止，本地待补报写入 `pending_task_reports.json`，Edge 恢复后合并。
- Edge 通过 `amr/{robot_id}/task/status/ack` 确认 AMR 消息；AMR 收到 ACK 后清理本地待补报记录。
- `amr_agent` 与 `amr_behavior_manager` 通过 `task_command` / `task_event` 通信，并新增 TaskCommand/TaskEvent 消息。
- `map -> zone -> station -> location` 是货物点位映射关系；zone 使用 `goods_ids`，任务不携带 target 字段。
- V1 先假设所有 zone 均为货物相关区域。
- **V3 Cloud 部署在公网、Edge 在客户内网；链路只有 Edge 单向出站，Cloud 不反连 Edge**（ADR-0004）。所有 Cloud→Edge 的 HTTP 调用仅为同机调试，`EDGE_ALLOW_DIRECT_HTTP` 默认 `false`。
- V3 仓库发现采用 **Edge 自注册**（HTTPS `enroll` 换凭据 + MQTT retained `presence` 宣告上线），不用配置文件清单。
- V3 Cloud↔Edge 协议分工：HTTPS 只承担引导面（enroll/续期/吊销）与文件面（地图包/诊断包）；MQTT 5.0 承担控制面（任务 CREATE/CANCEL）与遥测面（位姿 1 Hz、任务状态）。跨公网只有 `warehouse/{id}/*` 一个粒度，不暴露机器人。
- V3 地图包**双向同步、由 Edge 判方向**，判等只认 `sha256`；两侧都改过时 Edge 赢，Cloud 保留旧版可回滚。
- V3 存储默认 SQLite（WAL），MySQL 仅作可选 profile，切换只改 `CLOUD_DB_URL`。

未确认事项继续以 TBD 记录，不在本索引中自行填充。
