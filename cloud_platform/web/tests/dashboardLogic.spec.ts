import { describe, expect, it } from 'vitest'
import { mergeTaskPages, robotAvailability } from '../src/utils/task'
import { advanceDemo, createDemoState, demoSnapshot } from '../src/api/demoData'
import type { Task } from '../src/types/models'

const t = (task_id: string, warehouse_id = 'warehouse_01') => ({ task_id, warehouse_id }) as Task

describe('mergeTaskPages', () => {
  it('保留「加载更多」追加的历史任务，且按 task_id 去重', () => {
    const merged = mergeTaskPages([t('T-3'), t('T-2')], [t('T-2'), t('T-1')], 'warehouse_01')
    expect(merged.map((item) => item.task_id)).toEqual(['T-3', 'T-2', 'T-1'])
  })

  it('丢弃其它仓库的历史任务，避免切仓串数据', () => {
    const merged = mergeTaskPages([t('T-3')], [t('T-1'), t('T-2', 'warehouse_02')], 'warehouse_01')
    expect(merged.map((item) => item.task_id)).toEqual(['T-3', 'T-1'])
  })
})

describe('robotAvailability', () => {
  const base = { state: 'IDLE', stale: false, battery: 80, is_charging: false }

  it('空闲且电量正常 → 可选、无提示', () => {
    expect(robotAvailability(base)).toEqual({ disabled: false, hint: '' })
  })

  it('数据过期 → 禁用并标注离线（不再整批过滤掉）', () => {
    const result = robotAvailability({ ...base, stale: true })
    expect(result.disabled).toBe(true)
    expect(result.hint).toContain('离线')
  })

  it('异常状态 → 禁用并标注异常', () => {
    const result = robotAvailability({ ...base, state: 'ERROR' })
    expect(result.disabled).toBe(true)
    expect(result.hint).toContain('异常')
  })

  it('执行任务中 → 禁用但仍被列出', () => {
    const result = robotAvailability({ ...base, state: 'CARRYING' })
    expect(result.disabled).toBe(true)
    expect(result.hint).toContain('执行任务中')
  })

  it('充电中仍可选，只给提示', () => {
    const result = robotAvailability({ ...base, state: 'CHARGING', is_charging: true, battery: 23 })
    expect(result.disabled).toBe(false)
    expect(result.hint).toContain('充电中')
  })

  it('低电与充电可同时警示', () => {
    const result = robotAvailability({ ...base, state: 'CHARGING', is_charging: true, battery: 15 })
    expect(result.disabled).toBe(false)
    expect(result.hint).toContain('偏低')
    expect(result.hint).toContain('充电中')
  })
})

describe('demoSnapshot', () => {
  it('非 warehouse_01 仓库返回该仓机器人与任务，切仓不再假死', () => {
    const state = createDemoState()
    state.tasks.push(t('T-W2', 'warehouse_02'))
    const snap = demoSnapshot(state, 'warehouse_02')
    expect(snap.warehouse.warehouse_id).toBe('warehouse_02')
    expect(snap.robots).toHaveLength(4)
    expect(snap.tasks.map((item) => item.task_id)).toEqual(['T-W2'])
  })

  it('一号仓原有演示任务不受影响', () => {
    const snap = demoSnapshot(createDemoState(), 'warehouse_01')
    expect(snap.robots).toHaveLength(6)
    expect(snap.tasks.map((item) => item.task_id)).toContain('T-2041')
  })

  it('advanceDemo 持续推进任务进度，任意仓库共用同一状态', () => {
    const state = createDemoState()
    const running = () => state.tasks.find((item) => item.state === 'RUNNING')!
    const before = running().progress_pct
    advanceDemo(state, 1000)
    expect(running().progress_pct).toBeGreaterThan(before)
    expect(demoSnapshot(state, 'warehouse_02').warehouse.warehouse_id).toBe('warehouse_02')
  })
})
