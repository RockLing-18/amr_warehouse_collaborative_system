#include "cloud/credential_store.h"

#include <filesystem>
#include <fstream>
#include <iomanip>
#include <random>
#include <sstream>
#include <system_error>

#include "nlohmann/json.hpp"

namespace fs = std::filesystem;
using json = nlohmann::json;

namespace edge_server
{
namespace cloud
{

namespace
{
void toJson(json& root, const CloudCredentials& c)
{
    root["schema"] = "v3.edge.credentials.1";
    root["edge_instance_id"] = c.edge_instance_id;
    root["warehouse_id"] = c.warehouse_id;
    root["mqtt_host"] = c.mqtt_host;
    root["mqtt_port"] = c.mqtt_port;
    root["mqtt_tls"] = c.mqtt_tls;
    root["mqtt_username"] = c.mqtt_username;
    root["mqtt_password"] = c.mqtt_password;
    root["keepalive_s"] = c.keepalive_s;
    root["edge_token"] = c.edge_token;
    root["edge_token_expires_at"] = c.edge_token_expires_at;
    root["lease_expires_at"] = c.lease_expires_at;
    root["topic_prefix"] = c.topic_prefix;
}

void fromJson(const json& root, CloudCredentials& c)
{
    c = CloudCredentials{};
    c.edge_instance_id = root.value("edge_instance_id", "");
    c.warehouse_id = root.value("warehouse_id", "");
    c.mqtt_host = root.value("mqtt_host", "");
    c.mqtt_port = root.value("mqtt_port", 8883);
    c.mqtt_tls = root.value("mqtt_tls", true);
    c.mqtt_username = root.value("mqtt_username", "");
    c.mqtt_password = root.value("mqtt_password", "");
    c.keepalive_s = root.value("keepalive_s", 30);
    c.edge_token = root.value("edge_token", "");
    c.edge_token_expires_at = root.value("edge_token_expires_at", "");
    c.lease_expires_at = root.value("lease_expires_at", "");
    c.topic_prefix = root.value("topic_prefix", "");
}

// 先写同目录临时文件再 rename，避免进程被 kill 时留下半个 JSON。
void hardenPermissions(const fs::path& path)
{
    std::error_code ec;
    fs::permissions(path, fs::perms::owner_read | fs::perms::owner_write,
                    fs::perm_options::replace, ec);
    // Windows 上 ACL 模型不同，permissions 可能失败；不视为致命错误。
}
}  // namespace

CredentialStore::CredentialStore(std::string path) : m_path(std::move(path)) {}

std::string CredentialStore::generateInstanceId()
{
    std::random_device rd;
    std::mt19937_64 gen((static_cast<std::uint64_t>(rd()) << 32) | rd());
    std::ostringstream oss;
    oss << std::hex << std::nouppercase << std::setfill('0');
    for (int i = 0; i < 8; ++i) oss << std::setw(4) << (gen() & 0xffff);
    const std::string hex = oss.str();  // 固定 32 个字符
    // 32 hex -> 8-4-4-4-12，长度 36，满足 Cloud 的 max_length=64。
    return hex.substr(0, 8) + "-" + hex.substr(8, 4) + "-" + hex.substr(12, 4) + "-" +
           hex.substr(16, 4) + "-" + hex.substr(20, 12);
}

bool CredentialStore::load(CloudCredentials& out)
{
    m_lastError.clear();
    try
    {
        if (!fs::exists(m_path)) return false;
        std::ifstream in(m_path, std::ios::binary);
        if (!in) { m_lastError = "cannot open credential file"; return false; }
        const json root = json::parse(in, nullptr, false);
        if (root.is_discarded() || !root.is_object())
        {
            m_lastError = "credential file is not a JSON object";
            return false;
        }
        fromJson(root, out);
        return true;
    }
    catch (const std::exception& e)
    {
        m_lastError = e.what();
        return false;
    }
}

bool CredentialStore::save(const CloudCredentials& credentials)
{
    m_lastError.clear();
    try
    {
        const fs::path path(m_path);
        if (path.has_parent_path()) fs::create_directories(path.parent_path());
        const fs::path tmp = path.string() + ".tmp";
        json root;
        toJson(root, credentials);
        {
            std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
            if (!out) { m_lastError = "cannot write credential temp file"; return false; }
            out << root.dump(2);
        }
        hardenPermissions(tmp);
        std::error_code ec;
        fs::rename(tmp, path, ec);
        if (ec)
        {
            // Windows 上 rename 到已存在文件会失败，先删再移。
            fs::remove(path, ec);
            ec.clear();
            fs::rename(tmp, path, ec);
        }
        if (ec) { m_lastError = ec.message(); return false; }
        hardenPermissions(path);
        return true;
    }
    catch (const std::exception& e)
    {
        m_lastError = e.what();
        return false;
    }
}

std::string CredentialStore::ensureInstanceId()
{
    CloudCredentials existing;
    if (load(existing) && !existing.edge_instance_id.empty())
    {
        return existing.edge_instance_id;
    }
    const std::string instance = generateInstanceId();
    existing.edge_instance_id = instance;
    if (!save(existing)) m_lastError = "failed to persist edge_instance_id: " + m_lastError;
    return instance;
}

bool CredentialStore::clearCredentials()
{
    CloudCredentials existing;
    if (!load(existing)) existing = CloudCredentials{};
    const std::string instance = existing.edge_instance_id.empty()
                                     ? generateInstanceId() : existing.edge_instance_id;
    const std::string warehouse = existing.warehouse_id;
    CloudCredentials cleared;
    cleared.edge_instance_id = instance;
    cleared.warehouse_id = warehouse;
    return save(cleared);
}

}  // namespace cloud
}  // namespace edge_server
