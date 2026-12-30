"""合成 RGB-D 场景渲染器（V0 离线单测用，不依赖 Gazebo/ROS）.

模型：
  - base_link 系为世界系，z 向上；货箱为 0.10 m 立方，底面贴 z=0（中心 z=0.05），可绕 z 转 yaw；
  - 腕部相机为针孔模型（optical 系：x 右 / y 下 / z 前），look-at 指向目标；
  - 每像素射线与箱体 AABB（箱体系）做 slab 求交，取最近命中，深度为 z 深度（与 Gazebo depth 一致）；
  - 命中像素叠加高斯深度噪声（模拟深度相机噪声），边缘 mixed pixel 由 pipeline 的掩膜腐蚀规避。
"""

import math

import numpy as np

COLORS_BGR = {
    'red': (0, 0, 255),
    'yellow': (0, 255, 255),
    'green': (0, 255, 0),
}


def make_K(width=800, height=600, hfov_rad=1.5009831567):
    """与 gazebo_sensor_plugin.xacro 的 wrist_camera_sensor 一致的针孔内参 (fx, fy, cx, cy)。"""
    fx = (width / 2.0) / math.tan(hfov_rad / 2.0)
    fy = fx
    cx = width / 2.0
    cy = height / 2.0
    return float(fx), float(fy), float(cx), float(cy)


def rot_z(yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def look_at_T(cam_pos, target):
    """相机位于 cam_pos 看向 target（世界 up=+z），返回 4x4 T_base_optical。"""
    cam = np.asarray(cam_pos, dtype=np.float64)
    tgt = np.asarray(target, dtype=np.float64)
    f = tgt - cam
    f = f / np.linalg.norm(f)
    up = np.array([0.0, 0.0, 1.0])
    r = np.cross(f, up)
    if np.linalg.norm(r) < 1e-9:
        r = np.array([1.0, 0.0, 0.0])
    r = r / np.linalg.norm(r)
    d = np.cross(f, r)
    T = np.eye(4)
    T[:3, :3] = np.stack([r, d, f], axis=1)
    T[:3, 3] = cam
    return T


def render_scene(boxes, cam_pos, target, K, width=800, height=600,
                 noise_m=0.0015, seed=0, bg_depth=2.0, bg_bgr=(128, 128, 128)):
    """渲染一帧合成 RGB-D。

    boxes: [{'center': (x,y,z), 'yaw': rad, 'color_bgr': (b,g,r), 'size': 0.10}, ...]
    返回 dict: bgr uint8 HxWx3, depth float32 HxW(米), T_base_optical 4x4, K
    """
    fx, fy, cx, cy = [float(v) for v in K]
    T = look_at_T(cam_pos, target)
    R, t = T[:3, :3], T[:3, 3]

    uu, vv = np.meshgrid(np.arange(width, dtype=np.float64),
                         np.arange(height, dtype=np.float64))
    dirs_opt = np.stack([(uu - cx) / fx, (vv - cy) / fy,
                         np.ones_like(uu, dtype=np.float64)], axis=-1)
    n = width * height
    dirs_base = dirs_opt.reshape(n, 3) @ R.T

    best_t = np.full(n, float(bg_depth), dtype=np.float64)
    rgb_flat = np.tile(np.array(bg_bgr, dtype=np.uint8), (n, 1))

    for box in boxes:
        center = np.asarray(box['center'], dtype=np.float64)
        yaw = float(box.get('yaw', 0.0))
        half = float(box.get('size', 0.10)) / 2.0
        Rb = rot_z(yaw)
        o_b = Rb.T @ (t - center)
        d_b = dirs_base @ Rb

        tmin = np.full(n, -np.inf)
        tmax = np.full(n, np.inf)
        for a in range(3):
            oa, da = float(o_b[a]), d_b[:, a]
            with np.errstate(divide='ignore', invalid='ignore'):
                t1 = (-half - oa) / da
                t2 = (half - oa) / da
            lo = np.minimum(t1, t2)
            hi = np.maximum(t1, t2)
            parallel = np.abs(da) < 1e-12
            lo = np.where(parallel, np.where(abs(oa) <= half, -np.inf, np.inf), lo)
            hi = np.where(parallel, np.where(abs(oa) <= half, np.inf, -np.inf), hi)
            tmin = np.maximum(tmin, lo)
            tmax = np.minimum(tmax, hi)

        hit = (tmax >= np.maximum(tmin, 0.0)) & (tmax >= tmin) & np.isfinite(tmin) & (tmin > 0.0)
        t_hit = np.where(hit, tmin, np.inf)
        closer = t_hit < best_t
        best_t = np.where(closer, t_hit, best_t)
        rgb_flat[closer] = np.array(box.get('color_bgr', COLORS_BGR['red']), dtype=np.uint8)

    depth = best_t.reshape(height, width).astype(np.float64)
    fg = depth < (bg_depth - 1e-9)
    if noise_m and noise_m > 0:
        rng = np.random.default_rng(int(seed))
        depth[fg] += rng.normal(0.0, float(noise_m), size=int(np.count_nonzero(fg)))
    return {
        'bgr': rgb_flat.reshape(height, width, 3),
        'depth': depth.astype(np.float32),
        'T_base_optical': T,
        'K': (fx, fy, cx, cy),
    }


def pose_errors(pos_est, R_est, pos_gt, yaw_gt):
    """返回 (位置误差 m, yaw 误差 deg)，yaw 误差按立方体四重对称取模 90° 的最小值。"""
    dp = float(np.linalg.norm(np.asarray(pos_est) - np.asarray(pos_gt)))
    yaw_est = math.atan2(float(R_est[1, 0]), float(R_est[0, 0]))
    d = (yaw_est - float(yaw_gt) + math.pi / 4.0) % (math.pi / 2.0) - math.pi / 4.0
    return dp, abs(math.degrees(d))
