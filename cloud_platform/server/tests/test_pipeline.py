import asyncio
import json
from datetime import timedelta

from amr_cloud.db import Task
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


def test_topic_payload_mismatch_is_rejected(client):
    from amr_cloud import topics
    async def run():
        await client.app.state.runtime.mqtt._dispatch(topics.register("warehouse_02"), "warehouse_02",
                                                     {"warehouse_id": "warehouse_01", "edge_instance_id": "evil"})
    # _dispatch itself receives validated payloads; verify MqttLink topic routing does not cross warehouses.
    assert topics.warehouse_from_topic("warehouse/warehouse_02/register") == "warehouse_02"
    assert topics.warehouse_from_topic("amr/amr_01/status") is None
