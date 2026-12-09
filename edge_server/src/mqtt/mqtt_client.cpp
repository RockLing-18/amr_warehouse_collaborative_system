#include "mqtt/mqtt_client.h"
#include <cstdint>
#include "utils/LogDefine.h"
#include "utils/CommonFunc.h"
#include "spdlog/fmt/fmt.h"
#include "mqtt/mqtt_topic.h"

namespace edge_server
{

MqttClient::MqttClient()
{

}

MqttClient::~MqttClient()
{
    // disconnect();
}


bool MqttClient::init(const MqttCfg& cfg)
{
    try
    {
        // MQTT 5.0 与 3.1.1 的差异不止是版本号：clean_start / session_expiry /
        // will_delay / message_expiry 都是 v5 才有的语义。本地链路可以继续用 3.1.1，
        // Cloud 链路必须用 5.0，两条连接各自独立，互不影响。
        const bool isV5 = (cfg.mqtt_version == 5);
        m_mqttVersion = isV5 ? 5 : 3;

        mqtt::create_options createOpts(isV5 ? MQTTVERSION_5 : MQTTVERSION_3_1_1);
        m_client = std::make_unique<mqtt::async_client>(cfg.url, cfg.client_id, createOpts);
        m_client->set_callback(*this);
        m_options.set_mqtt_version(isV5 ? MQTTVERSION_5 : MQTTVERSION_3_1_1);
        m_options.set_user_name(cfg.user);
        m_options.set_password(cfg.pwd);
        m_options.set_keep_alive_interval(cfg.keepalive);
        m_options.set_automatic_reconnect(1, cfg.reconnect_interval);

        if(isV5)
        {
            // v5：clean_start=false + 非零 session expiry 才等价于「持久会话」。
            // 只写 clean_start(false) 而不设 expiry，broker 仍会在连接断开时丢掉会话。
            // 注意 connect_options 没有 set_session_expiry_interval 这个便捷方法，
            // 只能通过 properties 设置（paho.mqtt.cpp 的既有设计）。
            m_options.set_clean_start(!cfg.persistent_session);
            if(cfg.persistent_session && cfg.session_expiry_s > 0)
            {
                mqtt::properties connProps;
                connProps.add(mqtt::property(
                    mqtt::property::SESSION_EXPIRY_INTERVAL,
                    static_cast<uint32_t>(cfg.session_expiry_s)));
                m_options.set_properties(connProps);
            }
        }
        else
        {
            m_options.set_clean_session(!cfg.persistent_session);
        }

        m_url = cfg.url;
        m_publishOnlineOnConnect = cfg.publish_online_on_connect;
        m_willEnable = cfg.will_msg_enable;
        if(cfg.will_msg_enable)
        {
            if(isV5 && cfg.will_delay_s > 0)
            {
                // v5：LWT 延迟发布，网络闪断时不会立刻把 Edge 标成离线。
                mqtt::properties willProps;
                willProps.add(mqtt::property(
                    mqtt::property::WILL_DELAY_INTERVAL,
                    static_cast<uint32_t>(cfg.will_delay_s)));
                mqtt::will_options will(
                    cfg.will.topic,
                    cfg.will.payload,
                    1,
                    true,
                    willProps);
                m_options.set_will(will);
            }
            else
            {
                if(cfg.will_delay_s > 0)
                {
                    LOG_WARN("mqtt.will_delay_s={} ignored: will delay requires MQTT 5.0, current version={}",
                             cfg.will_delay_s, cfg.mqtt_version);
                }
                mqtt::will_options will(
                    cfg.will.topic,
                    cfg.will.payload,
                    1,
                    true
                    );

                m_options.set_will(will);
            }
            m_will = cfg.will;
        }

        // ========= TLS 配置 =========
        if(cfg.tls_enable)
        {
            mqtt::ssl_options sslOpt;

            // 单向TLS：设置CA根证书，校验服务端证书
            sslOpt.set_trust_store(cfg.ca_file);

            // 调试用：关闭证书校验
            // sslOpt.set_verify(false);

            // 将tls配置挂载到connect选项
            m_options.set_ssl(sslOpt);
        }

        return true;
    }
    catch(const std::exception& e)
    {
        LOG_ERROR("mqtt connect failed:{}", e.what());
        return false;
    }
}

bool MqttClient::connect()
{
    if(!m_client)
    {
        LOG_ERROR("mqtt client not init");
        return false;
    }

    if(m_client->is_connected())
    {
        LOG_INFO("mqtt already connected");
        return true;
    }

    try
    {
        auto token = m_client->connect(m_options);
        // 设置连接超时，5秒
        if(!token->wait_for(std::chrono::seconds(5)))
        {
            LOG_ERROR("mqtt connect timeout");
            return false;
        }

        if(token->get_return_code() != MQTTASYNC_SUCCESS)
        {
            LOG_ERROR("mqtt connect code={}", token->get_return_code());
            return false;
        }

        LOG_INFO("mqtt connect ok:{}", m_url);
        return true;
    }
    catch(const std::exception& e)
    {
        LOG_ERROR("mqtt connect failed:{}", e.what());
        return false;
    }
}

void MqttClient::disconnect()
{
    if(m_client)
    {
        try
        {
            auto token = m_client->disconnect();
            // 设置断开连接超时，5秒
            if(!token->wait_for(std::chrono::seconds(5)))
            {
                LOG_ERROR("mqtt disconnect timeout");
            }
        }
        catch(...)
        {
        }
    }
}

bool MqttClient::subscribe(const std::string& topic, int qos)
{
    try
    {
        if(!m_client->is_connected())
        {
            return false;
        }

        {
            std::lock_guard<std::mutex> lock(m_mutex);
            m_subscriptionMap[topic] = qos;
        }

        m_client->subscribe(topic, qos);
        LOG_INFO("mqtt subscribe:{}", topic);
        return true;
    }
    catch(...)
    {
        return false;
    }
}

bool MqttClient::unsubscribe(const std::string& topic)
{
    try
    {
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            if(m_subscriptionMap.find(topic) != m_subscriptionMap.end())
                m_subscriptionMap.erase(topic);
        }

        m_client->unsubscribe(topic);
        LOG_INFO("mqtt unsubscribe:{}", topic);
        return true;
    }
    catch(...)
    {
        return false;
    }
}

