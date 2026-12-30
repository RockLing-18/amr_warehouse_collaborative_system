"""颜色掩膜 → 连通域候选 → 选目标（纯函数，不依赖 ROS）."""

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .params import (HsvRange, REASON_COLOR_AMBIGUOUS, REASON_NO_BOX_IN_VIEW,
                     REASON_OK)


@dataclass
class ColorCandidate:
    """一个 2D 连通域候选（像素坐标 u=列, v=行）。"""

    label: int
    area_px: int
    bbox: Tuple[int, int, int, int]   # (x, y, w, h)
    centroid: Tuple[float, float]     # (u, v)

    @property
    def aspect(self) -> float:
        """外接框长宽比（>=1）。"""
        w, h = self.bbox[2], self.bbox[3]
        lo = max(1, min(w, h))
        return float(max(w, h)) / float(lo)

    def contains(self, u: float, v: float) -> bool:
        x, y, w, h = self.bbox
        return x <= u <= x + w and y <= v <= y + h


def mask_from_hsv(hsv: np.ndarray, ranges: Sequence[HsvRange],
                  morph_kernel_px: int = 3) -> np.ndarray:
    """对已转换的 HSV 图做多区间 inRange OR，再做开闭运算。

    参数:
      hsv: uint8 HxWx3，OpenCV HSV（H∈[0,180]）
      ranges: 若干 (h_lo,s_lo,v_lo,h_hi,s_hi,v_hi)，如红色用两段跨 0/180
      morph_kernel_px: >1 时先开运算去椒盐、再闭运算补洞
    返回:
      uint8 HxW 二值图（0 / 255）
    """
    if hsv is None or hsv.ndim != 3 or hsv.shape[2] != 3:
        raise ValueError('hsv must be HxWx3 uint8')
    if not ranges:
        return np.zeros(hsv.shape[:2], dtype=np.uint8)

    mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
    for (h_lo, s_lo, v_lo, h_hi, s_hi, v_hi) in ranges:
        lower = np.array([h_lo, s_lo, v_lo], dtype=np.uint8)
        upper = np.array([h_hi, s_hi, v_hi], dtype=np.uint8)
        part = cv2.inRange(hsv, lower, upper)
        mask = cv2.bitwise_or(mask, part)

    if morph_kernel_px and morph_kernel_px > 1:
        k = int(morph_kernel_px) | 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def build_color_mask(bgr: np.ndarray, ranges: Sequence[HsvRange],
                     morph_kernel_px: int = 3) -> np.ndarray:
    """BGR 图 → HSV → 颜色掩膜。

    约定：管线输入为 OpenCV BGR 顺序（节点用 cv_bridge desired_encoding='bgr8'）。
    """
    if bgr is None or bgr.ndim != 3 or bgr.shape[2] != 3:
        raise ValueError('bgr must be HxWx3 uint8')
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return mask_from_hsv(hsv, ranges, morph_kernel_px)


def connected_candidates(mask: np.ndarray, min_area_px: int,
                         max_aspect: float = 0.0
                         ) -> Tuple[np.ndarray, List[ColorCandidate]]:
    """连通域分析并按面积/长宽比过滤。

    返回 (labels, candidates)：labels 为 int32 HxW 标记图（0=背景），
    后续用 labels == cand.label 取单个候选的掩膜。
    max_aspect <= 0 表示不限制。
    """
    num, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    candidates: List[ColorCandidate] = []
    for lab in range(1, num):
        x, y, w, h, area = [int(v) for v in stats[lab]]
        if area < int(min_area_px):
            continue
        cand = ColorCandidate(label=lab, area_px=area, bbox=(x, y, w, h),
                              centroid=(float(centroids[lab][0]), float(centroids[lab][1])))
        if max_aspect and max_aspect > 0 and cand.aspect > max_aspect:
            continue
        candidates.append(cand)
    return labels, candidates


def select_candidate(candidates: Sequence[ColorCandidate],
                     hint_uv: Optional[Tuple[float, float]] = None,
                     ambiguity_area_ratio: float = 1.5,
                     hint_accept_px: float = 60.0,
                     hint_snap_ratio: float = 0.5
                     ) -> Tuple[Optional[ColorCandidate], str]:
    """在候选中选出唯一目标；无法唯一确定时返回 COLOR_AMBIGUOUS。

    规则（顺序判定）：
      1) 0 个 → NO_BOX_IN_VIEW；1 个 → 直接选；
      2) 给了 hint_uv：若恰好一个候选的 bbox 包含 hint 投影点 → 选它；
         否则取质心最近者，需满足 d0 ≤ hint_accept_px 且 d0 ≤ hint_snap_ratio * d1
         （只有一个候选时不受此限），否则 COLOR_AMBIGUOUS；
      3) 没给 hint_uv：面积最大者 ≥ ambiguity_area_ratio × 次大者 → 选最大；
         否则 COLOR_AMBIGUOUS。
    """
    cands = list(candidates)
    if not cands:
        return None, REASON_NO_BOX_IN_VIEW
    if len(cands) == 1:
        return cands[0], REASON_OK

    if hint_uv is not None:
        hu, hv = float(hint_uv[0]), float(hint_uv[1])
        inside = [c for c in cands if c.contains(hu, hv)]
        if len(inside) == 1:
            return inside[0], REASON_OK
        dists = sorted(
            ((np.hypot(c.centroid[0] - hu, c.centroid[1] - hv), c) for c in cands),
            key=lambda it: it[0])
        d0, c0 = dists[0]
        d1 = dists[1][0]
        if d0 <= hint_accept_px and d0 <= hint_snap_ratio * d1:
            return c0, REASON_OK
        return None, REASON_COLOR_AMBIGUOUS

    ranked = sorted(cands, key=lambda c: c.area_px, reverse=True)
    if ranked[0].area_px >= ambiguity_area_ratio * ranked[1].area_px:
        return ranked[0], REASON_OK
    return None, REASON_COLOR_AMBIGUOUS
