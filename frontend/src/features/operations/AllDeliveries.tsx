import { useState } from 'react'
import { useAssignments, useWrite } from '@/api/hooks'
import { Button, Data, Dialog, Empty, Field, Input, loadName, LoadStatus, PageHeader, Panel, Segmented, Select, Table } from '@/components/ui'
import type { Assignment, AssignmentStatus } from '@/types/api'
import { items, place, stamp } from '@/utils/format'

const ALL: AssignmentStatus[] = ['available', 'claimed', 'pickup_confirmed', 'in_transit', 'delivered', 'cancelled', 'failed']

function Stop({ a, close }: { a: Assignment; close: () => void }) {
  const road = a.status === 'in_transit' || a.status === 'pickup_confirmed'
  const [reason, setReason] = useState('')
  const [outcome, setOutcome] = useState('returned')
  const w = useWrite({ done: 'The delivery is stopped and the stock is corrected.', onDone: close })
  return (
    <Dialog open onClose={close} title={`Stop load ${a.shipment_id}?`} footer={<><Button variant="secondary" onClick={close}>Keep it</Button><Button variant="danger" busy={w.isPending} disabled={reason.trim().length < 3} onClick={() => w.mutate(road ? { path: `/assignments/${a.assignment_id}/fail`, body: { outcome, reason: reason.trim() } } : { path: `/assignments/${a.assignment_id}/cancel`, body: { reason: reason.trim() } })}>Stop delivery</Button></>}>
      <p className="mb-4 text-sm">{items(a.items)} from {place(a.centre_id)} to {place(a.destination_id)}.{!road && ' The reserved items become available again.'}</p>
      <div className="space-y-4">
        {road && <Field label="What happened to the items?"><Select value={outcome} onChange={(e) => setOutcome(e.target.value)}><option value="returned">Returned to the centre</option><option value="lost">Lost</option></Select></Field>}
        <Field label="Reason" hint="Saved in the audit trail."><Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} /></Field>
      </div>
    </Dialog>
  )
}

export function AllDeliveries() {
  const [status, setStatus] = useState<AssignmentStatus>('available')
  const q = useAssignments(status)
  const [stop, setStop] = useState<Assignment | null>(null)
  const live = ['available', 'claimed', 'pickup_confirmed', 'in_transit'].includes(status)
  return (
    <>
      <PageHeader title="Deliveries" text="Every load of the approved plans. A load counts as delivered only after the shelter or its code confirmed it." />
      <div className="mb-4"><Segmented label="Status" value={status} onChange={setStatus} options={ALL.map((s) => ({ value: s, label: loadName(s) }))} /></div>
      <Panel flush className="pt-2">
        <Data query={q} empty={(d) => d.pages[0].items.length === 0 && <Empty title={`No load is ${loadName(status).toLowerCase()}`}>{status === 'available' ? 'Approve a plan to open loads for volunteers.' : undefined}</Empty>}>
          {(d) => <Table label="Deliveries" rows={d.pages.flatMap((p) => p.items)} id={(a) => a.assignment_id} columns={[
            { head: 'Load', cell: (a) => <span className="font-semibold">{a.shipment_id}</span> }, { head: 'From', cell: (a) => place(a.centre_id) }, { head: 'To', cell: (a) => place(a.destination_id) }, { head: 'Items', cell: (a) => items(a.items) },
            { head: 'Planned', hide: true, cell: (a) => stamp(a.planned_pickup) }, { head: 'Volunteer', hide: true, cell: (a) => a.volunteer_id ?? (a.planned_volunteer_id ? `suggested: ${a.planned_volunteer_id}` : '–') }, { head: 'Status', cell: (a) => <LoadStatus status={a.status} /> },
            { head: 'Action', cell: (a) => live && <Button variant="ghost" className="-my-1 px-2" aria-label={`Stop load ${a.shipment_id}`} onClick={() => setStop(a)}>Stop</Button> },
          ]} />}
        </Data>
        {q.hasNextPage && <div className="px-4 pt-2"><Button variant="secondary" busy={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>Load more</Button></div>}
      </Panel>
      {stop && <Stop a={stop} close={() => setStop(null)} />}
    </>
  )
}
