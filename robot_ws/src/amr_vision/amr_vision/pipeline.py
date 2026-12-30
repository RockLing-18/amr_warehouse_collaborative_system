"""一帧 RGB-D + 相机内外参 → 目标 6D 位姿（纯函数端到端入口，V0 离线可测）.

与节点解耦：节点只负责取帧、查 TF、调本函数、填 srv 响应。
输入:
  bgr:         HxWx3 uint8（OpenCV BGR 顺序，节点用 cv_bridge bgr8）
  depth_m:     HxW float，米制 z 深度（uint16 毫米转换在节点里做）
  K:           3x3 相机矩阵或 (fx, fy, cx, cy)（optical 系）
  T_base_optical: 4x4，optical → base_link（含相机光心位置与光轴方向）
  params:      VisionParams
  goods_id:    目标颜色键（red/yellow/green）；"" = 调试（不限定颜色，取最大前景）
  hint_position/hint_yaw: base_link 下粗位姿（可选），用于选候选与 yaw 消歧
输出:
  PoseEstimate（失败只给 reason，不给猜测值）
"""

from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import color_selector as cs
from . import depth_roi as dr
from . import pose_fitter as pf
from .params import (METHOD_PLANE_RECT, REASON_DEPTH_INVALID,
                     REASON_LOW_CONFIDENCE, REASON_NO_BOX_IN_VIEW,
                     REASON_NO_FRAME, REASON_OK, REASON_UNKNOWN_GOODS,
                     VisionParams)


@dataclass
class PoseEstimate:
    success: bool
    reason: str
    goods_id: str = ''
    position: Optional[np.ndarray] = None       # (3,) base_link 米
    rotation: Optional[np.ndarray] = None       # 3x3，列 = 箱体 x/y/z 轴
    confidence: float = 0.0
    inlier_count: int = 0
    method: str = METHOD_PLANE_RECT
    detail: str = ''                            # 内部诊断，不写入 srv

    def yaw(self) -> float:
        if self.rotation is None:
            return float('nan')
        return float(np.arctan2(self.rotation[1, 0], self.rotation[0, 0]))


def _invert_homogeneous(T: np.ndarray) -> np.ndarray:
    R = T[:3, :3]
    t = T[:3, 3]
    inv = np.eye(4)
    inv[:3, :3] = R.T
    inv[:3, 3] = -R.T @ t
    return inv


def estimate_pose(bgr: Optional[np.ndarray], depth_m: Optional[np.ndarray], K,
                  T_base_optical: Optional[np.ndarray], params: VisionParams,
                  goods_id: str = '',
                  hint_position: Optional[np.ndarray] = None,
                  hint_yaw: Optional[float] = None,
                  target_ref: str = '') -> PoseEstimate:
    """估计单帧目标 6D；任何一步不满足判据即返回对应 reason。"""
    del target_ref  # 保留字段（srv 契约），当前不参与计算
    goods = (goods_id or '').strip().lower()
    if bgr is None or depth_m is None or K is None or T_base_optical is None:
        return PoseEstimate(False, REASON_NO_FRAME, goods_id=goods)
    if bgr.ndim != 3 or bgr.shape[2] != 3 or depth_m.shape[:2] != bgr.shape[:2]:
        return PoseEstimate(False, REASON_NO_FRAME, goods_id=goods,
                            detail='shape_mismatch')

    T = np.asarray(T_base_optical, dtype=np.float64).reshape(4, 4)
    depth = np.asarray(depth_m, dtype=np.float64)

    # ---- 1) 颜色掩膜 ----
    if goods:
        ranges = params.color_ranges(goods)
        if ranges is None:
            return PoseEstimate(False, REASON_UNKNOWN_GOODS, goods_id=goods,
                                detail=f'no hsv config for {goods}')
        mask = cs.build_color_mask(bgr, ranges, params.morph_kernel_px)
    else:
        # 调试模式：不限定颜色，有效深度前景全部作为掩膜
        finite = np.isfinite(depth) & (depth >= params.depth_min) & (depth <= params.depth_max)
        mask = (finite.astype(np.uint8) * 255)

    labels, candidates = cs.connected_candidates(
        mask, params.min_mask_pixels, params.max_bbox_aspect)

    # ---- 2) hint 投影到像素用于选候选 ----
    hint_uv = None
    if hint_position is not None:
        T_inv = _invert_homogeneous(T)
        p_base = np.asarray(hint_position, dtype=np.float64).reshape(3)
        p_opt = T_inv[:3, :3] @ p_base + T_inv[:3, 3]
        hint_uv = dr.project_to_pixel(p_opt, K)
        if not np.isfinite(hint_uv[0]) or not np.isfinite(hint_uv[1]):
            hint_uv = None

    cand, sel_reason = cs.select_candidate(
        candidates, hint_uv=hint_uv,
        ambiguity_area_ratio=params.ambiguity_area_ratio,
        hint_accept_px=params.hint_accept_px,
        hint_snap_ratio=params.hint_snap_ratio)
    if cand is None:
        return PoseEstimate(False, sel_reason, goods_id=goods,
                            detail=f'candidates={len(candidates)}')

    # ---- 3) 深度反投影 + 有效性检查 ----
    cand_mask = np.where(labels == cand.label, 255, 0).astype(np.uint8)
    points_opt, _, stats = dr.mask_to_points(
        cand_mask, depth, K, params.depth_min, params.depth_max,
        erode_px=params.mask_erode_px)
    if (stats['valid_px'] < params.min_depth_points
            or stats['invalid_ratio'] > params.max_depth_invalid_ratio):
        return PoseEstimate(False, REASON_DEPTH_INVALID, goods_id=goods,
                            detail=(f"valid={stats['valid_px']} "
                                    f"invalid_ratio={stats['invalid_ratio']:.2f}"))

    # ---- 4) 变到 base_link、可选裁剪、降采样 ----
    points_base = dr.transform_points(points_opt, T)
    if params.hint_crop_radius > 0.0 and hint_position is not None:
        points_base = dr.crop_sphere(points_base, hint_position, params.hint_crop_radius)
        if len(points_base) < 10:
            return PoseEstimate(False, REASON_LOW_CONFIDENCE, goods_id=goods,
                                detail='too_few_points_after_crop')
    points_base = dr.voxel_downsample(points_base, params.voxel_size)
    if len(points_base) < 10:
        return PoseEstimate(False, REASON_LOW_CONFIDENCE, goods_id=goods,
                            detail='too_few_points_after_voxel')

    # ---- 5) 平面 + 最小外接矩形 → 6D ----
    fit = pf.fit_box_pose(points_base, params, view_origin=T[:3, 3], hint_yaw=hint_yaw)
    if not fit.success:
        return PoseEstimate(False, fit.reason, goods_id=goods,
                            confidence=fit.confidence, inlier_count=fit.inlier_count,
                            method=fit.method, detail=fit.detail)

    center = fit.center
    if (params.hint_max_offset > 0.0 and hint_position is not None):
        offset = float(np.linalg.norm(center - np.asarray(hint_position, dtype=np.float64)))
        if offset > params.hint_max_offset:
            return PoseEstimate(False, REASON_LOW_CONFIDENCE, goods_id=goods,
                                position=center, rotation=fit.rotation,
                                confidence=fit.confidence, inlier_count=fit.inlier_count,
                                method=fit.method,
                                detail=f'hint_offset_{offset:.3f}m')

    return PoseEstimate(True, REASON_OK, goods_id=goods, position=center,
                        rotation=fit.rotation, confidence=fit.confidence,
                        inlier_count=fit.inlier_count, method=fit.method)
