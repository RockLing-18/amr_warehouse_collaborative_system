from __future__ import annotations

import hashlib
import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

import yaml
from PIL import Image
from sqlalchemy import select

from ..config import Settings
from ..db import Database, MapVersion, Warehouse
from ..errors import CloudError
from ..timeutil import iso, parse_time, utcnow
from .views import active_map


def _read_pgm(raw: bytes) -> tuple[Image.Image, int, int]:
    """Parse binary/ASCII PGM without relying on optional Netpbm tooling."""
    data = io.BytesIO(raw)
    tokens = []
    while len(tokens) < 4:
        line = data.readline()
        if not line:
            raise ValueError("PGM 头不完整")
        line = line.split(b"#", 1)[0]
        tokens.extend(line.split())
    magic, width, height, maxval = tokens[:4]
    if magic not in (b"P2", b"P5") or not 0 < int(maxval) <= 65535:
        raise ValueError("仅支持 8/16 位 P2/P5 PGM")
    width, height, maxval = int(width), int(height), int(maxval)
    if width * height > 100_000_000:
        raise ValueError("PGM 尺寸过大")
    if magic == b"P2":
        values = [int(x) for x in data.read().split()]
    else:
        sample_bytes = 1 if maxval < 256 else 2
        values_raw = data.read()
        values = (list(values_raw) if sample_bytes == 1 else
                  [values_raw[i] * 256 + values_raw[i + 1] for i in range(0, len(values_raw) - 1, 2)])
    if len(values) != width * height:
        raise ValueError("PGM 像素数量与头不一致")
    image = Image.new("L", (width, height))
    image.putdata([round(v * 255 / maxval) for v in values])
    image = image.point(lambda p: 255 - p)  # ROS: free=white, occupied=black
    return image, width, height


def _pose(value: dict) -> dict:
    return {"x": float(value.get("x", 0)), "y": float(value.get("y", 0)), "yaw": float(value.get("yaw", 0))}


def _gate(raw: dict) -> dict:
    polygon = raw["polygon"]
    axis = [polygon[2][0] - polygon[1][0], polygon[2][1] - polygon[1][1]]
    import math
    l1 = {"x": sum(p[0] for p in polygon[0:2]) / 2, "y": sum(p[1] for p in polygon[0:2]) / 2,
          "yaw": math.atan2(axis[1], axis[0])}
    l2 = {"x": sum(p[0] for p in polygon[2:4]) / 2, "y": sum(p[1] for p in polygon[2:4]) / 2,
          "yaw": math.atan2(-axis[1], -axis[0])}
    wait1, wait2 = raw.get("wait_poses", {}).get("l1", []), raw.get("wait_poses", {}).get("l2", [])
    return {"gate_id": raw["resource_id"], "long_axis_deg": math.degrees(l1["yaw"]),
            "width_m": math.dist(polygon[0], polygon[1]), "l1": l1, "l2": l2,
            "waiting_l1": wait1[0] if wait1 else None, "waiting_l2": wait2[0] if wait2 else None}


# 地图包内文件的默认名。实际名称以 metadata.yaml 的 files 段为准；
# 缺少 metadata.yaml 时回退到这些名字，兼容早期固定文件名的包。
DEFAULT_MAP_FILES = {
    "map": "map.yaml",
    "image": "map.pgm",
    "zone": "zones.yaml",
    "station": "stations.yaml",
    "traffic_gate": "traffic_gates.yaml",
}
_REQUIRED_FILE_KEYS = ("map", "image", "zone", "station")


def _safe_entry(name: object) -> str:
    """metadata.yaml 里的文件名必须是包内相对路径，拒绝绝对路径与 .. 穿越。"""
    text = str(name).strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"metadata.yaml 中的文件路径非法：{name!r}")
    return "/".join(parts)


def _resolve_entry(names: list[str], declared: str) -> str | None:
    """先按声明路径精确匹配，再容忍一层目录前缀（single-root 包）。"""
    if declared in names:
        return declared
    suffix = "/" + declared
    matches = [n for n in names if n.endswith(suffix) and n.count("/") == 1]
    return matches[0] if len(matches) == 1 else None


