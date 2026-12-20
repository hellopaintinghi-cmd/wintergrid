import { X } from 'lucide-react'
import { useState } from 'react'
import { useOverview, usePlanLayer, useZone } from '@/api/hooks'
import { Data, Provenance, RiskLabel, ShortageLabel } from '@/components/ui'
import { AskButton } from '@/features/copilot/AskButton'
import type { Dimension, Horizon, Plan } from '@/types/api'
import { GOODS, num, pct, RESOURCE, RESOURCES, words, zoneName } from '@/utils/format'

const DIM: Dimension[] = ['environmental_exposure', 'social_susceptibility', 'infrastructure_accessibility', 'resource_scarcity']
const DIM_NAME: Record<Dimension, string> = { environmental_exposure: 'Cold exposure', social_susceptibility: 'Social vulnerability', infrastructure_accessibility: 'Hard to reach', resource_scarcity: 'Lack of resources' }

export function ZonePanel({ id, horizon, plan, onClose }: { id: string; horizon: Horizon; plan?: Plan | null; onClose?: () => void }) {
  const q = useZone(id)
  const ov = useOverview(horizon)
  const layer = usePlanLayer(plan?.plan_id, 'optimized_coverage')
  const [why, setWhy] = useState(false)
  const now = ov.data?.zones.find((z) => z.zone_id === id)
  const alloc = layer.data?.features.find((f) => f.properties?.zone_id === id)?.properties as Record<string, number> | undefined
  return (
    <section aria-label={`Zone ${id}`} className="flex min-h-0 flex-col">
      <Data query={q} rows={7}>
        {(z) => {
          const v = z.vulnerability
          return (
            <>
              <div className="flex items-start justify-between gap-3 px-4 pt-4">
                <div><h2 className="text-lg font-bold">{zoneName(z.zone_name)}</h2><p className="text-sm text-slate">Demonstration zone {id}</p></div>
                {onClose && <button type="button" onClick={onClose} aria-label="Close zone details" className="-mt-1 -mr-2 grid size-10 shrink-0 place-items-center rounded-lg text-slate hover:bg-frost"><X className="size-5" /></button>}
              </div>
              <div className="space-y-6 overflow-y-auto px-4 pt-4 pb-5 text-sm">
                <div>
                  <div className="flex items-baseline gap-3"><span className="num text-4xl font-extrabold">{v.vulnerability_score.toFixed(0)}</span><RiskLabel risk={v.risk_category} /><span className="text-slate">rank {v.priority_rank} of {v.n_zones}</span></div>
                  <dl className="mt-3 space-y-2">
                    {DIM.map((d) => (
                      <div key={d} className="grid grid-cols-[9rem_1fr_2rem] items-center gap-2">
                        <dt className="text-slate">{DIM_NAME[d]}</dt>
                        <dd className="h-2 rounded-sm bg-ice"><span className="block h-full rounded-sm bg-action" style={{ width: `${v.dimensions[d]}%` }} /></dd>
                        <dd className="num text-right font-semibold">{v.dimensions[d].toFixed(0)}</dd>
                      </div>
                    ))}
                  </dl>
                  <p className="mt-3 text-slate">Main reasons: {v.top_risk_factor_details.map((f) => f.label.toLowerCase()).join(', ')}.</p>
                  <div className="mt-1"><AskButton ghost question="Explain this zone" context={{ page: 'digital-twin', zone_id: id }}>Explain this zone</AskButton></div>
                </div>
                <div>
                  <h3 className="font-bold">Expected need, next {horizon} hours</h3>
                  <table className="mt-1.5 w-full">
                    <thead><tr className="text-xs text-slate"><th className="py-1 text-left font-semibold">Item</th><th className="text-right font-semibold">Need</th><th className="text-right font-semibold">High end</th><th className="text-right font-semibold">Short</th><th className="pl-3 text-left font-semibold">Level</th></tr></thead>
                    <tbody>
                      {RESOURCES.map((r) => {
                        const x = now?.resources[r]
                        return x && <tr key={r} className="border-t border-line/70"><th scope="row" className="py-2 text-left font-medium">{RESOURCE[r].name}</th><td className="num text-right">{num(x.demand_central)}</td><td className="num text-right text-slate">{num(x.demand_upper)}</td><td className="num text-right font-semibold">{num(x.unmet_demand)}</td><td className="pl-3"><ShortageLabel category={x.shortage_category} /></td></tr>
                      })}
                    </tbody>
                  </table>
                  <p className="mt-1.5 text-xs text-slate">High end = upper limit of the likely range. Short = not available within 5 km. Stock reserved for a plan is not counted. Beds show the highest day, not a sum.</p>
                </div>
                {plan && alloc && (
                  <div>
                    <h3 className="font-bold">{plan.status === 'approved' || plan.status === 'completed' ? 'In the approved plan' : 'In the proposed plan'}</h3>
                    <dl className="mt-1.5 space-y-1">{GOODS.map((g) => <div key={g} className="flex justify-between gap-3"><dt className="text-slate">{RESOURCE[g].name}</dt><dd className="num">{alloc[`${g}_need`] ? <>{num(alloc[`${g}_allocated`])} of {num(alloc[`${g}_need`])} <strong>({pct(alloc[`${g}_coverage_after`])})</strong></> : 'no need in this plan'}</dd></div>)}</dl>
                  </div>
                )}
                <div>
                  <h3 className="font-bold">Who lives here</h3>
                  <p className="mt-1 text-slate">About {num(z.demographics.population)} people on {z.demographics.area_km2.toFixed(1)} km², among them {num(z.demographics.elderly_population)} elderly and {num(z.demographics.homeless_population)} homeless people. {z.shelters.length ? `Shelters: ${z.shelters.join(', ')}.` : 'No shelter in this zone.'} Estimated, not census data.</p>
                </div>
                <div>
                  <button type="button" aria-expanded={why} onClick={() => setWhy(!why)} className="font-semibold text-action-deep hover:underline">{why ? 'Hide data limits' : 'How reliable is this?'}</button>
                  {why && <ul className="mt-2 list-disc space-y-1.5 pl-4 text-slate">{v.reliability_warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
                </div>
                <Provenance kind="forecast">{words(z.forecasts[0]?.weather_mode ?? '')} weather, synthetic demand.</Provenance>
              </div>
            </>
          )
        }}
      </Data>
    </section>
  )
}
