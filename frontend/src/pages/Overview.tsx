import { ArrowRight, FlaskConical, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useForecasts, useNotifications, useOverview, usePlanLayer, useVolunteers } from '@/api/hooks'
import { Legend, PinLegend, Pins, Routes, Zones } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { Bars } from '@/components/charts'
import { btn, Data, Empty, Loading, Metric, PageHeader, Panel, RiskLabel, Segmented, Table } from '@/components/ui'
import { planTitle, useCurrentPlan } from '@/features/planning/usePlanChoice'
import { LAYERS, sitePins, useZoneLayer } from '@/features/twin/zoneLayer'
import { useUi, type MapLayer } from '@/store/ui'
import type { Horizon } from '@/types/api'
import { GOODS, RESOURCE, ago, fullDay, num, pct, readable, words, zoneName } from '@/utils/format'

export default function Overview() {
  const { resource, horizon, layer: wanted, set } = useUi()
  const layer: MapLayer = wanted === 'plan' || wanted === 'before' ? 'vulnerability' : wanted
  const ov = useOverview(horizon)
  const fc = useForecasts(false)
  const vols = useVolunteers()
  const notes = useNotifications()
  const { active, waiting } = useCurrentPlan()
  const nav = useNavigate()
  const z = useZoneLayer(layer, resource, horizon)
  const routes = usePlanLayer(active?.plan_id, 'route_network')
  const [roads, setRoads] = useState(true)
  const pins = useMemo(() => sitePins(ov.data, { centres: true, shelters: true }, resource), [ov.data, resource])

  return (
    <>
      <PageHeader title="Command centre" text={fc.data?.meta.issuance_date && `Demonstration day ${fullDay(fc.data.meta.issuance_date)}, Prayagraj. Forecast from synthetic demand and simulated weather.`}>
        <Segmented label="Forecast period" value={horizon} onChange={(h) => set({ horizon: h })} options={([24, 48, 72] as Horizon[]).map((h) => ({ value: h, label: `${h} h` }))} />
        <Link to="/app/simulator" className={btn('secondary')}><FlaskConical className="size-4" aria-hidden />Simulate</Link>
        <Link to="/app/optimization" className={btn()}><Sparkles className="size-4" aria-hidden />Create a plan</Link>
      </PageHeader>
      <Data query={ov} rows={8}>
        {(d) => {
          const days = horizon / 24
          const sum = (r: string) => d.shortage_summary[`${days}d|${r}`]
          const s = sum(resource)
          const high = d.zones.filter((x) => x.risk_category === 'high' || x.risk_category === 'critical')
          const free = d.shelters.reduce((a, x) => a + x.free_beds, 0), beds = d.shelters.reduce((a, x) => a + x.capacity_beds, 0)
          const ready = vols.data?.items.filter((v) => v.status === 'available').length
          const worst = d.zones.flatMap((x) => GOODS.map((g) => ({ ...x, g, r: x.resources[g] }))).filter((x) => x.r.shortage_category.startsWith('critical')).sort((a, b) => b.r.unmet_demand - a.r.unmet_demand)
          const ap = d.active_plans[0]
          const done = ap?.assignments_by_status.delivered ?? 0
          const bars = GOODS.map((g) => ({ name: words(RESOURCE[g].short), need: sum(g).demand_central, stock: sum(g).supply }))
          return (
            <div className="space-y-5">
              <div className="grid gap-5 xl:grid-cols-[1fr_21rem]">
                <section aria-label="City map" className="overflow-hidden rounded-xl border border-line bg-white">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
                    <Segmented small label="Map layer" value={layer} onChange={(l) => set({ layer: l })} options={(['vulnerability', 'demand', 'shortage'] as MapLayer[]).map((l) => ({ value: l, label: LAYERS[l].name }))} />
                    {layer === 'vulnerability' ? <p className="text-xs text-slate">{high.length} of {d.zones.length} zones are high or critical</p> : <Segmented small label="Item" value={resource} onChange={(r) => set({ resource: r })} options={GOODS.map((g) => ({ value: g, label: RESOURCE[g].name }))} />}
                  </div>
                  <MapCanvas label="Map of demonstration zones in Prayagraj" className="h-[420px] lg:h-[540px]">
                    {z && <Zones {...z.fill} onSelect={(id) => nav(`/app/digital-twin?zone=${id}`)} />}
                    {roads && routes.data && <Routes data={routes.data} />}
                    <Pins pins={pins} />
                  </MapCanvas>
                  <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 px-4 py-3">
                    {z && <div className="w-full max-w-md"><Legend {...z.legend} /></div>}
                    <div className="space-y-1.5"><PinLegend />{active && <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={roads} onChange={(e) => setRoads(e.target.checked)} />Routes of the approved plan</label>}</div>
                  </div>
                </section>

                <div className="flex flex-col gap-5">
                  <Panel title={`${RESOURCE[resource].name}, next ${horizon} hours`} aside="Forecast">
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-4">
                      <Metric label="Expected need" value={num(s.demand_central)} note={resource === 'food_packages' ? 'packages in total' : 'in total'} />
                      <Metric label="In stock" value={num(s.supply)} note="all centres" />
                      <Metric label="Not reachable nearby" value={num(s.unmet)} tone={s.unmet > 0 ? 'bad' : 'ok'} note={ap ? 'reserved stock not counted' : 'without a plan'} />
                      <Metric label="Critical zones" value={s.zones_critical} tone={s.zones_critical > 0 ? 'bad' : 'ok'} note={`of ${d.zones.length}`} />
                    </dl>
                    <div className="mt-4 flex flex-wrap gap-1.5">{GOODS.map((g) => <button key={g} type="button" aria-pressed={g === resource} onClick={() => set({ resource: g })} className={`min-h-8 rounded-lg px-2.5 text-xs font-semibold ${g === resource ? 'bg-ice text-action-deep' : 'text-slate hover:bg-frost'}`}>{RESOURCE[g].name}</button>)}</div>
                  </Panel>
                  <Panel title="Needs your decision" className="flex-1">
                    {waiting.length === 0 ? <p className="text-sm text-slate">No plan is waiting for approval.</p> : (
                      <ul className="-mx-2 space-y-0.5">
                        {waiting.slice(0, 4).map((p) => (
                          <li key={p.plan_id}><Link to={p.kind === 'reallocation' ? `/app/reallocation?id=${p.plan_id}` : `/app/plans/${p.plan_id}`} className="flex items-center justify-between gap-2 rounded-lg px-2 py-2 hover:bg-frost">
                            <span className="min-w-0"><span className="block text-sm font-semibold">{planTitle(p)}</span><span className="block text-xs text-slate">{p.hypothetical ? 'Simulation' : 'Proposal'}, {ago(p.created_at)}</span></span><ArrowRight className="size-4 shrink-0 text-slate" aria-hidden />
                          </Link></li>
                        ))}
                      </ul>
                    )}
                  </Panel>
                  <Panel title="Available to help">
                    <dl className="grid grid-cols-2 gap-4"><Metric label="Free shelter beds" value={num(free)} note={`of ${num(beds)}`} /><Metric label="Volunteers" value={num(ready)} note={vols.data && `of ${vols.data.count} registered`} /></dl>
                  </Panel>
                </div>
              </div>

              <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-3">
                <Panel title="Deliveries under way" aside={ap && <Link className="font-semibold text-action-deep hover:underline" to={`/app/plans/${ap.plan_id}`}>Open plan</Link>}>
                  {!ap ? <Empty title="No approved plan yet">Deliveries appear here after a plan is approved.</Empty> : (
                    <>
                      <p className="num text-2xl font-bold">{done} <span className="text-base font-semibold text-slate">of {ap.total_assignments} loads delivered</span></p>
                      <div className="mt-2 h-2.5 rounded-sm bg-ice" role="img" aria-label={`${pct(done / Math.max(1, ap.total_assignments))} delivered`}><span className="block h-full rounded-sm bg-teal" style={{ width: pct(done / Math.max(1, ap.total_assignments), 1) }} /></div>
                      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-sm">{(['available', 'claimed', 'pickup_confirmed', 'in_transit', 'cancelled'] as const).map((k) => <div key={k} className="flex justify-between"><dt className="text-slate">{words(k === 'available' ? 'waiting for a volunteer' : k === 'pickup_confirmed' ? 'picked up' : k)}</dt><dd className="num font-semibold">{ap.assignments_by_status[k] ?? 0}</dd></div>)}</dl>
                    </>
                  )}
                </Panel>
                <Panel title={`Need and stock, next ${horizon} hours`}>
                  <Bars label="Expected need compared with stock in all centres" data={bars} x="name" series={[{ key: 'need', name: 'Expected need', color: '#3676CF' }, { key: 'stock', name: 'Stock in all centres', color: '#8fa3ba' }]} height={210} />
                  <p className="mt-1 text-xs text-slate">Enough stock in the city does not mean it is near the people who need it.</p>
                </Panel>
                <Panel title="Recent events" aside={<Link to="/app/notifications" className="font-semibold text-action-deep hover:underline">All</Link>} className="lg:col-span-2 xl:col-span-1">
                  {!notes.data ? <Loading rows={4} /> : notes.data.pages[0].items.length === 0 ? <Empty title="No events yet" /> : (
                    <ul className="space-y-2.5">{notes.data.pages[0].items.slice(0, 5).map((n) => <li key={n.notification_id} className="text-sm"><p className="font-semibold">{n.title} <span className="font-normal text-slate">{ago(n.created_at)}</span></p><p className="line-clamp-2 text-slate">{readable(n.body)}</p></li>)}</ul>
                  )}
                </Panel>
              </div>

              <Panel flush title={ap ? 'Critical shortages outside the approved plan' : 'Critical shortages before any plan'} aside={`${worst.length} in the next ${horizon} hours`}>
                {ap && <p className="px-4 pb-2 text-sm text-slate sm:px-5">Stock reserved for the approved plan is not counted here, so these figures are higher than what will really be missing. The plan shows the coverage it reaches.</p>}
                {worst.length === 0 ? <Empty title="No critical shortage is expected" /> : (
                  <Table label="Critical shortages" rows={worst.slice(0, 8)} id={(r) => r.zone_id + r.g} onRow={(r) => nav(`/app/digital-twin?zone=${r.zone_id}`)} columns={[
                    { head: 'Zone', cell: (r) => <Link to={`/app/digital-twin?zone=${r.zone_id}`} className="font-semibold hover:underline">{zoneName(r.zone_name)} <span className="font-normal text-slate">{r.zone_id}</span></Link> },
                    { head: 'Item', cell: (r) => RESOURCE[r.g].name },
                    { head: 'Needed', right: true, cell: (r) => num(r.r.demand_central) },
                    { head: 'Nearby', right: true, hide: true, cell: (r) => num(r.r.accessible_supply) },
                    { head: 'Short', right: true, cell: (r) => <strong>{num(r.r.unmet_demand)}</strong> },
                    { head: 'Vulnerability', hide: true, cell: (r) => <RiskLabel risk={r.risk_category} /> },
                  ]} />
                )}
              </Panel>
            </div>
          )
        }}
      </Data>
    </>
  )
}
