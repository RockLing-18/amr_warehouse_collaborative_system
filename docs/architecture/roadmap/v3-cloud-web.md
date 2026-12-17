# V3 云端平台与 Web 看板 · 版本任务书

**Status:** Implemented（2026-12-17 **演示级验收通过、结案**；Web / Cloud server / Edge `CloudLink` 全部实现，Ubuntu 实机端到端联调完成，§9 验收总纲不可协商项全部通过。生产级 HA / TLS / 集群不在 V3 范围，见实现规格 §10 风险与待办）
**所属路线图:** [`../version-roadmap.md`](../version-roadmap.md)
**详细规格:** [`v3-cloud-web-implementation-spec.md`](v3-cloud-web-implementation-spec.md) ← **实现者从这份开始读**
**架构决策:** [`../adr/0004-cloud-public-deployment-and-edge-outbound.md`](../adr/0004-cloud-public-deployment-and-edge-outbound.md)
**版本主题:** 公网 Cloud Platform + Web 看板（**只加通道与观察层**）
**前置依赖:** V2 完成（资源仲裁、行为树、电量均可用）

---

## 0. 本版边界一句话

V3 = 云端（FastAPI）+ 公网 MQTT broker + Web 看板 + **Edge 侧为对接 Cloud 所必需的出站链路**。

**除此之外，Edge 业务逻辑、AMR 代码、仿真世界、地图包格式一律不动。** 本版不产生任何物理或仿真层面的可见变化——看板里 AMR 仍是空车，货物仍以 `goods_status` 数据变化体现（SRS D-026 / D-045 继续有效）；「货物物理存在」随货箱挂载整体移交 V4（见 V4 分册 2.1、3.4）。

### 0.1 改动分布（判断「这行代码该不该在本版写」的快速依据）

| 位置 | 本版是否改动 | 说明 |
| --- | --- | --- |
| `cloud_platform/` | **新增** | 本版主体：FastAPI 服务 + Vue3 前端 + compose |
| `edge_server/src/cloud/` | **新增** | `CloudLink`（enroll / 连接 / 注册 / 心跳 / 1 Hz 聚合推送）、`MapSync` |
| `edge_server/src/service/task_service.*` | **微改** | 只加「Cloud 订阅入口 → 按 `task_id` 幂等创建」，不改 V1 已有分支 |
| `edge_server/config/`、`.env` | **新增配置项** | 凭据走环境变量/缓存文件，不写明文 |
| `robot_ws/`（AMR 全部包） | **仅一处微改** | `amr_agent` 上报周期拆成 `status_report_period_s=1.0` / `heartbeat_period_s=5.0`（N1 已确认）；字段、状态机、待补报全不变 |
| `simulation_ws/`、`data/`（world / SDF / 地图包） | **不动** | 货箱模型与 `attach/detach` 已移交 V4 |
| 协议契约文档 | **只增不改** | 见 §6 |

---

## 1. 目标

把任务入口从 Edge 侧 HTTP 升级到云端 MQTT 发布（V1 HTTP 注入保留为兼容接口），提供一个**可按真实地图比例观察多仓库**的 Web 界面——让演示从「看日志」变成「看画面」，同时把 V1/V2 已验证的状态链路原样延伸到公网。

**与旧规划的差异（必须知道）**：本版最初的规划假设「Cloud 与 Edge 在同一个局域网，Cloud 可主动访问 Edge 的 HTTP 接口」。该假设在**客户内网 + 公网 Cloud** 的部署下不成立，V3 已按「**Edge 单向出站**」重做链路（见 §6 与 ADR-0004）。任何按旧假设写出的代码（Cloud 轮询 Edge、HTTP 代理取消任务、Cloud 下载地图包）在真实部署中都会静默失效。

---

## 2. 范围边界

### 2.1 In Scope

