import io
import sys
import zipfile
from pathlib import Path

import pytest
import yaml
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[1]))
from amr_cloud.app import create_app
from amr_cloud.config import Settings
from amr_cloud.db import RobotSnapshot, Warehouse
from amr_cloud.timeutil import iso


@pytest.fixture
def app(tmp_path):
    settings = Settings(
        db_url=f"sqlite:///{tmp_path / 'cloud.db'}", data_dir=tmp_path / "data",
        web_dist=tmp_path / "web", session_secret="test-secret-that-is-long-enough-123456",
        admin_password_hash=PasswordHasher().hash("test-password"), secure_cookies=False,
        cors_origins=[], mqtt_tls=False,
    )
    application = create_app(settings)
    with application.state.db.session() as session:
        session.add(Warehouse(warehouse_id="warehouse_01", display_name="测试仓", edge_instance_id="edge-a",
                              status="online", last_heartbeat_at=iso(), registered_at=iso(), updated_at=iso()))
        session.add(RobotSnapshot(warehouse_id="warehouse_01", robot_id="amr_01", state="IDLE", battery=80,
                                  x=1, y=2, yaw=0, updated_at=iso(), received_at=iso()))
        session.commit()
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def auth(client):
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password"})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@pytest.fixture
def map_zip(tmp_path):
    data = Path(__file__).parents[3] / "data" / "warehouse_01"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for source, target in [("map/warehouse_01.pgm", "map.pgm")]:
            archive.write(data / source, target)
        archive.writestr("map.yaml", yaml.safe_dump({"resolution": 0.05, "origin": [-6.02, -5.48, 0]}))
        archive.write(data / "zones.yaml", "zones.yaml")
        archive.write(data / "stations.yaml", "stations.yaml")
        archive.write(data / "traffic_gates.yaml", "traffic_gates.yaml")
    return buffer.getvalue()


@pytest.fixture
def named_map_zip(tmp_path):
    """真实地图包：文件名由 metadata.yaml 的 files 段声明（非固定名）。"""
    data = Path(__file__).parents[3] / "data" / "warehouse_01"
    meta = yaml.safe_load((data / "metadata.yaml").read_text(encoding="utf-8"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for source in ("map/warehouse_01.pgm", "map/warehouse_01.yaml"):
            archive.write(data / source, Path(source).name)
        for name in ("zones.yaml", "stations.yaml", "traffic_gates.yaml", "walls.yaml"):
            archive.write(data / name, name)
        archive.writestr("metadata.yaml", yaml.safe_dump(meta))
    return buffer.getvalue()
