# AMR 行为树（Behavior Tree）实现详解

> **状态：部分 Implemented / 部分 Planned**。本文只描述**当前仓库里真实存在并可运行**的行为树能力，并与「已规划但尚未接线」的部分严格区分。所有结论均以 `robot_ws/src/amr_behavior_manager/` 下的源码为准。
> 本文不是设计任务书；设计任务书见 [`roadmap/v2-resource-arbitration-and-bt.md`](roadmap/v2-resource-arbitration-and-bt.md) 与 [`adr/0002-resource-arbitration-and-bt-layering.md`](adr/0002-resource-arbitration-and-bt-layering.md)。本文回答的是「**代码里到底是怎么跑的、为什么这么写、面试会被问什么**」。

## 0. 一页速读

项目用 **BehaviorTree.CPP v4**（源码自建在 `third_party/btcpp_v4/install`）+ 自研的 **`BehaviorTreeRuntime` / `BtContext` / 自定义节点**，把「单段导航（nav leg）」包装成行为树执行。

当前**默认加载**的是 `config/behavior_trees/nav_leg_tree.xml`；通过 `bt_tree:=carry` 可切换加载 `carry_tree.xml`（`use_bt_execution=true` 时生效），由行为树驱动「取货→抓取→送货→放置→上报」全流程。默认树结构极简：

```text
ReactiveSequence
 ├─ BatteryOK          （电量条件，真实生效）
 └─ GateTraffic        （路权门控控制节点，未获批时暂停，子节点为导航）
     └─ NavigateToPose （StatefulActionNode，异步导航）
```

完整搬运流程树 `carry_tree.xml` 已写好，并在 `bt_tree:=carry` 时由 `init()` 加载。`Grasp / Place / Report / AbortAndReport` 在 carry 模式下参与编排；`ReleaseTrafficRight` 仍注册未执行。`nav_leg` 模式下，任务状态机（`task_state` 迁移、抓取/放置计时、上报）仍由 C++ 承担，行为树只做单腿导航。

一句话总结：**`nav_leg` 是「BT 做单腿导航 + C++ 状态机编排」的保守形态；`carry` 是「BT 做单趟搬运编排 + TrafficGate 旁路路权」的进阶形态。默认仍走 `nav_leg`，`carry` 为可切换的新能力。**

## 1. 技术选型

- **库**：BehaviorTree.CPP **v4**（XML 根节点 `BTCPP_format="4"`）。
- **可视化**：Groot2（依赖能力已随库具备，`groot2_publisher.h` / `groot2_protocol.h` 存在，但**当前代码没有接入 Groot2 Publisher**，属 Planned）。
- **为什么 v4 而不是 v3**：
  - `StatefulActionNode` 把异步节点规范成 `onStart() / onRunning() / onHalted()` 三段，天然匹配 ROS2 Action 的「发送→轮询→取消」模型，避免手写线程。
  - v4 的 `ReactiveSequence` 语义明确、配合 `halt()` 能实现「条件失效立即打断异步节点」。
  - XML 用 `BTCPP_format="4"` 明确版本，Groot2 与 v4 配套。
- **依赖来源**：ROS2 Humble 下 `behaviortree_cpp` 没有官方 rosdep 包，项目采用**源码构建到本地前缀** `third_party/btcpp_v4/install`，构建时 source 其 `local_setup.bash`（见 §12）。这是 ADR-0002 第 12 条决策的落地方式。

## 2. 文件清单与职责

