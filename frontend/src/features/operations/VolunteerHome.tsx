import { ArrowDown, Check } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useAvailable, useCentres, useCommunityPoints, useMyAssignments, useMyRoutes, useProfile, useShelters, useWrite } from '@/api/hooks'
import { FitTo, Pins, Routes, type Pin } from '@/components/maps/layers'
import { MapCanvas } from '@/components/maps/MapCanvas'
import { Button, cx, Data, Dialog, Empty, Field, Input, LoadStatus, Notice, PageHeader, Segmented } from '@/components/ui'
import type { Assignment } from '@/types/api'
import { dec, items, place, stamp, time } from '@/utils/format'

const STEPS = [['claimed', 'Claimed'], ['pickup_confirmed', 'Picked up'], ['in_transit', 'In transit'], ['delivered', 'Delivered']] as const
function Timeline({ a }: { a: Assignment }) {
  const at = STEPS.findIndex(([s]) => s === a.status)
  const when = [a.claimed_at, a.picked_up_at, a.departed_at, a.delivered_at]
  return (
    <ol className="flex" aria-label="Progress">
      {STEPS.map(([s, n], i) => (
        <li key={s} aria-current={i === at ? 'step' : undefined} className="relative flex-1 text-center text-xs">
          {i > 0 && <span className={cx('absolute top-3 right-1/2 h-0.5 w-full', i <= at ? 'bg-action' : 'bg-line')} />}
          <span className={cx('relative z-10 mx-auto grid size-6 place-items-center rounded-full border-2', i <= at ? 'border-action' : 'border-line', i < at ? 'bg-action text-white' : 'bg-white')}>{i < at || (i === at && s === 'delivered') ? <Check className="size-3.5" aria-hidden /> : i === at && <span className="size-2.5 rounded-full bg-action" />}</span>
          <span className={cx('mt-1 block', i === at ? 'font-bold' : 'text-slate')}>{n}</span>{when[i] && i <= at && <span className="block text-slate">{time(when[i]!)}</span>}
        </li>
      ))}
    </ol>
  )
}

function usePlaces() {
  const c = useCentres().data?.items, s = useShelters().data?.items, p = useCommunityPoints().data?.items
  return useMemo(() => new Map<string, { name: string; lng: number; lat: number; kind: Pin['kind'] }>([
    ...(c ?? []).map((x) => [x.centre_id, { name: x.centre_name, lng: x.longitude, lat: x.latitude, kind: 'centre' }] as const),
    ...(s ?? []).map((x) => [x.shelter_id, { name: x.shelter_name, lng: x.longitude, lat: x.latitude, kind: 'shelter' }] as const),
    ...(p ?? []).map((x) => [x.destination_id, { name: `Community point ${x.zone_id}`, lng: x.longitude, lat: x.latitude, kind: 'community' }] as const),
  ]), [c, s, p])
}
type Places = ReturnType<typeof usePlaces>

function Trip({ a, places }: { a: Assignment; places: Places }) {
  return (
    <div className="text-sm">
      <p className="text-base font-bold">{items(a.items)}</p>
      <div className="mt-2 grid grid-cols-[auto_1fr] gap-x-3">
        <span className="pt-1"><span className="block size-2.5 rounded-sm bg-navy" /></span><p><strong>{places.get(a.centre_id)?.name ?? place(a.centre_id)}</strong><span className="block text-slate">Pick up {stamp(a.planned_pickup)}</span></p>
        <ArrowDown className="-ml-0.5 size-3.5 text-slate" aria-hidden /><span className="text-xs text-slate">{a.direct_road_km ? `${dec(a.direct_road_km)} km by road` : 'Distance not known'}</span>
        <span className="pt-1"><span className="block size-2.5 rounded-full ring-2 ring-navy" /></span><p><strong>{places.get(a.destination_id)?.name ?? place(a.destination_id)}</strong><span className="block text-slate">Deliver about {time(a.planned_delivery)}</span></p>
      </div>
    </div>
  )
}

