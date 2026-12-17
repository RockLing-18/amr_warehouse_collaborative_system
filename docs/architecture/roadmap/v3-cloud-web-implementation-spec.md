# V3 云端与 Web · 需求基线与实现规格

**Status:** Partial（2026-12-09：Web、Cloud server、Edge `CloudLink` 均已实现并通过自动化契约校验；真实 EMQX 5.8.6 + Edge 端到端联调、Edge C++ 全量编译、生产证书与 MySQL 实跑仍待完成）
**所属路线图:** [`../version-roadmap.md`](../version-roadmap.md)
**版本任务书:** [`v3-cloud-web.md`](v3-cloud-web.md)
**架构决策:** [`../adr/0004-cloud-public-deployment-and-edge-outbound.md`](../adr/0004-cloud-public-deployment-and-edge-outbound.md)
**日期:** 2026-12-08

**本文用途：** Cloud Platform 与 Web 端的**唯一开工依据**。需求编号（`FR-W` / `FR-M` / `FR-T` / `FR-S` / `NFR`）为 V3 分册内部编号，**不复用也不覆盖** `srs.md` 的 `FR-0xx` 编号体系；两者冲突时以 `srs.md` 为准，`interface-contract.md` 定义线上格式。

**相对早期内部草稿的结构性差异（这些是本节最容易被按老经验做错的地方）：**

1. **Cloud 部署在公网、Edge 在客户内网**：链路只有「Edge 主动出站」一个方向，**Cloud 不反连 Edge**（ADR-0004）。
2. 注册拆成 **HTTPS `enroll`（换凭据）+ MQTT `presence`（宣告上线）** 两段。
3. 所有「Cloud → Edge HTTP」被删除或降级为**仅同机调试**（含位姿兜底、取消任务、地图下载、健康探测）。
4. **地图包双向同步**，由 Edge 比对 `sha256` 后决定上传还是下载。
5. 云端 broker 补齐 TLS / ACL / 持久会话配置清单；MQTT 版本固定 **5.0**（两端同为 `emqx/emqx:5.8.6`）。

---

## 0. 设计要点（先看这 12 条）

> 这一节是全篇的结论摘要。实现时的硬约束是第 1、3、4、6、11、12 条；第 2、5、7、8、9、10 条更容易被实现者按习惯做错。

1. **部署形态先定，它决定了后面所有设计**：Cloud 部署在**公网**，Edge 在客户内网（NAT/防火墙之后）。因此链路只有「Edge 主动出站」一个方向，**Cloud 永远不反连 Edge**。「Cloud 轮询 `/api/robots`」「HTTP 取消任务」「Cloud 下载地图包」三处都建立在反连假设上，**一律不实现**。
2. **仓库是全局上下文，不是页面参数**：未选仓库不允许做任何操作；选中后所有接口、WS 订阅、地图缓存、任务列表都以 `warehouse_id` 为作用域。多仓库 = 一个 Cloud + N 个 Edge，Edge 自注册（不写 `warehouses.yaml`、不做 CRUD 界面）。
3. **注册拆两段，不能混成一件**：**HTTPS `enroll` 换 MQTT 凭据**（认证"你有权接入"，可吊销/轮换/缓存）+ **MQTT retained `register` 宣告上线**（"我是谁、我有什么"）。凭据 401 去重新 enroll，进程重启只重发 register——两种恢复路径必须分开。详见 §7.2。
4. **协议分工按数据特征切，不按习惯切**：`HTTPS` 只承担**引导面**（enroll/续期/吊销）与**文件面**（地图包、诊断包）；`MQTT 5.0 QoS 1` 承担**控制面**（任务下发/取消/路权）与**遥测面**（位姿 1 Hz、任务状态）。**不把地图包塞 MQTT，也不把 1 Hz 位姿走 HTTP。**
5. **地图按真实比例渲染**：用 `map.yaml` 的 `resolution=0.05`、`origin=[-6.02,-5.48,0]` 和 PGM `215×195` 计算，1 m = 20 px（缩放前）；坐标轴、比例尺、鼠标世界坐标都要有。**不渲染代价地图/膨胀层。**
6. **位姿纯推送，不再有 HTTP 兜底**：Edge 每 1 s 聚合推 `warehouse/{id}/robot/status`，Cloud 订阅转发。`GET /api/robots` 在公网下打不通，**已从"兜底路径"降级为"仅同机调试"**（`EDGE_ALLOW_DIRECT_HTTP=true` 时可用）；推送中断时 Cloud 只能标"数据过期"，不能伪造。实机真实上限仍是 5 s（`amr_agent` 心跳 5 s），1 Hz 化清单见 §7.6。
7. **地图包双向同步，方向由 Edge 判**：Cloud 与 Edge 各存「`map_version` + `content_sha256`」，Edge 在启动/地图变更时比对——Cloud 新→Edge 下载，Edge 新→Edge 上传，一致→不动，两侧都变→**Edge 赢**（Edge 上那份才是 AMR 实际在跑的）。传输全部是 Edge 出站 HTTPS。详见 §7.5。
8. **任务字段完全对齐 V2**：`task_type(LOAD/UNLOAD)` + `robot_ids[]` + `goods[{goods_id, quantity}]`，可选 `unload_zone_priority`；数量不做库存校验（假设无限），但仍要求 `quantity > 0`。
9. **存储用 SQLite（WAL）**：V3 的表总量 < 300 万行/年、单表 < 200 万行，SQLite 绰绰有余；**前提是不把 1 Hz 位姿历史落库**（落库则 10 仓/年约 31 亿行，那时该上的是时序库，不是 MySQL）。DSN 走 SQLAlchemy，可一行切 MySQL，判定依据见 §7.11。
10. **轨迹 = 位姿历史折线**：Cloud 内存环形缓冲（每 AMR 最近 300 点），前端开关后画线，不落库、不参与业务判断、切仓库即清空、重启即丢。定义见 FR-M-08。
11. **浏览器与小程序都不直连 Edge、也不直连 broker**：Cloud 是唯一入口，Web 只调 `/api/v1/*` 与一条 WS。**MQTT 凭据绝不下发到客户端**——一旦下发，等于把"能往任意 topic 发消息"的能力交给用户，ACL 再严也挡不住改 JS。
12. **Cloud 收不到 ≠ AMR 停了**：公网会抖。所有状态必须带 `updated_at`，UI 显示"3 秒前"；Cloud 不可达时 Edge 继续跑本地任务（V2 的 `pending_task_reports.json` 即为此设计）。这条守住，"Edge 是权威、Cloud 是可重建镜像"才成立。

---

## 1. 范围与角色

| 项 | 内容 |
| --- | --- |
| 使用者 | 单一操作员（仓管/演示者）；V3 不做多角色与审批流 |
| 使用场景 | ① 演示：切仓库 → 看地图与 AMR → 下发任务 → 看进度；② 排障：判断是 Edge 离线、任务卡住还是 AMR 异常 |
| 端 | 桌面浏览器（Chrome/Edge 最新两个大版本），最小 1280×720。**架构上预留小程序**（同一套 Cloud API + 只读/轻操作视图），但 V3 不实现小程序前端 |
| 部署 | Cloud 在公网（云服务器），Edge 在客户内网；**客户只需放行 443 与 8883 出站** |
| 不包含 | 移动端 App 本体、完整 WMS、历史报表、机械臂；货箱模型与物理挂载已移交 V4 |

---

## 2. 功能需求

优先级：**M** = V3 必须；**S** = 应该（时间允许就做）；**C** = 可选（演示加分）。

### 2.1 仓库上下文（FR-W）

| ID | 需求 | 优先级 | 验收标准 |
| --- | --- | --- | --- |
| FR-W-01 | 仓库选择器：列出**已注册**仓库，显示 `warehouse_id`、名称、在线状态、AMR 数、地图版本、最后上线时间 | M | 启动一个 Edge，≤ 10 s 内出现在列表且为在线；无需刷新页面（WS 推送） |
| FR-W-02 | 未选仓库时进入选择页，**不展示任何空看板**；看板/任务页做路由守卫 | M | 直接访问 `/w/xxx/overview` 且 xxx 不存在 → 回到选择页并提示 |
| FR-W-03 | 选择写入 URL：`/w/{warehouse_id}/overview`；刷新/分享链接保持同一仓库 | M | 复制 URL 到新标签页打开，落在同一仓库同一页 |
| FR-W-04 | 记住上次选择（localStorage），下次进入自动跳转 | S | 关闭浏览器重开，直接进上次仓库 |
| FR-W-05 | 切换仓库时彻底清理上一仓库状态：WS 订阅、定时器、地图缓存、选中 AMR、任务筛选、轨迹缓冲 | M | 连续快速切换 5 次，不出现"上一仓库的 AMR 出现在新地图上"；内存不持续增长 |
| FR-W-06 | 仓库离线仍可进入，但全页降级：数据置灰、显示最后同步时间、**禁用建任务/取消** | M | 停 Edge 后 15 s 内列表转离线；进入后建任务按钮 disabled 且有原因提示 |
| FR-W-07 | **Edge 自注册**：Edge 启动即向 Cloud 注册（仓库 ID、名称、HTTP 地址、地图版本、能力集、实例 UUID）；正常退出/异常崩溃都要能反映为离线 | M | 杀进程（不给退出机会）后 ≤ 15 s 变离线；重启后 ≤ 10 s 恢复在线且不产生重复行 |
| FR-W-08 | **注册冲突与准入**：同一 `warehouse_id` 被不同 `edge_instance_id` 注册时，不静默覆盖——后注册方被拒并告警，先注册方保持服务 | M | 起两个同名 Edge，第二个注册失败，Web 列表仍只有 1 行且有冲突提示 |

### 2.2 地图与机器人（FR-M）

| ID | 需求 | 优先级 | 验收标准 |
| --- | --- | --- | --- |
| FR-M-01 | 地图按真实比例渲染，支持缩放（0.5×–8×）、平移、复位、适应窗口 | M | 地图上 10 m 距离与左下角比例尺一致，误差 ≤ 1 px |
| FR-M-02 | 米制坐标：1 m 网格线、每 5 m 刻度标签；鼠标悬停显示世界坐标 `(x, y)` | M | 鼠标指向某站点 WORK 点，读数与该站点 `pose` 误差 ≤ 0.05 m |
| FR-M-03 | 图层（可开关）：① 占据栅格底图 ② 墙体线（`walls.yaml`）③ 区域（LOAD/UNLOAD/STORAGE/IDLE，不同色 + 名称）④ 站点（WORK/WAIT）⑤ 窄道控制区（`traffic_gates.yaml`）与等待点 ⑥ AMR。**不含膨胀层/代价地图** | M | 6 个区域、6 个站点、1 条窄道全部可见；关闭图层后不再绘制 |
| FR-M-04 | AMR 图标：位置 + yaw 朝向；按状态着色（空闲/任务中/充电/低电/离线）；带 `robot_id` 标签；电量以徽标或环形显示 | M | 制造 3 种状态，颜色与图例一致；yaw 朝向与 RViz 一致（0 = +x） |
| FR-M-05 | 位姿刷新：**唯一通道为 Edge 1 Hz 推送**（`warehouse/{id}/robot/status` 聚合消息）；1 s 帧间做轻量插值（可关闭）；数据龄 > 3 s 标 `stale`（黄 + "xs 前"），> 15 s 标"失联"（灰 + 问号，位置停止更新），**绝不外推、绝不走 HTTP 拉取** | M | 机器人移动时视觉连续无跳变；断 MQTT 后 3 s 变黄、15 s 变灰；恢复后 ≤ 2 s 转正常 |
| FR-M-06 | 点击 AMR 打开详情抽屉：`robot_id`、`instance_id`、状态、电量、是否充电、当前任务（可跳转）、位姿、最后更新时间、（可选）当前占用窄道/充电点 | M | 点击后 200 ms 内打开，字段与 Edge `tbl_robot_status` 一致 |
| FR-M-07 | 比例尺 + 固定方向（不随地图旋转）+ 图例 | M | 缩放后比例尺数值同步变化 |
| FR-M-08 | **AMR 轨迹**：最近 5 分钟位姿点连成的折线，带起点标记与"越新越深"渐变；按 AMR 单台开关，默认关；切换仓库/刷新页面即清空 | M | 让一台车跑一趟，能看到它走过的完整折线且与实际路径重合；不随 AMR 移动产生"拖影"（历史点静止） |

**地图渲染公式（实现口径）：**

```
像素/米  base = 1 / resolution = 20 px/m
屏幕坐标 sx = (x - origin_x) * base * zoom + pan_x
屏幕坐标 sy = (H - (y - origin_y) / resolution) * zoom + pan_y   // PGM 行 0 在上，需翻转 y
```

> 已核实真实数据：`resolution=0.05`、`origin=[-6.02,-5.48]`、PGM `215×195` → 地图范围 `x∈[-6.02, 4.73]`、`y∈[-5.48, 4.27]`，与 `zones.yaml` 坐标范围吻合。

### 2.3 任务（FR-T）

| ID | 需求 | 优先级 | 验收标准 |
| --- | --- | --- | --- |
| FR-T-01 | 建任务表单：`task_type`（LOAD/UNLOAD）、`robot_ids` 多选、`goods[]` 多行（货物 + 数量）、可选 `unload_zone_priority` | M | 缺任意必填项不能提交，错误定位到具体字段 |
| FR-T-02 | 货物目录来自当前仓库地图 `zones.yaml` 的 `goods_ids` 去重；显示货物 ID 与其所属区域类型；假设数量无限，不做库存校验，`quantity` 限 1–999 | M | 本仓库实际生成 `A`、`B` 两项；切仓库后目录随之变化 |
| FR-T-03 | AMR 选择：只列当前仓库的 AMR，展示状态与电量；**离线不可选**，低电/充电中可选但给警示 | M | 停一台 AMR，其选项 disabled 且提示"离线" |
| FR-T-04 | 提交前摘要确认（仓库 / 类型 / AMR / 货物 / 数量）；提交带 `Idempotency-Key`，返回 `task_id` 并跳详情 | M | 连点 5 次只产生 1 个任务（`tbl_task` 1 行） |
| FR-T-05 | 任务列表：状态筛选、分页、按更新时间倒序；列含 `task_id`、类型、状态、AMR、进度（已完成/总数）、创建时间 | M | 1000 条数据翻页 < 300 ms |
| FR-T-06 | 任务详情：状态、四量汇总、每货物进度条、参与 AMR 状态、事件时间线（状态 + 原因 + 时间） | M | 时间线与 `tbl_task_event` / 状态回传一致，顺序不倒 |
| FR-T-07 | 取消任务：二次确认；只有非终态可取消；成功/失败均有明确提示，不静默 | M | 取消后 5 s 内列表与详情变 `CANCELLED`；重复取消返回"已终态"提示 |
| FR-T-08 | 任务进度实时：状态变化走 WS；列表页每 10 s 拉一次列表兜底（**Web→Cloud 的 HTTP，与 Edge 无关**） | M | 关掉 WS 后仍能在 10 s 内看到状态变化 |

### 2.4 补充需求（可用性/可观测性，已确认纳入 V3）

