#pragma once

#include <memory>
#include <string>

#include "behaviortree_cpp/bt_factory.h"
#include "amr_behavior_manager/bt_nodes.h"
#include "geometry_msgs/msg/pose_stamped.hpp"
#include "behaviortree_cpp/loggers/groot2_publisher.h"

namespace amr_behavior_manager
{

class BehaviorTreeRuntime
{
public:
    bool init(
        const std::string& task_xml,
        const std::string& task_tree_id,
        const std::string& home_xml,
        const std::string& home_tree_id = "HomeTree");
    ~BehaviorTreeRuntime();

    void setGroot2Port(unsigned port);

    void reset();
    void switchToTaskTree();
    void switchToHomeTree();

    void setGoodsApproved(bool value);
    void setTrafficGranted(bool value);
    void setBatteryLow(bool value);
    void setGoal(const geometry_msgs::msg::PoseStamped& goal);
    void setPickupGoal(const geometry_msgs::msg::PoseStamped& goal);
    void setDropoffGoal(const geometry_msgs::msg::PoseStamped& goal);
    void setHomeGoal(const geometry_msgs::msg::PoseStamped& goal);
    std::shared_ptr<BtContext> context();

    BT::NodeStatus tickOnce();

private:
    void createTree();

    BT::BehaviorTreeFactory m_factory;
    std::unique_ptr<BT::Tree> m_tree;
    BT::Blackboard::Ptr m_blackboard;
    std::shared_ptr<BtContext> m_context;
    std::unique_ptr<BT::Groot2Publisher> m_groot2;
    std::string m_task_tree_id;
    std::string m_home_tree_id;
    std::string m_tree_id;
    unsigned m_groot2_port = 0;
};

}