| 文件 | 职责 | 状态 |
| --- | --- | --- |
| `robot_ws/src/amr_behavior_manager/include/amr_behavior_manager/bt_nodes.h` | 定义 `BtContext`（回调集合）与 `registerAmrBtNodes()` | Implemented |
| `robot_ws/src/amr_behavior_manager/src/bt_nodes.cpp` | 实现并注册自定义节点 | Implemented |
| `robot_ws/src/amr_behavior_manager/include/amr_behavior_manager/behavior_tree_runtime.h` | `BehaviorTreeRuntime` 接口 | Implemented |
| `robot_ws/src/amr_behavior_manager/src/behavior_tree_runtime.cpp` | 加载 XML、建树、写黑板、`tickOnce()` | Implemented |
| `robot_ws/src/amr_behavior_manager/config/behavior_trees/nav_leg_tree.xml` | 默认单腿导航树 | Implemented |
| `robot_ws/src/amr_behavior_manager/config/behavior_trees/carry_tree.xml` | 完整搬运流程树（`bt_tree:=carry` 时加载） | Implemented（待仿真回归） |
| `robot_ws/src/amr_behavior_manager/config/behavior_trees/home_tree.xml` | 返航树（BT 模式） | Implemented |
| `robot_ws/src/amr_behavior_manager/src/amr_behavior_manager_node.cpp` | 装配：注入回调、100ms ticker、结果回调 | Implemented |
| `robot_ws/src/amr_behavior_manager/CMakeLists.txt` / `package.xml` | `find_package(behaviortree_cpp)`、链接依赖 | Implemented |

## 3. 核心概念（面试基线）

### 3.1 Tick 与 NodeStatus

行为树是**有副作用的决策/执行结构**，靠 `tickOnce()` 周期性驱动。每个节点一次 tick 返回三种状态之一：

| 状态 | 含义 | 示例 |
| --- | --- | --- |
| `SUCCESS` | 本次 tick 完成 | 条件满足、同步动作完成 |
| `FAILURE` | 本次 tick 失败 | 条件不满足、导航失败 |
| `RUNNING` | 未完成，下次继续 | 导航进行中 |

`BehaviorTreeRuntime::tickOnce()` 每 100ms 被调用一次（见 §7），返回值当前被忽略，真正驱动导航的是节点内部对 `m_bt_nav_status` 的轮询。

### 3.2 Blackboard 与 Ports

- **Blackboard**：树内共享的键值黑板。本项目写入这些键：
  - `bt_context`：`std::shared_ptr<BtContext>`，节点从黑板取回调。
  - `goal`：`geometry_msgs::msg::PoseStamped`，本次导航目标。
  - `goods_approved` / `traffic_granted` / `battery_low`：`bool`，由 ticker 每 tick 刷新。
- **Ports**：节点的显式输入/输出接口，XML 里用 `goal="{goal}"` 把黑板键接到输入端口；`NavigateToPose` 声明 `InputPort<geometry_msgs::msg::PoseStamped>("goal")`。

### 3.3 控制节点

- `Sequence`：从左到右，任一子节点 `FAILURE` 即整体失败，全 `SUCCESS` 才成功。
- `ReactiveSequence`：与 `Sequence` 同序，但**每个 tick 都从第一个子节点重新 tick**；遇到 `RUNNING` 会 `halt()` 后续兄弟节点并返回 `RUNNING`。约束是**只允许一个异步子节点**。适合「条件持续成立才允许异步节点继续」的场景。
- `Fallback`：从左到右，任一子节点 `SUCCESS` 即成功，全失败才失败；常用于「主流程失败则走兜底」。

### 3.4 节点类型

- `ConditionNode`（条件）：无副作用，只返回 `SUCCESS/FAILURE`；本项目用 `registerSimpleCondition` 注册 `GoodsApproved`、`TrafficGranted`、`BatteryOK`。
- `StatefulActionNode`：异步动作三件套：
  - `onStart()`：IDLE→RUNNING 时调用一次，发起动作；
  - `onRunning()`：已 RUNNING 时每 tick 调用，轮询是否完成；
  - `onHalted()`：被父节点 `halt()` 时调用，做清理。
- `SyncActionNode` / `SimpleActionNode`：同步动作，一个 tick 内返回终态；本项目 `Grasp/Place/Report/AbortAndReport/ReleaseTrafficRight` 都是 `registerSimpleAction`。

## 4. 自定义节点清单

所有节点定义在 [`robot_ws/src/amr_behavior_manager/src/bt_nodes.cpp`](../../robot_ws/src/amr_behavior_manager/src/bt_nodes.cpp)，通过 `registerAmrBtNodes()` 注册。

### 4.1 NavigateToPose（`NavigateToPoseStatefulNode`）

