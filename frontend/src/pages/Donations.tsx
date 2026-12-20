import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useSearchParams } from 'react-router-dom'
import { z } from 'zod'
import { useCentreAssignments, useCentreHistory, useCentres, useInventory, useWrite } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Button, Data, Dialog, Empty, Field, Input, LoadStatus, Notice, PageHeader, Panel, Segmented, Select, Table } from '@/components/ui'
import type { Assignment, Goods, Ledger } from '@/types/api'
import { ago, describe, GOODS, items, num, place, RESOURCE, stamp, words } from '@/utils/format'

const qty = z.number({ error: 'Enter a whole number.' }).int('Enter a whole number.').min(0, 'Cannot be negative.').max(100_000, 'At most 100,000.')
const donation = z.object({ blankets: qty, food_packages: qty, warm_clothing: qty, status: z.enum(['received', 'incoming']), note: z.string().max(300) })
  .refine((v) => GOODS.some((g) => v[g] > 0), { path: ['blankets'], message: 'Enter at least one item.' })

function DonationForm({ centre }: { centre: string }) {
  const f = useForm({ resolver: zodResolver(donation), defaultValues: { blankets: 0, food_packages: 0, warm_clothing: 0, status: 'received' as 'received' | 'incoming', note: '' } })
  const w = useWrite({ done: 'The donation is registered.', onDone: () => f.reset() })
  const e = f.formState.errors
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit((v) => w.mutate({ path: `/centres/${centre}/donations`, body: { items: Object.fromEntries(GOODS.filter((g) => v[g]).map((g) => [g, v[g]])), status: v.status, note: v.note } }))}>
      <div className="grid gap-3 sm:grid-cols-3">{GOODS.map((g) => <Field key={g} label={RESOURCE[g].name} error={e[g]?.message}><Input type="number" inputMode="numeric" min={0} {...f.register(g, { valueAsNumber: true })} /></Field>)}</div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Where is it now?"><Select {...f.register('status')}><option value="received">Already in the centre</option><option value="incoming">Announced, arrives later</option></Select></Field>
        <Field label="Note (optional)" error={e.note?.message}><Input {...f.register('note')} placeholder="Donor or delivery reference" /></Field>
      </div>
      <Button type="submit" busy={w.isPending}>Register donation</Button>
    </form>
  )
}

type Action = 'receive_incoming' | 'count_up' | 'count_down' | 'damage' | 'restore' | 'write_off' | 'report_loss' | 'cancel_incoming'
const ACTION: Record<Action, string> = { receive_incoming: 'An announced donation arrived', count_up: 'Counted more than shown', count_down: 'Counted less than shown', damage: 'Set aside as damaged', restore: 'Damaged items are usable again', write_off: 'Dispose of damaged items', report_loss: 'Reserved items are lost', cancel_incoming: 'An announced donation will not come' }
const adjust = z.object({ action: z.string(), quantity: qty.min(1, 'At least 1.'), reason: z.string().trim().min(3, 'Say why in a few words.').max(300) })
function Adjust({ row, close }: { row: Ledger; close: () => void }) {
  const f = useForm({ resolver: zodResolver(adjust), defaultValues: { action: (row.incoming ? 'receive_incoming' : 'count_down') as string, quantity: row.incoming || 1, reason: '' } })
  const w = useWrite({ quiet: true, done: 'The stock is updated.', onDone: close })
  const e = f.formState.errors
  return (
    <form noValidate className="space-y-4" onSubmit={f.handleSubmit((v) => w.mutate({ path: `/centres/${row.centre_id}/inventory`, method: 'PATCH', body: { resource: row.resource, ...v, expected_version: row.version } }))}>
      <p className="text-sm text-slate">Available now: <strong className="text-navy">{num(row.available)}</strong>, reserved {num(row.reserved)}, announced {num(row.incoming)}.</p>
      <Field label="What happened?"><Select {...f.register('action')}>{Object.entries(ACTION).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</Select></Field>
      <Field label="Quantity" error={e.quantity?.message}><Input type="number" inputMode="numeric" min={1} {...f.register('quantity', { valueAsNumber: true })} /></Field>
      <Field label="Reason" hint="Saved in the audit trail." error={e.reason?.message}><Input {...f.register('reason')} /></Field>
      {w.error && <Notice tone="bad" title={w.error.code === 'VERSION_CONFLICT' ? 'Someone changed this stock a moment ago' : 'Not saved'}>{w.error.code === 'VERSION_CONFLICT' ? 'Close this window to see the new numbers, then try again.' : w.error.message}</Notice>}
      <div className="flex justify-end gap-2"><Button variant="secondary" onClick={close}>Close</Button><Button type="submit" busy={w.isPending}>Save</Button></div>
    </form>
  )
}

function Pickup({ a }: { a: Assignment }) {
  const [open, setOpen] = useState(false)
  const w = useWrite({ done: `Pickup of ${a.shipment_id} is confirmed.`, onDone: () => setOpen(false) })
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>Hand over</Button>
      <Dialog open={open} onClose={() => setOpen(false)} title={`Hand over load ${a.shipment_id}?`} footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Not yet</Button><Button busy={w.isPending} onClick={() => w.mutate({ path: `/assignments/${a.assignment_id}/pickup` })}>Items were handed over</Button></>}>
        <p className="text-sm">Volunteer <strong>{a.volunteer_id}</strong> takes <strong>{items(a.items)}</strong> to {place(a.destination_id)}.</p>
        <p className="mt-2 text-sm text-slate">Or tell the volunteer the code <strong className="num text-navy">{a.pickup_code}</strong>, so they can confirm it on their phone.</p>
      </Dialog>
    </>
  )
}

