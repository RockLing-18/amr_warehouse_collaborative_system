<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Bell, Connection, Document, Histogram, Refresh } from '@element-plus/icons-vue'
import MapCanvas from '../components/MapCanvas.vue'
import BatteryIcon from '../components/BatteryIcon.vue'
import TaskFormDialog from '../components/TaskFormDialog.vue'
import WarehouseDialog from '../components/WarehouseDialog.vue'
import MapManagerDialog from '../components/MapManagerDialog.vue'
import AlertDrawer from '../components/AlertDrawer.vue'
import { useAuthStore } from '../stores/auth'
import { useDashboardStore } from '../stores/dashboard'
import type { Alert, RobotSnapshot, Task, Trajectory } from '../types/models'
import { isTerminal, needsCancelConfirmation } from '../utils/task'

const auth = useAuthStore()
const dashboard = useDashboardStore()
const route = useRoute()
const router = useRouter()
const warehouseDialog = ref(false)
const taskDialog = ref(false)
const mapDialog = ref(false)
const alertDrawer = ref(false)
const cancellingId = ref('')
const trajectory = ref<Trajectory | null>(null)
const showTrajectory = ref(false)
const layers = ref({ zones: true, stations: true, labels: true, trails: true })
const stateFilter = ref('')
const mapRef = ref<InstanceType<typeof MapCanvas>>()
const mainColumnRef = ref<HTMLElement>()
const coordinates = ref({ x: 0, y: 0 })

// 地图 / 任务区可拖拽分隔：mapBasis 是地图卡片占主列可用高度的百分比。
// 往下拖 → 地图变高、任务变矮；往上拖 → 地图变矮、任务变高。比例持久化，适配不同尺寸的地图。
const SPLIT_KEY = 'amr-dashboard-map-basis'
const SPLIT_DEFAULT = 58
const SPLIT_MIN = 25
const SPLIT_MAX = 85
const mapBasis = ref(SPLIT_DEFAULT)
const resizing = ref(false)
let dragStartY = 0
let dragStartBasis = 0

function loadMapBasis(): void {
  const raw = Number(localStorage.getItem(SPLIT_KEY))
  if (Number.isFinite(raw) && raw >= SPLIT_MIN && raw <= SPLIT_MAX) mapBasis.value = raw
}
function persistMapBasis(): void {
  try { localStorage.setItem(SPLIT_KEY, String(Math.round(mapBasis.value))) } catch { /* 隐私模式下忽略 */ }
}
function onSplitterDown(event: MouseEvent): void {
  if (window.innerWidth <= 960) return
  event.preventDefault()
  dragStartY = event.clientY
  dragStartBasis = mapBasis.value
  resizing.value = true
  window.addEventListener('mousemove', onSplitterMove)
  window.addEventListener('mouseup', onSplitterUp)
}
function onSplitterMove(event: MouseEvent): void {
  const host = mainColumnRef.value
  if (!host || !host.clientHeight) return
  const deltaPct = (event.clientY - dragStartY) / host.clientHeight * 100
  mapBasis.value = Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, dragStartBasis + deltaPct))
}
function onSplitterUp(): void {
  resizing.value = false
  window.removeEventListener('mousemove', onSplitterMove)
  window.removeEventListener('mouseup', onSplitterUp)
  persistMapBasis()
}
function onSplitterReset(): void { mapBasis.value = SPLIT_DEFAULT; persistMapBasis() }

const stateLabels: Record<string, string> = {
  PENDING: '待下发', ACCEPTED: '已受理', RUNNING: '执行中', SUCCEEDED: '已完成', FAILED: '失败', CANCELLED: '已取消', INTERRUPTED: '已中断',
  IDLE: '空闲', CARRYING: '搬运中', LOADING: '装货中', UNLOADING: '卸货中', CHARGING: '充电中', CHARGED: '已充电', ERROR: '异常',
}
const filteredTasks = computed(() => stateFilter.value ? dashboard.tasks.filter((task) => task.state === stateFilter.value) : dashboard.tasks)
const warehouse = computed(() => dashboard.currentWarehouse)
const selectedRobot = computed(() => dashboard.selectedRobot)
const selectedTask = computed(() => dashboard.tasks.find((task) => task.task_id === selectedRobot.value?.current_task_id))
const robotCountLabel = computed(() => `${dashboard.robots.length} 台`)
const mapSizeLabel = computed(() => dashboard.mapMeta ? `${(dashboard.mapMeta.width * dashboard.mapMeta.resolution).toFixed(2)} m × ${(dashboard.mapMeta.height * dashboard.mapMeta.resolution).toFixed(2)} m` : '')
const latestPoseAge = computed(() => {
  const ages = dashboard.robots.map((robot) => robot.age_ms ?? 0)
  return ages.length ? Math.round(Math.max(...ages) / 100) / 10 : null
})

