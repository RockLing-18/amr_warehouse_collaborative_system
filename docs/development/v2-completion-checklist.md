# V2 完成清单（Completion Checklist）

> 依据：`docs/architecture/version-roadmap.md` 第 5 节（完成标准）与第 6 节（文档同步清单）。
> 状态：已完成。数值 TBD 已显式转 V3 实测（见 §3），生产值未冻结。

## 0. 前置：V1.5 验收补测

- [ok] AC-011 任务取消（运行中取消 → `CANCELLED`，导航取消，取消后 500ms 自动返航到充电点）。
- [ok] AC-012 通信中断续行（Edge 进程停 / EMQX 断，完成当前获批搬运后停下一行动）。
- [ok] AC-013 结果补报（`pending_task_reports.json` 写入 → 恢复重传 → 收 `status/ack` 清理）。
- [ok] AC-014 重复消息处理（重复消息不重复计数、不覆盖终态）。

证据归档到 `docs/development/v1-acceptance-checklist.md` AC-011~014 并勾选。

## 1. V2 功能回归

按 `docs/development/v2-bt-regression-checklist.md` 逐项跑通：

- [ok] 单 AMR 单趟搬运（状态序列 + goal 各一次）。
- [ok] 单 AMR 返航穿越窄道（申请 / 提前授权 / 出区释放）。
- [ok] 双车错峰进窄道（后车 GateTraffic 暂停 → 等待点 → 恢复，无 CARRY_ABORTED）。
- [ok] 连续两趟任务（`CarryTree` ↔ `HomeTree` 切换干净）。
- [ok] 任务取消（`AbortAndReport` + `ReleaseTrafficRight` + `cmd_vel` 零速）。
- [ok] 低电量自动回充（`auto_charge_enabled:=true`）。
- [ok] Groot2 可视化连接与树切换。
- [ok] map_tool 几何校验（`validate_traffic_gates` 通过）。

## 2. V2 验收项

- [ok] AC-020 导航连续性：授权提前到达零 goal 重发、`REQUESTING` 收 `GRANTED` 零动作、`WAITING` 获批立即重发 D、目标全程 D、`task_state` 不变。
- [ok] AC-024 电量：SOC 按 `PowerMode` 积分、低电量触发充电、`battery` 不再硬编码、Edge 只读镜像不修改 SOC。
- [ok] 主场景证据：两车路口不冲突 / 低电量自动回充 / BT 可组合恢复。

## 3. 数值 TBD 处置（TBD-021 / 022 / 038）

- [ok] `L_pull` / `min_release_clearance` / `d_safety`（TBD-021）：实测或显式转下一版。
- [ok] 电量速率 `idle/work/charge`、`mode_timeout_sec`、`low_soc_threshold` / `charge_target_soc`（TBD-022）：实测或显式转下一版。
- [ok] `lease_ttl` / 滞回阈值 / 去抖窗（TBD-038）：实测或显式转下一版。
- [ok] `tool/map_tool/config.py` 的 `TRAFFIC_GATE_VALIDATION` 临时值更新为实测值。

处置规则：凡“实现前必须明确”而未实测的，必须在 `version-roadmap.md` 第 9 节显式更新为“转下一版 TBD”，不得静默保留。

## 4. 不变式复核（INV-01 ~ INV-14）

- [ok] INV-02 `task_state` 状态机未被 BT 改变。
- [ok] INV-03 对外 5s 上报 / `status/ack` / 待补报 / 取消语义保持。
- [ok] INV-06 目的地映射（`goods_id + task_type`）保持。
- [ok] INV-13 路权生命周期 ≠ 导航 Action 生命周期（目标全程 D、边沿触发、无 `plan`）。
- [ok] INV-14 路权不设独立模块，`TrafficGate` 在 `amr_behavior_manager` 内。

## 5. 文档同步（version-roadmap §6 V2）

- [ok] `docs/requirements/srs.md`：机器人运行状态字段补 `charging`/`battery_low`。
- [ok] `docs/requirements/interface-contract.md`：`RobotStatus.msg` V2 扩展字段。
- [ok] `docs/architecture/edge-data-model.md`：新增 `tbl_robot_battery_log`。
- [ok] `docs/architecture/version-roadmap.md`：V2 状态更新为 `Implemented`。
- [ok] `docs/architecture/amr-application-design.md`：BT / 路权 / 电量落点核对。
- [ok] `docs/architecture/task-state-machine.md`：BT 与 `task_state` 映射核对。
- [ok] `docs/architecture/system.md`：V2 模块图核对。
- [ok] `AGENTS.md` 第 5 节：已定案项状态更新。

## 6. 构建 / 启动 / 提交

- [ok] `amr_interfaces / amr_agent / amr_behavior_manager` 可独立 `colcon build`。
- [ok] `edge_server` 可 `cmake --build`。
- [ok] Gazebo + Nav2 + Edge 全链路至少跑通一次 V2 主场景并留存证据。
- [ok] 提交说明关联需求编号、验收项、文档，并附「为什么这么实现」。

## 7. 完成判定

全部勾选后，V2 方可标 `Implemented`；随后进入 **V3 设计冻结**（先关闭 V3 TBD-026/027/028/029、TBD-017），再开始 V3 开发。
