#pragma once

#include <memory>
#include <string>
#include "utils/timer.h"

namespace edge_server
{

class ConfigManager;
class ServiceContext;
class AmrCommunication;

class RobotManager;
class IdlePointAllocator;
class WebSocketServer;
class RobotListPublisher;
class TopicManager;
class WebSocketMessageRouter;
class HttpServer;

namespace cloud { class CloudLink; }


class EdgeServerApp
{
public:
    EdgeServerApp();

    bool init(const std::string& cfgPath);
    // 收到 SIGINT 后调用：让 CloudLink 发 offline retained register 并优雅断开，
    // 否则 LWT 要等 will_delay + keepalive 才会把仓库标成离线。
    void shutdown();

private:
    void checkAmrHeartbeat();

private:
    std::shared_ptr<ConfigManager> m_configManager;
    std::shared_ptr<ServiceContext> m_serviceContext;
    std::shared_ptr<AmrCommunication> m_amrCommunication;

    std::shared_ptr<RobotManager> m_robotManager;
    std::shared_ptr<IdlePointAllocator> m_idlePointAllocator;
    std::shared_ptr<WebSocketServer> m_webSocketServer;
    std::shared_ptr<RobotListPublisher> m_robotListPublisher;
    std::shared_ptr<TopicManager> m_topicManager;
    std::shared_ptr<WebSocketMessageRouter> m_webSocketMessageRouter;
    std::shared_ptr<HttpServer> m_httpServer;

    std::unique_ptr<Timer> m_taskMonitorTimer;
    std::shared_ptr<cloud::CloudLink> m_cloudLink;


};

}
