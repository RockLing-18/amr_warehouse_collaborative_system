"""V0 单测：合成 RGB-D 场景端到端（检测 → 反投影 → 拟合 → 6D 精度）.

对应 v4-perception-design.md §8 V0 判据：
  合成深度图（已知 6D + 高斯深度噪声 1.5 mm）位置误差 ≤ 1 cm、姿态误差 ≤ 1°。
注意：这是算法在理想合成数据上的下限验证，不等于 Gazebo 实测（V3 / TBD-060）。
"""

import dataclasses
import math

import numpy as np
import pytest

from amr_vision.params import (REASON_COLOR_AMBIGUOUS, REASON_DEPTH_INVALID,
                               REASON_LOW_CONFIDENCE, REASON_NO_BOX_IN_VIEW,
                               REASON_NO_FRAME, REASON_OK, REASON_UNKNOWN_GOODS,
                               VisionParams)
from amr_vision.pipeline import estimate_pose
from synthetic_scene import COLORS_BGR, make_K, pose_errors, render_scene

PARAMS = VisionParams()
K = make_K(800, 600)


def _single_box_frame(distance, yaw_deg, color='red', box_center=(0.55, 0.0, 0.05),
                      noise=0.0015, seed=0):
    center = np.array(box_center, dtype=np.float64)
    view_dir = np.array([-0.6, 0.0, 1.0])
    view_dir = view_dir / np.linalg.norm(view_dir)
    cam = center + distance * view_dir
    box = {'center': center, 'yaw': math.radians(yaw_deg),
           'color_bgr': COLORS_BGR[color], 'size': 0.10}
    frame = render_scene([box], cam, center, K, width=800, height=600,
                         noise_m=noise, seed=seed)
    return frame, center, math.radians(yaw_deg)


@pytest.mark.parametrize('distance', [0.35, 0.50, 0.70])
@pytest.mark.parametrize('yaw_deg', [0.0, 15.0, -25.0])
def test_single_box_accuracy(distance, yaw_deg):
    frame, center, yaw = _single_box_frame(distance, yaw_deg, color='red', seed=7)
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='red')
    assert est.success, f'{est.reason}: {est.detail}'
    assert est.reason == REASON_OK
    assert est.method == 'PLANE_RECT'
    dp, dyaw = pose_errors(est.position, est.rotation, center, yaw)
    assert dp <= 0.01, f'distance={distance} yaw={yaw_deg} pos_err={dp * 1000:.2f}mm'
    assert dyaw <= 1.0, f'distance={distance} yaw={yaw_deg} yaw_err={dyaw:.2f}deg'
    assert est.confidence >= PARAMS.min_confidence
    assert est.inlier_count > 100


def test_three_colors_detected_and_wrong_color_rejected():
    for color in ('red', 'yellow', 'green'):
        frame, center, yaw = _single_box_frame(0.45, 0.0, color=color, seed=3)
        ok = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                           frame['T_base_optical'], PARAMS, goods_id=color)
        assert ok.success, f'{color}: {ok.reason} {ok.detail}'
        assert ok.goods_id == color
        other = 'green' if color != 'green' else 'red'
        bad = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                            frame['T_base_optical'], PARAMS, goods_id=other)
        assert not bad.success and bad.reason == REASON_NO_BOX_IN_VIEW


def test_unknown_goods_rejected():
    frame, _, _ = _single_box_frame(0.45, 0.0, color='red')
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='purple')
    assert not est.success and est.reason == REASON_UNKNOWN_GOODS


def test_no_frame_and_missing_inputs():
    est = estimate_pose(None, None, K, np.eye(4), PARAMS, goods_id='red')
    assert not est.success and est.reason == REASON_NO_FRAME
    frame, _, _ = _single_box_frame(0.45, 0.0)
    est = estimate_pose(frame['bgr'], frame['depth'][:100], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='red')
    assert not est.success and est.reason == REASON_NO_FRAME


