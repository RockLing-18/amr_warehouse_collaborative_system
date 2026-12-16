#include "bootstrap/bootstrap.h"
#include "http/http_client.h"
#include "nlohmann/json.hpp"
#include <fstream>
#include "yaml-cpp/yaml.h"
#include "message/message_codec.h"
#include "utils/ros_logger.h"


namespace amr_agent
{

bool Bootstrap::run(const std::string& cfgPath, BootstrapInfo& info)
{
    // 1. 加载本地配置
    if(!loadLocalConfig(cfgPath, info))
    {
        LOG_ERROR("load local config failed");
        return false;
    }

    // 2. 请求edge server bootstrap
    if(!requestBootstrap(info))
    {
        LOG_ERROR("request bootstrap failed");
        return false;
    }

    return true;
}

bool Bootstrap::loadLocalConfig(const std::string& cfgPath, BootstrapInfo& info)
{
    try
    {
        YAML::Node config = YAML::LoadFile(cfgPath);
        if(config["robot"] && config["robot"]["id"])
        {
            info.robot_id = config["robot"]["id"].as<std::string>();
            m_robotId = info.robot_id;
        }

        if(config["robot"] && config["robot"]["initial_pose"])
        {
            auto pose = config["robot"]["initial_pose"];
            if(pose["x"])
                info.initial_x = pose["x"].as<double>();
            if(pose["y"])
                info.initial_y = pose["y"].as<double>();
            if(pose["yaw"])
                info.initial_yaw = pose["yaw"].as<double>();
        }

        if(config["edge_server"])
        {
            if(config["edge_server"]["host"])
            {
                m_edgeHost = config["edge_server"]["host"].as<std::string>();
                info.edge_host = m_edgeHost;
            }

            if(config["edge_server"]["port"])
            {
                m_edgePort =  config["edge_server"]["port"].as<int>();
                info.edge_port = m_edgePort;
            }
        }

        if(config["map"])
        {
            if(config["map"]["path"])
            {
                info.map.path = config["map"]["path"].as<std::string>();

                if(!loadMapMetadata(info))
                    info.map.version = "";
            }
        }

        // 所有上报/重试周期集中到 timing: 段；缺省或非法值沿用 TimingConfig 默认。
        if(config["timing"])
        {
            auto timing = config["timing"];
            if(timing["status_publish_interval_ms"])
            {
                int v = timing["status_publish_interval_ms"].as<int>();
                if(v > 0) info.timing.status_publish_interval_ms = v;
                else LOG_WARN("timing.status_publish_interval_ms <= 0, using default %d",
                              info.timing.status_publish_interval_ms);
            }
            if(timing["register_interval_s"])
            {
                int v = timing["register_interval_s"].as<int>();
                if(v > 0) info.timing.register_interval_s = v;
            }
            if(timing["watchdog_interval_s"])
            {
                int v = timing["watchdog_interval_s"].as<int>();
                if(v > 0) info.timing.watchdog_interval_s = v;
            }
            if(timing["component_stale_s"])
            {
                double v = timing["component_stale_s"].as<double>();
                if(v > 0) info.timing.component_stale_s = v;
            }
            if(timing["pending_flush_interval_s"])
            {
                int v = timing["pending_flush_interval_s"].as<int>();
                if(v > 0) info.timing.pending_flush_interval_s = v;
            }
        }

        if(m_robotId.empty())
        {
            LOG_ERROR("robot id empty");
            return false;
        }

        if(m_edgeHost.empty())
        {
            LOG_ERROR("edge host empty");
            return false;
        }

        LOG_INFO(
            "load config success robot_id:%s edge:%s:%d",
            m_robotId.c_str(),
            m_edgeHost.c_str(),
            m_edgePort);
        LOG_INFO(
            "timing: status_publish=%dms register=%ds watchdog=%ds stale=%.1fs pending_flush=%ds",
            info.timing.status_publish_interval_ms, info.timing.register_interval_s,
            info.timing.watchdog_interval_s, info.timing.component_stale_s,
            info.timing.pending_flush_interval_s);
    }
    catch(const std::exception& e)
    {
        LOG_ERROR("load config exception:%s", e.what());
        return false;
    }

    return true;
}

bool Bootstrap::loadMapMetadata(BootstrapInfo& info)
{
    try
    {
        std::string sFilePath = info.map.path + "/metadata.yaml";
        YAML::Node config = YAML::LoadFile(sFilePath);
        if(config["version"])
        {
            info.map.version = config["version"].as<std::string>();
        }

        if(config["files"])
        {
            if(config["files"]["map"])
            {
                info.map.mapName = config["files"]["map"].as<std::string>();
            }

            if(config["files"]["image"])
            {
                info.map.imageName =  config["files"]["image"].as<std::string>();
            }

            if(config["files"]["zone"])
            {
                info.map.zoneName = config["files"]["zone"].as<std::string>();
            }

            if(config["files"]["station"])
            {
                info.map.stationName =  config["files"]["station"].as<std::string>();
            }
        }

        if(config["map"])
        {
            if(config["map"]["path"])
            {
                info.map.path = config["map"]["path"].as<std::string>();

                loadMapMetadata(info);
            }
        }

        if(m_robotId.empty())
        {
            LOG_ERROR("robot id empty");
            return false;
        }

        if(m_edgeHost.empty())
        {
            LOG_ERROR("edge host empty");
            return false;
        }

        LOG_INFO(
            "load config success robot_id:%s edge:%s:%d",
            m_robotId.c_str(),
            m_edgeHost.c_str(),
            m_edgePort);
    }
    catch(const std::exception& e)
    {
        LOG_WARN("load config exception:%s", e.what());
        return false;
    }

    return true;
}

bool Bootstrap::requestBootstrap(BootstrapInfo& info)
{
    HttpClient client(m_edgeHost, m_edgePort);

    std::string path = "/api/amr/bootstrap?robot_id="  + m_robotId;
    auto response =  client.get(path);
    if(!response.succeed)
    {
        LOG_ERROR("bootstrap http failed:%s", response.errMsg.c_str());
        return false;
    }

    return MessageCodec::decodeBootstrapInfo(response.body, info);
}

}
