#include "amr_behavior_manager/bt_nodes.h"

#include "behaviortree_cpp/bt_factory.h"
#include "behaviortree_cpp/condition_node.h"
#include "behaviortree_cpp/action_node.h"
#include "behaviortree_cpp/control_node.h"

#include <chrono>


namespace amr_behavior_manager
{

class NavigateToPoseStatefulNode : public BT::StatefulActionNode
{
public:
    NavigateToPoseStatefulNode(const std::string& name, const BT::NodeConfig& config)
        : BT::StatefulActionNode(name, config)
    {
    }

    static BT::PortsList providedPorts()
    {
        return {BT::InputPort<geometry_msgs::msg::PoseStamped>("goal")};
    }

    BT::NodeStatus onStart() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        auto goal = getInput<geometry_msgs::msg::PoseStamped>("goal");
        if(!context || !goal || !context->navigate)
            return BT::NodeStatus::FAILURE;
        if(goal.value().header.frame_id.empty())
            return BT::NodeStatus::FAILURE;
        return context->navigate(goal.value()) ? BT::NodeStatus::RUNNING : BT::NodeStatus::FAILURE;
    }

    BT::NodeStatus onRunning() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        if(!context || !context->navigation_status)
            return BT::NodeStatus::RUNNING;
        int status = context->navigation_status();
        if(status == 0)
            return BT::NodeStatus::RUNNING;
        return status == 1 ? BT::NodeStatus::SUCCESS : BT::NodeStatus::FAILURE;
    }

    void onHalted() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        if(context && context->cancel_navigation)
            context->cancel_navigation();
    }
};

class GateTrafficNode : public BT::ControlNode
{
public:
    GateTrafficNode(const std::string& name, const BT::NodeConfig& config)
        : BT::ControlNode(name, config)
    {
    }

    static BT::PortsList providedPorts()
    {
        return {};
    }

    BT::NodeStatus tick() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        bool granted =
            context && context->traffic_granted && context->traffic_granted();
        if(!granted)
            return BT::NodeStatus::RUNNING;
        return children_nodes_.at(0)->executeTick();
    }
};

class GraspStatefulNode : public BT::StatefulActionNode
{
public:
    GraspStatefulNode(const std::string& name, const BT::NodeConfig& config)
        : BT::StatefulActionNode(name, config)
    {
    }

    static BT::PortsList providedPorts()
    {
        return {};
    }

    BT::NodeStatus onStart() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        if(!context || !context->grasp)
            return BT::NodeStatus::FAILURE;
        context->grasp();
        m_seconds = context->grasp_seconds ? context->grasp_seconds() : 0.0;
        m_start = std::chrono::steady_clock::now();
        return BT::NodeStatus::RUNNING;
    }

    BT::NodeStatus onRunning() override
    {
        auto elapsed = std::chrono::duration<double>(
            std::chrono::steady_clock::now() - m_start).count();
        if(elapsed < m_seconds)
            return BT::NodeStatus::RUNNING;

        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        if(context && context->transporting)
            context->transporting();
        return BT::NodeStatus::SUCCESS;
    }

    void onHalted() override
    {
        m_seconds = 0.0;
    }

private:
    std::chrono::steady_clock::time_point m_start;
    double m_seconds = 0.0;
};

class PlaceStatefulNode : public BT::StatefulActionNode
{
public:
    PlaceStatefulNode(const std::string& name, const BT::NodeConfig& config)
        : BT::StatefulActionNode(name, config)
    {
    }

    static BT::PortsList providedPorts()
    {
        return {};
    }

    BT::NodeStatus onStart() override
    {
        auto context = config().blackboard->get<std::shared_ptr<BtContext>>("bt_context");
        if(!context || !context->place)
            return BT::NodeStatus::FAILURE;
        context->place();
        m_seconds = context->place_seconds ? context->place_seconds() : 0.0;
        m_start = std::chrono::steady_clock::now();
        return BT::NodeStatus::RUNNING;
    }

    BT::NodeStatus onRunning() override
    {
        auto elapsed = std::chrono::duration<double>(
            std::chrono::steady_clock::now() - m_start).count();
        if(elapsed < m_seconds)
            return BT::NodeStatus::RUNNING;
        return BT::NodeStatus::SUCCESS;
    }

    void onHalted() override
    {
        m_seconds = 0.0;
    }

private:
    std::chrono::steady_clock::time_point m_start;
    double m_seconds = 0.0;
};

void registerAmrBtNodes(
    BT::BehaviorTreeFactory& factory,
    std::shared_ptr<BtContext> context)
{
    factory.registerSimpleCondition(
        "GoodsApproved",
        [context](BT::TreeNode& node)
        {
            (void)node;
            return context && context->goods_approved && context->goods_approved()
                ? BT::NodeStatus::SUCCESS
                : BT::NodeStatus::FAILURE;
        });

    factory.registerSimpleCondition(
        "TrafficGranted",
        [context](BT::TreeNode& node)
        {
            (void)node;
            return context && context->traffic_granted && context->traffic_granted()
                ? BT::NodeStatus::SUCCESS
                : BT::NodeStatus::FAILURE;
        });

    factory.registerSimpleCondition(
        "BatteryOK",
        [context](BT::TreeNode& node)
        {
            (void)node;
            return context && context->battery_low && context->battery_low()
                ? BT::NodeStatus::FAILURE
                : BT::NodeStatus::SUCCESS;
        });

    factory.registerNodeType<NavigateToPoseStatefulNode>("NavigateToPose");
    factory.registerNodeType<GateTrafficNode>("GateTraffic");

    factory.registerNodeType<GraspStatefulNode>("Grasp");
    factory.registerNodeType<PlaceStatefulNode>("Place");

    factory.registerSimpleAction(
        "Report",
        [context](BT::TreeNode&)
        {
            if(context && context->report)
                context->report(true);
            return BT::NodeStatus::SUCCESS;
        });

    factory.registerSimpleAction(
        "AbortAndReport",
        [context](BT::TreeNode&)
        {
            if(context && context->report)
                context->report(false);
            if(context && context->release_traffic_right)
                context->release_traffic_right();
            return BT::NodeStatus::FAILURE;
        });

    factory.registerSimpleAction(
        "ReleaseTrafficRight",
        [context](BT::TreeNode&)
        {
            if(context && context->release_traffic_right)
                context->release_traffic_right();
            return BT::NodeStatus::SUCCESS;
        });
}

}