function Step({ a }: { a: Assignment }) {
  const [code, setCode] = useState('')
  const [cancel, setCancel] = useState(false)
  const w = useWrite({ quiet: true, done: 'Saved.', onDone: () => setCode('') })
  const c = useWrite({ done: 'The load is back in the list for other volunteers.', onDone: () => setCancel(false) })
  const go = (step: string, body?: object) => w.mutate({ path: `/assignments/${a.assignment_id}/${step}`, body })
  const ask = a.status === 'claimed' ? { label: 'Pickup code', hint: 'Six digits from the person at the centre.', step: 'pickup', text: 'Confirm pickup' } : a.status === 'in_transit' ? { label: 'Delivery code', hint: 'Six digits from the person who receives the items.', step: 'deliver', text: 'Confirm delivery' } : null
  return (
    <div className="mt-4 space-y-3">
      {w.error && <Notice tone="bad" title={w.error.code === 'WRONG_CODE' ? 'That code is not right' : 'Not saved'}>{w.error.code === 'WRONG_CODE' ? 'Check the number and try again.' : w.error.message}</Notice>}
      {ask && <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); go(ask.step, { confirmation_code: code.trim() }) }}><div className="flex-1"><Field label={ask.label} hint={ask.hint}><Input inputMode="numeric" autoComplete="off" required pattern="[0-9]{6}" maxLength={6} title="Six digits" value={code} onChange={(e) => setCode(e.target.value)} className="min-h-12 text-lg tracking-widest" /></Field></div><Button type="submit" busy={w.isPending} className="mb-[1.45rem] min-h-12">{ask.text}</Button></form>}
      {a.status === 'pickup_confirmed' && <Button className="min-h-12 w-full" busy={w.isPending} onClick={() => go('depart')}>I am leaving now</Button>}
      {a.status === 'claimed' && <Button variant="ghost" className="w-full" onClick={() => setCancel(true)}>I cannot do this</Button>}
      <Dialog open={cancel} onClose={() => setCancel(false)} title="Give this load back?">
        <p className="text-sm">The items stay reserved and another volunteer can take the load.</p>
        <div className="mt-4 grid gap-2"><Button busy={c.isPending} onClick={() => c.mutate({ path: `/assignments/${a.assignment_id}/cancel`, body: { scope: 'assignment', reason: 'Volunteer cannot do this load' } })}>Give back this load</Button><Button variant="secondary" disabled={c.isPending} onClick={() => c.mutate({ path: `/assignments/${a.assignment_id}/cancel`, body: { scope: 'all_remaining', reason: 'Volunteer is not available any more' } })}>Give back all my loads and stop for today</Button></div>
      </Dialog>
    </div>
  )
}

