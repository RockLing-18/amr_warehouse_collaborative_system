<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import type { MapMeta, Point, RobotSnapshot, Trajectory } from '../types/models'
import { interpolateRobot } from '../utils/task'

const props = defineProps<{
  map: MapMeta | null
  robots: RobotSnapshot[]
  selectedRobotId?: string
  trajectory?: Trajectory | null
  layers?: { zones: boolean; stations: boolean; labels: boolean; trails: boolean }
  loading?: boolean
}>()
const emit = defineEmits<{ selectRobot: [robotId: string]; coordinates: [point: Point] }>()

const canvas = ref<HTMLCanvasElement>()
const wrap = ref<HTMLDivElement>()
const image = shallowRef<HTMLImageElement>()
const imageReady = ref(false)
const zoom = ref(1)
const pan = ref<Point>({ x: 0, y: 0 })
const size = ref({ width: 900, height: 520 })
const pointer = ref<Point | null>(null)
const viewInitialized = ref(false)
const tooltip = ref<{ x: number; y: number; text: string } | null>(null)
const renderedPoses = new Map<string, { x: number; y: number; yaw: number }>()
let frame = 0
let dragging = false
let dragged = false
let lastPointer: Point | null = null

const layers = computed(() => props.layers ?? { zones: true, stations: true, labels: true, trails: true })
const scale = computed(() => {
  if (!props.map) return 1
  const worldWidth = props.map.width * props.map.resolution
  const worldHeight = props.map.height * props.map.resolution
  return Math.min((size.value.width - 42) / worldWidth, (size.value.height - 42) / worldHeight) * zoom.value
})

function worldToScreen(point: Point): Point {
  if (!props.map) return point
  return {
    x: (point.x - props.map.origin.x) * scale.value + pan.value.x,
    y: (props.map.origin.y + props.map.height * props.map.resolution - point.y) * scale.value + pan.value.y,
  }
}

function screenToWorld(point: Point): Point {
  if (!props.map) return point
  return {
    x: (point.x - pan.value.x) / scale.value + props.map.origin.x,
    y: props.map.origin.y + props.map.height * props.map.resolution - (point.y - pan.value.y) / scale.value,
  }
}

function resize(): void {
  if (!canvas.value || !wrap.value) return
  const rect = wrap.value.getBoundingClientRect()
  const ratio = window.devicePixelRatio || 1
  size.value = { width: rect.width, height: rect.height }
  canvas.value.width = Math.round(rect.width * ratio)
  canvas.value.height = Math.round(rect.height * ratio)
  canvas.value.getContext('2d')?.setTransform(ratio, 0, 0, ratio, 0, 0)
  draw()
}

function centeredPan(): Point {
  if (!props.map) return { x: 0, y: 0 }
  return {
    x: (size.value.width - props.map.width * props.map.resolution * scale.value) / 2,
    y: (size.value.height - props.map.height * props.map.resolution * scale.value) / 2,
  }
}
function resetView(): void { zoom.value = 1; pan.value = centeredPan(); viewInitialized.value = true; draw() }
function changeZoom(factor: number): void { zoom.value = Math.max(.5, Math.min(6, zoom.value * factor)); viewInitialized.value = true; draw() }
defineExpose({ resetView, changeZoom })

function loadImage(): void {
  imageReady.value = false
  if (!props.map) return
  const img = new Image()
  // nav2 的 .pgm 门图多为「黑底白墙」（占用栅格 0=占用/黑）。看板统一用白底黑墙：
  // 在离屏 canvas 上逐像素反色后再绘制，避免 CSS filter 把机器人/标注一起反掉。
  img.onload = () => {
    try {
      const off = document.createElement('canvas')
      off.width = img.naturalWidth; off.height = img.naturalHeight
      const octx = off.getContext('2d')!
      octx.drawImage(img, 0, 0)
      const frame = octx.getImageData(0, 0, off.width, off.height)
      const px = frame.data
      for (let i = 0; i < px.length; i += 4) {
        px[i] = 255 - px[i]; px[i + 1] = 255 - px[i + 1]; px[i + 2] = 255 - px[i + 2]
      }
      octx.putImageData(frame, 0, 0)
      image.value = off as unknown as HTMLImageElement
    } catch {
      image.value = img  // 跨域等导致取不到像素时退回原图
    }
    imageReady.value = true; draw()
  }
  img.onerror = () => { image.value = undefined; imageReady.value = false }
  img.crossOrigin = 'anonymous'
  img.src = props.map.image_url
}

