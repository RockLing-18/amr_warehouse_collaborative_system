"""掩膜腐蚀 → 深度反投影 → 点云预处理（纯函数，不依赖 ROS）.

坐标约定：反投影得到的是相机 optical 系（x 右 / y 下 / z 前，REP-103）下的点，
z 取深度图的 z 深度（非欧氏距离），与 Gazebo 深度相机一致。
"""

from typing import Sequence, Tuple, Union

import cv2
import numpy as np

KType = Union[np.ndarray, Sequence[float]]


def _split_intrinsics(K: KType) -> Tuple[float, float, float, float]:
    """接受 3x3 相机矩阵或 (fx, fy, cx, cy)。"""
    if isinstance(K, np.ndarray) and K.shape == (3, 3):
        return float(K[0, 0]), float(K[1, 1]), float(K[0, 2]), float(K[1, 2])
    vals = [float(v) for v in K]
    if len(vals) != 4:
        raise ValueError('intrinsics must be 3x3 matrix or (fx, fy, cx, cy)')
    return vals[0], vals[1], vals[2], vals[3]


def depth_to_meters(depth: np.ndarray, scale: float = 0.0) -> np.ndarray:
    """深度图转 float64 米制。

    scale <= 0 时自动：uint16 视为毫米（×0.001），浮点视为米（×1.0）；
    非有限值保持 NaN，后续由掩膜/有效值过滤剔除。
    """
    if depth is None:
        raise ValueError('depth is None')
    if depth.dtype == np.uint16 and scale <= 0.0:
        scale = 0.001
    elif scale <= 0.0:
        scale = 1.0
    return depth.astype(np.float64) * float(scale)


def erode_mask(mask: np.ndarray, erode_px: int) -> np.ndarray:
    """对 0/255 掩膜做椭圆结构元素腐蚀，去掉物体边缘的 mixed pixel。"""
    if erode_px <= 0:
        return mask
    k = 2 * int(erode_px) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    return cv2.erode(mask, kernel)


def mask_to_points(mask: np.ndarray, depth_m: np.ndarray, K: KType,
                   depth_min: float, depth_max: float, erode_px: int = 0
                   ) -> Tuple[np.ndarray, np.ndarray, dict]:
    """按掩膜反投影为 optical 系点云。

    参数:
      mask: uint8 0/255 HxW（单个候选的掩膜）
      depth_m: float HxW 米制 z 深度
      K: 3x3 或 (fx, fy, cx, cy)
      depth_min/depth_max: 有效深度范围（m），超界/0/NaN 一律剔除
      erode_px: 掩膜先腐蚀的像素数（去边缘 mixed pixel），0 表示不腐蚀

    返回:
      points: Nx3 float64 (x, y, z) optical
      pixels: Nx2 float64 (u, v)，与 points 一一对应
      stats: {'mask_px', 'eroded_px', 'valid_px', 'invalid_ratio'}
    """
    if mask is None or depth_m is None or mask.shape[:2] != depth_m.shape[:2]:
        raise ValueError('mask/depth shape mismatch')
    fx, fy, cx, cy = _split_intrinsics(K)

    eroded = erode_mask(mask, erode_px)
    valid = (eroded > 0) & np.isfinite(depth_m) & (depth_m >= depth_min) & (depth_m <= depth_max)
    v, u = np.nonzero(valid)
    z = depth_m[v, u]
    x = (u.astype(np.float64) - cx) * z / fx
    y = (v.astype(np.float64) - cy) * z / fy
    points = np.stack([x, y, z], axis=1) if len(z) else np.zeros((0, 3), dtype=np.float64)
    pixels = np.stack([u.astype(np.float64), v.astype(np.float64)], axis=1) if len(z) else np.zeros((0, 2))

    n_mask = int(np.count_nonzero(mask))
    n_eroded = int(np.count_nonzero(eroded))
    stats = {
        'mask_px': n_mask,
        'eroded_px': n_eroded,
        'valid_px': int(len(z)),
        'invalid_ratio': 0.0 if n_eroded == 0 else 1.0 - float(len(z)) / float(n_eroded),
    }
    return points, pixels, stats


def voxel_downsample(points: np.ndarray, voxel_size: float) -> np.ndarray:
    """体素降采样：同一体素内的点取均值。voxel_size<=0 或空点云原样返回。"""
    if points is None or len(points) == 0 or voxel_size is None or voxel_size <= 0.0:
        return np.array(points, dtype=np.float64).reshape(-1, 3)
    keys = np.floor(points / float(voxel_size)).astype(np.int64)
    _, inverse, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.reshape(-1)
    sums = np.zeros((len(counts), 3), dtype=np.float64)
    np.add.at(sums, inverse, points)
    return sums / counts[:, None]


def crop_sphere(points: np.ndarray, center: Sequence[float], radius: float) -> np.ndarray:
    """只保留距 center 半径 radius 内的点；radius<=0 或 center 为 None 不过滤。"""
    if points is None or len(points) == 0 or radius is None or radius <= 0.0 or center is None:
        return points
    c = np.asarray(center, dtype=np.float64).reshape(3)
    d2 = np.sum((points - c) ** 2, axis=1)
    return points[d2 <= float(radius) ** 2]


def transform_points(points: np.ndarray, T: np.ndarray) -> np.ndarray:
    """用 4x4 齐次变换批量变换点（p' = R p + t）。"""
    if points is None or len(points) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    T = np.asarray(T, dtype=np.float64).reshape(4, 4)
    return points @ T[:3, :3].T + T[:3, 3]


def project_to_pixel(point_camera: Sequence[float], K: KType) -> Tuple[float, float]:
    """把相机系（optical）3D 点投到像素 (u, v)；点在相机后方返回 NaN。"""
    fx, fy, cx, cy = _split_intrinsics(K)
    x, y, z = [float(v) for v in point_camera]
    if z <= 1e-9:
        return float('nan'), float('nan')
    return fx * x / z + cx, fy * y / z + cy
