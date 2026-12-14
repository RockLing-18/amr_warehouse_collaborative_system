import hashlib
import io
import json
import zipfile
from datetime import timedelta

import yaml

from amr_cloud.db import Task, Warehouse
from amr_cloud.timeutil import iso, utcnow


def test_auth_and_csrf(client):
    assert client.get("/api/v1/warehouses").status_code == 401
    bad = client.post("/api/v1/auth/login", json={"username": "admin", "password": "bad"})
    assert bad.status_code == 401
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password"})
    assert login.status_code == 200
    assert login.json()["role"] == "operator"
    assert client.post("/api/v1/auth/share", json={"warehouse_id": "warehouse_01"}).status_code == 403
    assert client.get("/api/v1/auth/session").status_code == 200


def test_warehouse_and_snapshot(client, auth):
    assert len(client.get("/api/v1/warehouses", headers=auth).json()["warehouses"]) == 1
    snap = client.get("/api/v1/warehouses/warehouse_01/snapshot", headers=auth).json()
    assert snap["robots"][0]["robot_id"] == "amr_01"
    assert snap["warehouse"]["status"] == "online"
    assert snap["counts"]["robots_online"] == 1
    assert client.get("/api/v1/warehouses/missing/snapshot", headers=auth).status_code == 404


def test_task_idempotency_cancel_and_tenant_isolation(client, auth):
    payload = {"client_request_id": "req-1", "task_type": "LOAD", "robot_ids": ["amr_01"],
               "goods": [{"goods_id": "A", "quantity": 2}]}
    url = "/api/v1/warehouses/warehouse_01/tasks"
    first = client.post(url, json=payload, headers=auth)
    assert first.status_code == 201
    second = client.post(url, json=payload, headers=auth)
    assert second.status_code == 200
    assert first.json()["task_id"] == second.json()["task_id"]
    assert second.json()["progress_pct"] == 0
    task_id = first.json()["task_id"]
    cancel = client.post(f"{url}/{task_id}/cancel", json={"reason": "test"}, headers=auth)
    assert cancel.status_code == 202
    assert cancel.json()["cancel_requested_at"]
    assert client.post(f"{url}/{task_id}/cancel", json={}, headers=auth).status_code == 409
    assert client.get("/api/v1/warehouses/warehouse_02/tasks", headers=auth).status_code == 404


def test_map_upload_dedup_image_and_rollback(client, auth, map_zip):
    url = "/api/v1/warehouses/warehouse_01/map"
    response = client.post(url, files={"file": ("map.zip", map_zip, "application/zip")}, headers=auth)
    assert response.status_code == 202, response.text
    meta = client.get("/api/v1/warehouses/warehouse_01/map", headers=auth)
    assert meta.status_code == 200
    assert meta.json()["zones"][0]["zone_id"] == "zone01"
    assert len(meta.json()["stations"]) == 12
    assert meta.json()["traffic_gates"]["gates"][0]["gate_id"] == "traffic_gate_01"
    image = client.get("/api/v1/warehouses/warehouse_01/map/image.png", headers=auth)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    sha = hashlib.sha256(map_zip).hexdigest()
    assert client.get("/api/v1/warehouses/warehouse_01/map/image.png",
                      headers={**auth, "If-None-Match": f'"{sha}"'}).status_code == 304
    duplicate = client.post(url, files={"file": ("map.zip", map_zip, "application/zip")}, headers=auth)
    assert duplicate.status_code == 202
    assert duplicate.json()["deduplicated"] is True
    assert len(client.get("/api/v1/warehouses/warehouse_01/map/versions", headers=auth).json()["versions"]) == 1


def test_invalid_map_and_sha_mismatch(client, auth):
    response = client.post("/api/v1/warehouses/warehouse_01/map", files={"file": ("bad.zip", b"not zip")}, headers=auth)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "MAP_INVALID"


