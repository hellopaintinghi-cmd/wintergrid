import { create } from 'zustand'
import { api, ApiError } from '@/api/client'
import { onSessionChange } from '@/auth/session'
import type { CopilotAnswer, CopilotContext } from '@/types/api'

export interface Exchange { id: number; question: string; context: CopilotContext; answer?: CopilotAnswer; error?: ApiError }
interface State {
  open: boolean; items: Exchange[]; busy: boolean
  setOpen: (open: boolean) => void
  /** Sends one question. `open` also shows the side panel, for buttons on other pages. */
  ask: (question: string, context?: CopilotContext, open?: boolean) => Promise<void>
  retry: (id: number) => Promise<void>
  reset: () => void
}
let running: AbortController | null = null
let next = 1
const KEEP = 20

/** The conversation lives in memory only and is deleted when the account changes or the page is reloaded. */
export const useCopilot = create<State>()((set, get) => {
  const send = async (x: Exchange) => {
    running?.abort()
    const c = (running = new AbortController())
    const before = get().items.filter((i) => i.id < x.id && i.answer).slice(-4)
    const history = before.flatMap((i) => [{ role: 'user' as const, text: i.question }, { role: 'assistant' as const, text: i.answer!.text.slice(0, 1500) }])
    const done = (p: Partial<Exchange>) => { if (running === c) set((s) => ({ busy: false, items: s.items.map((i) => (i.id === x.id ? { ...i, ...p } : i)) })) }
    try {
      done({ answer: await api<CopilotAnswer>('/copilot/chat', { method: 'POST', body: { message: x.question, history, context: x.context }, signal: c.signal }) })
    } catch (e) {
      done({ error: e instanceof ApiError ? e : new ApiError(0, 'NETWORK', 'The answer could not be loaded.') })
    }
  }
  return {
    open: false, items: [], busy: false,
    setOpen: (open) => set({ open }),
    ask: async (question, context = {}, open) => {
      const text = question.trim().slice(0, 1000)
      if (!text || get().busy) { if (open) set({ open }); return }
      const x: Exchange = { id: next++, question: text, context }
      set((s) => ({ busy: true, open: open || s.open, items: [...s.items, x].slice(-KEEP) }))
      await send(x)
    },
    retry: async (id) => {
      const x = get().items.find((i) => i.id === id)
      if (!x || get().busy) return
      set((s) => ({ busy: true, items: s.items.map((i) => (i.id === id ? { ...i, error: undefined } : i)) }))
      await send(x)
    },
    reset: () => { running?.abort(); running = null; set({ items: [], busy: false, open: false }) },
  }
})
onSessionChange(() => useCopilot.getState().reset())