- 输入端口：`goal`（`PoseStamped`）。
- `onStart()`：
  1. 从黑板取 `bt_context`；
  2. 读 `goal`，校验 `header.frame_id` 非空；
  3. 调 `context->navigate(goal)`（对应节点里的 `m_nav_client->navigateToPose(goal)`，并把 `m_bt_nav_status=0`）；
  4. 返回 `RUNNING`（导航是异步的）。
- `onRunning()`：
  1. 读 `context->navigation_status()`；
  2. `0` → `RUNNING`，`1` → `SUCCESS`，`2` → `FAILURE`。
- `onHalted()`：调 `context->cancel_navigation()`。

> 面试点：为什么用 `StatefulActionNode` 而不是 `ThreadedAction`？因为 ROS2 Action 本身已是异步请求-应答，不需要再开线程；`onStart/onRunning/onHalted` 正好映射「发 goal / 轮询 result / 取消 goal」，且 `halt()` 能由树统一触发取消，避免导航线程泄漏。

### 4.2 条件节点

| 节点 | 注册方式 | 语义 | 当前真实值来源 |
| --- | --- | --- | --- |
| `GoodsApproved` | `registerSimpleCondition` | 货物已被 Edge 批准才可搬运 | `!m_current_goods.empty()` |
| `BatteryOK` | `registerSimpleCondition` | 电量未低才可前进 | `m_battery > 20.0f` |

### 4.2.1 路权门控控制节点

| 节点 | 注册方式 | 语义 |
| --- | --- | --- |
| `GateTraffic` | `registerNodeType<GateTrafficNode>` | `ControlNode`（单子节点）；未获批时返回 `RUNNING` 且不 tick 子节点（暂停），获批后 tick 子 `NavigateToPose` |

### 4.3 同步动作节点

| 节点 | 语义 | 状态 |
| --- | --- | --- |
| `Grasp` | `StatefulActionNode`；发布 `GRASPING`，延时后发布 `TRANSPORTING` | carry 树执行 |
| `Place` | `StatefulActionNode`；发布 `PLACING` 并延时 | carry 树执行 |
| `Report` | 发布 `CARRY_COMPLETED` | carry 树执行 |
| `AbortAndReport` | 发布 `CARRY_ABORTED` 并释放路权，返回 `FAILURE` | carry 树执行 |
| `ReleaseTrafficRight` | 调 `TrafficGate::onTaskFinished(true)` 兜底释放 | carry 树 `Report` 之后执行 |

## 5. BtContext 注入模式（为什么这么设计）

`BtContext` 是一个纯回调结构体，定义在 `bt_nodes.h`：

```cpp
struct BtContext {
    std::function<bool()> goods_approved;
    std::function<bool()> traffic_granted;
    std::function<bool()> battery_low;
    std::function<bool(const geometry_msgs::msg::PoseStamped&)> navigate;
    std::function<void()> grasp;
    std::function<void()> place;
    std::function<void(bool)> report;
    std::function<void()> release_traffic_right;
    std::function<int()> navigation_status;
    std::function<void()> cancel_navigation;
};
```

`AmrBehaviorManagerNode::init()` 构造 `BehaviorTreeRuntime` 后，把 `BtContext` 里的每个回调绑定到节点成员（`m_nav_client`、`m_traffic_gate`、`m_battery` 等），再把 `bt_context` 放进黑板。

**设计动机与取舍**：
- **解耦**：BT 节点不直接依赖 ROS2 node、`NavigationClient`、`TrafficGate` 的类定义，只依赖 `std::function`。节点可脱离 ROS 环境单测（造假的 `BtContext` 即可）。
- **桥接副作用**：行为树是无副作用的“决策骨架”，真正的 I/O（导航、发 MQTT、改状态）由回调落到节点里，边界清晰。
- **代价**：回调多了之后定位链路变长，需要在文档里显式记录「谁注入了什么」（即本文 §7）。

## 6. 两棵树：已加载 vs 未加载

### 6.1 `nav_leg_tree.xml`（实际加载）

```xml
<root BTCPP_format="4" main_tree_to_execute="NavLegTree">
  <BehaviorTree ID="NavLegTree">
    <ReactiveSequence>
      <BatteryOK/>
      <GateTraffic>
        <NavigateToPose goal="{goal}"/>
      </GateTraffic>
    </ReactiveSequence>
  </BehaviorTree>
</root>
```