function robotColor(robot: RobotSnapshot): string {
  if (robot.stale) return '#9aa5b4'
  if (robot.robot_id === props.selectedRobotId) return '#2f6fed'
  const colors = ['#0f9b8e', '#e08c17', '#7c5ce7', '#e15b64', '#2f9e44', '#0ca678']
  return colors[[...robot.robot_id].reduce((sum, char) => sum + char.charCodeAt(0), 0) % colors.length]
}

function drawPolyline(points: Point[], color: string, width: number, dash: number[] = []): void {
  const ctx = canvas.value?.getContext('2d')
  if (!ctx || points.length < 2) return
  ctx.beginPath()
  points.forEach((point, index) => { const p = worldToScreen(point); if (index === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y) })
  ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(dash); ctx.stroke(); ctx.setLineDash([])
}

function draw(): void {
  const ctx = canvas.value?.getContext('2d')
  if (!ctx || !props.map) return
  const { width, height } = size.value
  if (!viewInitialized.value) { pan.value = centeredPan(); viewInitialized.value = true }
  ctx.clearRect(0, 0, width, height)
  ctx.fillStyle = '#f8fafc'; ctx.fillRect(0, 0, width, height)

  // 1 米世界网格，随缩放更新，不冒充地图分辨率。
  ctx.strokeStyle = '#e9eef5'; ctx.lineWidth = 1
  const min = screenToWorld({ x: 0, y: 0 }), max = screenToWorld({ x: width, y: height })
  for (let x = Math.floor(min.x); x <= max.x; x++) {
    const a = worldToScreen({ x, y: min.y }), b = worldToScreen({ x, y: max.y })
    ctx.beginPath(); ctx.moveTo(a.x, 0); ctx.lineTo(b.x, height); ctx.stroke()
  }
  for (let y = Math.floor(min.y); y <= max.y; y++) {
    const a = worldToScreen({ x: min.x, y }), b = worldToScreen({ x: max.x, y })
    ctx.beginPath(); ctx.moveTo(0, a.y); ctx.lineTo(width, b.y); ctx.stroke()
  }

  const mapWidth = props.map.width * props.map.resolution * scale.value
  const mapHeight = props.map.height * props.map.resolution * scale.value
  const mapOrigin = worldToScreen({ x: props.map.origin.x, y: props.map.origin.y + props.map.height * props.map.resolution })
  ctx.save()
  ctx.shadowColor = 'rgba(20,35,60,.12)'; ctx.shadowBlur = 12; ctx.shadowOffsetY = 3
  ctx.fillStyle = '#fff'; ctx.fillRect(mapOrigin.x, mapOrigin.y, mapWidth, mapHeight)
  ctx.restore()
  if (imageReady.value && image.value) ctx.drawImage(image.value, mapOrigin.x, mapOrigin.y, mapWidth, mapHeight)
  ctx.strokeStyle = '#cfd8e3'; ctx.lineWidth = 1; ctx.strokeRect(mapOrigin.x, mapOrigin.y, mapWidth, mapHeight)

  if (layers.value.zones) {
    const colors = ['#dbeafe', '#dcfce7', '#fef3c7', '#ede9fe', '#ffedd5', '#f1f5f9']
    props.map.zones?.forEach((zone, index) => {
      if (zone.polygon.length < 3) return
      const ctx2 = canvas.value!.getContext('2d')!
      ctx2.beginPath()
      zone.polygon.forEach(([x, y], i) => { const p = worldToScreen({ x, y }); if (i === 0) ctx2.moveTo(p.x, p.y); else ctx2.lineTo(p.x, p.y) })
      ctx2.closePath(); ctx2.fillStyle = colors[index % colors.length] + 'b3'; ctx2.fill()
      ctx2.strokeStyle = colors[index % colors.length].replace(')', ')'); ctx2.lineWidth = 1; ctx2.stroke()
    })
  }

  if (layers.value.trails && props.trajectory) drawPolyline(props.trajectory.points, '#2f6fed88', 2)

  if (layers.value.stations) {
    props.map.stations?.forEach((station) => {
      const p = worldToScreen(station)
      const ctx2 = canvas.value!.getContext('2d')!
      ctx2.beginPath(); ctx2.arc(p.x, p.y, 4, 0, Math.PI * 2)
      ctx2.fillStyle = '#fff'; ctx2.fill(); ctx2.strokeStyle = '#475569'; ctx2.lineWidth = 1.5; ctx2.stroke()
      if (layers.value.labels) {
        ctx2.font = '10px sans-serif'; ctx2.fillStyle = '#64748b'; ctx2.fillText(station.station_id, p.x + 7, p.y - 6)
      }
    })
  }

  if (layers.value.labels) {
    const ctx2 = canvas.value!.getContext('2d')!
    ctx2.font = '600 11px sans-serif'
    props.map.zones?.forEach((zone) => {
      if (!zone.name || zone.polygon.length < 3) return
      const center = zone.polygon.reduce((acc, [x, y]) => ({ x: acc.x + x / zone.polygon.length, y: acc.y + y / zone.polygon.length }), { x: 0, y: 0 })
      const p = worldToScreen(center)
      ctx2.fillStyle = '#475569'; ctx2.textAlign = 'center'; ctx2.fillText(zone.name, p.x, p.y)
    })
    ctx2.textAlign = 'start'
  }

  props.map.traffic_gates?.gates?.forEach((gate) => {
    // l1/l2 是门两侧边中点的世界坐标，width_m 是门宽。恢复成矩形占用区，红色虚线框出。
    const dx = gate.l2.x - gate.l1.x, dy = gate.l2.y - gate.l1.y
    const len = Math.hypot(dx, dy) || 1
    const half = (gate.width_m && gate.width_m > 0 ? gate.width_m : 0.8) / 2
    const nx = (-dy / len) * half, ny = (dx / len) * half
    const corners = [
      worldToScreen({ x: gate.l1.x + nx, y: gate.l1.y + ny }),
      worldToScreen({ x: gate.l2.x + nx, y: gate.l2.y + ny }),
      worldToScreen({ x: gate.l2.x - nx, y: gate.l2.y - ny }),
      worldToScreen({ x: gate.l1.x - nx, y: gate.l1.y - ny }),
    ]
    const ctx2 = canvas.value!.getContext('2d')!
    ctx2.beginPath()
    corners.forEach((p, i) => { if (i === 0) ctx2.moveTo(p.x, p.y); else ctx2.lineTo(p.x, p.y) })
    ctx2.closePath()
    ctx2.fillStyle = 'rgba(220,38,38,.10)'; ctx2.fill()
    ctx2.strokeStyle = '#dc2626'; ctx2.lineWidth = 2; ctx2.setLineDash([6, 4]); ctx2.stroke(); ctx2.setLineDash([])
    if (layers.value.labels) {
      const a = worldToScreen(gate.l1), b = worldToScreen(gate.l2)
      ctx2.font = '600 11px sans-serif'; ctx2.fillStyle = '#b91c1c'
      ctx2.fillText(gate.gate_id, (a.x + b.x) / 2 + 6, (a.y + b.y) / 2)
    }
  })

  let transitioning = false
  props.robots.forEach((robot) => {
    const previous = renderedPoses.get(robot.robot_id)
    const target = { x: robot.x, y: robot.y, yaw: robot.yaw }
    const pose = previous ? interpolateRobot(previous, target, .32) : target
    renderedPoses.set(robot.robot_id, pose)
    if (Math.hypot(pose.x - target.x, pose.y - target.y) > .005 || Math.abs(pose.yaw - target.yaw) > .005) transitioning = true
    const p = worldToScreen(pose)
    const ctx2 = canvas.value!.getContext('2d')!
    ctx2.save(); ctx2.translate(p.x, p.y); ctx2.rotate(-pose.yaw)
    ctx2.beginPath(); ctx2.roundRect(-8, -5.5, 16, 11, 3)
    ctx2.fillStyle = robotColor(robot); ctx2.fill(); ctx2.strokeStyle = '#fff'; ctx2.lineWidth = 2; ctx2.stroke()
    ctx2.beginPath(); ctx2.moveTo(11, 0); ctx2.lineTo(6, -3.5); ctx2.lineTo(6, 3.5); ctx2.closePath(); ctx2.fillStyle = robotColor(robot); ctx2.fill()
    ctx2.restore()
    ctx2.beginPath(); ctx2.arc(p.x + 7, p.y - 7, 3, 0, Math.PI * 2); ctx2.fillStyle = robot.battery < 20 ? '#dc2626' : '#16a34a'; ctx2.fill(); ctx2.strokeStyle = '#fff'; ctx2.stroke()
    if (layers.value.labels) {
      ctx2.font = '600 10px sans-serif'; ctx2.fillStyle = '#334155'; ctx2.textAlign = 'center'; ctx2.fillText(robot.robot_id, p.x, p.y - 14); ctx2.textAlign = 'start'
    }
  })

  // 比例尺（1 米）
  const meter = scale.value
  ctx.strokeStyle = '#334155'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(width - meter - 30, height - 31); ctx.lineTo(width - 30, height - 31); ctx.stroke()
  ctx.fillStyle = '#475569'; ctx.font = '10px sans-serif'; ctx.fillText('1 m', width - meter - 22, height - 37)
  if (transitioning) frame = requestAnimationFrame(draw)
}

