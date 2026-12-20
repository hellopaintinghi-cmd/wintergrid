import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { usePlans, useProposal, useWrite } from '@/api/hooks'
import { btn, Button, Data, Dialog, Empty, Field, Input, Metric, Notice, PageHeader, Panel, PlanStatus, Table } from '@/components/ui'
import { JobList } from '@/features/planning/JobList'
import { useCurrentPlan } from '@/features/planning/usePlanChoice'
import { AskButton } from '@/features/copilot/AskButton'
import { Reject } from '@/features/planning/Reject'
import type { ChangeLoad, Proposal } from '@/types/api'
import { GOODS, items, num, pct, place, signed, stamp, words } from '@/utils/format'

const COUNT: [keyof Proposal['changes']['counts'], string][] = [['new', 'New loads'], ['modified', 'Changed'], ['cancelled', 'Cancelled'], ['unchanged', 'Unchanged'], ['in_transit_preserved', 'On the road, protected'], ['completed_preserved', 'Delivered, protected']]
const why = (p: Proposal) => p.reason ?? words(p.changes.event?.type ?? 'operational change')

function Loads({ title, rows }: { title: string; rows: ChangeLoad[] }) {
  if (!rows.length) return null
  return (
    <Panel flush title={title} aside={num(rows.length)}>
      <Table label={title} rows={rows.slice(0, 15)} id={(r) => r.shipment_id} columns={[{ head: 'Load', cell: (r) => <span className="font-semibold">{r.shipment_id}</span> }, { head: 'From', cell: (r) => place(r.centre_id) }, { head: 'To', cell: (r) => place(r.destination_id) }, { head: 'Items', cell: (r) => items(r.items) }, { head: 'Volunteer', hide: true, cell: (r) => (r.was && r.was.volunteer_id !== r.volunteer_id ? `${r.was.volunteer_id} → ${r.volunteer_id}` : (r.volunteer_id ?? '–')) }]} />
    </Panel>
  )
}
function Detail({ id }: { id: string }) {
  const q = useProposal(id)
  const [dialog, setDialog] = useState<'approve' | 'reject' | null>(null)
  const ok = useWrite({ quiet: true, done: 'The change is approved. Volunteers who are affected were informed.', onDone: () => setDialog(null) })
  return (
    <Data query={q} rows={7}>
      {(p) => {
        const c = p.changes, wait = p.status === 'pending_approval'
        return (
          <div className="space-y-5">
            <Panel title={why(p)} aside={<PlanStatus status={p.status} />}>
              <p className="max-w-[75ch] text-sm">{c.explanation}</p>
              <p className="mt-1 text-xs text-slate">{c.note}</p>
              {wait && p.stale_reasons.length > 0 && <Notice tone="warn" title="This proposal is out of date">{p.stale_reasons.join(' ')}</Notice>}
              <dl className="mt-4 grid grid-cols-2 gap-5 sm:grid-cols-4">
                <Metric label="Need met before" value={pct(c.parent.coverage, 1)} note="with the plan in use" /><Metric label="Need met after" value={pct(c.selected.coverage, 1)} note={`${signed(c.coverage_change * 100, (n) => n.toFixed(1))} points`} tone={c.coverage_change >= 0 ? 'ok' : 'bad'} />
                <Metric label="Distance" value={signed(c.road_km_change)} unit="km" /><Metric label="Still uncovered" value={num(GOODS.reduce((a, g) => a + (c.remaining_unmet[g] ?? 0), 0))} note={items(c.remaining_unmet)} />
              </dl>
              <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-2 border-t border-line pt-4 text-sm sm:grid-cols-3">{COUNT.map(([k, n]) => <div key={k} className="flex justify-between gap-2"><dt className="text-slate">{n}</dt><dd className="num font-bold">{num(c.counts[k] ?? 0)}</dd></div>)}</dl>
              {c.requires_confirmation.length > 0 && <Notice tone="warn" title="Needs a call to the volunteer first">{c.requires_confirmation.map((r) => `${r.shipment_id}: ${r.reason}`).join(' ')}</Notice>}
              <div className="mt-5 flex flex-wrap gap-2"><AskButton question="Explain this plan change" context={{ page: 'reallocation', plan_id: p.plan_id }}>Explain this change</AskButton>{wait && <><Button onClick={() => setDialog('approve')}>Review and approve</Button><Button variant="secondary" onClick={() => setDialog('reject')}>Reject</Button></>}<Link to={`/app/digital-twin?plan=${p.plan_id}`} className={btn('secondary')}>Show on map</Link></div>
            </Panel>
            <Loads title="New loads" rows={c.new} /><Loads title="Changed loads" rows={c.modified} /><Loads title="Cancelled loads" rows={c.cancelled} />
            <Reject path={`/reallocation/proposals/${id}/reject`} open={dialog === 'reject'} close={() => setDialog(null)} />
            <Dialog open={dialog === 'approve'} onClose={() => setDialog(null)} title="Approve this change?" footer={<><Button variant="secondary" onClick={() => setDialog(null)}>Not now</Button><Button busy={ok.isPending} onClick={() => ok.mutate({ path: `/reallocation/proposals/${id}/approve` })}>Approve the change</Button></>}>
              <p className="text-sm">{num(c.counts.new)} loads are added, {num(c.counts.modified)} change and {num(c.counts.cancelled)} are cancelled. Loads that are delivered or on the road stay as they are.</p>
              {ok.error && <Notice tone="bad" title={ok.error.code === 'PLAN_STALE' ? 'Out of date. Nothing was changed.' : 'Not approved'}>{ok.error.message} {ok.error.reasons.join(' ')}</Notice>}
            </Dialog>
          </div>
        )
      }}
    </Data>
  )
}