def _map_entries(archive: zipfile.ZipFile) -> dict[str, str]:
    """按 metadata.yaml 的 files 映射定位包内文件，返回 逻辑键 -> zip 内路径。"""
    names = archive.namelist()
    declared = dict(DEFAULT_MAP_FILES)
    if "metadata.yaml" in names:
        meta = yaml.safe_load(archive.read("metadata.yaml")) or {}
        if not isinstance(meta, dict):
            raise ValueError("metadata.yaml 顶层必须是映射")
        files = meta.get("files")
        if files is None:
            # 兼容 files 段缺失、键直接平铺在顶层的旧写法
            files = {k: meta[k] for k in DEFAULT_MAP_FILES if k in meta}
        if not isinstance(files, dict):
            raise ValueError("metadata.yaml 的 files 必须是映射")
        for key, value in files.items():
            if key in declared and value:
                declared[key] = _safe_entry(value)
    resolved: dict[str, str] = {}
    for key, name in declared.items():
        entry = _resolve_entry(names, name)
        if entry:
            resolved[key] = entry
    missing = [declared[k] for k in _REQUIRED_FILE_KEYS if k not in resolved]
    if missing:
        raise ValueError(f"地图包缺少文件（按 metadata.yaml 声明或默认名）：{', '.join(missing)}")
    return resolved


def parse_map(archive: zipfile.ZipFile) -> dict:
    entries = _map_entries(archive)
    config = yaml.safe_load(archive.read(entries["map"]))
    resolution = float(config["resolution"])
    origin = config["origin"]
    if resolution <= 0 or len(origin) < 2:
        raise ValueError("地图配置的 resolution/origin 无效")
    image, width, height = _read_pgm(archive.read(entries["image"]))
    zones_raw = yaml.safe_load(archive.read(entries["zone"])).get("zones", [])
    zones = [{"zone_id": z["id"], "name": z.get("name", z["id"]), "type": z.get("type", ""),
              "polygon": z.get("polygon", []), "goods_ids": z.get("goods_ids", [])} for z in zones_raw]
    stations = []
    for station in yaml.safe_load(archive.read(entries["station"])).get("stations", []):
        for location in station.get("locations", []):
            stations.append({"station_id": location["id"], "zone_id": station["zone_id"],
                             "type": location.get("type", ""), **location["pose"]})
    gates = []
    gate_present = "traffic_gate" in entries
    if gate_present:
        gates = [_gate(g) for g in (yaml.safe_load(archive.read(entries["traffic_gate"])) or {}).get("traffic_gates", [])]
    catalog = {}
    for zone in zones:
        for goods_id in zone["goods_ids"]:
            entry = catalog.setdefault(goods_id, {"goods_id": goods_id, "zone_ids": []})
            entry["zone_ids"].append(zone["zone_id"])
    return {"resolution": resolution, "origin": {"x": origin[0], "y": origin[1], "yaw": origin[2] if len(origin) > 2 else 0},
            "width": width, "height": height, "zones": zones, "stations": stations,
            "traffic_gates": {"present": gate_present, "gates": gates},
            "goods_catalog": list(catalog.values())}, image


