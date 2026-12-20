import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { queryClient } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Ask, Conversation } from '@/features/copilot/Conversation'
import { useCopilot } from '@/features/copilot/store'
import type { CopilotAnswer, User } from '@/types/api'

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })
const answer = (p: Partial<CopilotAnswer> = {}): CopilotAnswer => ({
  request_id: 'r', mode: 'rules', model: null, notice: null, text: 'Blankets are short.', actions: [], links: [], suggestions: ['Review pending reallocations'], usage: {}, latency_ms: 120, tools: [{ name: 'get_shortages', label: 'Shortages', status: 'ok', ms: 5, error: null }],
  cards: [{ type: 'table', title: 'Shortages', source: { basis: 'scenario', label: 'Simulation: 6 °C colder', reference: 'm1', horizon_hours: 72, as_of: '2026-01-12' }, items: [], columns: [{ key: 'r', label: 'Item' }, { key: 'n', label: 'Short', numeric: true }], rows: [{ r: 'blankets', n: 1918 }], unit: null, note: null }], ...p,
})
const show = () => render(<QueryClientProvider client={queryClient}><MemoryRouter><Conversation /><Ask /></MemoryRouter></QueryClientProvider>)
const bodies = (f: ReturnType<typeof vi.fn>) => f.mock.calls.map((c) => JSON.parse((c[1] as { body: string }).body))
beforeEach(() => { HTMLElement.prototype.scrollIntoView = vi.fn(); HTMLDialogElement.prototype.showModal = function () { this.open = true }; HTMLDialogElement.prototype.close = function () { this.open = false }
  queryClient.clear(); useCopilot.getState().reset(); useSession.setState({ status: 'signed_in', token: 't', user: { role: 'coordinator' } as User }) })

describe('copilot', () => {
  it('shows text, cards with their origin, and whether a model was used', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, answer())))
    show()
    await userEvent.type(screen.getByLabelText('Your question'), 'What is short?{Enter}')
    expect(await screen.findByText('Blankets are short.')).toBeInTheDocument()
    expect(screen.getByText('1,918')).toBeInTheDocument()
    expect(screen.getByText('Simulation')).toBeInTheDocument()
    expect(screen.getByText('Built by fixed rules, no AI model was used.')).toBeInTheDocument()
  })
  it('names the model when one wrote the text, and shows the fallback notice', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(200, answer({ mode: 'ai', model: 'm-1' }))).mockResolvedValueOnce(json(200, answer({ notice: 'The AI model did not answer in time.' }))))
    show()
    await act(() => useCopilot.getState().ask('a'))
    expect(screen.getByText(/written by an AI model \(m-1\)/)).toBeInTheDocument()
    await act(() => useCopilot.getState().ask('b'))
    expect(screen.getByText('The AI model did not answer in time.')).toBeInTheDocument()
  })
  it('sends bounded history, never a role, and blocks a second question while busy', async () => {
    const f = vi.fn(async () => json(200, answer({ text: 'x'.repeat(3000) })))
    vi.stubGlobal('fetch', f)
    for (let i = 0; i < 7; i++) await useCopilot.getState().ask(`q${i}`)
    const last = bodies(f).at(-1)
    expect(last.history).toHaveLength(8)
    expect(last.history[1].text).toHaveLength(1500)
    expect(Object.keys(last).sort()).toEqual(['context', 'history', 'message'])
    await Promise.all([useCopilot.getState().ask('one'), useCopilot.getState().ask('two')])
    expect(bodies(f).slice(7).map((b) => b.message)).toEqual(['one'])
  })
  it('starts nothing before the confirmation and then calls only the confirm endpoint', async () => {
    const act_ = { action_id: 'ACT-0123456789abcdef', kind: 'start_optimization' as const, title: 'Calculate a relief plan', details: [{ label: 'Strategy', value: 'Balanced' }], effect: 'Reserves nothing.', expires_at: '' }
    const f = vi.fn(async (u: string) => u.endsWith('/chat') ? json(200, answer({ actions: [act_] })) : u.endsWith('/confirm') ? json(202, { items: [{ job_id: 'JOB-1' }], count: 1 }) : json(200, { items: [], count: 0 }))
    vi.stubGlobal('fetch', f)
    show()
    await act(() => useCopilot.getState().ask('make a plan'))
    const sent = () => f.mock.calls.map((c) => c[0]).filter((u) => u.includes('/confirm'))
    await userEvent.click(screen.getByRole('button', { name: 'Review and start' }))
    expect(screen.getByText('Reserves nothing.')).toBeInTheDocument()
    expect(sent()).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Start calculation' }))
    await waitFor(() => expect(screen.getByText('Confirmed by you')).toBeInTheDocument())
    expect(sent()).toHaveLength(1)
    expect(sent()[0]).toContain('/copilot/actions/ACT-0123456789abcdef/confirm')
  })
  it('offers a retry after an error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(json(200, answer())))
    show()
    await act(() => useCopilot.getState().ask('q'))
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Blankets are short.')).toBeInTheDocument()
  })
  it('forgets the conversation when the account changes, even for a late answer', async () => {
    let release: (r: Response) => void = () => {}
    const f = vi.fn(() => new Promise<Response>((r) => { release = r }))
    vi.stubGlobal('fetch', f)
    const p = useCopilot.getState().ask('secret')
    await waitFor(() => expect(f).toHaveBeenCalled())
    act(() => useSession.getState().signOut())
    release(json(200, answer()))
    await p
    expect(useCopilot.getState()).toMatchObject({ items: [], busy: false, open: false })
  })
})