| 域 | 内容 |
| --- | --- |
| 接入 | Edge 注册（HTTPS `enroll` 换凭据 + MQTT retained `presence`）、心跳、LWT、冲突处理、凭据轮换与吊销 |
| Cloud | 注册表、位姿管道（1 Hz 订阅 + 数据龄分级）、任务命令（CREATE / CANCEL 均走 MQTT）、地图镜像与双向同步、WS 广播 |
| Web | 仓库选择、RViz 式俯视图（按真实比例、米制坐标、图层开关、AMR 实时位置）、AMR 详情、任务创建/进度/取消、健康条、告警、轨迹 |
| **Edge 配合** | `CloudLink` 出站链路 + `MapSync` + 任务幂等入口；**这是本版唯一触及既有代码的部分**，清单见 §4 |
| 协议 | MQTT 5.0（两端同为 `emqx/emqx:5.8.6`）、TLS 8883、一机一密 + ACL；HTTPS 只承担引导面与文件面 |
| 存储 | SQLite（WAL）为默认；MySQL 作为**可选 profile**，DSN 一行切换 |

### 2.2 Out of Scope（严格禁止）

| 不做 | 归属 |
| --- | --- |
| **Cloud 反连 Edge**（端口映射 / VPN 穿透 / 服务发现 / 主动 HTTP 探测） | 公网部署下不成立；跨 NAT 主动访问留 V4 |
| **客户端直连 MQTT**（含小程序） | 凭据落到客户端等于放弃 ACL；一律走 Cloud HTTPS 代理 |
| **货箱模型、`attach/detach`、载重影响动力学、货物物理可见** | V4 第一阶段（原 V3 台阶已整体移交） |
| 机械臂、夹爪、MoveIt、抓取动作、移动中操作 | V4 |
| **任何仿真世界 / SDF / xacro / 地图包格式改动** | 本版零改动；货箱随 V4 |
| 完整 WMS、历史报表/统计平台、多用户 RBAC、审批流 | SRS 8.4 更后 |
| 生产级高可用、EMQX 集群、多 Cloud 实例 | 需先解决"谁持有 MQTT 会话"，属 V4 |
| 高级调度（自动选机、任务优先级、排队策略） | SRS 8.3 / TBD-029（已定：不放宽） |
| 地图在线编辑、Web 端画窄道 | `traffic_gates_editor` 等本地工具 |
| 视觉识别算法、SLAM、路径规划算法 | 岗位与版本均不涉及 |
| 改变 V1/V2 已冻结的契约（`task_state` 枚举、`goods_status` 四量、ACK/待补报、ROS2 topic 名） | 冻结 |
| 删除 V1 的 `POST /api/tasks` 注入接口 | 必须保留为兼容接口 |

> **MySQL 的准确表述**：不是"禁止"，而是"**不默认**"。默认 SQLite，`docker compose --profile mysql` 可切；切换只改 `CLOUD_DB_URL`，业务代码不做 SQLite 专属假设。判定依据见规格 §7.11。

---

## 3. 交付批次

| 批次 | 内容 | 出口条件 |
| --- | --- | --- |
| **M0** | Edge `CloudLink`：enroll + 凭据缓存 + MQTT 5.0 连接 + retained 注册 + 5 s 心跳 + LWT + 1 Hz 聚合推送 + `MapSync` | `EDGE_ALLOW_DIRECT_HTTP=false` 且 Cloud 无法访问 Edge 时，注册/位姿/任务全链路可用 |
| **M1** | Cloud 核心：Enrollment + Registry + RobotStatusPipeline + TaskCommand + WsHub + Compose（EMQX 5.8.6 + TLS + ACL + 数据卷） | 单房间闭环：注册→在线→位姿→建任务→跑完 |
| **M2** | Web：仓库选择、地图渲染、AMR 详情、任务表单/列表/详情/取消 | ✅ 已完成并实机联调（规格 §9「地图与机器人」「任务」两组验收通过） |
| **M3** | 告警中心、轨迹、只读链接、诊断包 | ✅ 已完成（Web 展示/交互 + 服务端告警接口均实现并验收通过） |

> M0–M3 全部交付完成（2026-12-17 结案）。M0/M1 曾是真实数据联调的前置：注册与位姿推送是 Edge 侧能力，Cloud 再快也没有数据可吃。

---

