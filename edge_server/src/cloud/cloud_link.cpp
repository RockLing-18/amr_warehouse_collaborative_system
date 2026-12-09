#include "cloud/cloud_link.h"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <sstream>

#include "cloud/cloud_time.h"
#include "cloud/sha256.h"
#include "context/service_context.h"
#include "mqtt/mqtt_topic.h"
#include "nlohmann/json.hpp"
#include "robot/robot_manager.h"
#include "service/map_service.h"
#include "service/task_service.h"
#include "utils/LogDefine.h"

namespace fs = std::filesystem;
using json = nlohmann::json;

namespace edge_server
{
namespace cloud
{

namespace
{
constexpr const char* kRegisterSchema = "v3.warehouse.register.2";
constexpr int kMaxConnectBackoffS = 300;
constexpr int kMapExpiryHours = 24;

bool isTerminalState(const std::string& state)
{
    return state == "SUCCEEDED" || state == "FAILED" ||
           state == "CANCELLED" || state == "INTERRUPTED";
}

std::string upper(std::string s)
{
    for (char& c : s) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
    return s;
}

std::string sanitizeVersion(const std::string& version)
{
    std::string out = version;
    for (char& c : out)
    {
        const unsigned char ch = static_cast<unsigned char>(c);
        if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
              (ch >= '0' && ch <= '9') || c == '-' || c == '_' || c == '.'))
        {
            c = '_';
        }
    }
    if (out.size() > 120) out.resize(120);
    return out;
}

json capabilities()
{
    // 必须与 EnrollClient::enroll 的 capabilities 完全一致。
    return json::array({"traffic_gates", "charging", "power_mode", "map_sync"});
}
}  // namespace

CloudLink::CloudLink(const CloudCfg& cfg,
                     const std::string& warehouse_id,
                     std::shared_ptr<ServiceContext> context,
                     std::shared_ptr<RobotManager> robots)
    : m_cfg(cfg),
      m_warehouseId(warehouse_id),
      m_context(std::move(context)),
      m_robots(std::move(robots)),
      m_heartbeatTimer(std::make_unique<Timer>()),
      m_poseTimer(std::make_unique<Timer>()),
      m_maintenanceTimer(std::make_unique<Timer>())
{
    m_enroll = std::make_unique<EnrollClient>(m_cfg, m_warehouseId);
    m_store = std::make_unique<CredentialStore>(m_cfg.credential_file);
    m_pose = std::make_unique<PoseAggregator>(m_warehouseId);
}

CloudLink::~CloudLink()
{
    shutdown();
}

std::shared_ptr<MqttClient> CloudLink::mqtt() const
{
    std::lock_guard<std::mutex> lock(m_mqttMutex);
    return m_mqtt;
}

CloudCredentials CloudLink::copyCredentials() const
{
    std::lock_guard<std::mutex> lock(m_stateMutex);
    return m_creds;
}

bool CloudLink::start()
{
    if (!m_cfg.enable) return true;

    m_startedAt = utcIsoNow();
    // 实例身份必须跨重启稳定，否则 Cloud 会把它判成"另一台机器在线"而拒绝注册。
    m_edgeInstanceId = m_cfg.edge_instance_id.empty()
                           ? m_store->ensureInstanceId()
                           : m_cfg.edge_instance_id;

    CloudCredentials cached;
    if (m_store->load(cached) && cached.warehouse_id == m_warehouseId)
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_creds = cached;
    }

    // 本地地图是当前执行中的真值。m_lastSyncedSha 故意留空：表示"尚未与 Cloud 对齐"，
    // 首次连接后由 uploadLocalMap() 完成基线建立。
    const LocalMap local = readLocalMap();
    if (local.available)
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_mapSha = local.sha;
        m_mapVersion = local.version;
    }

    m_jobThread = std::thread(&CloudLink::jobLoop, this);
    m_worker = std::thread(&CloudLink::workerLoop, this);

    m_heartbeatTimer->start(
        std::chrono::milliseconds(m_cfg.heartbeat_interval_s * 1000),
        [this]() { publishHeartbeat(); }, false, true);
    m_poseTimer->start(
        std::chrono::milliseconds(m_cfg.pose_push_interval_ms),
        [this]() { publishPoseFrame(); }, false, true);
    m_maintenanceTimer->start(
        std::chrono::milliseconds(5000),
        [this]() { maintenanceTick(); }, false, true);

    LOG_INFO("cloud link started, warehouse={}, instance={}, api_base={}",
             m_warehouseId, m_edgeInstanceId, m_cfg.api_base);
    return true;  // enroll/CONNECT 失败由 worker 退避重试，绝不阻塞本地 V1/V2 链路
}