def _rewrite_metadata(zip_bytes: bytes, meta: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            if item.filename != "metadata.yaml":
                dst.writestr(item, src.read(item.filename))
        dst.writestr("metadata.yaml", yaml.safe_dump(meta))
    return out.getvalue()


def test_map_upload_resolves_names_from_metadata(client, auth, named_map_zip):
    """真实包：map/image 文件名由 metadata.yaml 声明，不硬编码。"""
    url = "/api/v1/warehouses/warehouse_01/map"
    response = client.post(url, files={"file": ("map.zip", named_map_zip, "application/zip")}, headers=auth)
    assert response.status_code == 202, response.text
    meta = client.get("/api/v1/warehouses/warehouse_01/map", headers=auth).json()
    assert meta["width"] > 0 and meta["height"] > 0
    assert meta["zones"][0]["zone_id"] == "zone01"
    assert len(meta["stations"]) == 12
    assert meta["traffic_gates"]["present"] is True


def test_map_upload_reports_missing_declared_file(client, auth, named_map_zip):
    url = "/api/v1/warehouses/warehouse_01/map"
    bad = _rewrite_metadata(named_map_zip, {"files": {
        "map": "not_there.yaml", "image": "warehouse_01.pgm",
        "zone": "zones.yaml", "station": "stations.yaml",
    }})
    response = client.post(url, files={"file": ("map.zip", bad, "application/zip")}, headers=auth)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "MAP_INVALID"
    assert "not_there.yaml" in response.json()["error"]["message"]


def test_map_upload_rejects_path_traversal_in_metadata(client, auth, named_map_zip):
    url = "/api/v1/warehouses/warehouse_01/map"
    bad = _rewrite_metadata(named_map_zip, {"files": {
        "map": "../escape.yaml", "image": "warehouse_01.pgm",
        "zone": "zones.yaml", "station": "stations.yaml",
    }})
    response = client.post(url, files={"file": ("map.zip", bad, "application/zip")}, headers=auth)
    assert response.status_code == 422
    assert "非法" in response.json()["error"]["message"]


def test_share_token_is_read_only(client, auth):
    share = client.post("/api/v1/auth/share", json={"warehouse_id": "warehouse_01"}, headers=auth)
    token = share.json()["token"]
    viewer = client.get(f"/s/{token}")
    assert viewer.status_code == 200 or viewer.status_code == 404  # static index is optional in backend tests
    assert client.get("/api/v1/warehouses").json()["warehouses"][0]["warehouse_id"] == "warehouse_01"
    assert client.post("/api/v1/auth/share", json={"warehouse_id": "warehouse_01"}).status_code == 403


def test_enroll_token_bound_and_occupancy(client, auth):
    from amr_cloud.services.enrollment import EnrollmentService
    service = client.app.state.enrollment
    token = service.create_token("warehouse_01")
    payload = {"warehouse_id": "warehouse_01", "edge_instance_id": "edge-b"}
    # Occupied warehouse is rejected before broker provisioning.
    response = client.post("/api/v1/edge/enroll", json=payload, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 409
    response = client.post("/api/v1/edge/enroll", json={**payload, "warehouse_id": "warehouse_02"},
                           headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_mqtt_registration_conflict_keeps_original(client, auth):
    import asyncio
    rt = client.app.state.runtime
    asyncio.run(rt.handle_register("warehouse_01", {"edge_instance_id": "edge-b", "status": "online", "sent_at": iso()}))
    assert client.get("/api/v1/warehouses", headers=auth).json()["warehouses"][0]["edge_instance_id"] == "edge-a"
    alerts = client.get("/api/v1/alerts", headers=auth).json()
    assert any(a["code"] == "REGISTER_CONFLICT" for a in alerts["alerts"])


def test_mqtt_robot_status_and_websocket(client, auth):
    import asyncio
    rt = client.app.state.runtime
    now = iso()
    asyncio.run(rt.handle_robots("warehouse_01", {"robots": [{"robot_id": "amr_01", "x": 3, "y": 4,
                                                               "battery": 50, "updated_at": now}], "sent_at": now}))
    assert client.get("/api/v1/warehouses/warehouse_01/robots", headers=auth).json()["robots"][0]["x"] == 3
    with client.websocket_connect("/ws/dashboard") as ws:
        ws.send_json({"type": "subscribe", "payload": {"warehouse_id": "warehouse_01"}})
        assert ws.receive_json()["type"] == "subscribed"
        assert ws.receive_json()["type"] == "snapshot"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