export default function Reallocation() {
  const [params, setParams] = useSearchParams()
  const q = usePlans('reallocation')
  const { active } = useCurrentPlan()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const start = useWrite({ done: 'WinterGrid is looking for a better plan.', onDone: () => { setOpen(false); setReason('') } })
  const id = params.get('id') ?? q.data?.items[0]?.plan_id
  return (
    <>
      <PageHeader title="Plan changes" text="When requests, stock or volunteers change, WinterGrid proposes a revision of the approved plan. Loads on the road are protected, and nothing changes without your approval.">
        <Button disabled={!active} title={active ? undefined : 'Needs an approved plan'} onClick={() => setOpen(true)}>Check for a better plan</Button>
      </PageHeader>
      <Dialog open={open} onClose={() => setOpen(false)} title="Check for a better plan" footer={<Button busy={start.isPending} disabled={reason.trim().length < 3} onClick={() => start.mutate({ path: '/reallocation/jobs', body: { trigger: 'operational_refresh', reason: reason.trim() } })}>Start</Button>}>
        <p className="mb-3 text-sm text-slate">Uses the stock, requests and volunteers as they are right now.</p><Field label="Why now?"><Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200} placeholder="New donations arrived at DC03" /></Field>
      </Dialog>
      <div className="grid gap-5 lg:grid-cols-[20rem_1fr] lg:items-start">
        <div className="space-y-5">
          <Panel flush title="Proposals"><Data query={q} rows={3} empty={(d) => d.items.length === 0 && <Empty title="No proposals yet">{active ? 'A proposal appears when a shelter changes its request or a volunteer cancels.' : 'Approve a plan first. Changes are always made to an approved plan.'}</Empty>}>
            {(d) => <ul className="px-2">{d.items.map((p) => <li key={p.plan_id}><button type="button" aria-current={p.plan_id === id} onClick={() => setParams({ id: p.plan_id })} className={`w-full rounded-lg px-3 py-2.5 text-left text-sm ${p.plan_id === id ? 'bg-ice' : 'hover:bg-frost'}`}><span className="line-clamp-2 font-semibold">{p.reason ?? 'Operational change'}</span><span className="mt-0.5 flex justify-between text-xs text-slate">{stamp(p.created_at)}<PlanStatus status={p.status} /></span></button></li>)}</ul>}
          </Data></Panel>
          <Panel flush title="Calculations"><JobList kind="reallocation" limit={4} /></Panel>
        </div>
        {id ? <Detail key={id} id={id} /> : <Panel><Empty title="Nothing to review" /></Panel>}
      </div>
    </>
  )
}
