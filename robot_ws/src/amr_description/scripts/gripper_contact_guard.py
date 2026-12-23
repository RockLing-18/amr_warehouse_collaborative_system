#!/usr/bin/env python3
"""夹爪接触保护（位置误差等效力反馈，P4 仿真版）。

原理：
  订阅 joint_trajectory_controller 发布的 controller_state（含 desired/actual 位置与实际速度）。
  闭合过程中若两指实际位置停滞、而目标位置仍超出实际位置超过阈值（默认 2 mm），
  判定为「夹到货物」，立即向 follow_joint_trajectory 发送抢占目标 = 当前实际位置，
  使夹爪当场停住，不再继续硬顶。

  与真实力控的区别：本节点不测力，用「位置误差 + 速度停滞」等效判断接触；
  仿真里无需改 URDF / 换 effort 控制器，即可避免夹爪傻压。
  同时发布 ~/grasp_contact (std_msgs/Bool) 供后续抓取闭环使用。

运行：由 spawn_amr.launch.py 在 /robot01 命名空间下自动拉起；也可单独运行：
  ros2 run amr_description gripper_contact_guard.py --ros-args -r __ns:=/robot01
"""

import rclpy
from builtin_interfaces.msg import Duration
from control_msgs.action import FollowJointTrajectory
from control_msgs.msg import JointTrajectoryControllerState
from rclpy.action import ActionClient
from rclpy.node import Node
from std_msgs.msg import Bool
from trajectory_msgs.msg import JointTrajectoryPoint


class GripperContactGuard(Node):
    def __init__(self):
        super().__init__('gripper_contact_guard')

        self.declare_parameter('controller_name', 'amr_gripper_trajectory_controller')
        self.declare_parameter('error_threshold', 0.002)    # m，位置误差阈值（2 mm）
        self.declare_parameter('stall_velocity', 0.002)     # m/s，判定停滞的速度上限
        self.declare_parameter('stall_duration', 0.06)      # s，持续停滞多久才触发，滤掉启动跟踪滞后
        self.declare_parameter('cooldown', 0.5)             # s，触发后冷却，避免重复抢占
        self.declare_parameter('hold_duration', 0.2)        # s，保持当前位置的目标时长
        self.declare_parameter('min_position', 0.0)         # m，与 gripper_stroke 共同限幅
        self.declare_parameter('max_position', 0.03)        # m，amr_v1.yaml gripper.stroke

        controller = self.get_parameter('controller_name').value
        self._state_sub = self.create_subscription(
            JointTrajectoryControllerState,
            f'{controller}/controller_state',
            self._on_controller_state,
            20,
        )
        self._action_client = ActionClient(
            self, FollowJointTrajectory, f'{controller}/follow_joint_trajectory'
        )
        self._contact_pub = self.create_publisher(Bool, '~/grasp_contact', 10)
        # 1 Hz 心跳发布当前接触状态：即使无状态变化，echo 也能看到 false/true，便于现场确认节点存活
        self.create_timer(1.0, self._publish_contact_state)

        self._joint_names = []
        self._stall_start = None
        self._last_trigger = None
        self._contact = False

        self.get_logger().info(
            f'gripper_contact_guard ready: controller={controller}, '
            f'error_threshold={self.get_parameter("error_threshold").value * 1000:.1f} mm'
        )

    def _now(self):
        return self.get_clock().now()

    def _publish_contact_state(self):
        self._contact_pub.publish(Bool(data=self._contact))

    def _on_controller_state(self, msg: JointTrajectoryControllerState):
        names = list(msg.joint_names)
        if len(names) < 2:
            return
        desired = list(msg.desired.positions)
        actual = list(msg.actual.positions)
        vel = list(msg.actual.velocities)
        if len(desired) < 2 or len(actual) < 2 or len(vel) < 2:
            return
        self._joint_names = names

        err_threshold = float(self.get_parameter('error_threshold').value)
        stall_vel = float(self.get_parameter('stall_velocity').value)
        stall_dur = float(self.get_parameter('stall_duration').value)
        cooldown = float(self.get_parameter('cooldown').value)

        errors = [desired[i] - actual[i] for i in range(2)]
        # 两指都「想继续向内合」且误差超阈值
        closing_blocked = all(e > err_threshold for e in errors)
        stalled = all(abs(v) < stall_vel for v in vel[:2])
        # 张开动作：复位接触标志，允许下一轮抓取重新检测
        opening = all(e < -err_threshold for e in errors)
        if opening:
            self._contact = False
            self._contact_pub.publish(Bool(data=False))
            self._stall_start = None
            return

        now = self._now()
        if closing_blocked and stalled:
            if self._stall_start is None:
                self._stall_start = now
                return
            elapsed = (now - self._stall_start).nanoseconds * 1e-9
            if elapsed < stall_dur:
                return
            if self._last_trigger is not None:
                since = (now - self._last_trigger).nanoseconds * 1e-9
                if since < cooldown:
                    return
            self._trigger_contact_hold(names, actual, errors, now)
            return

        self._stall_start = None

    def _trigger_contact_hold(self, names, actual, errors, now):
        lo = float(self.get_parameter('min_position').value)
        hi = float(self.get_parameter('max_position').value)
        hold_positions = [min(hi, max(lo, float(p))) for p in actual[:2]]

        goal = FollowJointTrajectory.Goal()
        goal.trajectory.joint_names = names
        point = JointTrajectoryPoint()
        point.positions = hold_positions
        hold_dur = float(self.get_parameter('hold_duration').value)
        point.time_from_start = Duration(
            sec=int(hold_dur), nanosec=int((hold_dur - int(hold_dur)) * 1e9)
        )
        goal.trajectory.points = [point]

        if not self._action_client.server_is_ready():
            self.get_logger().warn('follow_joint_trajectory not ready, contact hold skipped')
            return

        self._action_client.async_send_goal(goal)
        self._contact = True
        self._last_trigger = now
        self._stall_start = None
        self._contact_pub.publish(Bool(data=True))
        self.get_logger().warn(
            'CONTACT DETECTED: desired-actual = '
            f'[{errors[0] * 1000:.1f}, {errors[1] * 1000:.1f}] mm, '
            f'hold at [{hold_positions[0] * 1000:.1f}, {hold_positions[1] * 1000:.1f}] mm'
        )


def main(args=None):
    rclpy.init(args=args)
    node = GripperContactGuard()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
