import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { useNotifications, useShelter, useShelterDeliveries, useShelters, useWrite } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Button, Data, Dialog, Empty, Field, Input, LoadStatus, Metric, Notice, PageHeader, Panel, Segmented, Select, Status, Table } from '@/components/ui'
import type { Assignment, Goods, ReliefRequest, Shelter } from '@/types/api'
import { GOODS, RESOURCE, ago, items, num, pct, place, readable, stamp, words } from '@/utils/format'

const n = (max: number) => z.number({ error: 'Enter a whole number.' }).int('Enter a whole number.').min(0, 'Cannot be negative.').max(max, `At most ${num(max)}.`)
const occupancy = z.object({ capacity_beds: n(5000), current_occupancy: n(5000), operating_status: z.enum(['open', 'full', 'closed']) }).refine((v) => v.current_occupancy <= v.capacity_beds, { path: ['current_occupancy'], message: 'More people than beds. Raise the capacity first.' })

function Occupancy({ s }: { s: Shelter }) {
  const f = useForm({ resolver: zodResolver(occupancy), values: { capacity_beds: s.capacity_beds, current_occupancy: s.current_occupancy, operating_status: s.operating_status as 'open' | 'full' | 'closed' }, resetOptions: { keepDirtyValues: true } })
  const w = useWrite({ done: 'Occupancy is updated.', onDone: () => f.reset(f.getValues()) })
  const e = f.formState.errors
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit((v) => w.mutate({ path: `/shelters/${s.shelter_id}`, method: 'PATCH', body: { ...v, expected_version: s.version } }))}>
      <div className="grid grid-cols-2 gap-3">
        <Field label="People staying" error={e.current_occupancy?.message}><Input type="number" inputMode="numeric" min={0} {...f.register('current_occupancy', { valueAsNumber: true })} /></Field>
        <Field label="Beds" error={e.capacity_beds?.message}><Input type="number" inputMode="numeric" min={0} {...f.register('capacity_beds', { valueAsNumber: true })} /></Field>
      </div>
      <Field label="Status"><Select {...f.register('operating_status')}><option value="open">Open</option><option value="full">Full</option><option value="closed">Closed</option></Select></Field>
      <Button type="submit" busy={w.isPending} disabled={!f.formState.isDirty}>Save</Button>
    </form>
  )
}

const request = z.object({ resource: z.enum(['blankets', 'food_packages', 'warm_clothing']), quantity: n(100_000).min(1, 'At least 1.'), priority: z.enum(['low', 'normal', 'high', 'critical']) })
function NewRequest({ shelter, close }: { shelter: string; close: () => void }) {
  const f = useForm({ resolver: zodResolver(request), defaultValues: { resource: 'blankets' as Goods, quantity: 20, priority: 'normal' as const } })
  const w = useWrite({ done: 'The request is saved.', onDone: close })
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit((v) => w.mutate({ path: `/shelters/${shelter}/requests`, body: v }))}>
      <Field label="Item"><Select {...f.register('resource')}>{GOODS.map((g) => <option key={g} value={g}>{RESOURCE[g].name}</option>)}</Select></Field>
      <Field label="Quantity" error={f.formState.errors.quantity?.message}><Input type="number" inputMode="numeric" min={1} {...f.register('quantity', { valueAsNumber: true })} /></Field>
      <Field label="Priority"><Select {...f.register('priority')}>{['low', 'normal', 'high', 'critical'].map((p) => <option key={p} value={p}>{words(p)}</option>)}</Select></Field>
      <Button type="submit" busy={w.isPending} className="w-full">Send request</Button>
    </form>
  )
}

