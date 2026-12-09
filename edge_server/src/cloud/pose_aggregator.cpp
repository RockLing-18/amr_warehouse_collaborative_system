#include "cloud/pose_aggregator.h"

#include "cloud/cloud_time.h"
#include "nlohmann/json.hpp"

using json = nlohmann::json;

namespace edge_server
{
namespace cloud
{

PoseAggregator::PoseAggregator(std::string warehouse_id) : m_warehouseId(std::move(warehouse_id)) {}

std::string PoseAggregator::buildStatusJson(const std::vector<RobotStatusSnapshot>& robots) const
{
    json list = json::array();
    for (const auto& r : robots)
    {
        json item;
        item["robot_id"] = r.robot_id;
        item["instance_id"] = r.instance_id;
        // Cloud 的 RobotInput.state 是自由字符串，枚举沿用 Edge/SRS 的取值，不新增枚举。
        item["state"] = RobotStateToString(r.state);
        item["battery"] = r.battery;
        item["is_charging"] = r.charging;
        item["x"] = r.pose.x;
        item["y"] = r.pose.y;
        item["yaw"] = r.pose.yaw;
        // 空字符串会让 Web 显示成"有任务但没名字"，用 null 表示未分配。
        item["current_task_id"] = r.task_id.empty() ? json(nullptr) : json(r.task_id);
        // timestamp 只有秒精度，补 .000000Z 后与 Cloud iso() 同格式，字典序可比。
        item["updated_at"] = utcIsoFromSeconds(static_cast<std::int64_t>(r.timestamp));
        list.push_back(std::move(item));
    }

    json root;
    root["schema"] = "v3.robot.status.1";
    root["warehouse_id"] = m_warehouseId;  // Cloud 的 MQTT 分发会校验它 == topic 中的 wid
    root["sent_at"] = utcIsoNow();
    root["robots"] = std::move(list);
    return root.dump();
}

}  // namespace cloud
}  // namespace edge_server
