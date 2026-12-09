from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

TaskState = Literal["PENDING", "ACCEPTED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"]
TERMINAL_STATES = {"SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}


class LoginRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class SessionInfo(BaseModel):
    authenticated: bool
    role: Literal["operator", "viewer"]
    warehouse_scope: str | None = None
    csrf_token: str
    expires_at: str | None = None


class ShareRequest(BaseModel):
    warehouse_id: str = Field(pattern=r"^[a-z0-9_]+$")
    ttl_hours: int = Field(default=72, ge=1, le=720)


class GoodsItem(BaseModel):
    goods_id: str = Field(min_length=1, max_length=64)
    goods_name: str | None = Field(default=None, max_length=128)
    quantity: int = Field(ge=1, le=999)


class TaskCreateRequest(BaseModel):
    client_request_id: str | None = Field(default=None, max_length=64)
    task_type: Literal["LOAD", "UNLOAD"]
    robot_ids: list[str] = Field(min_length=1, max_length=100)
    goods: list[GoodsItem] = Field(min_length=1, max_length=100)
    unload_zone_priority: bool = False
    note: str = Field(default="", max_length=200)

    @field_validator("robot_ids")
    @classmethod
    def unique_robots(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("robot_ids 不得重复")
        return value

    @field_validator("goods")
    @classmethod
    def unique_goods(cls, value):
        if len({item.goods_id for item in value}) != len(value):
            raise ValueError("goods_id 不得重复")
        return value


class CancelRequest(BaseModel):
    reason: str = Field(default="", max_length=200)


class EdgeEnrollRequest(BaseModel):
    warehouse_id: str = Field(pattern=r"^[a-z0-9_]+$")
    edge_instance_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=64)
    edge_version: str = Field(default="", max_length=32)
    capabilities: list[Literal["traffic_gates", "charging", "power_mode", "map_sync"]] = Field(default_factory=list)


class RobotInput(BaseModel):
    robot_id: str = Field(min_length=1, max_length=64)
    instance_id: str = Field(default="", max_length=128)
    state: str = Field(default="IDLE", max_length=32)
    battery: float = Field(default=0, ge=0, le=100)
    is_charging: bool = False
    x: float
    y: float
    yaw: float = 0
    current_task_id: str | None = Field(default=None, max_length=128)
    updated_at: str | None = None
