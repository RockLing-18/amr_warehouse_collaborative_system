import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../src/api/client'
import { useDashboardStore } from '../src/stores/dashboard'
import type { Snapshot, Task } from '../src/types/models'

vi.mock('../src/stores/auth', () => ({
  useAuthStore: () => ({
    isDemo: false, canWrite: true, isAuthenticated: true, role: 'operator',
    session: null, restore: vi.fn().mockResolvedValue(undefined),
  }),
}))

vi.mock('../src/api/dashboardSocket', () => ({
  dashboardSocket: {
    on: vi.fn(() => vi.fn()),
    start: vi.fn(),
    stop: vi.fn(),
    connected: false,
  },
}))

vi.mock('../src/api/client', () => ({
  ApiError: class ApiError extends Error {
    constructor(public code: string, message: string, public status: number) {
      super(message)
      this.name = 'ApiError'
    }
  },
  api: {
    warehouses: vi.fn(), snapshot: vi.fn(), tasks: vi.fn(), map: vi.fn(),
    mapVersions: vi.fn(), uploadMap: vi.fn(), activateMap: vi.fn(), trajectory: vi.fn(),
    createTask: vi.fn(), cancelTask: vi.fn(), alerts: vi.fn(), share: vi.fn(),
    mapImageUrl: vi.fn(() => '/api/v1/warehouses/warehouse_01/map/image.png'),
    session: vi.fn(), login: vi.fn(), logout: vi.fn(),
    setCsrfToken: vi.fn(), clearSession: vi.fn(),
  },
}))

const task = (task_id: string): Task => ({ task_id, warehouse_id: 'warehouse_01' }) as Task

const snapshot = (tasks: Task[] = []): Snapshot => ({
  warehouse: {
    warehouse_id: 'warehouse_01', display_name: '一号仓', status: 'online',
    robot_count: 1, online_robot_count: 1, edge_version: '3.0.0',
    map_version: 'v1', pose_age_ms: 0,
  },
  robots: [], tasks,
  map: { map_version: 'v1', sha256: 'abc', sync_state: 'applied' },
  counts: { robots_online: 1, tasks_running: 0, alerts_unread: 0 },
  server_time: '2026-12-09T00:00:00.000Z',
}) as unknown as Snapshot

let store: ReturnType<typeof useDashboardStore>

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  setActivePinia(createPinia())
  vi.clearAllMocks()

  vi.mocked(api.warehouses).mockResolvedValue({ warehouses: [snapshot().warehouse], server_time: '2026-12-09T00:00:00.000Z' })
  vi.mocked(api.snapshot).mockResolvedValue(snapshot())
  vi.mocked(api.tasks).mockResolvedValue({ tasks: [], next_cursor: null })
  vi.mocked(api.map).mockResolvedValue({ sha256: 'abc', map_version: 'v1', sync_state: 'applied' } as never)
  vi.mocked(api.alerts).mockResolvedValue({ alerts: [], unread_count: 0 })

  store = useDashboardStore()
  store.selectedWarehouseId = 'warehouse_01'
})

afterEach(() => {
  store.stop()
  vi.useRealTimers()
})

describe('任务分页', () => {
  it('syncSnapshot 让首屏任务与 next_cursor 同源，分页不再是死代码', async () => {
    vi.mocked(api.snapshot).mockResolvedValue(snapshot([task('T-1')]))
    vi.mocked(api.tasks).mockResolvedValue({ tasks: [task('T-1'), task('T-2')], next_cursor: 'cursor-2' })

    await store.syncSnapshot()

    expect(store.tasks.map((item) => item.task_id)).toEqual(['T-1', 'T-2'])
    expect(store.nextCursor).toBe('cursor-2')
  })

  it('loadMoreTasks 追加下一页并按 task_id 去重', async () => {
    vi.mocked(api.tasks).mockResolvedValueOnce({ tasks: [task('T-1')], next_cursor: 'cursor-2' })
    await store.syncSnapshot()
    vi.mocked(api.tasks).mockResolvedValueOnce({ tasks: [task('T-1'), task('T-2')], next_cursor: 'cursor-3' })

    await store.loadMoreTasks()

    expect(store.tasks.map((item) => item.task_id)).toEqual(['T-1', 'T-2'])
    expect(store.nextCursor).toBe('cursor-3')
  })

  it('实时快照刷新不会冲掉已加载的历史任务', async () => {
    await store.syncSnapshot()
    store.tasks.push(task('T-OLD'))
    vi.mocked(api.snapshot).mockResolvedValue(snapshot([task('T-NEW')]))

    store.handleSocketEvent({ type: 'snapshot', warehouse_id: 'warehouse_01', snapshot: snapshot([task('T-NEW')]) })

    expect(store.tasks.map((item) => item.task_id)).toContain('T-OLD')
    expect(store.tasks[0].task_id).toBe('T-NEW')
  })
})

describe('错误态', () => {
  it('首屏加载失败写入 error（此前存了却不渲染）', async () => {
    vi.mocked(api.snapshot).mockRejectedValueOnce(new Error('服务不可用'))

    await store.syncSnapshot()

    expect(store.error).toContain('服务不可用')
  })

  it('clearError 可关闭错误条，retry 会重新拉数据并清空错误', async () => {
    vi.mocked(api.snapshot).mockRejectedValueOnce(new Error('服务不可用'))
    await store.syncSnapshot()
    expect(store.error).toContain('服务不可用')

    store.clearError()
    expect(store.error).toBe('')

    await store.retry()
    expect(store.error).toBe('')
    expect(api.warehouses).toHaveBeenCalled()
  })
})

describe('10 s 兜底轮询', () => {
  it('WS 断线时启用轮询、恢复后停止', async () => {
    await store.syncSnapshot()
    const before = vi.mocked(api.snapshot).mock.calls.length

    store.handleSocketEvent({ type: 'connection', connected: false })
    await vi.advanceTimersByTimeAsync(0) // 断线后立即补一次
    const afterImmediate = vi.mocked(api.snapshot).mock.calls.length
    expect(afterImmediate).toBeGreaterThan(before)

    await vi.advanceTimersByTimeAsync(10_000)
    const afterTick = vi.mocked(api.snapshot).mock.calls.length
    expect(afterTick).toBeGreaterThan(afterImmediate)

    store.handleSocketEvent({ type: 'connection', connected: true })
    const afterConnected = vi.mocked(api.snapshot).mock.calls.length
    await vi.advanceTimersByTimeAsync(30_000)
    expect(vi.mocked(api.snapshot).mock.calls.length).toBe(afterConnected)
  })

  it('轮询失败时把错误写到 error', async () => {
    await store.syncSnapshot()
    store.handleSocketEvent({ type: 'connection', connected: false })
    await vi.advanceTimersByTimeAsync(0)

    vi.mocked(api.snapshot).mockRejectedValueOnce(new Error('定时刷新失败'))
    await vi.advanceTimersByTimeAsync(10_000)

    expect(store.error).toContain('定时刷新失败')
  })
})