export function VolunteerHome() {
  const mine = useMyAssignments(), open = useAvailable(), me = useProfile(), places = usePlaces()
  const active = useMemo(() => (mine.data?.items ?? []).filter((a) => ['claimed', 'pickup_confirmed', 'in_transit'].includes(a.status)), [mine.data])
  const past = (mine.data?.items ?? []).filter((a) => ['delivered', 'cancelled', 'failed'].includes(a.status))
  const [picked, setTab] = useState<'mine' | 'open' | 'past' | null>(null)
  const tab = picked ?? (mine.data && active.length === 0 ? 'open' : 'mine')
  const [map, setMap] = useState(false)
  const routes = useMyRoutes(map && active.length > 0)
  const claim = useWrite({ quiet: true, done: 'The load is yours.', onDone: () => setTab('mine') })
  const status = useWrite({ done: 'Your availability is updated.' })
  const v = me.data?.volunteer
  const off = v && v.status !== 'available'
  const pins = useMemo<Pin[]>(() => [...new Set(active.flatMap((a) => [a.centre_id, a.destination_id]))].flatMap((id) => { const p = places.get(id); return p ? [{ id, lng: p.lng, lat: p.lat, kind: p.kind === 'community' ? 'shelter' : p.kind, label: id.replace('CDP-', ''), tip: { title: p.name, lines: [] } }] : [] }), [active, places])
  const loads = open.data?.pages.flatMap((p) => p.items) ?? []
  return (
    <div className="mx-auto max-w-2xl">
      <PageHeader title="My deliveries" text={v && `${v.vehicle_type.replaceAll('_', ' ')}, up to ${num(v.vehicle_capacity_units)} load units`}>{v && <Button variant="secondary" busy={status.isPending} onClick={() => status.mutate({ path: '/volunteers/me', method: 'PATCH', body: { status: off ? 'available' : 'unavailable' } })}>{off ? 'I can help again' : 'Pause me'}</Button>}</PageHeader>
      {off && <Notice tone="warn">You are paused. You will not get new loads until you are available again.</Notice>}
      <div className="mb-4"><Segmented label="Show" value={tab} onChange={setTab} options={[{ value: 'mine', label: `My loads (${active.length})` }, { value: 'open', label: 'Available' }, { value: 'past', label: 'Earlier' }]} /></div>

      {tab === 'mine' && (
        <Data query={mine} empty={() => active.length === 0 && <Empty title="You have no load right now" action={<Button onClick={() => setTab('open')}>See available loads</Button>} />}>
          {() => (
            <div className="space-y-4">
              <Button variant="secondary" className="w-full" aria-expanded={map} onClick={() => setMap(!map)}>{map ? 'Hide map' : 'Show my route on the map'}</Button>
              {map && <div><MapCanvas label="My route" className="h-72 rounded-xl border border-line">{routes.data?.geojson && <><Routes data={routes.data.geojson} /><FitTo data={routes.data.geojson} /></>}<Pins pins={pins} /></MapCanvas><p className="mt-1.5 text-xs text-slate">Planned route of the whole trip. Not live navigation.</p>{routes.data?.geojson?.features.length === 0 && <p className="text-xs text-slate">These loads were not planned for your vehicle, so there is no drawn route. The pins show both places.</p>}</div>}
              {active.map((a) => <article key={a.assignment_id} aria-label={`Load ${a.shipment_id}`} className="rounded-xl border border-line bg-white p-4"><Timeline a={a} /><div className="mt-4"><Trip a={a} places={places} /></div><Step a={a} /></article>)}
            </div>
          )}
        </Data>
      )}
      {tab === 'open' && (
        <>
          {claim.error && <Notice tone="bad" title={claim.error.status === 409 ? 'This load is not available any more' : 'Not claimed'}>{claim.error.message}{claim.error.status === 409 && ' The list is up to date again.'}</Notice>}
          <Data query={open} empty={() => loads.length === 0 && !open.hasNextPage && <Empty title="No load fits right now">New loads appear when a plan is approved.</Empty>}>
            {() => (
              <div className="space-y-3">
                {[...loads].sort((a, b) => Number(b.recommended_for_you) - Number(a.recommended_for_you)).map((a) => (
                  <article key={a.assignment_id} aria-label={`Load ${a.shipment_id}`} className={cx('rounded-xl border bg-white p-4', a.recommended_for_you ? 'border-action' : 'border-line')}>
                    {a.recommended_for_you && <p className="mb-2 text-sm font-bold text-action-deep">Suggested for you</p>}
                    <Trip a={a} places={places} />
                    <Button className="mt-4 min-h-12 w-full" disabled={!!off || claim.isPending} busy={claim.isPending && claim.variables?.path.includes(`/${a.assignment_id}/`)} aria-label={`Claim load ${a.shipment_id}`} onClick={() => claim.mutate({ path: `/assignments/${a.assignment_id}/claim` })}>Claim this load</Button>
                  </article>
                ))}
                {open.hasNextPage && <Button variant="secondary" className="w-full" busy={open.isFetchingNextPage} onClick={() => void open.fetchNextPage()}>Show more</Button>}
              </div>
            )}
          </Data>
        </>
      )}
      {tab === 'past' && (past.length === 0 ? <Empty title="Nothing here yet" /> : <ul className="divide-y divide-line rounded-xl border border-line bg-white">{past.map((a) => <li key={a.assignment_id} className="flex items-center justify-between gap-3 px-4 py-3 text-sm"><span><strong>{items(a.items)}</strong><span className="block text-slate">{place(a.destination_id)}{a.delivered_at && `, ${stamp(a.delivered_at)}`}</span></span><LoadStatus status={a.status} /></li>)}</ul>)}
    </div>
  )
}
const num = (n: number) => n.toLocaleString('en-IN')
