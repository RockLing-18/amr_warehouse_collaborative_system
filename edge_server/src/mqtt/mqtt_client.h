#pragma once

#include <mqtt/async_client.h>
#include <functional>
#include <memory>
#include <string>
#include "config/config.h"
#include <unordered_map>
#include <mutex>

namespace edge_server
{
class MqttClient : public virtual mqtt::callback
{
public:
    using MessageCallback = std::function<void(const std::string& topic, const std::string& payload)>;
    // connected=true 也会在 Paho 自动重连成功时触发，CloudLink 靠它重发
    // retained register 并立刻补一帧全量位姿。
    using ConnectionCallback = std::function<void(bool connected, const std::string& cause)>;

public:
    MqttClient();
    ~MqttClient();

    bool init(const MqttCfg& cfg);
    bool connect();
    void disconnect();
    bool subscribe(const std::string& topic, int qos = 1);
    bool unsubscribe(const std::string& topic);
    // message_expiry_s 仅 MQTT 5.0 生效（0 表示不过期）。Cloud 下发的任务消息带
    // 600 s 过期，避免 Edge 离线一夜后重连执行早已过期的任务。
    bool publish(const std::string& topic, const std::string& payload, int qos = 1,
                 bool retain = false, int message_expiry_s = 0);
    void setMessageCallback(MessageCallback cb);
    void setConnectionCallback(ConnectionCallback cb);
    void setSubscribe(const std::string& topic, int qos = 1);  // 仅设置,不立马生效, 连接成功后生效
    bool isV5() const { return m_mqttVersion == 5; }
    bool isConnected() const;

private:
    void connected(const std::string& cause) override;
    void message_arrived(mqtt::const_message_ptr msg) override;
    void delivery_complete(mqtt::delivery_token_ptr tok) override;
    void connection_lost(const std::string& cause) override;

private:
    void restoreSubscriptions();

private:
    std::unique_ptr<mqtt::async_client> m_client;
    mqtt::connect_options m_options;
    MessageCallback m_callback;
    ConnectionCallback m_connectionCallback;
    bool m_publishOnlineOnConnect{true};
    std::string m_url;
    int m_mqttVersion{3};
    MqttMessage m_will;
    bool m_willEnable{false};
    std::unordered_map<std::string, int> m_subscriptionMap;
    std::mutex m_mutex;
};

}