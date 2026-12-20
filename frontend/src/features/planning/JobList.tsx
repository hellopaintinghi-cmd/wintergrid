import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useJobs, useWrite } from '@/api/hooks'
import { Button, Data, Empty, Status, btn } from '@/components/ui'
import type { Job } from '@/types/api'
import { ago, duration, STRATEGY, words } from '@/utils/format'

const TONE = { queued: 'neutral', running: 'info', completed: 'ok', failed: 'bad', cancelled: 'neutral' } as const
function useNow(on: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { if (!on) return; const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [on])
  return now
}
/** Real job state from the server: stage names and elapsed time, no invented percentage. */
export function JobRow({ job }: { job: Job }) {
  const open = job.status === 'queued' || job.status === 'running'
  const now = useNow(open)
  const cancel = useWrite({ done: 'The calculation was cancelled.' })
  const plan = job.result?.plan_id
  return (
    <li className="flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-3 sm:px-5">
      <div className="min-w-0 flex-1 basis-52">
        <p className="text-sm font-semibold">{job.kind === 'reallocation' ? 'Plan change' : `${STRATEGY[job.params.strategy ?? 'balanced']?.name ?? ''} plan, ${job.params.horizon ?? 72} h`}{job.params.scenario && <span className="font-normal text-slate"> for a simulation</span>}</p>
        <p className="text-xs text-slate">{ago(job.created_at, now)}{job.attempts > 1 && `, attempt ${job.attempts}`}</p>
      </div>
      <div className="min-w-40 text-sm" aria-live="polite">
        <Status tone={TONE[job.status]}>{words(job.status)}</Status>
        <p className="text-xs text-slate">{open ? `${words(job.stage)}, ${duration(Math.max(0, (now - Date.parse(job.started_at ?? job.created_at)) / 1000))}` : job.status === 'failed' ? (job.error?.message ?? 'Unknown reason') : job.seconds ? `took ${duration(job.seconds)}` : ''}</p>
      </div>
      {open && <Button variant="secondary" busy={cancel.isPending} onClick={() => cancel.mutate({ path: `/optimization/jobs/${job.job_id}/cancel` })}>Cancel</Button>}
      {job.status === 'completed' && (plan ? <Link to={job.kind === 'reallocation' ? `/app/reallocation?id=${plan}` : `/app/plans/${plan}`} className={btn('secondary')}>Open result</Link> : <span className="max-w-64 text-sm text-slate">{job.result?.explanation ?? 'No better plan was found. The current plan stays.'}</span>)}
    </li>
  )
}
export function JobList({ kind, limit = 6 }: { kind?: Job['kind']; limit?: number }) {
  const q = useJobs()
  return <Data query={q} rows={3} empty={(d) => !d.items.some((j) => !kind || j.kind === kind) && <Empty title="No calculations yet" />}>{(d) => <ul className="divide-y divide-line/70">{d.items.filter((j) => !kind || j.kind === kind).slice(0, limit).map((j) => <JobRow key={j.job_id} job={j} />)}</ul>}</Data>
}
