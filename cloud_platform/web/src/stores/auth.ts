import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError } from '../api/client'
import type { Role, SessionInfo } from '../types/models'

export const useAuthStore = defineStore('auth', () => {
  const session = ref<SessionInfo | null>(null)
  const initializing = ref(true)
  const busy = ref(false)
  const error = ref('')
  const isDemo = import.meta.env.VITE_API_MODE !== 'api'
  const isAuthenticated = computed(() => isDemo || Boolean(session.value?.authenticated))
  const role = computed<Role>(() => session.value?.role ?? (isDemo ? 'operator' : 'viewer'))
  const canWrite = computed(() => isAuthenticated.value && role.value === 'operator')

  function applySession(value: SessionInfo): void {
    session.value = value
    api.setCsrfToken(value.csrf_token)
  }

  async function restore(): Promise<void> {
    if (isDemo) {
      session.value = { authenticated: true, role: 'operator', warehouse_scope: null, csrf_token: '' }
      initializing.value = false
      return
    }
    try {
      applySession(await api.session())
    } catch (err) {
      session.value = null
      if (!(err instanceof ApiError && err.status === 401)) error.value = err instanceof Error ? err.message : '会话检查失败'
    } finally {
      initializing.value = false
    }
  }

  async function login(username: string, password: string): Promise<boolean> {
    busy.value = true; error.value = ''
    try {
      applySession(await api.login(username, password))
      return true
    } catch (err) {
      error.value = err instanceof Error ? err.message : '登录失败'
      return false
    } finally { busy.value = false }
  }

  async function logout(): Promise<void> {
    if (!isDemo) await api.logout().catch(() => undefined)
    session.value = null
    api.clearSession()
  }

  return { session, initializing, busy, error, isDemo, isAuthenticated, role, canWrite, restore, login, logout }
})
