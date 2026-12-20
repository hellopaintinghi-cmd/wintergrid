import { usePlans } from '@/api/hooks'
import type { Plan } from '@/types/api'

/** The approved plan in use (its latest revision), else the newest proposal. */
export function useCurrentPlan() {
  const a = usePlans('optimization'), b = usePlans('reallocation')
  const all = [...(a.data?.items ?? []), ...(b.data?.items ?? [])].sort((x, y) => y.created_at.localeCompare(x.created_at))
  const active = all.find((p) => p.status === 'approved') ?? null
  const waiting = all.filter((p) => p.status === 'pending_approval')
  return { all, active, waiting, current: active ?? waiting.find((p) => p.kind === 'optimization' && !p.hypothetical) ?? waiting[0] ?? null, ready: !!a.data && !!b.data }
}
export const planTitle = (p: Plan) => `${p.kind === 'reallocation' ? 'Plan change' : 'Plan'} ${p.plan_id.slice(-5).toUpperCase()}`
export const isLive = (p: Plan | null | undefined) => !!p && ['approved', 'completed'].includes(p.status)