| ID | 需求 | 优先级 | 为什么值得加 |
| --- | --- | --- | --- |
| FR-S-01 | **全局健康条**：Cloud / broker / 当前 Edge / 最后同步时间，四段状态 | M | 演示时"哪里断了"一眼可见；也是排障入口，面试可讲 |
| FR-S-02 | **数据新鲜度**：时间显示"x 秒前"；超过阈值转黄/红；不把 20 s 前的数据当实时 | M | 直接回应"实时性"质疑，比堆功能更能体现工程判断 |
| FR-S-03 | **操作反馈与审计**：每个写操作 toast + 服务端 `command_log`；错误提示带 `request_id` | M | 写操作只有两个，做扎实成本低；排障时能对应日志 |
| FR-S-04 | **完整空态/错误态**：无仓库、无任务、无 AMR、地图加载失败、仓库离线、权限失效，各有明确界面与重试 | M | 避免"白屏 = 项目没做完"的第一印象 |
| FR-S-05 | **告警中心（简版）**：低电、任务 FAILED/INTERRUPTED、Edge 上下线、注册冲突 → 列表 + 未读数（不做外部推送） | M | 把 V2 的电量与异常变成可见产出；停 Edge 后 15 s 内出现"离线"告警 |
| FR-S-06 | **地图版本变更提示**：注册/心跳里的 `map_version` 变化时提示"地图已更新，点击刷新" | S | 避免浏览器画着旧地图配新坐标，产生"位置飘了"的错觉 |
| FR-S-07 | **深链**：任务详情、AMR 详情可直接分享 URL | S | 演示时可精准跳转；排障时同事能直接打开 |
| FR-S-08 | **只读演示模式**：带 token 的只读链接，可看不可操作 | C（已确认做，排 M3 之后） | 面试时可把链接发给对方看，不必给账号 |

---

## 3. 非功能需求（NFR）

| ID | 指标 | 目标 |
| --- | --- | --- |
| NFR-01 | 仓库切换 | 选择后 ≤ 1 s 完成地图与机器人切换 |
| NFR-02 | 首屏 | 本地环境 ≤ 2 s（含地图 PNG） |
| NFR-03 | 位置延迟 | **1 Hz 模式 ≤ 2 s**（AMR 1 s 上报 + Edge 1 s 推送）；5 s 模式下 ≤ 7 s（5 s 上报 + 1 s 推送 + 1 s 转发）；插值不增加延迟 |
| NFR-04 | 渲染性能 | 单仓库 10 台 AMR，Canvas ≥ 30 fps（中端笔记本） |
| NFR-05 | 规模 | **≥ 5 个仓库注册在线**（注册制，不设硬上限）；单仓库任务列表 1000 条可翻页 |
| NFR-06 | 断线恢复 | 浏览器 WS 自动重连 ≤ 5 s；重连后 ≤ 2 s 数据恢复；Cloud 重启后 ≤ 5 s 通过 retained 注册重建仓库列表 |
| NFR-07 | 一致性 | 切换仓库后不得出现跨仓库数据（0 容忍） |
| NFR-08 | 可访问性 | 状态不能只靠颜色区分，必须同时有文字/图标 |
| NFR-09 | 安全 | 所有 Web 接口需登录；写操作校验 CSRF；**MQTT 凭据只存在 Edge 本地（0600）与 Cloud 哈希库，绝不下发到浏览器/小程序**；浏览器拿不到 Edge 地址，也拿不到 broker 地址 |
| NFR-10 | 可复现 | 一条命令起 Cloud + broker（Compose）；`.env.example` 只含占位值 |
| NFR-11 | 仓库发现 | Edge 注册到 Web 可见 ≤ 10 s；崩溃到离线可见 ≤ 15 s；重启不产生重复记录 |
| NFR-12 | 存储 | 单库文件 < 1 GB（V3 容量）；列表/详情查询 p95 < 50 ms；切换 DSN 后可跑 MySQL 8 无需改代码 |
| NFR-13 | 轨迹开销 | 每 AMR 300 点 × 10 台 ≈ 内存 < 1 MB/仓库；轨迹不落库、不入 WS 历史，仅单台按需拉取 |
| NFR-14 | 公网安全 | **生产部署必须 TLS**（MQTTS 8883 + HTTPS 443），明文端口不对外；ACL 每 Edge 只能触达自身 `warehouse/{id}/#`；`EDGE_ALLOW_DIRECT_HTTP` 生产必须 `false` |
| NFR-15 | 单向可达 | **全链路不得存在 Cloud→Edge 的连接**（HTTP/MQTT 均不许）；在只放开出站的网络环境下必须能完整工作 |
| NFR-16 | 地图一致 | 两侧 `sha256` 不一致时会自动收敛，耗时 ≤ 30 s（50 MB 以内、正常带宽）；期间 Web 必须显示"地图同步中"，不得用半新半旧的数据渲染 |

---

## 4. 需求 → 接口映射

### 4.1 Cloud 提供给 Web 的接口

| 方法 | 路径 | 服务的需求 |
| --- | --- | --- |
| GET | `/api/v1/warehouses` | FR-W-01 |
| GET | `/api/v1/warehouses/{id}/snapshot` | FR-W-05、FR-M-05、FR-T-08（首屏聚合） |
| GET | `/api/v1/warehouses/{id}/map` | FR-M-01/02/03、FR-T-02（meta + overlay + 货物目录） |
| GET | `/api/v1/warehouses/{id}/map/image.png` | FR-M-01（底图，按版本缓存） |
| GET | `/api/v1/warehouses/{id}/robots` | FR-M-04/06 |
| GET | `/api/v1/warehouses/{id}/robots/{robot_id}/trajectory` | FR-M-08（`?minutes=5`，仅该台，按需拉） |
| GET | `/api/v1/warehouses/{id}/tasks` | FR-T-05 |
| GET | `/api/v1/warehouses/{id}/tasks/{task_id}` | FR-T-06 |
| POST | `/api/v1/warehouses/{id}/tasks` | FR-T-01~04 |
| POST | `/api/v1/warehouses/{id}/tasks/{task_id}/cancel` | FR-T-07 |
| POST | `/api/v1/warehouses/{id}/map` | 上传新地图包（浏览器 → Cloud），触发 `map/sync` 通知 Edge |
| GET | `/api/v1/warehouses/{id}/map/versions` | 地图版本列表（含 `sha256` / 来源 / 状态），支持回滚 |
| GET | `/api/v1/alerts?warehouse_id=` | FR-S-05 |
| WS | `/ws/dashboard` + `subscribe{warehouse_id}`；事件：`snapshot` / `robot_delta` / `task_update` / `warehouse_online` / `warehouse_offline` / `map_syncing` / `alert` | FR-M-05、FR-T-08、FR-S-01 |

> **字段级契约在另一份文件**：本表只给「路径 + 用途」。请求体、响应体、错误码枚举、WS 事件负载全部以 [`docs/requirements/openapi-v3.yaml`](../../requirements/openapi-v3.yaml) 为准（含 `x-ws-events`）。实现时**必须逐字段一致**，前端与 Cloud 不得各自起名；REST 与 WS 的形状差异见 §7.14。

### 4.2 Edge ↔ Cloud 的接口（按方向拆，全部由 Edge 发起）

**A · 必需（Edge 出站，公网可用）**

| 方法 | 路径（Cloud 侧） | 方向 | 用途 |
| --- | --- | --- | --- |
| POST | `/api/v1/edge/enroll` | Edge → Cloud | 用预置 enrollment token 换 MQTT 凭据（见 §7.2.2） |
| POST | `/api/v1/edge/enroll/renew` | Edge → Cloud | 凭据临期续期（`expires_at` 前 7 天） |
| POST | `/api/v1/edge/maps` | Edge → Cloud | 上传地图包（multipart zip + `map_version` + `sha256`） |
| GET | `/api/v1/edge/maps/{map_version}` | Edge → Cloud | 下载地图包（Cloud 更新时由 Edge 主动拉） |
| POST | `/api/v1/edge/diagnostics` | Edge → Cloud | 诊断包上传（可选，排 M3） |

**B · 仅同机/局域网调试（`EDGE_ALLOW_DIRECT_HTTP=true` 才启用，默认关）**

| 方法 | 路径（Edge 侧） | 用途 | 为什么不再是必需 |
| --- | --- | --- | --- |
| GET | `/api/robots` | 冷启动全量快照 | 公网下 Cloud 打不通；正常路径是 1 Hz 聚合推送（§7.6） |
| GET | `/api/tasks?state=&limit=` | 历史任务对账 | 同上；由 `task/status` 增量 + Cloud 镜像承担 |
| GET | `/api/health` | 探活 | 改由「retained 时效 + 心跳」判定，不依赖反连（§7.2.4） |
| GET | `/api/resources/leases` | 窄道/充电点占用 | 可选面板，走 MQTT 事件亦可 |

> **方向原则**：Cloud → Edge 的每一条 HTTP 调用都是**技术债**，因为它在客户内网里必然失效。保留它们只为本地开发时少搭一套 broker；一旦 `EDGE_ALLOW_DIRECT_HTTP=false`（默认），代码路径必须能在完全没有反连的情况下跑通——这是 M0 的验收条件之一。

---

## 5. 明确不做（V3 边界）

| 不做 | 理由 |
| --- | --- |
| 仓库的新增/编辑/删除界面 | V3 仓库来自 **Edge 自注册**，注册即存在；管理 CRUD 属运维平台 |
| 多用户、角色、审批 | 单操作员足够；RBAC 留 V4+ |
| 历史报表、趋势分析、导出 | SRS 8.4 更后 |
| 自动选机、任务优先级、排队策略 | SRS 8.3 |
| 地图在线编辑、Web 端画窄道 | `traffic_gates_editor` 等本地工具负责（§7.5 只做版本同步） |
| 3D 视图 / 点云 | 需求明确要 RViz2 式俯视图 |
| 推送通知（邮件/IM） | 页面内告警足够 |
| AMR 远程遥控 | 安全边界太大，V3 不做 |
| **Cloud 反连 Edge（端口映射 / VPN 穿透 / 服务发现）** | 公网部署下不成立；V3 只做 Edge 出站。跨 NAT 的主动访问留 V4 |
| **客户端直连 MQTT（含小程序）** | 凭据一旦落到客户端就等于放弃 ACL；一律走 Cloud HTTPS 代理 |
| **mTLS 客户端证书、EMQX 集群、TLS 双向** | V3 用「TLS 单向 + 一机一密 + ACL」够了；集群与证书轮换留 V4 |
| **多 Cloud 实例 / 水平扩展** | 单实例 + SQLite 即可；扩展要先解决"谁持有 MQTT 会话"，不是加机器能解决的 |

---

## 6. 决策记录

### 6.1 已定（O1–O5，2026-12-08 项目所有者确认）

| # | 问题 | 决定 | 落地位置 |
| --- | --- | --- | --- |
| O1 | 地图默认图层 | 底图 + 墙体 + 区域 + 站点 + 窄道 + AMR 默认开；轨迹默认关（按 AMR 单台开） | FR-M-03 / FR-M-08 |
| O2 | 离线 AMR 是否可加入任务 | **禁止**（disabled，提示"离线"）；低电/充电中可选但黄色警示；Edge 不做拦截 | FR-T-03 |
| O3 | 告警中心与轨迹是否进 V3 | **都进**，且都从 S/C 升为 **M**（轨迹见 FR-M-08，告警见 FR-S-05） | FR-M-08 / FR-S-05 |
| O4 | 只读演示链接 | 做，排 M3 之后，不影响主线 | FR-S-08 |
| O5 | 仓库清单来源 | **不用配置文件**：Edge 主动向 Cloud 注册，注册到达即显示；不做仓库 CRUD 界面 | FR-W-01/07/08、§7.2 |

### 6.2 已定（P1–P4，2026-12-08 确认）

| # | 问题 | 决定 | 落地位置 |
| --- | --- | --- | --- |
| P1 | Edge 接 broker 用密码还是客户端证书 | **密码**（TLS 传输下的一机一密）。mTLS 留 V4 | §7.2.2、§7.10 |
| P2 | MQTT 协议版本 | **3.1.1 与 5.0 都用 5.0**：AMR↔Edge 现用 `emqx/emqx:5.8.6`，**公网侧部署同版本**，Edge↔Cloud 直接用 5.0 | §7.2.2、§7.10 |
| P3 | 地图包由谁主导 | **双向同步、由 Edge 判方向**：两侧各存 `map_version + sha256`，Edge 比对后决定下载还是上传，最终一致；本地工具仍可直传 Edge（局域网友好） | §7.5.1 |
| P4 | 是否保留同机调试的 Cloud→Edge 直连 | **保留但默认关**（`EDGE_ALLOW_DIRECT_HTTP=false`），只在本地开发时开 | §4.2、§7.10 |

### 6.3 N1（已确认，2026-12-08 第七轮）

| # | 问题 | 结论 |
| --- | --- | --- |
| N1 | 提频范围：只做 Edge 聚合推送，还是连 `amr_agent` 的 MQTT 上报一起？ | **两者都做**。2026-12-16 起 `amr_agent` 把全部定时周期收进 `amr_config.yaml: timing:` 段（`status_publish_interval_ms=100` 默认 10 Hz + 注册/看门狗/过期阈值/待报刷新）；Edge `pose_push_interval_ms=100`（10 Hz）同频推送 |

**约束**：① 只改上报频率，**不改** `task_state` 枚举、消息字段、`status/ack` 与待补报语义（INV-03 / INV-09）；② Edge「5 分钟未收到更新视为异常」的判活阈值不变；③ 1 Hz 位姿仍**不落库**（内存快照 + 5 s 降频写），见 §7.11；④ 这是 V3 唯一一处 AMR 侧改动，验收要求连续 10 次 `robot/status` 间隔 ≤ 1.2 s，且 V1/V2 验收场景可原样回归。

> 原「有默认值、待确认」状态已关闭。理由：看板的核心体验是 AMR 实时位置，5 s 刷新会表现为跳变；心跳与状态分离后，心跳频率不变，不会放大 V2 回归风险。

---

## 7. 系统框架

### 7.1 多仓库模型