## 4. Edge 侧配合清单（本版唯一触及既有代码的部分）

V3 对 Edge 的要求只有一句：**在不改变 V1/V2 已验证语义的前提下，把「云端能看见、能下发」这条出站链路补齐。**

### 4.1 必须实现

| 能力 | 触发 / 行为 | 失败处理 |
| --- | --- | --- |
| **enroll** | `POST /api/v1/edge/enroll`，Bearer enrollment token，换 MQTT 凭据（username / password / broker 地址 / 有效期） | `401` / 凭据被吊销 → **停手 + 告警**，禁止重试；网络错 / 5xx → 指数退避重试 |
| **凭据缓存** | 落盘 `0600`，启动优先读缓存，避免每次冷启动打 enroll | 缓存损坏/过期 → 删除后重新 enroll（与 401 的处置相反，必须分成两条分支） |
| **MQTT 连接** | 公网链路：MQTT 5.0 + TLS 8883，`clean_start=false` + `session_expiry`，`username/password` 走 CONNECT。**这是第二个 `MqttClient` 实例**，与本地 `mqtt` 段（Edge ↔ AMR，`amr/*`）并行、互不影响，见规格 §7.2.8 | 认证失败 → 删缓存重 enroll；断线 → 指数退避重连，**不阻塞** `TaskService` |
| **retained 注册** | 连上后发布 retained `warehouse/{id}/register`（宣告上线） | 收到 `register/ack` 拒绝（同名冲突）→ **停止重试并告警**，不得刷屏 |
| **心跳 + LWT** | `heartbeat` 5 s；CONNECT 时登记 will（`offline`，retain，`will_delay_interval=5 s`） | 进程崩溃由 broker 代发离线遗嘱；`kill -9` 走心跳超时兜底 |
| **1 Hz 聚合位姿** | 定时把**本仓库全部 AMR** 聚合成一条 `robot/status` 推送（不是每机一条） | 某台 AMR 数据陈旧时如实带 `stale` 标记，**不做外推** |
| **任务订阅** | 订阅 `warehouse/{id}/task`，`op=CREATE` 建任务、`op=CANCEL` 取消；缺省 `op` 视为 `CREATE`（兼容 V1 消息） | 按 `task_id` 幂等；撞 `41002`（已存在）**视为成功** |
| **任务状态上行** | 复用 V2 已有 5 s 上报链路，字段不改 | 沿用 V1 待补报 + ACK 清理（INV-03 / INV-09） |
| **MapSync** | 上传/下载前先比 `sha256`；**由 Edge 判方向**；两侧都改则 Edge 赢 | 下载走 temp → 校验 → 原子 rename；校验失败拒绝替换，继续用旧地图 |

### 4.2 Edge 明确不做

- **不新增任何监听端口**（无入站 HTTP、无入站 WS）——验收要能证明没有 Cloud→Edge 连接。
- 不引入 Broker Bridge：`CloudLink` 是应用层 MQTT 客户端（ADR-0004 决策 3）。
- 不把位姿写库、不做历史查询、不做聚合统计（位姿不落库，见规格 §7.11）。
- 不改 `task_state` 枚举、`goods_status` 四量、`status/ack` 与待补报语义。
- 不改 `amr/*` topic 的任何字段；公网不暴露机器人粒度 topic（INV-10）。

### 4.3 降级行为（断 Cloud 时）

| 场景 | 期望行为 |
| --- | --- |
| Cloud / broker 不可达 | 位姿停推（看板显示 `stale` → 离线）；**本地任务照常执行**；任务入口回退 V1 HTTP |
| 断线重连中 | 指数退避，最大间隔封顶；期间不丢本地任务、不阻塞导航 |
| 重连成功 | 重新发布 retained 注册；会话过期后 Cloud 侧按「新上线」重建快照，不补历史 |

---

## 5. 可选项（需单独确认后才纳入本版）

