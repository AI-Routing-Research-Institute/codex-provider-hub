const pathMatch = window.location.pathname.match(/^\/control\/(codex|claude)(?:\/|$)/)

export const controlBase = pathMatch ? `/control/${pathMatch[1]}` : /^\/control\/?$/.test(window.location.pathname) ? '/control' : '/control/codex'
export const CONTROL_REQUEST_TIMEOUT_MS = 8_000

export function controlUrl(path) {
  if (path === '/healthz') return path
  if (/^\/control\/(codex|claude)(?:\/|$)/.test(path)) return path
  return `${controlBase}${path.startsWith('/') ? path : `/${path}`}`
}

const sharedReads = new Map()
let readGeneration = 0

export function controlFetch(path, options = {}) {
  const method = String(options.method || 'GET').toUpperCase()
  if (method !== 'GET') {
    readGeneration++
    sharedReads.clear()
    return fetchControlResponse(path, options).finally(() => { readGeneration++; sharedReads.clear() })
  }
  const url = controlUrl(path)
  const ttl = /\/api\/ui-config$/.test(url) ? 60_000 : /\/api\/status(?:\?|$)/.test(url) ? 1000 : 0
  if (!ttl || Object.keys(options).length) return fetchControlResponse(path, options)
  const cached = sharedReads.get(url)
  if (cached && (cached.pending || cached.expires > Date.now())) return cached.promise
  const generation = readGeneration
  const entry = { pending: true, expires: 0, promise: null }
  entry.promise = fetchControlResponse(path, options).then(payload => {
    entry.pending = false
    entry.expires = Date.now() + ttl
    if (generation !== readGeneration && sharedReads.get(url) === entry) sharedReads.delete(url)
    return payload
  }, error => {
    if (sharedReads.get(url) === entry) sharedReads.delete(url)
    throw error
  })
  if (sharedReads.size >= 32) sharedReads.delete(sharedReads.keys().next().value)
  sharedReads.set(url, entry)
  return entry.promise
}

async function fetchControlResponse(path, options = {}) {
  const headers = new Headers(options.headers || {})
  headers.set('X-Local-Proxy-Control', '1')
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), CONTROL_REQUEST_TIMEOUT_MS)

  try {
    const response = await fetch(controlUrl(path), {
      cache: 'no-store',
      ...options,
      signal: controller.signal,
      headers
    })

    const contentType = response.headers.get('content-type') || ''
    const payload = contentType.includes('application/json')
      ? await response.json()
      : await response.text()

    if (!response.ok) {
      const detail = typeof payload === 'object' && payload?.detail
        ? payload.detail
        : `HTTP ${response.status}`
      throw new Error(detail)
    }

    return payload
  } catch (error) {
    if (error?.name === 'AbortError') {
      throw new Error('本地中转响应超时，请检查服务是否卡住')
    }
    throw error
  } finally {
    window.clearTimeout(timer)
  }
}

export function jsonOptions(method, body) {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  }
}