void CloudLink::shutdown()
{
    if (m_stopping.exchange(true)) return;

    m_workerCv.notify_all();
    m_jobCv.notify_all();
    // 先停周期任务，避免它们在停机过程中继续 enqueue / publish。
    m_heartbeatTimer->stop();
    m_poseTimer->stop();
    m_maintenanceTimer->stop();
    if (m_worker.joinable()) m_worker.join();
    if (m_jobThread.joinable()) m_jobThread.join();

    auto client = mqtt();
    if (client && m_connected.load())
    {
        // 正常退出显式发 offline retained；异常退出由 LWT（will_delay=5s）代发。
        // 被 Cloud 判为注册冲突的实例不得发任何 retained register，否则会覆盖原记录。
        if (nowSeconds() >= m_registerSuppressedUntil.load())
        {
            publishRegister(false, "graceful_shutdown");
        }
        client->disconnect();
    }
    m_connected.store(false);
    LOG_INFO("cloud link stopped, warehouse={}", m_warehouseId);
}

void CloudLink::enqueue(std::function<void()> job)
{
    {
        std::lock_guard<std::mutex> lock(m_jobMutex);
        if (m_stopping.load()) return;
        m_jobs.push_back(std::move(job));
    }
    m_jobCv.notify_one();
}

void CloudLink::jobLoop()
{
    while (true)
    {
        std::function<void()> job;
        {
            std::unique_lock<std::mutex> lock(m_jobMutex);
            m_jobCv.wait(lock, [this]() { return m_stopping.load() || !m_jobs.empty(); });
            if (m_stopping.load() && m_jobs.empty()) return;
            job = std::move(m_jobs.front());
            m_jobs.pop_front();
        }
        try
        {
            job();
        }
        catch (const std::exception& e)
        {
            // 地图/HTTP 都在这一条线程上，单个任务失败不能拖垮整条链路。
            LOG_ERROR("cloud job failed: {}", e.what());
        }
    }
}

CloudLink::Attempt CloudLink::attemptConnect()
{
    Attempt outcome = Attempt::TRANSIENT;
    if (!ensureCredentials(outcome)) return outcome;

    MqttCfg mqttCfg;
    if (!buildMqttConfig(mqttCfg)) return Attempt::AUTH_STOP;

    auto client = std::make_shared<MqttClient>();
    if (!client->init(mqttCfg))
    {
        LOG_WARN("cloud mqtt init failed, warehouse={}", m_warehouseId);
        return Attempt::TRANSIENT;
    }
    client->setMessageCallback(
        [this](const std::string& topic, const std::string& payload)
        {
            onMqttMessage(topic, payload);
        });
    client->setConnectionCallback(
        [this](bool up, const std::string& cause)
        {
            if (up) onConnectionUp();
            else onConnectionDown(cause);
        });
    // Edge 只订阅本仓库的精确 topic，绝不用 warehouse/+/... 通配符（ACL 硬约束）。
    client->setSubscribe(mqtt_topic::makeWarehouseTaskTopic(m_warehouseId), 1);
    client->setSubscribe(mqtt_topic::makeCloudMapSyncTopic(m_warehouseId), 1);
    client->setSubscribe(mqtt_topic::makeCloudRegisterAckTopic(m_warehouseId), 1);
    {
        std::lock_guard<std::mutex> lock(m_mqttMutex);
        m_mqtt = client;
    }

    if (!client->connect())
    {
        const int failures = m_connectFailures.fetch_add(1) + 1;
        // 区分"网络断了"与"凭据被吊销"：只有 Cloud HTTPS 可达、且连续 3 次
        // CONNECT 都失败，才删本地凭据回 enroll 分支。否则会把网络故障误判成凭据失效。
        if (failures >= 3 && m_enroll->pingReady())
        {
            LOG_WARN("cloud mqtt credentials look invalid ({} failed CONNECTs with reachable HTTPS), "
                     "clearing cached credentials", failures);
            m_store->clearCredentials();
            {
                std::lock_guard<std::mutex> lock(m_stateMutex);
                m_creds = CloudCredentials{};
            }
            m_connectFailures.store(0);
            // 让 worker 用新凭据重建连接，而不是继续等 Paho 拿旧密码自动重连。
            auto stale = mqtt();
            if (stale) stale->disconnect();
            m_everConnected.store(false);
        }
        return Attempt::TRANSIENT;
    }
    m_connectFailures.store(0);
    m_everConnected.store(true);
    // connect() 返回 true 时 Paho 的 connected() 回调可能尚未到达，主动补一次；
    // onConnectionUp() 内部用 m_connected.exchange(true) 去重。
    onConnectionUp();
    return Attempt::OK;
}