class MapStore:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        settings.map_dir.mkdir(parents=True, exist_ok=True)

    def store(self, wid: str, data: bytes, *, source: str, expected_sha: str | None = None,
              map_version: str | None = None, built_at: str | None = None, notes: str = "") -> tuple[dict, bool]:
        if len(data) > self.settings.map_max_mb * 1024 * 1024:
            raise CloudError(413, "MAP_TOO_LARGE", "地图包超过大小限制")
        sha = hashlib.sha256(data).hexdigest()
        if expected_sha and sha != expected_sha:
            raise CloudError(422, "MAP_INVALID", "地图包 sha256 与声明不一致")
        with self.db.session() as session:
            existing = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.content_sha256 == sha))
            if existing:
                if existing.state != "active":
                    self._activate(session, wid, existing)
                return self.result(existing, True, "skipped", "内容已存在"), True
        with tempfile.TemporaryDirectory(dir=self.settings.data_dir) as tmp:
            tmp_path = Path(tmp)
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    if sum(i.file_size for i in archive.infolist()) > self.settings.map_max_mb * 1024 * 1024 * 4:
                        raise ValueError("地图包解压后超过安全上限")
                    meta, image = parse_map(archive)
            except (ValueError, KeyError, TypeError, yaml.YAMLError, zipfile.BadZipFile) as exc:
                raise CloudError(422, "MAP_INVALID", f"地图包无效：{exc}") from exc
            built = built_at or iso()
            version = map_version or f"{wid}@{built}"
            folder = self.settings.map_dir / hashlib.sha256(f"{wid}:{version}".encode()).hexdigest()
            folder.mkdir(parents=True, exist_ok=True)
            zip_path = folder / "map.zip"
            png_path = folder / "map.png"
            zip_path.write_bytes(data)
            image.save(png_path)
            with self.db.session() as session:
                # Recheck after parsing to make concurrent duplicate uploads idempotent.
                existing = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.content_sha256 == sha))
                if existing:
                    return self.result(existing, True, "skipped", "内容已存在"), True
                session.query(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.state == "active").update({"state": "superseded"})
                row = MapVersion(warehouse_id=wid, map_version=version, content_sha256=sha, built_at=built,
                                 size_bytes=len(data), source=source, state="active", sync_state="idle",
                                 received_at=iso(), notes=notes, file_path=str(zip_path), png_path=str(png_path),
                                 meta_json=json.dumps(meta, ensure_ascii=False))
                session.add(row)
                warehouse = session.get(Warehouse, wid)
                if warehouse:
                    warehouse.map_version, warehouse.map_sha256 = version, sha
                    warehouse.updated_at = iso()
                try:
                    session.commit()
                except IntegrityError:
                    session.rollback()
                    duplicate = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid,
                                                                        MapVersion.content_sha256 == sha))
                    return self.result(duplicate, True, "skipped", "内容已存在"), True
                return self.result(row, False, "pending"), False

    @staticmethod
    def result(row: MapVersion, deduplicated: bool, sync_state: str, note: str = "") -> dict:
        return {"map_version": row.map_version, "sha256": row.content_sha256, "size_bytes": row.size_bytes,
                "deduplicated": deduplicated, "sync": {"state": sync_state, "notified_at": None, "note": note}}

    @staticmethod
    def _activate(session, wid: str, target: MapVersion) -> None:
        session.query(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.state == "active").update({"state": "superseded"})
        target.state, target.sync_state = "active", "idle"
        warehouse = session.get(Warehouse, wid)
        if warehouse:
            warehouse.map_version, warehouse.map_sha256 = target.map_version, target.content_sha256
        session.commit()

    def activate(self, wid: str, version: str) -> dict:
        with self.db.session() as session:
            target = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.map_version == version))
            if not target:
                raise CloudError(404, "NOT_FOUND", "地图版本不存在")
            if target.state == "active":
                return self.result(target, True, "skipped", "该版本已生效")
            self._activate(session, wid, target)
            return self.result(target, False, "pending")

    def metadata(self, wid: str) -> dict:
        with self.db.session() as session:
            row = active_map(session, wid)
            if not row:
                raise CloudError(404, "NOT_FOUND", "仓库暂无地图")
            meta = json.loads(row.meta_json)
            return {"warehouse_id": wid, "map_version": row.map_version, "sha256": row.content_sha256,
                    "built_at": row.built_at, "received_at": row.received_at,
                    "image_url": f"/api/v1/warehouses/{wid}/map/image.png",
                    "sync_state": row.sync_state, **meta}

    def image(self, wid: str, etag: str | None) -> tuple[bytes, str] | None:
        with self.db.session() as session:
            row = active_map(session, wid)
            if not row:
                raise CloudError(404, "NOT_FOUND", "仓库暂无地图")
            path = Path(row.png_path)
            if not path.exists():
                raise CloudError(404, "NOT_FOUND", "地图底图缺失，请重新上传")
            if etag and etag.strip('"') == row.content_sha256:
                return None
            return path.read_bytes(), row.content_sha256

    def download(self, wid: str, version: str) -> tuple[Path, str, str]:
        with self.db.session() as session:
            row = session.scalar(select(MapVersion).where(MapVersion.warehouse_id == wid, MapVersion.map_version == version))
            if not row:
                raise CloudError(404, "NOT_FOUND", "地图版本不存在")
            path = Path(row.file_path)
            if not path.exists():
                raise CloudError(404, "NOT_FOUND", "地图文件缺失")
            return path, row.content_sha256, row.map_version

    def versions(self, wid: str) -> list[dict]:
        with self.db.session() as session:
            rows = session.scalars(select(MapVersion).where(MapVersion.warehouse_id == wid).order_by(MapVersion.received_at.desc()).limit(20)).all()
            return [{k: getattr(row, k) for k in ("map_version", "content_sha256", "size_bytes", "built_at", "received_at", "source", "state", "notes")}
                    | {"sha256": row.content_sha256} for row in rows]
