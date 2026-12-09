#include "cloud/enroll_client.h"

#include <chrono>
#include <cstdio>
#include <fstream>
#include <random>
#include <sstream>

#include "cloud/cloud_time.h"
#include "http/http_client.h"
#include "nlohmann/json.hpp"
#include "utils/LogDefine.h"

using json = nlohmann::json;

namespace edge_server
{
namespace cloud
{

namespace
{
constexpr const char* kEnrollPath = "/api/v1/edge/enroll";
constexpr const char* kRenewPath = "/api/v1/edge/enroll/renew";
constexpr const char* kMapsPath = "/api/v1/edge/maps";
constexpr const char* kReadyPath = "/ready";

json parseOrNull(const std::string& body)
{
    return json::parse(body, nullptr, false);
}
}  // namespace

EnrollClient::EnrollClient(CloudCfg cfg, std::string warehouse_id)
    : m_cfg(std::move(cfg)), m_warehouseId(std::move(warehouse_id)) {}

EnrollError EnrollClient::classify(int status, const std::string& body)
{
    if (status == 0) return EnrollError::TRANSIENT;               // 连不上 / 超时
    if (status >= 500) return EnrollError::TRANSIENT;              // 5xx 可重试
    if (status == 401 || status == 403) return EnrollError::AUTH_REJECTED;
    if (status == 409 && errorCode(body) == "WAREHOUSE_OCCUPIED") return EnrollError::OCCUPIED;
    if (status >= 200 && status < 300) return EnrollError::NONE;
    return EnrollError::FATAL;
}

std::string EnrollClient::errorCode(const std::string& body)
{
    const json root = parseOrNull(body);
    if (root.is_discarded() || !root.is_object()) return "";
    if (!root.contains("error") || !root["error"].is_object()) return "";
    return root["error"].value("code", "");
}

std::string EnrollClient::boundary()
{
    std::random_device rd;
    std::ostringstream oss;
    oss << "----AMREdge" << std::hex << (rd() & 0xffffffff) << (rd() & 0xffffffff);
    return oss.str();
}

std::string EnrollClient::multipart(const std::string& boundary,
                                    const std::string& file_bytes,
                                    const std::vector<std::pair<std::string, std::string>>& fields)
{
    // 手拼 multipart 而不是用 httplib 的 UploadFormDataItems：cpp-httplib 0.25
    // 的上传 API 在不同版本间签名不同，而 FastAPI 的 File()+Form() 只认标准
    // multipart/form-data，手写格式最不容易踩版本差异。
    std::string body;
    for (const auto& field : fields)
    {
        body += "--" + boundary + "\r\n";
        body += "Content-Disposition: form-data; name=\"" + field.first + "\"\r\n\r\n";
        body += field.second + "\r\n";
    }
    body += "--" + boundary + "\r\n";
    body += "Content-Disposition: form-data; name=\"file\"; filename=\"map.zip\"\r\n";
    body += "Content-Type: application/zip\r\n\r\n";
    body += file_bytes;
    body += "\r\n--" + boundary + "--\r\n";
    return body;
}

std::string EnrollClient::urlPathEncode(const std::string& raw)
{
    // map_version 形如 warehouse_01@2026-12-09T03:50:56.123456Z，
    // '@' / ':' / '.' 都是合法 pchar，其余需要转义。
    static const char* hex = "0123456789ABCDEF";
    std::string out;
    out.reserve(raw.size());
    for (unsigned char c : raw)
    {
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.' ||
            c == '@' || c == ':' || c == '~')
        {
            out.push_back(static_cast<char>(c));
        }
        else
        {
            out.push_back('%');
            out.push_back(hex[c >> 4]);
            out.push_back(hex[c & 0x0f]);
        }
    }
    return out;
}

EnrollOutcome EnrollClient::enroll(const std::string& enrollment_token,
                                   const std::string& edge_instance_id)
{
    EnrollOutcome outcome;
    if (enrollment_token.empty())
    {
        outcome.error = EnrollError::AUTH_REJECTED;
        outcome.message = "cloud.enroll_token 为空，无法注册（需人工发放 enrollment token）";
        return outcome;
    }

    json request;
    request["warehouse_id"] = m_warehouseId;
    request["edge_instance_id"] = edge_instance_id;
    request["display_name"] = m_cfg.display_name.empty() ? m_warehouseId : m_cfg.display_name;
    request["edge_version"] = m_cfg.edge_version;
    // Cloud 的 EdgeEnrollRequest.capabilities 是 Literal 枚举，只填这四项。
    request["capabilities"] = json::array({"traffic_gates", "charging", "power_mode", "map_sync"});

    HttpClient client(m_cfg.api_base);
    client.set_timeout(m_cfg.http_timeout_s, m_cfg.http_timeout_s);
    client.set_ca_cert_path(m_cfg.ca_file);
    client.set_verify_server(m_cfg.tls_enable);
    client.set_bearer_token(enrollment_token);
    const HttpResponseRet res = client.post(kEnrollPath, request.dump());

    outcome.http_status = res.status;
    outcome.error = classify(res.status, res.body);
    outcome.message = res.succeed ? "enroll ok" : (res.errMsg + " " + errorCode(res.body));
    if (!res.succeed) return outcome;

    const json root = parseOrNull(res.body);
    if (root.is_discarded() || !root.is_object())
    {
        outcome.error = EnrollError::FATAL;
        outcome.message = "enroll 响应不是合法 JSON";
        return outcome;
    }
    const json mqtt = (root.contains("mqtt") && root["mqtt"].is_object())
                          ? root["mqtt"] : json::object();
    auto& c = outcome.credentials;
    c.edge_instance_id = edge_instance_id;
    c.warehouse_id = m_warehouseId;
    c.mqtt_host = mqtt.value("host", "");
    c.mqtt_port = mqtt.value("port", 8883);
    c.mqtt_tls = mqtt.value("tls", true);
    c.mqtt_username = mqtt.value("username", "");
    c.mqtt_password = mqtt.value("password", "");
    c.keepalive_s = mqtt.value("keepalive_s", 30);
    c.edge_token = root.value("edge_token", "");
    c.edge_token_expires_at = root.value("edge_token_expires_at", "");
    c.lease_expires_at = root.value("lease_expires_at", "");
    c.topic_prefix = root.value("topic_prefix", "warehouse/" + m_warehouseId);
    if (!c.isValid())
    {
        outcome.error = EnrollError::FATAL;
        outcome.message = "enroll 响应缺少必要凭据字段";
        return outcome;
    }
    outcome.ok = true;
    outcome.error = EnrollError::NONE;
    return outcome;
}

EnrollOutcome EnrollClient::renew(const CloudCredentials& current)
{
    EnrollOutcome outcome;
    HttpClient client(m_cfg.api_base);
    client.set_timeout(m_cfg.http_timeout_s, m_cfg.http_timeout_s);
    client.set_ca_cert_path(m_cfg.ca_file);
    client.set_verify_server(m_cfg.tls_enable);
    client.set_bearer_token(current.edge_token);
    // Cloud 的 renew 不读请求体，用 {} 保持 JSON 语义。
    const HttpResponseRet res = client.post(kRenewPath, "{}");

    outcome.http_status = res.status;
    outcome.error = classify(res.status, res.body);
    outcome.message = res.succeed ? "renew ok" : (res.errMsg + " " + errorCode(res.body));
    if (!res.succeed) return outcome;

    const json root = parseOrNull(res.body);
    if (root.is_discarded() || !root.is_object())
    {
        outcome.error = EnrollError::FATAL;
        outcome.message = "renew 响应不是合法 JSON";
        return outcome;
    }
    const json mqtt = (root.contains("mqtt") && root["mqtt"].is_object())
                          ? root["mqtt"] : json::object();
    auto& c = outcome.credentials = current;
    c.mqtt_username = mqtt.value("username", "");
    c.mqtt_password = mqtt.value("password", "");
    c.edge_token = root.value("edge_token", "");
    c.edge_token_expires_at = root.value("edge_token_expires_at", "");
    c.lease_expires_at = root.value("lease_expires_at", "");
    if (!c.isValid())
    {
        outcome.error = EnrollError::FATAL;
        outcome.message = "renew 响应缺少必要凭据字段";
        return outcome;
    }
    outcome.ok = true;
    outcome.error = EnrollError::NONE;
    return outcome;
}

bool EnrollClient::pingReady()
{
    HttpClient client(m_cfg.api_base);
    client.set_timeout(m_cfg.http_timeout_s, m_cfg.http_timeout_s);
    client.set_ca_cert_path(m_cfg.ca_file);
    client.set_verify_server(m_cfg.tls_enable);
    const HttpResponseRet res = client.get(kReadyPath);
    return res.succeed;
}

HttpFileResult EnrollClient::uploadMap(const CloudCredentials& credentials,
                                       const std::string& zip_path,
                                       const std::string& sha256,
                                       const std::string& map_version,
                                       const std::string& built_at)
{
    HttpFileResult result;
    std::ifstream in(zip_path, std::ios::binary);
    if (!in)
    {
        result.message = "cannot open local map package";
        return result;
    }
    std::ostringstream buffer;
    buffer << in.rdbuf();
    const std::string bytes = buffer.str();
    if (bytes.empty())
    {
        result.message = "local map package is empty";
        return result;
    }

    std::vector<std::pair<std::string, std::string>> fields;
    fields.emplace_back("sha256", sha256);
    if (!map_version.empty()) fields.emplace_back("map_version", map_version);
    if (!built_at.empty()) fields.emplace_back("built_at", built_at);
    const std::string bound = boundary();
    const std::string body = multipart(bound, bytes, fields);

    HttpClient client(m_cfg.api_base);
    client.set_timeout(m_cfg.http_timeout_s, 60);  // 地图包较大，读超时放宽到 60 s
    client.set_ca_cert_path(m_cfg.ca_file);
    client.set_verify_server(m_cfg.tls_enable);
    client.set_bearer_token(credentials.edge_token);
    const HttpResponseRet res = client.post(
        kMapsPath, body, "multipart/form-data; boundary=" + bound);

    result.http_status = res.status;
    result.body = res.body;
    result.ok = res.succeed;
    result.message = res.succeed ? "map upload ok" : (res.errMsg + " " + errorCode(res.body));
    return result;
}

HttpFileResult EnrollClient::downloadMap(const CloudCredentials& credentials,
                                         const std::string& map_version)
{
    HttpClient client(m_cfg.api_base);
    client.set_timeout(m_cfg.http_timeout_s, 60);
    client.set_ca_cert_path(m_cfg.ca_file);
    client.set_verify_server(m_cfg.tls_enable);
    client.set_bearer_token(credentials.edge_token);
    const HttpResponseRet res = client.get(
        std::string(kMapsPath) + "/" + urlPathEncode(map_version));

    HttpFileResult result;
    result.http_status = res.status;
    result.body = res.body;  // zip 二进制，std::string 可安全承载 NUL
    result.ok = res.succeed && !res.body.empty();
    result.message = res.succeed ? "map download ok" : (res.errMsg + " " + errorCode(res.body));
    return result;
}

}  // namespace cloud
}  // namespace edge_server
