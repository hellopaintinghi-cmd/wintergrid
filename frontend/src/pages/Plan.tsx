import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { usePlan, usePlanLayer, useWrite } from '@/api/hooks'
import { Routes } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { btn, Button, Data, Dialog, Empty, LoadStatus, Metric, Notice, PageHeader, Panel, PlanStatus, Provenance, Segmented, Select, Table } from '@/components/ui'
import { BeforeAfter, CompareTable } from '@/features/planning/Compare'
import { AskButton } from '@/features/copilot/AskButton'
import { Reject } from '@/features/planning/Reject'
import { isLive, planTitle } from '@/features/planning/usePlanChoice'
import { useUi } from '@/store/ui'
import type { PlanDetail, RouteProps } from '@/types/api'
import { dec, GOODS, items, num, pct, place, RESOURCE, stamp, STRATEGY, words } from '@/utils/format'

function Approve({ plan, open, close }: { plan: PlanDetail; open: boolean; close: () => void }) {
  const [ack, setAck] = useState(false)
  const w = useWrite({ quiet: true, done: 'The plan is approved. Stock is reserved and volunteers can claim loads.', onDone: close })
  const s = plan.summary
  return (
    <Dialog open={open} onClose={close} title={plan.hypothetical ? 'Approve a plan made from a simulation?' : 'Approve this plan?'}
      footer={<><Button variant="secondary" onClick={close}>Not now</Button><Button busy={w.isPending} disabled={plan.hypothetical && !ack} onClick={() => w.mutate({ path: `/plans/${plan.plan_id}/approve`, body: { acknowledge_hypothetical: ack } })}>Approve and reserve stock</Button></>}>
      <p className="text-sm">This reserves the stock below in {new Set(plan.assignments.map((a) => a.centre_id)).size} centres and opens {num(s.assignments)} loads for volunteers.</p>
      <dl className="my-3 grid grid-cols-3 gap-3">{GOODS.map((g) => <Metric key={g} label={RESOURCE[g].name} value={num(s.allocated_by_resource[g])} />)}</dl>
      {s.total_unmet > 0 && <Notice tone="warn">{num(s.total_unmet)} items of need stay uncovered, because stock or capacity is not enough.</Notice>}
      {plan.stale_reasons.length > 0 && <Notice tone="warn" title="Something changed since this plan was made">{plan.stale_reasons.join(' ')}</Notice>}
      {plan.hypothetical && <label className="my-2 flex items-start gap-2.5 rounded-lg bg-lavender px-3.5 py-3 text-sm"><input type="checkbox" className="mt-0.5 size-4 accent-action" checked={ack} onChange={(e) => setAck(e.target.checked)} /><span>I understand that this plan is based on a simulation and that approving it reserves <strong>real</strong> stock in this system.</span></label>}
      {w.error && <Notice tone="bad" title={w.error.code === 'PLAN_STALE' ? 'This plan is out of date. Nothing was reserved.' : 'The plan was not approved'}>{w.error.message}{w.error.reasons.length > 0 && <ul className="mt-1 list-disc pl-4">{w.error.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}</Notice>}
    </Dialog>
  )
}
export default function PlanPage() {
  const { planId } = useParams()
  const q = usePlan(planId)
  const [dialog, setDialog] = useState<'approve' | 'reject' | null>(null)
  const [driver, setDriver] = useState('')
  const [all, setAll] = useState(false)
  const { resource, set } = useUi()
  const routes = usePlanLayer(planId, 'route_network')
  const props = useMemo(() => (routes.data?.features ?? []).map((f) => f.properties as unknown as RouteProps), [routes.data])
  const drivers = [...new Set(props.map((p) => p.volunteer_id))].sort()
  return (
    <Data query={q} rows={8}>
      {(p) => {
        const s = p.summary
        const loads = p.assignments.filter((a) => !driver || a.volunteer_id === driver)
        const wait = p.status === 'pending_approval'
        return (
          <>
            <PageHeader title={planTitle(p)} text={<span className="flex flex-wrap items-center gap-x-4 gap-y-1"><PlanStatus status={p.status} /><span>{STRATEGY[p.strategy]?.name ?? p.strategy}, {p.horizon_hours} hours, made {stamp(p.created_at)}</span></span>}>
              {p.kind === 'optimization' && <AskButton question="Summarise this plan and what to check before approval" context={{ page: 'plans', plan_id: p.plan_id }}>Summarise this plan</AskButton>}
              <Link to={`/app/digital-twin?plan=${p.plan_id}`} className={btn('secondary')}>Show on map</Link>
              {wait && p.kind === 'optimization' && <><Button variant="secondary" onClick={() => setDialog('reject')}>Reject</Button><Button onClick={() => setDialog('approve')}>Review and approve</Button></>}
              {wait && p.kind === 'reallocation' && <Link className={btn()} to={`/app/reallocation?id=${p.plan_id}`}>Review the change</Link>}
            </PageHeader>
            <Approve plan={p} open={dialog === 'approve'} close={() => setDialog(null)} />
            <Reject path={`/plans/${p.plan_id}/reject`} open={dialog === 'reject'} close={() => setDialog(null)} />
            <div className="space-y-5">
              {p.hypothetical ? <Provenance kind="simulation">Made for a hypothetical situation{p.scenario?.temperature_delta_c ? ` (${p.scenario.temperature_delta_c} °C)` : ''}. Nothing is reserved{wait ? '' : ' unless it was approved'}.</Provenance> : isLive(p) ? <Provenance kind="approved">Stock is reserved. Deliveries count only after they are confirmed.</Provenance> : <Provenance kind="proposal">Nothing is reserved until a coordinator approves.</Provenance>}
              {p.status === 'reserving' && <Notice>Stock is being reserved centre by centre. This page updates by itself.</Notice>}
              {p.status === 'failed' && <Notice tone="bad" title="This plan could not be reserved">{p.failure ?? 'Another reservation was faster.'} All its stock was released. Create a new plan.</Notice>}
              {wait && p.stale_reasons.length > 0 && <Notice tone="warn" title="This plan is out of date and cannot be approved">{p.stale_reasons.join(' ')} <Link className="font-semibold underline" to="/app/optimization">Create a new plan</Link></Notice>}
              {p.warnings?.map((w) => <Notice key={w} tone="warn">{w}</Notice>)}
              <Panel>
                <dl className="grid grid-cols-2 gap-5 sm:grid-cols-3 lg:grid-cols-6">
                  <Metric label="Planned need met" value={pct(s.coverage, 1)} note={`${num(s.total_delivered)} of ${num(s.total_need)} items`} />
                  <Metric label="Worst-served zone" value={pct(s.min_zone_coverage, 1)} /><Metric label="Critical gaps" value={num(s.critical_zone_resource_pairs)} tone={s.critical_zone_resource_pairs ? 'bad' : 'ok'} note="zone and item pairs" />
                  <Metric label="Distance" value={num(s.road_km)} unit="km" note={`${s.routes} routes`} /><Metric label="Volunteers" value={num(s.volunteers_used)} note={`${dec(s.duty_hours)} hours`} />
                  <Metric label="Solver result" value={<span className="text-base">{p.solver_status === 'optimal' ? 'Optimal' : 'Good, not proven best'}</span>} note={p.solver_status === 'optimal' ? 'for the amounts; routes are heuristic' : 'the time limit was reached'} />
                </dl>
              </Panel>
              <Panel title="Compared with simple methods" aside="Calculated with the same stock"><CompareTable plan={p} /></Panel>
              <Panel title="Who is reached" aside={<Segmented small label="Item" value={resource} onChange={(r) => set({ resource: r })} options={GOODS.map((g) => ({ value: g, label: RESOURCE[g].name }))} />}><BeforeAfter plan={p} /></Panel>
              <Panel flush title="Routes and loads" aside={<div className="w-52"><Select aria-label="Volunteer" value={driver} onChange={(e) => setDriver(e.target.value)}><option value="">All {drivers.length} volunteers</option>{drivers.map((d) => <option key={d}>{d}</option>)}</Select></div>}>
                <MapCanvas label="Planned routes" className="h-[340px]">{routes.data && <Routes data={routes.data} hot={driver || null} dashed={!isLive(p)} onSelect={setDriver} />}</MapCanvas>
                <Table label="Loads" rows={all || driver ? loads : loads.slice(0, 8)} id={(a) => a.assignment_id} columns={[
                  { head: 'Load', cell: (a) => <span className="font-semibold">{a.shipment_id}</span> }, { head: 'From', cell: (a) => place(a.centre_id) }, { head: 'To', cell: (a) => <>{place(a.destination_id)} <span className="text-slate">{a.zone_id}</span></> },
                  { head: 'Items', cell: (a) => items(a.items) }, { head: 'Planned', hide: true, cell: (a) => `Day ${a.day}, ${a.pickup_time.slice(3)} to ${a.delivery_time.slice(3)}` }, { head: 'Volunteer', hide: true, cell: (a) => a.volunteer_id },
                  { head: 'Status', cell: (a) => (a.live_status ? <LoadStatus status={a.live_status} /> : 'Proposed') },
                ]} />
                {!driver && loads.length > 8 && <div className="px-4 pt-2 sm:px-5"><Button variant="ghost" onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${loads.length} loads`}</Button></div>}
              </Panel>
              <Panel flush title="Need that stays uncovered" aside={`${num(s.total_unmet)} items`}>
                {p.unmet.length === 0 ? <Empty title="All planned need is covered" /> : <Table label="Uncovered need" rows={[...p.unmet].sort((a, b) => b.unmet - a.unmet).slice(0, 12)} id={(u) => `${u.zone_id}${u.destination_id ?? ''}${u.resource}`} columns={[{ head: 'Zone', cell: (u) => <Link className="font-semibold hover:underline" to={`/app/digital-twin?zone=${u.zone_id}&plan=${p.plan_id}`}>{u.zone_id}</Link> }, { head: 'Item', cell: (u) => RESOURCE[u.resource].name }, { head: 'Missing', right: true, cell: (u) => num(u.unmet) }, { head: 'Reason', hide: true, cell: (u) => (u.reason ? words(u.reason) : '–') }]} />}
              </Panel>
            </div>
          </>
        )
      }}
    </Data>
  )
}