| 可选项 | 价值 | 边界 |
| --- | --- | --- |
| rosbag2 任务回放 | 面试时可"倒带"讲一次故障 | 需定义录制 topic 白名单与存储位置（TBD-033） |
| 自然语言任务入口 | 「把 A 区的红箱子搬到 B 区」→ LLM 解析成结构化 task → 走 Cloud 表单同一套校验 | **LLM 只做意图解析**；数量、`robot_ids`、点位约束全部由 Cloud/Edge 校验；解析失败回退表单；不得让模型做调度决策 |
| `/clock` 与 TF 时间同步实验 | 把 `nav2-tuning-notes.md` 第 4 节的隐患变成可演示实验 | 侵入性较高，建议先只做观测记录 |

> 「AprilTag / 色块校验货物」已随货箱挂载移交 V4 可选项——V3 不碰感知与物理。

---

## 6. 与 V1/V2 的契约关系（不变式复核）

V3 只在上层加通道，**不得改动**下列已冻结项：

| 编号 | 不变式 |
| --- | --- |
| INV-03 | 对外 `task_state` 上报周期、`status/ack`、待补报、取消语义不变 |
| INV-06 | 目的地由 `goods_id + task_type` 映射，任务消息不下发坐标 |
| INV-07 | `goods_status` 四量（`total` / `in_progress` / `completed` / `pending`）语义不变；**V3 不引入货物物理实体，四量仍是货物状态的唯一真值** |
| INV-09 | 待补报原子写入 + ACK 后清理不变 |
| INV-10 | Cloud 不直接接触 AMR 侧 broker；`amr/*` topic 永不过公网 |
| INV-11 | 仿真实例维度 `instance_id`、业务身份 `robot_id` 不混用 |
| V1 HTTP | `POST /api/tasks`、`GET /api/tasks/{id}`、`POST /api/tasks/{id}/cancel` 行为不变 |
| 选机 | `robot_ids` 非空，不支持自动选机（TBD-029 已定：不放宽） |

**新增的跨公网 topic 全部在「仓库」粒度**（`warehouse/{id}/*`），公网不暴露任何机器人粒度——这是刻意的隔离边界。

---

## 7. 文件级改动清单

| 类型 | 路径 | 说明 |
| --- | --- | --- |
| 新增 | `cloud_platform/`（当前仅 `.gitkeep`） | FastAPI 服务 + Vue3 前端；技术选型见规格 §7、§7.8 |
| 新增 | `edge_server/src/cloud/cloud_link.*`、`map_sync.*` | enroll / 凭据缓存 / 注册 / 心跳 / LWT / 1 Hz 聚合推送 / 地图同步 |
| 修改 | `edge_server/src/service/task_service.cpp` | 接收 Cloud 订阅入口的任务，按 `task_id` 幂等创建（撞 `41002` 视为成功） |
| 修改 | `edge_server/config/edge_server.yaml` | Cloud 侧连接配置；**凭据走环境变量/缓存文件，不写明文** |
| 可选 | `robot_ws/src/amr_agent/` | 仅上报参数化：拆 `status_report_period_s`（默认 5.0）与 `heartbeat_period_s`（5.0）；**不实现则本版不做任何 AMR 改动**（N1 待确认，见 §10） |
| 新增 | `cloud_platform/docker-compose.yml` | EMQX 5.8.6（TLS 8883 + 数据卷）+ Cloud + 可选 MySQL profile |
| 修改 | `.env.example`、`edge_server/scripts/run_edge_server.sh` | 新增 `CLOUD_API_BASE`、`CLOUD_ENROLL_TOKEN` 等占位；**必须清除现有真实密码** |
| 修改 | `interface-contract.md` | 新增 V3 Cloud↔Edge 章节（enroll / presence / 心跳 / 聚合位姿 / 任务 op / 地图同步） |
| 修改 | `srs.md` 8.4 节 + TBD 表 | 关闭 TBD-017 / 026 / 027 / 029；TBD-028 移交 V4 |
| 修改 | `README.md`、`docs/assets/architecture.svg` | Cloud 层由虚线变实线；标注公网/内网边界 |
| **禁止改动** | V1 HTTP 路由行为、`task_state` 枚举、`goods_status` 四量、ACK/待补报、`amr_common` 常量语义 | 冻结 |
| **禁止改动** | `data/`、`simulation_ws/`、`robot_ws/src/amr_description`、地图包格式 | 货箱与物理移交 V4 |

