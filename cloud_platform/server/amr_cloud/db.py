from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Integer, String, Text, UniqueConstraint, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session as ORMSession, mapped_column
from sqlalchemy.pool import StaticPool

from .config import Settings
from .timeutil import utcnow


class Base(DeclarativeBase):
    pass


def columns(*args, **kwargs):
    return mapped_column(*args, **kwargs)


class Warehouse(Base):
    __tablename__ = "cloud_warehouse"
    warehouse_id: Mapped[str] = columns(String(64), primary_key=True)
    display_name: Mapped[str] = columns(String(128), default="")
    edge_instance_id: Mapped[str] = columns(String(64), default="")
    mqtt_topic_prefix: Mapped[str] = columns(String(128), default="")
    edge_version: Mapped[str | None] = columns(String(32), nullable=True)
    capabilities: Mapped[str] = columns(Text, default="[]")
    map_version: Mapped[str | None] = columns(String(255), nullable=True)
    map_sha256: Mapped[str | None] = columns(String(64), nullable=True)
    robot_count: Mapped[int] = columns(Integer, default=0)
    status: Mapped[str] = columns(String(16), default="offline")
    status_reason: Mapped[str | None] = columns(String(64), nullable=True)
    last_heartbeat_at: Mapped[str | None] = columns(String(40), nullable=True)
    last_status_at: Mapped[str | None] = columns(String(40), nullable=True)
    last_register_at: Mapped[str | None] = columns(String(40), nullable=True)
    online_since: Mapped[str | None] = columns(String(40), nullable=True)
    registered_at: Mapped[str] = columns(String(40))
    updated_at: Mapped[str] = columns(String(40))


