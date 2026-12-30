"""V0 单测：颜色掩膜与候选选择（纯 numpy/cv2，无需 ROS/Gazebo）. """

import cv2
import numpy as np
import pytest

from amr_vision import color_selector as cs
from amr_vision.params import REASON_COLOR_AMBIGUOUS, REASON_NO_BOX_IN_VIEW, REASON_OK
from amr_vision.params import VisionParams


def _solid_bgr(h, w, bgr):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = np.array(bgr, dtype=np.uint8)
    return img


def _bgr_canvas(h, w, gray=(128, 128, 128)):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = np.array(gray, dtype=np.uint8)
    return img


@pytest.mark.parametrize('goods, bgr', [
    ('red', (0, 0, 255)),
    ('yellow', (0, 255, 255)),
    ('green', (0, 255, 0)),
])
def test_build_color_mask_selects_its_own_color(goods, bgr):
    params = VisionParams()
    ranges = params.color_ranges(goods)
    assert ranges is not None
    img = _bgr_canvas(120, 120)
    img[30:90, 30:90] = np.array(bgr, dtype=np.uint8)
    mask = cs.build_color_mask(img, ranges, params.morph_kernel_px)
    assert mask.dtype == np.uint8
    assert mask[60, 60] == 255
    assert int(np.count_nonzero(mask)) > 3000
    # 背景灰（S=0）不应被任何颜色区间选中
    assert mask[5, 5] == 0


def test_other_color_not_matched():
    params = VisionParams()
    red_ranges = params.color_ranges('red')
    img = _solid_bgr(80, 80, (0, 255, 0))  # 纯绿
    mask = cs.build_color_mask(img, red_ranges, params.morph_kernel_px)
    assert int(np.count_nonzero(mask)) == 0


def test_red_hue_wraps_across_zero():
    params = VisionParams()
    red_ranges = params.color_ranges('red')
    hsv = np.zeros((60, 120, 3), dtype=np.uint8)
    hsv[:, :60] = (5, 200, 200)     # 红偏橙侧
    hsv[:, 60:] = (178, 200, 200)   # 红跨 180 侧
    mask = cs.mask_from_hsv(hsv, red_ranges, morph_kernel_px=0)
    assert mask[30, 20] == 255
    assert mask[30, 90] == 255
    assert np.all(mask[:, :60] == 255) or mask[:, :60].mean() > 200


def test_connected_candidates_filters_area_and_aspect():
    mask = np.zeros((200, 300), dtype=np.uint8)
    mask[20:90, 20:90] = 255        # 70x70, 面积 4900 → 保留
    mask[120:128, 20:28] = 255      # 8x8, 面积 64 → 被 min_area 剔除
    mask[150:170, 150:290] = 255    # 20x140, 面积 2800, 长宽比 7 → 被 aspect 剔除
    labels, cands = cs.connected_candidates(mask, min_area_px=300, max_aspect=4.0)
    assert len(cands) == 1
    c = cands[0]
    assert c.area_px == 70 * 70
    assert c.bbox == (20, 20, 70, 70)
    assert labels[50, 50] == c.label
    assert labels[10, 10] == 0


def _cand(label, bbox, area):
    x, y, w, h = bbox
    return cs.ColorCandidate(label=label, area_px=area, bbox=bbox,
                             centroid=(x + w / 2.0, y + h / 2.0))


def test_select_single_and_empty():
    c = _cand(1, (10, 10, 50, 50), 2500)
    sel, reason = cs.select_candidate([c])
    assert sel is c and reason == REASON_OK
    sel, reason = cs.select_candidate([])
    assert sel is None and reason == REASON_NO_BOX_IN_VIEW


def test_select_multiple_equal_without_hint_is_ambiguous():
    c1 = _cand(1, (10, 10, 50, 50), 2500)
    c2 = _cand(2, (200, 10, 50, 50), 2500)
    sel, reason = cs.select_candidate([c1, c2])
    assert sel is None and reason == REASON_COLOR_AMBIGUOUS


def test_select_multiple_largest_wins_with_ratio():
    c1 = _cand(1, (10, 10, 50, 50), 2500)
    c2 = _cand(2, (200, 10, 30, 30), 900)   # 2500/900 > 1.5
    sel, reason = cs.select_candidate([c1, c2], ambiguity_area_ratio=1.5)
    assert sel is c1 and reason == REASON_OK


def test_select_hint_inside_bbox():
    c1 = _cand(1, (10, 10, 50, 50), 2500)
    c2 = _cand(2, (200, 10, 50, 50), 2500)
    sel, reason = cs.select_candidate([c1, c2], hint_uv=(220, 30))
    assert sel is c2 and reason == REASON_OK


def test_select_hint_near_centroid():
    c1 = _cand(1, (100, 100, 40, 40), 1600)   # 质心 (120,120)
    c2 = _cand(2, (200, 100, 40, 40), 1600)   # 质心 (220,120)
    sel, reason = cs.select_candidate([c1, c2], hint_uv=(125, 122),
                                      hint_accept_px=60.0, hint_snap_ratio=0.5)
    assert sel is c1 and reason == REASON_OK


def test_select_hint_too_far_is_ambiguous():
    c1 = _cand(1, (10, 10, 50, 50), 2500)
    c2 = _cand(2, (200, 10, 50, 50), 2500)
    sel, reason = cs.select_candidate([c1, c2], hint_uv=(400, 400),
                                      hint_accept_px=60.0)
    assert sel is None and reason == REASON_COLOR_AMBIGUOUS
