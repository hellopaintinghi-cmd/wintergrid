import { Layers, PanelRightClose } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useCommunityPoints, useOverview, usePlanLayer } from '@/api/hooks'
import { Legend, PinLegend, Pins, Routes, Zones, type Pin } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { cx, ErrorState, Notice, PageHeader, PlanStatus, RiskLabel, Segmented, Select, Table } from '@/components/ui'
import { config } from '@/config'
import { isLive, planTitle, useCurrentPlan } from '@/features/planning/usePlanChoice'
import { LAYERS, sitePins, useZoneLayer } from '@/features/twin/zoneLayer'
import { ZonePanel } from '@/features/twin/ZonePanel'
import { useUi, type MapLayer } from '@/store/ui'
import type { Goods, Horizon, RouteProps } from '@/types/api'
import { GOODS, num, pct, RESOURCE, STRATEGY, zoneName } from '@/utils/format'

const Check = ({ on, set, children, disabled }: { on: boolean; set: (v: boolean) => void; children: string; disabled?: boolean }) => (
  <label className={cx('flex min-h-8 items-center gap-2.5 text-sm', disabled && 'text-slate/70')}><input type="checkbox" className="size-4 accent-action" checked={on && !disabled} disabled={disabled} onChange={(e) => set(e.target.checked)} />{children}</label>
)

