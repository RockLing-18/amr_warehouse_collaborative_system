from __future__ import annotations

import secrets
from dataclasses import dataclass

from fastapi import Cookie, Header, Request

from ..db import Database, Session, ShareToken
from ..errors import CloudError
from ..services.enrollment import ph, verify_secret
from ..timeutil import iso, utcnow


@dataclass
class Principal:
    role: str = "operator"
    warehouse_scope: str | None = None
    csrf_token: str = ""
    session_id: str | None = None
    share_token: str | None = None


def session_principal(request: Request) -> Principal | None:
    value = request.cookies.get("session")
    if not value:
        return None
    with request.app.state.db.session() as db:
        row = db.get(Session, value)
        if not row or row.expires_at < iso():
            return None
        row.last_seen_at = iso()
        db.commit()
        return Principal(row.role, row.warehouse_scope, row.csrf_token, row.session_id)


def require_principal(request: Request) -> Principal:
    principal = session_principal(request)
    if not principal:
        raise CloudError(401, "UNAUTHORIZED", "未登录或会话已过期")
    return principal


def require_operator(request: Request) -> Principal:
    principal = require_principal(request)
    csrf = request.headers.get("X-CSRF-Token", "")
    if principal.role != "operator":
        raise CloudError(403, "FORBIDDEN", "只读链接不能执行写操作")
    if not principal.csrf_token or not secrets.compare_digest(csrf, principal.csrf_token):
        raise CloudError(403, "FORBIDDEN", "CSRF 校验失败")
    return principal


def scoped_warehouse(principal: Principal, wid: str) -> None:
    if principal.warehouse_scope and principal.warehouse_scope != wid:
        raise CloudError(403, "FORBIDDEN", "无权访问其他仓库")


def activate_share(request: Request, token: str) -> Principal:
    with request.app.state.db.session() as db:
        row = db.get(ShareToken, token)
        if not row or row.revoked or (row.expires_at and row.expires_at < iso()):
            raise CloudError(401, "UNAUTHORIZED", "只读链接无效或已过期")
        csrf = secrets.token_urlsafe(32)
        db.add(Session(session_id=secrets.token_urlsafe(32), csrf_token=csrf, role="viewer",
                       warehouse_scope=row.warehouse_id, created_at=iso(), expires_at=iso(utcnow().replace(hour=23, minute=59, second=59)),
                       last_seen_at=iso()))
        db.commit()
        return Principal("viewer", row.warehouse_id, csrf)
