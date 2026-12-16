from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path

from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from .. import topics
from ..db import Alert, Database, MapVersion, RobotSnapshot, Session, Task, Warehouse
from ..errors import CloudError
from ..schemas import CancelRequest, EdgeEnrollRequest, LoginRequest, ShareRequest, TaskCreateRequest
from ..services.enrollment import ph, verify_secret
from ..services.maps import MapStore
from ..services.tasks import TaskService
from ..services.views import active_map, robot_view, task_view, warehouse_view
from ..timeutil import iso, utcnow
from .deps import activate_share, require_operator, require_principal, scoped_warehouse, session_principal

router = APIRouter()
login_failures: dict[str, deque[float]] = defaultdict(deque)


def db(request: Request) -> Database:
    return request.app.state.db


def runtime(request: Request):
    return request.app.state.runtime


def warehouse(request: Request, warehouse_id: str):
    with db(request).session() as session:
        row = session.get(Warehouse, warehouse_id)
        if not row:
            raise CloudError(404, "WAREHOUSE_NOT_FOUND", "仓库不存在")
        return row


@router.post("/api/v1/auth/login")
async def login(request: Request, body: LoginRequest, response: Response):
    settings = request.app.state.settings
    now = time.monotonic()
    failures = login_failures[body.username]
    while failures and now - failures[0] > 300:
        failures.popleft()
    if len(failures) >= 5:
        raise CloudError(429, "TOO_MANY_ATTEMPTS", "登录失败次数过多，请 5 分钟后重试")
    if body.username != settings.admin_username or not settings.admin_password_hash:
        raise CloudError(401, "INVALID_CREDENTIALS", "用户名或口令错误")
    try:
        valid = ph.verify(settings.admin_password_hash, body.password)
    except Exception:
        valid = False
    if not valid:
        failures.append(now)
        raise CloudError(401, "INVALID_CREDENTIALS", "用户名或口令错误")
    failures.clear()
    session_id, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(hours=settings.session_ttl_hours)
    with db(request).session() as session:
        session.add(Session(session_id=session_id, csrf_token=csrf, role="operator",
                            created_at=iso(), expires_at=iso(expires), last_seen_at=iso()))
        session.commit()
    response.set_cookie("session", session_id, httponly=True, secure=settings.secure_cookies,
                        samesite="lax", path="/", max_age=settings.session_ttl_hours * 3600)
    return {"authenticated": True, "role": "operator", "warehouse_scope": None,
            "csrf_token": csrf, "expires_at": iso(expires)}


@router.post("/api/v1/auth/logout", status_code=204)
async def logout(request: Request, response: Response):
    principal = require_principal(request)
    if principal.session_id:
        with db(request).session() as session:
            row = session.get(Session, principal.session_id)
            if row: session.delete(row)
            session.commit()
    response.delete_cookie("session", path="/", secure=request.app.state.settings.secure_cookies, httponly=True, samesite="lax")
    return Response(status_code=204)


@router.get("/api/v1/auth/session")
async def current_session(request: Request):
    principal = require_principal(request)
    with db(request).session() as session:
        row = session.get(Session, principal.session_id)
        expires = row.expires_at if row else None
    return {"authenticated": True, "role": principal.role, "warehouse_scope": principal.warehouse_scope,
            "csrf_token": principal.csrf_token, "expires_at": expires}


@router.post("/api/v1/auth/share")
async def share(request: Request, body: ShareRequest, principal=Depends(require_operator)):
    from ..db import ShareToken
    warehouse(request, body.warehouse_id)
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(hours=body.ttl_hours)
    with db(request).session() as session:
        session.add(ShareToken(token=token, warehouse_id=body.warehouse_id, expires_at=iso(expires), created_at=iso()))
        session.commit()
    return {"token": token, "url": f"/s/{token}", "warehouse_id": body.warehouse_id, "expires_at": iso(expires)}


@router.get("/s/{token}")
async def share_page(token: str, request: Request):
    principal = activate_share(request, token)
    index = request.app.state.settings.web_dist / "index.html"
    if not index.exists():
        raise CloudError(404, "NOT_FOUND", "Web 静态文件未构建")
    response = FileResponse(index)
    response.set_cookie("session", principal.session_id, httponly=True,
                        secure=request.app.state.settings.secure_cookies, samesite="lax", path="/")
    return response


@router.get("/api/v1/warehouses")
async def warehouses(request: Request, principal=Depends(require_principal)):
    with db(request).session() as session:
        rows = session.scalars(select(Warehouse).order_by(Warehouse.warehouse_id)).all()
        rows = [r for r in rows if not principal.warehouse_scope or r.warehouse_id == principal.warehouse_scope]
        return {"warehouses": [warehouse_view(r, session, request.app.state.settings) for r in rows], "server_time": iso()}


