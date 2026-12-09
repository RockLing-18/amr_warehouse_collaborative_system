#pragma once
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <string>

namespace edge_server
{
namespace cloud
{

// 与 Cloud server 的 timeutil.iso() 逐字节对齐：UTC + 6 位微秒 + 字面 Z。
// 这不是为了好看：Cloud 侧用 `timestamp < task.updated_at` 做字符串比较来丢弃乱序消息，
// 只有两边格式完全一致时，字典序才等价于时间序。
inline std::tm utcTm(std::time_t t)
{
    std::tm out{};
#if defined(_WIN32)
    gmtime_s(&out, &t);
#else
    gmtime_r(&t, &out);
#endif
    return out;
}

inline std::string utcIso(std::chrono::system_clock::time_point tp)
{
    const auto total_us =
        std::chrono::duration_cast<std::chrono::microseconds>(tp.time_since_epoch()).count();
    std::time_t sec = static_cast<std::time_t>(total_us / 1000000);
    std::int64_t micros = total_us % 1000000;
    if (micros < 0) micros += 1000000;
    const std::tm tm = utcTm(sec);
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%06lldZ",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                  tm.tm_hour, tm.tm_min, tm.tm_sec,
                  static_cast<long long>(micros));
    return std::string(buf);
}

inline std::string utcIsoNow()
{
    return utcIso(std::chrono::system_clock::now());
}

// AMR 上报的 timestamp 只有秒精度，补足微秒 0 后与 Cloud 格式一致。
inline std::string utcIsoFromSeconds(std::int64_t epoch_seconds)
{
    return utcIso(std::chrono::system_clock::time_point{} + std::chrono::seconds(epoch_seconds));
}

inline std::int64_t nowSeconds()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

// 解析 "YYYY-MM-DDTHH:MM:SS[.ffffff]Z" 为 epoch 秒；解析失败返回 0。
// 只用于计算 lease 剩余天数，不参与消息判等。
inline std::int64_t isoToEpochSeconds(const std::string& s)
{
    int year = 0, month = 0, day = 0, hour = 0, minute = 0, second = 0;
    long micros = 0;
    if (std::sscanf(s.c_str(), "%d-%d-%dT%d:%d:%d.%ldZ",
                    &year, &month, &day, &hour, &minute, &second, &micros) < 6 &&
        std::sscanf(s.c_str(), "%d-%d-%dT%d:%d:%dZ",
                    &year, &month, &day, &hour, &minute, &second) < 6)
    {
        return 0;
    }
    std::tm tm{};
    tm.tm_year = year - 1900;
    tm.tm_mon = month - 1;
    tm.tm_mday = day;
    tm.tm_hour = hour;
    tm.tm_min = minute;
    tm.tm_sec = second;
#if defined(_WIN32)
    return static_cast<std::int64_t>(_mkgmtime(&tm));
#else
    return static_cast<std::int64_t>(timegm(&tm));
#endif
}

}  // namespace cloud
}  // namespace edge_server