```mermaid
flowchart TB
    subgraph PUB["公网 / 云服务器"]
        WEB["浏览器 · 小程序"]
        subgraph CLOUD["Cloud Platform（单实例）"]
            API["HTTPS API<br/>/api/v1/*"]
            ENR["Enrollment<br/>发放 · 轮换 · 吊销凭据"]
            MQC["MQTT 客户端 × 1"]
            REG["WarehouseRegistry<br/>注册表 + 在线判定"]
            ROUTER["Router<br/>按 warehouse_id 分发"]
            MAPS["MapStore<br/>zip + sha256 + PNG 缓存"]
            DB[("SQLite cloud.db<br/>WAL")]
            WS["WS Hub<br/>一连接一仓库"]
        end
        subgraph BROKER["EMQX 5.8.6 · TLS 8883"]
            R(["warehouse/+/register<br/>retained"])
            H(["warehouse/+/heartbeat"])
            S(["warehouse/+/robot/status"])
            T(["warehouse/{id}/task"])
            TS(["warehouse/+/task/status"])
        end
    end

    subgraph NAT["客户内网 · NAT / 防火墙之后（仅允许出站）"]
        subgraph EA["Edge A · warehouse_01"]
            CA["CloudLink"]
            TA["TaskService"]
            MA[("本地地图 data/")]
        end
        subgraph EB["Edge B · warehouse_02"]
            CB["CloudLink"]
            TB["TaskService"]
            MB[("本地地图 data/")]
        end
    end

    WEB -->|"HTTPS / WS"| API
    API --> ROUTER
    ROUTER --> DB
    ROUTER --> MAPS
    ROUTER --> WS
    ENR --> DB

    CA -->|"① enroll 换凭据"| ENR
    CB -->|"① enroll 换凭据"| ENR
    CA -->|"② register retained"| R
    CB -->|"② register retained"| R
    CA -->|"③ 心跳 5s"| H
    CB -->|"③ 心跳 5s"| H
    CA -->|"④ 位姿 1Hz"| S
    CB -->|"④ 位姿 1Hz"| S
    CA -->|"④ 任务状态"| TS
    CB -->|"④ 任务状态"| TS
    MA --> CA
    MB --> CB
    CA -->|"⑤ 地图 上传 / 下载"| MAPS
    CB -->|"⑤ 地图 上传 / 下载"| MAPS

    R --> MQC
    H --> MQC
    S --> MQC
    TS --> MQC
    MQC --> REG
    MQC --> ROUTER

    ROUTER -->|"publish 任务 / 取消"| T
    T -->|"订阅本仓精确 topic"| CA
    T -->|"订阅本仓精确 topic"| CB
    CA -->|"转 TaskService"| TA
    CB -->|"转 TaskService"| TB
```

**关键点：**

- **所有箭头都从内网指向公网**，没有一条反向。这是公网部署唯一可行的形状：设备侧永远在 NAT 后，不可能要求客户做端口映射。Cloud 一旦需要主动连 Edge，方案就崩了。
- **Cloud 只开一个 MQTT 连接**，订阅 5 类 topic：`register`（发现）、`heartbeat`（判活）、`robot/status`（位姿）、`task/status`（任务）。N 个仓库不需要 N 个客户端。
- **每个 Edge 只订阅自己仓库的精确 topic**（不用通配符），从源头避免收到别仓任务；ACL 在 broker 侧再兜一层。
- **两段式接入**：① enroll 走 HTTPS 只做一次（凭据可缓存、可轮换）；② register 每次进程启动都发，retained 让 Cloud 重启即知。
- **地图走文件面（⑤）**，与实时链路完全隔离：zip 上传/下载都是边缘发起的独立 HTTPS 请求，不占用 MQTT 消息通道。
- **不设 `HTTP 兜底` 路径**。公网下它必然失效，留着只会让人误以为有保底，从而省掉本该做的「数据过期」提示。
- **状态按仓库隔离**：一个仓库的推送中断只影响自己的新鲜度标记，不拖累其他仓库。

### 7.2 Edge 接入与仓库发现（两段式注册）

#### 7.2.1 为什么不用 `warehouses.yaml`

| 配置文件 | 自注册 |
| --- | --- |
| 配置 3 个仓库、实际只起 1 个 → Web 上 2 个幽灵仓库，永远"离线" | 只显示真实在跑的 Edge，不存在幽灵 |
| 换机器/改端口要同时改配置与 Edge，两处易漂移 | Edge 自己宣告，改端口不用动 Cloud |
| Cloud 要说清"这个 id 我该连哪" | 不需要：Cloud 从不主动连 Edge（§7.1） |
| 能表达"计划中的仓库" | 不能（V3 不需要） |

**代价与边界**：`warehouse_id` 由 Edge 自己声明，Cloud 无法独立验证它是否真的拥有那个仓库——只能靠 enroll 阶段发放的**凭据与 `warehouse_id` 绑定**（broker ACL 限定该凭据只能 publish `warehouse/{该id}/*`）来间接保证。若一个客户恶意声明白名单外的 id，正确做法是在 enroll 时校验租户归属，而不是在注册时报错。V3 演示环境只有我们自己，按"enroll 时人工发放 token"处理，租户体系留 V4。

> **`http_base_url` 不再是接入前提**：公网部署下 Cloud 调不到它，因此从注册消息里去掉（同机调试需要时走本地环境变量，不参与协议）。

#### 7.2.2 第一段：HTTPS `enroll`（换 MQTT 凭据）

`POST /api/v1/edge/enroll`，Header `Authorization: Bearer <enrollment_token>`（每个仓库预置一枚，人工发放，可吊销）。

```json
// 请求
{ "warehouse_id": "warehouse_01",
  "edge_instance_id": "0f3c7a1e-...-uuid4",
  "display_name": "一号仓（演示）",
  "edge_version": "2.0.0",
  "capabilities": ["traffic_gates", "charging", "power_mode"] }
```

```json
// 200 响应
{ "schema": "v3.edge.enroll.1",
  "mqtt": { "host": "mqtt.example.com", "port": 8883, "protocol": "mqttv5",
            "tls": true, "ca_pem": "-----BEGIN CERTIFICATE-----...",
            "username": "wh_01_a3f9c2", "password": "…一次性返回，之后只存哈希…" },
  "edge_token": "et_9f2c…",
  "edge_token_expires_at": "2027-03-08T00:00:00Z",
  "topic_prefix": "warehouse/warehouse_01",
  "lease_expires_at": "2027-03-08T00:00:00Z" }
```

**两个凭据不要混为一谈**（2026-12-08 补充，起因是 renew 接口没有鉴权手段）：

| 凭据 | 用在哪 | 生命周期 |
| --- | --- | --- |
| `mqtt.username` / `password` | 只用于 broker CONNECT | 90 天，`renew` 轮换，旧密码宽限 24 h |
| `edge_token` | 用于其余 `/api/v1/edge/*`（`renew`、`maps`、`diagnostics`）的 `Authorization: Bearer` | 90 天，随 `renew` 一起轮换 |

拆成两个的理由：MQTT 密码只存在于 MQTT 连接里，**不能拿来当 HTTP 凭据**（否则 broker 与 API 共用一个失效域，轮换时两边同时断）；反过来让 `renew` 裸奔又等于任何人猜到 `warehouse_id` 就能重置别人的密码。两者都落 `edge_credentials.json`（`0600`），字段级定义见 `openapi-v3.yaml` 的 `EdgeEnrollResponse`。

**必须做对的四件事：**

1. **凭据落盘缓存**（`edge_credentials.json`，权限 `0600`）。重启只读缓存，不再 enroll——否则每次重启都打一次 Cloud，Cloud 侧会以为你在刷接口。
2. **失败分类处理**，这是拆两段的核心收益：
   - `401 / 403`（token 失效或被吊销）→ **停止自动重试**，本地降级运行（任务照跑，只是不同步 Cloud），并写一条高优先级告警。疯狂重试会把 Cloud 打挂，而且不可能成功。
   - `5xx / 网络不可达` → 指数退避（5 s → 5 min 封顶），期间正常跑本地任务。
3. **续期**：`lease_expires_at` 前 7 天调 `/enroll/renew` 换新密码。EMQX 侧改密码不需要断连，但**旧密码必须在宽限期后失效**（建议 24 h），否则轮换期间重连会失败。
4. **凭据与 `warehouse_id` 绑定**：EMQX 用户名可任意，但 ACL 必须把它锁到 `warehouse/{该 warehouse_id}/#`。绑定关系在 enroll 时写入 broker 内置库（或 ACL 文件）。

> `username` 建议用 `wh_01_a3f9c2` 这种"仓库 + 随机后缀"，而不是直接 `warehouse_01`：同一个仓库重装后旧凭据仍能连（若未吊销），随机后缀让你能一眼看出是哪一次发放的。

#### 7.2.3 第二段：MQTT `presence`（宣告上线）

**`warehouse/{warehouse_id}/register`** — retained，QoS 1（Edge → Cloud）

```json
{
  "schema": "v3.warehouse.register.2",
  "warehouse_id": "warehouse_01",
  "edge_instance_id": "0f3c7a1e-...-uuid4",
  "display_name": "一号仓（演示）",
  "status": "online",
  "edge_version": "2.0.0",
  "map_version": "warehouse_01@2026-11-23T10:22:31Z",
  "map_sha256": "9f2c…",
  "capabilities": ["traffic_gates", "charging", "power_mode"],
  "robot_count": 4,
  "started_at": "2026-12-08T09:00:00+08:00",
  "sent_at": "2026-12-08T09:00:02+08:00",
  "reason": null
}
```

`status` 只有 `online` / `offline`；`offline` 时 `reason ∈ {graceful_shutdown, unexpected_disconnect, rejected_by_cloud}`。

> **payload 里既没有 `token` 也没有 `http_base_url`**。前者是因为 retained 消息会被 broker 持久化、任何有订阅权的客户端都能读到历史值（等于把密码写进 broker）；后者是因为公网下 Cloud 用不到它。凭据只走 CONNECT 的 username/password。
>
> `map_sha256` 是地图同步的**判等依据**：只比 `map_version` 不够——版本号是时间戳，两侧时钟漂移时会误判（§7.5.1）。

**`warehouse/{warehouse_id}/heartbeat`** — 非 retained，QoS 0（Edge → Cloud，5 s）

```json
{ "warehouse_id": "warehouse_01", "edge_instance_id": "0f3c...", "robot_count": 4,
  "map_version": "...", "map_sha256": "9f2c…", "sent_at": "2026-12-08T09:00:07+08:00" }
```

> 心跳用 QoS 0：丢一拍下一拍就补上，不值得为它付 QoS 1 的往返成本。心跳同时携带 `map_sha256`，让 Cloud 不必等注册就能发现地图变了。

**`warehouse/{warehouse_id}/register/ack`** — 非 retained，QoS 1（Cloud → Edge，仅拒绝时发）

```json
{ "accepted": false, "reason": "warehouse_id_conflict",
  "conflict_with": "9b2e...", "sent_at": "..." }
```

**MQTT 5.0 的三处具体用法**（既然两端都是 `emqx/emqx:5.8.6`，没有兼容包袱，就该用上）：

| 特性 | 值 | 为什么需要 |
| --- | --- | --- |
| `clean_start=false` + `session_expiry_interval` | 300 s（Edge 侧）/ 3600 s（Cloud 侧） | Edge 断 3 分钟内的指令重连后仍能收到，否则任务下发会凭空丢失 |
| `message_expiry_interval` | 任务 600 s，状态 30 s | 防止 Edge 离线一晚上后，重连瞬间收到一堆过期任务并开始执行——**这是安全问题，不是性能问题** |
| 遗嘱（LWT） | `topic=warehouse/{id}/register`，`retain=true`，`payload=offline`，`will_delay_interval=5 s` | `kill -9` 时 broker 代发离线；`will_delay_interval` 让"网络闪断 2 秒"不至于误报离线 |

#### 7.2.4 判活三层（缺一层就会留幽灵）

| 层 | 机制 | 覆盖的场景 | 判定延迟 |
| --- | --- | --- | --- |
| 1 发现 | `register` retained | Cloud 重启后立刻知道有哪些仓库 | 即时 |
| 2 显式状态 | 正常退出 publish `offline`；`kill -9` 由 **LWT（retained）** 代发 | 进程消失 | LWT ≈ 1.5 × keepalive（keepalive=10 s → ≈15 s）+ `will_delay_interval` 5 s |
| 3 心跳超时 | `now - max(last_heartbeat, last_status) > 15 s` → 标 `offline` | LWT 未生效（broker 重启、网络分区） | ≤ 15 s |

**retained 可能是陈旧的，但没有反连可用，怎么判？**

常见做法是收到 retained 后 `GET /api/health` 探测一次，但**公网下这条路不存在**。因此改为两条本地可判的规则：

1. **看 `sent_at` 的时效，而不是看 `status`**：Cloud 启动收到 retained 时，若 `now - sent_at > 15 s`，标 `unverified`（黄色"待确认"），**不直接标在线**。下一次心跳或 register 到达时才转 `online`。
2. **给"重连即重发"兜底**：broker 重启会让所有客户端断连，`CloudLink` 重连成功后**必须无条件重发 retained register**。所以 broker 重启后 ≤ keepalive 时间内注册表会自动重建，不依赖 retained 是否落盘。

> **broker 必须挂数据卷**（`emqx_data:/opt/emqx/data`）。retained 消息存在 broker 内置库里，容器重建时数据卷不挂就是全丢——那时 Cloud 只能等 Edge 重连，若 Edge 也正在维护，列表就是空的。这不是应用层能补救的。
>
> `unverified` / `offline` / `stale` 三个状态要分清：`unverified` = 有 retained 但没确认；`offline` = 确认不在线（LWT 或心跳超时）；`stale` = 在线但**数据龄**超阈值（§7.6）。混成一个"不可用"会让排障时无法判断是"连不上"还是"连上了但没数据"。

#### 7.2.5 冲突与准入

| 情况 | 处理 |
| --- | --- |
| 无记录 | 插入，`status=online` |
| 同 `warehouse_id` + 同 `edge_instance_id` | 更新（Edge 重启/重连），不告警 |
| 同 `warehouse_id` + 不同 `edge_instance_id`，原记录 **> 60 s 已离线** | 允许接管（换机器/重装），记一次接管审计 |
| 同 `warehouse_id` + 不同 `edge_instance_id`，原记录仍在线 | **拒绝**：发 `register/ack{accepted:false}`，**不改注册表**，Web 告警"注册冲突" |
| CONNECT 被 broker 拒（凭据无效/已吊销） | **消息根本到不了 Cloud**；Edge 收到 CONNACK 错误码后删除本地凭据、重新 enroll |

> 拒绝时**绝不能**往 `warehouse/{id}/register` 发任何 retained 消息，否则会把原记录覆盖掉——这是最容易写错的一处；拒绝只能走 `register/ack`（非 retained）。
>
> 冲突拒绝后 Edge 侧**不要立即重试**。否则两边会以"注册 → 拒绝 → 再注册"的节奏互相刷，日志全是噪音，还占 QoS 1 配额。正确做法：退避到 60 s 周期重试，等对方离线被判死后自动接管。

**准入只有一种做法（P1 已定，不再保留备选）**

| 环节 | 做法 |
| --- | --- |
| 凭据来源 | `enroll` 一次性发放（`username` + 随机 `password`），Cloud 侧只存哈希；EMQX 内置库校验 |
| 授权范围 | ACL 锁死：该用户名只能 publish/subscribe `warehouse/{自身 id}/#`；`/api/v1/edge/*` 由 Cloud 校验 token 与 `warehouse_id` 的绑定关系 |
| 轮换 | `lease_expires_at` 前 7 天自动 renew；旧密码宽限 24 h 后失效 |
| 吊销 | Cloud 删除凭据 → EMQX 踢下线该 client → 该 Edge 下次 CONNECT 失败 → 回 enroll 被 401 拒绝 |

> **为什么不用应用层 token（旧方案 B）**：注册消息是 retained 的，token 一旦写进 payload 就被 broker 持久化，任何能订阅 `warehouse/+/register` 的客户端都读得到。凭据只能走 CONNECT 的 username/password，这是 MQTT 里唯一不落消息层的位置。

**诚实的安全边界**：TLS 单向 + 一机一密 + ACL，防的是**误注册**、**串仓**、**凭据泄露后的横向移动**（ACL 限制住范围）。不防"拿到 broker 管理员账号的人"，也不防"客户内网已被攻破、直接改 Edge 程序"。这两条 V3 不解决，V4 上 mTLS + 审计 + 最小权限运维账号。

