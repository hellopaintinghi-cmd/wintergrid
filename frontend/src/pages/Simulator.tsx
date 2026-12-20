import { RotateCcw, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useScenario, useVulnerabilityMap } from '@/api/hooks'
import { Bars } from '@/components/charts'
import { Legend, Zones } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { classes, classLabels, RAMP, step } from '@/components/maps/style'
import { Button, cx, Empty, ErrorState, Loading, Metric, Notice, PageHeader, Panel, Provenance, RiskLabel, Segmented, Table } from '@/components/ui'
import { useUi } from '@/store/ui'
import { AskButton } from '@/features/copilot/AskButton'
import { back, NORMAL, PRESETS, toScenario, type Inputs } from '@/features/simulator/presets'
import { dec, GOODS, num, pct, RESOURCE, RESOURCES, signed, words, zoneName } from '@/utils/format'

function Slider({ label, value, text, min, max, step: st, onChange }: { label: string; value: number; text: string; min: number; max: number; step: number; onChange: (n: number) => void }) {
  return (
    <label className="block text-sm">
      <span className="flex justify-between gap-3"><span className="font-semibold">{label}</span><span className="num font-bold" aria-hidden>{text}</span></span>
      <input type="range" className="mt-1 h-8 w-full accent-action" min={min} max={max} step={st} value={value} aria-valuetext={text} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  )
}

