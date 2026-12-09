#pragma once

#include <string>
#include <functional>
#include "types.h"

namespace edge_server
{

class TaskService
{
public:
    void init(const std::string& warehouse_id);

    bool createTask(const TransportTask& task, int& code, std::string& message);
    bool getTask(const std::string& task_id, TransportTask& task);
    bool getTaskGoodsStatus(const std::string& task_id, std::vector<TaskGoodsStatus>& statusList);
    bool cancelTask(const std::string& task_id, int& code, std::string& message);
    bool handleGoodsApply(const GoodsApplyRequest& request, GoodsApplyResult& result);
    bool handleAmrTaskStatus(const AmrTaskStatusEvent& event);
    std::string buildTaskStateMessage(const std::string& task_id);
    bool getActiveTasks(std::vector<TransportTask>& tasks);
    bool markTaskInterrupted(const std::string& task_id, const std::string& reason);

    using PublishCallback = std::function<bool(const std::string& topic, const std::string& payload)>;
    void setPublishCallback(PublishCallback callback);

    // V3：任务状态变化后通知 CloudLink 上报 warehouse/{id}/task/status。
    // 只给 task_id，服务层不依赖 Cloud/MQTT/HTTP 类型。
    using StateChangeCallback = std::function<void(const std::string& task_id)>;
    void setStateChangeCallback(StateChangeCallback callback);

private:
    static std::string nowIso8601();
    void notifyStateChanged(const std::string& task_id);

private:
    std::string m_warehouse_id;
    PublishCallback m_publish_callback;
    StateChangeCallback m_state_change_callback;
};

}
