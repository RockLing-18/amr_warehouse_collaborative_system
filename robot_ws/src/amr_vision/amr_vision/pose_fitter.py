"""RANSAC 平面 → 平面内最小外接矩形 → 箱体 6D（纯函数，不依赖 ROS）.

输入点云已在 base_link 系下（z 轴朝上，重力方向已知，箱体竖直放置）：
  1) RANSAC 找主平面（点数最多的平面），SVD 精修法向，法向朝相机一侧；
  2) 判别主平面类型：
     - 侧面（法向接近水平，|tilt| ≤ max_face_tilt_deg）：平面内 u=水平方向、v=up；
     - 顶面（法向接近 +z，|tilt| ≥ 90-max_face_tilt_deg）：平面内 u=+x、v=+y；
     - 介于两者之间 → 视为斜视/非箱面，拒绝（LOW_CONFIDENCE）；
  3) 内点投影到平面基底做 cv2.minAreaRect，得到面中心与两条边长；
  4) 边长与 box_size 一致性检查；面中心沿 -法向退 box_size/2 得箱体几何中心；
  5) 绕世界 up 有 4 重对称（立方体）：有 hint yaw 时取最接近者，否则取确定性默认轴。
"""

from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np

from .params import (METHOD_PLANE_RECT, REASON_LOW_CONFIDENCE, REASON_OK,
                     VisionParams)

UP = np.array([0.0, 0.0, 1.0], dtype=np.float64)


@dataclass
class Plane:
    normal: np.ndarray          # 单位法向（朝相机一侧由调用方再定向）
    point: np.ndarray           # 平面上一点（内点质心）
    inlier_mask: np.ndarray     # bool N
    inlier_ratio: float


@dataclass
class PoseFit:
    success: bool
    reason: str
    center: Optional[np.ndarray] = None       # (3,) base_link
    rotation: Optional[np.ndarray] = None     # 3x3，列 = 箱体 x/y/z 轴
    edge_lengths: Tuple[float, float] = (0.0, 0.0)
    inlier_count: int = 0
    plane_inlier_ratio: float = 0.0
    confidence: float = 0.0
    method: str = METHOD_PLANE_RECT
    detail: str = ''
    face_kind: str = ''                       # 'side' | 'top'

    def yaw(self) -> float:
        if self.rotation is None:
            return float('nan')
        return float(np.arctan2(self.rotation[1, 0], self.rotation[0, 0]))


