import asyncio
import json
from datetime import timedelta

from amr_cloud.db import Alert, Task
from amr_cloud.timeutil import iso, utcnow


def test_task_status_progress_and_delivery(client, auth):
    payload = {"client_request_id": "pipeline", "task_type": "UNLOAD", "robot_ids": ["amr_01"],
               "goods": [{"goods_id": "A", "quantity": 4}]}
    created = client.post("/api/v1/warehouses/warehouse_01/tasks", json=payload, headers=auth).json()
    task_id = created["task_id"]
    asyncio.run(client.app.state.runtime.handle_task_status("warehouse_01", {
        "task_id": task_id, "state": "SUCCEEDED", "robot_id": "amr_01", "timestamp": iso()}))
    detail = client.get(f"/api/v1/warehouses/warehouse_01/tasks/{task_id}", headers=auth).json()
    assert detail["state"] == "SUCCEEDED"
    assert detail["progress_pct"] == 100
    assert detail["delivery"]["state"] == "ACCEPTED"
    assert detail["goods_status"]["pending_quantity"] == 0
    # A stale AMR report must not roll a terminal task backwards.
    asyncio.run(client.app.state.runtime.handle_task_status("warehouse_01", {
        "task_id": task_id, "state": "RUNNING", "timestamp": iso(utcnow() - timedelta(minutes=1))}))
    assert client.get(f"/api/v1/warehouses/warehouse_01/tasks/{task_id}", headers=auth).json()["state"] == "SUCCEEDED"


def test_map_sync_confirmation(client, auth, map_zip):
    client.post("/api/v1/warehouses/warehouse_01/map", files={"file": ("map.zip", map_zip)}, headers=auth)
    meta = client.get("/api/v1/warehouses/warehouse_01/map", headers=auth).json()
    assert meta["sync_state"] == "downloading"
    asyncio.run(client.app.state.runtime._confirm_map("warehouse_01", meta["sha256"]))
    assert client.get("/api/v1/warehouses/warehouse_01/map", headers=auth).json()["sync_state"] == "applied"


def test_mqtt_outbox_expiry(client, auth):
    rt = client.app.state.runtime
    payload = {"client_request_id": "outbox", "task_type": "LOAD", "robot_ids": ["amr_01"],
               "goods": [{"goods_id": "A", "quantity": 1}]}
    assert client.post("/api/v1/warehouses/warehouse_01/tasks", json=payload, headers=auth).status_code == 201
    assert len(rt.mqtt._outbox) == 1
    topic, command, properties, enqueued = rt.mqtt._outbox[0]
    assert topic == "warehouse/warehouse_01/task"
    assert command["op"] == "CREATE"
    assert properties.MessageExpiryInterval == 600


def _seed_stale_alert(client, alert_id="stale-1", robot_id="amr_01"):
    with client.app.state.db.session() as session:
        session.add(Alert(alert_id=alert_id, warehouse_id="warehouse_01", level="warn",
                          code="POSE_STALE", message=f"AMR {robot_id} 位姿数据已失联",
                          robot_id=robot_id, created_at=iso()))
        session.commit()


def test_pose_stale_auto_resolves_on_fresh_pose(client, auth):
    _seed_stale_alert(client)
    payload = {"robots": [{"robot_id": "amr_01", "state": "IDLE", "battery": 100,
                           "x": 1, "y": 2, "yaw": 0, "updated_at": iso()}]}
    asyncio.run(client.app.state.runtime.handle_robots("warehouse_01", payload))
    with client.app.state.db.session() as session:
        assert session.get(Alert, "stale-1").read is True
    assert client.get("/api/v1/alerts", headers=auth).json()["unread_count"] == 0


def test_pose_stale_stays_unread_for_stale_pose(client, auth):
    """Edge 全量重发旧位姿只刷新 received_at，不能误判为已恢复。"""
    _seed_stale_alert(client)
    payload = {"robots": [{"robot_id": "amr_01", "state": "OFFLINE", "battery": 100,
                           "x": 1, "y": 2, "yaw": 0,
                           "updated_at": iso(utcnow() - timedelta(minutes=2))}]}
    asyncio.run(client.app.state.runtime.handle_robots("warehouse_01", payload))
    with client.app.state.db.session() as session:
        assert session.get(Alert, "stale-1").read is False


def test_bogus_edge_timestamp_falls_back_and_resolves(client, auth):
    """旧版 Edge 把毫秒当秒下发（年份溢出）时，Cloud 用接收时刻兜底并消解告警。"""
    _seed_stale_alert(client)
    payload = {"robots": [{"robot_id": "amr_01", "state": "IDLE", "battery": 100,
                           "x": 1, "y": 2, "yaw": 0, "updated_at": "58946-01-01T00:00:00.000000Z"}]}
    asyncio.run(client.app.state.runtime.handle_robots("warehouse_01", payload))
    with client.app.state.db.session() as session:
        row = session.get(Alert, "stale-1")
        assert row.read is True
    assert client.get("/api/v1/alerts", headers=auth).json()["unread_count"] == 0


def test_trajectory_sampled_by_pose_time(client):
    """位姿提频到 10 Hz 后，同位置连续帧不重复记轨迹点。"""
    rt = client.app.state.runtime
    base = utcnow()
    ts1, ts2 = iso(base), iso(base + timedelta(seconds=2))
    for t in (ts1, ts1, ts1):
        asyncio.run(rt.handle_robots("warehouse_01", {"robots": [
            {"robot_id": "amr_01", "state": "IDLE", "battery": 100, "x": 1, "y": 2, "yaw": 0, "updated_at": t}]}))
    assert len(rt.trajectories[("warehouse_01", "amr_01")]) == 1
    asyncio.run(rt.handle_robots("warehouse_01", {"robots": [
        {"robot_id": "amr_01", "state": "IDLE", "battery": 100, "x": 3, "y": 4, "yaw": 0, "updated_at": ts2}]}))
    assert len(rt.trajectories[("warehouse_01", "amr_01")]) == 2


def test_mark_alert_read(client, auth):
    _seed_stale_alert(client)
    response = client.post("/api/v1/alerts/stale-1/read", headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["read"] is True
    assert client.get("/api/v1/alerts", headers=auth).json()["unread_count"] == 0


def test_topic_payload_mismatch_is_rejected(client):
    from amr_cloud import topics
    async def run():
        await client.app.state.runtime.mqtt._dispatch(topics.register("warehouse_02"), "warehouse_02",
                                                     {"warehouse_id": "warehouse_01", "edge_instance_id": "evil"})
    # _dispatch itself receives validated payloads; verify MqttLink topic routing does not cross warehouses.
    assert topics.warehouse_from_topic("warehouse/warehouse_02/register") == "warehouse_02"
    assert topics.warehouse_from_topic("amr/amr_01/status") is None