def test_empty_depth_is_depth_invalid():
    frame, _, _ = _single_box_frame(0.45, 0.0)
    depth = np.zeros_like(frame['depth'])
    est = estimate_pose(frame['bgr'], depth, frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='red')
    assert not est.success and est.reason == REASON_DEPTH_INVALID


def test_box_out_of_view():
    center = np.array([0.55, 0.0, 0.05])
    cam = center + 0.45 * (np.array([-0.6, 0.0, 1.0]) / np.linalg.norm([-0.6, 0.0, 1.0]))
    box = {'center': (1.0, 2.0, 0.05), 'yaw': 0.0,
           'color_bgr': COLORS_BGR['red'], 'size': 0.10}
    frame = render_scene([box], cam, center, K, width=800, height=600, noise_m=0.0)
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='red')
    assert not est.success and est.reason == REASON_NO_BOX_IN_VIEW


def test_two_same_color_boxes_hint_selects_and_no_hint_ambiguous():
    center_a = np.array([0.55, -0.13, 0.05])
    center_b = np.array([0.55, 0.13, 0.05])
    mid = np.array([0.55, 0.0, 0.05])
    cam = mid + 0.50 * (np.array([-0.6, 0.0, 1.0]) / np.linalg.norm([-0.6, 0.0, 1.0]))
    boxes = [
        {'center': center_a, 'yaw': 0.0, 'color_bgr': COLORS_BGR['red'], 'size': 0.10},
        {'center': center_b, 'yaw': 0.0, 'color_bgr': COLORS_BGR['red'], 'size': 0.10},
    ]
    frame = render_scene(boxes, cam, mid, K, width=800, height=600, noise_m=0.0015, seed=5)

    ambiguous = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                              frame['T_base_optical'], PARAMS, goods_id='red')
    assert not ambiguous.success
    assert ambiguous.reason == REASON_COLOR_AMBIGUOUS

    guided = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                           frame['T_base_optical'], PARAMS, goods_id='red',
                           hint_position=center_b, hint_yaw=0.0)
    assert guided.success, f'{guided.reason}: {guided.detail}'
    dp, dyaw = pose_errors(guided.position, guided.rotation, center_b, 0.0)
    assert dp <= 0.01 and dyaw <= 1.0


def test_hint_yaw_symmetry_disambiguation():
    frame, center, _ = _single_box_frame(0.45, 30.0, color='yellow')
    hint_yaw = math.radians(120.0)
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='yellow',
                        hint_position=center, hint_yaw=hint_yaw)
    assert est.success, f'{est.reason}: {est.detail}'
    # 应选与 hint 最近的 90° 等价分支（120°），而不是 30°
    assert abs(math.degrees(est.yaw()) - 120.0) < 2.0


def test_hint_max_offset_rejects_far_estimate():
    frame, center, _ = _single_box_frame(0.45, 0.0, color='red')
    strict = dataclasses.replace(PARAMS, hint_max_offset=0.01)
    hint = center + np.array([0.03, 0.0, 0.0])
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], strict, goods_id='red',
                        hint_position=hint, hint_yaw=0.0)
    assert not est.success and est.reason == REASON_LOW_CONFIDENCE
    assert 'hint_offset' in est.detail


def test_higher_noise_within_v3_tolerance():
    """噪声加到 4 mm 时，仍应满足 V3 的 2 cm / 5° 判据（G1 级容差）。"""
    frame, center, yaw = _single_box_frame(0.60, -10.0, color='green',
                                           noise=0.004, seed=11)
    est = estimate_pose(frame['bgr'], frame['depth'], frame['K'],
                        frame['T_base_optical'], PARAMS, goods_id='green')
    assert est.success, f'{est.reason}: {est.detail}'
    dp, dyaw = pose_errors(est.position, est.rotation, center, yaw)
    assert dp <= 0.02 and dyaw <= 5.0