function robotState(robot: RobotSnapshot): string { return stateLabels[robot.state] ?? robot.state }
function taskState(task: Task): string { return stateLabels[task.state] ?? task.state }
function taskClass(task: Task): string {
  return ({ RUNNING: 'running', ACCEPTED: 'accepted', PENDING: '', SUCCEEDED: 'success', FAILED: 'error', CANCELLED: '', INTERRUPTED: 'error' } as Record<string, string>)[task.state] ?? ''
}
function batteryClass(battery: number): string { return battery < 20 ? 'low' : battery < 40 ? 'mid' : '' }
function batteryColor(battery: number): string { return battery < 20 ? 'var(--err)' : battery < 40 ? 'var(--warn)' : 'var(--ok)' }
// 圆点/状态文字表达「机器人状态」，与「数据是否新鲜」分开：过期统一置灰。
function robotTone(robot: RobotSnapshot): string {
  if (robot.stale) return 'stale'
  if (['ERROR', 'INTERRUPTED'].includes(robot.state)) return 'error'
  if (robot.is_charging || ['CHARGING', 'CHARGED'].includes(robot.state)) return 'charging'
  if (robot.state === 'IDLE') return 'idle'
  return 'busy'
}
// 与告警中心联动：按 robot_id 聚合未读告警，crit 优先于 warn。
const robotAlerts = computed(() => {
  const byRobot = new Map<string, Alert>()
  for (const alert of dashboard.alerts) {
    if (alert.read || !alert.robot_id) continue
    const prev = byRobot.get(alert.robot_id)
    if (!prev || (alert.level === 'crit' && prev.level !== 'crit')) byRobot.set(alert.robot_id, alert)
  }
  return byRobot
})
function alertFor(robot: RobotSnapshot): Alert | undefined { return robotAlerts.value.get(robot.robot_id) }
function goodsText(task: Task): string { return task.goods.map((item) => `${item.goods_name ?? item.goods_id} × ${item.quantity}`).join('、') }
function formatTime(value?: string | null): string { return value ? new Date(value).toLocaleTimeString('zh-CN', { hour12: false }) : '—' }
function relativeAge(ms?: number): string { return ms === undefined ? '—' : `${(ms / 1000).toFixed(1)} s 前` }

async function initialize(): Promise<void> {
  await auth.restore()
  if (!auth.isAuthenticated) { await router.replace({ path: '/login', query: { redirect: route.fullPath } }); return }
  await dashboard.loadWarehouses()
  if (dashboard.selectedWarehouseId) await dashboard.selectWarehouse(dashboard.selectedWarehouseId)
  dashboard.startDemo()
}

function selectRobot(id: string): void { dashboard.selectedRobotId = id; showTrajectory.value = false; trajectory.value = null }

async function toggleTrajectory(): Promise<void> {
  if (!selectedRobot.value) return
  if (showTrajectory.value) { showTrajectory.value = false; return }
  showTrajectory.value = true
  try {
    if (auth.isDemo) {
      trajectory.value = { robot_id: selectedRobot.value.robot_id, minutes: 5, points: [{ x: selectedRobot.value.x - 2, y: selectedRobot.value.y - .6, t: new Date().toISOString() }, { x: selectedRobot.value.x, y: selectedRobot.value.y, t: new Date().toISOString() }] }
    } else trajectory.value = await (await import('../api/client')).api.trajectory(dashboard.selectedWarehouseId, selectedRobot.value.robot_id, 5)
  } catch (error) { ElMessage.error(error instanceof Error ? error.message : '轨迹加载失败'); showTrajectory.value = false }
}

async function cancel(task: Task): Promise<void> {
  if (needsCancelConfirmation(task)) {
    try {
      await ElMessageBox.confirm(`任务 ${task.task_id} 正在${task.state === 'RUNNING' ? '执行' : '搬运'}，确认取消？Edge 将停止导航并上报 CARRY_ABORTED。`, '确认取消任务', { type: 'warning' })
    } catch { return }
  }
  cancellingId.value = task.task_id
  try {
    await dashboard.cancelTask(task, 'Web 用户取消')
    ElMessage.success('取消请求已下发，等待 Edge 回执')
  } catch (error) {
    if (error instanceof Error && 'code' in error && error.code === 'TASK_TERMINAL') { ElMessage.info('任务已到终态，无需取消'); await dashboard.syncSnapshot() }
    else ElMessage.error(error instanceof Error ? error.message : '取消失败')
  } finally { cancellingId.value = '' }
}