bool CloudLink::ensureCredentials(Attempt& out)
{
    {
        const auto current = copyCredentials();
        if (current.isValid() && current.warehouse_id == m_warehouseId) return true;
    }
    CloudCredentials cached;
    if (m_store->load(cached) && cached.isValid() && cached.warehouse_id == m_warehouseId)
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_creds = cached;
        return true;
    }

    const EnrollOutcome res = m_enroll->enroll(m_cfg.enroll_token, m_edgeInstanceId);
    if (res.ok)
    {
        if (!m_store->save(res.credentials))
        {
            LOG_ERROR("cannot persist cloud credentials: {}", m_store->lastError());
            out = Attempt::AUTH_STOP;
            return false;
        }
        {
            std::lock_guard<std::mutex> lock(m_stateMutex);
            m_creds = res.credentials;
        }
        LOG_INFO("cloud enroll succeeded, warehouse={}", m_warehouseId);
        return true;
    }

    switch (res.error)
    {
        case EnrollError::AUTH_REJECTED:
        case EnrollError::FATAL:
            // 401/403 或响应格式错误：重试不可能成功，停止自动 enroll，
            // 本地任务照跑，由运维重新发放 token 后重启进程。
            m_enrollDisabled.store(true);
            LOG_ERROR("cloud enroll stopped permanently: status={}, {}",
                      res.http_status, res.message);
            out = Attempt::AUTH_STOP;
            break;
        case EnrollError::OCCUPIED:
            LOG_WARN("cloud enroll rejected: warehouse occupied, retry in 60s");
            out = Attempt::OCCUPIED;
            break;
        default:
            LOG_WARN("cloud enroll transient failure: status={}, {}", res.http_status, res.message);
            out = Attempt::TRANSIENT;
            break;
    }
    return false;
}

bool CloudLink::buildMqttConfig(MqttCfg& cfg) const
{
    const auto creds = copyCredentials();
    if (!creds.isValid()) return false;

    cfg = MqttCfg{};
    cfg.url = std::string(creds.mqtt_tls ? "ssl://" : "tcp://") + creds.mqtt_host +
              ":" + std::to_string(creds.mqtt_port);
    // 与本地链路的 client_id（edge_server_001）完全不同，两条连接互不干扰。
    cfg.client_id = "edge_" + m_warehouseId + "_" + m_edgeInstanceId.substr(0, 8);
    cfg.user = creds.mqtt_username;
    cfg.pwd = creds.mqtt_password;
    cfg.ca_file = m_cfg.ca_file;
    cfg.tls_enable = creds.mqtt_tls;
    cfg.keepalive = creds.keepalive_s;
    cfg.reconnect_interval = m_cfg.connect_retry_s;
    cfg.mqtt_version = 5;              // 公网链路不可降级到 3.1.1
    cfg.persistent_session = true;     // clean_start=false
    cfg.session_expiry_s = m_cfg.session_expiry_s;
    cfg.will_delay_s = m_cfg.will_delay_s;
    cfg.message_expiry_s = 0;
    cfg.publish_online_on_connect = false;
    cfg.will_msg_enable = true;
    cfg.will.topic = mqtt_topic::makeCloudRegisterTopic(m_warehouseId);
    // LWT 必须是完整的 register payload（含 warehouse_id），否则 Cloud 的
    // topic/payload 一致性校验会把它整条丢弃，kill -9 后注册表永远不会变 offline。
    cfg.will.payload = buildRegisterJson(false, "unexpected_disconnect");
    return true;
}

