import { useState } from 'react'
import { useAudit } from '@/api/hooks'
import { Button, Data, Empty, Field, Input, PageHeader, Panel, Select, Table } from '@/components/ui'
import { describe, stamp, words } from '@/utils/format'

const ENTITIES = ['centre', 'shelter', 'volunteer', 'reservation', 'assignment', 'plan', 'job', 'forecast']
const today = () => new Date().toISOString().slice(0, 10)
const REFUSED = /reject|refus|fail|wrong|compensat|interrupt/

export default function Audit() {
  const [entity, setEntity] = useState(''), [id, setId] = useState(''), [from, setFrom] = useState(today), [to, setTo] = useState(today)
  const [action, setAction] = useState(''), [outcome, setOutcome] = useState('')
  const q = useAudit({ entity, id: id.trim(), from, to })
  const all = q.data?.pages.flatMap((p) => p.items) ?? []
  const actions = [...new Set(all.map((a) => a.action))].sort()
  const rows = all.filter((a) => (!entity || a.entity === entity) && (!id.trim() || a.entity_id === id.trim()) && (!action || a.action === action) && (!outcome || REFUSED.test(a.action) === (outcome === 'refused')) && a.at.slice(0, 10) >= from && a.at.slice(0, 10) <= to)
  return (
    <>
      <PageHeader title="Audit trail" text="Who did what, and when. Entries are written together with the change itself and cannot be edited." />
      <Panel className="mb-5">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <Field label="From"><Input type="date" value={from} max={to} onChange={(e) => e.target.value && setFrom(e.target.value)} /></Field><Field label="To"><Input type="date" value={to} min={from} max={today()} onChange={(e) => e.target.value && setTo(e.target.value)} /></Field>
          <Field label="About"><Select value={entity} onChange={(e) => { setEntity(e.target.value); setAction('') }}><option value="">Everything</option>{ENTITIES.map((e) => <option key={e} value={e}>{words(e)}</option>)}</Select></Field>
          <Field label="Number"><Input value={id} onChange={(e) => setId(e.target.value)} placeholder="DC01, SH05 …" disabled={!entity} /></Field>
          <Field label="Event"><Select value={action} onChange={(e) => setAction(e.target.value)}><option value="">All events</option>{actions.map((a) => <option key={a} value={a}>{words(a)}</option>)}</Select></Field>
          <Field label="Result"><Select value={outcome} onChange={(e) => setOutcome(e.target.value)}><option value="">All</option><option value="done">Done</option><option value="refused">Refused or failed</option></Select></Field>
        </div>
      </Panel>
      <Panel flush className="pt-2">
        <Data query={q} empty={() => rows.length === 0 && !q.hasNextPage && <Empty title="No entry matches" />}>
          {() => <Table label="Audit entries" rows={rows} id={(a) => a.audit_id + a.entity_id} columns={[
            { head: 'Time', cell: (a) => <span className="whitespace-nowrap">{stamp(a.at)}</span> }, { head: 'Event', cell: (a) => <span className="font-semibold">{words(a.action)}</span> }, { head: 'About', cell: (a) => <>{words(a.entity)} <span className="break-all text-slate">{a.entity_id}</span></> },
            { head: 'By', hide: true, cell: (a) => <>{a.actor}<span className="block text-xs text-slate">{words(a.role)}</span></> }, { head: 'Details', hide: true, cell: (a) => <span className="line-clamp-2 max-w-md break-words text-slate">{describe(a)}</span> },
          ]} />}
        </Data>
        {q.hasNextPage && <div className="px-4 pt-3"><Button variant="secondary" busy={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>Load older entries</Button></div>}
      </Panel>
      <p className="mt-2 text-sm text-slate">Days are counted in UTC. Event and result filter the entries loaded so far.</p>
    </>
  )
}
