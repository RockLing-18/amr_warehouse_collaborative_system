"""参数、reason 码与失败语义（离线可导入，不依赖 rclpy）. """

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

# ---- EstimatePose.srv 的 reason 码（与 srv 注释、设计文档 §6 保持一致） ----
REASON_OK = 'OK'
REASON_NO_FRAME = 'NO_FRAME'
REASON_NO_BOX_IN_VIEW = 'NO_BOX_IN_VIEW'
REASON_COLOR_AMBIGUOUS = 'COLOR_AMBIGUOUS'
REASON_DEPTH_INVALID = 'DEPTH_INVALID'
REASON_LOW_CONFIDENCE = 'LOW_CONFIDENCE'
REASON_UNKNOWN_GOODS = 'UNKNOWN_GOODS'
REASON_UNSUPPORTED_SOURCE = 'UNSUPPORTED_SOURCE'

# 当前唯一实现的拟合方法
METHOD_PLANE_RECT = 'PLANE_RECT'

# HSV 区间：(h_lo, s_lo, v_lo, h_hi, s_hi, v_hi)，OpenCV 8bit H∈[0,180] S,V∈[0,255]
HsvRange = Tuple[int, int, int, int, int, int]

# TBD-045 初值（Gazebo/Red、Gazebo/Yellow、Gazebo/Green 材质下的经验区间，V2 实测整定）
DEFAULT_HSV_FLAT: Dict[str, List[int]] = {
    # 红跨 H=0/180，双区间 OR
    'red': [0, 100, 60, 10, 255, 255, 170, 100, 60, 180, 255, 255],
    'yellow': [20, 100, 100, 38, 255, 255],
    'green': [40, 80, 50, 85, 255, 255],
}

SUPPORTED_GOODS = tuple(sorted(DEFAULT_HSV_FLAT.keys()))


def parse_hsv_flat(values: Sequence[int]) -> List[HsvRange]:
    """把 [h,s,v,h,s,v, ...] 展平列表切成若干区间；长度不是 6 的倍数则报错。"""
    vals = [int(v) for v in values]
    if len(vals) == 0 or len(vals) % 6 != 0:
        raise ValueError(f'hsv range list length must be a positive multiple of 6, got {len(vals)}')
    ranges: List[HsvRange] = []
    for i in range(0, len(vals), 6):
        h_lo, s_lo, v_lo, h_hi, s_hi, v_hi = vals[i:i + 6]
        if not (0 <= h_lo <= h_hi <= 180 and 0 <= s_lo <= s_hi <= 255 and 0 <= v_lo <= v_hi <= 255):
            raise ValueError(f'invalid hsv range at block {i // 6}: {vals[i:i + 6]}')
        ranges.append((h_lo, s_lo, v_lo, h_hi, s_hi, v_hi))
    return ranges


def default_hsv_colors() -> Dict[str, List[HsvRange]]:
    return {k: parse_hsv_flat(v) for k, v in DEFAULT_HSV_FLAT.items()}


@dataclass(frozen=True)
class VisionParams:
    """算法侧全部可调参数；节点侧（话题、超时）参数在 vision_pose_node 中单独声明。"""

    box_size: float = 0.10
    hsv_colors: Dict[str, List[HsvRange]] = field(default_factory=default_hsv_colors)

    # 颜色掩膜与候选
    morph_kernel_px: int = 3
    min_mask_pixels: int = 300
    max_bbox_aspect: float = 4.0
    ambiguity_area_ratio: float = 1.5
    hint_accept_px: float = 60.0
    hint_snap_ratio: float = 0.5

    # 深度 ROI
    mask_erode_px: int = 3
    depth_min: float = 0.05
    depth_max: float = 1.5
    min_depth_points: int = 150
    max_depth_invalid_ratio: float = 0.20
    voxel_size: float = 0.004
    hint_crop_radius: float = 0.0

    # 平面与矩形拟合
    ransac_iters: int = 300
    ransac_seed: int = 0
    plane_inlier_thresh: float = 0.005
    min_plane_inlier_ratio: float = 0.45
    max_edge_rel_err: float = 0.10
    max_face_tilt_deg: float = 10.0
    conf_inlier_points: int = 800
    min_confidence: float = 0.50

    # 输出校核
    hint_max_offset: float = 0.0

    def color_ranges(self, goods_id: str) -> Optional[List[HsvRange]]:
        """按 goods_id 取 HSV 区间；未知返回 None（大小写不敏感）。"""
        if not goods_id:
            return None
        return self.hsv_colors.get(goods_id.strip().lower())


