#pragma once
#include <atomic>
#include <cstdint>
#include <condition_variable>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_set>

#include "cloud/credential_store.h"
#include "cloud/enroll_client.h"
#include "cloud/pose_aggregator.h"
#include "mqtt/mqtt_client.h"
#include "types.h"
#include "utils/timer.h"

namespace edge_server
{
class ServiceContext;
class RobotManager;

namespace cloud
{

// Edge 侧公网链路的唯一编排者（V3 M0）。
//
// 分层：
//   - EnrollClient  负责 HTTPS 引导面/文件面，CloudLink 只看 EnrollOutcome；
//   - CredentialStore 负责 0600 凭据缓存与实例身份持久化；
//   - PoseAggregator 负责纯数据编码；
//   - TaskService / MapService 通过 ServiceContext 注入，CloudLink 不解析业务语义；
//   - MqttClient 是**第二条**独立连接，与 Edge<->AMR 的本地连接互不影响。
//
// 不可协商：本类只向 Cloud 出站，永不监听端口，永不接受 Cloud 的反向连接。
class CloudLink
{
public:
    CloudLink(const CloudCfg& cfg,
              const std::string& warehouse_id,
              std::shared_ptr<ServiceContext> context,
              std::shared_ptr<RobotManager> robots);
    ~CloudLink();

    // 同步返回，但 enroll/CONNECT 失败不会让 Edge 启动失败：本地 V1/V2 链路照常运行。
    bool start();

    // 正常退出：发 offline retained register，再断开。由 main 在收到信号后调用。
    void shutdown();

    // TaskService 状态回调的落点；force=true 用于 CANCEL 回执（忽略已知任务集合）。
    void reportTaskState(const std::string& task_id, bool force = false);

    bool isConnected() const { return m_connected.load(); }

private:
    enum class Attempt { OK, TRANSIENT, AUTH_STOP, OCCUPIED };

    struct LocalMap
    {
        bool available{false};
        std::string path;
        std::string version;
        std::string built_at;
        std::string sha;
    };

    void workerLoop();
    Attempt attemptConnect();
    bool ensureCredentials(Attempt& out);
    bool buildMqttConfig(MqttCfg& cfg) const;

    void onConnectionUp();
    void onConnectionDown(const std::string& cause);
    void onMqttMessage(const std::string& topic, const std::string& payload);

    void publishRegister(bool online, const std::string& reason);
    void publishHeartbeat();
    void publishPoseFrame();
    void maintenanceTick();
    void doRenew();

    void handleTaskCommand(const std::string& payload);
    void handleMapSync(const std::string& payload);
    void applyMapSync(const std::string& version, const std::string& sha);
    void handleRegisterAck(const std::string& payload);
    void publishTaskStatus(const std::string& task_id, const std::string& state,
                           const std::string& reason, const std::string& robot_id);

    LocalMap readLocalMap();
    void uploadLocalMap();
    void downloadCloudMap(const std::string& version, const std::string& expected_sha);
    void processPendingMapSync();
    bool hasActiveTasks() const;
    void cleanupIncoming();

    void enqueue(std::function<void()> job);
    void jobLoop();
    CloudCredentials copyCredentials() const;
    // worker 会轮换 MqttClient（renew 后必须用新密码重连），而定时器/MQTT 回调
    // 会并发 publish；用 shared_ptr + mutex 取快照，避免悬空指针。
    std::shared_ptr<MqttClient> mqtt() const;
    std::string buildRegisterJson(bool online, const std::string& reason) const;

private:
    CloudCfg m_cfg;
    std::string m_warehouseId;
    std::shared_ptr<ServiceContext> m_context;
    std::shared_ptr<RobotManager> m_robots;

    std::shared_ptr<MqttClient> m_mqtt;
    mutable std::mutex m_mqttMutex;
    std::unique_ptr<EnrollClient> m_enroll;
    std::unique_ptr<CredentialStore> m_store;
    std::unique_ptr<PoseAggregator> m_pose;

    std::string m_edgeInstanceId;
    std::string m_startedAt;

    std::atomic<bool> m_stopping{false};
    std::atomic<bool> m_connected{false};
    std::atomic<bool> m_enrollDisabled{false};
    std::atomic<bool> m_reconnectNeeded{false};
    std::atomic<std::int64_t> m_nextConnectAt{0};
    std::atomic<std::int64_t> m_registerSuppressedUntil{0};
    std::atomic<std::int64_t> m_lastRegisterAt{0};
    std::atomic<std::int64_t> m_lastRenewAttempt{0};
    std::atomic<int> m_connectFailures{0};
    std::atomic<bool> m_mapUploadedOnce{false};
    // 连接成功后，断线重连交给 Paho 的 automatic_reconnect；worker 不再新建
    // MqttClient，否则会和正在自动重连的旧实例抢同一会话。
    std::atomic<bool> m_everConnected{false};
    std::int64_t m_lastMapCheckAt{0};

    mutable std::mutex m_stateMutex;
    CloudCredentials m_creds;
    std::string m_mapSha;
    std::string m_mapVersion;
    std::string m_lastSyncedSha;
    std::unordered_set<std::string> m_cloudTasks;
    std::string m_pendingSyncVersion;
    std::string m_pendingSyncSha;
    std::string m_pendingLocalSha;
    std::int64_t m_localChangeFirstSeen{0};

    std::unique_ptr<Timer> m_heartbeatTimer;
    std::unique_ptr<Timer> m_poseTimer;
    std::unique_ptr<Timer> m_maintenanceTimer;

    std::thread m_worker;
    std::thread m_jobThread;
    std::mutex m_workerMutex;
    std::condition_variable m_workerCv;
    std::mutex m_jobMutex;
    std::condition_variable m_jobCv;
    std::deque<std::function<void()>> m_jobs;
};

}  // namespace cloud
}  // namespace edge_server