执行语义：

1. 每个 tick 先判 `BatteryOK`；
2. 电量正常才 tick `GateTraffic`，由其决定是否放行内部 `NavigateToPose`；
3. 导航中返回 `RUNNING`；
4. 电量中途变 `FAILURE` 时，`ReactiveSequence` 会 `halt()` 导航子节点 → `onHalted()` → `cancelNavigation()`。

### 6.2 `carry_tree.xml`（`bt_tree:=carry` 时加载）

```xml
<root BTCPP_format="4" main_tree_to_execute="CarryTree">
  <BehaviorTree ID="CarryTree">
    <Fallback>
      <Sequence>
        <BatteryOK/>
        <GoodsApproved/>
        <GateTraffic>
          <NavigateToPose goal="{pickup_goal}"/>
        </GateTraffic>
        <Grasp/>
        <GateTraffic>
          <NavigateToPose goal="{dropoff_goal}"/>
        </GateTraffic>
        <Place/>
        <Report/>
        <ReleaseTrafficRight/>
      </Sequence>
      <AbortAndReport/>
    </Fallback>
  </BehaviorTree>
</root>
```

这是「取货→送货→上报」的完整编排树。`bt_tree:=carry` 时由 `init()` 加载，并绑定 `{pickup_goal}` / `{dropoff_goal}` 两个黑板键。每个 `NavigateToPose` 都由 `GateTraffic` 包裹：未获批时控制节点返回 `RUNNING` 暂停子节点，获批后放行；导航的取消/等待点/重发 D 仍由 `TrafficGate` 旁路完成。

## 7. 运行时装配

装配逻辑集中在 [`amr_behavior_manager_node.cpp`](../../robot_ws/src/amr_behavior_manager/src/amr_behavior_manager_node.cpp) 的 `init()`。

1. 读参数 `use_bt_execution`（默认 `false`，见 §12）。
2. 构造 `BehaviorTreeRuntime`，`init(nav_leg_tree.xml 路径)`：
   - 建 `BtContext`；
   - `registerAmrBtNodes(factory, context)`；
   - `factory.registerBehaviorTreeFromFile(xml)`；
   - `createTree("NavLegTree")`；
   - 黑板写 `bt_context`，并初始化 `goods_approved/traffic_granted/battery_low=false`、`goal={}`。
3. 注入 `BtContext` 回调到节点成员。
4. 若 `use_bt_execution=true`，创建 **100ms wall timer**：

```text
if(!m_bt_nav_active) return;
setGoodsApproved(!m_current_goods.empty());
setTrafficGranted(true);          // 当前恒 true
setBatteryLow(m_battery <= 20.0f);
tickOnce();
```

5. `navigateToGoodsPoint()` 的 BT 分支：

```text
m_traffic_gate->onGoalStarted(goal);
if(use_bt_execution) { m_bt_runtime->setGoal(goal); m_bt_nav_active = true; return; }
m_nav_client->navigateToPose(goal);   // 非 BT 直连
```

6. 导航结果回调（BT 与非 BT 共用）：

```text
success = (result.code == SUCCEEDED);
m_bt_nav_status = success ? 1 : 2;
m_bt_nav_active = false;
was_awaiting = m_traffic_gate->isAwaitingTraffic();
m_traffic_gate->onNavigationResult(success);
if(was_awaiting) return;
if(m_returning_home) onReturnHomeResult(success); else onNavigationResult(success);
```

### 关键变量

| 变量 | 类型 | 含义 |
| --- | --- | --- |
| `m_bt_nav_status` | `std::atomic<int>` | `0=RUNNING / 1=SUCCESS / 2=FAILED·CANCELED` |
| `m_bt_nav_active` | `std::atomic<bool>` | 是否允许 ticker 驱动树 |
| `m_bt_timer` | `wall_timer` | 100ms 驱动 `tickOnce()` |

## 8. 一次导航腿的时序

以「去取货点」这一腿为例（`use_bt_execution=true`）：