---

## 8. 文档同步清单

| 文档 | 动作 | 状态 |
| --- | --- | --- |
| `docs/architecture/roadmap/v3-cloud-web-implementation-spec.md` | 新建（需求 + 框架 + 数据模型 + 部署） | 已完成 |
| `docs/architecture/adr/0004-cloud-public-deployment-and-edge-outbound.md` | 新建 ADR | 已完成 |
| `docs/requirements/interface-contract.md` | 新增 V3 Cloud↔Edge 链路章节 | 已完成（§9） |
| `docs/requirements/srs.md` | 8.4 节标注 V3 范围；关闭 TBD-017/026/027/029；TBD-028 移交 V4 | 已完成 |
| `docs/architecture/roadmap/v4-mobile-manipulation.md` | 接收货箱模型与 `attach/detach`（原 V3 §4 台阶） | 已完成 |
| `docs/architecture/adr/README.md`、`docs/README.md`、`version-roadmap.md` | 索引与版本表更新 | 已完成 |
| `docs/assets/prototype/v3-web-prototype.html` | 可交互 Web 原型（内嵌真实地图，静态模拟数据） | 已完成 |
| `cloud_platform/web/` | Vue 3 + TS 正式 Web 工程：REST/WS 客户端、演示适配层、地图 Canvas、任务与仓库交互、单元测试 | 已完成并实机联调 |
| `docs/architecture/system.md` | Cloud 由规划层变为设计完成层；公网/内网边界示意 | 已完成（V3 状态已更新为 Implemented） |
| `docs/development/build-run.md` | Cloud / broker / Web 启动步骤与凭据配置 | 已完成（含一次性 MQTT 凭据配置） |
| `README.md`、`docs/assets/architecture.svg` | 版本范围与架构图 | 已完成 |

---

## 9. 验收总纲

