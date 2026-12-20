import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useOverview, useWrite } from '@/api/hooks'
import { Button, cx, Notice, PageHeader, Panel, Segmented } from '@/components/ui'
import { JobList } from '@/features/planning/JobList'
import { useUi } from '@/store/ui'
import type { Horizon, Job, OptimizationIn } from '@/types/api'
import { dec, num, RESOURCE, GOODS, signed, STRATEGY } from '@/utils/format'

type Strategy = NonNullable<OptimizationIn['strategy']>
const Radio = ({ name, checked, onChange, title, children }: { name: string; checked: boolean; onChange: () => void; title: string; children: React.ReactNode }) => (
  <label className={cx('flex cursor-pointer gap-3 rounded-xl border p-3.5 text-sm transition-colors has-focus-visible:outline-2 has-focus-visible:outline-action', checked ? 'border-action bg-ice/50' : 'border-line hover:border-action/40')}>
    <input type="radio" name={name} checked={checked} onChange={onChange} className="mt-0.5 size-4 shrink-0 accent-action" />
    <span><span className="font-bold">{title}</span><span className="mt-0.5 block text-slate">{children}</span></span>
  </label>
)

export default function Optimization() {
  const [params] = useSearchParams()
  const { scenario, scenarioName } = useUi()
  const [strategy, setStrategy] = useState<Strategy>('balanced')
  const [horizon, setHorizon] = useState<Horizon>(72)
  const [mode, setMode] = useState<'expected' | 'conservative'>('expected')
  const [source, setSource] = useState<NonNullable<OptimizationIn['demand_source']>>('requests_and_forecast')
  const [useSc, setUseSc] = useState(params.get('scenario') === '1' && !!scenario)
  const [compare, setCompare] = useState(true)
  const ov = useOverview(horizon)
  const start = useWrite<Job>({ done: 'The calculation has started. You can leave this page and come back.' })
  const body: Partial<OptimizationIn> = { strategy, horizon, demand_mode: mode, demand_source: source, include_baselines: compare, ...(useSc && scenario ? { scenario: scenario as OptimizationIn['scenario'] } : {}) }

  return (
    <>
      <PageHeader title="Create a plan" text="The solver decides which centre sends what to whom, and with which volunteer. It only proposes. Stock is reserved after you approve." />
      <div className="grid gap-5 xl:grid-cols-[1fr_24rem] xl:items-start">
        <div className="space-y-5">
          <Panel title="What should matter most?">
            <div role="radiogroup" aria-label="Strategy" className="grid gap-2.5 md:grid-cols-2">
              {(Object.keys(STRATEGY) as Strategy[]).map((k) => <Radio key={k} name="strategy" checked={strategy === k} onChange={() => setStrategy(k)} title={STRATEGY[k].name}>{STRATEGY[k].text} <em className="not-italic text-navy">{STRATEGY[k].trade}</em></Radio>)}
            </div>
          </Panel>
          <Panel title="Which need should it cover?">
            <div className="space-y-5 text-sm">
              <div><p className="mb-1.5 font-semibold">Period</p><Segmented label="Period" value={horizon} onChange={setHorizon} options={([24, 48, 72] as Horizon[]).map((h) => ({ value: h, label: `Next ${h} hours` }))} /></div>
              <div><p className="mb-1.5 font-semibold">Demand level</p><Segmented label="Demand level" value={mode} onChange={setMode} options={[{ value: 'expected', label: 'Expected' }, { value: 'conservative', label: 'Cautious' }]} /><p className="mt-1.5 text-slate">{mode === 'expected' ? 'Plans for the most likely need.' : 'Plans for the upper end of the forecast range. Stock runs out sooner, so more zones may get less.'}</p></div>
              <div><p className="mb-1.5 font-semibold">Demand source</p><Segmented label="Demand source" value={source} onChange={setSource} options={[{ value: 'requests_and_forecast', label: 'Requests and forecast' }, { value: 'requests_only', label: 'Shelter requests' }, { value: 'forecast_only', label: 'Forecast' }]} /></div>
              {scenario && (
                <label className="flex items-start gap-2.5 rounded-lg bg-lavender px-3.5 py-3"><input type="checkbox" className="mt-0.5 size-4 accent-action" checked={useSc} onChange={(e) => setUseSc(e.target.checked)} />
                  <span><strong>Plan for the simulation “{scenarioName}”</strong><span className="block">{signed(scenario.temperature_delta_c ?? 0, dec)} °C, stock {num((scenario.inventory_factor ?? 1) * 100)}%. The result is marked as a simulation.</span></span></label>
              )}
              <label className="flex items-start gap-2.5"><input type="checkbox" className="mt-0.5 size-4 accent-action" checked={compare} onChange={(e) => setCompare(e.target.checked)} /><span><strong>Compare with four simple methods</strong><span className="block text-slate">Takes about twice as long and shows whether the optimiser is worth it.</span></span></label>
            </div>
          </Panel>
        </div>
        <div className="space-y-5 xl:sticky xl:top-6">
          <Panel title="Stock used for this plan" aside="Right now">
            <dl className="space-y-1.5 text-sm">{GOODS.map((g) => <div key={g} className="flex justify-between"><dt className="text-slate">{RESOURCE[g].name}</dt><dd className="num font-semibold">{num(ov.data?.centres.reduce((a, c) => a + c.inventory[g].available, 0))}</dd></div>)}</dl>
            <p className="mt-2 text-xs text-slate">Available in {ov.data?.centres.length ?? '–'} centres, without reserved items.</p>
            <Button className="mt-4 w-full" busy={start.isPending} onClick={() => start.mutate({ path: '/optimization/jobs', body })}>Create plan</Button>
            <p className="mt-2 text-xs text-slate">Usually half a minute to two minutes.</p>
            {start.error && <Notice tone="bad">{start.error.message}</Notice>}
          </Panel>
          <Panel flush title="Calculations" aside={<Link to="/app/plans" className="font-semibold text-action-deep hover:underline">All plans</Link>}><JobList /></Panel>
        </div>
      </div>
    </>
  )
}
