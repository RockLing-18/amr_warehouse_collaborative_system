import os


# 默认edge_server地址
DEFAULT_EDGE_SERVER = "http://127.0.0.1:8080"

# 地图必须文件
REQUIRED_WAREHOUSE_FILES = [
    "zones.yaml",
    "stations.yaml",
    "walls.yaml"
]

# 地图可选文件：无 narrow 区域时允许不存在
OPTIONAL_WAREHOUSE_FILES = [
    "traffic_gates.yaml"
]

# 窄道几何校验阈值（TBD-021/038/039：数值待 V2 联调实测，此处为校验用临时默认）
TRAFFIC_GATE_VALIDATION = {
    "min_l_pull": 2.0,
    "min_release_clearance": 0.3,
    "vehicle_width": 0.3,
    "d_queue_spacing": 0.5,
    "channel_width_margin": 0.2,
}

# 临时输出目录
PACKAGE_DIR = "output"
