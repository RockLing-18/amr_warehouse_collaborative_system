import os
import glob
import math
import yaml

from config import (
    REQUIRED_WAREHOUSE_FILES,
    OPTIONAL_WAREHOUSE_FILES,
    TRAFFIC_GATE_VALIDATION,
)


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p, q, r):
    return (
        min(p[0], r[0]) <= q[0] <= max(p[0], r[0])
        and min(p[1], r[1]) <= q[1] <= max(p[1], r[1])
    )


def _segments_intersect(p1, p2, p3, p4):
    d1 = _cross(p3, p4, p1)
    d2 = _cross(p3, p4, p2)
    d3 = _cross(p1, p2, p3)
    d4 = _cross(p1, p2, p4)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    ):
        return True
    if d1 == 0 and _on_segment(p3, p4, p1):
        return True
    if d2 == 0 and _on_segment(p3, p4, p2):
        return True
    if d3 == 0 and _on_segment(p1, p2, p3):
        return True
    if d4 == 0 and _on_segment(p1, p2, p4):
        return True
    return False


def _dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def _polygon_area(poly):
    if len(poly) < 3:
        return 0.0
    s = 0.0
    for i in range(len(poly)):
        j = (i + 1) % len(poly)
        s += poly[i][0] * poly[j][1] - poly[j][0] * poly[i][1]
    return abs(s) / 2.0


def _is_convex(poly):
    if len(poly) < 3:
        return False
    sign = 0
    for i in range(len(poly)):
        p = poly[i]
        q = poly[(i + 1) % len(poly)]
        r = poly[(i + 2) % len(poly)]
        c = _cross(p, q, r)
        if abs(c) < 1e-9:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def _point_line_distance(p, a, b):
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    if dx == 0 and dy == 0:
        return _dist(p, a)
    return abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / math.hypot(dx, dy)