const change = z.object({ requested_quantity: n(100_000), received_elsewhere: n(100_000), priority: z.enum(['low', 'normal', 'high', 'critical']) })
function ChangeRequest({ r, close }: { r: ReliefRequest; close: () => void }) {
  const f = useForm({ resolver: zodResolver(change), defaultValues: { requested_quantity: r.requested_quantity, received_elsewhere: 0, priority: r.priority as 'low' } })
  const w = useWrite({ quiet: true, done: 'The request is updated. Check your notifications to see whether a revised plan was requested.', onDone: close })
  const path = `/requests/${r.request_id}`
  const e = f.formState.errors
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit((v) => w.mutate({ path, method: 'PATCH', body: { ...v, received_elsewhere: v.received_elsewhere || undefined, expected_version: r.version } }))}>
      <Field label="Total needed" hint={`${num(r.fulfilled_quantity + r.external_quantity)} received so far`} error={e.requested_quantity?.message}><Input type="number" inputMode="numeric" min={0} {...f.register('requested_quantity', { valueAsNumber: true })} /></Field>
      <Field label="Received from other sources" hint="Items that did not come through WinterGrid" error={e.received_elsewhere?.message}><Input type="number" inputMode="numeric" min={0} {...f.register('received_elsewhere', { valueAsNumber: true })} /></Field>
      <Field label="Priority"><Select {...f.register('priority')}>{['low', 'normal', 'high', 'critical'].map((p) => <option key={p} value={p}>{words(p)}</option>)}</Select></Field>
      {w.error && <Notice tone="bad" title={w.error.code === 'VERSION_CONFLICT' ? 'This request changed a moment ago' : 'Not saved'}>{w.error.code === 'VERSION_CONFLICT' ? 'Close this window to see the new values, then try again.' : w.error.message}</Notice>}
      <div className="flex flex-wrap justify-between gap-2"><Button variant="ghost" className="text-red-ink" disabled={w.isPending} onClick={() => w.mutate({ path, method: 'PATCH', body: { cancel: true, expected_version: r.version } })}>Cancel this request</Button><Button type="submit" busy={w.isPending}>Save</Button></div>
    </form>
  )
}

function Receipt({ a }: { a: Assignment }) {
  const [open, setOpen] = useState(false)
  const w = useWrite({ done: `Load ${a.shipment_id} is confirmed as delivered.`, onDone: () => setOpen(false) })
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>Confirm receipt</Button>
      <Dialog open={open} onClose={() => setOpen(false)} title="Did everything arrive?" footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Not yet</Button><Button busy={w.isPending} onClick={() => w.mutate({ path: `/assignments/${a.assignment_id}/deliver` })}>All items arrived</Button></>}>
        <p className="text-sm"><strong>{items(a.items)}</strong> from {place(a.centre_id)}, brought by {a.volunteer_id}. If something is missing, do not confirm and call the coordinator.</p>
        <p className="mt-2 text-sm text-slate">Or tell the volunteer the code <strong className="num text-navy">{a.delivery_code}</strong>.</p>
      </Dialog>
    </>
  )
}

