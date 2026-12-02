#include "amr_behavior_manager/behavior_tree_runtime.h"
#include "amr_behavior_manager/bt_nodes.h"

namespace amr_behavior_manager
{

bool BehaviorTreeRuntime::init(
    const std::string& task_xml,
    const std::string& task_tree_id,
    const std::string& home_xml,
    const std::string& home_tree_id)
{
    m_task_tree_id = task_tree_id;
    m_home_tree_id = home_tree_id;
    m_context = std::make_shared<BtContext>();
    registerAmrBtNodes(m_factory, m_context);
    m_factory.registerBehaviorTreeFromFile(task_xml);
    m_factory.registerBehaviorTreeFromFile(home_xml);
    switchToTaskTree();
    return true;
}

void BehaviorTreeRuntime::createTree()
{
    m_tree = std::make_unique<BT::Tree>(m_factory.createTree(m_tree_id));
    m_blackboard = m_tree->rootBlackboard();
    m_blackboard->set("bt_context", m_context);

    setGoodsApproved(false);
    setTrafficGranted(false);
    setBatteryLow(false);
    m_blackboard->set("goal", geometry_msgs::msg::PoseStamped{});
    m_blackboard->set("pickup_goal", geometry_msgs::msg::PoseStamped{});
    m_blackboard->set("dropoff_goal", geometry_msgs::msg::PoseStamped{});
    m_blackboard->set("home_goal", geometry_msgs::msg::PoseStamped{});
}

void BehaviorTreeRuntime::reset()
{
    switchToTaskTree();
}

void BehaviorTreeRuntime::switchToTaskTree()
{
    if(m_task_tree_id.empty())
        return;
    m_tree_id = m_task_tree_id;
    createTree();
}

void BehaviorTreeRuntime::switchToHomeTree()
{
    if(m_home_tree_id.empty())
        return;
    m_tree_id = m_home_tree_id;
    createTree();
}

void BehaviorTreeRuntime::setGoodsApproved(bool value)
{
    if(m_blackboard)
        m_blackboard->set("goods_approved", value);
}

void BehaviorTreeRuntime::setTrafficGranted(bool value)
{
    if(m_blackboard)
        m_blackboard->set("traffic_granted", value);
}

void BehaviorTreeRuntime::setBatteryLow(bool value)
{
    if(m_blackboard)
        m_blackboard->set("battery_low", value);
}

void BehaviorTreeRuntime::setGoal(const geometry_msgs::msg::PoseStamped& goal)
{
    if(m_blackboard)
        m_blackboard->set("goal", goal);
}

void BehaviorTreeRuntime::setPickupGoal(const geometry_msgs::msg::PoseStamped& goal)
{
    if(m_blackboard)
        m_blackboard->set("pickup_goal", goal);
}

void BehaviorTreeRuntime::setDropoffGoal(const geometry_msgs::msg::PoseStamped& goal)
{
    if(m_blackboard)
        m_blackboard->set("dropoff_goal", goal);
}

void BehaviorTreeRuntime::setHomeGoal(const geometry_msgs::msg::PoseStamped& goal)
{
    if(m_blackboard)
        m_blackboard->set("home_goal", goal);
}

std::shared_ptr<BtContext> BehaviorTreeRuntime::context()
{
    return m_context;
}

BT::NodeStatus BehaviorTreeRuntime::tickOnce()
{
    if(!m_tree)
        return BT::NodeStatus::IDLE;
    return m_tree->tickOnce();
}

}
