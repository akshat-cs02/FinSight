import axios from 'axios'

const API_URL = import.meta.env.VITE_API_URL || ''

let csrfFromHeader = ''

function getCsrfToken(): string {
  const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]*)/)
  // On another origin the cookie is unreadable; the API also sends it as a header.
  return match ? match[1] : csrfFromHeader
}

function getStoredToken(): string | null {
  try {
    return localStorage.getItem('tickerscope_token')
  } catch {
    return null
  }
}

const api = axios.create({
  baseURL: `${API_URL}/api`,
  timeout: 15000, // 15s timeout
  withCredentials: true,
})

// Attach CSRF token + auth token on requests
api.interceptors.request.use((config) => {
  const method = (config.method || 'get').toLowerCase()
  if (!['get', 'head', 'options'].includes(method)) {
    config.headers['X-CSRF-Token'] = getCsrfToken()
  }
  // Send JWT in Authorization header as fallback for cross-origin cookie issues
  const token = getStoredToken()
  if (token && token !== 'cookie' && !config.headers['Authorization']) {
    config.headers['Authorization'] = `Bearer ${token}`
  }
  return config
})

// ─── Session refresh ───
// Access tokens live 30 minutes. Renew them with the httpOnly refresh cookie
// instead of dropping a signed-in user back to the guest account.
let refreshing: Promise<boolean> | null = null
let noSessionUntil = 0

export function refreshSession(): Promise<boolean> {
  if (Date.now() < noSessionUntil) return Promise.resolve(false)
  refreshing ??= axios
    .post(`${API_URL}/api/auth/refresh`, null, { withCredentials: true, timeout: 15000 })
    .then(({ data }) => {
      try { localStorage.setItem('tickerscope_token', data.access_token) } catch {}
      return true
    })
    .catch((e) => {
      if (e.response?.status === 401) {
        try { localStorage.removeItem('tickerscope_token') } catch {}
        noSessionUntil = Date.now() + 60_000 // guests: don't ask again on every page
      }
      return false
    })
    .finally(() => { refreshing = null })
  return refreshing
}

function redirectToLanding() {
  const path = window.location.pathname
  if (!['/portfolio', '/predictions', '/admin'].some((p) => path.startsWith(p))) return
  let handled = false
  const onHandled = () => { handled = true }
  window.addEventListener('tickerscope:navigate', onHandled, { once: true })
  window.dispatchEvent(new CustomEvent('tickerscope:navigate', { detail: '/' }))
  setTimeout(() => {
    window.removeEventListener('tickerscope:navigate', onHandled)
    if (!handled && window.location.pathname !== '/') window.location.href = '/'
  }, 100)
}

// ─── Retry with exponential backoff ───
const MAX_RETRIES = 2
api.interceptors.response.use(
  (r) => {
    const token = r.headers['x-csrf-token']
    if (token) csrfFromHeader = token
    return r
  },
  async (err) => {
    const c = err.config as any
    const status = err.response?.status
    if (!c) return Promise.reject(err)

    if (status === 401) {
      if (!String(c.url).startsWith('/auth/') && !c._refreshed) {
        c._refreshed = true
        if (await refreshSession()) {
          delete c.headers['Authorization'] // the request interceptor adds the new one
          return api(c)
        }
        window.dispatchEvent(new Event('tickerscope:session-expired'))
        redirectToLanding()
      }
      return Promise.reject(err)
    }

    // Only repeat reads, and only when a retry can help. Repeating a POST that
    // merely timed out created duplicate holdings; a 404/422 never recovers.
    const isRead = ['get', 'head'].includes((c.method || 'get').toLowerCase())
    const isTransient = status === undefined || [502, 503, 504].includes(status)
    if (!isRead || !isTransient || axios.isCancel(err) || (c._retryCount || 0) >= MAX_RETRIES) {
      return Promise.reject(err)
    }

    // Retry with exponential backoff: 1s, 2s
    c._retryCount = (c._retryCount || 0) + 1
    const delay = 1000 * Math.pow(2, c._retryCount - 1)
    await new Promise((r) => setTimeout(r, delay))
    return api(c)
  }
)

export default api
export { API_URL }

// ─── Backend warm-up ping (fire-and-forget, once per session) ───
export function warmUpBackend() {
  if (typeof window !== 'undefined' && sessionStorage.getItem('tickerscope_warmed')) return
  if (typeof window !== 'undefined') sessionStorage.setItem('tickerscope_warmed', '1')
  api.get('/market/status').catch(() => {})
}

// No API_URL means same origin (dev proxy / single-domain deploy).
const WS_BASE = (API_URL || window.location.origin).replace(/^http/, 'ws')
export { WS_BASE }
