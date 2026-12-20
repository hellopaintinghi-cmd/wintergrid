import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useNotifications, useWrite } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Button, cx, Data, Empty, PageHeader, Panel, Segmented } from '@/components/ui'
import type { Notification, Role } from '@/types/api'
import { readable, stamp } from '@/utils/format'

type Group = 'all' | 'plans' | 'deliveries' | 'stock'
const GROUP = (t: string): Group => (/optimization|reallocation|plan_/.test(t) ? 'plans' : /delivery|assignment|volunteer/.test(t) ? 'deliveries' : 'stock')
export function linkFor(n: Notification, role: Role): string | null {
  const e = n.entities as Record<string, string | undefined>
  if (role === 'volunteer') return '/app/assignments'
  if (role === 'centre_operator') return '/app/donations'
  if (role === 'shelter_manager') return '/app/shelters'
  if (/reallocation/.test(n.type)) return e.plan_id ? `/app/reallocation?id=${e.plan_id}` : '/app/reallocation'
  if (e.plan_id && GROUP(n.type) !== 'deliveries') return `/app/plans/${e.plan_id}`
  if (/delivery|assignment|volunteer/.test(n.type)) return '/app/assignments'
  if (n.type === 'shelter_demand_changed') return '/app/shelters'
  return null
}

export default function Notifications() {
  const role = useSession((s) => s.user!.role)
  const q = useNotifications()
  const read = useWrite()
  const [group, setGroup] = useState<Group>('all')
  const [unread, setUnread] = useState(false)
  const all = q.data?.pages.flatMap((p) => p.items) ?? []
  const rows = all.filter((n) => (group === 'all' || GROUP(n.type) === group) && (!unread || !n.read))
  const mark = (n: Notification) => { if (!n.read) read.mutate({ path: `/notifications/${encodeURIComponent(n.notification_id)}/read` }) }
  return (
    <div className="max-w-3xl">
      <PageHeader title="Notifications" />
      <div className="mb-4 flex flex-wrap items-center gap-4">
        <Segmented label="Category" value={group} onChange={setGroup} options={[{ value: 'all', label: 'All' }, { value: 'plans', label: 'Plans' }, { value: 'deliveries', label: 'Deliveries' }, { value: 'stock', label: 'Stock and requests' }]} />
        <label className="flex items-center gap-2 text-sm font-semibold"><input type="checkbox" className="size-4 accent-action" checked={unread} onChange={(e) => setUnread(e.target.checked)} />Only unread</label>
      </div>
      <Panel flush className="pt-2">
        <Data query={q} empty={() => rows.length === 0 && <Empty title={all.length ? 'Nothing in this view' : 'No notifications yet'} />}>
          {() => (
            <ul className="divide-y divide-line/70">
              {rows.map((n) => {
                const to = linkFor(n, role)
                return (
                  <li key={n.notification_id} className="flex gap-3 px-4 py-3 text-sm sm:px-5">
                    <span className={cx('mt-1.5 size-2 shrink-0 rounded-full', n.read ? 'bg-transparent' : 'bg-action')} aria-hidden />
                    <div className="min-w-0 flex-1"><p className="font-semibold">{!n.read && <span className="sr-only">Unread: </span>}{n.title}</p><p className="break-words text-slate">{readable(n.body)}</p><p className="mt-0.5 text-xs text-slate">{stamp(n.created_at)}</p></div>
                    <div className="flex shrink-0 flex-col items-end gap-1">{to && <Link to={to} onClick={() => mark(n)} className="inline-flex min-h-8 items-center font-semibold text-action-deep hover:underline">Open</Link>}{!n.read && <button type="button" className="min-h-8 text-slate hover:text-navy hover:underline" onClick={() => mark(n)}>Mark as read</button>}</div>
                  </li>
                )
              })}
            </ul>
          )}
        </Data>
        {q.hasNextPage && <div className="px-4 pt-2"><Button variant="secondary" busy={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>Load older</Button></div>}
      </Panel>
    </div>
  )
}