def validate_traffic_gates(warehouse_dir):
    path = os.path.join(warehouse_dir, "traffic_gates.yaml")
    if not os.path.exists(path):
        return True
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except Exception as e:
        print(f"[ERROR] traffic_gates.yaml parse failed:{e}")
        return False

    gates = (data or {}).get("traffic_gates", [])
    if not isinstance(gates, list) or not gates:
        print("[ERROR] traffic_gates empty")
        return False

    walls = []
    walls_path = os.path.join(warehouse_dir, "walls.yaml")
    if os.path.exists(walls_path):
        try:
            with open(walls_path, "r", encoding="utf-8") as f:
                wall_data = yaml.safe_load(f)
            for wall in (wall_data or {}).get("walls", []):
                line = wall.get("line")
                if isinstance(line, list) and len(line) == 2:
                    walls.append((tuple(line[0]), tuple(line[1])))
        except Exception as e:
            print(f"[WARN] walls.yaml parse failed:{e}")

    cfg = TRAFFIC_GATE_VALIDATION
    ids = {}
    ok = True

    for gi, gate in enumerate(gates):
        if not isinstance(gate, dict):
            print(f"[ERROR] traffic_gates[{gi}] is not a map")
            ok = False
            continue
        rid = gate.get("resource_id")
        if not rid:
            print(f"[ERROR] traffic_gates[{gi}] missing resource_id")
            ok = False
            continue
        if rid in ids:
            print(f"[ERROR] duplicate resource_id:{rid}")
            ok = False
        ids[rid] = True

        poly = gate.get("polygon")
        if not isinstance(poly, list) or len(poly) != 4:
            print(f"[ERROR] {rid} polygon must be 4 points")
            ok = False
            continue
        pts = [tuple(p) for p in poly]
        if len(set(pts)) != 4:
            print(f"[ERROR] {rid} polygon has duplicate points")
            ok = False
        if _polygon_area(pts) <= 1e-6:
            print(f"[ERROR] {rid} polygon area <= 0")
            ok = False
        if not _is_convex(pts):
            print(f"[ERROR] {rid} polygon not convex")
            ok = False

        e0 = _dist(pts[0], pts[1])
        e1 = _dist(pts[1], pts[2])
        e2 = _dist(pts[2], pts[3])
        if not (e0 < e1 and e2 < e1):
            print(f"[WARN] {rid} point order: P1->P2 should be long axis (len={e1:.2f})")
        if abs(e0 - e2) > max(e0, e2) * 0.3:
            print(f"[WARN] {rid} end edges length differ: L1={e0:.2f} L2={e2:.2f}")

        axis = (pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
        alen = math.hypot(*axis)
        if alen > 1e-6:
            for name, a, b in [("L1", pts[0], pts[1]), ("L2", pts[2], pts[3])]:
                edge = (b[0] - a[0], b[1] - a[1])
                elen = math.hypot(*edge)
                if elen > 1e-6:
                    cos_v = abs(axis[0] * edge[0] + axis[1] * edge[1]) / (alen * elen)
                    if cos_v > 0.3:
                        print(f"[WARN] {rid} end edge {name} not perpendicular to long axis (cos={cos_v:.2f})")

        if e1 < cfg["min_l_pull"]:
            print(f"[WARN] {rid} L_pull={e1:.2f} < min {cfg['min_l_pull']} (TBD)")

        width = min(
            _point_line_distance(pts[3], pts[1], pts[2]),
            _point_line_distance(pts[0], pts[1], pts[2]),
        )
        if width < cfg["vehicle_width"] + cfg["channel_width_margin"]:
            print(f"[WARN] {rid} channel width={width:.2f} too narrow (TBD)")

        wp = gate.get("wait_poses")
        if not isinstance(wp, dict):
            print(f"[ERROR] {rid} missing wait_poses")
            ok = False
            continue
        cx = sum(p[0] for p in pts) / 4.0
        cy = sum(p[1] for p in pts) / 4.0
        ax = pts[2][0] - pts[1][0]
        ay = pts[2][1] - pts[1][1]
        for side in ("l1", "l2"):
            poses = wp.get(side)
            if not isinstance(poses, list) or len(poses) < 1:
                print(f"[ERROR] {rid} wait_poses.{side} must have >=1 pose")
                ok = False
                continue
            sp = [tuple((p.get("x", 0), p.get("y", 0))) for p in poses if isinstance(p, dict)]
            for (px, py) in sp:
                s = (px - cx) * ax + (py - cy) * ay
                if side == "l1" and s >= 0:
                    print(f"[WARN] {rid} wait_poses.l1 pose ({px:.2f},{py:.2f}) on wrong side (s={s:.2f})")
                if side == "l2" and s <= 0:
                    print(f"[WARN] {rid} wait_poses.l2 pose ({px:.2f},{py:.2f}) on wrong side (s={s:.2f})")
            for i in range(len(sp) - 1):
                d = _dist(sp[i], sp[i + 1])
                if d < cfg["vehicle_width"] + cfg["d_queue_spacing"]:
                    print(f"[WARN] {rid} wait_poses.{side} adjacent spacing={d:.2f} too small (TBD)")

        edges = [
            (pts[0], pts[1]),
            (pts[1], pts[2]),
            (pts[2], pts[3]),
            (pts[3], pts[0]),
        ]
        for wa, wb in walls:
            for a, b in edges:
                if _segments_intersect(a, b, wa, wb):
                    print(f"[ERROR] {rid} polygon edge crosses wall line")
                    ok = False

    print(f"[INFO] traffic_gates validation: {'ok' if ok else 'FAILED'}")
    print("[INFO] traffic_gates rule#6 (公共通道/分叉点重叠) not computed: TBD")
    return ok


def find_map_yaml(map_dir):
    candidates = []
    candidates.extend(sorted(glob.glob(os.path.join(map_dir, "*.yaml"))))
    candidates.extend(sorted(glob.glob(os.path.join(map_dir, "*.yml"))))
    if not candidates:
        return None
    return candidates[0]


def load_map_image_name(map_yaml_path):
    try:
        with open(map_yaml_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data.get("image", "") if isinstance(data, dict) else ""
    except Exception:
        return ""


def discover_warehouse_files(warehouse_dir):
    map_dir = os.path.join(warehouse_dir, "map")
    map_yaml_path = find_map_yaml(map_dir)
    if not map_yaml_path:
        print(f"[ERROR] map yaml not found in {map_dir}")
        return None

    image_name = load_map_image_name(map_yaml_path)
    if not image_name:
        print(f"[ERROR] map yaml missing image field:{map_yaml_path}")
        return None

    image_path = os.path.join(map_dir, image_name)
    if not os.path.exists(image_path):
        print(f"[ERROR] map image not found:{image_path}")
        return None

    files = {
        "map_yaml": os.path.basename(map_yaml_path),
        "map_image": image_name,
    }

    for file in REQUIRED_WAREHOUSE_FILES:
        file_path = os.path.join(warehouse_dir, file)
        if not os.path.exists(file_path):
            print(f"[ERROR] missing warehouse file:{file_path}")
            return None
        key = file.replace(".yaml", "")
        files[key] = file

    for file in OPTIONAL_WAREHOUSE_FILES:
        file_path = os.path.join(warehouse_dir, file)
        key = file.replace(".yaml", "")
        files[key] = file if os.path.exists(file_path) else None

    return files


def validate_warehouse_directory(warehouse_dir):
    if not os.path.exists(warehouse_dir):
        print(f"[ERROR] warehouse directory not exist:{warehouse_dir}")
        return False

    files = discover_warehouse_files(warehouse_dir)
    if files is None:
        return False

    print(f"[OK] map yaml: {files['map_yaml']}")
    print(f"[OK] map image: {files['map_image']}")
    for name in ["zones", "stations", "walls"]:
        print(f"[OK] {files[name]}")
    if files.get("traffic_gates"):
        print(f"[OK] traffic_gates: {files['traffic_gates']}")
        if not validate_traffic_gates(warehouse_dir):
            return False
    else:
        print("[INFO] traffic_gates: not present (no narrow zones, skip)")
    return True
