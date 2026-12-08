#pragma once
#include "spdlog/fmt/fmt.h"
#include <string>

namespace mqtt_topic
{

// -----------------  Cloud / Edge / AMR 相关 MQTT topic  ---------------------//

constexpr const char EDGE_SERVER_STATUS[] = "edge_server/status";

constexpr const char ROBOT_STATUS[] = "amr/{}/status";  // 需要使用robot_id, 通配符+
constexpr const char ROBOT_WILL[] = "amr/{}/will";  // 需要使用robot_id, 通配符+

// AMR 向 edge server 注册相关
constexpr const char ROBOT_REGISTER_REQ[] = "amr/register/request";
constexpr const char ROBOT_REGISTER_RSP_PREFIX[] = "amr/register/response/";

constexpr const char MAP_REQUEST[] = "warehouse/map/request";

// -------------------  Edge <-> Cloud（公网 MQTT，V3）  ----------------------//
//
// 注意与上面 amr/* 的区别：amr/* 是 Edge 与 AMR 在**本地 broker** 上的链路，
// warehouse/* 是 Edge 与 Cloud 在**公网 broker** 上的链路。两组 topic 名字相近
// 但用途不同，尤其 ROBOT_STATUS（amr/{robot_id}/status，AMR -> Edge）与
// CLOUD_ROBOT_STATUS（warehouse/{warehouse_id}/robot/status，Edge -> Cloud 聚合）
// 不是同一条消息，不得混用。
//
// 契约见 docs/requirements/interface-contract.md §9.2；Edge 只订阅本仓库的精确
// topic（不用通配符），通配订阅只发生在 Cloud 侧。

// Edge -> Cloud 上线宣告，QoS 1 + retain；进程消失由 LWT 以同一 topic 代发离线
// warehouse_id 会替换 {}
constexpr const char CLOUD_REGISTER[] = "warehouse/{}/register";

// Cloud -> Edge 注册被拒（仅拒绝时发，非 retained）
// warehouse_id 会替换 {}
constexpr const char CLOUD_REGISTER_ACK[] = "warehouse/{}/register/ack";

// Edge -> Cloud 心跳，QoS 0，5 s 一次
// warehouse_id 会替换 {}
constexpr const char CLOUD_HEARTBEAT[] = "warehouse/{}/heartbeat";

// Edge -> Cloud 全量位姿聚合，QoS 0，1 Hz（不是增量）
// warehouse_id 会替换 {}
constexpr const char CLOUD_ROBOT_STATUS[] = "warehouse/{}/robot/status";

// Cloud -> Edge 地图同步通知，只带 map_version + sha256，不带文件
// warehouse_id 会替换 {}
constexpr const char CLOUD_MAP_SYNC[] = "warehouse/{}/map/sync";

// Cloud -> Edge 任务下发/注入
// warehouse_id 会替换 {}
constexpr const char WAREHOUSE_TASK[] = "warehouse/{}/task";

// Edge -> Cloud 任务状态上报
// warehouse_id 会替换 {}
constexpr const char WAREHOUSE_TASK_STATUS[] = "warehouse/{}/task/status";

// Edge -> AMR 任务下发/取消
// robot_id 会替换 {}
constexpr const char AMR_TASK[] = "amr/{}/task";

// Edge -> AMR 任务共享状态
// warehouse_id、task_id 会替换 {}
constexpr const char WAREHOUSE_TASK_STATE[] = "warehouse/{}/task/{}/state";

// AMR -> Edge 搬运货物申请
// robot_id 会替换 {}
constexpr const char AMR_TASK_GOODS_REQUEST[] = "amr/{}/task/goods/request";

// Edge -> AMR 搬运货物申请响应
// robot_id 会替换 {}
constexpr const char AMR_TASK_GOODS_RESPONSE[] = "amr/{}/task/goods/response";

// AMR -> Edge 任务状态、完成、放弃/中断上报
// robot_id 会替换 {}
constexpr const char AMR_TASK_STATUS[] = "amr/{}/task/status";

// Edge -> AMR 任务状态上报 ACK
// robot_id 会替换 {}
constexpr const char AMR_TASK_STATUS_ACK[] = "amr/{}/task/status/ack";

constexpr const char AMR_TRAFFIC_REQUEST[] = "amr/{}/traffic_rights/request";
constexpr const char AMR_TRAFFIC_RESPONSE[] = "amr/{}/traffic_rights/response";
constexpr const char AMR_TRAFFIC_SUBSCRIBE[] = "amr/+/traffic_rights/request";


inline std::string makeRobotStatusTopic(const std::string& robot_id)
{
    return fmt::format(ROBOT_STATUS, robot_id);
}

inline std::string makeWarehouseTaskTopic(const std::string& warehouse_id)
{
    return fmt::format(WAREHOUSE_TASK, warehouse_id);
}

inline std::string makeWarehouseTaskStatusTopic(const std::string& warehouse_id)
{
    return fmt::format(WAREHOUSE_TASK_STATUS, warehouse_id);
}

// ----------------------  Edge <-> Cloud topic 构造  --------------------------//

inline std::string makeCloudRegisterTopic(const std::string& warehouse_id)
{
    return fmt::format(CLOUD_REGISTER, warehouse_id);
}

inline std::string makeCloudRegisterAckTopic(const std::string& warehouse_id)
{
    return fmt::format(CLOUD_REGISTER_ACK, warehouse_id);
}

inline std::string makeCloudHeartbeatTopic(const std::string& warehouse_id)
{
    return fmt::format(CLOUD_HEARTBEAT, warehouse_id);
}

inline std::string makeCloudRobotStatusTopic(const std::string& warehouse_id)
{
    return fmt::format(CLOUD_ROBOT_STATUS, warehouse_id);
}

inline std::string makeCloudMapSyncTopic(const std::string& warehouse_id)
{
    return fmt::format(CLOUD_MAP_SYNC, warehouse_id);
}

inline std::string makeAmrTaskTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TASK, robot_id);
}

inline std::string makeWarehouseTaskStateTopic(
    const std::string& warehouse_id,
    const std::string& task_id)
{
    return fmt::format(WAREHOUSE_TASK_STATE, warehouse_id, task_id);
}

inline std::string makeAmrTaskGoodsRequestTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TASK_GOODS_REQUEST, robot_id);
}

inline std::string makeAmrTaskGoodsResponseTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TASK_GOODS_RESPONSE, robot_id);
}

inline std::string makeAmrTaskStatusTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TASK_STATUS, robot_id);
}

inline std::string makeAmrTaskStatusAckTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TASK_STATUS_ACK, robot_id);
}

inline std::string makeAmrTrafficRequestTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TRAFFIC_REQUEST, robot_id);
}

inline std::string makeAmrTrafficResponseTopic(const std::string& robot_id)
{
    return fmt::format(AMR_TRAFFIC_RESPONSE, robot_id);
}

}
