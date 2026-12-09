#pragma once
#include <string>
#include <vector>

#include "types.h"

namespace edge_server
{
namespace cloud
{

// 把 RobotManager 的一次性全量快照编码成 `v3.robot.status.1`。
// 纯数据转换：不读数据库、不碰 MQTT、不依赖 HTTP，方便单独验证。
class PoseAggregator
{
public:
    explicit PoseAggregator(std::string warehouse_id);

    // 全量（不是增量）；0 台机器人也返回 robots: []，兼作弱心跳。
    std::string buildStatusJson(const std::vector<RobotStatusSnapshot>& robots) const;

private:
    std::string m_warehouseId;
};

}  // namespace cloud
}  // namespace edge_server
