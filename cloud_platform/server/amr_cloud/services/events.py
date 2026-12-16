from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from typing import Any

from fastapi import WebSocket
from sqlalchemy import select

from ..db import Alert, Database, WarehouseEvent
from ..timeutil import age_ms, iso, parse_time, utcnow
from .views import warehouse_view

log = logging.getLogger("amr_cloud")


class EventHub:
    """Per-connection sequence numbers and strict warehouse-scoped fan-out."""
    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.subscriptions: dict[WebSocket, str] = {}
        self.sequences: dict[WebSocket, int] = {}
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        self.sequences[ws] = 0

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)
        self.subscriptions.pop(ws, None)
        self.sequences.pop(ws, None)

    async def send(self, ws: WebSocket, event: str, payload: dict) -> None:
        seq = self.sequences.get(ws, 0) + 1
        self.sequences[ws] = seq
        await ws.send_json({"type": event, "seq": seq, "server_time": iso(), "payload": payload})

    async def subscribe(self, ws: WebSocket, wid: str) -> None:
        self.subscriptions[ws] = wid
        await self.send(ws, "subscribed", {"warehouse_id": wid})

    async def broadcast(self, event: str, payload: dict, warehouse_id: str | None = None) -> None:
        async with self._lock:
            dead = []
            for ws in list(self.clients):
                if warehouse_id and self.subscriptions.get(ws) != warehouse_id:
                    continue
                try:
                    await self.send(ws, event, payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.disconnect(ws)


class Runtime:
    def __init__(self, db: Database, settings):
        self.db, self.settings = db, settings
        self.hub = EventHub()
        self.mqtt = None
        self.alert_latest: dict[tuple, str] = {}
        self.robot_latest: dict[tuple, str] = {}
        self.trajectories: dict[tuple[str, str], list[dict]] = {}
        self.traj_last: dict[tuple[str, str], str] = {}
        self.robot_persist: dict[tuple[str, str], dict] = {}
        self._delivery_tasks: dict[str, asyncio.Task] = {}

    def audit(self, wid: str, event: str, instance: str | None = None, detail: dict | None = None) -> None:
        with self.db.session() as session:
            session.add(WarehouseEvent(warehouse_id=wid, event=event, edge_instance_id=instance,
                                       detail=json.dumps(detail or {}, ensure_ascii=False), created_at=iso()))
            session.commit()

    def alert(self, wid: str, code: str, message: str, level: str = "warn",
              robot_id: str | None = None, task_id: str | None = None) -> dict | None:
        now = utcnow()
        key = (wid, code, robot_id, task_id)
        # Deduplicate repeated low-battery/stale frames for 60 seconds.
        if now - self._parse_alert_time(self.alert_latest.get(key, "")) < timedelta(seconds=60):
            return None
        self.alert_latest[key] = iso(now)
        from uuid import uuid4
        row = Alert(alert_id=str(uuid4()), warehouse_id=wid, level=level, code=code, message=message,
                    robot_id=robot_id, task_id=task_id, created_at=iso(now))
        with self.db.session() as session:
            session.add(row)
            session.commit()
        return self.alert_view(row)

    @staticmethod
    def _parse_alert_time(value: str):
        from ..timeutil import parse_time
        return parse_time(value) or utcnow() - timedelta(days=365)

    @staticmethod
    def alert_view(row: Alert) -> dict:
        return {k: getattr(row, k) for k in ("alert_id", "warehouse_id", "level", "code", "message", "robot_id", "task_id", "created_at", "read")}

    async def warehouse_event(self, wid: str, event: str, extra: dict | None = None) -> None:
        with self.db.session() as session:
            from ..db import Warehouse
            row = session.get(Warehouse, wid)
            if row:
                view = warehouse_view(row, session, self.settings)
            else:
                return
        await self.hub.broadcast(f"warehouse_{event}", {"warehouse": view, **(extra or {})}, wid)

    async def handle_register(self, wid: str, payload: dict) -> None:
        from ..db import Warehouse
        now = iso()
        instance = str(payload.get("edge_instance_id", ""))
        status = payload.get("status", "online")
        with self.db.session() as session:
            row = session.get(Warehouse, wid)
            if status == "online" and row and row.edge_instance_id not in ("", instance):
                if row.status == "online" and self._fresh(row, now):
                    conflict = {"accepted": False, "reason": "warehouse_id_conflict", "conflict_with": row.edge_instance_id, "sent_at": now}
                    await self.publish_ack(wid, conflict)
                    await self.raise_conflict(wid, instance, row.edge_instance_id)
                    return
                self.audit(wid, "takeover", instance, {"previous_instance": row.edge_instance_id})
            self.audit(wid, "registered", instance, {"status": status})
            was_online = row.status == "online" if row else False
            if not row:
                row = Warehouse(warehouse_id=wid, registered_at=now, updated_at=now)
                session.add(row)
            row.edge_instance_id = instance
            row.display_name = payload.get("display_name") or row.display_name or wid
            row.edge_version = payload.get("edge_version") or row.edge_version
            row.capabilities = json.dumps(payload.get("capabilities", []), ensure_ascii=False)
            row.mqtt_topic_prefix = f"warehouse/{wid}"
            row.map_version = payload.get("map_version", row.map_version)
            row.map_sha256 = payload.get("map_sha256", row.map_sha256)
            row.robot_count = int(payload.get("robot_count", row.robot_count or 0))
            row.last_register_at = now
            row.updated_at = now
            sent_age = self._message_age(payload.get("sent_at"))
            if status == "online" and sent_age <= self.settings.offline_timeout_s * 1000:
                row.status = "online"
                row.status_reason = None
                row.last_heartbeat_at = row.last_heartbeat_at or now
                row.online_since = row.online_since or now
            else:
                row.status = "offline"
                row.status_reason = payload.get("reason") or ("register_expired" if status == "online" else payload.get("reason"))
            session.commit()
            event = "offline" if row.status == "offline" else ("online" if not was_online else None)
        if event:
            await self.warehouse_event(wid, event)
            self.alert(wid, "EDGE_OFFLINE", f"仓库 {wid} 已离线", "info")

    def _fresh(self, row, now_iso: str) -> bool:
        from ..timeutil import age_ms
        return age_ms(row.last_heartbeat_at or row.last_status_at or now_iso) <= self.settings.offline_timeout_s * 1000

    @staticmethod
    def _message_age(value: Any) -> int:
        from ..timeutil import age_ms
        return age_ms(value)

    async def raise_conflict(self, wid: str, incoming: str, current: str) -> None:
        self.alert(wid, "REGISTER_CONFLICT", f"仓库 {wid} 注册冲突：实例 {incoming} 被现有实例 {current} 拒绝", "crit")
        await self.hub.broadcast("alert", {"alert": self._last_alert(wid)}, wid)

    @staticmethod
    def _effective_pose_time(raw: str | None, fallback: str) -> str:
        """过滤非法/未来时间戳，避免旧版 Edge 的毫秒当秒错误污染位姿判据。"""
        parsed = parse_time(raw)
        if parsed is None or parsed > utcnow() + timedelta(minutes=5):
            return fallback
        return raw or fallback

    def resolve_pose_stale(self, session, wid: str, robot_id: str) -> list[dict]:
        """位姿恢复后消解该机器人未读的 POSE_STALE，返回更新后的告警供 WS 推送。"""
        rows = session.scalars(select(Alert).where(
            Alert.warehouse_id == wid, Alert.code == "POSE_STALE",
            Alert.robot_id == robot_id, Alert.read.is_(False))).all()
        for row in rows:
            row.read = True
        return [self.alert_view(row) for row in rows]

    def _last_alert(self, wid: str) -> dict:
        with self.db.session() as session:
            row = session.scalar(__import__("sqlalchemy").select(Alert).where(Alert.warehouse_id == wid).order_by(Alert.created_at.desc()).limit(1))
            return self.alert_view(row)

    async def handle_heartbeat(self, wid: str, payload: dict) -> None:
        from ..db import Warehouse
        with self.db.session() as session:
            row = session.get(Warehouse, wid)
            if not row:
                return  # Never let a heartbeat create a warehouse.
            if row.edge_instance_id and payload.get("edge_instance_id") not in (None, "", row.edge_instance_id):
                return
            was_online = row.status == "online"
            row.last_heartbeat_at = iso()
            row.last_status_at = row.last_status_at or iso()
            row.status = "online"
            row.status_reason = None
            row.online_since = row.online_since or iso()
            row.robot_count = int(payload.get("robot_count", row.robot_count or 0))
            row.map_version = payload.get("map_version") or row.map_version
            row.map_sha256 = payload.get("map_sha256") or row.map_sha256
            row.updated_at = iso()
            session.commit()
            synced_version = await self._confirm_map(row.warehouse_id, payload.get("map_sha256"))
        if not was_online:
            await self.warehouse_event(wid, "online")
            self.alert(wid, "EDGE_OFFLINE", f"仓库 {wid} 已恢复在线", "info")
        if synced_version:
            await self.hub.broadcast("map_syncing", {"warehouse_id": wid, "map_version": synced_version,
                                                     "state": "applied", "note": "Edge 已确认地图 sha256 一致"}, wid)

    async def _confirm_map(self, wid: str, sha: str | None) -> str | None:
        from ..db import MapVersion
        from sqlalchemy import select
        if not sha:
            return None
        with self.db.session() as session:
            row = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid,
                                                          MapVersion.content_sha256 == sha, MapVersion.state == "active"))
            if not row or row.sync_state == "applied":
                return None
            row.sync_state = "applied"
            session.commit()
            return row.map_version

    async def handle_robots(self, wid: str, payload: dict) -> None:
        from ..db import RobotSnapshot, Warehouse
        now = iso()
        views = []
        resolved_alerts: list[dict] = []
        with self.db.session() as session:
            warehouse = session.get(Warehouse, wid)
            if not warehouse:
                return
            warehouse.last_status_at = now
            warehouse.robot_count = len(payload.get("robots", []))
            for item in payload.get("robots", []):
                robot_id = str(item["robot_id"])
                key = (wid, robot_id)
                effective_updated = self._effective_pose_time(item.get("updated_at"), now)
                # Ignore delayed/out-of-order frames but allow a wall-clock-corrected frame.
                if effective_updated < self.robot_latest.get(key, ""):
                    continue
                self.robot_latest[key] = effective_updated
                data = {"warehouse_id": wid, "robot_id": robot_id, "instance_id": item.get("instance_id", ""),
                        "state": item.get("state", "IDLE"), "battery": float(item.get("battery", 0)),
                        "is_charging": bool(item.get("is_charging", False)), "x": float(item["x"]), "y": float(item["y"]),
                        "yaw": float(item.get("yaw", 0)), "current_task_id": item.get("current_task_id"),
                        "updated_at": effective_updated, "received_at": now}
                row = session.get(RobotSnapshot, (wid, robot_id))
                if row:
                    for field, value in data.items(): setattr(row, field, value)
                else:
                    session.add(RobotSnapshot(**data))
                self.robot_persist[key] = data
                from .views import robot_view
                views.append(robot_view(session.get(RobotSnapshot, (wid, robot_id)), self.settings))
                # 位姿提频到 10 Hz 后按位姿时刻节流采样，保持轨迹时间窗，
                # 静止（位姿时刻未前进）时不重复追加。
                sample_ms = getattr(self.settings, "traj_sample_ms", 500)
                last_t = parse_time(self.traj_last.get(key))
                if last_t is None or (parse_time(effective_updated) - last_t).total_seconds() * 1000 >= sample_ms:
                    traj = self.trajectories.setdefault(key, [])
                    traj.append({"x": data["x"], "y": data["y"], "yaw": data["yaw"], "t": data["updated_at"]})
                    del traj[:-self.settings.traj_points]
                    self.traj_last[key] = effective_updated
                # 位姿恢复后消解 POSE_STALE。判据用 updated_at（AMR 上报时刻）而不是
                # received_at：Edge 1 Hz 全量聚合会把未运行机器人的旧位姿反复重发，
                # 只刷新 received_at 会把「位姿没动」误判成「数据已恢复」。
                if age_ms(data["updated_at"]) <= self.settings.robot_offline_s * 1000:
                    resolved_alerts.extend(self.resolve_pose_stale(session, wid, robot_id))
                if data["battery"] < 20:
                    self.alert(wid, "ROBOT_LOW_BATTERY", f"AMR {robot_id} 电量 {data['battery']:.0f}%", "warn", robot_id)
            session.commit()
        if views:
            await self.hub.broadcast("robot_delta", {"warehouse_id": wid, "robots": views, "sent_at": payload.get("sent_at") or now}, wid)
        for alert in resolved_alerts:
            await self.hub.broadcast("alert", {"alert": alert}, wid)

    async def handle_task_status(self, wid: str, payload: dict) -> None:
        from ..db import Task, TaskEvent
        from .tasks import TaskService
        task_id = str(payload.get("task_id", ""))
        state = str(payload.get("state", ""))
        valid = {"PENDING", "ACCEPTED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}
        if state not in valid:
            return
        with self.db.session() as session:
            task = session.get(Task, task_id)
            if not task or task.warehouse_id != wid:
                return
            from ..timeutil import parse_time
            timestamp = iso(parse_time(payload.get("timestamp"))) if parse_time(payload.get("timestamp")) else iso()
            if timestamp < task.updated_at:
                return
            changed = state != task.state
            task.state, task.updated_at = state, timestamp
            task.delivery_state, task.delivery_ack_at = "ACCEPTED", task.delivery_ack_at or iso()
            task.last_reason = payload.get("reason", task.last_reason)
            if state == "RUNNING" and not task.started_at:
                task.started_at = timestamp
            if state in {"SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}:
                task.completed_at = task.completed_at or timestamp
                if state == "SUCCEEDED":
                    status = json.loads(task.goods_status)
                    task.goods_status = json.dumps({"total_quantity": status["total_quantity"],
                                                   "in_progress_quantity": 0, "completed_quantity": status["total_quantity"],
                                                   "pending_quantity": 0})
                pending = self._delivery_tasks.pop(task_id, None)
                if pending: pending.cancel()
            robot_id = payload.get("robot_id")
            if robot_id:
                per_robot = json.loads(task.per_robot)
                per_robot = [r for r in per_robot if r["robot_id"] != robot_id]
                per_robot.append({"robot_id": robot_id, "state": state, "reason": payload.get("reason", ""), "updated_at": timestamp})
                task.per_robot = json.dumps(per_robot)
            if changed:
                session.add(TaskEvent(warehouse_id=wid, task_id=task_id, state=state,
                                      reason=payload.get("reason", ""), robot_id=robot_id, created_at=timestamp))
            session.commit()
            view = TaskService.view(task)
        await self.hub.broadcast("task_update", {"warehouse_id": wid, "task": view}, wid)
        if state in {"FAILED", "INTERRUPTED"}:
            self.alert(wid, "TASK_INTERRUPTED", f"任务 {task_id} 状态为 {state}：{payload.get('reason', '')}", "crit", task_id=task_id)

    async def publish_ack(self, wid: str, payload: dict) -> None:
        from .. import topics
        if self.mqtt:
            await self.mqtt.publish(topics.register_ack(wid), payload)

    async def timeout_delivery(self, task_id: str) -> None:
        from ..db import Task
        from .tasks import TaskService
        await asyncio.sleep(self.settings.task_delivery_timeout_s)
        with self.db.session() as session:
            task = session.get(Task, task_id)
            if not task or task.delivery_state != "PUBLISHED":
                return
            task.delivery_state = "DELIVERY_UNKNOWN"
            session.commit()
            view = TaskService.view(task)
        self.alert(task.warehouse_id, "TASK_DELIVERY_UNKNOWN", f"任务 {task_id} 下发 30 s 内未收到 Edge 回执", "crit", task_id=task_id)
        await self.hub.broadcast("task_update", {"warehouse_id": task.warehouse_id, "task": view}, task.warehouse_id)
