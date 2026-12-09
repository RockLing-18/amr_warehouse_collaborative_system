from __future__ import annotations

import json
from uuid import uuid4

from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import topics
from ..db import CommandLog, Database, RobotSnapshot, Task, TaskEvent
from ..errors import CloudError
from ..timeutil import iso
from ..schemas import TERMINAL_STATES
from .views import task_view


class TaskService:
    def __init__(self, db: Database, runtime):
        self.db, self.runtime = db, runtime

    @staticmethod
    def view(row: Task) -> dict:
        return task_view(row)

    def _task(self, session, wid: str, task_id: str) -> Task:
        row = session.get(Task, task_id)
        if not row or row.warehouse_id != wid:
            raise CloudError(404, "NOT_FOUND", "任务不存在")
        return row

    def create(self, wid: str, request, request_id: str) -> tuple[dict, bool]:
        with self.db.session() as session:
            from ..db import Warehouse
            from .views import warehouse_view
            wh = session.get(Warehouse, wid)
            if not wh:
                raise CloudError(404, "WAREHOUSE_NOT_FOUND", "仓库不存在")
            if warehouse_view(wh, session, self.runtime.settings)["status"] != "online":
                raise CloudError(503, "WAREHOUSE_OFFLINE", "仓库离线，无法下发任务")
            if request.client_request_id:
                existing = session.scalar(select(Task).where(Task.warehouse_id == wid,
                                                             Task.client_request_id == request.client_request_id))
                if existing:
                    return self.view(existing), True
            robots = {r.robot_id: r for r in session.scalars(select(RobotSnapshot).where(RobotSnapshot.warehouse_id == wid))}
            if any(robot_id not in robots for robot_id in request.robot_ids):
                raise CloudError(400, "ROBOT_NOT_AVAILABLE", "所选 AMR 不属于当前仓库")
            from ..timeutil import utcnow
            now = iso()
            # AMR selection excludes stale robots in the Web UI; server rejects them too.
            from ..timeutil import age_ms
            for robot_id in request.robot_ids:
                if age_ms(robots[robot_id].received_at, utcnow()) > self.runtime.settings.robot_offline_s * 1000:
                    raise CloudError(400, "ROBOT_NOT_AVAILABLE", f"AMR {robot_id} 已失联")
            task_id = str(uuid4())
            goods = [item.model_dump(exclude_none=True) for item in request.goods]
            total = sum(item["quantity"] for item in goods)
            status = {"total_quantity": total, "in_progress_quantity": 0, "completed_quantity": 0, "pending_quantity": total}
            payload = {"schema": "v3.task.command.1", "op": "CREATE", "message_id": str(uuid4()),
                       "warehouse_id": wid, "task_id": task_id, "task_type": request.task_type,
                       "robot_ids": request.robot_ids, "goods": goods,
                       "unload_zone_priority": request.unload_zone_priority,
                       "client_request_id": request.client_request_id, "note": request.note,
                       "timestamp": now}
            row = Task(task_id=task_id, warehouse_id=wid, client_request_id=request.client_request_id,
                       task_type=request.task_type, robot_ids=json.dumps(request.robot_ids),
                       goods=json.dumps(goods, ensure_ascii=False), unload_zone_priority=request.unload_zone_priority,
                       note=request.note, goods_status=json.dumps(status), created_at=now, updated_at=now,
                       delivery_published_at=now)
            session.add(row)
            session.add(TaskEvent(warehouse_id=wid, task_id=task_id, state="PENDING", created_at=now))
            session.add(CommandLog(warehouse_id=wid, task_id=task_id, command="CREATE", request_id=request_id,
                                   result="PUBLISHED", created_at=now))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                existing = session.scalar(select(Task).where(Task.warehouse_id == wid,
                                                             Task.client_request_id == request.client_request_id))
                if existing:
                    return self.view(existing), True
                raise exc
            # Idempotency-Key is also accepted by the API, which maps it to client_request_id.
            self.runtime._delivery_tasks[task_id] = __import__("asyncio").create_task(self.runtime.timeout_delivery(task_id))
            return self.view(row) | {"_command": payload}, False

    async def publish_created(self, payload: dict) -> None:
        properties = Properties(PacketTypes.PUBLISH)
        properties.MessageExpiryInterval = 600
        await self.runtime.mqtt.publish(topics.task(payload["warehouse_id"]), payload, properties=properties)

    def cancel(self, wid: str, task_id: str, reason: str, request_id: str) -> dict:
        with self.db.session() as session:
            row = self._task(session, wid, task_id)
            if row.state in TERMINAL_STATES:
                raise CloudError(409, "TASK_TERMINAL", "任务已终态，不能取消", {"state": row.state})
            if row.cancel_requested_at:
                raise CloudError(409, "TASK_TERMINAL", "取消请求已下发，请等待 Edge 回执", {"state": row.state})
            now = iso()
            row.cancel_requested_at = now
            row.last_reason = reason or "USER_CANCELLED"
            session.add(CommandLog(warehouse_id=wid, task_id=task_id, command="CANCEL", request_id=request_id,
                                   result="PUBLISHED", created_at=now))
            session.commit()
            payload = {"schema": "v3.task.command.1", "op": "CANCEL", "message_id": str(uuid4()),
                       "warehouse_id": wid, "task_id": task_id, "reason": reason, "timestamp": now}
            self.runtime._delivery_tasks[task_id] = __import__("asyncio").create_task(self.runtime.timeout_delivery(task_id))
            return self.view(row), payload