class EdgeCredential(Base):
    __tablename__ = "cloud_edge_credential"
    id: Mapped[int] = columns(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    edge_instance_id: Mapped[str] = columns(String(64))
    mqtt_username: Mapped[str] = columns(String(128), unique=True)
    password_hash: Mapped[str] = columns(Text)
    token_hash: Mapped[str] = columns(String(64), unique=True)
    lease_expires_at: Mapped[str] = columns(String(40))
    previous_password_valid_until: Mapped[str | None] = columns(String(40), nullable=True)
    previous_username: Mapped[str | None] = columns(String(128), nullable=True)
    previous_password_hash: Mapped[str | None] = columns(Text, nullable=True)
    revoked_at: Mapped[str | None] = columns(String(40), nullable=True)
    created_at: Mapped[str] = columns(String(40))


class EnrollToken(Base):
    __tablename__ = "cloud_enroll_token"
    token_hash: Mapped[str] = columns(String(64), primary_key=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    label: Mapped[str | None] = columns(String(128), nullable=True)
    expires_at: Mapped[str] = columns(String(40))
    used_at: Mapped[str | None] = columns(String(40), nullable=True)
    revoked_at: Mapped[str | None] = columns(String(40), nullable=True)
    created_at: Mapped[str] = columns(String(40))


class MapVersion(Base):
    __tablename__ = "cloud_map_version"
    id: Mapped[int] = columns(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    map_version: Mapped[str] = columns(String(255))
    content_sha256: Mapped[str] = columns(String(64), index=True)
    built_at: Mapped[str] = columns(String(40))
    size_bytes: Mapped[int] = columns(Integer)
    source: Mapped[str] = columns(String(20))
    state: Mapped[str] = columns(String(16), default="active")
    sync_state: Mapped[str] = columns(String(16), default="idle")
    received_at: Mapped[str] = columns(String(40))
    notes: Mapped[str] = columns(String(200), default="")
    file_path: Mapped[str] = columns(Text)
    png_path: Mapped[str] = columns(Text)
    meta_json: Mapped[str] = columns(Text)
    __table_args__ = (UniqueConstraint("warehouse_id", "content_sha256", name="uq_map_warehouse_sha"),)


class WarehouseEvent(Base):
    __tablename__ = "cloud_warehouse_event"
    id: Mapped[int] = columns(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    event: Mapped[str] = columns(String(32))
    edge_instance_id: Mapped[str | None] = columns(String(64), nullable=True)
    detail: Mapped[str] = columns(Text, default="{}")
    created_at: Mapped[str] = columns(String(40))


class RobotSnapshot(Base):
    __tablename__ = "cloud_robot_snapshot"
    warehouse_id: Mapped[str] = columns(String(64), primary_key=True)
    robot_id: Mapped[str] = columns(String(64), primary_key=True)
    instance_id: Mapped[str] = columns(String(128), default="")
    state: Mapped[str] = columns(String(32))
    battery: Mapped[float] = columns(default=0)
    is_charging: Mapped[bool] = columns(Boolean, default=False)
    x: Mapped[float] = columns(default=0)
    y: Mapped[float] = columns(default=0)
    yaw: Mapped[float] = columns(default=0)
    current_task_id: Mapped[str | None] = columns(String(128), nullable=True)
    updated_at: Mapped[str] = columns(String(40))
    received_at: Mapped[str] = columns(String(40))


class Session(Base):
    __tablename__ = "cloud_session"
    session_id: Mapped[str] = columns(String(64), primary_key=True)
    csrf_token: Mapped[str] = columns(String(64))
    role: Mapped[str] = columns(String(16), default="operator")
    warehouse_scope: Mapped[str | None] = columns(String(64), nullable=True)
    created_at: Mapped[str] = columns(String(40))
    expires_at: Mapped[str] = columns(String(40))
    last_seen_at: Mapped[str] = columns(String(40))


class ShareToken(Base):
    __tablename__ = "cloud_share_token"
    token: Mapped[str] = columns(String(64), primary_key=True)
    warehouse_id: Mapped[str] = columns(String(64))
    expires_at: Mapped[str | None] = columns(String(40), nullable=True)
    revoked: Mapped[bool] = columns(Boolean, default=False)
    created_at: Mapped[str] = columns(String(40))


class Task(Base):
    __tablename__ = "cloud_task"
    task_id: Mapped[str] = columns(String(64), primary_key=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    client_request_id: Mapped[str | None] = columns(String(64), nullable=True, index=True)
    task_type: Mapped[str] = columns(String(16))
    robot_ids: Mapped[str] = columns(Text)
    goods: Mapped[str] = columns(Text)
    unload_zone_priority: Mapped[bool] = columns(Boolean, default=False)
    note: Mapped[str] = columns(String(200), default="")
    state: Mapped[str] = columns(String(16), default="PENDING")
    goods_status: Mapped[str] = columns(Text, default='{"total_quantity":0,"in_progress_quantity":0,"completed_quantity":0,"pending_quantity":0}')
    delivery_state: Mapped[str] = columns(String(24), default="PUBLISHED")
    delivery_published_at: Mapped[str | None] = columns(String(40), nullable=True)
    delivery_ack_at: Mapped[str | None] = columns(String(40), nullable=True)
    per_robot: Mapped[str] = columns(Text, default="[]")
    created_at: Mapped[str] = columns(String(40), index=True)
    updated_at: Mapped[str] = columns(String(40), index=True)
    started_at: Mapped[str | None] = columns(String(40), nullable=True)
    completed_at: Mapped[str | None] = columns(String(40), nullable=True)
    cancel_requested_at: Mapped[str | None] = columns(String(40), nullable=True)
    last_reason: Mapped[str] = columns(String(200), default="")
    __table_args__ = (UniqueConstraint("warehouse_id", "client_request_id", name="uq_task_warehouse_request"),)


class TaskEvent(Base):
    __tablename__ = "cloud_task_event"
    id: Mapped[int] = columns(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    task_id: Mapped[str] = columns(String(64), index=True)
    state: Mapped[str] = columns(String(16))
    reason: Mapped[str] = columns(String(200), default="")
    robot_id: Mapped[str | None] = columns(String(64), nullable=True)
    created_at: Mapped[str] = columns(String(40))


class CommandLog(Base):
    __tablename__ = "cloud_command_log"
    id: Mapped[int] = columns(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    task_id: Mapped[str | None] = columns(String(64), nullable=True)
    command: Mapped[str] = columns(String(16))
    request_id: Mapped[str] = columns(String(64))
    result: Mapped[str] = columns(String(32))
    created_at: Mapped[str] = columns(String(40))


class Alert(Base):
    __tablename__ = "cloud_alert"
    alert_id: Mapped[str] = columns(String(64), primary_key=True)
    warehouse_id: Mapped[str] = columns(String(64), index=True)
    level: Mapped[str] = columns(String(8))
    code: Mapped[str] = columns(String(40))
    message: Mapped[str] = columns(String(500))
    robot_id: Mapped[str | None] = columns(String(64), nullable=True)
    task_id: Mapped[str | None] = columns(String(64), nullable=True)
    created_at: Mapped[str] = columns(String(40), index=True)
    read: Mapped[bool] = columns(Boolean, default=False)


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.engine = create_engine(settings.database_url, pool_pre_ping=True,
                                    connect_args={"check_same_thread": False, "timeout": 10} if settings.db_url.startswith("sqlite") else {})
        if settings.db_url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def sqlite_pragma(dbapi_connection, _):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
        Base.metadata.create_all(self.engine)

    def session(self) -> ORMSession:
        return ORMSession(self.engine, expire_on_commit=False)