def _normalize(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < 1e-12:
        return np.zeros_like(v)
    return v / n


def ransac_plane(points: np.ndarray, thresh: float, iters: int,
                 seed: int = 0) -> Optional[Plane]:
    """RANSAC 拟合平面并用内点 SVD 精修；失败返回 None。"""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n < 3:
        return None
    rng = np.random.default_rng(int(seed))
    best_mask = None
    best_count = -1
    for _ in range(max(1, int(iters))):
        idx = rng.choice(n, size=3, replace=False)
        p0, p1, p2 = pts[idx[0]], pts[idx[1]], pts[idx[2]]
        normal = np.cross(p1 - p0, p2 - p0)
        norm = float(np.linalg.norm(normal))
        if norm < 1e-9:
            continue
        normal = normal / norm
        d = np.abs((pts - p0) @ normal)
        mask = d <= thresh
        count = int(np.count_nonzero(mask))
        if count > best_count:
            best_count = count
            best_mask = mask
    if best_mask is None or best_count < 3:
        return None

    # SVD 精修两次（内点 → 平面 → 重新取内点）
    mask = best_mask
    normal = np.zeros(3)
    centroid = np.zeros(3)
    for _ in range(2):
        inl = pts[mask]
        if len(inl) < 3:
            return None
        centroid = inl.mean(axis=0)
        centered = inl - centroid
        try:
            _, _, vt = np.linalg.svd(centered, full_matrices=False)
        except np.linalg.LinAlgError:
            return None
        normal = _normalize(vt[-1])
        if not np.any(normal):
            return None
        d = np.abs((pts - centroid) @ normal)
        mask = d <= thresh

    count = int(np.count_nonzero(mask))
    if count < 3:
        return None
    return Plane(normal=normal, point=centroid, inlier_mask=mask,
                 inlier_ratio=float(count) / float(n))


def _rect_edges_and_center(inl: np.ndarray, origin: np.ndarray,
                           axis_u: np.ndarray, axis_v: np.ndarray,
                           trim_gate: float):
    """内点投影到 (axis_u, axis_v) 平面，去掉离群点后做 minAreaRect。

    关键：RANSAC 内点里仍可能混入落在平面厚度带内的杂点（深度噪声离群、邻箱边缘），
    直接 minAreaRect 会被单个远离箱面的点拉爆矩形。用中位数中心 + 已知边长做门限
    （trim_gate 默认 0.9×box_size；旋转方块在平面轴上的最大半展宽为 0.0707 m < 0.09 m）
    剥掉核心区外的点，再拟合矩形。

    返回 (center_3d, e1_3d, e2_3d, w, h, kept)：e1/e2 为矩形两条边的单位方向（平面内），
    kept 为保留的核心点布尔掩膜（供调用方重算内点统计）。
    """
    a = (inl - origin) @ axis_u
    b = (inl - origin) @ axis_v
    a_med = float(np.median(a))
    b_med = float(np.median(b))
    kept = (np.abs(a - a_med) <= trim_gate) & (np.abs(b - b_med) <= trim_gate)
    if int(np.count_nonzero(kept)) < 10:
        kept = np.ones(len(a), dtype=bool)
    rect_pts = np.stack([a[kept], b[kept]], axis=1).astype(np.float32)
    rect = cv2.minAreaRect(rect_pts)
    (cx, cy), (w, h), _ = rect
    corners = cv2.boxPoints(rect)  # 4x2，相邻角点顺序相连
    center_3d = origin + axis_u * float(cx) + axis_v * float(cy)
    e1_2d = corners[1] - corners[0]
    e2_2d = corners[2] - corners[1]
    e1_n = float(np.linalg.norm(e1_2d))
    e2_n = float(np.linalg.norm(e2_2d))
    if e1_n < 1e-9 or e2_n < 1e-9:
        return center_3d, None, None, float(w), float(h), kept
    e1_2d = e1_2d / e1_n
    e2_2d = e2_2d / e2_n
    e1_3d = axis_u * float(e1_2d[0]) + axis_v * float(e1_2d[1])
    e2_3d = axis_u * float(e2_2d[0]) + axis_v * float(e2_2d[1])
    return center_3d, _normalize(e1_3d), _normalize(e2_3d), float(w), float(h), kept


def _pick_x_axis(candidates, hint_yaw: Optional[float]) -> np.ndarray:
    """四重对称消歧：从 ±e1/±e2 中选与 hint yaw 最接近者；无 hint 取最接近 +x 者。"""
    if hint_yaw is not None:
        ref = np.array([np.cos(hint_yaw), np.sin(hint_yaw), 0.0])
    else:
        ref = np.array([1.0, 0.0, 0.0])
    best = max(candidates, key=lambda c: float(np.dot(c, ref)))
    return _normalize(best)


def fit_box_pose(points: np.ndarray, params: VisionParams,
                 view_origin: np.ndarray,
                 hint_yaw: Optional[float] = None) -> PoseFit:
    """从已变换到 base_link 的点云拟合箱体 6D。

    view_origin: 相机光心在 base_link 下的坐标，用于定向平面法向（朝相机为正）。
    hint_yaw: 可选，base_link 下箱体 yaw 的粗值（rad），用于四重对称消歧。
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 10:
        return PoseFit(False, REASON_LOW_CONFIDENCE, detail='too_few_points')

    plane = ransac_plane(pts, params.plane_inlier_thresh, params.ransac_iters,
                         params.ransac_seed)
    if plane is None:
        return PoseFit(False, REASON_LOW_CONFIDENCE, detail='no_plane')

    normal = plane.normal.copy()
    view = np.asarray(view_origin, dtype=np.float64).reshape(3)
    if float(np.dot(normal, view - plane.point)) < 0.0:
        normal = -normal

    inlier_count = int(np.count_nonzero(plane.inlier_mask))
    ratio = plane.inlier_ratio
    if ratio < params.min_plane_inlier_ratio:
        return PoseFit(False, REASON_LOW_CONFIDENCE,
                       inlier_count=inlier_count, plane_inlier_ratio=ratio,
                       detail=f'inlier_ratio_{ratio:.3f}')

    tilt_deg = float(np.rad2deg(np.arcsin(min(1.0, abs(float(normal[2]))))))
    max_tilt = float(params.max_face_tilt_deg)
    inl = pts[plane.inlier_mask]
    p0 = plane.point

    if tilt_deg <= max_tilt:
        # ---- 侧面：法向接近水平 ----
        face_kind = 'side'
        n_h = _normalize(np.array([normal[0], normal[1], 0.0]))
        if not np.any(n_h):
            return PoseFit(False, REASON_LOW_CONFIDENCE, detail='bad_normal')
        u = _normalize(np.cross(UP, n_h))
        v = _normalize(np.cross(n_h, u))          # ≈ up
        face_center, e1, e2, edge_w, edge_h, kept = _rect_edges_and_center(
            inl, p0, u, v, params.box_size * 0.9)
        if e1 is None:
            return PoseFit(False, REASON_LOW_CONFIDENCE, detail='degenerate_rect')
        inlier_count = int(np.count_nonzero(kept))
        ratio = float(inlier_count) / float(len(pts))
        center = face_center - n_h * (params.box_size / 2.0)
        x_axis = _pick_x_axis([e1, -e1, e2, -e2], hint_yaw)
    elif abs(float(normal[2])) >= float(np.cos(np.deg2rad(max_tilt))) and normal[2] > 0.0:
        # ---- 顶面：法向接近 +z（相机从上方看）----
        face_kind = 'top'
        n_up = UP
        face_center, e1, e2, edge_w, edge_h, kept = _rect_edges_and_center(
            inl, p0, np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]),
            params.box_size * 0.9)
        if e1 is None:
            return PoseFit(False, REASON_LOW_CONFIDENCE, detail='degenerate_rect')
        inlier_count = int(np.count_nonzero(kept))
        ratio = float(inlier_count) / float(len(pts))
        center = face_center - n_up * (params.box_size / 2.0)
        x_axis = _pick_x_axis([e1, -e1, e2, -e2], hint_yaw)
    else:
        return PoseFit(False, REASON_LOW_CONFIDENCE, inlier_count=inlier_count,
                       plane_inlier_ratio=ratio,
                       detail=f'oblique_face_tilt_{tilt_deg:.1f}deg')

    # 边长一致性
    box_size = float(params.box_size)
    max_rel_err = max(abs(edge_w - box_size), abs(edge_h - box_size)) / box_size
    if max_rel_err > params.max_edge_rel_err:
        return PoseFit(False, REASON_LOW_CONFIDENCE,
                       edge_lengths=(edge_w, edge_h),
                       inlier_count=inlier_count, plane_inlier_ratio=ratio,
                       detail=f'edge_mismatch_{edge_w:.3f}x{edge_h:.3f}')

    z_axis = UP.copy()
    x_axis = _normalize(np.array([x_axis[0], x_axis[1], 0.0]))
    y_axis = _normalize(np.cross(z_axis, x_axis))
    rotation = np.stack([x_axis, y_axis, z_axis], axis=1)

    f_pts = min(1.0, float(inlier_count) / float(max(1, params.conf_inlier_points)))
    f_ratio = max(0.0, min(1.0, ratio))
    f_edge = max(0.0, 1.0 - max_rel_err / max(1e-9, params.max_edge_rel_err))
    confidence = float(max(0.0, min(1.0, 0.4 * f_pts + 0.3 * f_ratio + 0.3 * f_edge)))

    if confidence < params.min_confidence:
        return PoseFit(False, REASON_LOW_CONFIDENCE,
                       center=center, rotation=rotation,
                       edge_lengths=(edge_w, edge_h),
                       inlier_count=inlier_count, plane_inlier_ratio=ratio,
                       confidence=confidence, detail='confidence_below_min',
                       face_kind=face_kind)

    return PoseFit(True, REASON_OK, center=center, rotation=rotation,
                   edge_lengths=(edge_w, edge_h), inlier_count=inlier_count,
                   plane_inlier_ratio=ratio, confidence=confidence,
                   face_kind=face_kind)