```text
handleGoodsResponse
  -> beginGraspThenNavigate()
  -> navigateToGoodsPoint(false)
  -> onGoalStarted(goal)               // TrafficGate 记录当前目标
  -> m_bt_runtime->setGoal(goal)       // 写黑板 goal
  -> m_bt_nav_active = true
  -> [100ms ticker] setGoodsApproved / setTrafficGranted / setBatteryLow
  -> tickOnce() -> ReactiveSequence -> BatteryOK -> TrafficGranted -> NavigateToPose.onStart()
  -> context->navigate(goal) -> m_bt_nav_status=0 -> NavigationClient.navigateToPose(goal)
  -> [ticker 继续] NavigateToPose.onRunning() 读 m_bt_nav_status=0 -> RUNNING
  -> Nav2 result 到达
  -> result_cb: m_bt_nav_status=1, m_bt_nav_active=false
  -> TrafficGate.onNavigationResult(success)
  -> node.onNavigationResult(success)  // C++ FSM：NAVIGATING_TO_PICKUP -> GRASPING
```

要点：
- 导航**发起**在 BT 节点里，**完成后的状态迁移**在 C++ 的 `onNavigationResult()` 里。
- `m_bt_nav_active` 在结果回调被置 `false`，ticker 随即停止驱动树；下一腿由 C++ 计时器再次 `navigateToGoodsPoint()` 重新拉起。

同一流程的 mermaid 时序图（`use_bt_execution=true`）：

```mermaid
sequenceDiagram
    autonumber
    participant Node as AmrBehaviorManagerNode
    participant RT as BehaviorTreeRuntime
    participant Seq as NavLegTree(ReactiveSequence)
    participant Nav as NavigateToPose
    participant Client as NavigationClient
    participant Nav2 as Nav2 ActionServer

    Node->>RT: setGoal(goal) 写黑板 goal
    Node->>Node: m_bt_nav_active = true

    loop 每 100ms，ticker 激活期间
        Node->>RT: setGoodsApproved/setTrafficGranted/setBatteryLow
        Node->>RT: tickOnce()
        RT->>Seq: tick()
        Seq->>Seq: BatteryOK -> TrafficGranted
        Seq->>Nav: tick(goal)
        Nav->>Nav: onStart() -> context->navigate(goal)
        Nav->>Node: m_bt_nav_status = 0
        Node->>Client: navigateToPose(goal)
        Client->>Nav2: async_send_goal
        alt 后续 tick 且导航未完成
            Seq->>Nav: onRunning() 读 m_bt_nav_status==0 -> RUNNING
        end
    end

    Nav2-->>Client: result(success)
    Client->>Node: m_bt_nav_status = 1/2; m_bt_nav_active = false
    Node->>Node: TrafficGate.onNavigationResult(success)
    Node->>Node: was_awaiting? return : onNavigationResult(success)
    Note over Node: C++ FSM 接棒：NAVIGATING_TO_PICKUP -> GRASPING
```

## 9. 与任务状态机、交通路权的关系（混合现实）

### 9.1 任务状态机仍在 C++

`task_state`（`ACCEPTED → NAVIGATING_TO_PICKUP → GRASPING → TRANSPORTING → PLACING → ...`）的迁移有两种来源：

- `nav_leg` 模式：由 C++ `onNavigationResult()` + `grasp/place` 计时器完成。
- `carry` 模式：由 BT 节点回调完成——`Grasp` 发 `GRASPING`、`Grasp` 延时结束发 `TRANSPORTING`、`Place` 发 `PLACING`、`Report` 发 `CARRY_COMPLETED/ABORTED`。

### 9.2 交通路权由 `GateTraffic` 门控 + `TrafficGate` 执行

- **门控**：`GateTraffic` 控制节点读 `ctx->traffic_granted()`（= `!TrafficGate::isAwaitingTraffic()`）。未获批时返回 `RUNNING` 且不 tick 子 `NavigateToPose`，使树停在“等待”而不是 `FAILURE`。
- **执行**：`TrafficGate` 类旁路完成「进区申请 → 被拒取消导航 → 等待点 → 获批重发 D → 出区释放」。
- 二者配合后，BT 树明确体现“未获批不放行”，同时避免把路权等待误判为任务失败。