export default function Shelters() {
  const user = useSession((s) => s.user)!
  const own = user.role === 'shelter_manager'
  const list = useShelters()
  const [params] = useSearchParams()
  const [pick, setPick] = useState<string | null>(() => params.get('shelter'))
  const id = own ? user.shelter_id! : (pick ?? list.data?.items[0]?.shelter_id)
  const q = useShelter(id), del = useShelterDeliveries(id)
  const notes = useNotifications().data?.pages[0].items.filter((x) => own && ['request_recorded', 'delivery_status'].includes(x.type)).slice(0, 2)
  const [dialog, setDialog] = useState<'new' | ReliefRequest | null>(null)
  const [view, setView] = useState<'coming' | 'done'>('coming')
  const rows = (del.data?.items ?? []).filter((a) => (view === 'coming' ? ['available', 'claimed', 'pickup_confirmed', 'in_transit'].includes(a.status) : ['delivered', 'cancelled', 'failed'].includes(a.status)))
  return (
    <>
      <PageHeader title={own ? (q.data?.shelter_name ?? 'My shelter') : 'Shelters'} text={q.data && `${q.data.shelter_id} in zone ${q.data.zone_id}, ${q.data.is_24x7 ? 'open day and night' : `open ${q.data.opening_time} to ${q.data.closing_time}`}`}>
        {!own && <div className="w-64"><Select aria-label="Shelter" value={id} onChange={(e) => setPick(e.target.value)}>{list.data?.items.map((s) => <option key={s.shelter_id} value={s.shelter_id}>{s.shelter_id} · {s.free_beds} free beds</option>)}</Select></div>}
        <Button onClick={() => setDialog('new')} disabled={!id}>New request</Button>
      </PageHeader>
      <Data query={q} rows={7}>
        {(s) => (
          <div className="space-y-5">
            {notes?.map((x) => <Notice key={x.notification_id} tone={x.read ? 'neutral' : 'info'} title={`${x.title}, ${ago(x.created_at)}`}>{readable(x.body)}</Notice>)}
            <Panel>
              <dl className="grid grid-cols-2 gap-5 sm:grid-cols-4">
                <Metric label="Free beds" value={num(s.free_beds)} tone={s.free_beds === 0 ? 'bad' : undefined} note={`${s.current_occupancy} of ${s.capacity_beds} used, ${pct(s.current_occupancy / Math.max(1, s.capacity_beds))}`} />
                {GOODS.map((g) => { const r = (s.requests ?? []).filter((x) => x.resource === g && x.status !== 'cancelled'); return <Metric key={g} label={`${RESOURCE[g].name} still needed`} value={num(r.reduce((a, x) => a + x.outstanding_quantity, 0))} note={`${num(r.reduce((a, x) => a + x.fulfilled_quantity + x.external_quantity, 0))} received`} /> })}
              </dl>
            </Panel>
            <div className="grid gap-5 lg:grid-cols-[1fr_20rem] lg:items-start">
              <div className="space-y-5">
                <Panel flush title="Requests">
                  {!s.requests?.length ? <Empty title="No requests yet" /> : <Table label="Requests" rows={s.requests} id={(r) => r.request_id} columns={[
                    { head: 'Item', cell: (r) => <span className="font-semibold">{RESOURCE[r.resource as Goods].name}<span className="block text-xs font-normal text-slate">{words(r.priority)} priority</span></span> }, { head: 'Needed', right: true, cell: (r) => num(r.requested_quantity) }, { head: 'Received', right: true, cell: (r) => num(r.fulfilled_quantity + r.external_quantity) },
                    { head: 'Open', right: true, cell: (r) => <strong>{num(r.outstanding_quantity)}</strong> }, { head: 'Status', hide: true, cell: (r) => words(r.status) }, { head: 'Changed', hide: true, cell: (r) => ago(r.updated_at) },
                    { head: 'Edit', cell: (r) => (r.status === 'cancelled' ? '' : <Button variant="ghost" className="-my-1 px-2" aria-label={`Change request for ${RESOURCE[r.resource as Goods].name}`} onClick={() => setDialog(r)}>Change</Button>) },
                  ]} />}
                </Panel>
                <Panel flush title="Deliveries" aside={<Segmented small label="Show" value={view} onChange={setView} options={[{ value: 'coming', label: 'Expected' }, { value: 'done', label: 'Earlier' }]} />}>
                  <Data query={del} empty={() => rows.length === 0 && <Empty title={view === 'coming' ? 'No delivery is expected' : 'No earlier deliveries'}>{view === 'coming' ? 'Deliveries appear here when a coordinator approves a plan.' : undefined}</Empty>}>
                    {() => <Table label="Deliveries" rows={rows} id={(a) => a.assignment_id} columns={[{ head: 'Items', cell: (a) => <span className="font-semibold">{items(a.items)}<span className="block text-xs font-normal text-slate">from {place(a.centre_id)}</span></span> }, { head: 'When', cell: (a) => (a.delivered_at ? stamp(a.delivered_at) : `planned ${stamp(a.planned_delivery)}`) }, { head: 'Status', cell: (a) => (a.status === 'available' ? <Status tone="neutral">No volunteer yet</Status> : <LoadStatus status={a.status} />) }, { head: 'Action', cell: (a) => (['pickup_confirmed', 'in_transit'].includes(a.status) ? <Receipt a={a} /> : '') }]} />}
                  </Data>
                </Panel>
              </div>
              <Panel title="Occupancy"><Occupancy key={s.shelter_id} s={s} /></Panel>
            </div>
          </div>
        )}
      </Data>
      <Dialog open={!!dialog} onClose={() => setDialog(null)} title={dialog === 'new' ? 'New request' : `Change ${dialog ? RESOURCE[dialog.resource as Goods].name.toLowerCase() : ''} request`}>{dialog === 'new' ? <NewRequest shelter={id!} close={() => setDialog(null)} /> : dialog && <ChangeRequest r={dialog} close={() => setDialog(null)} />}</Dialog>
    </>
  )
}
