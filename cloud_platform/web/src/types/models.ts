export type WarehouseStatus = 'online' | 'offline'
export type TaskState = 'PENDING' | 'ACCEPTED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED' | 'INTERRUPTED'
export type TaskType = 'LOAD' | 'UNLOAD'
export type Role = 'operator' | 'viewer'
export type AlertLevel = 'info' | 'warn' | 'crit'

export interface SessionInfo {
  authenticated: boolean
  role: Role
  warehouse_scope: string | null
  csrf_token: string
  expires_at?: string
}

export interface WarehouseSummary {
  warehouse_id: string
  display_name: string
  status: WarehouseStatus
  status_reason?: string
  edge_instance_id?: string
  edge_version?: string
  capabilities?: string[]
  registered_at?: string
  last_heartbeat_at?: string
  pose_age_ms?: number | null
  robot_count: number
  online_robot_count: number
  map_version?: string | null
  map_sha256?: string | null
}

export interface RobotSnapshot {
  robot_id: string
  instance_id?: string
  state: string
  battery: number
  is_charging?: boolean
  x: number
  y: number
  yaw: number
  current_task_id?: string | null
  updated_at: string
  age_ms?: number
  stale?: boolean
}

export interface GoodsItem {
  goods_id: string
  goods_name?: string
  quantity: number
}

export interface GoodsStatus {
  total_quantity: number
  in_progress_quantity: number
  completed_quantity: number
  pending_quantity: number
}

export interface DeliveryInfo {
  state: 'PUBLISHED' | 'ACCEPTED' | 'DELIVERY_UNKNOWN'
  published_at?: string | null
  ack_at?: string | null
}

export interface PerRobotState {
  robot_id: string
  state: string
  reason?: string
  updated_at: string
}

export interface Task {
  task_id: string
  warehouse_id: string
  task_type: TaskType
  robot_ids: string[]
  unload_zone_priority?: boolean
  goods: GoodsItem[]
  state: TaskState
  goods_status: GoodsStatus
  progress_pct: number
  delivery: DeliveryInfo
  per_robot?: PerRobotState[]
  created_at: string
  updated_at: string
  started_at?: string | null
  completed_at?: string | null
  cancel_requested_at?: string | null
  last_reason?: string
}

export interface TaskCreateRequest {
  client_request_id: string
  task_type: TaskType
  robot_ids: string[]
  goods: GoodsItem[]
  unload_zone_priority?: boolean
  note?: string
}

export interface TaskList {
  tasks: Task[]
  next_cursor: string | null
}

export interface Point { x: number; y: number }
export interface Zone {
  zone_id: string
  name?: string
  type?: string
  polygon: [number, number][]
  goods_ids?: string[]
}

export interface Station {
  station_id: string
  zone_id: string
  type?: string
  x: number
  y: number
  yaw?: number
}

export interface Pose { x: number; y: number; yaw?: number }
export interface TrafficGate {
  gate_id: string
  long_axis_deg?: number
  width_m?: number
  l1: Pose
  l2: Pose
  waiting_l1?: Pose
  waiting_l2?: Pose
}

export interface MapMeta {
  warehouse_id: string
  map_version: string
  sha256: string
  built_at?: string
  received_at?: string
  resolution: number
  origin: Pose & { yaw: number }
  width: number
  height: number
  image_url: string
  sync_state: 'idle' | 'downloading' | 'applied' | 'failed'
  zones?: Zone[]
  stations?: Station[]
  traffic_gates?: { present: boolean; gates?: TrafficGate[] }
  goods_catalog?: Array<{ goods_id: string; goods_name?: string; zone_ids?: string[] }>
}

export interface MapSummary {
  map_version: string | null
  sha256: string | null
  sync_state: MapMeta['sync_state']
}

export interface Snapshot {
  warehouse: WarehouseSummary
  robots: RobotSnapshot[]
  tasks: Task[]
  map: MapSummary
  counts: { robots_online: number; tasks_running: number; alerts_unread: number }
  server_time: string
}

export interface MapVersion {
  map_version: string
  sha256: string
  size_bytes?: number
  built_at?: string
  received_at?: string
  source?: 'edge_upload' | 'web_upload' | 'imported' | string
  state: 'active' | 'superseded'
  notes?: string
}

export interface MapUploadResult {
  map_version: string
  sha256: string
  size_bytes?: number
  deduplicated: boolean
  sync?: { state: 'pending' | 'notified' | 'skipped'; notified_at?: string | null; note?: string }
}

export interface Alert {
  alert_id: string
  warehouse_id: string
  level: AlertLevel
  code: string
  message: string
  robot_id?: string | null
  task_id?: string | null
  created_at: string
  read: boolean
}

export interface WarehouseList {
  warehouses: WarehouseSummary[]
  server_time: string
}

export interface Trajectory {
  robot_id: string
  minutes: number
  points: Array<Point & { yaw?: number; t: string }>
}

export interface ShareToken {
  token: string
  url: string
  warehouse_id: string
  expires_at: string
}

export interface ApiErrorBody {
  error: {
    code: string
    message: string
    details?: Record<string, unknown>
    request_id?: string
  }
}
