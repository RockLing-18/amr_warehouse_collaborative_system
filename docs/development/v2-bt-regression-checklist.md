# V2 行为树 + 路权回归清单

> 状态：Implemented（对照 `docs/architecture/amr-behavior-tree.md` 的现状）。
> 用途：每次改完 `amr_behavior_manager`（尤其 BT / TrafficGate）后，按此清单回归；每项标注「预期日志信号」。

## 0. 启动参数

- carry 模式：`use_bt_execution:=true bt_tree:=carry`
- Groot2（可选）：`bt_groot2_port:=1667`（robot02 用 1668，不可同端口）
- 双车各用独立终端：`separate_terminals:=true`

## 1. 单 AMR 单趟搬运（基础）

预期状态序列：

```text
task assigned
resolve pickup / dropoff
send navigate goal pickup
GRASPING -> TRANSPORTING -> PLACING -> CARRY_COMPLETED
ReleaseTrafficRight
return home -> send navigate goal home -> returned to home
```

判定：
- pickup goal、dropoff goal、home goal 各只发一次，无循环重发。
- `task_state` 不出现 GRASPING/TRANSPORTING 抖动。

## 2. 单 AMR 返航穿越窄道

预期：
- 返航进区发 `traffic_rights/request`（新 epoch）。
- 无冲突时 `traffic early granted`，出区发 `RELEASE`。
- 若与另一车冲突：`GateTraffic` 暂停 → 等待点 → 获批 `resume D`。

## 3. 双车错峰进窄道（核心）

预期：
- 先到车 `REQUEST -> GRANTED`，后到车 `REQUEST -> PENDING/REJECTED`。
- 后到车在 `GateTraffic` 处保持 `RUNNING`（不 abort），导航被 `TrafficGate` 取消后去同侧等待点。
- 先到车出区 `RELEASE` 后，Edge 提升后到车，后到车 `resume D` 继续。
- 全程无 `CARRY_ABORTED`，无重复 `traffic early granted`（边界抖动已被 0.10m 滞回抑制）。

## 4. 连续两趟任务（树切换）

预期：
- 第一趟 `CarryTree` 完成后切 `HomeTree` 返航。
- 第二趟任务到达时从 `HomeTree` 切回 `CarryTree`，pickup goal 正常发出。
- 无“用旧树/旧目标导航”的串扰。

## 5. 任务取消

预期：
- `handleTaskCancel` → 取消导航 + `AbortAndReport` + `ReleaseTrafficRight`。
- MQTT 出现 `CARRY_ABORTED`，`task_state=INTERRUPTED`（或 CANCELLED 语义）。
- 路权 lease 被释放，不残留占用。
- `NavigationClient::cancelNavigation()` 会额外发一帧 `cmd_vel` 零速（急停兜底）。
- 取消后约 500ms 自动 `returnToHome()`，机器人回到充电点，不停在途中。

## 6. 电量

当前（GoCharge v1，`auto_charge_enabled:=true`）：
- 搬运开始时 `BatteryOK` 检查电量；低于阈值 → `AbortAndReport` → `CARRY_ABORTED`。
- `amr_power_manager` 按 `PowerMode` 积分并发布 `BatteryState.is_low`。
- 空闲且 `is_low` → 回 home 充电点 → `MODE_CHARGING` → 恢复 → 回 `IDLE`。

预期日志：
- `battery low, go to charge point`
- `arrived at charge point, start charging`
- `charge completed`
- Edge 侧 `tbl_robot_battery_log` 写入 `LOW_ENTERED / LOW_CLEARED / FULL / CHARGE_STARTED / CHARGE_STOPPED`。

## 7. Groot2

预期：
- 指定端口后，Groot2 能实时看到当前树、节点状态、黑板。
- 树切换（Task/Home）时 Groot2 显示对应树。
- 端口被占用只告警，不影响任务。

## 8. 已修复的回归项（不可复发）

| 历史 bug | 当前保障 |
| --- | --- |
| `already_handled` 一次性锁存导致返航不再申请 | 已改为按状态重新申请 |
| 返航 resume 目标错误 | `ctx->navigate` 注册 `onGoalStarted` |
| Edge 提升响应缺 epoch 被 AMR 丢弃 | 提升响应带 epoch |
| 同 `request_id` 跨机器人冲突 | `request_id` 含 robot_id + epoch |
| 等待中获批仍等等待点导航 | 获批即 cancel 等待点并恢复 |
| `GateTraffic` 用 DecoratorNode 导致子节点重启 | 改为 ControlNode |
| 多异步节点放 ReactiveSequence 导致 Grasp 重置 | carry 主体改 `Sequence` |

## 9. 地图校验（map_tool）

`tool/map_tool/validator.py` 已实现 `traffic_gates.yaml` 的几何校验：
- `resource_id` 非空且唯一、polygon 4 点/凸/面积 > 0。
- 点序 `P1→P2` 长轴、端边近似等长且垂直长轴、`L_pull`、通道宽度。
- `wait_poses.l1/l2` 各 ≥1、同侧就近（`s` 符号）、同侧间距。
- polygon 边与 `walls.yaml` 不交叉。

未计算项：分叉点公共通道重叠（TBD，打印提示）。
