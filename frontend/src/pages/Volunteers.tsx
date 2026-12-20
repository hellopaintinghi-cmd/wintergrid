import { useState } from 'react'
import { useVolunteers } from '@/api/hooks'
import { Data, Empty, Metric, PageHeader, Panel, Segmented, Status, Table } from '@/components/ui'
import { num, words } from '@/utils/format'

export default function Volunteers() {
  const q = useVolunteers()
  const [show, setShow] = useState<'available' | 'busy' | 'all'>('available')
  return (
    <>
      <PageHeader title="Volunteers" text="Who can help now. Names and home addresses are not shown on purpose." />
      <Data query={q} rows={8}>
        {(d) => {
          const rows = d.items.filter((v) => show === 'all' || (show === 'busy' ? v.active_loads > 0 : v.status === 'available'))
          const free = d.items.filter((v) => v.status === 'available')
          return (
            <div className="space-y-5">
              <Panel><dl className="grid grid-cols-2 gap-5 sm:grid-cols-4"><Metric label="Available" value={num(free.length)} note={`of ${d.count}`} /><Metric label="With a load" value={num(d.items.filter((v) => v.active_loads).length)} /><Metric label="With a motor vehicle" value={num(free.filter((v) => !/bicycle|foot|none|walk/i.test(v.vehicle_type)).length)} note="among the available" /><Metric label="Carrying capacity" value={num(free.reduce((a, v) => a + v.vehicle_capacity_units, 0))} note="load units per trip" /></dl></Panel>
              <Panel flush title="List" aside={<Segmented small label="Show" value={show} onChange={setShow} options={[{ value: 'available', label: 'Available' }, { value: 'busy', label: 'With a load' }, { value: 'all', label: 'All' }]} />}>
                {rows.length === 0 ? <Empty title="No volunteer in this group" /> : <Table label="Volunteers" rows={rows} id={(v) => v.volunteer_id} columns={[
                  { head: 'Volunteer', cell: (v) => <span className="font-semibold">{v.volunteer_id}</span> }, { head: 'Home zone', cell: (v) => v.home_zone_id }, { head: 'Vehicle', cell: (v) => words(v.vehicle_type) }, { head: 'Capacity', right: true, cell: (v) => num(v.vehicle_capacity_units) }, { head: 'Usual time', hide: true, cell: (v) => words(v.availability) },
                  { head: 'Loads', right: true, cell: (v) => v.active_loads }, { head: 'Status', cell: (v) => <Status tone={v.status === 'available' ? 'ok' : 'neutral'}>{words(v.status)}</Status> },
                ]} />}
              </Panel>
            </div>
          )
        }}
      </Data>
    </>
  )
}