void CloudLink::workerLoop()
{
    const int base = m_cfg.connect_retry_s > 0 ? m_cfg.connect_retry_s : 10;
    int backoff = base;
    while (!m_stopping.load())
    {
        if (m_reconnectNeeded.exchange(false))
        {
            auto client = mqtt();
            if (client) client->disconnect();
            m_connected.store(false);
            m_everConnected.store(false);  // 用新凭据重建连接
        }

        const std::int64_t now = nowSeconds();
        // 只在首次连接（或 renew 重建）时由 worker 建连接。之后的断线由 Paho
        // automatic_reconnect 处理，connected() 回调负责重发 register 与补发位姿。
        if (!m_everConnected.load() && !m_enrollDisabled.load() && now >= m_nextConnectAt.load())
        {
            const Attempt attempt = attemptConnect();
            switch (attempt)
            {
                case Attempt::OK:
                    backoff = base;
                    m_nextConnectAt.store(nowSeconds() + 60);
                    break;
                case Attempt::AUTH_STOP:
                    backoff = kMaxConnectBackoffS;
                    m_nextConnectAt.store(nowSeconds() + backoff);
                    break;
                case Attempt::OCCUPIED:
                    backoff = 60;
                    m_nextConnectAt.store(nowSeconds() + backoff);
                    break;
                case Attempt::TRANSIENT:
                    backoff = std::min(backoff * 2, kMaxConnectBackoffS);
                    m_nextConnectAt.store(nowSeconds() + backoff);
                    break;
            }
        }

        std::unique_lock<std::mutex> lock(m_workerMutex);
        m_workerCv.wait_for(lock, std::chrono::seconds(1),
                            [this]() { return m_stopping.load(); });
    }
}

void CloudLink::onConnectionUp()
{
    if (m_connected.exchange(true)) return;
    LOG_INFO("cloud mqtt connected, warehouse={}", m_warehouseId);
    // 重连成功后无条件重发 retained register，并立刻补一帧全量位姿：
    // 否则 Cloud 要等下一个 1 s tick 才恢复，体验上是"连上了但还是灰的"。
    enqueue([this]()
    {
        publishRegister(true, "");
        publishPoseFrame();
        if (!m_mapUploadedOnce.load()) uploadLocalMap();
        else processPendingMapSync();
    });
}

void CloudLink::onConnectionDown(const std::string& cause)
{
    // 只标状态，不做任何业务判定：MQTT 5.0 持久会话还在（session_expiry=300s），
    // 重连后补发即可；LWT 有 will_delay=5s，闪断不会误报离线。
    m_connected.store(false);
    LOG_WARN("cloud mqtt connection lost: {}", cause);
}

std::string CloudLink::buildRegisterJson(bool online, const std::string& reason) const
{
    std::string mapSha, mapVersion;
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        mapSha = m_mapSha;
        mapVersion = m_mapVersion;
    }
    json root;
    root["schema"] = kRegisterSchema;
    root["warehouse_id"] = m_warehouseId;
    root["edge_instance_id"] = m_edgeInstanceId;
    root["display_name"] = m_cfg.display_name.empty() ? m_warehouseId : m_cfg.display_name;
    root["status"] = online ? "online" : "offline";
    root["edge_version"] = m_cfg.edge_version;
    // 缺失时**不写这两个键**：Cloud 用 payload.get(key, row.key) 保留旧值，
    // 写空字符串反而会把注册表里已同步的 sha 清空。
    if (!mapVersion.empty()) root["map_version"] = mapVersion;
    if (!mapSha.empty()) root["map_sha256"] = mapSha;
    root["capabilities"] = capabilities();
    root["robot_count"] = m_robots ? static_cast<int>(m_robots->getAllStatusSnapshots().size()) : 0;
    root["started_at"] = m_startedAt.empty() ? utcIsoNow() : m_startedAt;
    root["sent_at"] = utcIsoNow();
    root["reason"] = online ? json(nullptr) : json(reason);
    // 禁止字段：token / password / http_base_url。凭据只走 CONNECT。
    return root.dump();
}

void CloudLink::publishRegister(bool online, const std::string& reason)
{
    auto client = mqtt();
    if (!client || !m_connected.load()) return;
    const std::int64_t now = nowSeconds();
    if (now < m_registerSuppressedUntil.load()) return;  // 冲突拒绝后的 60 s 退避
    if (!client->publish(mqtt_topic::makeCloudRegisterTopic(m_warehouseId),
                         buildRegisterJson(online, reason), 1, true))
    {
        LOG_WARN("publish cloud register failed, warehouse={}", m_warehouseId);
        return;
    }
    m_lastRegisterAt.store(now);
}

void CloudLink::publishHeartbeat()
{
    auto client = mqtt();
    if (!client || !m_connected.load()) return;
    std::string mapSha, mapVersion;
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        mapSha = m_mapSha;
        mapVersion = m_mapVersion;
    }
    json root;
    root["warehouse_id"] = m_warehouseId;   // Cloud 分发会校验它 == topic 中的 wid
    root["edge_instance_id"] = m_edgeInstanceId;
    root["robot_count"] = m_robots ? static_cast<int>(m_robots->getAllStatusSnapshots().size()) : 0;
    if (!mapVersion.empty()) root["map_version"] = mapVersion;
    if (!mapSha.empty()) root["map_sha256"] = mapSha;  // 让 Cloud 不必等 register 就确认地图
    root["sent_at"] = utcIsoNow();
    client->publish(mqtt_topic::makeCloudHeartbeatTopic(m_warehouseId), root.dump(), 0, false);
}

