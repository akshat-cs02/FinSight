import { create } from 'zustand'
import api, { refreshSession } from '@/services/api'
import { claimCache } from '@/utils/requestCache'
import { pingVisitor, fetchVisitor, getStoredGuestUsername } from '@/services/visitorService'

function getStoredToken(): string | null {
  try { return localStorage.getItem('tickerscope_token') } catch { return null }
}

export interface User {
  id: string
  username: string
  email: string
  first_name: string | null
  last_name: string | null
  is_admin: boolean
  subscription_tier: string
  created_at: string
}

export interface VisitorInfo {
  guest_username: string
  ip_address: string
  page_views: number
  first_seen: string | null
}

interface AuthState {
  user: User | null
  token: string | null  // kept for backward compat but no longer the primary auth mechanism
  loading: boolean
  initialized: boolean
  visitor: VisitorInfo | null
  login: (email: string, password: string) => Promise<User>
  register: (data: { username: string; email: string; password: string; admin_key?: string }) => Promise<void>
  googleLogin: (credential: string) => Promise<User>
  logout: () => Promise<void>
  bootstrap: () => Promise<void>
  refresh: () => Promise<boolean>
  pingVisitor: (path?: string) => Promise<void>
}

const GUEST_USER: User = {
  id: '0',
  username: 'Guest',
  email: 'guest@tickerscope.xyz',
  first_name: 'Demo',
  last_name: null,
  is_admin: false,
  subscription_tier: 'free',
  created_at: new Date().toISOString(),
}

export const useAuthStore = create<AuthState>((set) => ({
  user: GUEST_USER,
  token: null,
  loading: false,
  initialized: false,
  visitor: null,

  bootstrap: async () => {
    // Try to recover session from stored JWT or httpOnly cookie via /me endpoint
    const loadUser = () => api.get('/auth/me').then(({ data }) => (data?.id ? (data as User) : null))
    let user: User | null = null
    try {
      user = await loadUser()
    } catch (e: any) {
      // Access token expired: renew it once before treating the visitor as a guest.
      if (e.response?.status === 401 && (await refreshSession())) {
        user = await loadUser().catch(() => null)
      }
    }
    claimCache(user?.id ?? GUEST_USER.id)
    set(user
      ? { user, token: getStoredToken() || 'cookie', initialized: true }
      : { user: GUEST_USER, token: null, initialized: true })
    // Try fetching visitor info from backend
    const visitor = await fetchVisitor()
    if (visitor) {
      set({
        visitor: {
          guest_username: visitor.guest_username,
          ip_address: visitor.ip_address,
          page_views: visitor.page_views ?? 1,
          first_seen: visitor.first_seen ?? null,
        },
      })
    }
    // Re-ping with real user's name if logged in
    const u = useAuthStore.getState().user
    if (u && u.id !== '0' && u.email !== 'guest@tickerscope.xyz') {
      const name = [u.first_name, u.last_name].filter(Boolean).join(' ') || u.username || u.email?.split('@')[0]
      const pinged = await pingVisitor(undefined, name)
      if (pinged) {
        set({
          visitor: {
            guest_username: pinged.guest_username,
            ip_address: pinged.ip_address,
            page_views: pinged.page_views ?? 1,
            first_seen: pinged.first_seen ?? null,
          },
        })
      }
    }
  },

  pingVisitor: async (path?: string) => {
    const u = useAuthStore.getState().user
    const isReal = u && u.id !== '0' && u.email !== 'guest@tickerscope.xyz'
    const name = isReal
      ? ([u.first_name, u.last_name].filter(Boolean).join(' ') || u.username || u.email?.split('@')[0])
      : undefined
    const data = await pingVisitor(path, name)
    if (data) {
      set({
        visitor: {
          guest_username: data.guest_username,
          ip_address: data.ip_address,
          page_views: data.page_views ?? 1,
          first_seen: data.first_seen ?? null,
        },
      })
    }
  },

  login: async (email: string, password: string) => {
    set({ loading: true })
    try {
      // Backend sets httpOnly cookies on success; we also get the JWT in body
      // for cross-origin fallback (sent via Authorization header).
      const { data } = await api.post('/auth/login', { email, password })
      const user = (data.user || GUEST_USER) as User
      // Store JWT for Authorization header fallback (cross-origin cookie issues)
      if (data.access_token) {
        try { localStorage.setItem('tickerscope_token', data.access_token) } catch {}
      }
      set({ user, token: data.access_token || 'cookie', loading: false, initialized: true })
      return user
    } catch (err) {
      set({ loading: false })
      throw err
    }
  },

  register: async (formData) => {
    set({ loading: true })
    try {
      const { data } = await api.post('/auth/register', formData)
      const user = (data.user || GUEST_USER) as User
      if (data.access_token) {
        try { localStorage.setItem('tickerscope_token', data.access_token) } catch {}
      }
      set({ user, token: data.access_token || 'cookie', loading: false, initialized: true })
    } catch (err) {
      set({ loading: false })
      throw err
    }
  },

  googleLogin: async (credential: string) => {
    set({ loading: true })
    try {
      const { data } = await api.post('/auth/google', { credential })
      const user = (data.user || GUEST_USER) as User
      if (data.access_token) {
        try { localStorage.setItem('tickerscope_token', data.access_token) } catch {}
      }
      set({ user, token: data.access_token || 'cookie', loading: false, initialized: true })
      return user
    } catch (err) {
      set({ loading: false })
      throw err
    }
  },

  logout: async () => {
    try {
      await api.post('/auth/logout')
    } catch {
      // Even if server call fails, clear local state
    }
    try { localStorage.removeItem('tickerscope_token') } catch {}
    claimCache(GUEST_USER.id)
    sessionStorage.removeItem('tickerscope_from_landing')
    set({ user: GUEST_USER, token: null })
  },

  refresh: async () => {
    if (!(await refreshSession())) return false
    set({ token: getStoredToken() || 'cookie' })
    return true
  },
}))

// The session could not be renewed: stop showing the old account.
window.addEventListener('tickerscope:session-expired', () => {
  claimCache(GUEST_USER.id)
  useAuthStore.setState({ user: GUEST_USER, token: null })
})

// Renew well before the 30-minute access token runs out while the tab is open.
setInterval(() => {
  if (useAuthStore.getState().user?.id !== GUEST_USER.id) useAuthStore.getState().refresh()
}, 20 * 60_000)
