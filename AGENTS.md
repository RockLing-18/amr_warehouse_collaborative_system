# AGENTS.md

本文件是 AMR 仓库的开发协作规则，所有后续文档修改和代码开发都应遵守。

## 1. 需求与版本边界

- 需求权威文档为 `docs/requirements/srs.md`。
- V1 只实现 SRS 中明确标记为 V1 且优先级为 Must 的需求。
- V2 及后续版本规划不得自动转化为 V1 开发任务。
- V1 不实现交通路权协调、电量管理、机械臂、视觉、完整 WMS/Web 平台。**Cloud Platform 与 Web 看板自 V3 起实现，规则见 §4**；不得再以「V1 不实现 Cloud Platform」为由拒绝 V3 相关改动。V2 的路权逻辑**并入 `amr_behavior_manager`（不设独立模块）**，电量管理由 `amr_power_manager` 承担。
- V3 与 V4 的边界：V3 只做「公网 Cloud Platform + Web 看板」以及 Edge 侧必要的配合逻辑；货箱物理挂载、机械臂、任何仿真 world / SDF / xacro 改动**一律不属 V3**（见 `docs/architecture/roadmap/v4-mobile-manipulation.md`）。

## 2. 文档规则

- 文档统一使用 Markdown。
- 架构文档位于 `docs/architecture/`，需求文档位于 `docs/requirements/`。
- 新增或修改接口、Topic、消息字段、状态机、数据模型时，必须同步更新 SRS、接口契约或架构文档。
- 尚未确定的事项必须标记为 TBD，并写明需要确认的具体问题。
- 不得为了“让文档看起来完整”而自行填充未知信息。
- 文档应区分：
  - 已确定的架构决策；
  - 已实现的代码能力；
  - 仅规划但尚未实现的能力。
- 文档状态统一使用 `Implemented / Partial / Planned` 标注。

## 3. 命名与接口规则

