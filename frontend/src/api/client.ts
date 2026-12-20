import { config } from '@/config'

/** Every failed call becomes an ApiError. `status` 0 means the server could not be reached. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly details: Record<string, unknown> = {}, readonly correlationId = '') {
    super(message)
    this.name = 'ApiError'
  }
  get fields(): { field: string; problem: string }[] {
    return (this.details.fields as { field: string; problem: string }[] | undefined) ?? []
  }
  get reasons(): string[] {
    return (this.details.reasons as string[] | undefined) ?? []
  }
}

type Hooks = { token: () => string | null | Promise<string | null>; expired: () => void }
let hooks: Hooks = { token: () => null, expired: () => {} }
/** Set once by the session store, so the client does not depend on it. */
export const connectSession = (h: Hooks) => { hooks = h }

const GATEWAY: Record<number, [string, string]> = {
  401: ['TOKEN_INVALID', 'Your session is no longer valid.'], 403: ['FORBIDDEN', 'You are not allowed to do this.'], 429: ['RATE_LIMITED', 'Too many requests. Wait a moment and try again.'],
}

interface Options { method?: 'GET' | 'POST' | 'PATCH'; body?: unknown; key?: string; signal?: AbortSignal; anonymous?: boolean }

export async function api<T>(path: string, { method = 'GET', body, key, signal, anonymous }: Options = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const token = anonymous ? null : await hooks.token()
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  let r: Response
  try {
    r = await fetch(config.apiUrl + path, { method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new ApiError(0, 'NETWORK', 'WinterGrid cannot reach the server. Check the connection and try again.')
  }
  const data: unknown = await r.json().catch(() => null)
  if (r.ok) return data as T
  const e = (data as { error?: { code: string; message: string; details?: Record<string, unknown>; correlation_id?: string } } | null)?.error
  // The Vite proxy answers 500/502 without a body when the backend is down.
  if (!e && r.status >= 500) throw new ApiError(0, 'NETWORK', 'The WinterGrid server is not responding.')
  const [code, text] = GATEWAY[r.status] ?? ['HTTP_ERROR', `The request failed (${r.status}).`]
  const fields = (e?.details?.fields as { field: string; problem: string }[] | undefined)?.map((f) => `${f.field}: ${f.problem}`).join('. ')
  const err = new ApiError(r.status, e?.code ?? code, fields ? `Please check your input. ${fields}.` : (e?.message ?? text), e?.details, e?.correlation_id)
  if (r.status === 401 && token) hooks.expired()
  throw err
}

export const newKey = () => crypto.randomUUID()
