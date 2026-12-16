#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace edge_server
{

struct EdgeServer
{
    std::string id;
};

struct Warehouse
{
    std::string id;
};

struct MqttMessage
{
    std::string topic;
    std::string payload;
};

struct WebSocket
{
    std::string host;
    int port;
    std::string protocol;
};

struct Robot
{
    int list_period_ms;
};

struct LogCfg
{
    std::string level;
};

struct SqliteCfg
{
    std::string path;
};


struct MqttCfg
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

    // ---- MQTT 协议版本与会话（V3 起可配，默认保持 V2 行为）----
    // 5 => MQTT 5.0（EMQX 5.8.6 支持），3 => MQTT 3.1.1。
    // 与 Cloud 的链路必须用 5.0（session_expiry / will_delay / message_expiry 都是 v5 特性）；
    // 与 AMR 的本地链路可以用 v5 也可以留在 3.1.1，两者互不影响。
    int mqtt_version{3};
    // 持久会话：v3 映射 clean_session=false，v5 映射 clean_start=false。
    bool persistent_session{true};
    // 仅 v5 生效：会话过期时间（秒）。断线期间 Cloud 下发的任务靠它兜住。
    int session_expiry_s{300};
    // 仅 v5 生效：LWT 延迟发布（秒）。避免网络闪断立刻误报离线。
    int will_delay_s{0};
    // 仅 v5 生效：publish 的 message_expiry_interval（秒），0 表示不过期。
    int message_expiry_s{0};
    // connected() 回调里是否往 LWT topic 补发一条 online。
    // 本地链路（edge_server/status）需要；Cloud 链路必须关掉——register 是 retained
    // 消息，由 CloudLink 发完整 payload，补发一条 {"status":"online"} 会覆盖注册表，
    // 而且缺少 warehouse_id 会被 Cloud 的 topic/payload 一致性校验直接丢弃。
    bool publish_online_on_connect{true};
};

// Edge -> Cloud 连接配置（V3）。本地 broker 的配置仍在 MqttCfg / yaml 的 mqtt 段，
// 两者是两个独立连接：cloud 段只描述公网侧，凭据由 enroll 动态下发并落盘缓存。
struct CloudCfg
{
    bool enable{false};
    std::string api_base;          // 例如 https://cloud.example.com
    std::string enroll_token;      // 支持 ${ENV} 注入；仅首次 enroll 用
    std::string credential_file;   // enroll 结果缓存（0600），含 mqtt 凭据与 edge_token
    std::string ca_file;           // HTTPS/MQTTS 的 CA bundle；为空用系统 CA
    // 是否校验服务端证书（默认 true = 生产）。它不改变 scheme：api_base=https 时
    // 仍然是 TLS 连接；设为 false 只用于本机自签证书调试。MQTT 是否走 TLS 由
    // enroll 响应的 mqtt.tls 决定，Edge 不自行降级。
    bool tls_enable{true};

    int http_timeout_s{10};        // 单次 HTTPS 超时
    int enroll_retry_s{30};        // enroll 失败重试间隔
    int heartbeat_interval_s{5};   // 心跳周期
    int pose_push_interval_ms{100};   // 位姿聚合推送周期（10 Hz）
    int register_retry_s{10};      // register 未收到 ack 时的重发间隔

    // ---- 以下为 V3 实现补充项，全部有缺省值，旧配置无需改动 ----
    std::string edge_instance_id;   // 可留空：由 CredentialStore 生成并持久化，重启不变
    std::string display_name;       // 留空则用 warehouse_id
    std::string edge_version{"3.0.0"};
    std::string data_dir{"/opt/amr/data"};  // .incoming / .previous 等临时目录的根
    int mqtt_keepalive_s{30};
    int session_expiry_s{300};      // Edge 侧持久会话（Cloud 侧 3600）
    int will_delay_s{5};            // LWT 延迟，避免闪断误报离线
    int renew_lead_days{7};         // lease 到期前 N 天触发 renew
    int map_debounce_s{5};          // 本地地图文件变化去抖
    int connect_retry_s{10};        // CONNECT 失败后的基础退避
    int register_refresh_s{60};     // retained register 定期刷新 sent_at
};

struct HttpCfg
{
    std::string host;
    int port;
    std::string ca_file;
    bool tls_enable{false};
};

struct Config
{
    EdgeServer edge_server;
    Warehouse warehouse;
    WebSocket websocket;
    Robot robot;
    LogCfg log;
    MqttCfg edge_amr_mqtt;
    CloudCfg cloud;
    HttpCfg http;
    SqliteCfg sqlite;
};

enum class RobotState
{
    OFFLINE = 0,
    INITIALIZING,  // 正在初始化,不可接任务
    IDLE,          // 空闲，可接任务
    WORKING,       // 执行任务中
    CHARGING,      // 充电
    PAUSED,        // 暂停
    ERROR,         // 故障
};

// 机器人位姿
struct Pose2D
{
    double x;
    double y;
    double yaw;
};

struct RobotBaseInfo
{
    std::string robot_id;
    std::string instance_id;
    std::string warehouse_id;
    std::string map_version;
    uint64_t register_timestamp;  // 注册的时间戳, 暂时以其作为instance_i
    Pose2D initial_pose;          // 注册时分配的初始点位（IDLE 充电点），与实时位置分离
};

struct RobotRunningStatus
{
    std::string robot_id;
    RobotState state;
    bool online;
    uint64_t timestamp;
    double battery;
    bool charging;
    bool battery_low;
    Pose2D pose;
    std::string task_id;
};

