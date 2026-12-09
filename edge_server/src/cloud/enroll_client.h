#pragma once
#include <string>
#include <utility>
#include <vector>

#include "cloud/credential_store.h"
#include "types.h"

namespace edge_server
{
namespace cloud
{

enum class EnrollError
{
    NONE,
    AUTH_REJECTED,   // 401/403：token 失效或被吊销，必须停止自动重试
    OCCUPIED,        // 409：仓库被另一在线实例占用，退避等待对方判死
    TRANSIENT,       // 5xx / 网络不可达：指数退避
    FATAL,           // 其它 4xx / 响应格式错误：不重试
};

struct EnrollOutcome
{
    bool ok{false};
    EnrollError error{EnrollError::FATAL};
    int http_status{0};
    std::string message;
    CloudCredentials credentials;
};

struct HttpFileResult
{
    bool ok{false};
    int http_status{0};
    std::string body;      // 下载时是 zip 二进制
    std::string message;
};

// HTTPS 引导面（enroll / renew）与文件面（地图上传 / 下载）的唯一出口。
// 上层 CloudLink 只看到 Outcome，不接触 HttpResponseRet，也不拼 URL。
class EnrollClient
{
public:
    EnrollClient(CloudCfg cfg, std::string warehouse_id);

    // 用 enrollment_token 换 MQTT 凭据 + edge_token。
    EnrollOutcome enroll(const std::string& enrollment_token,
                         const std::string& edge_instance_id);

    // 用 edge_token 续期；响应不含 host/port/tls，沿用缓存里的连接信息。
    EnrollOutcome renew(const CloudCredentials& current);

    // Cloud HTTPS 是否可达。用于区分"网络断了"与"MQTT 凭据失效"。
    bool pingReady();

    HttpFileResult uploadMap(const CloudCredentials& credentials,
                            const std::string& zip_path,
                            const std::string& sha256,
                            const std::string& map_version,
                            const std::string& built_at);

    HttpFileResult downloadMap(const CloudCredentials& credentials,
                               const std::string& map_version);

private:
    static EnrollError classify(int status, const std::string& body);
    static std::string errorCode(const std::string& body);
    static std::string boundary();
    static std::string multipart(const std::string& boundary,
                                 const std::string& file_bytes,
                                 const std::vector<std::pair<std::string, std::string>>& fields);
    static std::string urlPathEncode(const std::string& raw);

    CloudCfg m_cfg;
    std::string m_warehouseId;
};

}  // namespace cloud
}  // namespace edge_server