function localPoint(event: PointerEvent | WheelEvent): Point {
  const rect = canvas.value!.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}
function hitRobot(point: Point): RobotSnapshot | undefined {
  return [...props.robots].reverse().find((robot) => { const p = worldToScreen(renderedPoses.get(robot.robot_id) ?? robot); return Math.hypot(point.x - p.x, point.y - p.y) < 15 })
}
function onPointerDown(event: PointerEvent): void {
  dragging = true; dragged = false; lastPointer = localPoint(event); canvas.value?.setPointerCapture(event.pointerId)
}
function onPointerMove(event: PointerEvent): void {
  const point = localPoint(event); pointer.value = point; emit('coordinates', screenToWorld(point))
  if (dragging && lastPointer) {
    const dx = point.x - lastPointer.x, dy = point.y - lastPointer.y
    if (Math.abs(dx) + Math.abs(dy) > 2) dragged = true
    pan.value = { x: pan.value.x + dx, y: pan.value.y + dy }; lastPointer = point; draw(); return
  }
  const robot = hitRobot(point)
  tooltip.value = robot ? { x: point.x, y: point.y, text: `${robot.robot_id} · ${robot.state} · ${Math.round(robot.battery)}%` } : null
  if (canvas.value) canvas.value.style.cursor = robot ? 'pointer' : 'crosshair'
}
function onPointerUp(event: PointerEvent): void {
  dragging = false; lastPointer = null
  if (!dragged) { const robot = hitRobot(localPoint(event)); if (robot) emit('selectRobot', robot.robot_id) }
}
function onWheel(event: WheelEvent): void { event.preventDefault(); changeZoom(event.deltaY < 0 ? 1.12 : 1 / 1.12) }

