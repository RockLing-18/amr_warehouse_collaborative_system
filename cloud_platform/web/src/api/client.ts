import type {
  Alert, MapMeta, MapUploadResult, MapVersion, SessionInfo, ShareToken,
  Snapshot, Task, TaskCreateRequest, TaskList, Trajectory, WarehouseList,
} from '../types/models'

const configuredBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ?? ''
const apiRoot = configuredBase ? `${configuredBase}/api/v1` : '/api/v1'

export class ApiError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly status: number,
    public readonly details?: Record<string, unknown>,
    public readonly requestId?: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

type Query = Record<string, string | number | boolean | undefined>

function buildUrl(path: string, query?: Query): string {
  const url = new URL(`${apiRoot}${path}`, window.location.origin)
  Object.entries(query ?? {}).forEach(([key, value]) => {
    if (value !== undefined && value !== '') url.searchParams.set(key, String(value))
  })
  return url.toString()
}

export class ApiClient {
  private csrfToken = ''

  setCsrfToken(token: string): void { this.csrfToken = token }

  clearSession(): void { this.csrfToken = '' }

  private async request<T>(path: string, options: RequestInit = {}, query?: Query): Promise<T> {
    const headers = new Headers(options.headers)
    const method = (options.method ?? 'GET').toUpperCase()
    if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && this.csrfToken) {
      headers.set('X-CSRF-Token', this.csrfToken)
    }
    let response: Response
    try {
      response = await fetch(buildUrl(path, query), {
        ...options,
        credentials: 'include',
        headers,
      })
    } catch {
      throw new ApiError('NETWORK_ERROR', '无法连接 Cloud 服务，请检查网络或服务状态', 0)
    }
    if (response.status === 204) return undefined as T
    const contentType = response.headers.get('content-type') ?? ''
    if (!response.ok) {
      let code = 'INTERNAL'
      let message = `请求失败（HTTP ${response.status}）`
      let details: Record<string, unknown> | undefined
      let requestId: string | undefined
      if (contentType.includes('application/json')) {
        const body = await response.json().catch(() => null) as { error?: { code?: string; message?: string; details?: Record<string, unknown>; request_id?: string } } | null
        code = body?.error?.code ?? code
        message = body?.error?.message ?? message
        details = body?.error?.details
        requestId = body?.error?.request_id
      }
      throw new ApiError(code, message, response.status, details, requestId)
    }
    return await response.json() as T
  }

  login(username: string, password: string): Promise<SessionInfo> {
    return this.request('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) })
  }

  logout(): Promise<void> {
    return this.request('/auth/logout', { method: 'POST' })
  }

  session(): Promise<SessionInfo> {
    return this.request('/auth/session')
  }

  share(warehouseId: string, ttlHours = 72): Promise<ShareToken> {
    return this.request('/auth/share', {
      method: 'POST',
      body: JSON.stringify({ warehouse_id: warehouseId, ttl_hours: ttlHours }),
    })
  }

  warehouses(): Promise<WarehouseList> {
    return this.request('/warehouses')
  }

  snapshot(warehouseId: string): Promise<Snapshot> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/snapshot`)
  }

  map(warehouseId: string): Promise<MapMeta> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/map`)
  }

  mapVersions(warehouseId: string): Promise<{ versions: MapVersion[] }> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/map/versions`)
  }

  uploadMap(warehouseId: string, file: File, mapVersion?: string, builtAt?: string, notes?: string): Promise<MapUploadResult> {
    const form = new FormData()
    form.append('file', file)
    if (mapVersion) form.append('map_version', mapVersion)
    if (builtAt) form.append('built_at', builtAt)
    if (notes) form.append('notes', notes)
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/map`, { method: 'POST', body: form })
  }

  activateMap(warehouseId: string, mapVersion: string): Promise<MapUploadResult> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/map/versions/${encodeURIComponent(mapVersion)}/activate`, { method: 'POST' })
  }

  trajectory(warehouseId: string, robotId: string, minutes = 5): Promise<Trajectory> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/robots/${encodeURIComponent(robotId)}/trajectory`, {}, { minutes })
  }

  tasks(warehouseId: string, state?: string, cursor?: string): Promise<TaskList> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/tasks`, {}, { state, cursor, limit: 100 })
  }

  createTask(warehouseId: string, payload: TaskCreateRequest): Promise<Task> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/tasks`, { method: 'POST', body: JSON.stringify(payload) })
  }

  cancelTask(warehouseId: string, taskId: string, reason?: string): Promise<Task> {
    return this.request(`/warehouses/${encodeURIComponent(warehouseId)}/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    })
  }

  alerts(warehouseId?: string, unreadOnly = false): Promise<{ alerts: Alert[]; unread_count: number }> {
    return this.request('/alerts', {}, { warehouse_id: warehouseId, unread_only: unreadOnly, limit: 100 })
  }

  mapImageUrl(warehouseId: string): string {
    return buildUrl(`/warehouses/${encodeURIComponent(warehouseId)}/map/image.png`)
  }
}

export const api = new ApiClient()
