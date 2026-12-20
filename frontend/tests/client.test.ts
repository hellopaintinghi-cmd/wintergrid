import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, connectSession } from '@/api/client'

const reply = (status: number, body?: unknown) => vi.fn(async () => new Response(body === undefined ? null : JSON.stringify(body), { status }))
const expired = vi.fn()
const failure = (p: Promise<unknown>) => p.then(() => { throw new Error('expected a failure') }, (e: ApiError) => e)
beforeEach(() => { expired.mockReset(); connectSession({ token: () => 'tok', expired }) })

describe('api client', () => {
  it('sends the token, JSON body and idempotency key', async () => {
    const f = reply(200, { ok: 1 }); vi.stubGlobal('fetch', f)
    await api('/x', { method: 'POST', body: { a: 1 }, key: 'k1' })
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/x')
    expect(init.headers).toEqual({ Authorization: 'Bearer tok', 'Content-Type': 'application/json', 'Idempotency-Key': 'k1' })
    expect(init.body).toBe('{"a":1}')
  })
  it('leaves the token out of anonymous calls', async () => {
    const f = reply(200, {}); vi.stubGlobal('fetch', f)
    await api('/dev/token', { anonymous: true })
    expect((f.mock.calls[0] as unknown as [string, RequestInit])[1].headers).toEqual({})
  })
  it('keeps the code, reasons and correlation id of a conflict', async () => {
    vi.stubGlobal('fetch', reply(409, { error: { code: 'PLAN_STALE', message: 'stale', details: { reasons: ['stock changed'] }, correlation_id: 'c1' } }))
    expect(await failure(api('/x'))).toMatchObject({ status: 409, code: 'PLAN_STALE', reasons: ['stock changed'], correlationId: 'c1' })
    expect(expired).not.toHaveBeenCalled()
  })
  it('names the fields of a validation error', async () => {
    vi.stubGlobal('fetch', reply(422, { error: { code: 'VALIDATION_ERROR', message: 'the request is not valid', details: { fields: [{ field: 'quantity', problem: 'too large' }] } } }))
    expect((await failure(api('/x'))).message).toBe('Please check your input. quantity: too large.')
  })
  it('ends the session on 401 but not on 403', async () => {
    vi.stubGlobal('fetch', reply(403)); await failure(api('/x')); expect(expired).not.toHaveBeenCalled()
    vi.stubGlobal('fetch', reply(401)); await failure(api('/x')); expect(expired).toHaveBeenCalledOnce()
  })
  it('reports an unreachable server and never retries on its own', async () => {
    const f = vi.fn(async () => { throw new TypeError('failed') }); vi.stubGlobal('fetch', f)
    expect(await failure(api('/x', { method: 'POST', body: {} }))).toMatchObject({ status: 0, code: 'NETWORK' })
    expect(f).toHaveBeenCalledOnce()
    vi.stubGlobal('fetch', reply(502)); expect(await failure(api('/x'))).toMatchObject({ status: 0, code: 'NETWORK' })
  })
})