#### 7.2.6 接入时序（含三种失败路径）

```mermaid
sequenceDiagram
    autonumber
    participant E as Edge 启动
    participant H as Cloud HTTPS
    participant B as EMQX 5.8.6
    participant R as Cloud Registry
    participant W as Web

    E->>E: 读 edge_credentials.json（0600）
    alt 无凭据 / 已过期
        E->>H: POST /edge/enroll（Bearer enrollment_token）
        alt 200
            H-->>E: mqtt.host/port + username/password + lease_expires_at
            E->>E: 落盘缓存，进入 CONNECT
        else 401 / 403
            E->>E: 停止自动重试 → 本地降级运行 + 高优告警
        else 5xx / 网络不可达
            E->>E: 指数退避 5s→5min，本地任务照跑
        end
    end

    E->>B: CONNECT（mqttv5 · TLS · clean_start=false · session_expiry=300 · LWT=offline@register）
    alt CONNACK 成功
        E->>B: publish retained register{online, map_version, map_sha256}
        B-->>R: register（retained 投递）
        R->>R: 查冲突 + 校验 sent_at 时效
        alt 冲突（同 id 另一实例在线）
            R->>B: register/ack{accepted:false, conflict_with}
            B-->>E: ack 拒绝 → 退避 60s 再试，等对方判死
            R-->>W: WS alert{registration_conflict}
        else 通过
            R->>R: upsert status=online（未超时才置 online）
            R-->>W: WS warehouse_online{warehouse_id, robot_count, map_version}
        end
        E->>B: publish retained map 比对结果（如需同步则走 HTTPS 文件面）
    else CONNACK 失败（bad username / password）
        E->>E: 判定凭据失效 → 删除缓存 → 回 enroll 分支
    end

    loop 每 5 s
        E->>B: heartbeat（QoS 0，带 map_sha256）
        B-->>R: heartbeat → last_seen_at = now
    end

    Note over E,B: 网络闪断 2 s
    B-->>R: 无消息（不断定为离线：靠 will_delay_interval 5s + 15s 心跳阈值）
    E->>B: 自动重连（clean_start=false 恢复会话）
    E->>B: 无条件重发 retained register{online}

    Note over E,B: kill -9（无退出机会）
    B-->>R: LWT 代发 retained register{offline, unexpected_disconnect}
    R->>R: status=offline（保留行，不删）
    R-->>W: WS warehouse_offline
```

**这张图里有三条容易写错的分支，单列出来：**

| 分支 | 错误写法 | 正确写法 |
| --- | --- | --- |
| 401（凭据被吊销） | 继续每 5 s 重试 enroll | **停手**。重试不可能成功，还会刷爆 Cloud 日志；转本地降级 + 告警等人处理 |
| CONNACK 认证失败 | 直接退出进程 | 删本地凭据 → 回 enroll（可能是密码轮换导致的，重新拿一次就好） |
| 网络闪断 | 立刻标 offline 并把任务判失败 | 等 `will_delay_interval` + 心跳阈值；MQTT 会话还在，重连后补发即可 |

#### 7.2.7 下线后保留策略

- 记录**不删除**，`status=offline` 保留，Web 显示为灰色、可进入只读；
- 同一 `warehouse_id` 重新上线即复用该行（不产生重复）；
- 需要"从列表移除"时用 `archived=1`（V3 只留 DB 字段，不做界面，属运维操作）；
- `offline` 超过 7 天的记录，Cloud 启动时清理其地图 PNG 缓存（原始 zip 保留），避免磁盘随仓库数无限增长。

#### 7.2.8 Edge 侧配置段划分：`mqtt` 是本地链路，`cloud` 是公网链路

**这一节是为了避免一类具体错误**：把 `edge_server/config/edge_server.yaml` 里已有的 `mqtt` 段当成 Cloud 连接去改。它不是。

| 配置段 | 连接对象 | 谁在用 | 凭据来源 | 传输 |
| --- | --- | --- | --- | --- |
| `mqtt`（V1/V2 已有） | 内网/本机的 broker | Edge ↔ AMR（`amr/*` topic） | `.env` 的 `AMR_MQTT_PASSWORD`，全局共享账号 | 明文 `tcp://` 或内网 TLS |
| `cloud`（V3 新增） | 公网 broker | Edge ↔ Cloud（`warehouse/*` topic） | **enroll 动态下发**，一仓一密；缓存在 `edge_credentials.json`（0600） | TLS `ssl://`，端口 8883 |

因此 Edge 进程内是**两个 `MqttClient` 实例**、两条独立连接：

| | 本地链路 | 公网链路 |
| --- | --- | --- |
| 用途 | 下发/接收 AMR 任务、状态、路权 | 注册、心跳、位姿聚合、任务上行、地图同步通知 |
| client_id | `edge_server_001`（现有） | 由 enroll 结果给出，建议 `edge_{warehouse_id}_{随机后缀}` |
| 会话 | `persistent_session: true`，`session_expiry_s: 300` | 同上，`session_expiry_s: 3600` |
| LWT | `edge_server/status` → offline（**AMR 侧看 Edge 是否活着**） | `warehouse/{id}/register` → offline，`will_delay_s: 5`（**Cloud 侧看 Edge 是否活着**） |
| 建议版本 | v5（EMQX 5.8.6 支持），也可留 v3 | **必须 v5** |

**配置样例**（`cloud` 段可整段省略，省略即 `enable=false`，V1/V2 行为不变）：

```yaml
mqtt:                       # Edge <-> AMR，本地 broker
  host: "127.0.0.1"
  port: 1883
  username: "edge_amr"
  password: "${AMR_MQTT_PASSWORD}"
  client_id: "edge_server_001"
  mqtt_version: 5
  persistent_session: true
  session_expiry_s: 300

cloud:                      # Edge -> Cloud，公网 broker（V3）
  enable: true
  api_base: "https://cloud.example.com"
  enroll_token: "${CLOUD_ENROLL_TOKEN}"     # 只用于首次 enroll，成功后可从环境撤掉
  credential_file: "/opt/amr/data/edge_credentials.json"
  tls_enable: true
  ca_file: ""                               # 为空则用系统 CA；自签时填路径
  heartbeat_interval_s: 5
  pose_push_interval_ms: 1000
```

**代码落点**（`edge_server/src/`）：

| 文件 | 改动 |
| --- | --- |
| `types.h` | `MqttCfg` 增加 `mqtt_version` / `persistent_session` / `session_expiry_s` / `will_delay_s` / `message_expiry_s`；新增 `CloudCfg` |
| `config/config.cpp` | 解析上述字段（缺省值保持 V2 行为）与可选的 `cloud` 段 |
| `mqtt/mqtt_client.cpp` | 按版本选 v5/v3；v5 用 `clean_start` + `session_expiry`；`will_options` 带 `WILL_DELAY_INTERVAL`；`publish` 支持 `MESSAGE_EXPIRY_INTERVAL` |
| `mqtt/mqtt_topic.h`（`common/`） | 新增 `CLOUD_REGISTER` / `CLOUD_REGISTER_ACK` / `CLOUD_HEARTBEAT` / `CLOUD_ROBOT_STATUS` / `CLOUD_MAP_SYNC` 及构造函数 |
| `http/http_client.cpp` | 复用已有 cpp-httplib：`Client("https://…")` 单参构造才走 TLS（`Client(host, port)` 恒为明文）；CMake 全局开 `CPPHTTPLIB_OPENSSL_SUPPORT` 并链 `OpenSSL::SSL/Crypto` |
| `cloud/`（新增） | `CloudLink`（第二个 `MqttClient`）、`EnrollClient`（HTTPS）、`CredentialStore`（落盘 0600）、`PoseAggregator`（1 Hz） |

> `amr/{robot_id}/status`（AMR → Edge）与 `warehouse/{id}/robot/status`（Edge → Cloud）**不是同一条消息**，前者是单机上报，后者是聚合后的一次性全量。名字相近，代码里分别用 `mqtt_topic::ROBOT_STATUS` 与 `mqtt_topic::CLOUD_ROBOT_STATUS`，不要互相复用。

### 7.3 组件职责

| 组件 | 职责 | 不做 |
| --- | --- | --- |
| `EnrollmentService`（Cloud） | 发放/续期/吊销 MQTT 凭据；校验 `enrollment_token` 与 `warehouse_id` 的绑定；把 ACL 写进 EMQX | 不参与运行期鉴权（那是 broker 的事） |
| `WarehouseRegistry`（Cloud） | 消费 `register` / `heartbeat` / LWT，维护注册表与在线状态；冲突判定；`sent_at` 时效判定；上下线事件推 WS | 不存业务状态、不删记录、**不反连 Edge 探测** |
| `RobotStatusPipeline`（Cloud） | 订阅 `robot/status`，更新内存快照 → 降频落库（5 s）→ WS 增量推送；数据龄超 3 s 标记 `stale`、超 15 s 标"失联" | 不把原始 MQTT 透传给浏览器、不伪造外推 |
| `TrajectoryBuffer`（Cloud） | 每 AMR 环形缓冲 300 点（≈5 min @1 Hz），仅在内存；按需下发单台轨迹 | 不落库、不进 WS 全量广播 |
| `MapStore`（Cloud） | 收 Edge 上传的 zip（校验 `sha256`）、解 PGM、转 PNG、解析 `zones/stations/walls/traffic_gates`、按「仓库+版本」缓存；向 Edge 提供下载 | 不主动拉、不在请求时重复解析 |
| `WsHub`（Cloud） | 连接管理、按仓库订阅、快照 + 增量广播、仓库上下线事件 | 不做业务判断 |
| `TaskCommandService`（Cloud） | 建任务（MQTT publish）、取消（MQTT `op=CANCEL`）、幂等（`Idempotency-Key`）、`command_log`、超时未见受理则告警 | 不做调度决策、**不走 HTTP 代理到 Edge** |
| `CloudLink`（Edge，V3 新增） | ① `enroll` 取凭据并缓存；② 连 Cloud broker（MQTT 5.0 + TLS）；③ retained 注册 + 5 s 心跳 + LWT；④ 1 Hz 聚合推 `robot/status`；⑤ 转 `task/status`；⑥ 订阅本仓 `task` 精确 topic；⑦ 地图版本比对与上传/下载 | 不解析任务业务（交 `TaskService`）、不改 AMR 内部逻辑 |
| `MapSync`（Edge，归属 `CloudLink` 内） | 算本地 `map_sha256`、与 Cloud 比对、决定上传或下载、原子替换本地地图包 | 不解析地图语义（`zone_station_loader` 负责） |
| `MapCanvas`（前端） | 坐标变换、图层绘制、AMR 命中检测、轨迹折线、缩放平移 | 不解析 YAML、不计算业务状态 |

### 7.4 仓库切换时序

```mermaid
sequenceDiagram
    autonumber
    participant U as 操作员
    participant W as Web
    participant C as Cloud
    participant E as Edge(新仓库)

    U->>W: 选择仓库 wh_02
    W->>W: 清理旧订阅/定时器/地图缓存/选中态 + AbortController.abort()
    W->>C: GET /warehouses/wh_02/snapshot
    C->>C: 读本地镜像（注册表 + 内存机器人快照 + 任务表）
    Note over C: 不调用 Edge——公网下打不通
    C-->>W: 快照（机器人/任务/地图版本/在线/数据龄）
    W->>C: GET /warehouses/wh_02/map
    C-->>W: meta + overlay + 货物目录
    W->>C: GET .../map/image.png（ETag = map_version）
    W->>C: WS subscribe{wh_02}
    C-->>W: snapshot + 后续增量
    W->>W: 更新 URL 为 /w/wh_02/overview
```

**防串仓三条硬规则：**
1. 所有 WS 事件携带 `warehouse_id`，前端丢弃与当前上下文不一致的事件；
2. 切换时先 `unsubscribe` 旧仓库，再 `subscribe` 新仓库；
3. 所有异步请求带 `AbortController`，切换即取消在途请求。

### 7.5 地图同步与渲染管线

地图是唯一"体积大、双向可能、还要保证两侧一致"的数据，所以它单独走一条通道，不和实时链路混。

#### 7.5.1 双向同步：由 Edge 判方向（P3）

**三个上传入口都要支持**，这是现实需求：

| 入口 | 场景 | 路径 |
| --- | --- | --- |
| A · 局域网直传 Edge | 现场用 RViz 录完窄道，`map_tool` 直接打包推到 Edge | `map_tool` → Edge 本地 `data/warehouse_XX/` |
| B · 先传到 Cloud | 在办公室改好地图，人在外地 | Web/运维接口 → Cloud `MapStore` |
| C · Edge 本地改 | 现场用 `traffic_gates_editor` 保存 | Edge 本地文件变化 |

**一致性的判据不是"谁先传"，而是「`sha256` + `built_at`」**：

```mermaid
flowchart TB
    S["Edge 启动完成 / 本地地图文件变化 / 收到 map/sync 指令"] --> H["算本地 zip 的 sha256"]
    H --> Q{"Cloud 存在该仓库地图？"}
    Q -->|否| UP["① 上传：POST /edge/maps"]
    Q -->|是| CMP{"sha256 相同？"}
    CMP -->|是| NO["② 不动（仅更新 last_synced_at）"]
    CMP -->|否| T{"比较 built_at"}
    T -->|"Cloud 更新"| DOWN["③ 下载：GET /edge/maps/{ver}<br/>落到 temp → 校验 sha → 原子替换"]
    T -->|"Edge 更新"| UP2["④ 上传：POST /edge/maps<br/>Cloud 侧旧版标 superseded"]
    T -->|"两侧都改过 / 时钟不可比"| WIN["⑤ Edge 赢：上传，Cloud 保留旧版<br/>发 conflict 告警，可人工回滚"]
    DOWN --> RELOAD["重新加载 loader<br/>（zones/stations/walls/gates）"]
    UP --> DONE["两侧一致"]
    UP2 --> DONE
    WIN --> DONE
    NO --> DONE
```

**为什么"Edge 赢"是正确规则，而不是"Cloud 赢"**：地图是给 AMR 跑的东西，**Edge 上那份才是真正在执行的那一份**。如果 Cloud 覆盖 Edge，可能出现"看板显示新地图、车按旧地图跑"的错位——这比地图版本旧危险得多。Cloud 侧只做镜像与展示。

**几条必须写死的细节：**

| 细节 | 规则 | 为什么 |
| --- | --- | --- |
| 版本号 | `map_version = {warehouse_id}@{built_at_iso8601}`，`sha256` 单独字段 | 沿用现有格式；**判等只认 `sha256`，不认版本号**（时间戳受两侧时钟影响） |
| 上传幂等 | 同一 `sha256` 重复上传返回 `200 {deduplicated:true}`，不报错 | Edge 每次启动都会比对，不幂等会刷一堆 409 |
| 下载原子性 | 下到 `data/.incoming/` → 校验 sha → `rename()` 换目录 → 重新加载 | 校验失败绝不能替换现用地图，否则 AMR 会在半张地图上跑 |
| 失败回滚 | 保留上一版目录 24 h（`data/.previous/`） | 新地图加载失败时自动回退，不至于现场停产 |
| 大小与超时 | zip ≤ 50 MB；上传/下载 60 s 超时；分块流式 | 超时太短会在慢网下反复失败，太长会挂住启动 |
| 触发时机 | ① register 成功后；② 本地文件 mtime/sha 变化（去抖 5 s）；③ 收到 `warehouse/{id}/map/sync`（Cloud 侧有人传了新包） | 三个入口都要能收敛 |
| Cloud 通知 Edge | MQTT `warehouse/{id}/map/sync`（QoS 1，payload 只带 `map_version` + `sha256`，**不带内容**） | 大文件不走 MQTT；这条只是"有新版本，来拿" |

