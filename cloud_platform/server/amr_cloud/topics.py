"""Cloud-side mirror of common/mqtt/mqtt_topic.h. Never inline these in business code."""

REGISTER = "warehouse/{}/register"
REGISTER_ACK = "warehouse/{}/register/ack"
HEARTBEAT = "warehouse/{}/heartbeat"
ROBOT_STATUS = "warehouse/{}/robot/status"
TASK = "warehouse/{}/task"
TASK_STATUS = "warehouse/{}/task/status"
MAP_SYNC = "warehouse/{}/map/sync"

SUBSCRIBE = {
    "register": REGISTER.replace("{}", "+"),
    "heartbeat": HEARTBEAT.replace("{}", "+"),
    "robot": ROBOT_STATUS.replace("{}", "+"),
    "task_status": TASK_STATUS.replace("{}", "+"),
}


def register(wid: str) -> str: return REGISTER.format(wid)
def register_ack(wid: str) -> str: return REGISTER_ACK.format(wid)
def heartbeat(wid: str) -> str: return HEARTBEAT.format(wid)
def robot_status(wid: str) -> str: return ROBOT_STATUS.format(wid)
def task(wid: str) -> str: return TASK.format(wid)
def task_status(wid: str) -> str: return TASK_STATUS.format(wid)
def map_sync(wid: str) -> str: return MAP_SYNC.format(wid)


def warehouse_from_topic(topic: str) -> str | None:
    parts = topic.split("/")
    return parts[1] if len(parts) >= 3 and parts[0] == "warehouse" else None