const GROUPS = { now: ['claimed'], open: ['available'], gone: ['pickup_confirmed', 'in_transit', 'delivered', 'cancelled', 'failed'] } as const
export default function Donations() {
  const user = useSession((s) => s.user)!
  const own = user.role === 'centre_operator'
  const centres = useCentres()
  const [params] = useSearchParams()
  const [pick, setPick] = useState(() => params.get('centre') ?? 'DC01')
  const id = own ? user.centre_id! : pick
  const c = centres.data?.items.find((x) => x.centre_id === id)
  const inv = useInventory(id), loads = useCentreAssignments(id), hist = useCentreHistory(id)
  const [edit, setEdit] = useState<Ledger | null>(null)
  const [group, setGroup] = useState<keyof typeof GROUPS>('now')
  const inGroup = (g: keyof typeof GROUPS) => (loads.data?.items ?? []).filter((a) => (GROUPS[g] as readonly string[]).includes(a.status))
  return (
    <>
      <PageHeader title={own ? (c?.centre_name ?? 'My centre') : 'Donation centres'} text={c && `${c.centre_id} in zone ${c.zone_id}, open ${c.operating_hours}`}>
        {!own && <div className="w-64"><Select aria-label="Centre" value={pick} onChange={(e) => setPick(e.target.value)}>{centres.data?.items.map((x) => <option key={x.centre_id} value={x.centre_id}>{x.centre_id} · {x.centre_name}</option>)}</Select></div>}
      </PageHeader>
      <div className="space-y-5">
        <Panel flush title="Stock" aside="Synthetic demonstration stock">
          <Data query={inv} rows={3}>{(d) => <Table label="Stock" rows={d.items} id={(r) => r.resource} columns={[
            { head: 'Item', cell: (r) => <span className="font-semibold">{RESOURCE[r.resource as Goods]?.name}</span> }, { head: 'Available', right: true, cell: (r) => <strong className="text-base">{num(r.available)}</strong> }, { head: 'Reserved', right: true, cell: (r) => num(r.reserved) },
            { head: 'In transit', right: true, cell: (r) => num(r.in_transit) }, { head: 'Announced', right: true, hide: true, cell: (r) => num(r.incoming) }, { head: 'Delivered', right: true, hide: true, cell: (r) => num(r.delivered) }, { head: 'Damaged', right: true, hide: true, cell: (r) => num(r.unavailable) },
            { head: 'Changed', hide: true, cell: (r) => ago(r.updated_at) }, { head: 'Correct', cell: (r) => <Button variant="ghost" className="-my-1 px-2" aria-label={`Correct ${RESOURCE[r.resource as Goods]?.name}`} onClick={() => setEdit(r)}>Correct</Button> },
          ]} />}</Data>
        </Panel>
        <Dialog open={!!edit} onClose={() => setEdit(null)} title={`Correct ${RESOURCE[edit?.resource as Goods]?.name.toLowerCase() ?? ''}`}>{edit && <Adjust row={edit} close={() => setEdit(null)} />}</Dialog>
        <div className="grid gap-5 xl:grid-cols-[3fr_2fr] xl:items-start">
          <Panel flush title="Pickups" aside={<Segmented small label="Show" value={group} onChange={setGroup} options={[{ value: 'now', label: `To hand over (${inGroup('now').length})` }, { value: 'open', label: `No volunteer yet (${inGroup('open').length})` }, { value: 'gone', label: 'Earlier' }]} />}>
            <Data query={loads} empty={() => inGroup(group).length === 0 && <Empty title={group === 'now' ? 'No pickup is waiting' : 'Nothing here'}>{group === 'now' ? 'Loads appear here when a volunteer claims one from this centre.' : undefined}</Empty>}>
              {() => <Table label="Pickups" rows={inGroup(group)} id={(a) => a.assignment_id} columns={[{ head: 'Load', cell: (a) => <span className="font-semibold">{a.shipment_id}<span className="block text-xs font-normal text-slate">{stamp(a.planned_pickup)}</span></span> }, { head: 'Items', cell: (a) => items(a.items) }, { head: 'To', hide: true, cell: (a) => place(a.destination_id) }, { head: 'Volunteer', cell: (a) => a.volunteer_id ?? '–' }, { head: group === 'now' ? 'Action' : 'Status', cell: (a) => (group === 'now' ? <Pickup a={a} /> : <LoadStatus status={a.status} />) }]} />}
            </Data>
          </Panel>
          <div className="space-y-5">
            <Panel title="Register a donation"><DonationForm key={id} centre={id} /></Panel>
            <Panel title="Recent stock changes"><Data query={hist} rows={3} empty={(d) => d.items.length === 0 && <Empty title="No changes yet" />}>{(d) => <ul className="divide-y divide-line/70">{d.items.map((a) => <li key={a.audit_id} className="py-2 text-sm"><span className="flex justify-between gap-3"><span className="font-semibold">{words(a.action.replace('inventory_', ''))}</span><span className="text-xs whitespace-nowrap text-slate">{ago(a.at)}</span></span><span className="line-clamp-2 text-slate">{describe(a)}</span></li>)}</ul>}</Data></Panel>
          </div>
        </div>
      </div>
    </>
  )
}
