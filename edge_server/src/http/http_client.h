#pragma once
#include <string>

struct HttpResponseRet
{
	bool succeed = false;   // 2xx 为 true
	int status = 0;         // HTTP 状态码；网络层失败（连不上/超时）时为 0
	std::string body;       // 4xx/5xx 也带响应体：enroll 的 401 需要读 error_code
	std::string errMsg;     // succeed=false 时的说明
};

// 轻量 HTTP/HTTPS 客户端，底层是 third_party 里的 cpp-httplib。
//
// HTTPS 能力由 CMake 的 CPPHTTPLIB_OPENSSL_SUPPORT 宏统一开启：
// 该宏**不能**写在本文件或任何 .cpp 里——httplib.h 被 http_client.cpp 与
// http_server.cpp 同时包含，只在一处 #define 会让同一个头文件在两次编译中
// 看到不同配置（ODR 违规，链接能过但行为不可预期）。
//
// 用法：
//   HttpClient c("https://cloud.example.com");   // scheme 决定是否走 TLS
//   c.set_bearer_token(edge_token);
//   auto r = c.post("/api/v1/edge/enroll/renew", body);
class HttpClient
{
public:
	// 明文 HTTP：host + port（内部拼成 http://host:port）。
	// port 不设默认值：否则 HttpClient("x") 会与下面的 base_url 构造形成重载歧义。
	HttpClient(const std::string& host, int port);

	// 带 scheme 的完整地址，例如 "https://cloud.example.com" 或 "http://127.0.0.1:8080"
	explicit HttpClient(const std::string& base_url);

	// 连接超时与读写超时（秒）。地图包下载可能较大，读超时默认给到 30 s。
	void set_timeout(int connect_sec, int read_sec);
	// 自签证书或私有 CA 时指定 bundle 路径；留空则用系统 CA。
	void set_ca_cert_path(const std::string& ca_file);
	// 是否校验服务端证书（默认 true）。仅本机自签调试可设 false，
	// 它不改变 scheme：api_base 是 https 时仍然是加密连接。
	void set_verify_server(bool verify);
	// 之后所有请求自动带 Authorization: Bearer <token>。
	void set_bearer_token(const std::string& token);

	// GET
	HttpResponseRet get(const std::string& path);

	// POST
	HttpResponseRet post(const std::string& path, const std::string& body, const std::string& content_type = "application/json");

	// PUT
	HttpResponseRet put(const std::string& path, const std::string& body, const std::string& content_type = "application/json");

	// DELETE
	HttpResponseRet del(const std::string& path);

private:
	HttpResponseRet request(const std::string& method, const std::string& path,
		const std::string& body,
		const std::string& content_type = "application/json");

private:
	std::string m_base_url;
	int m_connect_timeout{10};
	int m_read_timeout{30};
	std::string m_ca_file;
	bool m_verify_server{true};
	std::string m_bearer_token;
};