```mermaid
sequenceDiagram
    autonumber
    participant O as 运维（办公室）
    participant C as Cloud MapStore
    participant B as EMQX
    participant E as Edge MapSync

    O->>C: POST /warehouses/{id}/map（zip）
    C->>C: 算 sha256 + built_at，落盘，旧版标 superseded
    C->>B: publish warehouse/{id}/map/sync{map_version, sha256}
    B-->>E: map/sync
    E->>C: GET /edge/maps/{map_version}
    C-->>E: zip 流
    E->>E: 校验 sha → 原子替换 → 重载 loader
    E->>B: publish retained register{online, map_version, map_sha256}
    B-->>C: register → 更新注册表
    Note over C,E: 此时两侧 sha256 相同，收敛完成
```

> **一个必须接受的取舍**：Edge 侧地图被替换后，`zone_station_loader` 与 `goods_point_resolver` 的缓存要一并失效。如果车正在跑任务、地图又被换掉，V2 的既有行为是"按旧坐标继续走完当前段"。V3 **不解决**这个（需要"地图热更新 + 任务迁移"，属 V4）；文档层面就规定：**换地图应在无任务时进行**，Web 上有确认弹窗提示"当前 N 个任务在执行"。

#### 7.5.2 渲染管线

**包内文件名不由 Cloud 硬编码**：zip 根目录 `metadata.yaml` 的 `files` 段声明逻辑文件到真实文件名的映射（`map` / `image` / `zone` / `station` / `traffic_gate`）。Cloud 按声明定位文件；不带 `metadata.yaml` 的包回退到 `map.yaml` / `map.pgm` / `zones.yaml` / `stations.yaml`（兼容早期包）。声明的路径必须是包内相对路径，禁止绝对路径与 `..` 穿越；可选文件未声明或未打包均视为不存在。

```mermaid
flowchart LR
    A["Edge 上传 zip"] --> B["Cloud MapStore<br/>校验 sha256 落盘"]
    B --> C["按 metadata 定位并解析<br/>resolution / origin"]
    B --> D["PGM → PNG<br/>按版本缓存"]
    B --> E["解析 zones / stations<br/>walls / traffic_gates"]
    C --> F["GET /warehouses/id/map<br/>meta + overlay + 货物目录"]
    D --> G["GET .../map/image.png<br/>ETag = map_version"]
    E --> F
    F --> H["Canvas 绘制"]
    G --> H
    H --> I["底图 → 墙体 → 区域 → 站点 → 窄道 → AMR"]
```

坐标与图层参数（已按真实地图核对）：

| 参数 | 值 |
| --- | --- |
| `resolution` | 0.05 m/px |
| `origin` | `[-6.02, -5.48, 0]` |
| PGM 尺寸 | 215 × 195 |
| 地图范围 | x ∈ [-6.02, 4.73]，y ∈ [-5.48, 4.27]（约 10.75 m × 9.75 m） |
| 基准像素/米 | 20 px/m（zoom = 1） |
| 区域 | 6 个（2 UNLOAD / 1 LOAD / 2 STORAGE / 1 IDLE） |
| 站点 | 6 个（每个含 WORK + WAIT） |
| 窄道 | 1 条（4 点 polygon + 4 个等待点） |
| 墙体 | 6 段线段 |

### 7.6 位姿通道与 1 Hz 化

**链路真相（已核对源码，别被"5 s"这个说法误导）：**

| 环节 | 位置 | 现状 | 结论 |
| --- | --- | --- | --- |
| ROS2 状态发布 | `amr_behavior_manager.yaml: status_publish_rate_hz` | **已经是 1.0 Hz** | 不用改 |
| ROS2 → MQTT 上报 | `amr_agent_node.cpp` `m_heartbeat_timer`（原 5 s，状态与心跳合一） | **已改为 10 Hz，可参数化** | 2026-12-16 实测顺滑度后提频 |
| Edge 落库 | `tbl_robot_status` 每收即写 | 高频 | 由 Edge 内存快照承接，落库不影响下发 |
| Edge → Cloud | `CloudLink` 聚合推送（原 1 Hz） | **已改为 10 Hz** | 与源头同频，避免 10 帧压 1 帧 |

所以"把 AMR 状态改成每秒推送"实际要动的是 **`amr_agent` 那个定时器**，不是 `behavior_manager`。

> **2026-12-16 提频修正**：初次联调看板出现「下发任务后 AMR 移动卡顿、数秒才跳一次」。定位为 `amr_agent` 状态与心跳合一的 5 s 定时器（`mqtt recv amr/{id}/status` 日志实测 5 s/条），Edge 1 Hz 推送只是转发这个 5 s 才更新的缓存。修正后：`amr_agent` 把全部定时周期收进 `amr_config.yaml: timing:` 段（`status_publish_interval_ms=100` 默认 10 Hz，另含 `register_interval_s` / `watchdog_interval_s` / `component_stale_s` / `pending_flush_interval_s`，由 `Bootstrap` 解析、≤0 回退默认）；`edge_server.yaml: cloud.pose_push_interval_ms` 默认 **100**（10 Hz）；Web 帧间插值 alpha 提到 0.32。Cloud 侧轨迹按 `CLOUD_TRAJ_SAMPLE_MS`（默认 500 ms）节流，避免 300 点窗口被 10 Hz 压缩到 30 s。端到端达 ~10 Hz，接近 rviz 观感。**改频率只需编辑 yaml，不再用 ROS `-p` 参数、也不必重编译。**

```mermaid
sequenceDiagram
    autonumber
    participant A as AMR·behavior_manager
    participant G as amr_agent
    participant E as Edge
    participant B as EMQX-Cloud
    participant C as Cloud
    participant W as Web

    loop 每 1 s（现状已是 1 Hz）
        A->>G: robot_status（pose / state / battery / power_mode）
    end
    loop 每 100 ms（2026-12-16 起 10 Hz；原 5 s）
        G->>E: MQTT amr/{id}/status
        E->>E: 更新内存快照
    end
    loop 每 100 ms（10 Hz；原 1 s）
        E->>B: publish warehouse/{id}/robot/status（全量聚合）
        B-->>C: robot/status
        C->>C: 更新快照 + 轨迹按 500 ms 节流采样
        C-->>W: WS robot_delta（仅变化项）
    end
    W->>W: 帧间轻量插值 alpha=0.32（可关）
    Note over C,W: 3 s 无推送 → 标 stale（黄）；15 s 无数据 → 标失联（灰），停止插值。无 HTTP 兜底
```

> **不实现"3 s 降级 `GET /api/robots`"**。公网部署下 Cloud 调不到 Edge，这条降级路径**根本执行不了**；写进代码比不写更危险——它会让人以为"MQTT 断了还有保底"，从而省掉 UI 上的过期提示。
>
> 没有兜底之后，只剩三件正确的事：① **诚实标注数据龄**（3 s 黄、15 s 灰）；② **Edge 侧补发**（重连后立刻推一帧全量，不等下一个 1 s tick）；③ **Cloud 不猜**（不插值到未来、不沿用旧值假装在线）。

**聚合消息（全量，不用增量）**：

```json
{
  "schema": "v3.robot.status.1",
  "warehouse_id": "warehouse_01",
  "sent_at": "2026-12-08T09:12:03.120+08:00",
  "robots": [
    { "robot_id": "amr_01", "state": "WORKING", "battery": 78.5, "is_charging": false,
      "x": 1.23, "y": -0.45, "yaw": 1.57, "current_task_id": "task_0007",
      "updated_at": "2026-12-08T09:12:03.010+08:00" }
  ]
}
```

> 为什么全量：10 台 × ~200 B ≈ 2 KB/s，带宽可忽略；增量需要维护"上一帧"状态机，出错就是"某台车永远停在旧位置"。V3 选简单且自愈的那条。

> **时间戳单位（2026-12-15 修正）**：`RobotRunningStatus.timestamp` 在 Edge 全仓按**秒**使用（`edge_server_app` 超时判据、`PoseAggregator::utcIsoFromSeconds`）。AMR 本地状态消息里的 `timestamp` 是**毫秒**，Edge 解码时必须 `/1000` 归一化；否则 `updated_at` 会变成 5 位年份的非法 ISO，Cloud 侧位姿陈旧判据失效。Cloud 额外做兜底：解析失败或时间超过 `server_time + 5 min` 时用 `received_at` 作为位姿时刻。

**1 Hz 化改造清单（V3 范围内）**：

| # | 改动 | 文件 | 成本 | 备注 |
| --- | --- | --- | --- | --- |
| 1 | `amr_agent` 全部定时周期收进 `amr_config.yaml: timing:`（`status_publish_interval_ms` 默认 **100** = 10 Hz，另含注册/看门狗/过期阈值/待报刷新） | `types.h` + `bootstrap.{h,cpp}` + `amr_agent_node.cpp` + `task_bridge.{h,cpp}` | 小 | 2026-12-16 实测顺滑度后由 5 s 提到 10 Hz；改频率只编辑 yaml，无需重编译 |
| 2 | Edge 内存实时 + 5 s 合并落库 | `robot` 模块 | 小 | 避免 10 台 × 1 Hz = 10 写/秒 的写放大 |
| 3 | Edge 新增 1 Hz 聚合 publish | 新增 `CloudLink` | 中 | 即使 0 台机器人也发空数组，兼作弱心跳 |
| 4 | Cloud 订阅 + 数据龄分级（3 s 黄 / 15 s 灰） | `RobotStatusPipeline` | 小 | **不含 HTTP 兜底**（公网下不可用）；只在浏览器侧做视觉提示 |
| 5 | Edge 重连后立刻补发一帧全量 | `CloudLink` | 小 | 否则断线 30 s 后要等下一个 tick，体验上是"重连了但还是灰的" |

**插值规则（1 Hz 后从"必要"降为"可选"）：**
- 1 s 帧间做线性插值 + 最短角插值，视觉更顺；`prefers-reduced-motion` 或低端机可关；
- **绝不外推到未来**——这是可被追问的诚信问题；
- 停车时保持最后位置，不做"归位动画"；
- 数据龄 > 3 s 标 `stale`（黄，仍显示位置但加"xs 前"），> 15 s 标失联（灰 + 问号，**不再移动**）；
- "停车"与"失联"必须是两种视觉：前者位置不动但时间新鲜，后者时间也在涨。

### 7.7 任务下发链路（与 V2 对齐）

**创建（正向）**

| 步骤 | 动作 | 数据 |
| --- | --- | --- |
| 1 | Web 提交 | `{task_type, robot_ids[], goods[{goods_id, quantity}], unload_zone_priority?}` + `Idempotency-Key` |
| 2 | Cloud 校验 | 仓库在线、AMR 属于该仓库且非离线、`robot_ids` 非空、每种 `quantity ∈ [1,999]`、`task_type ∈ {LOAD,UNLOAD}` |
| 3 | Cloud 落库 | `cloud_task(state=PENDING)` + `command_log`（含 `request_id`） |
| 4 | Cloud 发布 | MQTT `warehouse/{id}/task`，`op=CREATE`，QoS 1，`message_expiry_interval=600 s` |
| 5 | Edge 落库 | `TaskService::createTask`（撞 `task_id` → 41002 视为成功） |
| 6 | Edge 下发 | `amr/{robot_id}/task` |
| 7 | 状态回传 | `warehouse/{id}/task/status`（状态变化 + 10 s 心跳） |
| 8 | Web 更新 | WS `task_update` + 详情时间线 |

**取消（反向，也走 MQTT）**

| 步骤 | 动作 | 数据 |
| --- | --- | --- |
| 1 | Web 二次确认后提交 | `POST /api/v1/warehouses/{id}/tasks/{task_id}/cancel` |
| 2 | Cloud 校验 | 任务属于该仓库、状态 ∈ `{PENDING, RUNNING}`；已终态直接返回 `409 {state}` |
| 3 | Cloud 发布 | MQTT `warehouse/{id}/task`，`op=CANCEL`，`task_id` 必填，QoS 1 |
| 4 | Edge 执行 | 复用 V1/V2 的 cancel 流程（`TaskService` + AMR 取消） |
| 5 | 结果回传 | `task/status{state=CANCELLED}`，或 `task/rejected{reason}`（已终态/不允许取消） |
| 6 | Web 更新 | 收到状态即刷新；10 s 未见回应提示"命令可能未送达" |

> **为什么 `publish` 成功不等于"任务已受理"**：MQTT QoS 1 只保证"到达 broker"，不保证 Edge 收到（Edge 可能离线、ACL 拒收、会话已过期）。所以 Cloud 的 `cloud_task` 在发布后仍是 `PENDING`，**只有收到 Edge 的 `task/status` 才转 `ACCEPTED/RUNNING`**；30 s 内无任何回执 → 标 `DELIVERY_UNKNOWN` 并在 UI 上提示（不是 `FAILED`——它可能已经在跑了）。
>
> 这正是"Edge 是权威"的具体体现：Cloud 记录的是"我发出过什么"，Edge 记录的是"实际发生了什么"。两者不一致时，以 Edge 为准，Cloud 只做标注。

> "物品数量无限"只影响**表单校验**：不做库存查询；Edge 仍按 `quantity > 0` 和配额分配执行，这部分 V2 已实现，不改。

### 7.8 前端结构

```text
web/src/
├── App.vue
├── router/index.ts            # / → 选择页或上次仓库；/w/:wid/...
├── stores/
│   ├── context.ts             # 当前仓库、切换与清理
│   ├── robots.ts              # 快照 + 插值帧
│   ├── tasks.ts               # 列表/详情/筛选
│   └── system.ts              # 健康条、告警、WS 状态
├── api/                       # 按仓库作用域的 REST 封装
├── ws/client.ts               # 重连 + 订阅切换 + 事件过滤
├── views/
│   ├── WarehouseSelectView.vue
│   ├── OverviewView.vue       # 地图 + AMR + 卡片
│   ├── RobotsView.vue
│   ├── TasksView.vue
│   ├── TaskDetailView.vue
│   └── MapVersionsView.vue    # 地图版本列表 / 上传 / 回滚
└── components/
    ├── MapCanvas.vue          # 坐标变换 / 图层 / 命中检测
    ├── RobotDrawer.vue
    ├── TaskCreateDialog.vue
    ├── TaskTimeline.vue
    ├── GoodsProgress.vue
    ├── HealthBar.vue          # 各仓心跳龄 / 位姿龄 / broker 连接
    └── MapSyncBanner.vue      # "地图同步中…" 覆盖层，禁止在同步中操作
```

### 7.9 数据模型

