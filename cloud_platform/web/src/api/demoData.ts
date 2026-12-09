import type { Alert, MapMeta, RobotSnapshot, Snapshot, Task, WarehouseSummary } from '../types/models'

const now = () => new Date().toISOString()
const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString()

const zones: MapMeta['zones'] = [
  { zone_id: 'zone01', name: 'A 卸货区', type: 'UNLOAD', goods_ids: ['A'], polygon: [[4.417, 4], [4.417, 1.009], [2.964, 0.966], [2.964, 3.943]] },
  { zone_id: 'zone02', name: 'B 卸货区', type: 'UNLOAD', goods_ids: ['B'], polygon: [[4.403, 0.741], [4.417, -1.601], [2.992, -1.714], [2.992, 0.642]] },
  { zone_id: 'zone03', name: '装货区', type: 'LOAD', goods_ids: ['A', 'B'], polygon: [[-0.96, 3.943], [-0.861, 1.714], [-2.201, 1.644], [-2.173, 3.901]] },
  { zone_id: 'zone04', name: 'A 存储区', type: 'STORAGE', goods_ids: ['A'], polygon: [[-5.687, -5.17], [-5.659, -2.97], [-4.248, -3.012], [-4.375, -5.086]] },
  { zone_id: 'zone05', name: 'B 存储区', type: 'STORAGE', goods_ids: ['B'], polygon: [[-1.143, -2.264], [-1.242, -3.477], [-2.54, -3.308], [-2.498, -2.349]] },
  { zone_id: 'zone06', name: '待命区', type: 'IDLE', goods_ids: [], polygon: [[1.722, 3.661], [0.183, 3.647], [0.282, 1.531], [1.581, 1.643]] },
]

const stationData = [
  ['station01', 'zone01', 'WORK', 2.808, 2.504], ['station02', 'zone02', 'WORK', 2.78, -0.035],
  ['station03', 'zone03', 'WORK', -2.441, 2.758], ['station04', 'zone04', 'WORK', -4.008, -4.423],
  ['station05', 'zone05', 'WORK', -1.99, -3.802], ['station06', 'zone06', 'IDLE', 0.48, 3.252],
] as const

export const demoMap: MapMeta = {
  warehouse_id: 'warehouse_01', map_version: 'warehouse_01@2026-12-08T10:00:00+08:00',
  sha256: 'demo-map-sha256-not-used-for-sync', built_at: ago(3600), received_at: ago(3500),
  resolution: 0.05, origin: { x: -6.02, y: -5.48, yaw: 0 }, width: 215, height: 195,
  image_url: '/demo-map.png', sync_state: 'applied', zones,
  stations: stationData.map(([station_id, zone_id, type, x, y]) => ({ station_id, zone_id, type, x, y, yaw: 0 })),
  traffic_gates: { present: false },
  goods_catalog: [
    { goods_id: 'A', goods_name: 'A 类货物', zone_ids: ['zone01', 'zone03', 'zone04'] },
    { goods_id: 'B', goods_name: 'B 类货物', zone_ids: ['zone02', 'zone03', 'zone05'] },
  ],
}

const warehouses: WarehouseSummary[] = [
  { warehouse_id: 'warehouse_01', display_name: '一号仓（演示）', status: 'online', robot_count: 6, online_robot_count: 6, edge_version: '2.0.0', map_version: demoMap.map_version, pose_age_ms: 200 },
  { warehouse_id: 'warehouse_02', display_name: '二号仓（备用）', status: 'online', robot_count: 4, online_robot_count: 3, edge_version: '2.0.0', map_version: 'warehouse_02@demo', pose_age_ms: 600 },
  { warehouse_id: 'warehouse_03', display_name: '三号仓（离线演示）', status: 'offline', status_reason: 'heartbeat_timeout', robot_count: 2, online_robot_count: 0, map_version: 'warehouse_03@demo', pose_age_ms: 92000 },
]

const robotSeeds = [
  ['amr_01', 'CARRYING', 82, -0.4, 2.4], ['amr_02', 'IDLE', 64, 0.48, 3.25],
  ['amr_03', 'LOADING', 47, -2.44, 2.76], ['amr_04', 'UNLOADING', 91, 2.81, 2.5],
  ['amr_05', 'CHARGING', 23, -4.0, -4.42], ['amr_06', 'IDLE', 76, 1.2, -1.2],
] as const

const routes: Record<string, Array<[number, number]>> = {
  amr_01: [[-2.44, 2.76], [-0.4, 2.4], [1.8, 2.5], [2.81, 2.5]],
  amr_03: [[-4.0, -4.42], [-2.8, -2.8], [-2.44, 2.76]],
  amr_04: [[1.8, 2.5], [2.81, 2.5]],
}

function makeTask(id: string, state: Task['state'], type: Task['task_type'], robots: string[], total: number, completed: number, minutes: number): Task {
  const inProgress = state === 'RUNNING' ? Math.min(2, total - completed) : 0
  return {
    task_id: id, warehouse_id: 'warehouse_01', task_type: type, robot_ids: robots,
    goods: [{ goods_id: 'A', goods_name: 'A 类货物', quantity: total }], state,
    goods_status: { total_quantity: total, in_progress_quantity: inProgress, completed_quantity: completed, pending_quantity: total - completed - inProgress },
    progress_pct: total ? Math.round(completed / total * 100) : 0,
    delivery: { state: state === 'PENDING' ? 'PUBLISHED' : 'ACCEPTED', published_at: ago(minutes * 60), ack_at: state === 'PENDING' ? null : ago(minutes * 60 - 2) },
    per_robot: robots.map((robot_id) => ({ robot_id, state, updated_at: ago(1) })),
    created_at: ago(minutes * 60), updated_at: ago(2), started_at: state === 'PENDING' ? null : ago(minutes * 60),
    completed_at: ['SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'].includes(state) ? ago(30) : null,
    last_reason: state === 'INTERRUPTED' ? '所有参与 AMR 异常' : '',
  }
}

