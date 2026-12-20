import { Check } from 'lucide-react'
import { useComparison, usePlanLayer } from '@/api/hooks'
import { Legend, Zones } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { cx, Data, Notice } from '@/components/ui'
import { AskButton } from '@/features/copilot/AskButton'
import { useZoneLayer } from '@/features/twin/zoneLayer'
import { useUi } from '@/store/ui'
import type { Plan, PlanSummary } from '@/types/api'
import { BASELINE, dec, num, pct, RESOURCE } from '@/utils/format'

const ROWS: { name: string; f: (s: PlanSummary) => string; v: (s: PlanSummary) => number; best: 'max' | 'min' }[] = [
  { name: 'Need met in the city', f: (s) => pct(s.coverage, 1), v: (s) => +s.coverage.toFixed(3), best: 'max' },
  { name: 'Need met in the worst zone', f: (s) => pct(s.min_zone_coverage, 1), v: (s) => +s.min_zone_coverage.toFixed(3), best: 'max' },
  { name: 'Critical gaps', f: (s) => num(s.critical_zone_resource_pairs), v: (s) => s.critical_zone_resource_pairs, best: 'min' },
  { name: 'Items not covered', f: (s) => num(s.total_unmet), v: (s) => s.total_unmet, best: 'min' },
  { name: 'Distance, km', f: (s) => num(s.road_km), v: (s) => Math.round(s.road_km), best: 'min' },
  { name: 'Volunteer hours', f: (s) => dec(s.duty_hours), v: (s) => +s.duty_hours.toFixed(1), best: 'min' },
  { name: 'Volunteers', f: (s) => num(s.volunteers_used), v: (s) => s.volunteers_used, best: 'min' },
]
/** States only what the numbers show, including where a simple method is better. */
export function verdict(sel: PlanSummary, base: Partial<Record<string, PlanSummary>>): string {
  const p = base.proportional
  const behind = Object.entries(base).filter(([, b]) => b && b.min_zone_coverage < sel.min_zone_coverage - 0.05).map(([k]) => BASELINE[k].toLowerCase())
  const t = behind.length ? `The worst-served zone gets clearly more than with ${new Intl.ListFormat('en-GB').format(behind)}.` : 'No simple method leaves a zone clearly worse off than this plan.'
  if (!p) return t
  const d = p.min_zone_coverage - sel.min_zone_coverage
  return `${t} ${Math.abs(d) < 0.005 ? 'Proportional shares reach the same worst-zone result' : d > 0 ? `Proportional shares do better for the worst zone (${pct(p.min_zone_coverage, 1)} against ${pct(sel.min_zone_coverage, 1)})` : `Proportional shares reach ${pct(p.min_zone_coverage, 1)} there`}${p.road_km < sel.road_km ? ` and drive ${num(sel.road_km - p.road_km)} km less.` : ` and drive ${num(p.road_km - sel.road_km)} km more.`}`
}

export function CompareTable({ plan }: { plan: Plan }) {
  const q = useComparison(plan.plan_id)
  return (
    <Data query={q} rows={5}>
      {(d) => {
        const b = Object.entries(d.baselines) as [string, PlanSummary][]
        if (!b.length) return <Notice>This plan was created without the comparison. Create it again with “Compare with four simple methods” to see it.</Notice>
        const cols: [string, PlanSummary][] = [['This plan', d.selected], ...b.map(([k, s]): [string, PlanSummary] => [BASELINE[k] ?? k, s])]
        return (
          <>
            <p className="max-w-[80ch] text-sm">{verdict(d.selected, d.baselines)}</p>
            <div className="mb-2"><AskButton ghost question="Compare the allocation strategies of this plan" context={{ page: 'plans', plan_id: plan.plan_id }}>Compare these strategies</AskButton></div>
            <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Comparison with simple methods">
              <table className="w-full min-w-[640px] text-sm">
                <thead><tr className="border-b border-line text-xs text-slate"><th className="py-2 text-left font-semibold">Same stock, same need</th>{cols.map(([n], i) => <th key={n} scope="col" className={cx('px-3 py-2 text-right font-semibold', i === 0 && 'bg-ice/60 text-navy')}>{n}</th>)}</tr></thead>
                <tbody>{ROWS.map((r) => {
                  const vals = cols.map(([, s]) => r.v(s)), best = Math[r.best](...vals)
                  const tie = vals.every((v) => v === best)
                  return <tr key={r.name} className="border-b border-line/70 last:border-0"><th scope="row" className="py-2.5 pr-3 text-left font-medium">{r.name}</th>{cols.map(([n, s], i) => <td key={n} className={cx('num px-3 text-right', i === 0 && 'bg-ice/60 font-bold')}>{!tie && r.v(s) === best && <Check className="mr-1 inline size-3.5 text-teal-ink" aria-label="Best value" />}{r.f(s)}</td>)}</tr>
                })}</tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate">A tick marks the best value in a row. Fewer kilometres can also mean fewer people reached.</p>
          </>
        )
      }}
    </Data>
  )
}

export function BeforeAfter({ plan }: { plan: Plan }) {
  const { resource, horizon } = useUi()
  const before = useZoneLayer('before', resource, horizon, plan), after = useZoneLayer('plan', resource, horizon, plan)
  const ready = usePlanLayer(plan.plan_id, 'optimized_coverage')
  const diff = (ready.data?.features ?? []).map((f) => Number(f.properties?.[`${resource}_coverage_after`] ?? 0) - Number(f.properties?.[`${resource}_coverage_before`] ?? 0))
  const up = diff.filter((d) => d > 0.005).length, down = diff.filter((d) => d < -0.005).length
  return (
    <Data query={ready} rows={5}>
      {() => (
        <>
          <div className="grid gap-3 md:grid-cols-2">
            {([['Before: only stock within 5 km', before], ['With this plan', after]] as const).map(([t, z]) => (
              <figure key={t}><figcaption className="mb-1.5 text-sm font-semibold">{t}</figcaption><MapCanvas label={t} className="h-[300px] rounded-lg lg:h-[360px]">{z && <Zones {...z.fill} />}</MapCanvas></figure>
            ))}
          </div>
          <p className="mt-3 max-w-[80ch] text-sm">{up} zones get a larger share of their {RESOURCE[resource].name.toLowerCase()} than nearby stock alone could give{down ? `, and ${down} zones get less because their stock is shared with others` : '. No zone gets less'}.</p>
          {after && <div className="mt-3 max-w-md"><Legend {...after.legend} title="Share of need met" /></div>}
        </>
      )}
    </Data>
  )
}