@router.get("/api/v1/warehouses/{warehouse_id}/snapshot")
async def snapshot(request: Request, warehouse_id: str, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    result = __import__("amr_cloud.services.views", fromlist=["snapshot"]).snapshot(db(request), request.app.state.settings, warehouse_id)
    if not result:
        raise CloudError(404, "WAREHOUSE_NOT_FOUND", "仓库不存在")
    return result


@router.get("/api/v1/warehouses/{warehouse_id}/robots")
async def robots(request: Request, warehouse_id: str, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    with db(request).session() as session:
        rows = session.scalars(select(RobotSnapshot).where(RobotSnapshot.warehouse_id == warehouse_id).order_by(RobotSnapshot.robot_id)).all()
        return {"robots": [robot_view(r, request.app.state.settings) for r in rows], "server_time": iso()}


@router.get("/api/v1/warehouses/{warehouse_id}/robots/{robot_id}/trajectory")
async def trajectory(request: Request, warehouse_id: str, robot_id: str, minutes: int = Query(5, ge=1, le=60),
                     principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    points = runtime(request).trajectories.get((warehouse_id, robot_id), [])
    from ..timeutil import parse_time
    cutoff = utcnow() - timedelta(minutes=minutes)
    filtered = [p for p in points if (parse_time(p["t"]) or cutoff) >= cutoff]
    if not points:
        raise CloudError(404, "NOT_FOUND", "AMR 不存在或暂无轨迹")
    return {"robot_id": robot_id, "minutes": minutes, "points": filtered}


@router.get("/api/v1/warehouses/{warehouse_id}/tasks")
async def tasks(request: Request, warehouse_id: str, state: str | None = None, limit: int = Query(50, ge=1, le=200),
                cursor: str | None = None, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    query = select(Task).where(Task.warehouse_id == warehouse_id)
    if state:
        allowed = {"PENDING", "ACCEPTED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}
        states = set(state.split(","))
        if not states <= allowed:
            raise CloudError(422, "VALIDATION_ERROR", "任务状态筛选值无效")
        query = query.where(Task.state.in_(states))
    if cursor:
        try:
            created, task_id = cursor.split("|", 1)
        except ValueError as exc:
            raise CloudError(422, "VALIDATION_ERROR", "cursor 无效") from exc
        query = query.where((Task.created_at < created) | ((Task.created_at == created) & (Task.task_id < task_id)))
    query = query.order_by(Task.created_at.desc(), Task.task_id.desc()).limit(limit + 1)
    with db(request).session() as session:
        rows = session.scalars(query).all()
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = f"{rows[-1].created_at}|{rows[-1].task_id}" if has_more and rows else None
        return {"tasks": [task_view(r) for r in rows], "next_cursor": next_cursor}


@router.get("/api/v1/warehouses/{warehouse_id}/tasks/{task_id}")
async def task_detail(request: Request, warehouse_id: str, task_id: str, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    with db(request).session() as session:
        row = session.get(Task, task_id)
        if not row or row.warehouse_id != warehouse_id:
            raise CloudError(404, "NOT_FOUND", "任务不存在")
        return task_view(row)


@router.post("/api/v1/warehouses/{warehouse_id}/tasks", status_code=201)
async def create_task(request: Request, warehouse_id: str, body: TaskCreateRequest,
                      idempotency_key: str | None = Header(None), principal=Depends(require_operator)):
    scoped_warehouse(principal, warehouse_id)
    request_id = str(uuid.uuid4())
    if idempotency_key:
        body.client_request_id = idempotency_key
    service = TaskService(db(request), runtime(request))
    view, duplicate = service.create(warehouse_id, body, request_id)
    command = view.pop("_command", None)
    if not duplicate and command:
        await service.publish_created(command)
    if not duplicate:
        await runtime(request).hub.broadcast("task_update", {"warehouse_id": warehouse_id, "task": view}, warehouse_id)
    return JSONResponse(status_code=200 if duplicate else 201, content=view)


@router.post("/api/v1/warehouses/{warehouse_id}/tasks/{task_id}/cancel", status_code=202)
async def cancel_task(request: Request, warehouse_id: str, task_id: str, body: CancelRequest | None = None,
                      principal=Depends(require_operator)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    view, command = TaskService(db(request), runtime(request)).cancel(warehouse_id, task_id, body.reason if body else "", str(uuid.uuid4()))
    properties = Properties(PacketTypes.PUBLISH)
    properties.MessageExpiryInterval = 600
    await runtime(request).mqtt.publish(topics.task(warehouse_id), command, properties=properties)
    await runtime(request).hub.broadcast("task_update", {"warehouse_id": warehouse_id, "task": view}, warehouse_id)
    return view


@router.get("/api/v1/warehouses/{warehouse_id}/map")
async def map_meta(request: Request, warehouse_id: str, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    return MapStore(db(request), request.app.state.settings).metadata(warehouse_id)


@router.get("/api/v1/warehouses/{warehouse_id}/map/image.png")
async def map_image(request: Request, warehouse_id: str, if_none_match: str | None = Header(None), principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    result = MapStore(db(request), request.app.state.settings).image(warehouse_id, if_none_match)
    if result is None:
        return Response(status_code=304, headers={"ETag": if_none_match})
    data, sha = result
    return Response(content=data, media_type="image/png", headers={"ETag": f'"{sha}"', "Cache-Control": "private, max-age=31536000, immutable"})


@router.post("/api/v1/warehouses/{warehouse_id}/map", status_code=202)
async def upload_map(request: Request, warehouse_id: str, file: UploadFile = File(...),
                     map_version: str | None = Form(None), built_at: str | None = Form(None), notes: str = Form("", max_length=200),
                     principal=Depends(require_operator)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    data = await file.read(request.app.state.settings.map_max_mb * 1024 * 1024 + 1)
    result, duplicate = MapStore(db(request), request.app.state.settings).store(warehouse_id, data, source="web_upload",
                                                                               map_version=map_version, built_at=built_at, notes=notes)
    if not duplicate:
        await notify_map(request, warehouse_id, result)
    return result


@router.get("/api/v1/warehouses/{warehouse_id}/map/versions")
async def map_versions(request: Request, warehouse_id: str, principal=Depends(require_principal)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    return {"versions": MapStore(db(request), request.app.state.settings).versions(warehouse_id)}


@router.post("/api/v1/warehouses/{warehouse_id}/map/versions/{map_version}/activate", status_code=202)
async def activate_map(request: Request, warehouse_id: str, map_version: str, principal=Depends(require_operator)):
    scoped_warehouse(principal, warehouse_id)
    warehouse(request, warehouse_id)
    result = MapStore(db(request), request.app.state.settings).activate(warehouse_id, map_version)
    await notify_map(request, warehouse_id, result)
    return result


async def notify_map(request: Request, wid: str, result: dict) -> None:
    payload = {"schema": "v3.map.sync.1", "warehouse_id": wid, "map_version": result["map_version"], "sha256": result["sha256"], "sent_at": iso()}
    await runtime(request).mqtt.publish(topics.map_sync(wid), payload)
    result["sync"].update(state="notified", notified_at=iso())
    with db(request).session() as session:
        active_map_row = active_map(session, wid)
        if active_map_row and active_map_row.map_version == result["map_version"]:
            active_map_row.sync_state = "downloading"
            session.commit()
    await runtime(request).hub.broadcast("map_syncing", {"warehouse_id": wid, "map_version": result["map_version"],
                                                        "state": "downloading", "note": "已通知 Edge 下载"}, wid)


@router.get("/api/v1/alerts")
async def alerts(request: Request, warehouse_id: str | None = None, level: str | None = None,
                 unread_only: bool = False, limit: int = Query(50, ge=1, le=200), principal=Depends(require_principal)):
    query = select(Alert)
    if principal.warehouse_scope:
        query = query.where(Alert.warehouse_id == principal.warehouse_scope)
    elif warehouse_id:
        warehouse(request, warehouse_id)
        query = query.where(Alert.warehouse_id == warehouse_id)
    if level:
        if level not in {"info", "warn", "crit"}:
            raise CloudError(422, "VALIDATION_ERROR", "告警级别无效")
        query = query.where(Alert.level == level)
    if unread_only:
        query = query.where(Alert.read.is_(False))
    with db(request).session() as session:
        rows = session.scalars(query.order_by(Alert.created_at.desc()).limit(limit)).all()
        unread = session.scalars(select(Alert).where(Alert.read.is_(False))).all()
        if principal.warehouse_scope:
            unread = [a for a in unread if a.warehouse_id == principal.warehouse_scope]
        elif warehouse_id:
            unread = [a for a in unread if a.warehouse_id == warehouse_id]
        return {"alerts": [runtime(request).alert_view(r) for r in rows], "unread_count": len(unread)}


@router.post("/api/v1/alerts/{alert_id}/read")
async def mark_alert_read(request: Request, alert_id: str, principal=Depends(require_operator)):
    rt = runtime(request)
    with db(request).session() as session:
        row = session.get(Alert, alert_id)
        if not row:
            raise CloudError(404, "NOT_FOUND", "告警不存在")
        if principal.warehouse_scope and principal.warehouse_scope != row.warehouse_id:
            raise CloudError(403, "FORBIDDEN", "无权访问其他仓库的告警")
        row.read = True
        session.commit()
        view = rt.alert_view(row)
    await rt.hub.broadcast("alert", {"alert": view}, row.warehouse_id)
    return view


@router.post("/api/v1/edge/enroll")
async def enroll(request: Request, body: EdgeEnrollRequest, authorization: str | None = Header(None)):
    return await request.app.state.enrollment.enroll((authorization or "").removeprefix("Bearer "), body)


@router.post("/api/v1/edge/enroll/renew")
async def renew(request: Request, authorization: str | None = Header(None)):
    return await request.app.state.enrollment.renew((authorization or "").removeprefix("Bearer "))


@router.post("/api/v1/edge/maps", status_code=201)
async def edge_upload_map(request: Request, authorization: str | None = Header(None), file: UploadFile = File(...),
                          sha256: str = Form(...), map_version: str | None = Form(None), built_at: str | None = Form(None)):
    wid = request.app.state.enrollment.authenticate_edge((authorization or "").removeprefix("Bearer "))
    data = await file.read(request.app.state.settings.map_max_mb * 1024 * 1024 + 1)
    result, duplicate = MapStore(db(request), request.app.state.settings).store(wid, data, source="edge_upload", expected_sha=sha256,
                                                                               map_version=map_version, built_at=built_at)
    if not duplicate:
        await notify_map(request, wid, result)
    return JSONResponse(status_code=200 if duplicate else 201, content=result)


@router.get("/api/v1/edge/maps/{map_version}")
async def edge_download_map(request: Request, map_version: str, authorization: str | None = Header(None)):
    wid = request.app.state.enrollment.authenticate_edge((authorization or "").removeprefix("Bearer "))
    path, sha, _ = MapStore(db(request), request.app.state.settings).download(wid, map_version)
    return FileResponse(path, media_type="application/zip", headers={"X-Map-Sha256": sha})


@router.post("/api/v1/edge/diagnostics", status_code=202)
async def diagnostics(request: Request, authorization: str | None = Header(None), file: UploadFile = File(...), note: str = Form("", max_length=200)):
    wid = request.app.state.enrollment.authenticate_edge((authorization or "").removeprefix("Bearer "))
    if file.size and file.size > 20 * 1024 * 1024:
        raise CloudError(413, "MAP_TOO_LARGE", "诊断包超过 20 MB")
    folder = request.app.state.settings.data_dir / "diagnostics"
    folder.mkdir(parents=True, exist_ok=True)
    diagnostic_id = str(uuid.uuid4())
    path = folder / f"{diagnostic_id}.tar.gz"
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise CloudError(413, "MAP_TOO_LARGE", "诊断包超过 20 MB")
    path.write_bytes(data)
    return {"diagnostic_id": diagnostic_id, "received_at": iso()}


@router.get("/ready")
async def readiness(request: Request):
    with db(request).session() as session:
        session.execute(select(Warehouse).limit(1))
    return {"ready": True, "mqtt_connected": runtime(request).mqtt.connected, "server_time": iso()}


@router.websocket("/ws/dashboard")
async def dashboard_ws(websocket: WebSocket):
    request = Request({**websocket.scope, "type": "http"})
    principal = session_principal(request)
    if not principal:
        await websocket.close(code=4401)
        return
    hub = request.app.state.runtime.hub
    await hub.connect(websocket)
    try:
        while True:
            message = await websocket.receive_json()
            kind = message.get("type")
            payload = message.get("payload") or {}
            if kind == "ping":
                await hub.send(websocket, "pong", {"server_time": iso()})
            elif kind == "subscribe":
                wid = payload.get("warehouse_id")
                try:
                    scoped_warehouse(principal, wid)
                    warehouse(request, wid)
                except CloudError as exc:
                    await hub.send(websocket, "error", {"code": exc.code, "message": exc.message})
                    continue
                await hub.subscribe(websocket, wid)
                snap = __import__("amr_cloud.services.views", fromlist=["snapshot"]).snapshot(db(request), request.app.state.settings, wid)
                await hub.send(websocket, "snapshot", snap)
            elif kind == "unsubscribe" and payload.get("warehouse_id") == hub.subscriptions.get(websocket):
                hub.subscriptions.pop(websocket, None)
            else:
                await hub.send(websocket, "error", {"code": "VALIDATION_ERROR", "message": "未知 WS 命令"})
    except Exception:
        pass
    finally:
        hub.disconnect(websocket)
