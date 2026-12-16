from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from .api.routes import router
from .config import Settings
from .db import Database, RobotSnapshot, Warehouse
from .errors import CloudError, install_error_handlers
from .services.enrollment import EnrollmentService
from .services.events import Runtime
from .services.mqtt import MqttLink
from .timeutil import age_ms, iso, utcnow

log = logging.getLogger("amr_cloud")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings)
    runtime = Runtime(db, settings)
    enrollment = EnrollmentService(db, settings)
    runtime.mqtt = MqttLink(runtime)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await runtime.mqtt.start()
        sweeper = asyncio.create_task(maintenance(app))
        try:
            yield
        finally:
            sweeper.cancel()
            for task in runtime._delivery_tasks.values():
                task.cancel()
            try:
                await asyncio.wait_for(enrollment.expire_previous_credentials(), timeout=20)
            except Exception:
                log.exception("credential expiry maintenance failed")
            await runtime.mqtt.stop()
            await enrollment.close()
            db.engine.dispose()

    app = FastAPI(title="AMR Cloud Platform", version="3.0.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.settings, app.state.db, app.state.runtime, app.state.enrollment = settings, db, runtime, enrollment
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"], allow_headers=["*"])
    install_error_handlers(app)
    app.include_router(router)

    if settings.web_dist.exists():
        app.mount("/assets", StaticFiles(directory=settings.web_dist / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith(("api/", "ws/")):
                raise CloudError(404, "NOT_FOUND", "接口不存在")
            candidate = (settings.web_dist / full_path).resolve()
            if candidate.is_relative_to(settings.web_dist.resolve()) and candidate.is_file():
                from fastapi.responses import FileResponse
                return FileResponse(candidate)
            from fastapi.responses import FileResponse
            return FileResponse(settings.web_dist / "index.html")
    return app


async def maintenance(app: FastAPI) -> None:
    """Persist robot snapshots at 5 s, expire warehouses and alert on stale robots."""
    import time
    last_credential_sweep = 0.0
    while True:
        try:
            await asyncio.sleep(5)
            runtime, db, settings = app.state.runtime, app.state.db, app.state.settings
            if time.monotonic() - last_credential_sweep >= 3600:
                await app.state.enrollment.expire_previous_credentials()
                last_credential_sweep = time.monotonic()
            if runtime.robot_persist:
                with db.session() as session:
                    for (wid, rid), data in list(runtime.robot_persist.items()):
                        row = session.get(RobotSnapshot, (wid, rid))
                        if row:
                            for field in ("state", "battery", "is_charging", "x", "y", "yaw", "current_task_id", "updated_at"):
                                setattr(row, field, data[field])
                    session.commit()
            with db.session() as session:
                for row in session.scalars(select(Warehouse)).all():
                    if row.status != "online":
                        continue
                    last = row.last_heartbeat_at or row.last_status_at
                    if age_ms(last) <= settings.offline_timeout_s * 1000:
                        continue
                    row.status, row.status_reason, row.updated_at = "offline", "heartbeat_timeout", iso()
                    session.commit()
                    runtime.alert(row.warehouse_id, "EDGE_OFFLINE", f"仓库 {row.warehouse_id} 心跳超时，已离线", "warn")
                    await runtime.warehouse_event(row.warehouse_id, "offline", {"reason": "heartbeat_timeout"})
            with db.session() as session:
                rows = session.scalars(select(RobotSnapshot)).all()
                for row in rows:
                    # 用 AMR 上报时刻判定位姿陈旧，而不是 Cloud 收到 Edge 聚合帧的时刻：
                    # Edge 1 Hz 全量推送会让未运行机器人的旧位姿也持续刷新 received_at。
                    if age_ms(row.updated_at) > settings.robot_offline_s * 1000:
                        runtime.alert(row.warehouse_id, "POSE_STALE", f"AMR {row.robot_id} 位姿数据已失联", "warn", row.robot_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("maintenance iteration failed")
            # Retry credential maintenance on the next tick after a transient broker error.
            last_credential_sweep = 0.0
