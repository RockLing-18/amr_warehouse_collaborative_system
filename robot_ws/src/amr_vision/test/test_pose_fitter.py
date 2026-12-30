"""V0 单测：RANSAC 平面 + 最小外接矩形 6D 拟合（直接构造点云）. """

import math

import numpy as np

from amr_vision.params import REASON_LOW_CONFIDENCE, REASON_OK, VisionParams
from amr_vision.pose_fitter import fit_box_pose


def _side_face_points(center, yaw, n=31, noise=0.001, seed=0, half=0.05):
    """生成箱体朝向相机一侧的竖直侧面点云。"""
    c = np.asarray(center, dtype=np.float64)
    x_axis = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    y_axis = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
    up = np.array([0.0, 0.0, 1.0])
    normal = -x_axis
    face_center = c + normal * 0.05
    a = np.linspace(-half, half, n)
    b = np.linspace(-half, half, n)
    aa, bb = np.meshgrid(a, b)
    pts = face_center + aa.reshape(-1, 1) * y_axis + bb.reshape(-1, 1) * up
    rng = np.random.default_rng(seed)
    pts = pts + rng.normal(0.0, noise, size=pts.shape)
    view_origin = face_center + normal * 0.5
    return pts, view_origin


def _yaw_error_deg(yaw_est, yaw_gt):
    d = (yaw_est - yaw_gt + math.pi / 4.0) % (math.pi / 2.0) - math.pi / 4.0
    return abs(math.degrees(d))


def test_side_face_recovers_center_and_yaw():
    params = VisionParams()
    center = np.array([0.55, -0.08, 0.05])
    for yaw_deg in (0.0, 15.0, -25.0, 40.0):
        yaw = math.radians(yaw_deg)
        pts, view = _side_face_points(center, yaw)
        fit = fit_box_pose(pts, params, view, hint_yaw=None)
        assert fit.success, fit.detail
        assert fit.face_kind == 'side'
        assert np.linalg.norm(fit.center - center) < 0.003
        assert _yaw_error_deg(fit.yaw(), yaw) < 1.0
        assert abs(fit.edge_lengths[0] - 0.10) < 0.006
        assert abs(fit.edge_lengths[1] - 0.10) < 0.006
        assert 0.5 < fit.confidence <= 1.0


def test_top_face_recovers_center():
    params = VisionParams()
    center = np.array([0.50, 0.10, 0.05])
    yaw = math.radians(20.0)
    up = np.array([0.0, 0.0, 1.0])
    top_center = center + up * 0.05
    a = np.linspace(-0.05, 0.05, 31)
    aa, bb = np.meshgrid(a, a)
    # 箱体系网格转到世界系：yaw 绕 z
    x_axis = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    y_axis = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
    pts = top_center + aa.reshape(-1, 1) * x_axis + bb.reshape(-1, 1) * y_axis
    rng = np.random.default_rng(3)
    pts = pts + rng.normal(0.0, 0.001, size=pts.shape)
    view = top_center + up * 0.5 + np.array([-0.2, 0.0, 0.0])
    fit = fit_box_pose(pts, params, view, hint_yaw=yaw)
    assert fit.success, fit.detail
    assert fit.face_kind == 'top'
    assert np.linalg.norm(fit.center - center) < 0.003
    assert _yaw_error_deg(fit.yaw(), yaw) < 1.0


def test_side_face_with_outliers_still_ok():
    params = VisionParams()
    center = np.array([0.55, 0.0, 0.05])
    yaw = math.radians(-10.0)
    pts, view = _side_face_points(center, yaw, n=25)
    rng = np.random.default_rng(11)
    outliers = rng.uniform(-0.2, 0.2, size=(160, 3)) + center
    all_pts = np.vstack([pts, outliers])
    fit = fit_box_pose(all_pts, params, view, hint_yaw=None)
    assert fit.success, fit.detail
    assert np.linalg.norm(fit.center - center) < 0.005
    assert _yaw_error_deg(fit.yaw(), yaw) < 1.0


def test_wrong_size_rejected():
    params = VisionParams()
    center = np.array([0.55, 0.0, 0.05])
    yaw = 0.0
    pts, view = _side_face_points(center, yaw, half=0.075)  # 0.15 m 面，超 10% 容差
    fit = fit_box_pose(pts, params, view)
    assert not fit.success
    assert fit.reason == REASON_LOW_CONFIDENCE
    assert 'edge_mismatch' in fit.detail


def test_too_few_points_rejected():
    params = VisionParams()
    pts = np.zeros((5, 3))
    fit = fit_box_pose(pts, params, np.array([0.0, 0.0, 1.0]))
    assert not fit.success
    assert fit.reason == REASON_LOW_CONFIDENCE
    assert fit.detail == 'too_few_points'


def test_flat_degenerate_points_rejected():
    params = VisionParams()
    pts = np.zeros((50, 3))
    pts[:, 0] = np.linspace(0, 0.1, 50)  # 共线
    fit = fit_box_pose(pts, params, np.array([1.0, 1.0, 1.0]))
    assert not fit.success
