#pragma once 
#include <string>

namespace amr_agent
{

struct MqttMessage
{
    std::string topic;
    std::string payload;
};

struct MqttConfig
{
    std::string url;
    std::string client_id;
    std::string user;
    std::string pwd;
    std::string ca_file;
    int keepalive;
    int reconnect_interval;
    bool tls_enable{false};
    bool will_msg_enable{false};
    MqttMessage will;
};


struct MapConfig
{
    std::string path; // 根目录路径
    std::string version;
    std::string mapName; // 如: map.yaml
    std::string imageName; // 如: map.pgm
    std::string zoneName;  // 如: zone.yaml
    std::string stationName;   // 如: station.yaml
};

// 所有上报/重试定时器周期集中到 amr_config.yaml 的 timing: 段。
// 默认值与提频前的实测一致：状态上报 10 Hz，其余维持原周期。
struct TimingConfig
{
    int status_publish_interval_ms = 100;   // 状态/位姿上报周期（默认 10 Hz）
    int register_interval_s = 5;            // 注册重试周期
    int watchdog_interval_s = 1;            // 组件状态看门狗周期
    double component_stale_s = 3.0;         // 组件状态过期阈值
    int pending_flush_interval_s = 5;       // 任务待报刷新周期
};

struct BootstrapInfo
{
    std::string robot_id;
    std::string warehouse_id;
    std::string edge_host;
    int edge_port = 8080;
    double initial_x = 0.0;
    double initial_y = 0.0;
    double initial_yaw = 0.0;
    MqttConfig mqtt;
    MapConfig map;
    TimingConfig timing;
};

struct RobotRegisterResponse
{
    int code = -1;
    std::string message;
    std::string robot_id;
    std::string request_id;
    std::string map_version;
    std::string map_download_url;
    bool map_update = false;
    double initial_x = 0.0;
    double initial_y = 0.0;
    double initial_yaw = 0.0;
    bool has_initial_pose = false;
};

}
