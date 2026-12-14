"""Create EMQX built-in authn/authz sources and the Cloud MQTT identity.

Run after EMQX is healthy. Requires requests-free stdlib urllib. Secrets come from env.
"""
import base64
import json
import os
import urllib.request

BASE = os.environ.get("EMQX_API_URL", "http://127.0.0.1:18083")
USER = os.environ.get("EMQX_ADMIN_USER", "admin")
PASSWORD = os.environ["EMQX_ADMIN_PASSWORD"]
CLOUD_USER = os.environ.get("CLOUD_MQTT_USERNAME", "cloud")
CLOUD_PASSWORD = os.environ["CLOUD_MQTT_PASSWORD"]


def call(method, path, payload=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    else:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    request = urllib.request.Request(BASE + "/api/v5" + path, method=method, headers=headers,
                                     data=json.dumps(payload).encode() if payload is not None else None)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return {}
        raise RuntimeError(f"EMQX {method} {path}: {exc.code} {exc.read().decode()}") from exc


token = call("POST", "/login", {"username": USER, "password": PASSWORD})["token"]
call("POST", "/authentication", {"mechanism": "password_based", "backend": "built_in_database",
                                  "password_hash_algorithm": {"name": "sha256"}}, token)
call("POST", "/authorization/sources", {"type": "built_in_database", "enable": True, "max_rules": 100}, token)
call("POST", "/authentication/password_based%3Abuilt_in_database/users",
     {"user_id": CLOUD_USER, "password": CLOUD_PASSWORD, "is_superuser": False}, token)
rules = [{"permission": "allow", "action": "subscribe", "topic": f"warehouse/+/{suffix}", "qos": [0, 1]}
         for suffix in ("register", "heartbeat", "robot/status", "task/status")]
rules += [{"permission": "allow", "action": "publish", "topic": f"warehouse/+/{suffix}", "qos": [1]}
          for suffix in ("task", "map/sync", "register/ack")]
rules.append({"permission": "deny", "action": "all", "topic": "#"})
call("PUT", f"/authorization/sources/built_in_database/rules/users/{CLOUD_USER}",
     {"username": CLOUD_USER, "rules": rules}, token)
print("EMQX authentication, authorization and Cloud account configured.")