void CloudLink::publishPoseFrame()
{
    auto client = mqtt();
    if (!client || !m_connected.load() || !m_robots || !m_pose) return;
    client->publish(mqtt_topic::makeCloudRobotStatusTopic(m_warehouseId),
                    m_pose->buildStatusJson(m_robots->getAllStatusSnapshots()), 0, false);
}

void CloudLink::maintenanceTick()
{
    if (m_stopping.load()) return;
    const std::int64_t now = nowSeconds();

    // 1) 凭据续期：lease 到期前 N 天 renew，失败后每小时最多重试一次。
    if (m_connected.load() && now - m_lastRenewAttempt.load() >= 3600)
    {
        const auto creds = copyCredentials();
        const int left = creds.daysUntilLeaseExpiry();
        if (left >= 0 && left <= m_cfg.renew_lead_days)
        {
            m_lastRenewAttempt.store(now);
            enqueue([this]() { doRenew(); });
        }
    }

    // 2) 定期刷新 retained register 的 sent_at。Cloud 启动时若 retained 已超 15 s
    //    只会标 unverified，刷新后才能转 online。
    if (m_connected.load() &&
        now - m_lastRegisterAt.load() >= std::max(10, m_cfg.register_refresh_s) &&
        now >= m_registerSuppressedUntil.load())
    {
        enqueue([this]() { publishRegister(true, ""); });
    }

    // 3) 本地地图文件变化（去抖）。Edge 上那份才是真正在执行的地图。
    //    每 15 s 才读一次包算 sha，避免 5 s 一次重复哈希 50 MB 文件。
    if (now - m_lastMapCheckAt >= 15)
    {
        m_lastMapCheckAt = now;
        const LocalMap local = readLocalMap();
        if (local.available)
        {
            std::string currentSha, lastSynced;
            {
                std::lock_guard<std::mutex> lock(m_stateMutex);
                currentSha = m_mapSha;
                lastSynced = m_lastSyncedSha;
            }
            if (local.sha != currentSha || local.sha != lastSynced)
            {
                if (m_pendingLocalSha != local.sha)
                {
                    m_pendingLocalSha = local.sha;
                    m_localChangeFirstSeen = now;
                }
                else if (m_connected.load() &&
                         now - m_localChangeFirstSeen >= m_cfg.map_debounce_s)
                {
                    m_pendingLocalSha.clear();
                    enqueue([this]() { uploadLocalMap(); });
                }
            }
            else
            {
                m_pendingLocalSha.clear();
            }
        }
    }

    // 4) 清理 24 h 前的下载临时文件（正式版本由 MapService 版本表长期保留，可回滚）。
    cleanupIncoming();
}

void CloudLink::doRenew()
{
    const auto current = copyCredentials();
    const EnrollOutcome res = m_enroll->renew(current);
    if (!res.ok)
    {
        LOG_WARN("cloud credential renew failed: status={}, {}", res.http_status, res.message);
        if (res.error == EnrollError::AUTH_REJECTED || res.error == EnrollError::FATAL)
        {
            // edge_token 已失效：删凭据回 enroll 分支（需要运维重新发放 enrollment token）。
            m_store->clearCredentials();
            std::lock_guard<std::mutex> lock(m_stateMutex);
            m_creds = CloudCredentials{};
        }
        return;
    }
    if (!m_store->save(res.credentials))
    {
        LOG_ERROR("cannot persist renewed credentials: {}", m_store->lastError());
        return;
    }
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_creds = res.credentials;
    }
    // Paho 的 connect_options 仍旧密码；24 h 宽限期后重连会失败，必须重建连接。
    m_reconnectNeeded.store(true);
    m_workerCv.notify_all();
    LOG_INFO("cloud credentials renewed, warehouse={}", m_warehouseId);
}

void CloudLink::onMqttMessage(const std::string& topic, const std::string& payload)
{
    if (topic == mqtt_topic::makeWarehouseTaskTopic(m_warehouseId))
    {
        // 轻量（SQLite + MQTT publish），直接在回调线程做，避免被 60 s 的地图下载挡住。
        handleTaskCommand(payload);
    }
    else if (topic == mqtt_topic::makeCloudMapSyncTopic(m_warehouseId))
    {
        // 地图要走 HTTPS，放到独立 job 线程串行执行，绝不阻塞 Paho 回调线程。
        const std::string copy = payload;
        enqueue([this, copy]() { handleMapSync(copy); });
    }
    else if (topic == mqtt_topic::makeCloudRegisterAckTopic(m_warehouseId))
    {
        handleRegisterAck(payload);
    }
}

