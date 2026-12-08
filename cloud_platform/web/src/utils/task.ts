import type { GoodsItem, Task, TaskCreateRequest } from '../types/models'

export const TERMINAL_TASK_STATES: Task['state'][] = ['SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED']
export const CARRYING_TASK_STATES: Task['state'][] = ['RUNNING']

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
