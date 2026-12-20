import { ArrowLeft, ArrowRight, X } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui'
import { useCurrentPlan } from '@/features/planning/usePlanChoice'
import { PRESETS, toScenario } from '@/features/simulator/presets'
import { useUi } from '@/store/ui'
import type { Plan } from '@/types/api'
import { ago, pct } from '@/utils/format'

interface Ctx { waiting: Plan[]; simulated?: Plan; active: Plan | null }
interface Step { title: string; text: (c: Ctx) => string; to: (c: Ctx) => string; before?: () => void }
const severe = PRESETS[2]
const set = (p: Parameters<ReturnType<typeof useUi.getState>['set']>[0]) => useUi.getState().set(p)
const stored = (p?: Plan) => (p ? `This plan was calculated ${ago(p.created_at)} and stored, so you do not have to wait.` : 'No stored plan was found. Start a calculation here, or run scripts/prepare_demo.py.')

const STEPS: Step[] = [
  { title: 'The city before a cold wave', to: () => '/app/overview', before: () => set({ layer: 'vulnerability', resource: 'blankets', horizon: 72 }), text: () => 'Thirty demonstration zones. Darker zones have a higher planning priority. The panel shows the need expected in 72 hours.' },
  { title: 'Why one zone matters', to: () => '/app/digital-twin?zone=Z12', before: () => set({ layer: 'shortage' }), text: () => 'The colour now shows blankets that are missing nearby. The side panel explains the score, the need and the limits of the data.' },
  { title: 'A severe cold wave', to: () => '/app/simulator', before: () => set({ scenario: toScenario(severe.v), scenarioName: severe.name }), text: () => 'The models calculate this now: six degrees colder for five days. Compare the need with the demo day and see where it gets short.' },
  { title: 'A fair plan when there is not enough', to: (c) => (c.simulated ? `/app/plans/${c.simulated.plan_id}` : '/app/optimization?scenario=1'), text: (c) => `${stored(c.simulated)} ${c.simulated ? `It covers ${pct(c.simulated.summary.coverage)} of the need and at least ${pct(c.simulated.summary.min_zone_coverage)} in every zone. Compare it with the simple methods, then scroll to the two maps.` : ''}` },
  { title: 'Approve a plan for today’s need', to: (c) => { const p = c.waiting.find((x) => !x.hypothetical && x.kind === 'optimization') ?? c.active; return p ? `/app/plans/${p.plan_id}` : '/app/optimization' }, text: (c) => (c.active ? 'This plan is already approved. Its stock is reserved and volunteers can claim loads.' : `${stored(c.waiting.find((x) => !x.hypothetical && x.kind === 'optimization'))} Choose “Review and approve”. Only now is stock reserved.`) },
  { title: 'Who drives where', to: (c) => (c.active ? `/app/digital-twin?plan=${c.active.plan_id}` : '/app/digital-twin'), before: () => set({ layer: 'plan' }), text: () => 'Open “Layers” and highlight one volunteer to follow a single trip. Switch between coverage before and with the plan.' },
  { title: 'Two teams, one stock', to: () => '/app/concurrency', text: () => 'Two teams ask for 70 and 50 of 100 blankets at the same moment, on a separate test stock. The server can accept only one.' },
  { title: 'A shelter needs more', to: () => '/app/shelters', text: (c) => (c.active ? 'Change the blanket request of this shelter, for example add 60. WinterGrid starts to look for a better plan by itself.' : 'Approve a plan first (step 5). Then change a request here to start a revision.') },
  { title: 'Review the revision', to: () => '/app/reallocation', text: () => 'The proposal shows what would change and which loads are protected. If no better plan exists, WinterGrid says so. You decide.' },
  { title: 'Ask for an explanation', to: () => '/app/copilot', text: () => 'Choose a question. Every answer shows where its numbers come from, and says whether a language model or fixed rules wrote it. The assistant cannot approve anything.' },
]

export function Guide() {
  const { guide } = useUi()
  const nav = useNavigate()
  const { waiting, active, all } = useCurrentPlan()
  const c: Ctx = { waiting, active, simulated: all.find((p) => p.hypothetical && p.kind === 'optimization' && p.status === 'pending_approval') }
  const s = STEPS[guide.step]
  const go = (i: number) => { STEPS[i].before?.(); set({ guide: { on: true, step: i } }); nav(STEPS[i].to(c)) }
  return (
    <aside aria-label="Guided demo" className="fixed inset-x-3 bottom-3 z-30 mx-auto max-w-2xl rounded-2xl bg-navy p-4 text-white shadow-float sm:p-5 lg:left-60">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1" aria-live="polite"><p className="text-xs font-semibold text-white/75">Guided demo, step {guide.step + 1} of {STEPS.length}</p><p className="mt-0.5 font-bold">{s.title}</p><p className="mt-1 text-sm text-white/85">{s.text(c)}</p></div>
        <button type="button" aria-label="Close guided demo" onClick={() => set({ guide: { on: false, step: guide.step } })} className="-mt-1 -mr-1 grid size-9 shrink-0 place-items-center rounded-lg text-white/80 hover:bg-white/10"><X className="size-5" /></button>
      </div>
      <div className="mt-3 flex items-center gap-2">
        <Button variant="secondary" disabled={guide.step === 0} onClick={() => go(guide.step - 1)}><ArrowLeft className="size-4" aria-hidden />Back</Button>
        <button type="button" onClick={() => go(guide.step)} className="min-h-10 rounded-lg px-3 text-sm font-semibold text-white/90 hover:bg-white/10">Show this step</button>
        {guide.step < STEPS.length - 1 ? <Button className="ml-auto" onClick={() => go(guide.step + 1)}>Next<ArrowRight className="size-4" aria-hidden /></Button> : <Button className="ml-auto" onClick={() => set({ guide: { on: false, step: 0 } })}>Finish</Button>}
      </div>
    </aside>
  )
}
