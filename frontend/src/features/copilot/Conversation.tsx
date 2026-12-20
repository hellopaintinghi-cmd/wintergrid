import { ArrowUp, CheckCircle2, Loader2, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useJobs, useWrite } from '@/api/hooks'
import { btn, Button, cx, Dialog, ErrorState, Notice } from '@/components/ui'
import { JobRow } from '@/features/planning/JobList'
import type { CopilotAction, CopilotAnswer, Job, Page } from '@/types/api'
import { Cards } from './Cards'
import { useCopilot, type Exchange } from './store'

const Progress = ({ id }: { id: string }) => { const j = useJobs().data?.items.find((x) => x.job_id === id); return j ? <JobRow job={j} /> : <li className="px-4 py-3 text-sm text-slate">Waiting for the calculation to appear.</li> }

/** A proposal does nothing until it is confirmed here. The server runs its own stored copy, not values from this page. */
function Action({ action }: { action: CopilotAction }) {
  const [open, setOpen] = useState(false)
  const run = useWrite<Page<Job>>({ quiet: true, done: 'The calculation has started.', onDone: () => setOpen(false) })
  return (
    <section aria-label="Proposed action" className="rounded-xl border-2 border-action/40 bg-white px-4 py-3.5">
      <p className="text-xs font-bold text-action-deep">{run.data ? 'Confirmed by you' : 'Suggestion, not started'}</p>
      <h3 className="mt-0.5 font-bold">{action.title}</h3>
      <dl className="mt-2 grid gap-x-5 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">{action.details.map((d) => <div key={d.label} className="contents"><dt className="text-slate">{d.label}</dt><dd className="font-semibold max-sm:mb-1">{d.value}</dd></div>)}</dl>
      {run.data ? <ul className="-mx-4 mt-2 divide-y divide-line/70 border-t border-line">{run.data.items.map((j) => <Progress key={j.job_id} id={j.job_id} />)}</ul> : <Button className="mt-3" onClick={() => setOpen(true)}>Review and start</Button>}
      <Dialog open={open} onClose={() => setOpen(false)} title={`${action.title}?`} footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Not now</Button><Button busy={run.isPending} onClick={() => run.mutate({ path: `/copilot/actions/${action.action_id}/confirm` })}>Start calculation</Button></>}>
        <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-1.5 text-sm">{action.details.map((d) => <div key={d.label} className="contents"><dt className="text-slate">{d.label}</dt><dd className="font-semibold">{d.value}</dd></div>)}</dl>
        <p className="mt-3 text-sm">{action.effect}</p>
        {run.error && <Notice tone="bad" title="Not started">{run.error.message}</Notice>}
      </Dialog>
    </section>
  )
}

function Answer({ a, narrow, last }: { a: CopilotAnswer; narrow?: boolean; last: boolean }) {
  const { ask, busy } = useCopilot()
  return (
    <div className="space-y-3">
      {a.notice && <Notice tone="warn">{a.notice}</Notice>}
      <div className="max-w-[72ch] space-y-3 text-[0.95rem] whitespace-pre-line">{a.text}</div>
      {a.actions.map((x) => <Action key={x.action_id} action={x} />)}
      <Cards cards={a.cards} narrow={narrow} />
      {a.links.length > 0 && <div className="flex flex-wrap gap-2">{a.links.map((l) => <Link key={l.to} to={l.to} className={btn('secondary')}>{l.label}</Link>)}</div>}
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate">
        <span className="font-semibold">{a.mode === 'ai' ? `Text written by an AI model (${a.model}). Check it against the cards.` : 'Built by fixed rules, no AI model was used.'}</span>
        {a.tools.map((t, i) => <span key={i} className="inline-flex items-center gap-1" title={t.error ?? undefined}>{t.status === 'ok' ? <CheckCircle2 className="size-3.5 text-teal-ink" aria-hidden /> : <XCircle className="size-3.5 text-red-ink" aria-hidden />}{t.label}{t.status === 'error' && <span className="sr-only"> failed</span>}</span>)}
        <span className="num">{(a.latency_ms / 1000).toFixed(1)} s</span>
      </p>
      {last && a.suggestions.length > 0 && <Suggestions list={a.suggestions} pick={(s) => void ask(s)} disabled={busy} />}
    </div>
  )
}

export const Suggestions = ({ list, pick, disabled }: { list: string[]; pick: (s: string) => void; disabled?: boolean }) => (
  <ul aria-label="Suggested questions" className="flex flex-wrap gap-2">{list.map((s) => <li key={s}><button type="button" disabled={disabled} onClick={() => pick(s)} className="min-h-9 rounded-lg bg-ice/70 px-3 py-1.5 text-left text-sm font-semibold text-action-deep transition-colors hover:bg-ice disabled:text-slate">{s}</button></li>)}</ul>
)

function Item({ x, narrow, last }: { x: Exchange; narrow?: boolean; last: boolean }) {
  const retry = useCopilot((s) => s.retry)
  return (
    <article aria-label={x.question} className="border-t border-line pt-5 first:border-0 first:pt-0">
      <h2 className={cx('mb-2 font-bold', narrow ? 'text-base' : 'text-lg')}>{x.question}</h2>
      {x.answer ? <Answer a={x.answer} narrow={narrow} last={last} /> : x.error ? <ErrorState error={x.error} retry={() => void retry(x.id)} /> : <p role="status" className="flex items-center gap-2 py-2 text-sm text-slate"><Loader2 className="size-4 animate-spin" aria-hidden />Reading WinterGrid data</p>}
    </article>
  )
}

export function Conversation({ narrow }: { narrow?: boolean }) {
  const items = useCopilot((s) => s.items)
  const end = useRef<HTMLDivElement>(null)
  const last = items.at(-1)
  // Show the start of the newest question, so a long answer is read from the top.
  useEffect(() => { end.current?.querySelector('article:last-child')?.scrollIntoView({ block: 'start', behavior: 'smooth' }) }, [last?.id])
  return <div ref={end} aria-live="polite" className="space-y-7 [&>article]:scroll-mt-16 lg:[&>article]:scroll-mt-6">{items.map((x) => <Item key={x.id} x={x} narrow={narrow} last={x === last} />)}</div>
}

export function Ask({ autoFocus }: { autoFocus?: boolean }) {
  const { ask, busy } = useCopilot()
  const [text, setText] = useState('')
  const send = () => { if (text.trim() && !busy) { void ask(text); setText('') } }
  return (
    <form onSubmit={(e) => { e.preventDefault(); send() }} className="flex items-end gap-2 rounded-xl border border-line bg-white p-2 shadow-float focus-within:border-action">
      <textarea rows={1} value={text} maxLength={1000} autoFocus={autoFocus} aria-label="Your question" placeholder="Ask about need, stock or plans" onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() } }} className="field-sizing-content max-h-32 min-h-10 min-w-0 flex-1 resize-none bg-transparent px-2 py-2 text-sm outline-none placeholder:text-slate" />
      <button type="submit" aria-label="Ask" disabled={busy || !text.trim()} className="grid size-10 shrink-0 place-items-center rounded-lg bg-action text-white transition-colors hover:bg-action-deep disabled:bg-slate/40"><ArrowUp className="size-5" aria-hidden /></button>
    </form>
  )
}