export default function Simulator() {
  const { scenario, scenarioName, resource, set } = useUi()
  const [v, setV] = useState<Inputs>(() => (scenario ? back(scenario) : PRESETS[2].v))
  const q = useScenario(scenario)
  const map = useVulnerabilityMap()
  const nav = useNavigate()
  const same = scenario && JSON.stringify(toScenario(v)) === JSON.stringify(scenario)
  const preset = PRESETS.find((p) => JSON.stringify(p.v) === JSON.stringify(v))
  const run = () => (same ? void q.refetch() : set({ scenario: toScenario(v), scenarioName: preset?.name ?? 'Custom scenario' }))

  const layer = useMemo(() => {
    const geo = map.data?.geojson
    if (!geo || !q.data) return null
    const by = new Map(q.data.forecast.shortages_scenario.filter((s) => s.resource === resource).map((s) => [s.zone_id, s]))
    const stops = classes([...by.values()].map((s) => s.unmet_demand))
    return {
      fill: {
        data: { type: 'FeatureCollection' as const, features: geo.features.map((f) => ({ ...f, properties: { ...f.properties, value: by.get(String(f.properties?.zone_id))?.unmet_demand ?? null } })) },
        color: step(['get', 'value'] as never, stops, RAMP.warm),
        tip: (id: string) => { const s = by.get(id); return s ? { title: id, lines: [`${num(s.unmet_demand)} ${RESOURCE[resource].short} short in the simulation`, `${pct(s.coverage_pct / 100)} available nearby`] } : null },
      },
      legend: { title: 'Shortage in the simulation, 72 h', stops: classLabels(stops, num), ramp: RAMP.warm, unit: RESOURCE[resource].short },
    }
  }, [map.data, q.data, resource])

  return (
    <>
      <PageHeader title="Scenario simulator" text="Change the weather or the stock and see what would happen. Nothing is reserved and no delivery changes.">
        {scenario && <AskButton question="Explain this scenario" context={{ page: 'simulator', scenario: scenario }}>Explain this scenario</AskButton>}
      </PageHeader>
      <div className="grid gap-5 lg:grid-cols-[19rem_1fr] lg:items-start">
        <Panel className="lg:sticky lg:top-6">
          <div role="group" aria-label="Ready-made scenarios" className="space-y-1">
            {PRESETS.map((p) => <button key={p.name} type="button" aria-pressed={preset?.name === p.name} onClick={() => setV(p.v)} className={cx('flex min-h-11 w-full items-center justify-between gap-2 rounded-lg px-3 py-1.5 text-left text-sm', preset?.name === p.name ? 'bg-ice font-bold text-action-deep' : 'font-semibold hover:bg-frost')}>{p.name}<span className="text-right text-xs font-normal text-slate">{p.text}</span></button>)}
          </div>
          <div className="mt-4 space-y-3 border-t border-line pt-4">
            <Slider label="Temperature" text={`${signed(v.t, dec)} °C`} min={-10} max={5} step={0.5} value={v.t} onChange={(t) => setV({ ...v, t })} />
            <Slider label="Duration" text={`${v.days} ${v.days === 1 ? 'day' : 'days'}`} min={1} max={14} step={1} value={v.days} onChange={(days) => setV({ ...v, days })} />
            <Slider label="Wind" text={`${signed(v.wind)} km/h`} min={-10} max={40} step={1} value={v.wind} onChange={(wind) => setV({ ...v, wind })} />
            <Slider label="Stock in centres" text={`${v.stock}%`} min={0} max={200} step={5} value={v.stock} onChange={(stock) => setV({ ...v, stock })} />
            <Slider label="Extra donations per item" text={num(v.extra)} min={0} max={20000} step={500} value={v.extra} onChange={(extra) => setV({ ...v, extra })} />
            <Slider label="Shelter capacity" text={`${v.beds}%`} min={0} max={200} step={5} value={v.beds} onChange={(beds) => setV({ ...v, beds })} />
          </div>
          <div className="mt-4 flex gap-2"><Button className="flex-1" busy={q.isFetching} onClick={run}>Run simulation</Button><Button variant="secondary" aria-label="Reset all values" onClick={() => setV(NORMAL)}><RotateCcw className="size-4" /></Button></div>
          <p className="mt-3 text-xs text-slate">Volunteer numbers cannot be simulated here. A plan always uses the volunteers who are available now.</p>
        </Panel>

        <div className="min-w-0 space-y-5">
          {!scenario ? <Panel><Empty title="Choose a scenario and run it">The forecast and vulnerability models calculate the result on the server. It takes a few seconds.</Empty></Panel>
            : q.isPending ? <Panel title="Calculating"><p className="text-sm text-slate">The forecast model is running with the changed weather.</p><Loading rows={6} /></Panel>
              : q.error && !q.data ? <Panel><ErrorState error={q.error} retry={() => void q.refetch()} /></Panel> : q.data && (() => {
                const f = q.data.forecast.summary, vu = q.data.vulnerability
                const city = (r: string) => f.city_demand[`${r}|72h`]
                const moved = vu.zones.filter((z) => z.category_changed && z.score_change > 0).sort((a, b) => b.score_change - a.score_change)
                return (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <Provenance kind="simulation">{scenarioName}. Hypothetical, compared with the demo day.</Provenance>
                      <Button onClick={() => nav('/app/optimization?scenario=1')}><Sparkles className="size-4" aria-hidden />Plan for this scenario</Button>
                    </div>
                    {!same && <Notice>The inputs changed. Run the simulation again to update the result.</Notice>}
                    <Panel>
                      <dl className="grid grid-cols-2 gap-5 md:grid-cols-4">
                        {RESOURCES.map((r) => <Metric key={r} label={`${RESOURCE[r].name}, day 3`} value={num(city(r).scenario)} note={`${signed(city(r).change_pct)}% against ${num(city(r).baseline)}`} />)}
                      </dl>
                    </Panel>
                    <div className="grid gap-5 xl:grid-cols-2">
                      <Panel title="Need on day 3" aside="Whole city">
                        <Bars label="Baseline and simulated demand" x="name" height={250} data={RESOURCES.map((r) => ({ name: words(RESOURCE[r].short), base: city(r).baseline, sim: city(r).scenario }))} series={[{ key: 'base', name: 'Demo day', color: '#8fa3ba' }, { key: 'sim', name: 'Simulation', color: '#7A62C9' }]} />
                      </Panel>
                      <Panel title="What changes over 72 hours">
                        <dl className="grid grid-cols-2 gap-5">
                          <Metric label="Units short nearby" value={num(f.unmet_central_72h_scenario)} tone={f.unmet_central_72h_scenario > f.unmet_central_72h_baseline ? 'bad' : 'ok'} note={`${num(f.unmet_central_72h_baseline)} without the change, all items`} />
                          <Metric label="Shortage levels that change" value={num(f.shortage_category_changes_72h)} note="of 120 zone and item pairs" />
                          <Metric label="Average vulnerability" value={dec(vu.summary.mean_scenario)} note={`${dec(vu.summary.mean_baseline)} on the demo day`} />
                          <Metric label="High or critical zones" value={(vu.summary.category_counts.high ?? 0) + (vu.summary.category_counts.critical ?? 0)} note={`${vu.summary.zones_changed_category} zones change level`} />
                        </dl>
                      </Panel>
                    </div>
                    <Panel flush title="Where it gets short" aside={<Segmented small label="Item" value={resource} onChange={(r) => set({ resource: r })} options={GOODS.map((g) => ({ value: g, label: RESOURCE[g].name }))} />}>
                      <MapCanvas label="Simulated shortage per zone" className="h-[400px]">{layer && <Zones {...layer.fill} />}</MapCanvas>
                      {layer && <div className="max-w-md px-4 pt-3 pb-1"><Legend {...layer.legend} /></div>}
                    </Panel>
                    <Panel flush title="Zones that become more vulnerable" aside={`${moved.length} zones move up a level`}>
                      {moved.length === 0 ? <Empty title="No zone moves up a level" /> : <Table label="Zones with a higher risk level" rows={moved.slice(0, 10)} id={(r) => r.zone_id} columns={[
                        { head: 'Zone', cell: (r) => <span className="font-semibold">{zoneName(r.zone_name)} <span className="font-normal text-slate">{r.zone_id}</span></span> },
                        { head: 'Before', cell: (r) => <RiskLabel risk={r.baseline_category} /> }, { head: 'Simulation', cell: (r) => <RiskLabel risk={r.scenario_category} /> },
                        { head: 'Score', right: true, cell: (r) => `${r.baseline_score.toFixed(0)} → ${r.scenario_score.toFixed(0)}` },
                      ]} />}
                    </Panel>
                    <p className="max-w-[80ch] text-sm text-slate">{f.explanation} The model learned from synthetic demand, so strong cold waves are less certain than normal days.</p>
                  </>
                )
              })()}
        </div>
      </div>
    </>
  )
}
