import type { GoodsItem, RobotSnapshot, Task, TaskCreateRequest } from '../types/models'

export const TERMINAL_TASK_STATES: Task['state'][] = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED']
export const CARRYING_TASK_STATES: Task['state'][] = ['RUNNING']

/**
 * 合并实时快照任务与「加载更多」已追加的历史任务。
 * Cloud 的 /snapshot 只返回最近 20 条，若整体覆盖会把分页追加的旧任务冲掉，
 * 因此按 task_id 去重、保留同仓库的历史条目。
 */
export function mergeTaskPages(incoming: Task[], loaded: Task[], warehouseId: string): Task[] {
  const incomingIds = new Set(incoming.map((task) => task.task_id))
  const retained = loaded.filter((task) => !incomingIds.has(task.task_id) && task.warehouse_id === warehouseId)
  return [...incoming, ...retained]
}

const SELECTABLE_ROBOT_STATES = ['IDLE', 'CHARGING', 'CHARGED']
const FAILED_ROBOT_STATES = ['ERROR', 'INTERRUPTED']

/**
 * 任务表单里逐台判定可参与状态。离线/异常/执行任务中的 AMR 仍要列出，
 * 只是禁用并给出原因；低电与充电仅作提示，不剥夺选择权。
 */
export function robotAvailability(
  robot: Pick<RobotSnapshot, 'state' | 'stale' | 'battery' | 'is_charging'>,
): { disabled: boolean; hint: string } {
  let disabled = false
  let reason = ''
  if (robot.stale) { disabled = true; reason = '离线 / 数据过期' }
  else if (FAILED_ROBOT_STATES.includes(robot.state)) { disabled = true; reason = '异常' }
  else if (!SELECTABLE_ROBOT_STATES.includes(robot.state)) { disabled = true; reason = '执行任务中' }

  const notes: string[] = []
  if (robot.battery < 20) notes.push(`电量 ${Math.round(robot.battery)}% 偏低`)
  // 低电与充电可同时出现，不能用 else-if 吞掉其中一个警示。
  if (robot.is_charging || ['CHARGING', 'CHARGED'].includes(robot.state)) notes.push('充电中')
  return { disabled, hint: [reason, ...notes].filter(Boolean).join(' · ') }
}

export function isTerminal(task: Pick<Task, 'state'>): boolean {
  return TERMINAL_TASK_STATES.includes(task.state)
}

export function needsCancelConfirmation(task: Pick<Task, 'state' | 'per_robot'>): boolean {
  return CARRYING_TASK_STATES.includes(task.state) || Boolean(task.per_robot?.some((robot) => ['GRASPING', 'PLACING', 'CARRYING'].includes(robot.state)))
}

export function normalizeGoods(rows: Array<{ goods_id: string; quantity: number | string }>): GoodsItem[] {
  return rows
    .map((row) => ({ goods_id: row.goods_id.trim(), quantity: Number(row.quantity) }))
    .filter((row) => row.goods_id && Number.isFinite(row.quantity) && row.quantity > 0)
}

export function validateTaskDraft(draft: Omit<TaskCreateRequest, 'client_request_id'>, catalogIds: string[]): Record<string, string> {
  const errors: Record<string, string> = {}
  if (!draft.robot_ids.length) errors.robot_ids = '请至少选择一台 AMR'
  const goods = normalizeGoods(draft.goods)
  const goodsErrors: string[] = []
  if (!goods.length) goodsErrors.push('请至少添加一条有效货物')
  if (goods.some((item) => !Number.isInteger(item.quantity))) goodsErrors.push('货物数量必须为正整数')
  if (new Set(goods.map((item) => item.goods_id)).size !== goods.length) goodsErrors.push('同一货物不能重复填写')
  if (catalogIds.length && goods.some((item) => !catalogIds.includes(item.goods_id))) goodsErrors.push('存在地图未定义的货物，请从货物目录选择')
  if (goodsErrors.length) errors.goods = goodsErrors.join('；')
  return errors
}

export function createClientRequestId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
    const random = Math.floor(Math.random() * 16)
    return (char === 'x' ? random : (random & 3) | 8).toString(16)
  })
}

export function shortestAngle(from: number, to: number): number {
  return Math.atan2(Math.sin(to - from), Math.cos(to - from))
}

export function interpolateRobot(
  from: { x: number; y: number; yaw: number },
  to: { x: number; y: number; yaw: number },
  alpha: number,
): { x: number; y: number; yaw: number } {
  const t = Math.max(0, Math.min(1, alpha))
  return {
    x: from.x + (to.x - from.x) * t,
    y: from.y + (to.y - from.y) * t,
    yaw: from.yaw + shortestAngle(from.yaw, to.yaw) * t,
  }
}