> 为什么用 `GateTraffic` 控制节点、而不是把 `TrafficGranted` 做成 `ReactiveSequence` 的兄弟条件：兄弟条件返回 `FAILURE` 会让整条 `ReactiveSequence` 失败并走 `AbortAndReport`（把“等待”误判为“任务失败”）。控制节点未获批时返回 `RUNNING`，语义才是“暂停”。

### 9.3 返航走独立 `home_tree.xml`

`use_bt_execution=true` 时，`returnToHome()` 切换到独立 `home_tree.xml`（只含 `NavigateToPose goal="{home_goal}"`）走 BT；`use_bt_execution=false` 时仍直连 `NavigationClient`。两种模式下的返航交通等待都由 `TrafficGate` 旁路承担。

## 10. 关键取舍与已知边界

| 事实 | 定性 | 面试应怎么讲 |
| --- | --- | --- |
| `nav_leg`：BT 只做单腿导航，任务 FSM 在 C++ | Implemented | 默认保守形态，V1 已验证路径 |
| `carry`：BT 编排单趟搬运全流程 | Implemented（待回归） | 结果回调区分交通中间态，BT 节点跨路权等待保持 RUNNING |
| 路权真实门控 `GateTraffic` | Implemented | 控制节点暂停/放行 + `TrafficGate` 旁路执行 |
| `ReleaseTrafficRight` 已接 carry 收尾 | Implemented | `Report` 后兜底释放；`AbortAndReport` 也释放 |
| `Grasp/Place` 为带 1s 延时的 StatefulActionNode | Implemented | 与 C++ 计时一致，并补回 `TRANSPORTING` 状态迁移 |
| `BatteryOK` 失败走 `AbortAndReport` | Implemented | `Fallback(Sequence(...), AbortAndReport)`；电量在搬运开始时检查 |
| 自动回充 v1（`auto_charge_enabled`） | Implemented（opt-in） | 空闲低电量 → 回家 → 充电 → 恢复 IDLE |
| 进/出区滞回 | Implemented | `TrafficGate` 用带符号边距 0.10m 双阈值抑制 gate 边界抖动 |
| Groot2 可视化 | Implemented | `bt_groot2_port>0` 时挂 `Groot2Publisher` 推状态 |
| 返航走独立 `home_tree.xml` | Implemented | BT 模式经树，非 BT 模式直连 NavigationClient |
| `use_bt_execution` 默认 false | Implemented | 可灰度：false 走纯 C++ 直连，true 走 BT 腿执行 |

## 11. 面试高频问题与回答要点

### Q1：为什么用行为树，而不是继续 if-else 状态机？

- 状态机表达「状态×事件」的转移，行为树表达「每 tick 可中断、可组合、可可视化的决策树」。
- 条件失效能通过 `ReactiveSequence` 的 `halt()` 立即打断异步节点（如导航），if-else 需要手写取消与回滚。
- 树的组合性（Sequence/Fallback/Decorator）让恢复策略可复用；Groot2 可可视化。
- 但行为树不替代状态机，二者分层：**树负责单腿/单趟的编排，C++ 状态机负责跨消息、跨 MQTT 的顶层任务生命周期**。本项目当前正是这种混合形态。

### Q2：`StatefulActionNode` 和 `ThreadedAction` / `SyncActionNode` 怎么选？

- `SyncActionNode`：一个 tick 内同步完成，适合无 I/O 的动作。
- `ThreadedAction`：自开线程执行 `tick()`，需要自己处理 `halt_requested`，易错。
- `StatefulActionNode`：把异步动作规范为 `onStart/onRunning/onHalted`，由树统一驱动，不自己管理线程；最适合 ROS2 Action 这种「请求-应答」模型。

### Q3：`ReactiveSequence` 和 `Sequence` 的区别？

- `Sequence`：一次顺序求值，子节点 `RUNNING` 时下次从该子节点继续（带记忆）。
- `ReactiveSequence`：**每个 tick 都从第一个子节点重新求值**；任何前序条件从 `SUCCESS` 变 `FAILURE`，都会 `halt()` 后面的异步子节点并返回 `FAILURE`。
- 约束：只允许一个异步子节点。所以 `nav_leg_tree` 里只有 `NavigateToPose` 是异步的。