完整清单见规格 [§9](v3-cloud-web-implementation-spec.md#9-验收清单v3-web-部分)，共 5 组。此处只列不可协商的 9 条。

> **验收结论（2026-12-17）**：以下 9 条由项目所有者在 Ubuntu 实机环境逐项验证通过，V3 演示级验收完成。生产级 HA / TLS / 集群见实现规格 §10，不在 V3 范围。

- [x] `EDGE_ALLOW_DIRECT_HTTP=false` 且 Cloud 无法访问 Edge 的网络条件下，注册 / 位姿 / 建任务 / 取消 / 地图同步全部可用（**含抓包或日志验证无 Cloud→Edge 调用**）。
- [x] `kill -9` Edge ≤ 15 s 判离线；重启 ≤ 10 s 恢复；注册表始终 1 行、无重复。
- [x] 同名 `warehouse_id` 第二个实例被拒（走 `register/ack`），列表不重复、双方日志不刷屏重试。
- [x] 重复投递同一 `task_id` 不产生重复任务；`publish` 成功但无回执 30 s 后标 `DELIVERY_UNKNOWN`（不是 `FAILED`）。
- [x] 地图 `sha256` 不一致能自动收敛；损坏包被拒绝替换、继续用旧地图。
- [x] 断 MQTT 后 3 s 变黄 `stale`、15 s 变灰失联；全程无 HTTP 拉取、无位置外推。
- [x] **本版对仿真本体零改动**：`git diff` 不触碰 `data/`、`simulation_ws/`、`amr_description`；V1/V2 验收场景可原样回归（`amr_agent` 仅上报周期 1 s 一处改动）。
- [x] 连续 10 次 `robot/status` 间隔 ≤ 1.2 s，看板位置平滑无跳变；心跳仍 5 s、Edge 判活阈值不变。
- [x] 未登录访问任何 `/api/v1/*` 返回 401；只读链接无法下发 / 取消任务（403）；口令与 MQTT 凭据均不出现在浏览器可见响应中。

---

## 10. 本版本 TBD

| 编号 | 问题 | 状态 |
| --- | --- | --- |
| TBD-017 | Cloud Platform 形态（CLI / HTTP 脚本 / FastAPI） | **已关闭（2026-12-08）**：FastAPI + Vue3 单页应用，理由见 ADR-0004 |
| TBD-026 | Web 技术栈与部署 | **已关闭**：Vue 3 + TS + Vite + Pinia + Element Plus + Canvas 2D，与 Cloud 同源部署 |
| TBD-027 | 双 EMQX 连接细节 | **已关闭**：Edge 内 `CloudLink` 作为 MQTT 客户端**直连云端 broker**（应用层桥接，不用 Broker Bridge），且仅出站 |
| TBD-029 | 云端是否改变选机语义 | **已关闭**：不放宽，仍要求 `robot_ids` 非空 |
| TBD-028 | 货箱模型与挂载（模型来源 / 插件 / 载重是否影响动力学） | **已移交 V4（2026-12-08）**，不在 V3 范围；V4 第一阶段开工前需定 |
| TBD-033 | 演示与证据归档（rosbag2 白名单、录像路径） | 仍开放（可选项依赖） |
| — | N1 · `amr_agent` 上报是否改 1 s | **已关闭（2026-12-08 第七轮）**：改成 **1 s**。拆 `status_report_period_s=1.0` / `heartbeat_period_s=5.0`，见规格 §6.3、§7.13.1 D2 |

---

## 11. 为什么这么实现（取舍）

- **先定部署形态，再定协议**：Cloud 在公网、Edge 在内网，是所有后续设计的约束源。先做协议再想部署，必然写出"Cloud 主动连 Edge"的链路，上公网当天整条状态通道失效，而且失效时不报错、只表现为"看板不动"。
- **不用 Broker Bridge，用应用层 `CloudLink`**：桥接**省不掉**「收到消息 → 调 `TaskService::createTask`」这段代码，只省一个 MQTT 客户端；而应用层能单测、能打日志、能回放故障，对面试项目比少写 200 行更值。
- **注册拆两段**：`enroll` 失败（401）与 `CONNECT` 失败（密码轮换）的恢复动作相反——前者该停手告警，后者该删缓存重 enroll。混成一段就写不出这两条分支，最终表现为"Edge 反复重试把 Cloud 日志刷爆"。
- **凭据不进 payload**：`register` 是 retained，broker 会持久化整段报文，等于把密码写进 broker 且任何有订阅权的客户端都能读。凭据只能走 CONNECT。
- **地图"Edge 赢"**：地图是给 AMR 跑的，Edge 上那份才是真正在执行的那份。Cloud 覆盖 Edge 会出现"看板显示新地图、车按旧地图跑"的错位，比地图旧一版危险得多。Cloud 保留旧版可回滚。
- **位姿不留 HTTP 兜底**：公网下它执行不了；留着会让人误以为有保底，从而省掉 UI 的数据过期提示——那是更严重的问题（把"数据停了"误判成"车停了"）。
- **默认 SQLite 而非 MySQL**：V3 一年约 300 万行、库 < 1 GB，单进程写，SQLite WAL 无任何指标触到瓶颈；而演示环境多一个容器、多一份备份、冷启动多 10–20 s 是实打实的成本。真正会压垮存储的不是 MySQL 能解决的（1 Hz 位姿落库 = 31.5 亿行/年），正确做法是**不落库**。
- **Web 只做观察窗 + 两个写操作**：SRS 8.4 的完整 WMS 一旦开做就范围失控；只读看板 + 建/取消任务已能让演示"从看日志变成看画面"。
- **货箱挂载整体移出 V3**：本版三件事（公网链路、云端服务、Web 渲染）串在同一条数据链上，可以一次验收；货箱挂载是 Gazebo 物理插件问题，与链路零交集，混进来会让"主线能否演示"取决于一个插件能否编译通过。而且 V4 无论如何都要改挂载触发点（由臂动作触发，而非状态推进），提前做的部分会被改掉一半。原来"货箱先于机械臂以降低变量数"的理由仍然成立，只是这个台阶落到 **V4 的第一阶段**，不再占一个版本。