// 1 Hz 全量聚合用的只读快照。一次加锁取全部，避免 N 台车各锁一次，
// 也避免把 RobotEntity 内部结构暴露给 cloud/ 模块。
struct RobotStatusSnapshot
{
    std::string robot_id;
    std::string instance_id;
    RobotState state{RobotState::OFFLINE};
    bool online{false};
    double battery{0.0};
    bool charging{false};
    Pose2D pose{};
    std::string task_id;
    uint64_t timestamp{0};
};

struct RobotInstanceInfo
{
    std::string robot_id;
    std::string instance_id;
    Pose2D pose;
};


struct MapPackage
{
    // 地图ID
    int64_t id = 0;

    // 所属仓库
    std::string warehouse_id;

    // 地图版本
    // v1.0
    std::string version;

    // zip文件名称
    // warehouse_01_package_v1.0.zip
    std::string package_name;

    // edge server存储路径
    std::string package_path;

    // 文件大小
    uint64_t package_size = 0;

    // edge server上传时间
    std::string upload_time;

    // 是否上传后立即启用
    bool activate{false};
};

struct MapUploadRequest
{
    std::string warehouse_id;
    std::string version;

    /*
     * 文件名称
     */
    std::string package_name;
    int64_t package_size = 0;

    bool activate{false};

    /*
     * 上传文件临时路径
     *
     * 例如:
     *
     * /tmp/upload/map.zip
     */
    std::string upload_file_path;
};

struct MapUpdateInfo
{
    bool need_update=false;
    std::string version;
    std::string download_url;
};






struct RobotRegisterRequest
{
    std::string robot_id;
    std::string instance_id;
    std::string warehouse_id;
    std::string map_version;
    std::string request_id;
    uint64_t register_timestamp;  // 注册的时间戳, 暂时以其作为instance_id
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
    Pose2D initial_pose;
    bool has_initial_pose = false;
};

struct RobotRegWillPush
{
    std::string robot_id;
};

struct TaskGoods
{
    std::string goods_id;
    std::string goods_name;
    int total_quantity = 0;
};

struct TransportTask
{
    std::string task_id;
    std::string warehouse_id;
    std::string task_type;
    std::vector<std::string> robot_ids;
    std::vector<TaskGoods> goods;
    std::string state = "PENDING";
    std::string goal;
    std::string reason;
    std::string created_at;
    std::string updated_at;
};

struct TaskGoodsStatus
{
    std::string goods_id;
    int total_quantity = 0;
    int in_progress_quantity = 0;
    int completed_quantity = 0;
    int pending_quantity = 0;
    std::string updated_at;
};

struct AmrTaskStatusEvent
{
    std::string message_id;
    std::string warehouse_id;
    std::string task_id;
    std::string robot_id;
    std::string event_type;
    std::string task_state;
    std::string request_id;
    std::string goods_json;
    std::string reason;
    std::string timestamp;
    std::string received_at;
};

struct GoodsApplyRequest
{
    std::string request_id;
    std::string warehouse_id;
    std::string task_id;
    std::string robot_id;
    std::vector<TaskGoods> goods;
};

struct GoodsApplyResult
{
    bool accepted = false;
    std::string reason;
    std::vector<TaskGoods> goods;
};

struct TrafficRightsRequest
{
    std::string op;          // REQUEST | CANCEL | RELEASE
    std::string request_id;
    std::string robot_id;
    std::string resource_id;
    int64_t epoch = 0;
    double eta_sec = 0.0;
    double lease_ttl_sec = 0.0;
};

struct TrafficRightsResponse
{
    std::string request_id;
    std::string robot_id;
    std::string resource_id;
    int64_t epoch = 0;
    std::string result;       // GRANTED | REJECTED | PENDING | CANCELLED | RELEASED | EXPIRED
    int queue_seq = -1;
    double lease_expires_at = 0.0;
    std::string reason;
};

struct ResourceLease
{
    std::string request_id;
    std::string resource_type;
    std::string resource_id;
    std::string holder_robot_id;
    std::string state;
    int queue_seq = 0;
    int64_t epoch = 0;
    double lease_ttl_sec = 0.0;
    std::string lease_expires_at;
    std::string granted_at;
    std::string released_at;
};



// 字符串 -> 枚举（MQTT收到消息时调用）
inline RobotState RobotStateFromString(const std::string& str)
{
    if(str == "OFFLINE") return RobotState::OFFLINE;
    if(str == "INITIALIZING") return RobotState::INITIALIZING;
    if(str == "IDLE") return RobotState::IDLE;
    if(str == "WORKING") return RobotState::WORKING;
    if(str == "CHARGING") return RobotState::CHARGING;
    if(str == "PAUSED") return RobotState::PAUSED;
    if(str == "ERROR") return RobotState::ERROR;
    return RobotState::OFFLINE; // 非法字符串兜底
}

// 枚举 -> 字符串（上报MQTT、打印日志）
inline std::string RobotStateToString(RobotState s)
{
    switch(s)
    {
        case RobotState::OFFLINE: return "OFFLINE";
        case RobotState::INITIALIZING: return "INITIALIZING";
        case RobotState::IDLE: return "IDLE";
        case RobotState::WORKING: return "WORKING";
        case RobotState::CHARGING: return "CHARGING";
        case RobotState::PAUSED: return "PAUSED";
        case RobotState::ERROR: return "ERROR";
        default: return "OFFLINE";
    }
}

}