void CloudLink::handleRegisterAck(const std::string& payload)
{
    const json root = json::parse(payload, nullptr, false);
    if (root.is_discarded() || !root.is_object()) return;
    if (root.value("accepted", true)) return;  // Cloud 只在拒绝时发
    const std::string reason = root.value("reason", "rejected_by_cloud");
    // 拒绝后**绝不**往 register topic 发任何 retained 消息，只退避 60 s，
    // 等对方被判死后由下一次重连自然接管。
    m_registerSuppressedUntil.store(nowSeconds() + 60);
    LOG_ERROR("cloud register rejected: reason={}, warehouse={}", reason, m_warehouseId);
}

void CloudLink::handleTaskCommand(const std::string& payload)
{
    const json root = json::parse(payload, nullptr, false);
    if (root.is_discarded() || !root.is_object()) return;
    if (root.value("warehouse_id", "") != m_warehouseId)
    {
        LOG_WARN("discard task command with mismatched warehouse_id");
        return;
    }
    const std::string taskId = root.value("task_id", "");
    if (taskId.empty()) return;
    // 不带 op 等价 CREATE，保证既有 V1/V2 消息与测试不受影响。
    const std::string op = upper(root.value("op", std::string("CREATE")));

    auto taskService = m_context ? m_context->getTaskService() : nullptr;
    if (!taskService) return;

    if (op == "CREATE")
    {
        TransportTask task;
        task.task_id = taskId;
        task.warehouse_id = m_warehouseId;
        task.task_type = root.value("task_type", "");
        if (root.contains("robot_ids") && root["robot_ids"].is_array())
        {
            task.robot_ids = root["robot_ids"].get<std::vector<std::string>>();
        }
        if (root.contains("goods") && root["goods"].is_array())
        {
            for (const auto& item : root["goods"])
            {
                if (!item.is_object()) continue;
                TaskGoods goods;
                goods.goods_id = item.value("goods_id", "");
                goods.goods_name = item.value("goods_name", "");
                goods.total_quantity = item.value("quantity", 0);
                task.goods.push_back(std::move(goods));
            }
        }

        int code = 0;
        std::string message;
        const bool created = taskService->createTask(task, code, message);
        // 41002 = task_id 已存在：按 task_id 幂等，视为成功，不重复下发 AMR、不重复占配额。
        if (!created && code != 41002)
        {
            LOG_ERROR("cloud task rejected: task_id={}, code={}, {}", taskId, code, message);
            publishTaskStatus(taskId, "FAILED", message, "");
            return;
        }
        {
            std::lock_guard<std::mutex> lock(m_stateMutex);
            m_cloudTasks.insert(taskId);
        }
        // publish 成功 != 受理：Edge 落库后必须立刻回一条 task/status，
        // Cloud 才会把 delivery_state 从 PUBLISHED 推进到 ACCEPTED。
        publishTaskStatus(taskId, "ACCEPTED", created ? "" : "duplicate_task", "");
    }
    else if (op == "CANCEL")
    {
        int code = 0;
        std::string message;
        const bool ok = taskService->cancelTask(taskId, code, message);
        if (ok)
        {
            // cancelTask 的状态回调会发出真实状态；force=true 兜底 Edge 重启后集合为空的情况。
            reportTaskState(taskId, true);
        }
        else
        {
            // 41006 已是终态 / 41005 本地不存在：也要回执，否则 Cloud 会一直等到
            // 30 s 的 DELIVERY_UNKNOWN 超时。
            TransportTask existing;
            if (taskService->getTask(taskId, existing))
            {
                publishTaskStatus(taskId, existing.state, message, "");
            }
            else
            {
                publishTaskStatus(taskId, "CANCELLED", "task_not_found_on_edge", "");
            }
        }
    }
    else
    {
        LOG_WARN("discard task command with unknown op={}", op);
    }
}

