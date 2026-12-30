"""amr_vision_pose 节点：订阅腕部 RGB-D，提供 EstimatePose 服务.

职责仅限 ROS 接线：取最新帧 → 查 TF(optical→base_link) → 调纯函数 pipeline.estimate_pose → 填 srv。
不做状态机、缓存、占用表、MoveIt 调用与 attach（均归 P5 amr_manipulation）。
"""

import numpy as np
import rclpy
from cv_bridge import CvBridge
from geometry_msgs.msg import PoseStamped
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, Image
from tf2_ros import Buffer, TransformListener

from amr_interfaces.srv import EstimatePose

from .params import (METHOD_PLANE_RECT, REASON_NO_FRAME,
                     REASON_UNSUPPORTED_SOURCE, algorithm_default_mapping,
                     params_from_mapping)
from .pipeline import estimate_pose
from .depth_roi import depth_to_meters


def quat_to_matrix(x: float, y: float, z: float, w: float) -> np.ndarray:
    """单位四元数 → 3x3 旋转矩阵（输入自动归一化）。"""
    n = float(np.sqrt(x * x + y * y + z * z + w * w))
    if n < 1e-12:
        return np.eye(3)
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def matrix_to_quat(R: np.ndarray):
    """3x3 旋转矩阵 → (x, y, z, w)，用分支法避免除零。"""
    m = np.asarray(R, dtype=np.float64)
    tr = m[0, 0] + m[1, 1] + m[2, 2]
    if tr > 0.0:
        s = np.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    return float(x), float(y), float(z), float(w)


