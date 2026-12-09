#pragma once
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>

#include <openssl/sha.h>

namespace edge_server
{
namespace cloud
{

inline std::string sha256Hex(const std::string& data)
{
    unsigned char digest[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(data.data()), data.size(), digest);
    std::ostringstream oss;
    oss << std::hex << std::nouppercase << std::setfill('0');
    for (unsigned char byte : digest) oss << std::setw(2) << static_cast<int>(byte);
    return oss.str();
}

// 地图包上限 50 MB，一次性读入内存计算 sha256 是可接受的；
// 校验失败返回空串，调用方必须把空串当作"不可用"，绝不能拿它去替换现用地图。
inline std::string sha256FileHex(const std::string& path)
{
    std::ifstream in(path, std::ios::binary);
    if (!in) return "";
    std::ostringstream buffer;
    buffer << in.rdbuf();
    if (in.bad()) return "";
    const std::string bytes = buffer.str();
    if (bytes.empty()) return "";
    return sha256Hex(bytes);
}

}  // namespace cloud
}  // namespace edge_server