```sql
-- 仓库注册表：由 Edge 注册写入，不是配置文件导入
CREATE TABLE IF NOT EXISTS cloud_warehouse (
    warehouse_id       TEXT PRIMARY KEY,
    display_name       TEXT NOT NULL,
    edge_instance_id   TEXT NOT NULL,          -- 冲突判定键
    mqtt_topic_prefix  TEXT NOT NULL,
    edge_version       TEXT,
    capabilities       TEXT,                   -- JSON 数组
    map_version        TEXT,
    map_sha256         TEXT,                   -- 与 MapStore 比对，判等只认它
    robot_count        INTEGER NOT NULL DEFAULT 0,
    status             TEXT NOT NULL,          -- online | offline | unverified
    last_heartbeat_at  TEXT,
    last_register_at   TEXT,                   -- 用于 sent_at 时效判定
    online_since       TEXT,
    registered_at      TEXT NOT NULL,
    archived           INTEGER NOT NULL DEFAULT 0,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wh_status ON cloud_warehouse(status, archived);

-- enroll 凭据发放记录：只存哈希，绝不存明文密码
CREATE TABLE IF NOT EXISTS cloud_edge_credential (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    warehouse_id      TEXT NOT NULL,
    edge_instance_id  TEXT NOT NULL,
    mqtt_username     TEXT NOT NULL UNIQUE,     -- wh_01_a3f9c2
    password_hash     TEXT NOT NULL,            -- argon2 / bcrypt
    lease_expires_at  TEXT NOT NULL,
    revoked_at        TEXT,                     -- 非空 = 已吊销
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cred_wh ON cloud_edge_credential(warehouse_id, revoked_at);

-- enroll token：人工发放给每个仓库（可多枚，便于轮换）
CREATE TABLE IF NOT EXISTS cloud_enroll_token (
    token_hash        TEXT PRIMARY KEY,
    warehouse_id      TEXT NOT NULL,
    label             TEXT,                     -- "现场部署用" 之类
    expires_at        TEXT NOT NULL,
    used_at           TEXT,
    revoked_at        TEXT,
    created_at        TEXT NOT NULL
);

-- 地图版本：Cloud 侧镜像清单（文件本身在磁盘 map_store/）
CREATE TABLE IF NOT EXISTS cloud_map_version (
    warehouse_id      TEXT NOT NULL,
    map_version       TEXT NOT NULL,            -- warehouse_01@2026-11-23T10:22:31Z
    content_sha256    TEXT NOT NULL,
    built_at          TEXT NOT NULL,            -- 来自包内 metadata，不是接收时间
    size_bytes        INTEGER NOT NULL,
    source            TEXT NOT NULL,            -- edge_upload | web_upload | seed
    state             TEXT NOT NULL,            -- active | superseded | rejected
    received_at       TEXT NOT NULL,
    PRIMARY KEY (warehouse_id, map_version)
);
CREATE INDEX IF NOT EXISTS idx_map_active ON cloud_map_version(warehouse_id, state);

-- 注册/上下线/冲突/接管/地图同步审计
CREATE TABLE IF NOT EXISTS cloud_warehouse_event (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    warehouse_id     TEXT NOT NULL,
    event            TEXT NOT NULL,           -- registered|online|offline|conflict|takeover|rejected|map_sync
    edge_instance_id TEXT,
    detail           TEXT,
    created_at       TEXT NOT NULL
);

-- 机器人最新快照：只存最新，一行一台
CREATE TABLE IF NOT EXISTS cloud_robot_snapshot (
    warehouse_id    TEXT NOT NULL,
    robot_id        TEXT NOT NULL,
    state           TEXT NOT NULL,
    battery         REAL,
    is_charging     INTEGER,
    x REAL, y REAL, yaw REAL,
    current_task_id TEXT,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (warehouse_id, robot_id)
);

-- 单管理员会话：口令哈希只在环境变量，不建用户表
CREATE TABLE IF NOT EXISTS cloud_session (
    session_id     TEXT PRIMARY KEY,          -- 随机 32 字节，cookie 值
    csrf_token     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,            -- 默认 8 h
    last_seen_at   TEXT NOT NULL
);

-- 只读分享链接：独立于登录会话，可单独撤销
CREATE TABLE IF NOT EXISTS cloud_share_token (
    token          TEXT PRIMARY KEY,
    warehouse_id   TEXT NOT NULL,            -- 只读链接绑定到单个仓库
    created_by     TEXT NOT NULL,
    expires_at     TEXT,
    revoked        INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL
);
```

其余业务表（`cloud_task` / `cloud_task_event` / `cloud_command_log`）沿用既有 V3 表设计，均带 `warehouse_id`。地图缓存不再单建表，由 `cloud_map_version` + 磁盘目录承担。

**刻意不建的表**：

| 不建 | 理由 |
| --- | --- |
| `cloud_robot_pose_history` | 1 Hz × 10 台 × 10 仓 = 31 亿行/年，这才是真正压不住的那个。轨迹放内存环形缓冲，重启即丢，验收不依赖它 |
| `cloud_warehouse_config` | 自注册后配置本身就是注册结果，不需要第二份 |
| 用户/角色表 | V3 单操作员，**不建用户表**；口令哈希放环境变量，会话存 `cloud_session`，只读链接存 `cloud_share_token`（见 §7.13.2） |
| `cloud_warehouse.edge_base_url` | 公网下 Cloud 不反连 Edge，存了也没用；同机调试时用环境变量 `EDGE_DEBUG_BASE_URL` |

### 7.10 部署拓扑、主题约定与 broker 配置

#### 7.10.1 拓扑与端口

```text
┌── 公网 / 云服务器 ────────────────────────────────┐
│  Nginx(443) ── Cloud(9000) ── SQLite             │
│       │                                          │
│       └── EMQX 5.8.6   8883(MQTTS) / 8884(WSS)   │
└──────────────────────────────────────────────────┘
              ▲ 出站                ▲ 出站
┌── 客户内网 A ─────────┐   ┌── 客户内网 B ─────────┐
│ Edge(8080)            │   │ Edge(8081)            │
│ AMR broker(1883 内部) │   │ AMR broker(1883 内部) │
│ AMR × N               │   │ AMR × N               │
└───────────────────────┘   └───────────────────────┘
```

**客户侧只需要放行两条出站**：`443/tcp`（enroll、地图文件、诊断包）与 `8883/tcp`（MQTTS）。这一点必须写在部署文档最前面——客户 IT 最常问的就是"要开哪些端口"，答不清楚项目就卡在审批。

> **V2 的 AMR 侧 topic 永远不过公网**：`amr/{robot_id}/task`、`amr/{robot_id}/task/status`、`warehouse/{id}/traffic_rights/*` 全部在客户内网的 AMR broker 上。云端 EMQX 看不到任何一台 AMR，这是刻意的隔离——**公网上只暴露"仓库"这一个粒度，不暴露机器人**。

#### 7.10.2 主题总表（跨公网的部分）

| Topic | 方向 | QoS | retain | 发布者 | 订阅者 |
| --- | --- | --- | --- | --- | --- |
| `warehouse/{id}/register` | Edge → Cloud | 1 | **是** | Edge（含 LWT） | Cloud |
| `warehouse/{id}/heartbeat` | Edge → Cloud | 0 | 否 | Edge | Cloud |
| `warehouse/{id}/register/ack` | Cloud → Edge | 1 | 否 | Cloud | Edge（仅拒绝时） |
| `warehouse/{id}/robot/status` | Edge → Cloud | 0 | 否 | Edge（1 Hz 全量聚合） | Cloud |
| `warehouse/{id}/task` | Cloud → Edge | 1 | 否 | Cloud（`op=CREATE\|CANCEL`） | Edge（仅本仓） |
| `warehouse/{id}/task/status` | Edge → Cloud | 1 | 否 | Edge | Cloud |
| `warehouse/{id}/map/sync` | Cloud → Edge | 1 | 否 | Cloud（有新版本时） | Edge（仅本仓） |

`{id}` 是 `warehouse_id`，不是 `robot_id`。**跨公网只有仓库粒度**。

#### 7.10.3 broker 必配五项（不配等于裸奔）

| # | 配置 | 值 | 为什么 |
| --- | --- | --- | --- |
| 1 | TLS 监听 | `8883` 开 TLS，**关掉/不暴露明文 1883** | 公网明文 MQTT，任何人都能给你的仓库下发任务 |
| 2 | 认证 | EMQX 内置库（或 HTTP 认证回调到 Cloud） | 凭据来自 enroll，与 `warehouse_id` 绑定 |
| 3 | ACL | Edge 账号只能 pub/sub `warehouse/{自己id}/#`；Cloud 账号可 sub `warehouse/+/#`、pub `warehouse/+/task` | **这是唯一能防"一台被攻破的 Edge 伪造别家仓库"的手段**，比应用层校验可靠 |
| 4 | 会话 | `session_expiry_interval` 生效；`max_queued_messages` ≤ 1000；`message_expiry_interval` 由发布端设置 | 否则离线消息无限堆积，broker 内存被吃光 |
| 5 | 限流与持久化 | 每客户端 `max_publish_rate`（如 50 msg/s）；**retained 与数据卷同时持久化** | 1 Hz × 10 台正常；突然 1000 Hz 是故障或攻击。retained 不落盘则 broker 重启丢注册表 |

ACL 语义（示意，具体语法按 EMQX 5.8 的 Authorization 配置）：

```text
Edge 账号（username = wh_01_a3f9c2）
  allow publish   warehouse/warehouse_01/#
  allow subscribe warehouse/warehouse_01/task
  allow subscribe warehouse/warehouse_01/map/sync
  allow subscribe warehouse/warehouse_01/register/ack
  deny  *                                # 兜底拒绝，不要靠"没匹配到就拒绝"的默认行为

Cloud 账号（username = cloud）
  allow subscribe warehouse/+/register
  allow subscribe warehouse/+/heartbeat
  allow subscribe warehouse/+/robot/status
  allow subscribe warehouse/+/task/status
  allow publish   warehouse/+/task
  allow publish   warehouse/+/map/sync
  allow publish   warehouse/+/register/ack
```

> **别给 Edge 通配符**：`warehouse/+/task` 一开，任何一台 Edge 都能下任务给别家仓库。这类"为了省事"的配置是事故源头。

#### 7.10.4 环境变量

```yaml
# cloud_platform/docker-compose.yml（示意）
services:
  emqx:
    image: emqx/emqx:5.8.6
    ports: ["8883:8883", "8884:8884", "18083:18083"]
    volumes: ["emqx_data:/opt/emqx/data", "emqx_log:/opt/emqx/log"]
    environment:
      EMQX_LISTENERS__SSL__DEFAULT__BIND: "0.0.0.0:8883"
      EMQX_LISTENERS__WSS__DEFAULT__BIND: "0.0.0.0:8884"
  cloud:
    build: ./cloud_platform
    ports: ["9000:9000"]
    environment:
      CLOUD_DB_URL: "sqlite:////data/cloud.db"     # 切 MySQL 只改这一行
      CLOUD_MQTT_HOST: emqx
      CLOUD_MQTT_PORT: "8883"
      CLOUD_MQTT_TLS: "true"
      CLOUD_MQTT_PROTOCOL: "mqttv5"
      CLOUD_SESSION_SECRET: "${CLOUD_SESSION_SECRET}"
      CLOUD_ENROLL_TOKEN_TTL_D: "30"
    volumes: ["cloud_data:/data"]
  mysql:
    image: mysql:8.4
    profiles: ["mysql"]                             # 默认不启
    environment:
      MYSQL_DATABASE: amr_cloud
      MYSQL_ROOT_PASSWORD: "${MYSQL_ROOT_PASSWORD}"
```

| 侧 | 环境变量 | 默认 | 说明 |
| --- | --- | --- | --- |
| Cloud | `CLOUD_DB_URL` | `sqlite:///./data/cloud.db` | 改 `mysql+pymysql://...` 即切 MySQL |
| Cloud | `CLOUD_MQTT_PROTOCOL` | `mqttv5` | 固定 5.0（P2）；两端同版本 5.8.6，无兼容顾虑 |
| Cloud | `CLOUD_STATUS_STALE_S` | `3` | 超过即标黄（数据龄），**不触发任何拉取** |
| Cloud | `CLOUD_OFFLINE_TIMEOUT_S` | `15` | 心跳超时判离线 |
| Cloud | `CLOUD_TRAJ_POINTS` | `300` | 每 AMR 轨迹缓冲点数 |
| Cloud | `CLOUD_MAP_MAX_MB` | `50` | 单地图包上限 |
| Edge | `CLOUD_API_BASE` | — | Cloud HTTPS 基址（enroll / 地图文件） |
| Edge | `CLOUD_ENROLL_TOKEN` | — | 首次 enroll 的预置 token，成功后写缓存，**不建议长期留在环境变量里** |
| Edge | `CLOUD_MQTT_HOST` / `PORT` | 来自 enroll | 允许本地覆盖，便于联调 |
| Edge | `WAREHOUSE_ID` / `WAREHOUSE_DISPLAY_NAME` | — | 上报身份 |
| Edge | `STATUS_PUSH_HZ` | `1` | 聚合推送频率 |
| Edge | `HEARTBEAT_PERIOD_S` | `5` | 心跳周期 |
| Edge | `EDGE_ALLOW_DIRECT_HTTP` | **`false`** | 同机调试开关（P4）。**上线必须为 false** |

> 演示要跑两个仓：两个 Edge 进程（`:8080` / `:8081`，各自独立 SQLite 与 `WAREHOUSE_ID`），连同一个云端 broker。Cloud 不需要为它们做任何配置——注册到达即出现。
>
> 本地调试时若不想起 TLS：`CLOUD_MQTT_PORT=1883` + `CLOUD_MQTT_TLS=false`，但**这套配置绝不能带到公网**。建议在启动日志里对非 TLS 连接打印一条显眼的 WARN。

#### 7.10.5 为什么必须是「HTTP 只做注册 + 文件，MQTT 做核心」

这是全篇最值得写清的一个判断：反过来做（全 HTTP 或全 MQTT）都能跑起来，但都会在某个具体场景下崩。

| 数据 | 特征 | 用 HTTP 会怎样 | 用 MQTT 会怎样 | 结论 |
| --- | --- | --- | --- | --- |
| enroll / 凭据 | 稀疏、一次性、要严格同步结果、要能返回 401 让客户端区分"该重试"还是"该停手" | ✅ 天然合适 | ❌ 要自己发明请求-响应关联、还要处理"发了没回"的歧义 | **HTTPS** |
| 地图包 | 大（MB 级）、稀疏、要断点与校验 | ✅ 流式 + `Content-Length` + `sha256` | ❌ 编码进 payload 是灾难；broker 要缓存大消息，内存和磁盘双双爆 | **HTTPS** |
| 任务下发 / 取消 | 小、双向、要离线可达（Edge 可能断线 3 分钟）、要 QoS 保证 | ⚠️ 能跑，但 Edge 离线时请求直接失败，需要自己做队列与重试 | ✅ 持久会话 + QoS 1 + `message_expiry` 天然解决 | **MQTT** |
| 位姿 1 Hz | 高频、可丢、要广播给多个订阅者 | ❌ 1 台 1 req/s，10 台 10 req/s，公网 RTT 一抖就是雪崩；且 Cloud 多实例时无从分发 | ✅ 一条消息 N 个订阅者，天然扇出 | **MQTT** |
| 任务状态回传 | 小、有事件语义、要按仓库扇出 | ⚠️ 需要 Webhook 反向可达（又回到"Cloud 能连 Edge"的老问题） | ✅ 单向出站即可 | **MQTT** |