class VisionPoseNode(Node):

    def __init__(self):
        super().__init__('amr_vision_pose')

        # ---- 节点侧参数 ----
        self.declare_parameter('robot_prefix', '')
        self.declare_parameter('base_frame', '')
        self.declare_parameter('image_topic', 'wrist_camera/image_raw')
        self.declare_parameter('depth_topic', 'wrist_camera/depth/image_raw')
        self.declare_parameter('camera_info_topic', 'wrist_camera/camera_info')
        self.declare_parameter('service_name', 'vision/estimate_pose')
        self.declare_parameter('depth_scale', 0.0)
        self.declare_parameter('max_frame_age_ms', 500.0)
        self.declare_parameter('sync_tolerance_ms', 100.0)

        # ---- 算法侧参数：默认值与 VisionParams 单一来源，可被 yaml 覆盖 ----
        defaults = algorithm_default_mapping()
        for name, value in defaults.items():
            self.declare_parameter(name, value)
        mapping = {name: self.get_parameter(name).value for name in defaults}
        self.params = params_from_mapping(mapping)

        gp = self.get_parameter
        self._robot_prefix = str(gp('robot_prefix').value or '')
        base_frame = str(gp('base_frame').value or '')
        self._base_frame = base_frame if base_frame else f'{self._robot_prefix}base_link'
        self._depth_scale = float(gp('depth_scale').value)
        self._max_frame_age_ms = float(gp('max_frame_age_ms').value)
        self._sync_tolerance_ms = float(gp('sync_tolerance_ms').value)

        self._bridge = CvBridge()
        self._img_msg = None
        self._depth_msg = None
        self._info_msg = None

        self._tf_buffer = Buffer()
        self._tf_listener = TransformListener(self._tf_buffer, self)

        self.create_subscription(Image, str(gp('image_topic').value), self._on_image, 5)
        self.create_subscription(Image, str(gp('depth_topic').value), self._on_depth, 5)
        self.create_subscription(CameraInfo, str(gp('camera_info_topic').value),
                                 self._on_info, 5)
        self.create_service(EstimatePose, str(gp('service_name').value),
                            self._on_request)

        self.get_logger().info(
            f'[amr_vision_pose] ready: base_frame={self._base_frame}, '
            f'service={self.get_namespace()}/{gp("service_name").value}, '
            f'colors={sorted(self.params.hsv_colors.keys())}')

    # ------------------------------------------------------------------ 回调
    def _on_image(self, msg: Image):
        self._img_msg = msg

    def _on_depth(self, msg: Image):
        self._depth_msg = msg

    def _on_info(self, msg: CameraInfo):
        self._info_msg = msg

    # ------------------------------------------------------------------ 工具
    def _now_sec(self) -> float:
        return float(self.get_clock().now().nanoseconds) * 1e-9

    @staticmethod
    def _stamp_sec(msg) -> float:
        return float(msg.header.stamp.sec) + float(msg.header.stamp.nanosec) * 1e-9

    def _fail(self, resp, reason: str, goods_id: str, detail: str = ''):
        resp.success = False
        resp.reason = reason
        resp.goods_id = goods_id
        resp.confidence = 0.0
        resp.inlier_count = 0
        resp.method = ''
        self.get_logger().info(
            f'[amr_vision_pose] {goods_id or "*"} -> FAIL {reason}'
            + (f' ({detail})' if detail else ''))
        return resp

    # ------------------------------------------------------------------ 服务
    def _on_request(self, req, resp):
        goods_id = str(req.goods_id or '').strip().lower()
        source = str(req.camera_source or '').strip().lower()
        if source not in ('', 'wrist'):
            return self._fail(resp, REASON_UNSUPPORTED_SOURCE, goods_id,
                              f'camera_source={source}')

        if self._img_msg is None or self._depth_msg is None or self._info_msg is None:
            return self._fail(resp, REASON_NO_FRAME, goods_id, 'no frame received')

        now = self._now_sec()
        t_img = self._stamp_sec(self._img_msg)
        t_depth = self._stamp_sec(self._depth_msg)
        if abs(now - t_depth) * 1000.0 > self._max_frame_age_ms:
            return self._fail(resp, REASON_NO_FRAME, goods_id,
                              f'stale depth age={(now - t_depth) * 1000.0:.0f}ms')
        if abs(t_img - t_depth) * 1000.0 > self._sync_tolerance_ms:
            return self._fail(resp, REASON_NO_FRAME, goods_id,
                              'rgb/depth timestamps out of sync')

        try:
            bgr = self._bridge.imgmsg_to_cv2(self._img_msg, desired_encoding='bgr8')
            depth_raw = self._bridge.imgmsg_to_cv2(self._depth_msg,
                                                   desired_encoding='passthrough')
        except Exception as exc:  # noqa: BLE001  cv_bridge 转换失败原因多样
            return self._fail(resp, REASON_NO_FRAME, goods_id, f'cv_bridge: {exc}')

        K = np.asarray(self._info_msg.k, dtype=np.float64)
        if K.shape != (9,) or not np.all(np.isfinite(K)) or K[0] <= 0.0 or K[4] <= 0.0:
            return self._fail(resp, REASON_NO_FRAME, goods_id, 'invalid camera_info K')
        K = K.reshape(3, 3)

        depth_m = depth_to_meters(depth_raw, self._depth_scale)

        # TF: optical frame -> base_link（用最新可用的静态/动态 TF）
        optical_frame = self._depth_msg.header.frame_id or self._img_msg.header.frame_id
        if not optical_frame:
            return self._fail(resp, REASON_NO_FRAME, goods_id, 'empty frame_id')
        try:
            tf = self._tf_buffer.lookup_transform(self._base_frame, optical_frame, Time())
        except Exception as exc:  # noqa: BLE001  tf2 异常类型随版本
            return self._fail(resp, REASON_NO_FRAME, goods_id,
                              f'tf {self._base_frame}<-{optical_frame}: {exc}')

        T = np.eye(4)
        T[:3, :3] = quat_to_matrix(tf.transform.rotation.x, tf.transform.rotation.y,
                                   tf.transform.rotation.z, tf.transform.rotation.w)
        T[:3, 3] = [tf.transform.translation.x, tf.transform.translation.y,
                    tf.transform.translation.z]

        # hint 可选：四元数全零/范数过小视为未给
        hint_pos = None
        hint_yaw = None
        h = req.hint
        q_norm = float(np.sqrt(h.orientation.x ** 2 + h.orientation.y ** 2
                               + h.orientation.z ** 2 + h.orientation.w ** 2))
        if q_norm > 0.5 and np.isfinite(h.position.x) and np.isfinite(h.position.y) \
                and np.isfinite(h.position.z):
            hint_pos = np.array([h.position.x, h.position.y, h.position.z], dtype=np.float64)
            qx, qy, qz, qw = (h.orientation.x / q_norm, h.orientation.y / q_norm,
                              h.orientation.z / q_norm, h.orientation.w / q_norm)
            hint_yaw = float(np.arctan2(2.0 * (qw * qz + qx * qy),
                                        1.0 - 2.0 * (qy * qy + qz * qz)))

        est = estimate_pose(bgr, depth_m, K, T, self.params, goods_id=goods_id,
                            hint_position=hint_pos, hint_yaw=hint_yaw,
                            target_ref=str(req.target_ref or ''))

        resp.success = bool(est.success)
        resp.reason = str(est.reason)
        resp.goods_id = str(est.goods_id or goods_id)
        resp.confidence = float(est.confidence)
        resp.inlier_count = int(est.inlier_count)
        resp.method = str(est.method or METHOD_PLANE_RECT) if est.success else ''
        resp.pose = PoseStamped()
        resp.pose.header.stamp = self._depth_msg.header.stamp
        resp.pose.header.frame_id = self._base_frame
        if est.position is not None and est.rotation is not None:
            resp.pose.pose.position.x = float(est.position[0])
            resp.pose.pose.position.y = float(est.position[1])
            resp.pose.pose.position.z = float(est.position[2])
            qx, qy, qz, qw = matrix_to_quat(est.rotation)
            resp.pose.pose.orientation.x = qx
            resp.pose.pose.orientation.y = qy
            resp.pose.pose.orientation.z = qz
            resp.pose.pose.orientation.w = qw

        if est.success:
            self.get_logger().info(
                f'[amr_vision_pose] {resp.goods_id} -> OK pos='
                f'({est.position[0]:.3f},{est.position[1]:.3f},{est.position[2]:.3f}) '
                f'yaw={est.yaw():.2f}rad conf={est.confidence:.2f} inliers={est.inlier_count}')
        else:
            self.get_logger().info(
                f'[amr_vision_pose] {resp.goods_id or "*"} -> FAIL {est.reason}'
                + (f' ({est.detail})' if est.detail else ''))
        return resp


def main(args=None):
    rclpy.init(args=args)
    node = VisionPoseNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
