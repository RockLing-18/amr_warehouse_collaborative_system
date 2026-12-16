import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError } from '../api/client'
import { advanceDemo, createDemoState, demoSnapshot, type DemoState } from '../api/demoData'
import { dashboardSocket } from '../api/dashboardSocket'
import type { ServerEvent } from '../api/dashboardSocket'
import type { Alert, MapMeta, MapUploadResult, MapVersion, RobotSnapshot, Snapshot, Task, TaskCreateRequest, WarehouseSummary } from '../types/models'
import { useAuthStore } from './auth'
import { mergeTaskPages } from '../utils/task'

const STORAGE_KEY = 'amr.v3.selectedWarehouse'
// FR-T-08：WS 不可用期间，最多 10 s 内仍要看到状态变化。
const FALLBACK_POLL_MS = 10_000

export const useDashboardStore = defineStore('dashboard', () => {
  const auth = useAuthStore()
  const warehouses = ref<WarehouseSummary[]>([])
  const robots = ref<RobotSnapshot[]>([])
  const tasks = ref<Task[]>([])
  const alerts = ref<Alert[]>([])
  const mapMeta = ref<MapMeta | null>(null)
  const selectedWarehouseId = ref(localStorage.getItem(STORAGE_KEY) ?? '')
  const serverTime = ref(new Date().toISOString())
  const connected = ref(false)
  const loading = ref(false)
  const loadingMore = ref(false)
  const submitting = ref(false)
  const error = ref('')
  const nextCursor = ref<string | null>(null)
  const syncGeneration = ref(0)
  const demoState: DemoState = createDemoState()
  let demoTimer: ReturnType<typeof setInterval> | undefined
  let fallbackTimer: ReturnType<typeof setInterval> | undefined
  let fallbackRunning = false
  let unsubscribeSocket: (() => void) | undefined
  let loadVersion = 0

  const currentWarehouse = computed(() => warehouses.value.find((warehouse) => warehouse.warehouse_id === selectedWarehouseId.value))
  const isOffline = computed(() => currentWarehouse.value?.status === 'offline')
  const isMapSyncing = computed(() => mapMeta.value?.sync_state === 'downloading')
  const writesBlocked = computed(() => !auth.canWrite || isOffline.value || isMapSyncing.value)
  const unreadCount = computed(() => alerts.value.filter((alert) => !alert.read).length)
  const selectedRobotId = ref('')
  const selectedRobot = computed(() => robots.value.find((robot) => robot.robot_id === selectedRobotId.value))

  function upsertWarehouse(warehouse: WarehouseSummary): void {
    const index = warehouses.value.findIndex((item) => item.warehouse_id === warehouse.warehouse_id)
    if (index < 0) warehouses.value.push(warehouse)
    else warehouses.value[index] = { ...warehouses.value[index], ...warehouse }
  }

  function upsertTask(task: Task): void {
    if (task.warehouse_id !== selectedWarehouseId.value) return
    const index = tasks.value.findIndex((item) => item.task_id === task.task_id)
    if (index < 0) tasks.value.unshift(task)
    else tasks.value[index] = task
  }

  function applySnapshot(snapshot: Snapshot): void {
    if (snapshot.warehouse.warehouse_id !== selectedWarehouseId.value) return
    upsertWarehouse(snapshot.warehouse)
    robots.value = snapshot.robots
    // snapshot 只含最近 20 条任务；整体覆盖会冲掉「加载更多」追加的历史任务。
    tasks.value = mergeTaskPages(snapshot.tasks, tasks.value, snapshot.warehouse.warehouse_id)
    serverTime.value = snapshot.server_time
    mapMeta.value = mapMeta.value && mapMeta.value.sha256 === snapshot.map.sha256
      ? { ...mapMeta.value, sync_state: snapshot.map.sync_state, map_version: snapshot.map.map_version ?? mapMeta.value.map_version }
      : null
    if (!selectedRobotId.value && robots.value.length) selectedRobotId.value = robots.value[0].robot_id
  }

  function handleSocketEvent(event: ServerEvent): void {
    switch (event.type) {
      case 'connection':
        connected.value = event.connected
        updateFallbackPolling()
        break
      case 'subscribed':
        if (event.warehouse_id === selectedWarehouseId.value) { connected.value = true; updateFallbackPolling() }
        break
      case 'snapshot':
        applySnapshot(event.snapshot)
        syncGeneration.value++
        break
      case 'robot_delta': {
        if (event.warehouse_id !== selectedWarehouseId.value) break
        const incoming = new Map(event.robots.map((robot) => [robot.robot_id, robot]))
        robots.value = robots.value.map((robot) => incoming.get(robot.robot_id) ?? robot)
        incoming.forEach((robot, id) => { if (!robots.value.some((item) => item.robot_id === id)) robots.value.push(robot) })
        break
      }
      case 'task_update': upsertTask(event.task); break
      case 'warehouse_online': upsertWarehouse(event.warehouse); break
      case 'warehouse_offline': upsertWarehouse(event.warehouse); break
      case 'map_syncing':
        if (mapMeta.value) mapMeta.value.sync_state = event.state
        if (event.state === 'applied') void loadMap(event.warehouse_id)
        syncGeneration.value++
        break
      case 'alert': {
        // 同一条告警可能以「已读」状态再次推送（位姿恢复自动消解），必须替换而不是忽略。
        const index = alerts.value.findIndex((item) => item.alert_id === event.alert.alert_id)
        if (index < 0) alerts.value.unshift(event.alert)
        else alerts.value[index] = event.alert
        break
      }
      case 'error':
        if (event.code === 'WS_SEQUENCE_GAP') void syncSnapshot()
        else if (event.code === 'UNAUTHORIZED') { connected.value = false; updateFallbackPolling() }
        else error.value = event.message
        break
      case 'pong': break
    }
  }

  async function loadWarehouses(): Promise<void> {
    if (auth.isDemo) {
      warehouses.value = structuredClone(demoState.warehouses)
      if (!selectedWarehouseId.value) selectedWarehouseId.value = warehouses.value[0]?.warehouse_id ?? ''
      return
    }
    try {
      const result = await api.warehouses()
      warehouses.value = result.warehouses
      serverTime.value = result.server_time
      if (auth.session?.warehouse_scope) selectedWarehouseId.value = auth.session.warehouse_scope
      else if (!warehouses.value.some((item) => item.warehouse_id === selectedWarehouseId.value)) {
        selectedWarehouseId.value = warehouses.value[0]?.warehouse_id ?? ''
      }
    } catch (err) { error.value = err instanceof Error ? err.message : '仓库列表加载失败' }
  }

  async function loadMap(warehouseId: string): Promise<void> {
    const version = ++loadVersion
    try {
      if (auth.isDemo) {
        mapMeta.value = structuredClone(demoState.map)
        return
      }
      const map = await api.map(warehouseId)
      map.image_url = api.mapImageUrl(warehouseId)
      if (version === loadVersion && warehouseId === selectedWarehouseId.value) mapMeta.value = map
    } catch (err) {
      if (version === loadVersion) error.value = err instanceof Error ? err.message : '地图加载失败'
    }
  }

  async function loadAlerts(warehouseId?: string): Promise<void> {
    try {
      if (auth.isDemo) {
        alerts.value = structuredClone(demoState.alerts.filter((alert) => !warehouseId || alert.warehouse_id === warehouseId))
      } else {
        const result = await api.alerts(warehouseId)
        alerts.value = result.alerts
      }
    } catch (err) { error.value = err instanceof Error ? err.message : '告警加载失败' }
  }

  async function syncSnapshot(): Promise<void> {
    const warehouseId = selectedWarehouseId.value
    if (!warehouseId) return
    // 不再在这里清空 error：loadWarehouses 的失败会被后续 syncSnapshot 悄悄吞掉，
    // 导致首屏加载失败时静默白屏。清空交给用户主动动作（retry / 切仓）。
    loading.value = true
    try {
      if (auth.isDemo) {
        applySnapshot(demoSnapshot(demoState, warehouseId))
        nextCursor.value = null
      } else {
        applySnapshot(await api.snapshot(warehouseId))
        // 首屏任务与游标必须来自同一个分页接口：/snapshot 只返回最近 20 条，
        // 若拿它当第一页，loadMoreTasks 会从第 101 条起追加、跳过第 21~100 条。
        const firstPage = await api.tasks(warehouseId)
        if (warehouseId === selectedWarehouseId.value) {
          tasks.value = mergeTaskPages(firstPage.tasks, tasks.value, warehouseId)
          nextCursor.value = firstPage.next_cursor
        }
      }
      await Promise.all([loadMap(warehouseId), loadAlerts(warehouseId)])
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) { await auth.restore(); return }
      error.value = err instanceof Error ? err.message : '首屏数据加载失败'
    } finally { loading.value = false }
  }

  async function selectWarehouse(warehouseId: string): Promise<void> {
    if (!warehouses.value.some((item) => item.warehouse_id === warehouseId)) return
    dashboardSocket.stop()
    connected.value = false
    selectedWarehouseId.value = warehouseId
    selectedRobotId.value = ''
    mapMeta.value = null
    tasks.value = []
    robots.value = []
    nextCursor.value = null
    error.value = ''
    localStorage.setItem(STORAGE_KEY, warehouseId)
    await syncSnapshot()
    if (!auth.isDemo) {
      unsubscribeSocket?.()
      unsubscribeSocket = dashboardSocket.on(handleSocketEvent)
      dashboardSocket.start(warehouseId)
      updateFallbackPolling()
    }
  }

  /** WS 未连接时启用 10 s 兜底轮询；连上后立刻停掉，避免与推送重复刷新。 */
  function updateFallbackPolling(): void {
    if (auth.isDemo || connected.value || !selectedWarehouseId.value) {
      if (fallbackTimer) { clearInterval(fallbackTimer); fallbackTimer = undefined }
      return
    }
    if (fallbackTimer) return
    fallbackTimer = setInterval(() => { void fallbackRefresh() }, FALLBACK_POLL_MS)
    void fallbackRefresh() // 断线后先补一次，不必等满 10 s
  }

  async function fallbackRefresh(): Promise<void> {
    if (fallbackRunning || auth.isDemo || connected.value) return
    const warehouseId = selectedWarehouseId.value
    if (!warehouseId) return
    fallbackRunning = true
    try {
      const [list, snapshot, alertResult] = await Promise.all([
        api.warehouses(), api.snapshot(warehouseId), api.alerts(warehouseId),
      ])
      // 期间若 WS 已恢复或用户切了仓库，丢弃这次结果，避免覆盖新数据。
      if (connected.value || warehouseId !== selectedWarehouseId.value) return
      warehouses.value = list.warehouses
      serverTime.value = list.server_time
      applySnapshot(snapshot)
      alerts.value = alertResult.alerts
      syncGeneration.value++
      error.value = ''
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) { await auth.restore(); return }
      error.value = err instanceof Error ? err.message : '定时刷新失败'
    } finally { fallbackRunning = false }
  }

  /** 错误条上的「重试」：清错 → 重新拉仓库与首屏 → 重建 WS 订阅。 */
  async function retry(): Promise<void> {
    error.value = ''
    await loadWarehouses()
    if (selectedWarehouseId.value) await syncSnapshot()
    if (!auth.isDemo && selectedWarehouseId.value) {
      dashboardSocket.stop()
      connected.value = false
      unsubscribeSocket?.()
      unsubscribeSocket = dashboardSocket.on(handleSocketEvent)
      dashboardSocket.start(selectedWarehouseId.value)
      updateFallbackPolling()
    }
  }

  function clearError(): void { error.value = '' }

  function startDemo(): void {
    if (!auth.isDemo || demoTimer) return
    demoTimer = setInterval(() => {
      advanceDemo(demoState, 1000)
      // 不再只推进 warehouse_01：任意仓库都要随时间更新机器人与任务。
      const snapshot = demoSnapshot(demoState, selectedWarehouseId.value)
      applySnapshot(snapshot)
      serverTime.value = snapshot.server_time
    }, 1000)
  }

  function stop(): void {
    clearInterval(demoTimer); demoTimer = undefined
    if (fallbackTimer) { clearInterval(fallbackTimer); fallbackTimer = undefined }
    dashboardSocket.stop(); unsubscribeSocket?.(); unsubscribeSocket = undefined
  }

  async function loadMoreTasks(): Promise<void> {
    if (!nextCursor.value || loadingMore.value) return
    const warehouseId = selectedWarehouseId.value
    loadingMore.value = true
    try {
      const result = auth.isDemo
        ? { tasks: [] as Task[], next_cursor: null }
        : await api.tasks(warehouseId, undefined, nextCursor.value)
      if (warehouseId !== selectedWarehouseId.value) return // 期间切仓，丢弃旧页
      const existing = new Set(tasks.value.map((task) => task.task_id))
      tasks.value.push(...result.tasks.filter((task) => !existing.has(task.task_id)))
      nextCursor.value = result.next_cursor
    } catch (err) { error.value = err instanceof Error ? err.message : '任务加载失败' }
    finally { loadingMore.value = false }
  }

  async function createTask(draft: Omit<TaskCreateRequest, 'client_request_id'> & { client_request_id: string }): Promise<Task> {
    if (writesBlocked.value) throw new Error('当前仓库离线、地图同步中或为只读，不能下发任务')
    submitting.value = true
    try {
      let task: Task
      if (auth.isDemo) {
        const total = draft.goods.reduce((sum, item) => sum + item.quantity, 0)
        task = {
          ...draft, task_id: `T-${Date.now().toString().slice(-6)}`, warehouse_id: selectedWarehouseId.value,
          state: 'PENDING', goods_status: { total_quantity: total, in_progress_quantity: 0, completed_quantity: 0, pending_quantity: total },
          progress_pct: 0, delivery: { state: 'PUBLISHED', published_at: new Date().toISOString(), ack_at: null },
          per_robot: draft.robot_ids.map((robot_id) => ({ robot_id, state: 'PENDING', updated_at: new Date().toISOString() })),
          created_at: new Date().toISOString(), updated_at: new Date().toISOString(), started_at: null, completed_at: null,
        }
        demoState.tasks.unshift(task)
      } else task = await api.createTask(selectedWarehouseId.value, draft)
      upsertTask(task)
      return task
    } finally { submitting.value = false }
  }

  async function cancelTask(task: Task, reason?: string): Promise<Task> {
    if (writesBlocked.value) throw new Error('当前仓库离线、地图同步中或为只读，不能取消任务')
    let updated: Task
    if (auth.isDemo) {
      updated = { ...task, state: 'CANCELLED', cancel_requested_at: new Date().toISOString(), updated_at: new Date().toISOString(), last_reason: reason ?? '用户取消' }
      demoState.tasks = demoState.tasks.map((item) => item.task_id === task.task_id ? updated : item)
    } else updated = await api.cancelTask(selectedWarehouseId.value, task.task_id, reason)
    upsertTask(updated)
    return updated
  }

  async function refreshMap(): Promise<void> { await loadMap(selectedWarehouseId.value) }

  async function mapVersions(): Promise<MapVersion[]> {
    if (auth.isDemo) return [{ map_version: demoState.map.map_version, sha256: demoState.map.sha256, state: 'active', source: 'imported', size_bytes: 12582912 }]
    return (await api.mapVersions(selectedWarehouseId.value)).versions
  }

  async function uploadMap(file: File, mapVersion?: string, builtAt?: string, notes?: string): Promise<MapUploadResult> {
    if (auth.isDemo) throw new Error('演示模式不上传真实地图，请切换 VITE_API_MODE=api')
    const result = await api.uploadMap(selectedWarehouseId.value, file, mapVersion, builtAt, notes)
    await refreshMap()
    return result
  }

  async function activateMap(version: string): Promise<MapUploadResult> {
    if (auth.isDemo) throw new Error('演示模式没有可回滚的历史版本')
    const result = await api.activateMap(selectedWarehouseId.value, version)
    await refreshMap()
    return result
  }

  async function markAlertRead(alertId: string): Promise<void> {
    if (auth.isDemo) {
      const alert = alerts.value.find((item) => item.alert_id === alertId)
      if (alert) alert.read = true
      return
    }
    const updated = await api.markAlertRead(alertId)
    const index = alerts.value.findIndex((item) => item.alert_id === alertId)
    if (index >= 0) alerts.value[index] = updated
  }

  async function refreshConnection(): Promise<void> { await retry() }

  return {
    warehouses, robots, tasks, alerts, mapMeta, selectedWarehouseId, selectedRobotId, selectedRobot,
    serverTime, connected, loading, loadingMore, submitting, error, nextCursor, syncGeneration,
    currentWarehouse, isOffline, isMapSyncing, writesBlocked, unreadCount,
    loadWarehouses, selectWarehouse, syncSnapshot, startDemo, stop, handleSocketEvent,
    loadMoreTasks, createTask, cancelTask, markAlertRead, refreshMap, mapVersions, uploadMap, activateMap,
    retry, clearError, refreshConnection,
  }
})
