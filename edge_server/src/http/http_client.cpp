#include "http/http_client.h"
#include "httplib/httplib.h"
#include <memory>
#include <stdexcept>
#include "utils/LogDefine.h"

namespace
{
// 允许调用方把 base_url 写成 "https://host/" 或 "https://host/api"，统一去掉尾部斜杠，
// 避免拼出 "//api/v1/..." 这种路径。
std::string trimTrailingSlash(std::string s)
{
	while(!s.empty() && s.back() == '/')
		s.pop_back();
	return s;
}
}

HttpClient::HttpClient(const std::string& host, int port)
	: m_base_url("http://" + host + ":" + std::to_string(port))
{}

HttpClient::HttpClient(const std::string& base_url)
	: m_base_url(trimTrailingSlash(base_url))
{}

void HttpClient::set_timeout(int connect_sec, int read_sec)
{
	m_connect_timeout = connect_sec > 0 ? connect_sec : 10;
	m_read_timeout = read_sec > 0 ? read_sec : 30;
}

void HttpClient::set_ca_cert_path(const std::string& ca_file)
{
	m_ca_file = ca_file;
}

void HttpClient::set_verify_server(bool verify)
{
	m_verify_server = verify;
}

void HttpClient::set_bearer_token(const std::string& token)
{
	m_bearer_token = token;
}

HttpResponseRet HttpClient::get(const std::string& path)
{
	return request("GET", path, "");
}

HttpResponseRet HttpClient::post(const std::string& path, const std::string& body, const std::string& content_type)
{
	return request("POST", path, body, content_type);
}

HttpResponseRet HttpClient::put(const std::string& path, const std::string& body, const std::string& content_type)
{
	return request("PUT", path, body, content_type);
}

HttpResponseRet HttpClient::del(const std::string& path)
{
	return request("DELETE", path, "");
}

HttpResponseRet HttpClient::request(const std::string& method,
	const std::string& path,
	const std::string& body,
	const std::string& content_type)
{
	// 单参构造：由 scheme 决定走 TLS 还是明文。
	// 不能写成 Client(host, port)——那个重载强制使用明文 ClientImpl，即使 port=443 也不加密。
	httplib::Client cli(m_base_url);

	cli.set_connection_timeout(m_connect_timeout, 0);
	cli.set_read_timeout(m_read_timeout, 0);
	cli.set_write_timeout(m_read_timeout, 0);

#ifdef CPPHTTPLIB_OPENSSL_SUPPORT
	cli.enable_server_certificate_verification(m_verify_server);
	// 自签 / 私有 CA 时由调用方给出 bundle；为空则用系统 CA（公网 Let's Encrypt 走这条）。
	if(!m_ca_file.empty())
	{
		cli.set_ca_cert_path(m_ca_file);
	}
#endif

	httplib::Headers headers;
	if(!m_bearer_token.empty())
	{
		headers.emplace("Authorization", "Bearer " + m_bearer_token);
	}

	LOG_DEBUG("request {}, base:{}, path:{}", method, m_base_url, path);

	httplib::Result res;

	if (method == "GET")
	{
		res = cli.Get(path.c_str(), headers);
	}
	else if (method == "POST")
	{
		res = cli.Post(path.c_str(), headers, body, content_type.c_str());
	}
	else if (method == "PUT")
	{
		res = cli.Put(path.c_str(), headers, body, content_type.c_str());
	}
	else if (method == "DELETE")
	{
		res = cli.Delete(path.c_str(), headers);
	}

	HttpResponseRet resRet;

	if (res)
	{
		resRet.status = res->status;
		// 4xx/5xx 也保留响应体：enroll 被拒时靠 error_code 区分「token 失效」与「仓库已被占用」。
		resRet.body = std::move(res->body);

		if (res->status >= 200 && res->status < 300)
		{
			resRet.succeed = true;
		}
		else
		{
			resRet.succeed = false;
			resRet.errMsg = "HTTP Error " + std::to_string(res->status) + ": " + res->reason;
		}
	}
	else
	{
		auto err = res.error();
		resRet.succeed = false;
		resRet.errMsg = "Request failed: " + std::string(httplib::to_string(err));
	}

	return resRet;
}
