import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { queryClient, useWrite } from '@/api/hooks'
import { Gate } from '@/App'
import { devSignIn, useSession } from '@/auth/session'
import { navFor } from '@/components/layout/nav'
import { Data, Field, Input } from '@/components/ui'
import { race } from '@/pages/Concurrency'
import { useToasts } from '@/store/ui'
import type { Role, User } from '@/types/api'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const as = (role: Role) => useSession.setState({ status: 'signed_in', token: 't', user: { role } as User })
beforeEach(() => { queryClient.clear(); useToasts.setState({ list: [] }); useSession.setState({ status: 'signed_out', user: null, token: null, notice: null }) })

describe('session and roles', () => {
  it('signs in through the server, then wipes token and cached data on sign-out', async () => {
    vi.stubGlobal('fetch', vi.fn(async (u: string) => json(200, u.endsWith('/dev/token') ? { access_token: 'abc' } : { role: 'volunteer' })))
    await devSignIn('dev-volunteer-V001')
    expect(useSession.getState().user?.role).toBe('volunteer')
    expect(sessionStorage.getItem('wintergrid.session')).toBe('abc')
    queryClient.setQueryData(['plans'], ['secret'])
    act(() => useSession.getState().signOut())
    expect(sessionStorage.getItem('wintergrid.session')).toBeNull()
    expect(queryClient.getQueryData(['plans'])).toBeUndefined()
  })
  it('does not sign in when the server rejects the token', async () => {
    sessionStorage.setItem('wintergrid.session', 'forged')
    vi.stubGlobal('fetch', vi.fn(async () => json(401, { error: { code: 'TOKEN_INVALID', message: 'no' } })))
    await useSession.getState().restore()
    expect(useSession.getState()).toMatchObject({ status: 'signed_out', user: null, token: null })
  })
  it('shows each role only its own pages', () => {
    expect(navFor('volunteer').map((n) => n.label)).toEqual(['My deliveries', 'Copilot', 'Notifications'])
    expect(navFor('centre_operator').map((n) => n.label)).toEqual(['My centre', 'Copilot', 'Notifications'])
    expect(navFor('shelter_manager').map((n) => n.label)).toEqual(['My shelter', 'Copilot', 'Notifications'])
    expect(navFor('coordinator')).toHaveLength(15)
  })
  it.each([['shelter_manager', false], ['coordinator', true]] as const)('%s opening /app/plans directly: allowed %s', (role, ok) => {
    as(role)
    render(<MemoryRouter initialEntries={['/app/plans/PLN-1']}><Routes><Route element={<Gate />}><Route path="*" element={<p>plan data</p>} /></Route></Routes></MemoryRouter>)
    expect(!!screen.queryByText('plan data')).toBe(ok)
    expect(!!screen.queryByText('This page is not part of your role')).toBe(!ok)
  })
})

describe('writes', () => {
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const keys = (f: ReturnType<typeof vi.fn>) => f.mock.calls.map((c) => (c[1] as { headers: Record<string, string> }).headers['Idempotency-Key'])
  it('reuses the key after a lost connection and takes a new one after a refusal', async () => {
    const f = vi.fn().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(json(409, { error: { code: 'X', message: 'refused' } })).mockResolvedValueOnce(json(200, {}))
    vi.stubGlobal('fetch', f)
    const { result } = renderHook(() => useWrite({ done: 'Saved.' }), { wrapper })
    const go = () => act(async () => { await result.current.mutateAsync({ path: '/x', body: { a: 1 } }).catch(() => {}) })
    await go(); await go()
    expect(useToasts.getState().list.some((t) => t.tone === 'ok')).toBe(false) // no success before the server confirms
    await go()
    const [a, b, c] = keys(f)
    expect(a).toBe(b)
    expect(c).not.toBe(b)
    expect(useToasts.getState().list.at(-1)).toMatchObject({ tone: 'ok', text: 'Saved.' })
  })
})

describe('stock safety demo', () => {
  const server = (second: () => Response) => {
    let n = 0
    return vi.fn(async (u: string) => u.endsWith('/demo/sandbox') ? json(201, { centre_id: 'LAB-1' }) : u.endsWith('/reservations') ? (n++ === 0 ? json(201, {}) : second()) : json(200, { items: [{ available: 30 }] }))
  }
  it('reports exactly what the server answered', async () => {
    const f = server(() => json(409, { error: { code: 'INSUFFICIENT_STOCK', message: 'LAB-1 does not have enough blankets' } }))
    vi.stubGlobal('fetch', f)
    const r = await race()
    expect(r.claims.map((c) => c.ok).sort()).toEqual([false, true])
    expect(r.claims.find((c) => !c.ok)!.text).toBe('The test stock does not have enough blankets.')
    for (const c of f.mock.calls as unknown as [string, RequestInit][]) if (c[0].endsWith('/reservations')) expect(c[1].body).toContain('LAB-1')
  })
  it('does not present a server failure as a refused claim', async () => {
    vi.stubGlobal('fetch', server(() => json(500, { error: { code: 'INTERNAL', message: 'x' } })))
    await expect(race()).rejects.toBeInstanceOf(ApiError)
  })
})

describe('shared components', () => {
  const q = (p: object) => ({ data: undefined, error: null, isPending: false, refetch: vi.fn(), ...p }) as never
  it('shows loading, error with retry, empty and data', async () => {
    const refetch = vi.fn()
    const { rerender } = render(<Data query={q({ isPending: true })}>{() => <p>rows</p>}</Data>)
    expect(screen.getByRole('status')).toBeInTheDocument()
    rerender(<Data query={q({ error: new ApiError(0, 'NETWORK', 'down'), refetch })}>{() => <p>rows</p>}</Data>)
    expect(screen.getByText('No connection to the server')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(refetch).toHaveBeenCalled()
    rerender(<Data query={q({ data: [] })} empty={() => <p>none</p>}>{() => <p>rows</p>}</Data>)
    expect(screen.getByText('none')).toBeInTheDocument()
    rerender(<Data query={q({ data: [1] })}>{() => <p>rows</p>}</Data>)
    expect(screen.getByText('rows')).toBeInTheDocument()
  })
  it('connects labels and errors to inputs', () => {
    render(<Field label="Quantity" error="Too many"><Input /></Field>)
    const i = screen.getByLabelText('Quantity')
    expect(i).toHaveAttribute('aria-invalid', 'true')
    expect(i).toHaveAccessibleDescription('Too many')
  })
})
