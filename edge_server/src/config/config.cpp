#include <cstdlib>

#include "config/config.h"
#include "utils/LogDefine.h"
#include <yaml-cpp/yaml.h>
#include "mqtt/mqtt_topic.h"

namespace
{
// 配置中的 ${VAR} 形式只提交变量名，真实值由部署环境的同名环境变量注入。
// 未设置时返回空串并告警：既不把凭据写进仓库，也不静默连接到错误的 broker。
std::string resolveSecret(const std::string& raw, const std::string& field)
{
    if(raw.size() > 3 && raw[0] == '$' && raw[1] == '{' && raw.back() == '}')
    {
        const std::string env_name = raw.substr(2, raw.size() - 3);
        const char* value = std::getenv(env_name.c_str());
        if(value != nullptr && value[0] != '\0')
        {
            return std::string(value);
        }
        LOG_WARN("config {} references an unset environment variable [{}], using empty value", field, env_name);
        return "";
    }
    return raw;
}
}

namespace edge_server
{
bool ConfigManager::load(const std::string& file)
{
    try
    {
        auto yaml = YAML::LoadFile(file);
        m_config.edge_server.id = yaml["edge"]["id"].as<std::string>();
        m_config.warehouse.id = yaml["warehouse"]["id"].as<std::string>();

        m_config.websocket.host = yaml["websocket"]["host"].as<std::string>();
        m_config.websocket.port = yaml["websocket"]["port"].as<int>();
        m_config.websocket.protocol = yaml["websocket"]["protocol"].as<std::string>();
        m_config.robot.list_period_ms =  yaml["robot"]["list_period_ms"].as<int>();
        m_config.log.level =  yaml["log"]["level"].as<std::string>();

        std::string mqttIp = yaml["mqtt"]["host"].as<std::string>();
        int mqttPort = yaml["mqtt"]["port"].as<int>();
        m_config.edge_amr_mqtt.tls_enable = yaml["mqtt"]["tls_enable"].as<bool>();
        if(m_config.edge_amr_mqtt.tls_enable)
            m_config.edge_amr_mqtt.url =  "ssl://" + mqttIp + ":" + std::to_string(mqttPort);
        else
            m_config.edge_amr_mqtt.url =  "tcp://" + mqttIp + ":" + std::to_string(mqttPort);

        m_config.edge_amr_mqtt.user = yaml["mqtt"]["username"].as<std::string>();
        const std::string mqtt_password_raw = yaml["mqtt"]["password"].as<std::string>();
        m_config.edge_amr_mqtt.pwd = resolveSecret(mqtt_password_raw, "mqtt.password");
        m_config.edge_amr_mqtt.client_id = yaml["mqtt"]["client_id"].as<std::string>();
        m_config.edge_amr_mqtt.ca_file = yaml["mqtt"]["ca_file"].as<std::string>();
        m_config.edge_amr_mqtt.keepalive = yaml["mqtt"]["keepalive"].as<int>();
        m_config.edge_amr_mqtt.reconnect_interval = yaml["mqtt"]["reconnect_interval"].as<int>();
        m_config.edge_amr_mqtt.will_msg_enable = true;
        m_config.edge_amr_mqtt.will.topic = mqtt_topic::EDGE_SERVER_STATUS;
        m_config.edge_amr_mqtt.will.payload = R"({"status":"offline"})";

        // MQTT 协议版本与会话：缺省仍是 3.1.1 + 持久会话，旧配置无需改动即可运行。
        m_config.edge_amr_mqtt.mqtt_version = yaml["mqtt"]["mqtt_version"].as<int>(3);
        m_config.edge_amr_mqtt.persistent_session = yaml["mqtt"]["persistent_session"].as<bool>(true);
        m_config.edge_amr_mqtt.session_expiry_s = yaml["mqtt"]["session_expiry_s"].as<int>(300);
        m_config.edge_amr_mqtt.will_delay_s = yaml["mqtt"]["will_delay_s"].as<int>(0);
        m_config.edge_amr_mqtt.message_expiry_s = yaml["mqtt"]["message_expiry_s"].as<int>(0);

        if(m_config.edge_amr_mqtt.mqtt_version != 3 && m_config.edge_amr_mqtt.mqtt_version != 5)
        {
            LOG_ERROR("config mqtt.mqtt_version must be 3 or 5, got {}",
                      m_config.edge_amr_mqtt.mqtt_version);
            return false;
        }

        // ---------------- Cloud 段（V3，公网侧，与上面的本地 mqtt 段是两个连接） ----------------
        // 整段可选：没有 cloud 段时 enable=false，Edge 只跑 V1/V2 的本地链路。
        auto cloudNode = yaml["cloud"];  // yaml-cpp 的 operator[] 非 const，此处不能加 const
        m_config.cloud.enable = cloudNode["enable"].as<bool>(false);
        m_config.cloud.api_base = cloudNode["api_base"].as<std::string>("");
        m_config.cloud.enroll_token =
            resolveSecret(cloudNode["enroll_token"].as<std::string>(""), "cloud.enroll_token");
        m_config.cloud.credential_file =
            cloudNode["credential_file"].as<std::string>("/opt/amr/data/edge_credentials.json");
        m_config.cloud.ca_file = cloudNode["ca_file"].as<std::string>("");
        m_config.cloud.tls_enable = cloudNode["tls_enable"].as<bool>(true);
        m_config.cloud.http_timeout_s = cloudNode["http_timeout_s"].as<int>(10);
        m_config.cloud.enroll_retry_s = cloudNode["enroll_retry_s"].as<int>(30);
        m_config.cloud.heartbeat_interval_s = cloudNode["heartbeat_interval_s"].as<int>(5);
        m_config.cloud.pose_push_interval_ms = cloudNode["pose_push_interval_ms"].as<int>(1000);
        m_config.cloud.register_retry_s = cloudNode["register_retry_s"].as<int>(10);
        m_config.cloud.edge_instance_id = cloudNode["edge_instance_id"].as<std::string>("");
        m_config.cloud.display_name = cloudNode["display_name"].as<std::string>("");
        m_config.cloud.edge_version = cloudNode["edge_version"].as<std::string>("3.0.0");
        m_config.cloud.data_dir = cloudNode["data_dir"].as<std::string>("/opt/amr/data");
        m_config.cloud.mqtt_keepalive_s = cloudNode["mqtt_keepalive_s"].as<int>(30);
        m_config.cloud.session_expiry_s = cloudNode["session_expiry_s"].as<int>(300);
        m_config.cloud.will_delay_s = cloudNode["will_delay_s"].as<int>(5);
        m_config.cloud.renew_lead_days = cloudNode["renew_lead_days"].as<int>(7);
        m_config.cloud.map_debounce_s = cloudNode["map_debounce_s"].as<int>(5);
        m_config.cloud.connect_retry_s = cloudNode["connect_retry_s"].as<int>(10);
        m_config.cloud.register_refresh_s = cloudNode["register_refresh_s"].as<int>(60);
        m_config.edge_amr_mqtt.publish_online_on_connect =
            yaml["mqtt"]["publish_online_on_connect"].as<bool>(true);

        if(m_config.cloud.enable)
        {
            if(m_config.cloud.api_base.empty())
            {
                LOG_ERROR("config cloud.enable=true but cloud.api_base is empty");
                return false;
            }
            // 只在没有本地凭据缓存时才是致命问题；这里仅提示，由 CloudLink 判断缓存是否存在。
            if(m_config.cloud.enroll_token.empty())
            {
                LOG_WARN("config cloud.enroll_token is empty, enrollment will fail "
                         "unless {} already holds valid credentials",
                         m_config.cloud.credential_file);
            }
            if(m_config.cloud.heartbeat_interval_s <= 0 ||
               m_config.cloud.pose_push_interval_ms <= 0 ||
               m_config.cloud.mqtt_keepalive_s <= 0 ||
               m_config.cloud.session_expiry_s <= 0)
            {
                LOG_ERROR("config cloud intervals/keepalive/session_expiry must be > 0");
                return false;
            }
            if(m_config.cloud.data_dir.empty())
            {
                LOG_ERROR("config cloud.data_dir must not be empty");
                return false;
            }
            if(m_config.cloud.tls_enable && m_config.cloud.ca_file.empty())
            {
                LOG_WARN("cloud.ca_file is empty: HTTPS/MQTTS will use the system CA store");
            }
        }


        m_config.http.host = yaml["http"]["host"].as<std::string>();
        m_config.http.port = yaml["http"]["port"].as<int>();

        m_config.sqlite.path = yaml["sqlite_db"]["path"].as<std::string>();

        return true;
    }
    catch(const std::exception& e)
    {
        LOG_ERROR("load yaml failed:{}", e.what());
        return false;
    }
}

Config ConfigManager::getConfig() const
{
    return m_config;
}


}