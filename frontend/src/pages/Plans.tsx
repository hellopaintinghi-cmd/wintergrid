import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { usePlans } from '@/api/hooks'
import { btn, Data, Empty, PageHeader, Panel, PlanStatus, Segmented, Table } from '@/components/ui'
import { planTitle } from '@/features/planning/usePlanChoice'
import { num, pct, stamp, STRATEGY } from '@/utils/format'

export default function Plans() {
  const [filter, setFilter] = useState<'all' | 'pending_approval' | 'approved' | 'closed'>('all')
  const q = usePlans('optimization')
  const nav = useNavigate()
  const match = (s: string) => filter === 'all' || s === filter || (filter === 'closed' && ['completed', 'rejected', 'superseded', 'failed'].includes(s))
  return (
    <>
      <PageHeader title="Plans" text="Every plan the solver proposed, and what became of it."><Link to="/app/optimization" className={btn()}>Create a plan</Link></PageHeader>
      <div className="mb-4"><Segmented label="Show" value={filter} onChange={setFilter} options={[{ value: 'all', label: 'All' }, { value: 'pending_approval', label: 'Waiting' }, { value: 'approved', label: 'Approved' }, { value: 'closed', label: 'Closed' }]} /></div>
      <Panel flush className="pt-2">
        <Data query={q} empty={(d) => !d.items.some((p) => match(p.status)) && <Empty title={filter === 'all' ? 'No plans yet' : 'No plan in this group'} action={filter === 'all' && <Link to="/app/optimization" className={btn()}>Create the first plan</Link>} />}>
          {(d) => (
            <Table label="Plans" rows={d.items.filter((p) => match(p.status))} id={(p) => p.plan_id} onRow={(p) => nav(`/app/plans/${p.plan_id}`)} columns={[
              { head: 'Plan', cell: (p) => <Link to={`/app/plans/${p.plan_id}`} className="font-semibold hover:underline">{planTitle(p)}<span className="block text-xs font-normal text-slate">{stamp(p.created_at)}</span></Link> },
              { head: 'Kind', cell: (p) => (p.hypothetical ? <span className="rounded-md bg-lavender px-2 py-0.5 text-xs font-bold">Simulation</span> : 'Current need') },
              { head: 'Strategy', hide: true, cell: (p) => `${STRATEGY[p.strategy]?.name ?? p.strategy}, ${p.horizon_hours} h` },
              { head: 'Need met', right: true, cell: (p) => pct(p.summary.coverage) }, { head: 'Worst zone', right: true, hide: true, cell: (p) => pct(p.summary.min_zone_coverage) },
              { head: 'Loads', right: true, hide: true, cell: (p) => num(p.summary.assignments) }, { head: 'Status', cell: (p) => <PlanStatus status={p.status} /> },
            ]} />
          )}
        </Data>
      </Panel>
    </>
  )
}
