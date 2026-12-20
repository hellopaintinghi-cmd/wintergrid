import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useForecastExplanation, useForecasts, useHistory, useOverview } from '@/api/hooks'
import { Bars, DemandChart, TemperatureChart, type DemandPoint } from '@/components/charts'
import { btn, Data, ErrorState, Loading, Metric, Notice, PageHeader, Panel, Provenance, Segmented, Select, ShortageLabel, Table } from '@/components/ui'
import { AskButton } from '@/features/copilot/AskButton'
import type { Horizon, Resource } from '@/types/api'
import { day, fullDay, num, pct, RESOURCE, RESOURCES, words, zoneName } from '@/utils/format'

const GROUP: Record<string, string> = { demographics: 'Who lives there', history: 'Recent demand', weather: 'Weather', vulnerability: 'Vulnerability', calendar: 'Time of season', access: 'Access to relief' }

export default function Forecasts() {
  const [params] = useSearchParams()
  const [resource, setResource] = useState<Resource>(() => RESOURCES.find((r) => r === params.get('resource')) ?? 'blankets')
  const [zone, setZone] = useState(() => params.get('zone') ?? '')
  const [horizon, setHorizon] = useState<Horizon>(24)
  const [live, setLive] = useState(false)
  const fc = useForecasts(live)
  const hist = useHistory(resource, zone || null)
  const ov = useOverview(72)
  const why = useForecastExplanation(zone || null, resource, horizon)
  const R = RESOURCE[resource]
  const beds = resource === 'shelter_beds'

  const { points, rows, peak } = useMemo(() => {
    const rows = (fc.data?.forecasts ?? []).filter((f) => f.resource === resource)
    const days = [...new Set(rows.map((r) => r.target_date))].sort()
    const next = days.map((d) => {
      const r = rows.filter((x) => x.target_date === d && (!zone || x.zone_id === zone))
      // Limits of single zones must not be added up, so the city line has no range.
      return { date: d, v: r.reduce((a, x) => a + x.point, 0), band: zone && r[0] ? ([r[0].lower, r[0].upper] as [number, number]) : undefined }
    })
    const points: DemandPoint[] = [...(live ? [] : (hist.data?.days ?? []).map((h) => ({ label: day(h.date), past: h.demand }))), ...next.map((n) => ({ label: day(n.date), next: n.v, band: n.band }))]
    return { points, rows, peak: next.reduce<(typeof next)[number] | null>((a, b) => (!a || b.v > a.v ? b : a), null) }
  }, [fc.data, hist.data, resource, zone, live])

  const ranking = rows.filter((r) => r.horizon_hours === horizon).sort((a, b) => b.point - a.point)
  const total = ov.data?.shortage_summary[`3d|${resource}`]
  const warned = rows.filter((r) => r.ood_flag || r.warnings.length)
  const ex = why.data?.explanation
  const name = ranking.find((r) => r.zone_id === zone)?.zone_name

  return (
    <>
      <PageHeader title="Forecasts" text="Expected need per day for the next three days, with the reasons and the limits.">
        {!live && <AskButton question={zone ? 'Explain this forecast for this zone' : 'Explain this forecast'} context={{ page: 'forecasts', resource, ...(zone ? { zone_id: zone } : {}) }}>Explain this forecast</AskButton>}
        <Segmented label="Weather source" value={live ? 'live' : 'demo'} onChange={(v) => setLive(v === 'live')} options={[{ value: 'demo', label: 'Demo day' }, { value: 'live', label: 'Live weather' }]} />
      </PageHeader>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Segmented label="Item" value={resource} onChange={setResource} options={RESOURCES.map((r) => ({ value: r, label: RESOURCE[r].name }))} />
        <div className="w-60"><Select aria-label="Zone" value={zone} onChange={(e) => setZone(e.target.value)}><option value="">Whole city</option>{[...new Map((fc.data?.forecasts ?? []).map((f) => [f.zone_id, f.zone_name]))].map(([id, n]) => <option key={id} value={id}>{id} · {zoneName(n)}</option>)}</Select></div>
      </div>
      {fc.error && live ? <ErrorState error={fc.error} retry={() => void fc.refetch()} /> : (
        <Data query={fc} rows={8}>
          {(d) => (
            <div className="space-y-5">
              <Provenance kind="forecast">{live ? `Live weather from ${d.meta.weather?.source ?? 'Open-Meteo'}. There is no recorded demand for today, so this forecast has no recent-demand signal.` : `Issued for the demonstration day ${fullDay(d.meta.issuance_date!)}. Real past weather, simulated weather forecast, synthetic demand.`}</Provenance>
              {warned.length > 0 && <Notice tone="warn" title="Read these forecasts with care">{[...new Set(warned.flatMap((w) => w.warnings))].slice(0, 2).join(' ') || `${warned.length} forecasts are outside the conditions the model was trained on.`}</Notice>}
              <div className="grid gap-5 xl:grid-cols-[1fr_20rem]">
                <Panel title={`${R.name} per day, ${zone ? zoneName(name ?? zone) : 'whole city'}`} aside={beds ? 'Occupied beds each night' : 'New need each day'}>
                  {hist.isPending && !live ? <Loading rows={5} /> : <DemandChart data={points} unit={R.short} />}
                  {!zone && <p className="text-xs text-slate">Choose a zone to see its likely range. Ranges of single zones cannot be added up to a city range.</p>}
                  {!live && hist.data && <><h3 className="mt-5 text-sm font-bold">Daily minimum temperature <span className="font-normal text-slate">(measured, °C)</span></h3><TemperatureChart data={hist.data.days.map((h) => ({ label: day(h.date), t: h.temp_min_c }))} /></>}
                </Panel>
                <div className="space-y-5">
                  <Panel title="Next three days">
                    <dl className="space-y-4">
                      {peak && <Metric label="Highest day" value={num(peak.v)} unit={R.short} note={fullDay(peak.date)} />}
                      {total && !live && <><Metric label={beds ? 'Beds in the city' : 'Stock in all centres'} value={num(total.supply)} note={beds ? 'compared with the highest night' : `against ${num(total.demand_central)} needed over three days`} />
                        <Metric label="Not reachable within 5 km" value={num(total.unmet)} tone={total.unmet > 0 ? 'bad' : 'ok'} note={`${total.zones_critical} critical zones, before any plan`} /></>}
                    </dl>
                  </Panel>
                  <Panel title="Why this forecast">
                    {!zone ? <p className="text-sm text-slate">Choose a zone to see what drives its forecast.</p> : live ? <p className="text-sm text-slate">Reasons are available for the demo day only.</p> : (
                      <Data query={why} rows={3}>{() => ex ? (
                        <>
                          <Bars label="Influence of each group on the forecast" layout="vertical" height={Object.keys(ex.group_contributions).length * 34 + 34} x="name" data={Object.entries(ex.group_contributions).map(([k, v]) => ({ name: GROUP[k] ?? words(k), v }))} series={[{ key: 'v', name: 'Influence', color: '#3676CF' }]} format={(n) => (n > 0 ? '+' : '') + n.toFixed(2)} />
                          <p className="mt-2 text-sm text-slate">Right of zero raises the forecast, left lowers it.</p>
                          <p className="mt-2 text-sm">{ex.explanation}</p>
                        </>
                      ) : null}</Data>
                    )}
                  </Panel>
                </div>
              </div>
              <Panel flush title="Zones by expected need" aside={<Segmented small label="Day" value={horizon} onChange={setHorizon} options={([24, 48, 72] as Horizon[]).map((h) => ({ value: h, label: `${h} h ahead` }))} />}>
                <Table label="Zone ranking" rows={ranking.slice(0, 12)} selected={zone} id={(r) => r.zone_id} onRow={(r) => setZone(r.zone_id)} columns={[
                  { head: 'Zone', cell: (r) => <button type="button" onClick={() => setZone(r.zone_id)} className="text-left font-semibold hover:underline">{zoneName(r.zone_name)} <span className="font-normal text-slate">{r.zone_id}</span></button> },
                  { head: 'Expected', right: true, cell: (r) => <strong>{num(r.point)}</strong> },
                  { head: 'Likely range', right: true, cell: (r) => `${num(r.lower)} to ${num(r.upper)}` },
                  { head: 'Last recorded', right: true, hide: true, cell: (r) => num(r.last_observed) },
                  { head: 'Shortage over 72 h', hide: true, cell: (r) => { const x = ov.data?.zones.find((z) => z.zone_id === r.zone_id)?.resources[resource]; return x && !live ? <span className="flex gap-3"><ShortageLabel category={x.shortage_category} /><span className="text-slate">{pct(x.coverage_pct / 100)} nearby</span></span> : '–' } },
                ]} />
              </Panel>
              <p className="text-sm text-slate">{d.meta.disclaimer}</p>
              <Link to="/app/simulator" className={btn('secondary')}>What if it gets colder?</Link>
            </div>
          )}
        </Data>
      )}
    </>
  )
}