export default function DigitalTwin() {
  const [params, setParams] = useSearchParams()
  const zone = params.get('zone')
  const { resource, horizon, layer, set } = useUi()
  const { all, current } = useCurrentPlan()
  const choices = all.filter((p) => ['approved', 'pending_approval', 'completed', 'superseded'].includes(p.status)).slice(0, 20)
  const plan = choices.find((p) => p.plan_id === params.get('plan')) ?? current
  const [show, setShow] = useState({ centres: true, shelters: true, community: false, routes: true, values: false })
  const [street, setStreet] = useState(false)
  const [streetFailed, setStreetFailed] = useState(false)
  const [panel, setPanel] = useState(() => matchMedia('(min-width: 1024px)').matches)
  const [driver, setDriver] = useState<string | null>(null)
  const ov = useOverview(horizon)
  const cdp = useCommunityPoints()
  const planned = layer === 'plan' || layer === 'before'
  const z = useZoneLayer(planned && !plan ? 'vulnerability' : layer, resource, horizon, plan)
  const routes = usePlanLayer(show.routes ? plan?.plan_id : null, 'route_network')
  const drivers = useMemo(() => [...new Set(routes.data?.features.map((f) => String(f.properties?.volunteer_id)))].sort(), [routes.data])
  const hot = driver && drivers.includes(driver) ? driver : null
  const hotProps = routes.data?.features.filter((f) => f.properties?.volunteer_id === hot).map((f) => f.properties as unknown as RouteProps)

  const pins = useMemo<Pin[]>(() => [
    ...(show.community ? (cdp.data?.items ?? []).map((c): Pin => ({ id: c.destination_id, lng: c.longitude, lat: c.latitude, kind: 'community', tip: { title: `Community point ${c.zone_id}`, lines: ['Hypothetical hand-out point at the nearest road'] } })) : []),
    ...sitePins(ov.data, show, resource, show.values),
  ], [ov.data, cdp.data, show, resource])

  const param = useCallback((k: string, v: string | null) => setParams((p) => { if (v) p.set(k, v); else p.delete(k); return p }, { replace: true }), [setParams])
  const wanted = params.get('layer')
  useEffect(() => { if (wanted === 'shortage') { set({ layer: 'shortage' }); param('layer', null) } }, [wanted, set, param])
  const pick = useCallback((id: string) => param('zone', id), [param])

  return (
    <div className="lg:-mx-4">
      <div className="lg:px-4"><PageHeader title="Digital twin" text="A live picture of need, stock and planned routes. Select a zone to see why it matters.">
        <Segmented label="Forecast period" value={horizon} onChange={(h) => set({ horizon: h })} options={([24, 48, 72] as Horizon[]).map((h) => ({ value: h, label: `${h} h` }))} />
        <Segmented label="Item" value={resource} onChange={(r) => set({ resource: r })} options={GOODS.map((g) => ({ value: g as Goods, label: RESOURCE[g].name }))} />
      </PageHeader></div>
      {ov.error && !ov.data && <ErrorState error={ov.error} retry={() => void ov.refetch()} />}
      {streetFailed && <Notice tone="warn">The street map is not reachable. The built-in map is shown instead and has all WinterGrid layers.</Notice>}
      <div className="relative overflow-hidden rounded-xl border border-line bg-white lg:flex lg:h-[calc(100dvh-9.5rem)] lg:min-h-[560px]">
        <div className="relative lg:flex-1">
          <MapCanvas padLeft={panel && matchMedia('(min-width: 1024px)').matches ? 250 : 0} key={String(street)} street={street} onStreetFailed={() => { setStreet(false); setStreetFailed(true) }} label="Digital twin map of Prayagraj" className="h-[62dvh] min-h-[380px] lg:absolute lg:inset-0 lg:h-full">
            {z && <Zones {...z.fill} selected={zone} onSelect={pick} opacity={street ? 0.55 : 0.72} />}
            {show.routes && routes.data && <Routes data={routes.data} hot={hot} dashed={!isLive(plan)} onSelect={setDriver} />}
            <Pins pins={pins} />
          </MapCanvas>

          <button type="button" aria-expanded={panel} onClick={() => setPanel(!panel)} className="absolute top-3 left-3 z-10 inline-flex min-h-10 items-center gap-2 rounded-lg bg-white px-3 text-sm font-semibold shadow-float">{panel ? <PanelRightClose className="size-4 rotate-180" aria-hidden /> : <Layers className="size-4" aria-hidden />}Layers</button>
          {panel && (
            <div className="z-10 space-y-4 border-b border-line bg-white p-4 text-sm lg:absolute lg:top-16 lg:left-3 lg:max-h-[calc(100%-5rem)] lg:w-60 lg:overflow-y-auto lg:rounded-xl lg:border-0 lg:shadow-float">
              <fieldset>
                <legend className="mb-1 font-bold">Zone colour</legend>
                {(Object.keys(LAYERS) as MapLayer[]).map((l) => {
                  const off = (l === 'plan' || l === 'before') && !plan
                  return <label key={l} className={cx('flex min-h-8 items-center gap-2.5', off && 'text-slate/70')}><input type="radio" name="layer" className="size-4 accent-action" disabled={off} checked={layer === l} onChange={() => set({ layer: l })} />{LAYERS[l].name}</label>
                })}
                <p className="mt-1.5 text-xs text-slate">{LAYERS[layer].about}</p>
              </fieldset>
              <fieldset>
                <legend className="mb-1 font-bold">On the map</legend>
                <Check on={show.centres} set={(v) => setShow({ ...show, centres: v })}>Donation centres</Check>
                <Check on={show.shelters} set={(v) => setShow({ ...show, shelters: v })}>Shelters</Check>
                <Check on={show.values} set={(v) => setShow({ ...show, values: v })}>Stock and free beds</Check>
                <Check on={show.community} set={(v) => setShow({ ...show, community: v })}>Community points</Check>
                <Check on={show.routes} disabled={!plan} set={(v) => setShow({ ...show, routes: v })}>{isLive(plan) ? 'Active routes' : 'Proposed routes'}</Check>
                {config.basemap !== 'none' && <Check on={street} set={(v) => { setStreetFailed(false); setStreet(v) }}>Street map (online)</Check>}
              </fieldset>
              {choices.length > 0 ? (
                <div className="space-y-2">
                  <label className="block font-bold" htmlFor="twin-plan">Plan</label>
                  <Select id="twin-plan" value={plan?.plan_id} onChange={(e) => { param('plan', e.target.value); setDriver(null) }}>{choices.map((p) => <option key={p.plan_id} value={p.plan_id}>{planTitle(p)}, {p.hypothetical ? 'simulation' : STRATEGY[p.strategy]?.name}</option>)}</Select>
                  {plan && <p className="flex flex-wrap items-center gap-x-3"><PlanStatus status={plan.status} /></p>}
                  {show.routes && drivers.length > 0 && <Select aria-label="Highlight one volunteer" value={hot ?? ''} onChange={(e) => setDriver(e.target.value || null)}><option value="">All {drivers.length} volunteers</option>{drivers.map((d) => <option key={d}>{d}</option>)}</Select>}
                  {hotProps?.map((r) => <p key={r.day} className="text-xs text-slate">Day {r.day}: {r.start.slice(3)} to {r.end.slice(3)}, {Number(r.road_km).toFixed(1)} km, {r.vehicle.replaceAll('_', ' ')}</p>)}
                  <p className="text-xs text-slate">Dashed = proposed, solid = approved. Times are estimates, not live traffic.</p>
                </div>
              ) : <p className="text-xs text-slate">Create a plan to see routes and coverage.</p>}
            </div>
          )}
          {z && <div className={cx('z-10 border-t border-line bg-white p-3 lg:absolute lg:bottom-10 lg:w-[21rem]', panel ? 'lg:left-[16.5rem]' : 'lg:left-3', ' lg:rounded-xl lg:border-0 lg:shadow-float')}><Legend {...z.legend} />{z.loading && <p className="text-xs text-slate">Loading plan values…</p>}<div className="mt-2"><PinLegend /></div></div>}
        </div>

        <aside className="flex min-h-0 flex-col border-line max-lg:border-t lg:w-[23rem] lg:border-l">
          {zone ? <ZonePanel key={zone} id={zone} horizon={horizon} plan={plan} onClose={() => param('zone', null)} /> : (
            <div className="min-h-0 overflow-y-auto">
              <h2 className="px-4 pt-4 text-[0.95rem] font-bold sm:px-5">All zones</h2>
              <p className="px-4 pb-1 text-sm text-slate sm:px-5">{RESOURCE[resource].name}, next {horizon} hours</p>
              {ov.data && <Table label="Zones" rows={[...ov.data.zones].sort((a, b) => b.vulnerability_score - a.vulnerability_score)} id={(r) => r.zone_id} onRow={(r) => pick(r.zone_id)} columns={[
                { head: 'Zone', cell: (r) => <button type="button" className="text-left font-semibold hover:underline" onClick={() => pick(r.zone_id)}>{zoneName(r.zone_name)}<span className="block text-xs font-normal text-slate">{r.zone_id}, {pct(r.resources[resource].coverage_pct / 100)} nearby</span></button> },
                { head: 'Short', right: true, cell: (r) => num(r.resources[resource].unmet_demand) },
                { head: 'Risk', cell: (r) => <RiskLabel risk={r.risk_category} /> },
              ]} />}
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
