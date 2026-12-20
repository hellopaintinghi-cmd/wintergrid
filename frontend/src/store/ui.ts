import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
import type { Goods, Horizon, ScenarioIn } from '@/types/api'

export type MapLayer = 'vulnerability' | 'demand' | 'shortage' | 'supply' | 'plan' | 'before'
interface Ui {
  resource: Goods; horizon: Horizon; layer: MapLayer; scenario: Partial<ScenarioIn> | null; scenarioName: string | null
  guide: { on: boolean; step: number }
  set: (p: Partial<Omit<Ui, 'set'>>) => void
}
/** View preferences and the demo position only. Server data stays in React Query. */
export const useUi = create<Ui>()(
  persist(
    (set) => ({ resource: 'blankets', horizon: 72, layer: 'vulnerability', scenario: null, scenarioName: null, guide: { on: false, step: 0 }, set }),
    { name: 'wintergrid.ui', storage: createJSONStorage(() => sessionStorage) },
  ),
)

interface Toast { id: number; tone: 'ok' | 'error' | 'info'; text: string }
export const useToasts = create<{ list: Toast[]; push: (tone: Toast['tone'], text: string) => void; drop: (id: number) => void }>((set) => ({
  list: [],
  push: (tone, text) => {
    const id = Date.now() + Math.random()
    set((s) => ({ list: [...s.list.slice(-2), { id, tone, text }] }))
    setTimeout(() => set((s) => ({ list: s.list.filter((t) => t.id !== id) })), tone === 'error' ? 9000 : 5000)
  },
  drop: (id) => set((s) => ({ list: s.list.filter((t) => t.id !== id) })),
}))