- AMR 行为编排模块统一使用 `amr_behavior_manager`。
- 仿真实例字段统一使用 `instance_id`。
- 机器人业务身份使用 `robot_id`。
- V1 使用 Edge 侧 HTTP API 注入任务；后续 Cloud 通过 MQTT 发布任务，Edge 订阅任务 Topic。
- 任务 MQTT Topic 使用 `warehouse/{warehouse_id}/task` 和 `warehouse/{warehouse_id}/task/status`，QoS 1。
- Edge → AMR 任务 Topic 使用 `amr/{robot_id}/task`，任务级共享状态 Topic 使用 `warehouse/{warehouse_id}/task/{task_id}/state`。
- Edge → AMR 任务共享状态必须包含 `goods_status`，按货物拆分 `total_quantity`、`in_progress_quantity`、`completed_quantity`、`pending_quantity`。
- `robot_ids` 不能为空；V1 暂不支持 Edge 自动选择参与 AMR。
- AMR 每次搬运前必须通过 `amr/{robot_id}/task/goods/request` 向 Edge 申请，等待响应成功后才能开始。
- 正在搬运货物的 AMR 列表属于 Edge 内部状态，不下发给其他 AMR。
- AMR 通过 `amr/{robot_id}/task/status` 定时上报任务状态，并复用该 Topic 上报 `CARRY_COMPLETED` 和 `CARRY_ABORTED`。
- AMR 任务状态消息中的货物使用 `goods` 数组表示，支持同一趟搬运包含多类货物。
- 仅当参与任务的全部 AMR 异常时，Edge 向 Cloud 上报任务级 `INTERRUPTED`。
- Edge 任务注入 HTTP API 无鉴权，允许局域网内调用，响应统一为 `code + msg + data`。
- AMR 任务状态每 5 秒上报一次；Edge 5 分钟未收到更新即视为异常。
- 目的地由 `goods_id + task_type` 映射，不在任务消息中下发具体坐标。
- Edge 异常时，AMR 完成当前已获批搬运后停止下一行动；本地待补报结果持久化到 `pending_task_reports.json`。
- Edge 恢复后从 SQLite 恢复任务状态，按幂等和时间戳合并 AMR 待补报结果。
- Edge 通过 `amr/{robot_id}/task/status/ack` 确认 AMR 状态/完成/放弃消息；AMR 收到 ACK 后清理本地待补报记录。
- `amr_agent` 与 `amr_behavior_manager` 通过 ROS2 Topic `task_command` 和 `task_event` 通信。
- 新增 `TaskGoods.msg`、`TaskGoodsStatus.msg`、`TaskCommand.msg`、`TaskEvent.msg`。
- 货物申请由 `amr_behavior_manager` 决策，`amr_agent` 负责 MQTT 请求；导航失败不自动重试。
- `map -> zone -> station -> location` 是货物点位映射关系；`zones.yaml` 中 zone 使用 `goods_ids`。
- 任务消息不携带 target zone/station/location，由 AMR 按 `goods_id + task_type` 推导。
- V1 先假设所有 zone 均为货物相关区域；非货物区域后续再增加字段区分。**V2 的窄道通行控制区走独立 `traffic_gates.yaml`，不改动 V1 的 `map -> zone -> station -> location` 层级与 `zones.yaml` / `stations.yaml` 的 `type` 取值。**
- JSON 消息字段使用 `snake_case`；任务状态枚举与 SRS 保持一致。
- AMR 内部 ROS2 Topic/Service/Action 名称统一定义在 `amr_common`。
- Cloud/Edge/AMR 相关 MQTT Topic 统一定义在 `common/mqtt/mqtt_topic.h`。
- AMR 内部使用 ROS2；AMR 与 Edge Server 使用 HTTP/MQTT；Simulation Manager 与 Edge Server 使用 WebSocket。
- 模块之间通过明确接口交互，避免直接依赖其他模块内部实现。
- 重要架构决策记录在 `docs/architecture/adr/`。
- **V2 路权模块归属（2026-11-20 定案）**：不设独立模块，实现为 `amr_behavior_manager` 包内的 `TrafficGate`（类 + BT 节点）。全仓文档与代码**不得再使用已废弃的独立交通模块命名**，避免实现者误以为存在独立进程 / ROS2 包。
- **V2 路权专用 ROS2 topic（2026-11-20 定案）**：`traffic_request`（常量 `amr_common::topic::TRAFFIC_REQUEST`，`amr_behavior_manager` → `amr_agent`）与 `traffic_response`（常量 `amr_common::topic::TRAFFIC_RESPONSE`，`amr_agent` → `amr_behavior_manager`）；消息 `amr_interfaces/msg/TrafficRequest.msg` / `TrafficResponse.msg`。**不得复用 `task_command` / `task_event`**。
- **V2 路权 MQTT topic（2026-11-20 定案）**：上行 `amr/{robot_id}/traffic_rights/request`，下行单播 `amr/{robot_id}/traffic_rights/response`；Edge 订阅 `amr/+/traffic_rights/request`。动作语义由 payload `op` 承载（`REQUEST` / `CANCEL` / `RELEASE`），**不采用动作分层 topic**。
- **V2 电量 topic（D 方案）**：`power_mode` / `power_level`，消息 `PowerMode.msg` / `BatteryState.msg`。
- **V2 窄道几何与权限判据（2026-11-22 第十三轮定案，V0.20）**：窄道数据为独立 `traffic_gates.yaml`（`resource_id` + 4 点凸 `polygon` + `wait_poses{l1,l2}`，每侧 ≥1），**不扩展** `zones.yaml` / `stations.yaml` 的 `type`、不新增 `NARROW` / `TRAFFIC_WAIT` / `side` 字段；点序冻结 `P1→P2` 端边 L1 / `P2→P3` 长轴 / `P3→P4` 端边 L2。主判据为 **AMR 中心点进出区域的 `inside` 边沿**（action feedback `current_pose` + 边沿检测 + 滞回；禁用 1 Hz `robot_pose`），**不是**跨线事件、不是 footprint；进入侧由 `dot(enter_pose - centroid, long_axis)` 符号确定并**在本次穿越周期锁存**，等待点在**同侧组内**就近选取且位于入口端边外侧。**全程不订阅 `plan`**，不设 `onPlan()` / `onPlanChanged()` / `D_trigger`；拉长 `L_pull` 自带提前量；改道释放语义由「出区边沿 / TTL」承接，无独立改道检测机制。`REQUESTING` 收 `GRANTED` 零动作，仅 `WAITING` 获批才重发 D。`MapInfo.msg` 加 `traffic_gates_yaml` 字段（地图包第 4 文件）；工具侧新建 `traffic_gates_editor` 两阶段（4 点 zone + 每侧 ≥1 等待点），复用 `ClickedPointReceiver` / `ZoneMarkerPublisher`，**不复用** `zone_editor` 节点本体 / `YamlZoneManager` / `ZoneInfo` / `selectZoneType()`。权威口径见 `.workbuddy/artifacts/traffic-gate-8-decisions-frozen.md`。
- **V2 图的可读文字版（2026-11-22）**：`docs/assets/v2-traffic-dataflow.svg` / `v2-traffic-sequence.svg` 两张图**仅供人类阅读**，写代码的 agent 读 `docs/` 时读不到图内文字；其纯文字等价物是 `docs/architecture/roadmap/v2-traffic-diagrams.md`（mermaid `flowchart` / `sequenceDiagram` / `stateDiagram-v2`）。**语义真值仍是 `v2-traffic-control-chain.md` §4 逐跳表与 §6 五场景**；新增或修改跨模块链路、topic、状态转移时，须同步「SVG + mermaid + 控制链文档」三处，避免图与文字口径分叉。
- **V2 地图包与等待点（2026-11-24 定案）**：`traffic_gates.yaml` 为地图包**可选第 4 文件**，缺失表示当前地图无窄道区域；`metadata.yaml` 键名用 `traffic_gate`。等待点位置由人工录入，允许在区域内 / 区域外但须位于真实窄道上游；工具侧按 `s=dot(p-centroid, long_axis)` **自动归档到 `l1` / `l2`**，`yaw` 由长轴派生、不人工填写。
- **V2 行为树与急停（2026-11-24 定案）**：行为树采用 BehaviorTree.CPP **v4** + Groot2；XML 放 `amr_behavior_manager/config/behavior_trees/`，自定义节点放 `src/`、头文件按需放 `include/`。V2 **不新增独立软件急停节点 / 接口**，急停语义由任务取消 / 异常路径的 `cancelNavigation()` + `cmd_vel` 归零承接。
- **V2 lease 语义（2026-11-24 定案）**：新建 `tbl_resource_lease`，`lease_ttl` 自 Edge 授权 `GRANTED` 时刻起算，默认 60 s、无静默续租；`PENDING` 超时 60 s；`queue_seq` 单调递增。