void CloudLink::publishTaskStatus(const std::string& task_id, const std::string& state,
                                 const std::string& reason, const std::string& robot_id)
{
    auto client = mqtt();
    if (!client || !m_connected.load()) return;  // 断连时靠后续状态变化补发，不在本地堆积
    json root;
    root["warehouse_id"] = m_warehouseId;
    root["task_id"] = task_id;
    root["state"] = state;
    root["reason"] = reason;
    root["timestamp"] = utcIsoNow();  // 与 Cloud iso() 同格式，字典序判乱序才成立
    if (!robot_id.empty()) root["robot_id"] = robot_id;
    // QoS 1 + 30 s 消息过期：Cloud 的 outbox/会话恢复不会重放出早已过期的状态。
    client->publish(mqtt_topic::makeWarehouseTaskStatusTopic(m_warehouseId),
                    root.dump(), 1, false, 30);
}

void CloudLink::reportTaskState(const std::string& task_id, bool force)
{
    if (!force)
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        if (m_cloudTasks.find(task_id) == m_cloudTasks.end()) return;  // 本地 HTTP API 建的任务不上报
    }
    auto taskService = m_context ? m_context->getTaskService() : nullptr;
    if (!taskService) return;
    TransportTask task;
    if (!taskService->getTask(task_id, task)) return;
    const std::string robot = task.robot_ids.empty() ? "" : task.robot_ids.front();
    publishTaskStatus(task_id, task.state, task.reason, robot);
    if (isTerminalState(task.state))
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_cloudTasks.erase(task_id);
    }
}

CloudLink::LocalMap CloudLink::readLocalMap()
{
    LocalMap result;
    auto mapService = m_context ? m_context->getMapService() : nullptr;
    if (!mapService) return result;
    MapPackage package;
    if (!mapService->getActiveMap(m_warehouseId, package)) return result;
    result.sha = sha256FileHex(package.package_path);
    if (result.sha.empty()) return result;
    result.available = true;
    result.path = package.package_path;
    result.version = package.version;
    result.built_at = package.upload_time;
    return result;
}

bool CloudLink::hasActiveTasks() const
{
    auto taskService = m_context ? m_context->getTaskService() : nullptr;
    if (!taskService) return true;  // 查不到就保守地阻止换图
    std::vector<TransportTask> tasks;
    if (!taskService->getActiveTasks(tasks)) return true;
    return !tasks.empty();
}

void CloudLink::uploadLocalMap()
{
    const LocalMap local = readLocalMap();
    if (!local.available)
    {
        LOG_WARN("no local active map to upload, warehouse={}", m_warehouseId);
        return;
    }
    std::string lastSynced;
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        lastSynced = m_lastSyncedSha;
    }
    if (m_mapUploadedOnce.load() && local.sha == lastSynced) return;  // 已对齐，幂等跳过

    const auto creds = copyCredentials();
    if (!creds.isValid()) return;
    const HttpFileResult res = m_enroll->uploadMap(
        creds, local.path, local.sha, local.version, local.built_at);
    if (!res.ok)
    {
        LOG_WARN("cloud map upload failed: status={}, {}", res.http_status, res.message);
        return;
    }

    std::string cloudVersion = local.version;
    std::string cloudSha = local.sha;
    const json root = json::parse(res.body, nullptr, false);
    if (!root.is_discarded() && root.is_object())
    {
        cloudVersion = root.value("map_version", cloudVersion);
        cloudSha = root.value("sha256", cloudSha);
    }
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_mapSha = local.sha;
        m_mapVersion = cloudVersion;
        m_lastSyncedSha = local.sha;
    }
    m_mapUploadedOnce.store(true);
    LOG_INFO("cloud map uploaded, warehouse={}, version={}, deduplicated={}",
             m_warehouseId, cloudVersion,
             (!root.is_discarded() && root.is_object() && root.value("deduplicated", false)));
    publishRegister(true, "");
    processPendingMapSync();
}

void CloudLink::handleMapSync(const std::string& payload)
{
    const json root = json::parse(payload, nullptr, false);
    if (root.is_discarded() || !root.is_object()) return;
    if (root.value("warehouse_id", "") != m_warehouseId)
    {
        LOG_WARN("discard map/sync with mismatched warehouse_id");
        return;
    }
    const std::string version = root.value("map_version", "");
    const std::string sha = root.value("sha256", "");
    if (version.empty() || sha.empty()) return;

    if (!m_mapUploadedOnce.load())
    {
        // 启动上传尚未完成，先记下来，等 uploadLocalMap() 建立基线后再判定，
        // 避免"Cloud 推新图"与"Edge 启动上传旧图"竞态时误走 Edge 赢。
        std::lock_guard<std::mutex> lock(m_stateMutex);
        m_pendingSyncVersion = version;
        m_pendingSyncSha = sha;
        return;
    }
    applyMapSync(version, sha);
}

