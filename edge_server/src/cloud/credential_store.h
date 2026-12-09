#pragma once
#include <string>

#include "cloud/cloud_time.h"

namespace edge_server
{
namespace cloud
{

// enroll / renew 的结果缓存。字段名与 Cloud 的 EdgeEnrollResponse 对齐，
// 方便直接序列化；**绝不写日志、绝不进任何 MQTT payload**（含 retained register）。
struct CloudCredentials
{
    std::string edge_instance_id;
    std::string warehouse_id;
    std::string mqtt_host;
    int mqtt_port{8883};
    bool mqtt_tls{true};
    std::string mqtt_username;
    std::string mqtt_password;
    int keepalive_s{30};
    std::string edge_token;
    std::string edge_token_expires_at;
    std::string lease_expires_at;
    std::string topic_prefix;

    bool hasBrokerCredentials() const
    {
        return !mqtt_host.empty() && !mqtt_username.empty() && !mqtt_password.empty() && mqtt_port > 0;
    }

    // lease 是 UTC ISO 定宽串，字典序即时间序，无需引入时区解析库。
    bool isValid() const
    {
        return hasBrokerCredentials() && !edge_token.empty() && !lease_expires_at.empty() &&
               lease_expires_at > utcIsoNow();
    }

    // 返回距离到期还有多少天；格式非法或已过期返回 -1。
    int daysUntilLeaseExpiry() const
    {
        const std::int64_t expires = isoToEpochSeconds(lease_expires_at);
        if (expires <= 0) return -1;
        const std::int64_t delta = expires - nowSeconds();
        if (delta < 0) return -1;
        return static_cast<int>(delta / 86400);
    }
};

// edge_credentials.json（0600）读写。instance_id 与凭据同文件：
// 即使还没有凭据，也要先把实例身份持久化，否则每次重启都会换一个
// edge_instance_id，Cloud 会把它当成另一台机器并判注册冲突。
class CredentialStore
{
public:
    explicit CredentialStore(std::string path);

    bool load(CloudCredentials& out);
    bool save(const CloudCredentials& credentials);

    // 返回持久化的 edge_instance_id；文件不存在时生成 UUID v4 风格串并落盘。
    std::string ensureInstanceId();

    // CONNACK 认证失败时调用：保留 instance_id / warehouse_id，仅清除凭据，
    // 下一轮回到 enroll 分支。不删整个文件，避免实例身份漂移。
    bool clearCredentials();

    std::string lastError() const { return m_lastError; }
    const std::string& path() const { return m_path; }

private:
    static std::string generateInstanceId();

    std::string m_path;
    std::string m_lastError;
};

}  // namespace cloud
}  // namespace edge_server