**一句话判据**：**"小而频繁、要双向、要离线可达"→ MQTT；"大而稀疏、一次性、要同步结果"→ HTTPS。**

**为什么小程序也不直连 MQTT（哪怕技术上能跑 MQTT over WebSocket）**：

1. 一旦前端持有凭据，等于把"能往该仓库任意 topic 发消息"的能力交给用户，改 JS 就能伪造 `task/status` 或别的仓库的数据——**ACL 挡的是客户端身份，挡不住同一个人换个 client 用同一份凭据**；
2. 小程序切后台会断连，重连与会话恢复要写第二套逻辑，而 Cloud 已经有一份了；
3. 你需要的是"下任务、看状态"，本质是 CRUD，HTTPS + WS 更直接；所有写操作还能天然经过 Cloud 的校验、幂等、审计。

代价是 Cloud 成为单点：它挂了小程序就用不了（Web 也用不了）。但这在 V3 可接受——因为 **Edge 不受影响，AMR 照常跑**，这正是 §0 第 12 条要守住的东西。

---

### 7.11 存储选型：为什么不默认 MySQL

"后台系统标配 MySQL"这个直觉在传统 CRUD 项目里成立，但它假设的是「多实例 + 高并发写 + 大数据量」。V3 一条都不满足，先把数算出来再决定。

**容量估算（10 仓库、每仓 100 任务/天，偏高的假设）**

| 表 | 增长 | 1 年 |
| --- | --- | --- |
| `cloud_task` | 1000 行/天 | 36.5 万 |
| `cloud_task_event` | ≈6 行/任务 | 219 万 |
| `cloud_command_log` | ≈1.2 行/任务 | 45 万 |
| `cloud_robot_snapshot` | 一行一台（UPSERT 不增长） | 100 |
| `cloud_warehouse` | 一行一仓 | 10 |
| `cloud_map_cache` | 一行一版本 + 文件 | 数十 |
| **合计** | | **≈300 万行，库 < 1 GB** |

单表最大 219 万行、带索引的列表查询 p95 在个位数毫秒。SQLite WAL 单写多读，V3 是单进程写，**没有任何一条指标触到瓶颈**。

**对照：唯一能压垮它的是"把 1 Hz 位姿落库"**

10 台 × 86400 s × 10 仓 = **864 万行/天 → 31.5 亿行/年**。到这一步，正确答案也不是 MySQL（它一样要分区 + 冷热分离），而是**不落库**：位姿只保最新（`cloud_robot_snapshot`），历史轨迹放内存环形缓冲。

**该切 MySQL 的 4 个判据（满足任一即切）**

1. Cloud 需要多进程/多实例同时写同一份数据；
2. 持续写事务 > 500 TPS；
3. 库文件 > 20 GB，或需要 Cloud 之外的服务直接读库；
4. 需要在线主从 / 时间点恢复（SQLite 需停写或用 backup API）。

V3 四条都不满足。所以：**默认 SQLite，但存储层不做任何 SQLite 专属假设**。

**怎么切（一行 + 一个 profile）**

```bash
docker compose --profile mysql up -d
# .env
CLOUD_DB_URL=mysql+pymysql://amr:${MYSQL_PASSWORD}@mysql:3306/amr_cloud
```

Alembic 迁移同一套脚本。**切之前要处理的 4 个方言差异**（已预埋，不需要改业务代码）：

| 差异 | SQLite | MySQL | 处理 |
| --- | --- | --- | --- |
| 自增主键 | `INTEGER PRIMARY KEY AUTOINCREMENT` | `INT NOT NULL AUTO_INCREMENT` | 用 SQLAlchemy `BigInteger` + `autoincrement`，由 dialect 生成 |
| 布尔 | `INTEGER` | `TINYINT(1)` | 用 `Boolean` 类型 |
| 时间 | `TEXT`（ISO8601） | `DATETIME` | **统一存 TEXT ISO8601**，应用层格式化，绕开时区坑 |
| UPSERT | `ON CONFLICT DO UPDATE` | `ON DUPLICATE KEY UPDATE` | 用 ORM `merge()` 或 dialect 分支 |

**代价说清**：默认走 MySQL 意味着演示环境多一个容器、多一份初始化与备份、冷启动多 10–20 s，而收益在 V3 场景下为零。所以推荐"默认 SQLite + 可选 profile"，而不是"直接上 MySQL"。

### 7.12 Cloud 语言选型（为什么不是 C++）

**结论：Python 3.11 + FastAPI + uvicorn。** Edge 用 C++ 不是语言选型的结果，而是 V1 已交付的代码资产（137 个头文件、任务状态机、SQLite 幂等表均已验证），按项目规则「不删除现有功能、不大规模重构」不能重写；Cloud 是**新增模块**，因此按最优选型。

| 维度 | Python + FastAPI | C++（Drogon / Boost.Beast） |
| --- | --- | --- |
| 代码量 | 单个 REST 接口约 10 行 | 3~5 倍，路由、序列化、连接生命周期自行管理 |
| 输入校验 | Pydantic 声明式，字段错直接 422 | 手写校验，嵌套 `goods[]` 尤其繁琐 |
| 接口文档 | 自动生成 `/docs` | 手写 OpenAPI 或缺失 |
| 改字段 | 保存后热重载 | 改 → 编译 → 链接 → 重启 |
| MQTT + WS 共存 | `aiomqtt` + 原生 WS，同属 async | 两套回调 / 线程模型需自行协调 |
| 故障取证 | 结构体日志 + 异常栈 | 段错误需 core dump |

**量级判据**：10 仓 × 10 台 × 1 Hz ≈ 100 条/秒 × 2 KB ≈ 200 KB/s，异步 IO 几乎空转；C++ 的性能优势要到数万设备、亚毫秒级转发才成立，而 V3 明确不做集群与高可用。

**改用 C++ 的三个条件**（当前均不成立，面试按此答）：① 需与 Edge 共享同一份 `TaskService` 业务代码；② 客户现场只允许一个可执行文件（不能装 Python 运行时）；③ 设备数上万且要求亚毫秒转发。

> 跨语言契约的真正风险不在性能，而在 JSON 字段对齐（`snake_case`、`op` 缺省等价 `CREATE`、`goods_status` 四量）。这部分靠读 Edge 的 C++ 代码核对，Python 侧只跟随实现。

### 7.13 补录决策与默认约定（2026-12-08 第七轮）

#### 7.13.1 四项确认

| # | 决策 | 落地要求 |
| --- | --- | --- |
| D1 | **单管理员口令 + 会话 cookie** | 口令哈希存环境变量 `CLOUD_ADMIN_PASSWORD_HASH`（argon2/bcrypt），**不建用户表**；`POST /api/v1/auth/login` 校验后签发 `HttpOnly; Secure; SameSite=Lax` 会话 cookie（默认 8 h，表 `cloud_session`）；所有 `/api/v1/*` 与 WS 握手均校验；连续失败 5 次锁 5 min；只读链接用 `cloud_share_token` 绑定单个仓库，中间件对 `POST/PUT/DELETE` 返回 403。**不做多用户 / RBAC** |
| D2 | **AMR 上报改 1 s**（N1 关闭） | 见 §6.3：`status_report_period_s=1.0`、`heartbeat_period_s=5.0`，仅此一处 AMR 改动 |
| D3 | **Web 上传地图后 Edge 自动接收** | 遵循「Edge 判方向、两侧都改 Edge 赢」：Web `POST .../map` → Cloud 存新版本并校验（zip 内 4 文件齐全、YAML 可解析、`sha256` 记录）→ 发 `map/sync` 通知 → Edge 自动下载并原子替换。误传靠 `GET .../map/versions` + 回滚接口兜底，**不加 Edge 侧人工确认入口**（会扩大 V3 的 Edge 改动范围） |
| D4 | **任意状态可取消，搬运中二次确认**（TBD-004 关闭） | 后端仍发 `op=CANCEL`，复用 V1 取消路径（V2 已实现 `cancelNavigation()` + `cmd_vel` 归零 + 上报 `CARRY_ABORTED`）；`GRASPING` / `PLACING` / `CARRYING` 时前端弹二次确认并提示「取消将上报 `CARRY_ABORTED`」；`COMPLETED` / 已 `CANCELLED` 返回 409。**不改任务状态枚举** |

#### 7.13.2 默认约定（无须再确认，实现者按此执行）

| 项 | 默认约定 |
| --- | --- |
| 告警规则表 | 触发条件：Edge 离线、位姿龄 > 15 s、任务 `DELIVERY_UNKNOWN`、AMR `LOW_ENTERED`、地图版本冲突、broker 断连；级别 `info/warn/critical`；同条件 60 s 内去重；告警落 `cloud_alert` 表（含 `read` 字段）。**位姿龄按 AMR 上报时刻 `updated_at` 计算，不按 Cloud 收到 Edge 1 Hz 聚合帧的时刻 `received_at`**——否则未运行机器人的旧位姿被反复重发会伪装成新鲜数据。`POSE_STALE` 在收到新鲜位姿时由 Cloud 自动标已读并通过 WS 推送 `alert{read:true}` 消解角标；其他告警可经 `POST /api/v1/alerts/{alert_id}/read` 手动标已读。M3 实现 |
| 诊断包 | Cloud 一键导出 zip：最近 1000 条日志 + 注册表快照 + 各仓心跳龄 / 位姿龄 + 脱敏配置；**不含 MQTT 凭据**。`POST /api/v1/edge/diagnostics` 的可选实现属 M3 |
| 数据保留与备份 | `cloud_warehouse_event` 90 天、任务记录 180 天、告警 30 天；位姿历史不落库；SQLite 每周备份一次、保留最近 4 份。地图版本仍保留 24 h（见 §7.5.1） |
| 本地开发种子数据 | 提供 `scripts/seed_dev.py`：2 个假仓库 + 6 台 AMR + 3 条任务 + 1 Hz 模拟位姿；仅在 `CLOUD_DEV_MOCK=true` 时生效，生产环境检测到该开关直接拒绝启动 |
| TLS 证书 | 公网部署用 Caddy 反代自动申请 Let's Encrypt 证书（需域名），EMQX 8883 复用同一证书；本地开发用自签证书。域名值属部署配置，不写入设计文档 |

#### 7.13.3 随实现补的 3 项（不阻塞开工）

证书域名与 DNS 记录、地图上传后 Edge 下载失败的 UI 提示文案、地图上传权限粒度（当前单管理员即拥有该权限）。

### 7.14 Web 数据形状：DTO → ViewModel（前端照此写，别照原型抄）

原型 `docs/assets/prototype/v3-web-prototype.html` 用的是**UI 短名**（`bat` / `pct` / `task` / `robots`），只为静态演示省字符；真实接口字段以 [`openapi-v3.yaml`](../../requirements/openapi-v3.yaml) 为准。前端必须在 `stores/` 里做一层映射，**不要把原型字段当成 API 字段**，否则联调时会出现「两边各自都对、拼起来全空」。

| 原型字段 | 接口字段 | 说明 |
| --- | --- | --- |
| `r.bat` | `RobotSnapshot.battery` | 0–100 浮点；原型取整了，真实值带小数 |
| `r.task` | `RobotSnapshot.current_task_id` | `null` 表示空闲；原型用 `"—"` 显示 |
| `r.x` / `r.y` / `r.yaw` | 同名 | 世界坐标（米）与弧度，**不是像素** |
| （无） | `age_ms` / `stale` | Cloud 附加字段，用于「N 秒前」与置灰，原型用本地计时器假造 |
| `t.pct` | `Task.progress_pct` | 后端算好再下发，前端不再自己算 |
| `t.goods`（`"B × 3"` 字符串） | `Task.goods[]` + `Task.goods_status{}` | 原型是拼好的展示串；真实要按四量分段渲染（`GoodsProgress.vue`） |
| `t.robots` | `Task.robot_ids` | 纯命名差异，最容易写错的一处 |

**三条硬规则**

1. **相对时间以 Cloud 的 `server_time` 为基准**，不要用浏览器时钟减 Edge 的 `updated_at`——现场两侧时钟可能差几分钟，直接用会把正常数据算成「-3 分钟前」。
2. **插值只插 `x` / `y` / `yaw`**。`state`、`battery`、`goods_status` 一律直接替换：数字跳变是要让人看见的信号，插值会掩盖事件。
3. **坐标换算只写在一处**（`components/MapCanvas.vue`）：`px = (world - origin) / resolution`，`origin` 与 `resolution` 来自 `GET /map`，不要在任何组件里硬编码 `0.05` 或 `[-6.02, -5.48]`。

**WS 与 REST 的分工**：`GET /snapshot` 与 WS `snapshot` 返回**同一个 `Snapshot` 结构**，前端只写一个渲染函数；`robot_delta` 是 1 Hz 全量那一批（按 `robot_id` 覆盖，不是差分）；`task_update` 是**整条任务替换**（不是字段级 patch）。收到 `snapshot` 一律整表替换，不做合并。

---

## 8. 需求 → 实现映射（给实现 agent）

| 需求 | Cloud | Edge | Web |
| --- | --- | --- | --- |
| FR-W-01/07/08 | `EnrollmentService` + `WarehouseRegistry`（enroll / 注册 / 心跳 / LWT / 冲突 / sent_at 时效） | **新增 `CloudLink`：enroll + 凭据缓存 + 注册 + 心跳 + LWT** | 选择页 + 上下线实时刷新 |
| FR-W-02/03/04/06 | `/warehouses` + 在线状态（**读本地镜像，不调 Edge**） | — | 路由守卫 / URL 同步 / 离线降级 |
| FR-W-05 | 按仓库隔离的管道与 WS | — | `context` store 清理 + `AbortController` + 事件过滤 |
| FR-M-01/02/03/07 | `MapStore`（收 zip、校验 sha、PGM→PNG、overlay） | **`MapSync`：上传/下载/原子替换** | `MapCanvas` 变换与图层 |
| FR-M-04/05/06 | `RobotStatusPipeline`（订阅 + 数据龄分级） | **1 Hz 聚合推送**（无 `/api/robots` 依赖） | 图标 / 抽屉 / 插值 / stale 与失联两态 |
| FR-M-08 | `TrajectoryBuffer` + `GET .../trajectory` | — | Canvas polyline + 渐变 + 单台开关 |
| FR-T-01~04 | 校验 + `command_log` + MQTT publish | `CloudLink` 转 `TaskService::createTask` | 表单 + 目录 + 摘要 + 幂等 |
| FR-T-05/06/08 | 列表 / 详情 / WS | `task/status` 上报（V2 已有） | 列表 / 时间线 / 断线时提示过期 |
| FR-T-07 | MQTT `op=CANCEL` + 30 s 无回执标 `DELIVERY_UNKNOWN` | 复用 V1 cancel | 二次确认 + 结果提示 |
| FR-S-01/02 | `/ready` + 各仓 `last_heartbeat_at` / `last_status_at` | 心跳与位姿已带时间戳 | HealthBar + 新鲜度（"xs 前"） |
| FR-S-05 | 由注册 / 任务 / 电量事件派告警 | 电量事件已落库 | 告警列表 |
| FR-S-08 | 只读 token 中间件 | — | 只读视图（隐藏全部写操作） |
| **基础设施** | Docker Compose（EMQX 5.8.6 + TLS + 数据卷 + ACL） | 出站 443/8883 | — |