def algorithm_default_mapping() -> Dict[str, object]:
    """全部算法侧参数的扁平默认值（不含 hsv_colors 结构体，改为 hsv_<color> 列表）。

    节点用它逐项 declare_parameter，保证 YAML / 代码默认值单一来源。
    """
    import dataclasses

    base = VisionParams()
    mapping: Dict[str, object] = {f'hsv_{k}': list(v) for k, v in DEFAULT_HSV_FLAT.items()}
    for f in dataclasses.fields(VisionParams):
        if f.name == 'hsv_colors':
            continue
        mapping[f.name] = getattr(base, f.name)
    return mapping


def params_from_mapping(mapping: Mapping) -> VisionParams:
    """从扁平参数字典（YAML ros__parameters 或节点参数）构造 VisionParams。

    颜色键约定为 hsv_<goods_id>: [h,s,v,...]，可增删新颜色键；
    未出现的键走 dataclass 默认值。
    """
    colors: Dict[str, List[HsvRange]] = {}
    for key, val in mapping.items():
        if isinstance(key, str) and key.startswith('hsv_') and isinstance(val, (list, tuple)):
            colors[key[4:].lower()] = parse_hsv_flat(val)
    if not colors:
        colors = default_hsv_colors()

    def get(name, default):
        v = mapping.get(name)
        return default if v is None else v

    base = VisionParams()
    return VisionParams(
        box_size=float(get('box_size', base.box_size)),
        hsv_colors=colors,
        morph_kernel_px=int(get('morph_kernel_px', base.morph_kernel_px)),
        min_mask_pixels=int(get('min_mask_pixels', base.min_mask_pixels)),
        max_bbox_aspect=float(get('max_bbox_aspect', base.max_bbox_aspect)),
        ambiguity_area_ratio=float(get('ambiguity_area_ratio', base.ambiguity_area_ratio)),
        hint_accept_px=float(get('hint_accept_px', base.hint_accept_px)),
        hint_snap_ratio=float(get('hint_snap_ratio', base.hint_snap_ratio)),
        mask_erode_px=int(get('mask_erode_px', base.mask_erode_px)),
        depth_min=float(get('depth_min', base.depth_min)),
        depth_max=float(get('depth_max', base.depth_max)),
        min_depth_points=int(get('min_depth_points', base.min_depth_points)),
        max_depth_invalid_ratio=float(get('max_depth_invalid_ratio', base.max_depth_invalid_ratio)),
        voxel_size=float(get('voxel_size', base.voxel_size)),
        hint_crop_radius=float(get('hint_crop_radius', base.hint_crop_radius)),
        ransac_iters=int(get('ransac_iters', base.ransac_iters)),
        ransac_seed=int(get('ransac_seed', base.ransac_seed)),
        plane_inlier_thresh=float(get('plane_inlier_thresh', base.plane_inlier_thresh)),
        min_plane_inlier_ratio=float(get('min_plane_inlier_ratio', base.min_plane_inlier_ratio)),
        max_edge_rel_err=float(get('max_edge_rel_err', base.max_edge_rel_err)),
        max_face_tilt_deg=float(get('max_face_tilt_deg', base.max_face_tilt_deg)),
        conf_inlier_points=int(get('conf_inlier_points', base.conf_inlier_points)),
        min_confidence=float(get('min_confidence', base.min_confidence)),
        hint_max_offset=float(get('hint_max_offset', base.hint_max_offset)),
    )


def load_params_yaml(path: str) -> VisionParams:
    """离线读取 vision_params.yaml（支持 /**、节点名或裸 ros__parameters 三种层级）。"""
    import yaml

    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f)

    def find_params(node):
        if isinstance(node, dict):
            if 'ros__parameters' in node and isinstance(node['ros__parameters'], dict):
                return node['ros__parameters']
            for v in node.values():
                found = find_params(v)
                if found is not None:
                    return found
        return None

    params = find_params(data)
    if params is None:
        raise ValueError(f'no ros__parameters found in {path}')
    return params_from_mapping(params)
