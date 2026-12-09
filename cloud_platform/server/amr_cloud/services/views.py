from __future__ import annotations

import json
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import Alert, Database, MapVersion, RobotSnapshot, Task, Warehouse
from ..timeutil import age_ms, iso, utcnow


def warehouse_view(row: Warehouse, db: Session, settings) -> dict:
    robots = db.scalars(select(RobotSnapshot).where(RobotSnapshot.warehouse_id == row.warehouse_id)).all()
    now = utcnow()
    max_age = max((age_ms(r.received_at, now) for r in robots), default=0) if robots else None
    # Read-time timeout prevents ghost warehouses after broker restart.
    last_seen = row.last_heartbeat_at or row.last_status_at or row.last_register_at
    online = row.status == "online" and age_ms(last_seen, now) <= settings.offline_timeout_s * 1000
    return {
        "warehouse_id": row.warehouse_id, "display_name": row.display_name,
        "status": "online" if online else "offline",
        "status_reason": None if online else (row.status_reason or "heartbeat_timeout"),
        "edge_instance_id": row.edge_instance_id, "edge_version": row.edge_version,
        "capabilities": json.loads(row.capabilities), "registered_at": row.registered_at,
        "last_register_at": row.last_register_at, "last_heartbeat_at": row.last_heartbeat_at,
        "pose_age_ms": max_age, "robot_count": row.robot_count or len(robots),
        "online_robot_count": sum(1 for r in robots if age_ms(r.received_at, now) <= settings.robot_offline_s * 1000),
        "map_version": row.map_version, "map_sha256": row.map_sha256,
    }


def robot_view(row: RobotSnapshot, settings) -> dict:
    age = age_ms(row.received_at)
    return {
        "robot_id": row.robot_id, "instance_id": row.instance_id, "state": row.state,
        "battery": row.battery, "is_charging": row.is_charging, "x": row.x, "y": row.y,
        "yaw": row.yaw, "current_task_id": row.current_task_id, "updated_at": row.updated_at,
        "age_ms": age, "stale": age > settings.status_stale_s * 1000,
    }


def map_view(row: MapVersion | None, wid: str) -> dict:
    if row is None:
        return {"warehouse_id": wid, "map_version": None, "sha256": None, "sync_state": "idle"}
    return {"warehouse_id": wid, "map_version": row.map_version, "sha256": row.content_sha256, "sync_state": row.sync_state}


def task_view(row: Task) -> dict:
    goods_status = json.loads(row.goods_status)
    total = goods_status.get("total_quantity", 0)
    completed = goods_status.get("completed_quantity", 0)
    return {
        "task_id": row.task_id, "warehouse_id": row.warehouse_id, "task_type": row.task_type,
        "robot_ids": json.loads(row.robot_ids), "unload_zone_priority": row.unload_zone_priority,
        "goods": json.loads(row.goods), "state": row.state, "goods_status": goods_status,
        "progress_pct": round(completed * 100 / total, 2) if total else 0,
        "delivery": {"state": row.delivery_state, "published_at": row.delivery_published_at, "ack_at": row.delivery_ack_at},
        "per_robot": json.loads(row.per_robot), "created_at": row.created_at, "updated_at": row.updated_at,
        "started_at": row.started_at, "completed_at": row.completed_at,
        "cancel_requested_at": row.cancel_requested_at, "last_reason": row.last_reason,
    }


def active_map(db: Session, wid: str) -> MapVersion | None:
    return db.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.state == "active")
                     .order_by(MapVersion.received_at.desc()).limit(1))


def snapshot(db: Database, settings, wid: str) -> dict:
    with db.session() as session:
        warehouse = session.get(Warehouse, wid)
        if not warehouse:
            return {}
        robots = session.scalars(select(RobotSnapshot).where(RobotSnapshot.warehouse_id == wid).order_by(RobotSnapshot.robot_id)).all()
        tasks = session.scalars(select(Task).where(Task.warehouse_id == wid).order_by(Task.created_at.desc()).limit(20)).all()
        wh = warehouse_view(warehouse, session, settings)
        robot_list = [robot_view(r, settings) for r in robots]
        unread = session.scalars(select(Alert.alert_id).where(Alert.warehouse_id == wid, Alert.read.is_(False))).all()
        return {"warehouse": wh, "robots": robot_list, "tasks": [task_view(t) for t in tasks],
                "map": map_view(active_map(session, wid), wid),
                "counts": {"robots_online": wh["online_robot_count"],
                           "tasks_running": sum(t.state in {"PENDING", "ACCEPTED", "RUNNING"} for t in tasks),
                           "alerts_unread": len(unread)},
                "server_time": iso()}
