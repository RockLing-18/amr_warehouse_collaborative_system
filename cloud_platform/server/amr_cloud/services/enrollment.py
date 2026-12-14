from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta

import httpx
from argon2 import PasswordHasher
from sqlalchemy import select

from ..config import Settings
from ..db import Database, EdgeCredential, EnrollToken, Warehouse
from ..errors import CloudError
from ..timeutil import iso, parse_time, utcnow
from .views import warehouse_view

ph = PasswordHasher()
log = logging.getLogger("amr_cloud")


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def verify_secret(value: str, digest: str) -> bool:
    return secrets.compare_digest(hash_secret(value), digest)


class EnrollmentService:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.http = httpx.AsyncClient(timeout=10)

    async def close(self):
        await self.http.aclose()

    def create_token(self, wid: str, label: str = "bootstrap", days: int = 30) -> str:
        token = secrets.token_urlsafe(32)
        with self.db.session() as session:
            session.add(EnrollToken(token_hash=hash_secret(token), warehouse_id=wid, label=label,
                                    expires_at=iso(utcnow() + timedelta(days=days)), created_at=iso()))
            session.commit()
        return token

    async def enroll(self, bearer: str, request) -> dict:
        if not bearer:
            raise CloudError(401, "ENROLL_TOKEN_INVALID", "缺少 enrollment token")
        with self.db.session() as session:
            token = session.get(EnrollToken, hash_secret(bearer))
            now = utcnow()
            if not token or token.revoked_at or token.expires_at < iso(now):
                raise CloudError(401, "ENROLL_TOKEN_INVALID", "enrollment token 无效或已过期")
            if token.warehouse_id != request.warehouse_id:
                raise CloudError(401, "ENROLL_TOKEN_INVALID", "enrollment token 与仓库不匹配")
            row = session.get(Warehouse, request.warehouse_id)
            if row and row.edge_instance_id not in ("", request.edge_instance_id) and row.status == "online":
                from .views import warehouse_view
                if warehouse_view(row, session, self.settings)["status"] == "online":
                    raise CloudError(409, "WAREHOUSE_OCCUPIED", "仓库已被另一个在线实例占用")
            credential = await self._issue(session, request)
            token.used_at = token.used_at or iso(now)
            if not row:
                row = Warehouse(warehouse_id=request.warehouse_id, registered_at=iso(), updated_at=iso())
                session.add(row)
            row.edge_instance_id = request.edge_instance_id
            row.display_name = request.display_name or request.warehouse_id
            row.edge_version = request.edge_version
            row.capabilities = str(request.capabilities).replace("'", '"')
            row.mqtt_topic_prefix = f"warehouse/{request.warehouse_id}"
            session.commit()
        # Plaintext credentials never enter logs or the database.
        return credential

    async def _issue(self, session, request) -> dict:
        username = f"wh_{secrets.token_hex(8)}"
        password, edge_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = utcnow() + timedelta(days=self.settings.mqtt_lease_days)
        session.add(EdgeCredential(warehouse_id=request.warehouse_id, edge_instance_id=request.edge_instance_id,
                                   mqtt_username=username, password_hash=ph.hash(password), token_hash=hash_secret(edge_token),
                                   lease_expires_at=iso(expires), created_at=iso()))
        await self._provision_broker(username, password, request.warehouse_id)
        return {"schema": "v3.edge.enroll.1",
                "mqtt": {"host": self.settings.public_mqtt_host, "port": self.settings.mqtt_port,
                         "protocol": "mqttv5", "tls": self.settings.mqtt_tls, "username": username,
                         "password": password, "keepalive_s": 30, "clean_start": False},
                "edge_token": edge_token, "edge_token_expires_at": iso(expires),
                "topic_prefix": f"warehouse/{request.warehouse_id}", "lease_expires_at": iso(expires)}

    async def _provision_broker(self, username: str, password: str, wid: str) -> None:
        """Provision one Edge identity and deny-all fallback via EMQX HTTP API.

        If not configured, fail closed: issuing unusable credentials would make onboarding
        look successful while CONNECT silently fails later.
        """
        if not self.settings.emqx_api_url:
            raise CloudError(503, "INTERNAL", "未配置 EMQX 管理接口，无法安全发放一机一密凭据")
        base = self.settings.emqx_api_url.rstrip("/")
        async with httpx.AsyncClient(timeout=10) as client:
            login = await client.post(f"{base}/api/v5/login", json={
                "username": self.settings.emqx_api_user, "password": self.settings.emqx_api_password})
            login.raise_for_status()
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            response = await client.post(f"{base}/api/v5/authentication", json={
                "mechanism": "password_based", "backend": "built_in_database",
                "password_hash_algorithm": {"name": "sha256"}}, headers=headers)
            if response.status_code not in (201, 409):
                response.raise_for_status()
            response = await client.post(f"{base}/api/v5/authentication/password_based%3Abuilt_in_database/users",
                                         json={"user_id": username, "password": password, "is_superuser": False}, headers=headers)
            response.raise_for_status()
            # ACL rules below require a built_in_database authorization source.
            # Bootstrap may not have run on a reused broker; create it idempotently.
            response = await client.get(f"{base}/api/v5/authorization/sources", headers=headers)
            response.raise_for_status()
            payload = response.json()
            sources = payload.get("sources", []) if isinstance(payload, dict) else payload
            if not any(s.get("type") == "built_in_database" for s in sources):
                response = await client.post(f"{base}/api/v5/authorization/sources",
                                             json={"type": "built_in_database", "enable": True, "max_rules": 1000},
                                             headers=headers)
                if response.status_code not in (200, 201, 409):
                    response.raise_for_status()
            rules = [{"permission": "allow", "action": "publish", "topic": f"warehouse/{wid}/#", "qos": [0, 1], "retain": "all"},
                     {"permission": "allow", "action": "subscribe", "topic": f"warehouse/{wid}/task", "qos": [1]},
                     {"permission": "allow", "action": "subscribe", "topic": f"warehouse/{wid}/map/sync", "qos": [1]},
                     {"permission": "allow", "action": "subscribe", "topic": f"warehouse/{wid}/register/ack", "qos": [1]},
                     {"permission": "deny", "action": "all", "topic": "#"}]
            response = await client.put(f"{base}/api/v5/authorization/sources/built_in_database/rules/users/{username}",
                                        json={"username": username, "rules": rules}, headers=headers)
            response.raise_for_status()

    async def expire_previous_credentials(self) -> None:
        if not self.settings.emqx_api_url:
            return
        with self.db.session() as session:
            rows = session.scalars(select(EdgeCredential).where(
                EdgeCredential.previous_username.is_not(None),
                EdgeCredential.previous_password_valid_until < iso())).all()
            if not rows:
                return
        async with httpx.AsyncClient(timeout=10) as client:
            base = self.settings.emqx_api_url.rstrip("/")
            login = await client.post(f"{base}/api/v5/login", json={
                "username": self.settings.emqx_api_user, "password": self.settings.emqx_api_password})
            login.raise_for_status()
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            for row in rows:
                try:
                    response = await client.delete(
                        f"{base}/api/v5/authentication/password_based%3Abuilt_in_database/users/{row.previous_username}",
                        headers=headers)
                    if response.status_code not in (404,):
                        response.raise_for_status()
                except httpx.HTTPError:
                    log.exception("failed to expire previous MQTT credential for %s", row.warehouse_id)
                    continue
                with self.db.session() as session:
                    current = session.get(EdgeCredential, row.id)
                    if current:
                        current.previous_username = None
                        current.previous_password_hash = None
                        current.previous_password_valid_until = None
                        session.commit()

    def authenticate_edge(self, bearer: str) -> str:
        if not bearer:
            raise CloudError(401, "EDGE_TOKEN_INVALID", "缺少 edge_token")
        with self.db.session() as session:
            row = session.scalar(select(EdgeCredential).where(EdgeCredential.token_hash == hash_secret(bearer)))
            now = iso()
            if not row or row.revoked_at or row.lease_expires_at < now:
                raise CloudError(401, "EDGE_TOKEN_INVALID", "edge_token 无效或已过期")
            return row.warehouse_id

    async def renew(self, bearer: str) -> dict:
        wid = self.authenticate_edge(bearer)
        with self.db.session() as session:
            row = session.scalar(select(EdgeCredential).where(EdgeCredential.token_hash == hash_secret(bearer)))
            username, password, token = f"wh_{secrets.token_hex(8)}", secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            previous_until = iso(utcnow() + timedelta(hours=24))
            expires = utcnow() + timedelta(days=self.settings.mqtt_lease_days)
            await self._provision_broker(username, password, wid)
            row.previous_username, row.previous_password_hash = row.mqtt_username, row.password_hash
            row.previous_password_valid_until, row.mqtt_username = previous_until, username
            row.password_hash, row.token_hash, row.lease_expires_at = ph.hash(password), hash_secret(token), iso(expires)
            session.commit()
            return {"mqtt": {"username": username, "password": password, "previous_password_valid_until": previous_until},
                    "edge_token": token, "edge_token_expires_at": iso(expires), "lease_expires_at": iso(expires)}
