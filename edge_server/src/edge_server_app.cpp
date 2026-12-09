#include "edge_server_app.h"
#include "context/service_context.h"
#include "robot/robot_manager.h"
#include "robot/robot_list_publisher.h"
#include "websocket/websocket_server.h"
#include "websocket/websocket_message_router.h"
#include "topic/topic_manager.h"
#include "mqtt/mqtt_client.h"
#include "mqtt/mqtt_message_router.h"
#include "utils/LogDefine.h"
#include "utils/timer.h"
#include "utils/CommonFunc.h"
#include "config/config.h"
#include "mqtt/mqtt_topic.h"
#include "http/http_server.h"

#include "database/sqlite_db.h"

#include "service/robot_service.h"
#include "service/bootstrap_service.h"
#include "service/map_service.h"
#include "service/task_service.h"
#include "service/traffic_rights_service.h"
#include "service/idle_point_allocator.h"

#include "communication/amr_communication.h"
#include "cloud/cloud_link.h"

namespace edge_server
{
EdgeServerApp::EdgeServerApp()
{
}

bool EdgeServerApp::init(const std::string& cfgPath)
{
    // 临时日志
    Log::init_console();

    LOG_INFO("start load config");
    
    m_configManager = std::make_shared<ConfigManager>();
    if(!m_configManager->load(cfgPath))
    {
        LOG_ERROR("load config failed, path:{}", cfgPath);
        return false;
    }
    
    const auto& config = m_configManager->getConfig();
    // 初始化日志
    Log::init_logger(config.log.level);

    LOG_INFO("load config succeed, path:{}", cfgPath);

    auto& db = SQLiteDB::Instance();
    if(!db.Open(config.sqlite.path)) 
		return false;

    if(!db.InitTables()) 
		return false;

    m_serviceContext = std::make_shared<ServiceContext>();
    m_serviceContext->init();

    m_webSocketServer = std::make_shared<WebSocketServer>();
    m_topicManager = std::make_shared<TopicManager>(m_webSocketServer);
    m_webSocketMessageRouter = std::make_shared<WebSocketMessageRouter>(m_topicManager);
    m_robotManager = std::make_shared<RobotManager>();

    m_robotListPublisher = std::make_shared<RobotListPublisher>(m_robotManager, m_topicManager);
    m_robotListPublisher->start(config.robot.list_period_ms);

    std::weak_ptr<RobotListPublisher> robot_publisher_weak = m_robotListPublisher;
    m_robotManager->setEventCallback(
        [robot_publisher_weak](RobotManager::RobotEvent event)
        {
            LOG_DEBUG("event:{}", (int)event);
            auto publisher = robot_publisher_weak.lock();

            if(!publisher)
            {
                LOG_DEBUG("publisher is empty");
                return;
            }

            switch(event)
            {
            case RobotManager::RobotEvent::REGISTER:
            case RobotManager::RobotEvent::OFFLINE:
                publisher->triggerPublish();
                break;
            case RobotManager::RobotEvent::STATUS_CHANGED:
                break;
            case RobotManager::RobotEvent::POSE_CHANGED:
                break;
            }
        });

    std::weak_ptr<WebSocketMessageRouter> ws_weak_router = m_webSocketMessageRouter;
    m_webSocketServer->setMessageCallback(
        [ws_weak_router] (uint64_t clientId, const std::string& msg)
        {
            auto router = ws_weak_router.lock();
            if(router)
            {
                router->onMessage(clientId, msg);
            }
        });

    if(!m_webSocketServer->start(config.websocket.host, config.websocket.port, config.websocket.protocol))
    {
        LOG_ERROR("websocket start failed");
        return false;
    }
    else
    {
        LOG_INFO("WebSocket server started, port={}", config.websocket.port);
    }



    m_serviceContext->getMapService()->init(config.warehouse.id);
    m_serviceContext->getTaskService()->init(config.warehouse.id);

    m_idlePointAllocator = std::make_shared<IdlePointAllocator>();

    MapPackage activeMap;
    if(m_serviceContext->getMapService()->getActiveMap(config.warehouse.id, activeMap))
    {
        if(!m_idlePointAllocator->load(activeMap.package_path))
        {
            LOG_WARN("load idle points failed path={}", activeMap.package_path);
        }
    }
    else
    {
        LOG_WARN("no active map, idle point allocation unavailable");
    }

    m_robotManager->setPoseAllocator(
        [this](Pose2D& pose)
        {
            if(!m_idlePointAllocator)
                return false;
            return m_idlePointAllocator->allocate(pose);
        });

    std::weak_ptr<IdlePointAllocator> allocatorWeak = m_idlePointAllocator;
    m_serviceContext->getMapService()->setActiveMapChangedCallback(
        [allocatorWeak](const MapPackage& package)
        {
            auto allocator = allocatorWeak.lock();
            if(allocator && !allocator->load(package.package_path))
            {
                LOG_WARN("reload idle points failed path={}", package.package_path);
            }
        });

    std::vector<RobotBaseInfo> restoredRobots;
    std::vector<RobotRunningStatus> restoredStatuses;
    if(SQLiteDB::Instance().LoadRobots(restoredRobots, restoredStatuses))
    {
        for(size_t i = 0; i < restoredRobots.size() && i < restoredStatuses.size(); ++i)
        {
            m_idlePointAllocator->markOccupied(restoredRobots[i].initial_pose);
            m_robotManager->restoreRobot(restoredRobots[i], restoredStatuses[i]);
        }
        LOG_INFO("restore robots from db count={}", restoredRobots.size());
    }
    else
    {
        LOG_WARN("load robots from db failed");
    }

    RobotServiceRuntime runtimeInfo;
    runtimeInfo.mapService = m_serviceContext->getMapService();
    runtimeInfo.robotManager = m_robotManager;
    m_serviceContext->getRobotService()->init(runtimeInfo);

    m_serviceContext->getBootstrapService()->init(m_configManager);

    m_amrCommunication = std::make_shared<AmrCommunication>();
    m_amrCommunication->init(config.edge_amr_mqtt, m_serviceContext);

    m_taskMonitorTimer = std::make_unique<Timer>();
    m_taskMonitorTimer->start(
        std::chrono::seconds(5),
        [this]()
        {
            checkAmrHeartbeat();
        },
        false,
        true);

    std::weak_ptr<AmrCommunication> amrCommWeak = m_amrCommunication;
    m_serviceContext->getTaskService()->setPublishCallback(
        [amrCommWeak](const std::string& topic, const std::string& payload)
        {
            auto comm = amrCommWeak.lock();
            if(!comm)
                return false;
            return comm->publish(topic, payload);
        });

    m_serviceContext->getTrafficRightsService()->setPublishCallback(
        [amrCommWeak](const std::string& topic, const std::string& payload)
        {
            auto comm = amrCommWeak.lock();
            if(!comm)
                return false;
            return comm->publish(topic, payload);
        });
    m_serviceContext->getTrafficRightsService()->init();
    
    m_httpServer = std::make_shared<HttpServer>(
        m_serviceContext->getBootstrapService(),
        m_serviceContext->getMapService(),
        m_serviceContext->getTaskService());
    m_httpServer->start(config.http.host, config.http.port);

    // ---------------- V3：Edge -> Cloud 公网链路（整段可选） ----------------
    // cloud.enable=false 时完全不创建 CloudLink，V1/V2 的本地链路行为一字不改。
    // 即使 enable=true，enroll/CONNECT 失败也只在后台退避重试，不影响本地任务。
    if(config.cloud.enable)
    {
        m_cloudLink = std::make_shared<cloud::CloudLink>(
            config.cloud, config.warehouse.id, m_serviceContext, m_robotManager);

        std::weak_ptr<cloud::CloudLink> cloudWeak = m_cloudLink;
        m_serviceContext->getTaskService()->setStateChangeCallback(
            [cloudWeak](const std::string& task_id)
            {
                auto link = cloudWeak.lock();
                if(link) link->reportTaskState(task_id);
            });

        m_cloudLink->start();
        LOG_INFO("cloud link enabled, warehouse={}", config.warehouse.id);
    }
    else
    {
        LOG_INFO("cloud link disabled (cloud.enable=false)");
    }

    LOG_INFO("edge server start");
    return true;
}

void EdgeServerApp::shutdown()
{
    if(m_cloudLink)
    {
        m_cloudLink->shutdown();
    }
}

void EdgeServerApp::checkAmrHeartbeat()
{
    if(!m_serviceContext || !m_robotManager || !m_amrCommunication)
        return;

    std::vector<TransportTask> tasks;
    if(!m_serviceContext->getTaskService()->getActiveTasks(tasks))
        return;

    int64_t now = utils::getCurrentTime();
    constexpr int64_t kTimeoutSeconds = 300;

    for(const auto& task : tasks)
    {
        bool allAbnormal = !task.robot_ids.empty();
        for(const auto& robot_id : task.robot_ids)
        {
            RobotRunningStatus status;
            if(!m_robotManager->getRobotStatus(robot_id, status))
                continue;

            bool abnormal =
                !status.online ||
                status.state == RobotState::OFFLINE ||
                status.state == RobotState::ERROR ||
                (now - static_cast<int64_t>(status.timestamp) > kTimeoutSeconds);

            if(!abnormal)
            {
                allAbnormal = false;
                break;
            }
        }

        if(!allAbnormal)
            continue;

        auto taskService = m_serviceContext->getTaskService();
        if(taskService->markTaskInterrupted(task.task_id, "ALL_AMRS_ABNORMAL"))
        {
            std::string statePayload = taskService->buildTaskStateMessage(task.task_id);
            if(!statePayload.empty())
            {
                m_amrCommunication->publish(
                    mqtt_topic::makeWarehouseTaskStateTopic(task.warehouse_id, task.task_id),
                    statePayload);
            }
        }
    }
}

}