async function logout(): Promise<void> {
  await auth.logout()
  await router.replace('/login')
}

watch(() => dashboard.selectedRobotId, () => { showTrajectory.value = false; trajectory.value = null })
onMounted(() => { loadMapBasis(); void initialize() })
onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onSplitterMove)
  window.removeEventListener('mouseup', onSplitterUp)
  dashboard.stop()
})
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <div class="brand"><span class="logo">A</span><span>AMR 仓储协同系统</span><span class="tag">V3</span></div>
      <span class="sep" />
      <button class="warehouse-switch" :disabled="!warehouse" @click="warehouseDialog = true">
        <span class="status-dot" :class="warehouse?.status" />
        <b>{{ warehouse?.display_name ?? '选择仓库' }}</b>
        <span class="sub">切换</span>
      </button>
      <div class="header-spacer" />
      <span class="header-chip optional"><Connection />WS <b :style="{ color: dashboard.connected ? 'var(--ok)' : 'var(--warn)' }">{{ auth.isDemo ? '演示数据' : dashboard.connected ? '已连接' : '重连中' }}</b></span>
      <span class="header-chip optional">位姿 <b>{{ latestPoseAge === null ? '—' : `${latestPoseAge} s` }}</b></span>
      <button class="icon-button" title="刷新连接" @click="dashboard.refreshConnection"><Refresh /></button>
      <button class="icon-button" title="告警" @click="alertDrawer = true">
        <Bell /><span v-if="dashboard.unreadCount" style="position:relative;top:-10px;left:-5px;color:var(--err);font-size:10px">{{ dashboard.unreadCount }}</span>
      </button>
      <div class="header-user"><span class="avatar">{{ auth.role === 'operator' ? 'A' : 'R' }}</span><span>{{ auth.role === 'operator' ? '管理员' : '只读' }}</span><el-button v-if="!auth.isDemo" text size="small" @click="logout">退出</el-button></div>
    </header>

    <div v-if="dashboard.error" class="error-banner" role="alert">
      <strong>数据加载异常</strong>
      <span :title="dashboard.error">{{ dashboard.error }}</span>
      <el-button size="small" :loading="dashboard.loading" @click="dashboard.retry()">重试</el-button>
      <button class="icon-button" title="忽略" @click="dashboard.clearError()">×</button>
    </div>

    <main class="dashboard">
      <div class="main-column" ref="mainColumnRef" :style="{ '--map-basis': `${mapBasis}%` }" :class="{ resizing }">
        <section class="card map-card">
          <div class="card-header">
            <h2>仓库俯视图</h2>
            <el-button v-if="auth.canWrite" size="small" :icon="Document" @click="mapDialog = true">地图版本</el-button>
            <span class="sub">{{ warehouse?.warehouse_id }} · {{ mapSizeLabel }}</span>
            <div class="spacer" />
            <button v-for="(_, key) in layers" :key="key" class="layer-button" :class="{ active: layers[key as keyof typeof layers] }" @click="layers[key as keyof typeof layers] = !layers[key as keyof typeof layers]">{{ ({ zones: '货物区域', stations: '站点', labels: '标签', trails: '轨迹' } as Record<string, string>)[key] }}</button>
            <button class="icon-button" title="放大" @click="mapRef?.changeZoom(1.2)">+</button>
            <button class="icon-button" title="缩小" @click="mapRef?.changeZoom(1 / 1.2)">−</button>
            <button class="icon-button" title="复位" @click="mapRef?.resetView()">⌂</button>
          </div>
          <div v-if="dashboard.isOffline" class="banner danger">该仓库已离线，展示最后快照；任务下发、取消与地图回滚已禁用。</div>
          <div v-else-if="dashboard.isMapSyncing" class="banner warning">地图同步中，暂时禁止任务下发与取消。</div>
          <div v-else-if="auth.role === 'viewer'" class="banner warning">只读模式，可查看状态与轨迹，不能下发或取消任务。</div>
          <MapCanvas ref="mapRef" :map="dashboard.mapMeta" :robots="dashboard.robots" :selected-robot-id="dashboard.selectedRobotId" :trajectory="showTrajectory ? trajectory : null" :layers="layers" :loading="dashboard.loading" @select-robot="selectRobot" @coordinates="coordinates = $event" />
        </section>

        <div class="pane-splitter" role="separator" aria-orientation="horizontal" :aria-valuenow="Math.round(mapBasis)" aria-valuemin="25" aria-valuemax="85" title="拖动调整上下区域高度 · 双击复位" @mousedown="onSplitterDown" @dblclick="onSplitterReset">
          <span class="pane-splitter-grip" />
        </div>

        <section class="card task-card">
          <div class="card-header">
            <h2>任务</h2><span class="sub">{{ dashboard.tasks.length }} 条</span>
            <el-select v-model="stateFilter" size="small" clearable placeholder="全部状态" style="width:120px;margin-left:8px">
              <el-option v-for="state in ['PENDING', 'ACCEPTED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED']" :key="state" :label="stateLabels[state]" :value="state" />
            </el-select>
            <div class="spacer" />
            <el-button type="primary" size="small" :disabled="dashboard.writesBlocked" @click="taskDialog = true">+ 新建任务</el-button>
          </div>
          <div class="task-scroll">
            <table class="task-table">
              <thead><tr><th>任务 ID</th><th>类型</th><th>参与 AMR</th><th>货物</th><th>进度</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="task in filteredTasks" :key="task.task_id">
                  <td><b>{{ task.task_id }}</b><div v-if="task.delivery.state === 'DELIVERY_UNKNOWN'" class="sub" style="color:var(--err)">回执未知</div></td>
                  <td>{{ task.task_type === 'LOAD' ? '装货' : '卸货' }}</td>
                  <td>{{ task.robot_ids.join('、') }}</td>
                  <td>{{ goodsText(task) }}</td>
                  <td><div class="progress"><div class="battery-track"><i class="battery-fill" :style="{ width: `${task.progress_pct}%` }" /></div><span>{{ task.progress_pct }}%</span></div></td>
                  <td><span class="tag" :class="taskClass(task)">{{ taskState(task) }}</span></td>
                  <td><el-button size="small" text type="danger" :loading="cancellingId === task.task_id" :disabled="isTerminal(task) || dashboard.writesBlocked" @click="cancel(task)">取消</el-button></td>
                </tr>
                <tr v-if="!filteredTasks.length"><td colspan="7" class="empty-state">暂无任务</td></tr>
              </tbody>
            </table>
          </div>
          <div v-if="dashboard.nextCursor" style="padding:10px;text-align:center"><el-button size="small" :loading="dashboard.loadingMore" @click="dashboard.loadMoreTasks">加载更多</el-button></div>
          <div class="task-note">任务由 Web 建单 → Cloud 发 MQTT → Edge 执行；物品数量无限，<code>robot_ids</code> 不可为空，不自动选机。</div>
        </section>
      </div>

      <aside class="side-column">
        <section class="card">
          <div class="card-header"><h2>机器人</h2><span class="sub">{{ robotCountLabel }}</span><div class="spacer" /><span class="sub" title="最旧一帧位姿的数据龄见顶部「位姿」">剩余电量</span></div>
          <div class="state-legend">
            <span><i class="status-dot idle" />空闲</span>
            <span><i class="status-dot busy" />任务中</span>
            <span><i class="status-dot charging" />充电中</span>
            <span><i class="status-dot error" />异常</span>
            <span><i class="status-dot stale" />数据过期</span>
          </div>
          <div class="robot-list">
            <button v-for="robot in dashboard.robots" :key="robot.robot_id" class="robot-item" :class="{ selected: robot.robot_id === dashboard.selectedRobotId }" @click="selectRobot(robot.robot_id)">
              <span class="status-dot" :class="robotTone(robot)" />
              <span class="robot-main">
                <span class="robot-name">{{ robot.robot_id }}</span>
                <span v-if="alertFor(robot)" class="robot-alert" :class="alertFor(robot)?.level" :title="alertFor(robot)?.message" @click.stop="alertDrawer = true">!</span>
                <br />
                <span class="state-chip" :class="robotTone(robot)">{{ robotState(robot) }}{{ robot.stale ? ' · 数据过期' : '' }}</span>
              </span>
              <span class="robot-battery" :class="batteryClass(robot.battery)" :title="`剩余电量 ${Math.round(robot.battery)}%${robot.is_charging ? ' · 充电中' : ''}`" :aria-label="`剩余电量 ${Math.round(robot.battery)}%${robot.is_charging ? '，充电中' : ''}`">
                <span class="battery-value">
                  <BatteryIcon :level="robot.battery" :charging="robot.is_charging" :size="15" />
                  <b>{{ Math.round(robot.battery) }}%</b>
                </span>
              </span>
            </button>
            <div v-if="!dashboard.robots.length" class="empty-state">暂无机器人</div>
          </div>
        </section>

        <section class="card">
          <div class="card-header"><h2>AMR 详情</h2><div class="spacer" /><el-button size="small" :icon="Histogram" :disabled="!selectedRobot" @click="toggleTrajectory">{{ showTrajectory ? '隐藏轨迹' : '显示轨迹' }}</el-button></div>
          <div v-if="selectedRobot" class="detail-body">
            <div class="battery-block">
              <div class="battery-ring" :style="{ background: `conic-gradient(${batteryColor(selectedRobot.battery)} 0 ${selectedRobot.battery}%, #e9edf3 ${selectedRobot.battery}% 100%)` }"><strong>{{ Math.round(selectedRobot.battery) }}%</strong></div>
              <div class="battery-caption" :class="batteryClass(selectedRobot.battery)">剩余电量<span v-if="selectedRobot.is_charging"> · 充电中</span></div>
            </div>
            <div class="kv"><span>状态</span><b>{{ robotState(selectedRobot) }}</b></div>
            <div class="kv"><span>世界坐标</span><b>{{ selectedRobot.x.toFixed(2) }}, {{ selectedRobot.y.toFixed(2) }} m</b></div>
            <div class="kv"><span>朝向</span><b>{{ (selectedRobot.yaw * 180 / Math.PI).toFixed(1) }}°</b></div>
            <div class="kv"><span>当前任务</span><b>{{ selectedRobot.current_task_id ?? '—' }}</b></div>
            <div class="kv"><span>数据龄</span><b>{{ relativeAge(selectedRobot.age_ms) }}</b></div>
            <div v-if="selectedTask" class="goods">
              <div class="kv"><span>任务进度</span><b>{{ selectedTask.progress_pct }}%</b></div>
              <div class="goods-stack">
                <span :style="{ width: `${selectedTask.goods_status.completed_quantity / selectedTask.goods_status.total_quantity * 100}%`, background: 'var(--ok)' }" />
                <span :style="{ width: `${selectedTask.goods_status.in_progress_quantity / selectedTask.goods_status.total_quantity * 100}%`, background: 'var(--primary)' }" />
                <span :style="{ width: `${selectedTask.goods_status.pending_quantity / selectedTask.goods_status.total_quantity * 100}%`, background: '#dfe5ed' }" />
              </div>
              <div class="legend"><span><i style="background:var(--ok)" />已完成 {{ selectedTask.goods_status.completed_quantity }}</span><span><i style="background:var(--primary)" />进行中 {{ selectedTask.goods_status.in_progress_quantity }}</span><span><i style="background:#dfe5ed" />待处理 {{ selectedTask.goods_status.pending_quantity }}</span></div>
            </div>
          </div>
          <div v-else class="empty-state">选择一台 AMR 查看详情</div>
        </section>

        <section class="card health-card">
          <div class="card-header"><h2>健康条</h2></div>
          <div class="detail-body">
            <div class="kv"><span>Edge</span><b>{{ warehouse?.status === 'online' ? warehouse.edge_version ?? '在线' : '离线' }}</b></div>
            <div class="kv"><span>地图同步</span><b>{{ ({ idle: '就绪', downloading: '同步中', applied: '已应用', failed: '失败' } as Record<string, string>)[dashboard.mapMeta?.sync_state ?? 'idle'] }}</b></div>
            <div class="kv"><span>在线机器人</span><b>{{ warehouse?.online_robot_count ?? 0 }} / {{ warehouse?.robot_count ?? 0 }}</b></div>
            <div class="kv"><span>未读告警</span><b>{{ dashboard.unreadCount }}</b></div>
            <div class="kv"><span>鼠标世界坐标</span><b>{{ coordinates.x.toFixed(2) }}, {{ coordinates.y.toFixed(2) }}</b></div>
          </div>
        </section>
      </aside>
    </main>
    <footer class="footer-note">{{ auth.isDemo ? '演示模式 · 内置模拟数据，不连接真实 Cloud / broker' : 'Cloud 实时看板 · REST + WebSocket' }} · {{ formatTime(dashboard.serverTime) }}</footer>

    <WarehouseDialog v-model="warehouseDialog" />
    <TaskFormDialog v-model="taskDialog" :warehouse-id="dashboard.selectedWarehouseId" />
    <MapManagerDialog v-model="mapDialog" />
    <AlertDrawer v-model="alertDrawer" />
  </div>
</template>
