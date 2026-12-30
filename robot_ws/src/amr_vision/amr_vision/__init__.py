"""V4 P4 纯视觉感知包.

模块划分（纯函数可离线单测，节点只做 ROS 接线）：
  params          参数与 reason 码（dataclass + YAML 读取）
  color_selector  HSV 阈值 → 掩膜 → 连通域候选 → 选目标
  depth_roi       掩膜腐蚀 → 深度反投影 → 去噪/降采样/裁剪
  pose_fitter     RANSAC 平面 → 最小外接矩形 → 6D（PLANE_RECT）
  pipeline        一帧 RGB-D + 外参 → PoseEstimate（V0 离线端到端入口）
  vision_pose_node  ROS2 节点 amr_vision_pose（订阅图像、提供 EstimatePose 服务）
"""

__all__ = ['params', 'color_selector', 'depth_roi', 'pose_fitter', 'pipeline']