### Q4：`halt()` 到底做了什么？

- 对 `NavigateToPose` 这种 `StatefulActionNode`，`halt()` 会调 `onHalted()`；本项目 `onHalted()` 调 `cancel_navigation()` 取消 Nav2 Action。
- 这正是「条件失效立即停车/取消导航」的机制入口。

### Q5：`BtContext` 为什么用 `std::function` 注入，而不是让节点直接持有 ROS node？

- 解耦：BT 节点只依赖行为契约，不依赖 ROS2/导航/路权的具体类型，便于脱离 ROS 单测。
- 副作用外置：树保持“决策骨架”纯粹，I/O 由节点回调落回业务对象。
- 代价：回调链路隐式，需要文档（本文）和集中注入点（`init()`）来保证可追溯。

### Q6：`m_bt_nav_status` / `m_bt_nav_active` 是干嘛的？

- `m_bt_nav_status`：BT 节点与导航结果之间的解耦信号，`0/1/2` 映射 `RUNNING/SUCCESS/FAILURE`。
- `m_bt_nav_active`：ticker 的使能开关；结果回调置 false 停止驱动，避免在导航结束后空转/误判。
- 两者都是 `std::atomic`，因为可能被不同回调读写（虽然当前是单线程 executor，atomic 是防御性约定）。

### Q7：BT v4 相比 v3 要注意什么？

- XML 根节点写 `BTCPP_format="4"`。
- 推荐用 `StatefulActionNode`；`ReactiveSequence` 等控制节点语义与 v3 有差异，升级后要回归。
- 树文件与 Groot2 版本要匹配。

### Q8：如果导航失败，BT 会怎么表现？

- 当前 `nav_leg_tree` 只有 `NavigateToPose`，失败时该节点返回 `FAILURE`，`ReactiveSequence` 返回 `FAILURE`，`tickOnce()` 返回 `FAILURE` 但**结果被忽略**。
- 真正处理失败的是结果回调里的 C++ 路径：`onNavigationResult(false)` → 任务 `INTERRUPTED` → `CARRY_ABORTED`。
- 这再次印证：**当前 BT 是执行腿，C++ 是失败处理的权威**。

## 12. 构建与运行

### 12.1 构建 AMR 包

```bash
cd /home/zyr/code/amr_warehouse_collaborative_system/robot_ws
source /opt/ros/humble/setup.bash
source /home/zyr/code/amr_warehouse_collaborative_system/third_party/btcpp_v4/install/share/behaviortree_cpp/local_setup.bash
colcon build --merge-install --symlink-install --packages-select amr_behavior_manager --cmake-args -DBUILD_TESTING=OFF
```

### 12.2 启用 BT 执行

`use_bt_execution` 默认 `false`。启用方式：

```bash
ros2 launch amr_bringup amr_bringup.launch.py use_bt_execution:=true robot_id:=robot01
# 或 start_amr.py：
python3 robot_ws/src/amr_bringup/amr_bringup/start_amr.py --robot-id robot01 --use-bt-execution true
```

切到 carry 全流程树（需 `use_bt_execution:=true`）：

```bash
ros2 launch amr_bringup amr_bringup.launch.py use_bt_execution:=true bt_tree:=carry robot_id:=robot01
```

`false` 时 `navigateToGoodsPoint()` 直接 `m_nav_client->navigateToPose(goal)`，BT 运行时虽构造但 ticker 不启动；`bt_tree` 参数在 `use_bt_execution=false` 时不生效。

### 12.3 用 Groot2 可视化

`bt_groot2_port` 默认 `0`（关闭）。给不同 AMR 指定不同端口后，`BehaviorTreeRuntime` 会在每次创建/切换树时挂一个 `BT::Groot2Publisher`，把节点状态和黑板推给 Groot2：

```bash
# robot01 用 1667，robot02 用 1668
ros2 launch amr_bringup amr_bringup.launch.py \
  use_bt_execution:=true bt_tree:=carry bt_groot2_port:=1667 robot_id:=robot01
```

