import { describe, expect, it } from 'vitest'
import { createClientRequestId, interpolateRobot, isTerminal, needsCancelConfirmation, normalizeGoods, shortestAngle, validateTaskDraft } from '../src/utils/task'

describe('task draft validation', () => {
  it('requires robots and goods', () => {
    const errors = validateTaskDraft({ task_type: 'LOAD', robot_ids: [], goods: [] }, ['A'])
    expect(errors.robot_ids).toContain('至少选择')
    expect(errors.goods).toContain('至少添加')
  })

  it('rejects duplicate goods, fractions and unknown catalog ids', () => {
    const errors = validateTaskDraft({ task_type: 'LOAD', robot_ids: ['amr_01'], goods: [{ goods_id: 'A', quantity: 1 }, { goods_id: 'A', quantity: 2.5 }, { goods_id: 'X', quantity: 1 }] }, ['A'])
    expect(errors.goods).toContain('不能重复')
    expect(errors.goods).toContain('正整数')
    expect(errors.goods).toContain('未定义')
  })

  it('normalizes string quantities and removes empty rows', () => {
    expect(normalizeGoods([{ goods_id: ' A ', quantity: '3' }, { goods_id: '', quantity: 1 }, { goods_id: 'B', quantity: 0 }]))
      .toEqual([{ goods_id: 'A', quantity: 3 }])
  })
})

describe('cancel policy', () => {
  it('recognizes terminal states and moving states', () => {
    expect(isTerminal({ state: 'SUCCEEDED' })).toBe(true)
    expect(isTerminal({ state: 'RUNNING' })).toBe(false)
    expect(needsCancelConfirmation({ state: 'RUNNING' })).toBe(true)
    expect(needsCancelConfirmation({ state: 'ACCEPTED', per_robot: [{ robot_id: 'amr_01', state: 'GRASPING', updated_at: '' }] })).toBe(true)
    expect(needsCancelConfirmation({ state: 'PENDING', per_robot: [] })).toBe(false)
  })
})

describe('pose interpolation', () => {
  it('interpolates across the -pi/pi seam using shortest angle', () => {
    expect(shortestAngle(Math.PI - .1, -Math.PI + .1)).toBeCloseTo(.2)
    const pose = interpolateRobot({ x: 0, y: 0, yaw: Math.PI - .1 }, { x: 2, y: 4, yaw: -Math.PI + .1 }, .5)
    expect(pose.x).toBe(1); expect(pose.y).toBe(2)
    expect(Math.abs(pose.yaw)).toBeCloseTo(Math.PI)
  })

  it('clamps alpha', () => {
    expect(interpolateRobot({ x: 0, y: 0, yaw: 0 }, { x: 10, y: 10, yaw: 0 }, 2).x).toBe(10)
    expect(interpolateRobot({ x: 0, y: 0, yaw: 0 }, { x: 10, y: 10, yaw: 0 }, -1).x).toBe(0)
  })
})

describe('idempotency key', () => {
  it('creates unique UUID v4 values', () => {
    const id = createClientRequestId()
    expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(createClientRequestId()).not.toBe(id)
  })
})