void CloudLink::processPendingMapSync()
{
    std::string version, sha;
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        version = m_pendingSyncVersion;
        sha = m_pendingSyncSha;
        m_pendingSyncVersion.clear();
        m_pendingSyncSha.clear();
    }
    if (version.empty() || sha.empty()) return;
    applyMapSync(version, sha);
}

void CloudLink::applyMapSync(const std::string& version, const std::string& sha)
{
    std::string localSha, lastSynced;
    {
        std::lock_guard<std::mutex> lock(m_stateMutex);
        localSha = m_mapSha;
        lastSynced = m_lastSyncedSha;
    }
    if (sha == localSha)
    {
        // 两侧已一致：只需刷新 register/heartbeat，Cloud 会把 sync_state 标成 applied。
        publishRegister(true, "");
        return;
    }
    if (localSha == lastSynced)
    {
        // Edge 自上次同步以来没改过 -> 下载 Cloud 版本。
        downloadCloudMap(version, sha);
    }
    else
    {
        // 两侧都改过：Edge 赢。Edge 上那份才是 AMR 真正在执行的地图，
        // 被 Cloud 覆盖会出现"看板新地图、车按旧地图跑"的错位。
        LOG_WARN("map conflict: local map changed, Edge wins; warehouse={}, cloud_sha={}",
                 m_warehouseId, sha);
        uploadLocalMap();
    }
}

void CloudLink::downloadCloudMap(const std::string& version, const std::string& expected_sha)
{
    if (hasActiveTasks())
    {
        // V3 硬约束：换地图必须在无任务时进行。V4 才解决热更新 + 任务迁移。
        LOG_WARN("skip map download: active tasks running, warehouse={}", m_warehouseId);
        return;
    }
    const auto creds = copyCredentials();
    if (!creds.isValid()) return;
    const HttpFileResult res = m_enroll->downloadMap(creds, version);
    if (!res.ok)
    {
        LOG_WARN("cloud map download failed: status={}, {}", res.http_status, res.message);
        return;
    }
    // temp -> 校验 -> 交给 MapService 原子换版；校验失败绝不能替换现用地图。
    const std::string actual = sha256Hex(res.body);
    if (actual != expected_sha)
    {
        LOG_ERROR("cloud map sha256 mismatch, discarded: expected={}, actual={}",
                  expected_sha, actual);
        return;
    }

    try
    {
        const fs::path incoming = fs::path(m_cfg.data_dir) / ".incoming";
        fs::create_directories(incoming);
        const fs::path tmp = incoming / (sanitizeVersion(version) + ".zip");
        {
            std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
            if (!out) { LOG_ERROR("cannot write incoming map package"); return; }
            out.write(res.body.data(), static_cast<std::streamsize>(res.body.size()));
        }

        MapUploadRequest request;
        request.warehouse_id = m_warehouseId;
        request.version = version;
        request.package_name = "map.zip";
        request.package_size = static_cast<std::int64_t>(res.body.size());
        request.upload_file_path = tmp.string();
        request.activate = true;  // 触发 ActiveMapChangedCallback，重载 idle points
        auto mapService = m_context ? m_context->getMapService() : nullptr;
        if (!mapService || !mapService->uploadMap(request))
        {
            LOG_ERROR("activate downloaded map failed, warehouse={}", m_warehouseId);
            return;
        }
        {
            std::lock_guard<std::mutex> lock(m_stateMutex);
            m_mapSha = expected_sha;
            m_mapVersion = version;
            m_lastSyncedSha = expected_sha;
        }
        LOG_INFO("cloud map applied, warehouse={}, version={}", m_warehouseId, version);
        publishRegister(true, "");
    }
    catch (const std::exception& e)
    {
        LOG_ERROR("cloud map download/apply exception: {}", e.what());
    }
}

void CloudLink::cleanupIncoming()
{
    try
    {
        const fs::path incoming = fs::path(m_cfg.data_dir) / ".incoming";
        if (!fs::exists(incoming)) return;
        const auto now = fs::file_time_type::clock::now();
        for (const auto& entry : fs::directory_iterator(incoming))
        {
            if (!entry.is_regular_file()) continue;
            const auto age = std::chrono::duration_cast<std::chrono::hours>(
                now - entry.last_write_time()).count();
            if (age > kMapExpiryHours)
            {
                std::error_code ec;
                fs::remove(entry.path(), ec);
            }
        }
    }
    catch (const std::exception& e)
    {
        LOG_WARN("cleanup incoming map files failed: {}", e.what());
    }
}

}  // namespace cloud
}  // namespace edge_server