---

## 9. 验收清单（V3 Web 部分）

> **验收结论（2026-12-17，结案）**：本清单由项目所有者在 Ubuntu 实机环境逐项验证通过，V3 演示级验收完成，版本结案。
> - 验收人：项目所有者；验证环境：Ubuntu（Cloud + EMQX 5.8.6 + Edge + AMR 实机）。
> - 验收级别：**演示级**（单一操作员、演示 + 排障场景，符合 §1 范围）。生产级 HA / TLS / 集群 / MySQL 实跑不在 V3 范围，见 §10 风险与待办。
> - 自动化佐证：Cloud pytest 29 passed、Web 25 tests + type-check + build 全绿；仿真本体 `git diff` 零改动。

**接入（enroll + 注册，新增）**
- [x] 首次启动：无凭据 → enroll 成功 → `edge_credentials.json` 落盘（权限 0600）→ 连上 broker → 选择器 ≤ 10 s 出现该仓库。
- [x] 第二次启动：**跳过 enroll**，直接 CONNECT（Cloud 侧 enroll 接口零调用）。
- [x] 撤销该仓库凭据后重启 Edge：CONNECT 被拒 → 自动重新 enroll → 收到 401 → **停止重试**、本地降级、Web 出现高优告警。
- [x] `kill -9` 掉 Edge，≤ 15 s 变离线；重启后 ≤ 10 s 恢复，**DB 仍只有 1 行**。
- [x] 网络闪断 3 s 后恢复：不误报离线，重连后 retained register 自动重发，注册表不重复。
- [x] 起两个同名 `warehouse_id` 的 Edge：第二个被拒（`register/ack`）、列表仍 1 行、Web 有冲突告警，**且两边日志不在刷屏重试**。
- [x] 重启 Cloud：≤ 5 s 通过 retained 重建列表；**若 broker 也重启过（数据卷已挂）**，注册表仍能重建。
- [x] 停掉 Edge 后进入该仓库：页面降级、写操作禁用、显示最后同步时间。
- [x] `EDGE_ALLOW_DIRECT_HTTP=false` 时，全流程无一处 Cloud→Edge HTTP 调用（抓包或日志验证）。

**地图同步（新增）**
- [x] 首次接入（Cloud 无该仓地图）：Edge 自动上传，Cloud 侧 `cloud_map_version` 出现 `source=edge_upload`，Web 能渲染。
- [x] 在 Cloud 侧上传新版本 → Edge 收到 `map/sync` → 下载、校验 sha、原子替换 → register 的 `map_sha256` 更新 → Web 提示刷新。
- [x] 同一 `sha256` 重复触发同步：返回 `deduplicated`，两侧都不动，**不产生新版本行**。
- [x] 故意传一个损坏的 zip（sha 不匹配）：Edge **拒绝替换**、继续用旧地图、上报失败事件；Cloud 侧该版本标 `rejected`。
- [x] 换图后 AMR 位置与新地图对齐（误差 ≤ 0.05 m）；`zones/stations/walls/gates` 全部按新版本解析。

**地图与机器人**
- [x] 切换仓库 ≤ 1 s，地图 / AMR / 任务 / 轨迹全部切换，连续 5 次无串仓。
- [x] 地图比例正确：比例尺与 10 m 实测误差 ≤ 1 px；站点坐标读数误差 ≤ 0.05 m。
- [x] 6 区域 / 6 站点 / 1 窄道 / 6 段墙体全部渲染；无膨胀层。
- [x] AMR 位置按 1 Hz 更新、帧间平滑。
- [x] **断掉 Edge 的 MQTT（`iptables` 丢弃 8883）：3 s 内变黄 `stale`（显示"xs 前"），15 s 内变灰"失联"，位置停止更新且不跳变**；恢复后 ≤ 2 s 转正常。全程**不出现任何 HTTP 拉取**。
- [x] 点击 AMR 能看到状态、电量、当前任务并可跳转。
- [x] 打开某台 AMR 轨迹，跑一趟后折线与实际路径重合；关掉后不再绘制；切仓后清空。

**任务**
- [x] 建任务：2 AMR + 2 货物，端到端到 `SUCCEEDED`，进度四量正确。
- [x] 连点提交 5 次只产生 1 个任务。
- [x] 取消任务 5 s 内变 `CANCELLED`；重复取消有明确提示。
- [x] **Edge 离线时建任务：Cloud 显示"已发出、待确认"，30 s 后转 `DELIVERY_UNKNOWN`；Edge 上线后（消息未过期）自动执行，状态回传后 Cloud 转 `RUNNING`**。
- [x] Edge 离线超过 `message_expiry_interval` 再上线：**不会**执行这条过期任务（安全要求）。
- [x] 离线 AMR 在选机列表中 disabled 且显示原因。

**通用**
- [x] 浏览器断网 1 min 后恢复，自动重连并补快照。
- [x] 所有状态不只靠颜色区分。
- [x] 告警中心能看到低电、任务失败、Edge 上下线、注册冲突、地图同步失败五类事件。

---

## 10. 风险与待办

| # | 事项 | 影响与对策 |
| --- | --- | --- |
| 1 | **Edge 目前完全没接 Cloud 链路**（`amr_communication.cpp` 只订 AMR topic，全仓无人发布 `task/status`） | M0 要新建 `CloudLink`，这是 V3 最大的工作量，不是"加个客户端" |
| 2 | `amr_agent` 上报仍 5 s（状态与心跳合一定时器） | 不改则位置延迟 5–6 s，UI 必须显示新鲜度；要 1 Hz 需拆定时器（清单见 §7.6） |
| 3 | **公网下所有 Cloud→Edge 调用都失效** | 已从设计中删除；任何遗留代码路径都是隐患，M0 验收要显式验证"关闭直连也能跑通" |
| 4 | retained 注册的"陈旧"问题 | 不再靠反连探测；改为 `sent_at` 时效 + 心跳兜底 + **reconnect 时无条件重发**。broker 侧必须挂数据卷 |
| 5 | LWT 延迟依赖 keepalive | `kill -9` 判定要等 ≈1.5×keepalive（+`will_delay_interval`）；建议 keepalive=10 s，心跳超时 15 s 并行判定 |
| 6 | **地图双向同步的冲突** | 两侧都改过时用"Edge 赢 + Cloud 保留旧版 + 告警"，必然存在"Cloud 上那份被推翻"的时刻；这是刻意取舍（§7.5.1），不是 bug |
| 7 | 换地图时若正在跑任务 | V3 不解决热更新；**换图应在无任务时进行**，Web 加确认弹窗提示在跑任务数 |
| 8 | 多仓库演示需要第二个 Edge 实例 | 不同端口 + 不同 SQLite；`WAREHOUSE_ID` 必须不同，否则第二个会被判冲突拒绝 |
| 9 | `.env.example` 含真实密码 | 上线前必须换占位值并轮换；**enrollment token 也不要提交** |
| 10 | 地图包可能没有 `traffic_gates.yaml`（或 metadata 未声明 `files.traffic_gate`） | 渲染层需容忍缺失（该地图无窄道），overlay 里 `gates: []` |
| 11 | 1 Hz 后写放大 | 10 台 × 1 Hz = 10 写/秒；必须"内存实时 + 5 s 合并落库"，否则 SQLite WAL 持续膨胀 |
| 12 | **EMQX 单点** | 挂掉 = 所有仓库失联（Edge 仍跑本地任务）。V3 接受；高可用是集群 + 负载均衡，属 V4 |
| 13 | **Cloud 侧时钟与 Edge 时钟漂移** | 地图 `built_at` 比较可能失真；所以判等只认 `sha256`，时间戳仅用于展示与"谁更新"的启发式 |

---

## 11. 实施顺序

### 11.0 当前实现状态

> **结案更新（2026-12-17）**：以下为 2026-12-09 的实现快照。**V3 已于 2026-12-17 在 Ubuntu 实机完成端到端验收并结案**（见 §9 验收结论）：EMQX 5.8.6 的 enroll / ACL / CONNACK / LWT / retained register、地图 zip 上传下载与 sha 判等、1 Hz 位姿经 broker→Cloud→WS→Web 实时显示均已实机验证通过；自动化佐证 Cloud 29 passed、Web 25 tests + type-check + build 全绿。下方「未验证 / 明确未实现」中，生产证书自动签发、MySQL 实跑、Cloud 重启后持久 outbox 仍属 V3 非承诺范围（§10）；Edge C++ 已在 Ubuntu 实机编译运行。频率后续改为 `amr_config.yaml` 的 `timing:` 段可配置（默认 10 Hz），地图底色改白、traffic_gate 红虚线框、地图/任务区可拖拽分隔条均已实现。

**历史快照（2026-12-09）：**

- **Implemented（Web）**：仓库上下文、Canvas 地图、AMR 插值与轨迹、任务表单/详情/取消、地图版本上传/回滚、告警与单条 WS；`npm run build`、7 项 Vitest 通过。支持 `VITE_API_MODE=demo|api`：demo 为纯前端内置数据，api 走同源 `/api/v1/*` 与 `/ws/dashboard`；Vite dev 将 `/api`、`/ws` 代理到 `127.0.0.1:9000`。命令行 `VITE_*` 优先级高于 `.env.local`。
- **Implemented（Cloud server）**：`cloud_platform/server/` 已实现 REST/WS、Argon2 管理员口令、HttpOnly cookie + CSRF、只读分享链接、SQLite WAL/MySQL DSN、MQTT 5.0 持久会话与 600 s 本地 outbox、仓库注册/冲突/心跳超时、1 Hz 位姿快照与 5 s 降频落库、300 点内存轨迹、任务幂等/审计/30 s 未受理告警、地图 zip 校验/PGM→PNG/overlay/版本管理、Edge enroll/renew 与 EMQX 内置库 ACL 下发。**21 项 pytest**（含 8 项 Edge 字段级契约测试）与真实进程健康检查/SPA 检查通过。
- **Implemented（Edge `CloudLink`，2026-12-09 新增）**：`edge_server/src/cloud/` 交付 `CredentialStore`（0600 凭据缓存 + 持久 `edge_instance_id`）、`EnrollClient`（HTTPS enroll/renew/地图上传下载，手写 multipart）、`PoseAggregator`（1 Hz 全量帧）、`CloudLink`（第二条 MQTT 5.0 连接、retained register + LWT、心跳、1 Hz 聚合、任务 `CREATE`/`CANCEL` 与 `task/status` 回执、地图 `sha256` 比对与「两侧都改 Edge 赢」、renew 后重建连接、正常退出发 offline retained register）。配套改造：`config.cpp` 新增**并列** `cloud` 段（原有 `mqtt` 段仍是 Edge↔AMR 本地链路，语义未改动）、`MqttClient` 增加连接回调与 `publish_online_on_connect`（Cloud 链路强制 `false`，避免自动 online 覆盖 retained register）、`TaskService` 增加状态变化回调、`RobotManager` 增加 `getAllStatusSnapshots()`、`main.cpp` 接入 `app.shutdown()`。`cloud.enable=false` 为默认，V1/V2 行为不变。
- **验证方式（本机限制）**：开发机无 `g++ / clang++ / MSVC`，无法完整编译 C++ Edge。改用 `edge_server/scripts/check_cloud_contract.py` 静态校验 include、topic 常量、REST 路径、JSON 字段、配置键与 §11.1 的 6 条硬约束（**138 checks, 0 failure**），并用 `cloud_platform/server/tests/test_edge_contract.py` 把 Edge 产出的精确 payload 形状喂给真实 Cloud `Runtime.handle_*` 与 `EnrollmentService`（**21 passed**）。完整 CMake 构建仍需在 Ubuntu/WSL/CI 上补做。
- **部署边界**：Compose 只绑定回环地址，公网入口须由 Caddy/Nginx 终止 HTTPS；`deploy/certs/` 需放置服务器证书；先用 `deploy/bootstrap_broker.py` 创建 Cloud MQTT 账号，再用 `scripts/manage.py enroll-token` 发放 Edge 注册令牌。Cloud outbox 仅在 Cloud 进程存活期间有效，不承诺 Cloud 重启后的任务持久投递；旧 MQTT 密码保留 24 h 后由维护任务删除。
- **未验证 / 明确未实现**：真实 EMQX 5.8.6 的 MQTT TLS、ACL、CONNACK、session expiry、LWT 与 retained register 端到端联调；enroll 的 EMQX 管理接口格式按官方 API 编写，需在联调环境复核版本差异与证书域名；真实地图 zip 上传/下载、`sha256` 判等与原子替换分支；1 Hz 位姿经 broker→Cloud→WS→Web 的实时显示；生产证书自动签发、MySQL 实例实跑、Cloud 重启后的持久 outbox、Edge C++ 全量编译。

> 下表是**实施顺序记录**（M0→M3），不是待办清单；M0/M1/M2 的代码均已按上列状态交付，剩余工作集中在「真实环境联调」。

分批交付，顺序不能倒：**M0 全部是 Edge 出站能力，不做完 Cloud 没有任何数据可吃**。

| 批次 | 内容 | 为什么这个顺序 |
| --- | --- | --- |
| **M0** | Edge `CloudLink`：enroll + 凭据缓存 + MQTT 5.0 连接 + retained 注册 + 心跳 + LWT + 1 Hz 聚合推送 + `MapSync` | 全部是 Edge 出站能力；不做完，Cloud 没有任何数据可吃 |
| **M1** | Cloud 核心：Enrollment + Registry + RobotStatusPipeline + TaskCommand + WSS + Compose（EMQX+TLS+ACL） | 有了 M0 的数据源，才能验证"注册→在线→位姿→任务"闭环 |
| **M2** | Web：仓库选择、地图渲染、AMR 详情、任务表单与进度 | 界面最后做，因为它的数据形状由 M1 决定 |
| **M3** | 告警中心、轨迹、只读链接、诊断包上传 | 加分项，不影响主线验收 |

> **M0 的第一条验收不是"能连上"，而是**：`EDGE_ALLOW_DIRECT_HTTP=false` 且 Cloud 无法访问 Edge 的情况下，全链路仍然工作。这条不过，后面全白做——公网部署时那些反连调用会静默失效，表现为"看板不动"而非报错，是最难查的一类 bug。

### 11.1 实现者必读的 6 条硬约束

1. **不得新增任何 Cloud → Edge 的连接**（HTTP 或 MQTT 都不行）。需要"查 Edge 现状"时，改成让 Edge 上报。
2. **凭据只走 MQTT CONNECT 的 username/password**，绝不出现在任何 retained 消息里。
3. **拒绝注册只发 `register/ack`**，不得往 `warehouse/{id}/register` 发 retained 消息（会覆盖原记录）。
4. **`publish` 成功 ≠ 任务已受理**：只有收到 `task/status` 才转 `ACCEPTED`；30 s 无回执标 `DELIVERY_UNKNOWN`。
5. **换地图必须在无任务时进行**，Web 侧加二次确认；V3 不解决"地图热更新 + 任务迁移"。
6. **Web 只能调 `/api/v1/*` 与一条 WS**，不得让浏览器/小程序拿到 broker 地址或 MQTT 凭据。