bool MqttClient::publish(const std::string& topic, const std::string& payload, int qos, bool retain,
                         int message_expiry_s)
{
    try
    {
        auto msg = mqtt::make_message(topic, payload);
        msg->set_qos(qos);
        msg->set_retained(retain);
        if(m_mqttVersion == 5 && message_expiry_s > 0)
        {
            // v5：broker 在消息过期后丢弃它。用于 Cloud 下发的任务，
            // 防止 Edge 离线一夜后重连执行早已过期的指令。
            mqtt::properties props;
            props.add(mqtt::property(
                mqtt::property::MESSAGE_EXPIRY_INTERVAL,
                static_cast<uint32_t>(message_expiry_s)));
            msg->set_properties(props);
        }
        m_client->publish(msg);
        return true;
    }
    catch(...)
    {
        return false;
    }
}

void MqttClient::setMessageCallback(MessageCallback cb)
{
    m_callback = cb;
}

void MqttClient::setConnectionCallback(ConnectionCallback cb)
{
    m_connectionCallback = cb;
}

bool MqttClient::isConnected() const
{
    return m_client && m_client->is_connected();
}

void MqttClient::setSubscribe(const std::string& topic, int qos)
{
    std::lock_guard<std::mutex> lock(m_mutex);
    m_subscriptionMap[topic] = qos;
}

// 新增回调：连接成功
void MqttClient::connected(const std::string& cause)
{
    LOG_INFO("mqtt connected success, cause:{}", cause);

    if(m_willEnable && m_publishOnlineOnConnect)
    {
        std::string sPayload = R"({{"status":"online","timestamp":{}}})";
        sPayload = fmt::format(sPayload, utils::getCurrentTimeMs());
        publish(m_will.topic, sPayload, 1, true);
    }

    // 恢复订阅
    restoreSubscriptions();

    if(m_connectionCallback) m_connectionCallback(true, cause);
}

void MqttClient::message_arrived(mqtt::const_message_ptr msg)
{
    if(m_callback)
    {
        m_callback(msg->get_topic(), msg->to_string());
    }
}

void MqttClient::delivery_complete(mqtt::delivery_token_ptr tok)
{
    if(tok)
    {
        LOG_DEBUG("mqtt message delivered id={}", tok->get_message_id());
    }
}

void MqttClient::connection_lost(const std::string& cause)
{
    LOG_WARN("mqtt connection lost:{}", cause);
    if(m_connectionCallback) m_connectionCallback(false, cause);
}

void MqttClient::restoreSubscriptions()
{
    std::vector<std::pair<std::string, int>> subscriptions;

    {
        std::lock_guard<std::mutex> lock(m_mutex);
        for(const auto& item : m_subscriptionMap)
        {
            subscriptions.push_back(std::pair(item.first, item.second));
        }
    }

    for(auto& sub : subscriptions)
    {
        try
        {
            m_client->subscribe(sub.first, sub.second);
            LOG_INFO("mqtt restore subscribe topic={}", sub.first);
        }
        catch(const std::exception& e)
        {
            LOG_ERROR("restore subscribe failed topic={}, error={}", sub.first, e.what());
        }
    }
}

}