const demoRobots: RobotSnapshot[] = robotSeeds.map(([robot_id, state, battery, x, y]) => ({
  robot_id, state, battery, is_charging: state === 'CHARGING', x, y, yaw: 0,
  current_task_id: ['amr_01', 'amr_03', 'amr_04'].includes(robot_id) ? 'T-2041' : null,
  updated_at: now(), age_ms: 0, stale: false,
}))

const demoTasks: Task[] = [
  makeTask('T-2041', 'RUNNING', 'LOAD', ['amr_01', 'amr_03', 'amr_04'], 12, 6, 4),
  makeTask('T-2040', 'PENDING', 'UNLOAD', ['amr_02'], 4, 0, 1),
  makeTask('T-2039', 'SUCCEEDED', 'UNLOAD', ['amr_06'], 8, 8, 12),
  makeTask('T-2038', 'INTERRUPTED', 'LOAD', ['amr_05'], 5, 1, 20),
]

const demoAlerts: Alert[] = [
  { alert_id: 'ALT-01', warehouse_id: 'warehouse_01', level: 'warn', code: 'ROBOT_LOW_BATTERY', message: 'amr_05 电量 23%，建议安排回充', robot_id: 'amr_05', created_at: ago(90), read: false },
  { alert_id: 'ALT-02', warehouse_id: 'warehouse_01', level: 'crit', code: 'TASK_INTERRUPTED', message: '任务 T-2038 已中断：所有参与 AMR 异常', task_id: 'T-2038', created_at: ago(1200), read: false },
  { alert_id: 'ALT-03', warehouse_id: 'warehouse_03', level: 'crit', code: 'EDGE_OFFLINE', message: '三号仓心跳超时，已停止写操作', created_at: ago(92), read: true },
]

export interface DemoState {
  warehouses: WarehouseSummary[]
  robots: RobotSnapshot[]
  tasks: Task[]
  alerts: Alert[]
  map: MapMeta
  serverTimeOffset: number
}

export function createDemoState(): DemoState {
  return structuredClone({ warehouses, robots: demoRobots, tasks: demoTasks, alerts: demoAlerts, map: demoMap, serverTimeOffset: 0 })
}

export function demoSnapshot(state: DemoState, warehouseId: string): Snapshot {
  const warehouse = state.warehouses.find((item) => item.warehouse_id === warehouseId) ?? state.warehouses[0]
  // 不再把数据写死在 warehouse_01：任意仓库都要能拿到自己的机器人与任务，
  // 否则切到二号/三号仓后定时器仍在推进，界面却像「假死」。
  const robots = state.robots.slice(0, warehouse.robot_count)
  const tasks = state.tasks.filter((task) => task.warehouse_id === warehouse.warehouse_id)
  return structuredClone({
    warehouse, robots, tasks,
    map: { map_version: state.map.map_version, sha256: state.map.sha256, sync_state: state.map.sync_state },
    counts: { robots_online: warehouse.online_robot_count, tasks_running: tasks.filter((task) => task.state === 'RUNNING').length, alerts_unread: state.alerts.filter((alert) => !alert.read).length },
    server_time: now(),
  })
}

export function advanceDemo(state: DemoState, elapsedMs: number): void {
  const dt = Math.min(elapsedMs, 2000) / 1000
  state.robots.forEach((robot, index) => {
    const route = routes[robot.robot_id]
    if (route && route.length > 1 && robot.state === 'CARRYING') {
      const from = route[index % (route.length - 1)]
      const to = route[index % (route.length - 1) + 1]
      const dx = to[0] - from[0], dy = to[1] - from[1]
      const length = Math.hypot(dx, dy) || 1
      const nx = robot.x + dx / length * 0.35 * dt
      const ny = robot.y + dy / length * 0.35 * dt
      robot.x = nx; robot.y = ny; robot.yaw = Math.atan2(dy, dx)
      if (Math.hypot(nx - to[0], ny - to[1]) < 0.08 || (nx - from[0]) * dx + (ny - from[1]) * dy > dx * dx + dy * dy) {
        robot.x = to[0]; robot.y = to[1]
      }
    }
    robot.updated_at = now(); robot.age_ms = 0
  })
  state.tasks.forEach((task) => {
    if (task.state !== 'RUNNING') return
    const status = task.goods_status
    if (status.completed_quantity >= status.total_quantity) {
      task.state = 'SUCCEEDED'; task.progress_pct = 100
      status.in_progress_quantity = 0; status.pending_quantity = 0
      task.completed_at = now()
    } else {
      status.completed_quantity += 1
      status.pending_quantity = Math.max(0, status.total_quantity - status.completed_quantity - status.in_progress_quantity)
      task.progress_pct = Math.round(status.completed_quantity / status.total_quantity * 100)
    }
    task.updated_at = now()
  })
}
