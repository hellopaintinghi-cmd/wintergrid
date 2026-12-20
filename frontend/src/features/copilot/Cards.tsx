import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Bars } from '@/components/charts'
import { cx, Metric, Status } from '@/components/ui'
import type { CopilotCard, CopilotSource } from '@/types/api'
import { num, stamp } from '@/utils/format'

const BASIS: Record<CopilotSource['basis'], string> = {
  observation: 'Measured', inventory: 'Current stock', synthetic_estimate: 'Synthetic estimate', forecast: 'Forecast', scenario: 'Simulation', proposed_plan: 'Proposed plan', approved_plan: 'Approved plan', completed: 'Completed', operations: 'Current operations',
}
const one = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })
const show = (v: unknown) => (typeof v === 'number' ? (Number.isInteger(v) ? num(v) : one.format(v)) : String(v ?? '–'))
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
const when = (s: string) => (s.length === 10 ? s : stamp(s))

/** Every card says what kind of value it shows and where it comes from. */
function Source({ s }: { s: CopilotSource }) {
  const more = [s.label, s.horizon_hours && `${s.horizon_hours} hours`, s.reference, s.as_of && when(s.as_of)].filter(Boolean).join(', ')
  return <p className="text-xs text-slate"><span className={cx('mr-1.5 rounded px-1.5 py-0.5 font-bold text-navy', s.basis === 'scenario' || s.basis === 'synthetic_estimate' ? 'bg-lavender' : 'bg-ice')}>{BASIS[s.basis]}</span><span className="break-words">{more}</span></p>
}
const COLORS = ['#3676CF', '#159B83', '#7A62C9']

function Body({ card: c, narrow }: { card: CopilotCard; narrow?: boolean }) {
  if (c.type === 'metrics')
    return <dl className={cx('grid grid-cols-2 gap-x-5 gap-y-3', !narrow && 'sm:grid-cols-3')}>{c.items.map((m) => <Metric key={String(m.label)} label={String(m.label)} value={show(m.value)} unit={m.unit as string | undefined} />)}</dl>
  if (c.type === 'list')
    return (
      <ul className="divide-y divide-line/70">
        {c.items.map((m, i) => (
          <li key={i} className="py-2.5 first:pt-0 last:pb-0">
            <Status tone={(m.tone as 'info') ?? 'neutral'}><span className="whitespace-normal">{String(m.title)}</span></Status>
            <p className="mt-0.5 text-sm text-slate">{String(m.text)}</p>
            {typeof m.to === 'string' && m.to.startsWith('/app/') && <Link to={m.to} className="mt-1 inline-flex items-center gap-1 text-sm font-semibold text-action-deep hover:underline">Go there<ArrowRight className="size-3.5" aria-hidden /></Link>}
          </li>
        ))}
      </ul>
    )
  const [head, ...rest] = c.columns as { key: string; label: string; numeric?: boolean }[]
  if (c.type === 'bars')
    return <Bars label={c.title} layout="vertical" height={c.rows.length * (rest.length > 1 ? 46 : 32) + (rest.length > 1 ? 66 : 40)} x={head.key} data={c.rows as Record<string, number>[]} format={(n) => show(n)} series={rest.map((r, i) => ({ key: r.key, name: r.label, color: COLORS[i] }))} />
  return (
    <div className="-mx-4 overflow-x-auto" tabIndex={0} role="region" aria-label={c.title}>
      <table className="w-full text-sm">
        <thead><tr className="border-b border-line text-xs text-slate">{[head, ...rest].map((k) => <th key={k.key} scope="col" className={cx('px-2 py-1.5 align-bottom font-semibold first:pl-4 last:pr-4', k.numeric ? 'text-right' : 'text-left')}>{k.label}</th>)}</tr></thead>
        <tbody>{c.rows.map((r, i) => <tr key={i} className="border-b border-line/70 last:border-0">{[head, ...rest].map((k) => <td key={k.key} className={cx('px-2 py-2 first:pl-4 last:pr-4', k.numeric && 'num text-right whitespace-nowrap')}>{k === head ? cap(show(r[k.key])) : show(r[k.key])}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}

export function Card({ card, narrow }: { card: CopilotCard; narrow?: boolean }) {
  return (
    <section className="min-w-0 rounded-xl border border-line bg-white px-4 py-3.5">
      <h3 className="mb-2.5 text-sm font-bold">{card.title}{card.unit && <span className="ml-1.5 font-normal text-slate">({card.unit})</span>}</h3>
      <Body card={card} narrow={narrow} />
      <div className="mt-3 space-y-1.5">{card.note && <p className="text-xs text-slate">{card.note}</p>}<Source s={card.source} /></div>
    </section>
  )
}
export const Cards = ({ cards, narrow }: { cards: CopilotCard[]; narrow?: boolean }) => (
  <div className={cx('grid items-start gap-3', !narrow && cards.length > 1 && 'xl:grid-cols-2')}>{cards.map((c, i) => <Card key={i} card={c} narrow={narrow} />)}</div>
)
