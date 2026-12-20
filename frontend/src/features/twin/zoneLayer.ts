import { useMemo } from 'react'
import { useOverview, usePlanLayer, useVulnerabilityMap } from '@/api/hooks'
import { classes, classLabels, RAMP, step } from '@/components/maps/style'
import type { Pin, Tip } from '@/components/maps/layers'
import type { MapLayer } from '@/store/ui'
import type { Goods, Horizon, Overview, Plan } from '@/types/api'
import { GOODS, items, num, pct, RESOURCE, words, zoneName } from '@/utils/format'

export const LAYERS: Record<MapLayer, { name: string; about: string }> = {
  vulnerability: { name: 'Vulnerability', about: 'Relative planning priority, 0 to 100. Not a measure of people in danger.' },
  demand: { name: 'Estimated demand', about: 'Forecast need over the chosen period.' },
  shortage: { name: 'Shortage', about: 'Forecast need that centres within 5 km cannot meet before any plan. Reserved stock is not counted.' },
  supply: { name: 'Coverage by nearby stock', about: 'Share of forecast need that centres within 5 km can meet.' },
  before: { name: 'Coverage before the plan', about: 'Share of planned need that nearby stock can meet without transport planning.' },
  plan: { name: 'Coverage with the plan', about: 'Share of need met if the selected plan is carried out in full.' },
}
/** Finer than the risk bands, so differences inside one band stay visible. */
const VULN = [35, 40, 45, 50]
const COVER = [0.2, 0.4, 0.6, 0.8]
const COVER_TEXT = ['< 20%', '20–40%', '40–60%', '60–80%', '≥ 80%']

/** Joins the zone outlines with the chosen value. All values come from the API; nothing is computed here but the join. */
export function useZoneLayer(layer: MapLayer, resource: Goods, horizon: Horizon, plan?: Plan | null) {
  const zones = useVulnerabilityMap()
  const ov = useOverview(horizon)
  const planned = layer === 'plan' || layer === 'before'
  const cover = usePlanLayer(planned ? plan?.plan_id : null, 'optimized_coverage')
  return useMemo(() => {
    const geo = zones.data?.geojson
    if (!geo) return null
    const byZone = new Map(ov.data?.zones.map((z) => [z.zone_id, z]))
    const covered = new Map(cover.data?.features.map((f) => [String(f.properties?.zone_id), f.properties!]))
    const value = (id: string, vuln: number): number | null => {
      const r = byZone.get(id)?.resources[resource]
      if (layer === 'vulnerability') return vuln
      if (layer === 'demand') return r?.demand_central ?? null
      if (layer === 'shortage') return r?.unmet_demand ?? null
      if (layer === 'supply') return r ? r.coverage_pct / 100 : null
      const p = covered.get(id)
      if (!p || !p[`${resource}_need`]) return null // nothing planned here is not the same as fully covered
      return Number(p[`${resource}_coverage_${layer === 'plan' ? 'after' : 'before'}`])
    }
    const features = geo.features.map((f) => ({ ...f, properties: { ...f.properties, value: value(String(f.properties?.zone_id), Number(f.properties?.vulnerability_score)) } }))
    const vals = features.map((f) => f.properties.value).filter((v): v is number => v != null)
    const amounts = classes(vals)
    const v = ['get', 'value'] as unknown as Parameters<typeof step>[0]
    const scale = layer === 'vulnerability' ? { color: step(v, VULN, RAMP.warm), ramp: RAMP.warm, stops: ['< 35', '35–40', '40–45', '45–50', '≥ 50'], unit: undefined, note: 'Moderate 25 to 50, high 50 to 75, critical from 75.' }
      : layer === 'demand' || layer === 'shortage' ? { color: step(v, amounts, layer === 'demand' ? RAMP.blue : RAMP.warm), ramp: layer === 'demand' ? RAMP.blue : RAMP.warm, stops: classLabels(amounts, num), unit: RESOURCE[resource].short }
        : { color: step(v, COVER, RAMP.teal), ramp: RAMP.teal, stops: COVER_TEXT, unit: RESOURCE[resource].short, note: planned ? 'Grey: no need in this plan.' : undefined }
    const tip = (id: string): Tip | null => {
      const f = features.find((x) => (x.properties as Record<string, unknown>).zone_id === id)
      if (!f) return null
      const p = f.properties as Record<string, unknown> & { value: number | null }
      const main = p.value == null ? (planned ? 'No need in this plan' : 'No value') : layer === 'vulnerability' ? `Vulnerability ${Number(p.value).toFixed(0)}, ${words(String(p.risk_category)).toLowerCase()}` : layer === 'demand' ? `About ${num(p.value)} ${RESOURCE[resource].short} needed in ${horizon} h` : layer === 'shortage' ? `${num(p.value)} ${RESOURCE[resource].short} short in ${horizon} h` : `${pct(p.value)} of ${RESOURCE[resource].short} need covered`
      return { title: `${id} · ${zoneName(String(p.zone_name))}`, lines: [main, ...(layer === 'vulnerability' ? [] : [`Vulnerability ${Number(p.vulnerability_score).toFixed(0)}`])] }
    }
    return { fill: { data: { type: 'FeatureCollection' as const, features }, color: scale.color, tip }, legend: { title: LAYERS[layer].name, ramp: scale.ramp, stops: scale.stops, unit: scale.unit, note: 'note' in scale ? scale.note : undefined }, loading: planned && cover.isPending }
  }, [zones.data, ov.data, cover.data, cover.isPending, layer, resource, horizon, planned])
}

export function sitePins(ov: Overview | undefined, show: { centres: boolean; shelters: boolean }, resource: Goods, values = false): Pin[] {
  if (!ov) return []
  return [
    ...(show.centres ? ov.centres.map((c): Pin => ({ id: c.centre_id, lng: c.longitude, lat: c.latitude, kind: 'centre', label: values ? num(c.inventory[resource].available) : undefined, tip: { title: c.centre_name, lines: [`Available: ${items(Object.fromEntries(GOODS.map((g) => [g, c.inventory[g].available])))}`, `Reserved: ${items(Object.fromEntries(GOODS.map((g) => [g, c.inventory[g].reserved])))}`] } })) : []),
    ...(show.shelters ? ov.shelters.map((s): Pin => ({ id: s.shelter_id, lng: s.longitude, lat: s.latitude, kind: 'shelter', label: values ? `${s.free_beds} free` : undefined, tip: { title: s.shelter_name, lines: [`${s.current_occupancy} of ${s.capacity_beds} beds used`, `Open requests: ${items(s.outstanding)}`] } })) : []),
  ]
}