watch(() => props.map, loadImage, { immediate: true })
watch(() => [props.robots, props.trajectory, props.layers], () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(draw) }, { deep: true })
onMounted(() => { resize(); new ResizeObserver(resize).observe(wrap.value!) })
onBeforeUnmount(() => { cancelAnimationFrame(frame); image.value = undefined })
</script>

<template>
  <div ref="wrap" class="map-wrap">
    <canvas ref="canvas" class="map-canvas" @pointerdown="onPointerDown" @pointermove="onPointerMove" @pointerup="onPointerUp" @pointercancel="onPointerUp" @pointerleave="tooltip = null" @wheel="onWheel" />
    <div v-if="map" class="map-badge"><b>{{ map.warehouse_id }}</b> · {{ map.width }} × {{ map.height }} px · {{ map.resolution }} m/px · {{ (zoom * 100).toFixed(0) }}%</div>
    <div class="map-coord">x: {{ pointer ? (pointer.x - pan.x) / scale + (map?.origin.x ?? 0) : '—' }} m　y: {{ pointer ? map!.origin.y + map!.height * map!.resolution - (pointer.y - pan.y) / scale : '—' }} m</div>
    <div class="map-hint">滚轮缩放 · 拖动平移 · 点击 AMR 查看详情</div>
    <div v-if="tooltip" class="map-tooltip" :style="{ left: `${tooltip.x}px`, top: `${tooltip.y}px` }">{{ tooltip.text }}</div>
    <div v-if="loading" class="loading-overlay"><el-spinner /></div>
  </div>
</template>