## 4. V3 · Cloud Platform 与 Web 看板规则

> 决策依据：[ADR-0004](docs/architecture/adr/0004-cloud-public-deployment-and-edge-outbound.md)。实现规格：[`v3-cloud-web-implementation-spec.md`](docs/architecture/roadmap/v3-cloud-web-implementation-spec.md)。REST 契约：[`openapi-v3.yaml`](docs/requirements/openapi-v3.yaml)。**本节与上述文档冲突时以本节为准，并同步修正文档。**

- **链路方向不可协商（2026-12-08 定案）**：Cloud 在公网、Edge 在客户内网 NAT 后，**只有 Edge 单向出站**——HTTPS 负责注册与文件，MQTT 负责核心交互。Cloud 永不主动连接 Edge：不做端口映射、不做 VPN 穿透、不做服务发现、不做轮询。任何 `Cloud → Edge` 的 HTTP 调用都是调试债，必须被 `EDGE_ALLOW_DIRECT_HTTP`（默认 `false`）包住；关掉它之后功能不得降级为不可用，这是 M0 的验收条件。
- **Edge 不得新增监听端口**。不接受「为了让 Cloud 拉数据，在 Edge 上再开一个 HTTP 服务」这类方案。
- **两段式接入**：① `POST /api/v1/edge/enroll`（`Authorization: Bearer <enrollment_token>`）换 MQTT 凭据；② 连上 broker 后向 `warehouse/{warehouse_id}/register` 发 retained 上线宣告。凭据缓存到 `edge_credentials.json`（权限 `0600`），重启只读缓存、不再 enroll；**凭据不得写日志、不得进任何 retained 消息、不得长期驻留环境变量**。
- **凭据不下发客户端**：浏览器与小程序一律走 Cloud HTTPS 代理，**禁止直连 MQTT**（含 MQTT over WebSocket）。MQTT 凭据一旦到客户端，等于放弃 ACL。
- **Topic 与常量**：跨公网 topic 固定为 `warehouse/{warehouse_id}/` 下的 `register`、`heartbeat`、`register/ack`、`robot/status`、`task`、`task/status`、`map/sync`；Edge 只订精确 topic，Cloud 用 `warehouse/+/...` 订阅。Edge 侧常量仍由 `common/mqtt/mqtt_topic.h` 定义，Cloud 侧维护一份镜像常量文件，**禁止在业务代码里手写字符串**。
- **MQTT 5.0 不可降级**：`clean_start=false` + `session_expiry_interval`、LWT 带 `will_delay_interval=5`、任务消息 `message_expiry_interval=600`。降到 3.1.1 会同时丢掉会话恢复与延迟遗嘱，离线一夜后重连就会执行过期任务。
- **Edge 进程内是两条独立 MQTT 连接**：`edge_server.yaml` 的 `mqtt` 段是 **Edge ↔ AMR 的本地 broker**（`amr/*`，凭据来自 `AMR_MQTT_PASSWORD`）；`cloud` 段是 **Edge → Cloud 公网 broker**（`warehouse/*`，凭据由 enroll 下发）。**不要把 `mqtt` 段当成 Cloud 连接去改**，也不要让两条链路共用 client_id、凭据或 topic 常量，详见规格 §7.2.8。
- **任务消息必须带 `op`**（`CREATE` / `CANCEL`），**缺省等价 `CREATE`**，保证 V1/V2 的 Edge 实现与既有测试不受影响。publish 成功 ≠ 受理：30 s 内无 `task/status` 回执标 `DELIVERY_UNKNOWN`；Edge 按 `task_id` 幂等，重复任务返回 41002 视为成功。
- **地图同步只认 `sha256`**：不比较时间戳（时钟漂移会误判方向）；两侧都改以 **Edge 为赢**；上传幂等返回 `deduplicated`；下载走 temp → 校验 → rename 原子替换，保留上一版 24 h 供回滚。
- **位姿不落库**：Edge 1 Hz **全量聚合**推送（不做增量），Cloud 只保内存快照 + 每 5 s 降频落库。1 Hz 位姿入库一年约 31.5 亿行——这是存储选型的硬约束，不是性能优化。
- **Web 鉴权**：单管理员口令（哈希放环境变量，不建用户表）+ `HttpOnly; Secure; SameSite=Lax` cookie + CSRF；只读分享链接绑定单仓库，写操作一律 403；**V3 不做 RBAC**。
- **技术栈固定**：Cloud = Python 3.11 + FastAPI + SQLAlchemy（SQLite WAL 默认，`CLOUD_DB_URL` 一行切 MySQL）+ `aiomqtt` / `paho-mqtt`；Web = Vue 3 + TypeScript + Vite + Pinia + Element Plus + Canvas 2D。**不得用 C++ 重写 Cloud**（论证见规格 §7.12），也不得把 Node 运行时带进生产（前端只产出静态文件）。
- **契约单一来源**：REST 以 [`openapi-v3.yaml`](docs/requirements/openapi-v3.yaml) 为准，WS 事件以同文件 `x-ws-events` 为准；字段全 `snake_case`，消息带 `schema` 版本号（如 `v3.robot.status.1`），加字段必须向后兼容、不得改既有语义。
- **仓库来自自注册**：不做仓库新增/编辑/删除界面，注册到达即出现；下线后保留展示（`offline`）不删数据。
- **与 §3 的鉴权边界**：Edge 的本地任务注入 HTTP API 仍无鉴权、仅限局域网；**该端口不得映射到公网**。Cloud 侧所有接口必须鉴权。
- **V3 不动仿真与机器人本体**：`git diff` 不得触碰 `data/`、`simulation_ws/`、`amr_description`；唯一例外是 `amr_agent` 上报周期参数化（`status_report_period_s=1.0` / `heartbeat_period_s=5.0`），字段、状态机、待补报机制均不变。

