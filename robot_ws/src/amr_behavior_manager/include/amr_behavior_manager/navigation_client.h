#pragma once

#include <chrono>
#include <functional>
#include <memory>
#include <mutex>

#include "rclcpp/rclcpp.hpp"
#include "rclcpp_action/rclcpp_action.hpp"
#include "geometry_msgs/msg/pose_stamped.hpp"
#include "geometry_msgs/msg/twist.hpp"

#include "amr_interfaces/action/amr_navigate_to_pose.hpp"
#include "amr_interfaces/srv/get_robot_pose.hpp"
#include "amr_interfaces/msg/robot_pose.hpp"

namespace amr_behavior_manager
{

// amr_navigation 客户端统一封装
// 所有接口使用相对名，robot namespace（如 /robot_01）
class NavigationClient
{
public:
    using AmrNavigateToPose = amr_interfaces::action::AmrNavigateToPose;
    using GoalHandle = rclcpp_action::ClientGoalHandle<AmrNavigateToPose>;
    using RobotPose = amr_interfaces::msg::RobotPose;
    using GetRobotPose = amr_interfaces::srv::GetRobotPose;

    using FeedbackCallback = std::function<void(const std::shared_ptr<const AmrNavigateToPose::Feedback> feedback)>;
    using ResultCallback = std::function<void(const GoalHandle::WrappedResult & result)>;
    using PoseQueryCallback = std::function<void(bool success, double x, double y, double yaw)>;

    explicit NavigationClient(rclcpp::Node::SharedPtr node);

    // 等待 navigation server 可用
    bool waitForActionServer(const std::chrono::seconds &timeout = std::chrono::seconds(5));

    // 发送单点导航目标，返回 false 表示 action server 不可用
    bool navigateToPose(const geometry_msgs::msg::PoseStamped &goal);

    // 取消当前导航
    void cancelNavigation();

    // 是否有活动导航 goal（用于避免在忙时重复发 goal 的噪声）
    bool isGoalActive() const;

    // 最近一次 robot_pose（1Hz 订阅缓存；无导航任务时也可用）
    RobotPose::SharedPtr getLatestPose() const;

    // 按需查询位姿（异步服务调用）
    void queryPoseAsync(PoseQueryCallback callback);

    void setFeedbackCallback(FeedbackCallback cb);
    void setResultCallback(ResultCallback cb);

private:
    void poseSubscriptionCallback(const RobotPose::SharedPtr msg);
    void publishZeroVelocity();

    rclcpp::Node::SharedPtr m_node;
    rclcpp_action::Client<AmrNavigateToPose>::SharedPtr m_action_client;
    rclcpp::Client<GetRobotPose>::SharedPtr m_pose_service_client;
    rclcpp::Subscription<RobotPose>::SharedPtr m_pose_sub;
    rclcpp::Publisher<geometry_msgs::msg::Twist>::SharedPtr m_cmd_vel_pub;

    // 当前目标句柄：取消 / 状态查询用（每次发送后更新）
    GoalHandle::SharedPtr m_current_goal_handle;
    bool m_goal_active = false;

    mutable std::mutex m_pose_mutex;
    RobotPose::SharedPtr m_latest_pose;

    FeedbackCallback m_feedback_cb;
    ResultCallback m_result_cb;
};

}