然后在本地打开 Groot2（BehaviorTree.CPP 官方桌面应用），`Monitor → Connect`，填 `localhost:1667`，即可实时看到 `CarryTree / NavLegTree / HomeTree` 的节点状态与黑板值。端口被占用时运行时只打印一条 `Groot2Publisher init failed` 告警，不影响任务执行。

### 12.4 自动回充（v1，opt-in）

`auto_charge_enabled` 默认 `false`。开启后，AMR 空闲（`IDLE`）且 `BatteryState.is_low` 时，会导航回 home（即 `station06` 的 IDLE 位，作为充电点），到达后进入 `MODE_CHARGING`，直到电量恢复再回 `IDLE`；进行中的任务不会被中断。充电点 lease / 跨任务续充属后续项。

```bash
ros2 launch amr_bringup amr_bringup.launch.py \
  use_bt_execution:=true bt_tree:=carry auto_charge_enabled:=true robot_id:=robot01
```

## 13. 文档关系

- 设计任务书：`docs/architecture/roadmap/v2-resource-arbitration-and-bt.md`
- 分层决策：`docs/architecture/adr/0002-resource-arbitration-and-bt-layering.md`
- 路权控制链与实现规格：`docs/architecture/roadmap/v2-traffic-control-chain.md`、`v2-implementation-spec.md`
- 本文件是上述「规划口径」的**实现现状对照**，冲突时以源码为准。

## 14. `carry_tree.xml` 接入运行时的改造进度（进行中）

> 本节记录改造进度。已落地项以源码为准；未定项标 TBD，不自行选择。

目标：把「`carry_tree.xml` 作为单趟搬运的权威编排器」，C++ 状态机退化为对外上报与副作用执行（`nav_leg` 模式仍保留原路径）。

### 14.1 需要补齐的能力

| # | 当前缺口 | 改造方向 | 状态 |
| --- | --- | --- | --- |
| 1 | `init()` 只加载 `nav_leg_tree.xml` | `BehaviorTreeRuntime` 按 `bt_tree` 选择树 | Implemented |
| 2 | 只有一个黑板键 `goal` | 拆成 `pickup_goal` / `dropoff_goal` | Implemented |
| 3 | `GoodsApproved` 已接 `!m_current_goods.empty()` | 保留，但需明确「货物批准」与「目标点已解析」的先后 | Planned |
| 4 | `TrafficGranted` 恒 `true` | `GateTraffic` 控制节点真实门控 + `TrafficGate` 旁路执行 | Implemented |
| 5 | `Grasp/Place/Report` 已注册未执行 | 接入 `carry_tree`，回调走 `BtContext` | Implemented |
| 6 | 抓取/放置计时在 C++ 计时器 | 改为 BT `Delay` 装饰器或同步动作，或保留 C++ 计时器由 BT 节点触发 | TBD |
| 7 | 失败路径 `AbortAndReport` 未执行 | `Fallback(ReactiveSequence(...), AbortAndReport)` | Implemented |
| 8 | 返航不走 BT | 独立 `home_tree.xml`，BT 模式经树 | Implemented |
| 9 | `task_state` 迁移与 BT 节点进度的一致性 | carry 模式由 `Grasp/Place/Report` 回调驱动，仍待完整映射表 | Partial |

### 14.2 建议的切换策略

- 保持 `use_bt_execution` 开关，先加一个 `bt_tree`（或 `bt_mode`）参数，`false` 时行为与今天完全一致。
- 用「先双跑后切换」：BT 全流程与 C++ 状态机并行输出同一批 `task_state` 事件，比对一致后再让 BT 成为权威。
- 任何一次切换都必须回归 V1.5 验证基线与 V2 路权场景（正常 / 被拒 / 释放 / TTL 兜底）。

### 14.3 为什么不能直接删 C++ 状态机

- 货物申请/批准是 MQTT 异步应答，任务取消、Edge 掉线恢复、货物配额结算等逻辑与 `task_state` 强耦合，现有 C++ 路径是 V1 已验证基线。
- BT 擅长单趟/单腿编排，但不天然擅长「跨消息的顶层生命周期与异常恢复」；这部分要么继续留 C++，要么在 BT 里引入更复杂的并发/记忆节点，收益与风险需要先评估。