## 5. 开发规则

- 不为了统一风格而大规模重构现有代码。
- 不删除现有功能。
- 不擅自修改构建文件、依赖配置或业务代码，除非任务明确允许。
- 新增功能前应先完成对应文档和接口决策。
- 提交说明应关联需求编号、验收项和必要文档。
- 每次完成功能或文档后，必须说明“为什么这么实现”，包含设计动机、边界和取舍，便于面试表达和后续维护。

## 6. 当前 TBD 处理

- V1 的 Edge 任务注入入口已确定为 HTTP API。
- 任务相关 MQTT Topic、消息结构、QoS 和幂等字段已记录在接口契约和 ADR-0001。
- `task_state` 状态机已冻结。
- Edge 恢复后不自动继续，需人工或上层重新创建任务。
- Cloud Platform 形态已定案（2026-12-08）：公网部署、Edge 单向出站、MQTT 5.0 + HTTPS 两段式接入，见 §4 与 ADR-0004；实现规格见 `docs/architecture/roadmap/v3-cloud-web-implementation-spec.md`。V3 剩余开放项只有 TBD-033（演示证据归档），不影响代码。
- `amr_agent` CMake 中的 `amr_common` 依赖已补充。
- V2 已实现：路权仲裁（`TrafficGate` + Edge lease）、BT v4 + Groot2、电量真实化与自动回充 v1、电量日志、`cmd_vel` 归零兜底。
- V2 数值参数（`L_pull` / `lease_ttl` / 滞回 / 电量速率）采用调试默认值，生产值转 V3 联调实测。

在相关事项确认前，不得假设实现方式。
