# ADR-0004: Cloud 部署在公网、Edge 单向出站

## 状态

Accepted

## 日期

2026-12-08

## 背景

V3 引入 Cloud Platform 与 Web 看板，并明确 Cloud 可部署在公网云服务器、Edge 部署在客户内网。这一部署形态推翻了此前"Cloud 与 Edge 同机/同局域网、Cloud 可主动访问 Edge HTTP"的隐含假设：

- 设备侧永远在 NAT / 防火墙之后，不能要求客户做端口映射或提供公网 IP；
- 一旦按"Cloud 反连 Edge"设计，`GET /api/robots` 兜底、HTTP 代理取消任务、Cloud 下载地图包三条路径在真实部署中全部失效，且**失效时不报错**，只表现为"看板不动"，属于最难排查的一类缺陷；
- 客户 IT 最先问的是"要开哪些端口"，答不清楚项目就卡在审批。

同时，V2 已冻结 INV-10（Cloud 侧与 Edge 侧 broker 隔离、Cloud 不直接接触 AMR 侧 broker），需要在 V3 明确"两台 broker 之间到底怎么连"。

## 决策

1. **链路方向冻结为「Edge 单向出站」**：全链路不得存在 Cloud → Edge 的连接（HTTP 或 MQTT 均不允许）。Cloud 只能通过 Edge 主动上报的数据工作。
2. **Cloud 部署在公网，Edge 在客户内网**；客户侧只需放行 `443/tcp`（HTTPS）与 `8883/tcp`（MQTTS）两条出站。
3. **协议按数据特征分工**：
   - HTTPS 承担**引导面**（enroll / 续期 / 吊销）与**文件面**（地图包、诊断包）；
   - MQTT 5.0 承担**控制面**（任务下发、取消）与**遥测面**（位姿 1 Hz、任务状态）。
   - 判据：小而频繁、要双向、要离线可达 → MQTT；大而稀疏、一次性、要同步结果 → HTTPS。
4. **接入拆两段**：
   - ① `POST /api/v1/edge/enroll`（HTTPS，Bearer enrollment token）换 MQTT 凭据，凭据落盘缓存（`0600`），可轮换、可吊销；
   - ② MQTT retained `warehouse/{warehouse_id}/register` 宣告上线。
   - 两段失败后的恢复动作必须分开：`401/403` 停止重试并本地降级告警；`CONNACK` 认证失败删缓存重新 enroll。
5. **凭据只走 MQTT CONNECT 的 username/password**，不得出现在任何 retained 消息中（broker 会持久化整段 payload）。
6. **仓库发现采用 Edge 自注册**，不使用配置文件清单、不做仓库 CRUD 界面；注册到达即出现在 Web。
7. **判活三层**：retained `register`（发现）→ LWT retained `offline`（进程消失）→ 心跳/位姿超时 15 s（兜底）。Cloud 重启时对 retained 的 `sent_at` 做时效判定，超 15 s 标 `unverified` 而非 `online`；Edge 重连后**无条件重发** retained `register`。
8. **位姿为纯推送**：Edge 每 1 s 聚合推送 `warehouse/{id}/robot/status`（全量，不用增量）；不设 HTTP 拉取兜底，数据龄 3 s 标 `stale`、15 s 标失联。
9. **任务 CREATE 与 CANCEL 均走 MQTT** `warehouse/{id}/task`，由 payload `op` 承载；`publish` 成功不等于 Edge 受理，只有收到 `task/status` 才转受理态，30 s 无回执标 `DELIVERY_UNKNOWN`。
10. **地图包双向同步、方向由 Edge 判定**：两侧各存 `map_version` + `content_sha256`；**判等只认 `sha256`**（版本号是时间戳，受时钟漂移影响）；Cloud 更新则 Edge 下载、Edge 更新则上传、两侧都变则 **Edge 赢**（Cloud 旧版标 `superseded` 可回滚）。文件传输全部是 Edge 出站 HTTPS。
11. **不使用 EMQX Broker Bridge，改用 Edge 内应用层 `CloudLink`**：Bridge 只省一个 MQTT 客户端，省不掉「收到消息 → 调 `TaskService::createTask`」这段代码；应用层可单测、可打日志、可回放故障。
12. **Cloud 是可重建镜像，Edge 是唯一权威**：`cloud.db` 可从 Edge 数据与注册消息重建；状态冲突时以 Edge 为准，Cloud 只做标注。
13. **云端 broker 必须配置**：TLS 8883（不暴露明文 1883）、一机一密、ACL 锁定每个 Edge 只能触达 `warehouse/{自身 id}/#`、`session_expiry_interval` 与 `max_queued_messages`、data 卷持久化 retained。
14. **保留 V1 HTTP 注入接口与同机调试开关**：`POST /api/tasks` 等行为不变；`EDGE_ALLOW_DIRECT_HTTP` 默认 `false`，仅供本地开发，生产必须关闭。
15. **存储默认 SQLite（WAL）**，MySQL 作为可选 profile，切换只改 `CLOUD_DB_URL`，业务代码不做 SQLite 专属假设。

## 后果

- Edge 新增 `CloudLink`（enroll / 凭据 / 注册 / 心跳 / LWT / 1 Hz 聚合推送）与 `MapSync`（sha256 比对 / 上传下载 / 原子替换），这是 V3 的最大工作量，不是"加个 MQTT 客户端"。
- 客户无需开放任何入站端口，部署审批成本显著降低；代价是 Cloud 无法"点一下让 Edge 立刻刷新"，所有实时性依赖 Edge 的推送节奏。
- 所有 Cloud 侧状态必须带时间戳并在 UI 显示数据龄；Cloud 不可达时 Edge 继续跑本地任务（沿用 V2 的 `pending_task_reports.json`）。
- 地图同步存在"两侧都改过、Cloud 那份被推翻"的时刻，这是刻意取舍，需在 Web 侧以告警呈现并支持回滚。
- 换地图不做热更新与任务迁移：规定在无任务时进行，Web 加二次确认。
- EMQX 与 Cloud 均为单点：挂掉时 Web 与小程序不可用，但 Edge 与 AMR 不受影响。高可用（集群 + 负载均衡）与 mTLS 留 V4。
- 需要一套 enrollment token 的运维流程（人工发放、可吊销、临期提醒），否则新增仓库无法接入。
- **M0 的硬验收**：`EDGE_ALLOW_DIRECT_HTTP=false` 且 Cloud 无法访问 Edge 的网络条件下，注册 / 位姿 / 任务 / 地图同步全链路必须可用。此条不过，后续批次不予验收。
