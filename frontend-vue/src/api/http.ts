export class ApiError extends Error {
  status: number
  code: string
  detail: unknown
  retryable: boolean

  constructor(status: number, message: string, options?: { code?: string; detail?: unknown; retryable?: boolean }) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = options?.code ?? `http_${status}`
    this.detail = options?.detail
    this.retryable = options?.retryable ?? (status >= 500 || status === 0 || status === 408 || status === 429)
  }
}

function normalizeFastApiError(payload: unknown, fallback: string): { code?: string; message: string } {
  if (typeof payload === 'string' && payload.trim()) {
    return { message: payload.trim() }
  }
  if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>
    if ('detail' in obj) {
      const det = obj.detail
      if (typeof det === 'string' && det.trim()) {
        return { message: det.trim() }
      }
      if (Array.isArray(det)) {
        const msgs = det
          .map((item) => {
            if (item && typeof item === 'object') {
              const e = item as Record<string, unknown>
              const loc = Array.isArray(e.loc) ? e.loc.join('.') : ''
              return [loc, String(e.msg ?? '')].filter(Boolean).join(': ')
            }
            return String(item)
          })
          .filter(Boolean)
        if (msgs.length) return { code: 'validation_error', message: msgs.join('；') }
      }
      if (det && typeof det === 'object') {
        const d = det as Record<string, unknown>
        const msg = String(d.message ?? d.error ?? d.msg ?? JSON.stringify(d))
        const code = typeof d.code === 'string' ? d.code : undefined
        return { code, message: msg }
      }
    }
    if (typeof obj.message === 'string' && obj.message.trim()) {
      return {
        code: typeof obj.code === 'string' ? obj.code : undefined,
        message: obj.message.trim(),
      }
    }
    if (typeof obj.error === 'string' && obj.error.trim()) {
      return { message: obj.error.trim() }
    }
  }
  return { message: fallback }
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE' | 'PATCH'
  body?: unknown
  signal?: AbortSignal
  timeoutMs?: number
  headers?: Record<string, string>
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal, timeoutMs = 45000, headers = {} } = options
  const controller = new AbortController()
  let timedOut = false

  const onExternalAbort = () => controller.abort(signal?.reason)
  if (signal) {
    if (signal.aborted) {
      throw new ApiError(0, '请求已取消', { code: 'aborted', retryable: false })
    }
    signal.addEventListener('abort', onExternalAbort, { once: true })
  }

  const timer = timeoutMs > 0
    ? window.setTimeout(() => {
        timedOut = true
        controller.abort()
      }, timeoutMs)
    : undefined

  try {
    const init: RequestInit = {
      method,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...headers,
      },
      signal: controller.signal,
    }
    if (body !== undefined) {
      init.body = JSON.stringify(body)
    }

    const res = await fetch(path, init)
    const contentType = res.headers.get('content-type') ?? ''
    const isJson = contentType.includes('application/json')
    const raw = isJson ? await res.json().catch(() => null) : await res.text().catch(() => '')

    if (!res.ok) {
      const normalized = normalizeFastApiError(raw, `请求失败（HTTP ${res.status}）`)
      throw new ApiError(res.status, normalized.message, {
        code: normalized.code,
        detail: raw,
      })
    }

    return raw as T
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (timedOut) {
      throw new ApiError(408, '请求超时，请检查后端服务状态后重试', { code: 'timeout', retryable: true })
    }
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(0, '请求已取消', { code: 'aborted', retryable: false })
    }
    throw new ApiError(0, err instanceof Error ? `网络错误：${err.message}` : '网络连接失败', {
      code: 'network_error',
      retryable: true,
    })
  } finally {
    if (timer !== undefined) window.clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onExternalAbort)
  }
}

export function mediaUrl(path?: string | null): string {
  if (!path) return ''
  if (path.startsWith('http://') || path.startsWith('https://') || path.startsWith('/api/')) {
    return path
  }
  return `/api/v16/${path.replace(/^\/+/, '')}`
}

export async function apiUploadBinary<T>(
  path: string,
  payload: Blob | File,
  options: { signal?: AbortSignal; timeoutMs?: number; contentType?: string } = {},
): Promise<T> {
  const { signal, timeoutMs = 120000, contentType = 'application/octet-stream' } = options
  const controller = new AbortController()
  let timedOut = false
  const onExternalAbort = () => controller.abort(signal?.reason)
  if (signal) {
    if (signal.aborted) {
      throw new ApiError(0, '上传已取消', { code: 'aborted', retryable: false })
    }
    signal.addEventListener('abort', onExternalAbort, { once: true })
  }
  const timer = timeoutMs > 0
    ? window.setTimeout(() => {
        timedOut = true
        controller.abort()
      }, timeoutMs)
    : undefined

  try {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': contentType },
      body: payload,
      signal: controller.signal,
    })
    const ct = res.headers.get('content-type') ?? ''
    const raw = ct.includes('application/json') ? await res.json().catch(() => null) : await res.text().catch(() => '')
    if (!res.ok) {
      const normalized = normalizeFastApiError(raw, `上传失败（HTTP ${res.status}）`)
      throw new ApiError(res.status, normalized.message, { code: normalized.code, detail: raw })
    }
    return raw as T
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (timedOut) {
      throw new ApiError(408, '上传超时，请检查文件大小与后端服务状态', { code: 'timeout', retryable: true })
    }
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(0, '上传已取消', { code: 'aborted', retryable: false })
    }
    throw new ApiError(0, err instanceof Error ? `上传网络错误：${err.message}` : '上传失败', {
      code: 'network_error',
      retryable: true,
    })
  } finally {
    if (timer !== undefined) window.clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onExternalAbort)
  }
}
