import type { Snapshot } from '../types/models'

export type ServerEvent =
  | { type: 'connection'; connected: boolean }
  | { type: 'subscribed'; warehouse_id: string }
  | { type: 'snapshot'; warehouse_id?: string; snapshot: Snapshot }
  | { type: 'robot_delta'; warehouse_id: string; robots: Snapshot['robots']; sent_at: string }
  | { type: 'task_update'; warehouse_id: string; task: Snapshot['tasks'][number] }
  | { type: 'warehouse_online'; warehouse: Snapshot['warehouse'] }
  | { type: 'warehouse_offline'; warehouse: Snapshot['warehouse']; reason?: string }
  | { type: 'map_syncing'; warehouse_id: string; map_version: string; state: 'downloading' | 'applied' | 'failed'; note?: string }
  | { type: 'alert'; alert: Snapshot extends never ? never : import('../types/models').Alert }
  | { type: 'error'; code: string; message: string }
  | { type: 'pong'; server_time?: string }

type Envelope = { type: string; seq?: number; server_time?: string; [key: string]: unknown }
type Handler = (event: ServerEvent) => void

function socketUrl(): string {
  const explicit = import.meta.env.VITE_WS_URL as string | undefined
  if (explicit) return explicit
  const base = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? window.location.origin
  const url = new URL(base)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.pathname = '/ws/dashboard'
  url.search = ''
  url.hash = ''
  return url.toString()
}

/** 单条 WS：订阅、心跳、指数退避重连、重连后恢复订阅。 */
export class DashboardSocket {
  private socket: WebSocket | null = null
  private handlers = new Set<Handler>()
  private retry = 0
  private retryTimer?: ReturnType<typeof setTimeout>
  private heartbeatTimer?: ReturnType<typeof setInterval>
  private lastMessageAt = 0
  private warehouseId = ''
  private stopped = true
  private lastSeq = 0

  on(handler: Handler): () => void {
    this.handlers.add(handler)
    return () => this.handlers.delete(handler)
  }

  get connected(): boolean { return this.socket?.readyState === WebSocket.OPEN }

  start(warehouseId: string): void {
    this.stopped = false
    this.warehouseId = warehouseId
    this.open()
  }

  stop(): void {
    this.stopped = true
    clearTimeout(this.retryTimer)
    clearInterval(this.heartbeatTimer)
    this.socket?.close(1000, 'dashboard closed')
    this.socket = null
    this.retry = 0
  }

  private emit(event: ServerEvent): void { this.handlers.forEach((handler) => handler(event)) }

  private open(): void {
    if (this.stopped) return
    const ws = new WebSocket(socketUrl())
    this.socket = ws
    ws.onopen = () => {
      if (this.socket !== ws) return
      this.retry = 0
      this.lastSeq = 0
      this.lastMessageAt = Date.now()
      // 链路状态回传给 store：断线要能切到 10 s 兜底轮询，不能一直显示「已连接」。
      this.emit({ type: 'connection', connected: true })
      ws.send(JSON.stringify({ type: 'subscribe', payload: { warehouse_id: this.warehouseId } }))
      clearInterval(this.heartbeatTimer)
      this.heartbeatTimer = setInterval(() => {
        if (Date.now() - this.lastMessageAt > 45_000) {
          ws.close(4000, 'heartbeat timeout')
          return
        }
        if (Date.now() - this.lastMessageAt > 25_000) {
          ws.send(JSON.stringify({ type: 'ping', payload: {} }))
        }
      }, 5_000)
    }
    ws.onmessage = (message) => {
      if (this.socket !== ws) return
      this.lastMessageAt = Date.now()
      let envelope: Envelope
      try { envelope = JSON.parse(String(message.data)) as Envelope } catch { return }
      if (envelope.seq !== undefined) {
        if (this.lastSeq && envelope.seq > this.lastSeq + 1) {
          // 丢帧不猜补丁，交由 store 重新拉取首屏快照。
          this.emit({ type: 'error', code: 'WS_SEQUENCE_GAP', message: '实时推送有缺失，正在重新同步' })
        }
        this.lastSeq = envelope.seq
      }
      const payload = (envelope.payload && typeof envelope.payload === 'object')
        ? envelope.payload as Record<string, unknown>
        : envelope
      this.emit(this.normalize({ ...payload, ...envelope, type: envelope.type }))
    }
    ws.onclose = () => {
      if (this.socket !== ws) return
      clearInterval(this.heartbeatTimer)
      this.socket = null
      // stop() 会先把 socket 置空，此分支不会误发；这里只处理意外断线。
      this.emit({ type: 'connection', connected: false })
      if (!this.stopped) this.scheduleReconnect()
    }
    ws.onerror = () => ws.close()
  }

  private scheduleReconnect(): void {
    const delay = Math.min(30_000, 1_000 * 2 ** this.retry++)
    clearTimeout(this.retryTimer)
    this.retryTimer = setTimeout(() => this.open(), delay)
  }

  private normalize(raw: Envelope): ServerEvent {
    switch (raw.type) {
      case 'subscribed':
        return { type: 'subscribed', warehouse_id: String(raw.warehouse_id ?? this.warehouseId) }
      case 'snapshot':
        return { type: 'snapshot', warehouse_id: String(raw.warehouse_id ?? this.warehouseId), snapshot: raw.snapshot as Snapshot }
      case 'robot_delta':
        return { type: 'robot_delta', warehouse_id: String(raw.warehouse_id), robots: raw.robots as Snapshot['robots'], sent_at: String(raw.sent_at) }
      case 'task_update':
        return { type: 'task_update', warehouse_id: String(raw.warehouse_id), task: raw.task as Snapshot['tasks'][number] }
      case 'warehouse_online':
        return { type: 'warehouse_online', warehouse: raw.warehouse as Snapshot['warehouse'] }
      case 'warehouse_offline':
        return { type: 'warehouse_offline', warehouse: raw.warehouse as Snapshot['warehouse'], reason: raw.reason as string | undefined }
      case 'map_syncing':
        return { type: 'map_syncing', warehouse_id: String(raw.warehouse_id), map_version: String(raw.map_version), state: raw.state as 'downloading' | 'applied' | 'failed', note: raw.note as string | undefined }
      case 'alert':
        return { type: 'alert', alert: raw.alert as import('../types/models').Alert }
      case 'error':
        return { type: 'error', code: String(raw.code), message: String(raw.message) }
      case 'pong':
        return { type: 'pong', server_time: raw.server_time as string | undefined }
      default:
        return { type: 'error', code: 'WS_UNKNOWN_EVENT', message: `未知实时事件：${raw.type}` }
    }
  }
}

export const dashboardSocket = new DashboardSocket()
