import type { UseQueryResult } from '@tanstack/react-query'
import { AlertTriangle, Check, CheckCircle2, ChevronDown, CircleDashed, Info, Loader2, OctagonAlert, WifiOff, X, XCircle } from 'lucide-react'
import { cloneElement, useEffect, useId, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactElement, type ReactNode, type SelectHTMLAttributes } from 'react'
import { ApiError } from '@/api/client'
import { useToasts } from '@/store/ui'
import type { AssignmentStatus, Risk } from '@/types/api'
import { words } from '@/utils/format'

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(' ')

// ------------------------------------------------------------------ buttons and fields
const BTN = {
  primary: 'bg-action text-white hover:bg-action-deep disabled:bg-slate/40',
  secondary: 'border border-line bg-white text-navy hover:border-action/50 hover:bg-frost disabled:text-slate/60',
  ghost: 'text-action-deep hover:bg-ice disabled:text-slate/60',
  danger: 'bg-red-ink text-white hover:bg-red-ink/90 disabled:bg-slate/40',
}
export const btn = (v: keyof typeof BTN = 'primary', extra = '') =>
  cx('inline-flex min-h-10 items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold whitespace-nowrap transition-colors', BTN[v], extra)

export function Button({ variant = 'primary', busy, children, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof BTN; busy?: boolean }) {
  return (
    <button type="button" {...p} disabled={p.disabled || busy} aria-busy={busy || undefined} className={btn(variant, className)}>
      {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
      {children}
    </button>
  )
}

const CONTROL = 'block min-h-10 w-full rounded-lg border border-line bg-white px-3 py-2 text-sm text-navy placeholder:text-slate/70 hover:border-slate/50 aria-[invalid=true]:border-red-ink disabled:bg-frost'
export const Input = (p: InputHTMLAttributes<HTMLInputElement>) => <input {...p} className={cx(CONTROL, p.className)} />
export const Select = (p: SelectHTMLAttributes<HTMLSelectElement>) => (
  <span className="relative block">
    <select {...p} className={cx(CONTROL, 'appearance-none pr-9', p.className)} />
    <ChevronDown className="pointer-events-none absolute top-3 right-3 size-4 text-slate" aria-hidden />
  </span>
)

export function Field({ label, hint, error, children }: { label: string; hint?: ReactNode; error?: string; children: ReactElement<{ id?: string; 'aria-describedby'?: string; 'aria-invalid'?: boolean }> }) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-semibold">{label}</label>
      {cloneElement(children, { id, 'aria-describedby': error || hint ? `${id}-d` : undefined, 'aria-invalid': error ? true : undefined })}
      {(error || hint) && <p id={`${id}-d`} className={cx('mt-1 text-xs', error ? 'font-medium text-red-ink' : 'text-slate')}>{error ?? hint}</p>}
    </div>
  )
}

export function Segmented<V extends string | number>({ label, value, options, onChange, small }: { label: string; value: V; options: { value: V; label: string }[]; onChange: (v: V) => void; small?: boolean }) {
  return (
    <div role="group" aria-label={label} className="inline-flex max-w-full gap-0.5 overflow-x-auto rounded-lg bg-ice/70 p-0.5">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}
          className={cx('rounded-[7px] px-3 font-semibold whitespace-nowrap transition-colors', small ? 'min-h-8 text-xs' : 'min-h-9 text-sm', o.value === value ? 'bg-white text-navy shadow-sm' : 'text-slate hover:text-navy')}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ status
type Tone = 'neutral' | 'info' | 'ok' | 'warn' | 'bad'
const TONE: Record<Tone, string> = { neutral: 'text-slate', info: 'text-action-deep', ok: 'text-teal-ink', warn: 'text-amber-ink', bad: 'text-red-ink' }
const ICON = { neutral: CircleDashed, info: Info, ok: CheckCircle2, warn: AlertTriangle, bad: OctagonAlert }
export function Status({ tone, children, icon: I = ICON[tone] }: { tone: Tone; children: ReactNode; icon?: typeof Info }) {
  return <span className={cx('inline-flex items-center gap-1.5 text-sm font-semibold whitespace-nowrap', TONE[tone])}><I className="size-4 shrink-0" aria-hidden />{children}</span>
}
const RISK: Record<Risk, Tone> = { low: 'ok', moderate: 'info', high: 'warn', critical: 'bad' }
export const RiskLabel = ({ risk }: { risk: Risk }) => <Status tone={RISK[risk]}>{words(risk)}</Status>

const LOAD: Record<AssignmentStatus, [Tone, string]> = {
  proposed: ['neutral', 'Proposed'], available: ['info', 'Available'], claimed: ['info', 'Claimed'], pickup_confirmed: ['info', 'Picked up'], in_transit: ['warn', 'In transit'], delivered: ['ok', 'Delivered'], cancelled: ['neutral', 'Cancelled'], failed: ['bad', 'Failed'],
}
export const loadName = (s: AssignmentStatus) => LOAD[s][1]
export const LoadStatus = ({ status }: { status: AssignmentStatus }) => <Status tone={LOAD[status][0]} icon={status === 'cancelled' ? XCircle : undefined}>{LOAD[status][1]}</Status>
const PLAN: Record<string, [Tone, string]> = {
  pending_approval: ['warn', 'Waiting for approval'], reserving: ['info', 'Reserving stock'], approved: ['ok', 'Approved'], compensating: ['warn', 'Releasing stock'], failed: ['bad', 'Failed'], rejected: ['neutral', 'Rejected'], superseded: ['neutral', 'Replaced'], completed: ['ok', 'Completed'],
}
export const PlanStatus = ({ status }: { status: string }) => <Status tone={PLAN[status]?.[0] ?? 'neutral'}>{PLAN[status]?.[1] ?? words(status)}</Status>
export const shortageTone = (c: string): Tone => (c.startsWith('critical') ? 'bad' : c.startsWith('high') ? 'warn' : c.startsWith('potential') || c.startsWith('moderate') ? 'info' : 'ok')
const SHORT: Record<string, string> = { critical_shortage: 'Critical', high_shortage: 'High', moderate_shortage: 'Moderate', potential_shortage: 'Possible', adequately_supplied: 'Enough' }
export const ShortageLabel = ({ category }: { category: string }) => <Status tone={shortageTone(category)}>{SHORT[category] ?? words(category)}</Status>

/** The single place that says how real a number is. */
const KIND = { forecast: 'Forecast', simulation: 'Simulation', proposal: 'Proposal', approved: 'Approved plan', demonstration: 'Demonstration' }
export const Provenance = ({ kind, children }: { kind: keyof typeof KIND; children?: ReactNode }) => (
  <p className={cx('inline-flex items-start gap-2 text-sm', kind === 'simulation' || kind === 'demonstration' ? 'rounded-lg bg-lavender px-3 py-1.5' : 'text-slate')}>
    <span className="font-bold text-navy">{KIND[kind]}</span>{children && <span>{children}</span>}
  </p>
)

// ------------------------------------------------------------------ layout pieces
export function PageHeader({ title, children, text }: { title: string; text?: ReactNode; children?: ReactNode }) {
  useEffect(() => { document.title = `${title} · WinterGrid` }, [title])
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <h1 className="text-xl font-bold">{title}</h1>
        {text && <p className="mt-0.5 max-w-[70ch] text-sm text-slate">{text}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  )
}

export function Panel({ title, aside, children, className, flush }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; flush?: boolean }) {
  return (
    <section className={cx('min-w-0 rounded-xl border border-line bg-white', className)}>
      {title && (
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 pt-4 pb-2 sm:px-5">
          <h2 className="text-[0.95rem] font-bold">{title}</h2>
          {aside && <div className="text-sm text-slate">{aside}</div>}
        </div>
      )}
      <div className={flush ? 'pb-2' : cx('px-4 pb-4 sm:px-5 sm:pb-5', !title && 'pt-4 sm:pt-5')}>{children}</div>
    </section>
  )
}

export function Metric({ label, value, unit, note, tone }: { label: string; value: ReactNode; unit?: string; note?: ReactNode; tone?: Tone }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-slate">{label}</dt>
      <dd className={cx('num mt-0.5 text-2xl font-bold', tone && TONE[tone])}>{value}{unit && <span className="ml-1 text-sm font-semibold text-slate">{unit}</span>}</dd>
      {note && <dd className="text-xs text-slate">{note}</dd>}
    </div>
  )
}

export interface Column<R> { head: string; cell: (r: R) => ReactNode; right?: boolean; hide?: boolean }
export function Table<R>({ rows, columns, id, onRow, label, selected }: { rows: R[]; columns: Column<R>[]; id: (r: R) => string; onRow?: (r: R) => void; label: string; selected?: string | null }) {
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line text-left text-xs text-slate">
            {columns.map((c) => <th key={c.head} scope="col" className={cx('px-3 py-2 font-semibold whitespace-nowrap first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5', c.right && 'text-right', c.hide && 'max-md:hidden')}>{c.head}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={id(r)} onClick={onRow && (() => onRow(r))} className={cx('border-b border-line/70 last:border-0', onRow && 'cursor-pointer hover:bg-frost', selected === id(r) && 'bg-ice/60')}>
              {columns.map((c) => <td key={c.head} className={cx('px-3 py-2.5 first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5', c.right && 'text-right num', c.hide && 'max-md:hidden')}>{c.cell(r)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ------------------------------------------------------------------ states
export const Skeleton = ({ className }: { className?: string }) => <div aria-hidden className={cx('animate-pulse rounded-lg bg-ice/80', className)} />
export const Loading = ({ rows = 4, label = 'Loading' }: { rows?: number; label?: string }) => (
  <div role="status" aria-label={label} className="space-y-3 py-2">{Array.from({ length: rows }, (_, i) => <Skeleton key={i} className="h-9" />)}</div>
)
export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="px-4 py-8 text-center">
      <p className="font-semibold">{title}</p>
      {children && <p className="mx-auto mt-1 max-w-[48ch] text-sm text-slate">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}
export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const e = error instanceof ApiError ? error : null
  const off = e?.status === 0
  return (
    <div role="alert" className="px-4 py-8 text-center">
      {off ? <WifiOff className="mx-auto mb-2 size-6 text-slate" aria-hidden /> : <OctagonAlert className="mx-auto mb-2 size-6 text-red-ink" aria-hidden />}
      <p className="font-semibold">{off ? 'No connection to the server' : e?.status === 403 ? 'You do not have access to this' : e?.status === 404 ? 'Not found' : 'This could not be loaded'}</p>
      <p className="mx-auto mt-1 max-w-[52ch] text-sm text-slate">{e?.message ?? 'An unexpected error happened.'}{e?.correlationId && ` Reference: ${e.correlationId.slice(0, 8)}`}</p>
      {retry && e?.status !== 403 && <Button variant="secondary" className="mt-4" onClick={retry}>Try again</Button>}
    </div>
  )
}
/** Loading, error and data of a query in one place. Old data stays visible while a refresh fails. */
export function Data<D>({ query, children, rows, empty }: { query: Pick<UseQueryResult<D>, 'data' | 'error' | 'refetch' | 'isPending'>; children: (d: D) => ReactNode; rows?: number; empty?: (d: D) => ReactNode | false }) {
  if (query.data === undefined) return query.error ? <ErrorState error={query.error} retry={() => void query.refetch()} /> : <Loading rows={rows} />
  const none = empty?.(query.data)
  return (
    <>
      {query.error && <Notice tone="warn">The latest refresh failed. You are seeing the last data that was loaded.</Notice>}
      {none || children(query.data)}
    </>
  )
}
const NOTE: Record<Tone, string> = { neutral: 'bg-frost', info: 'bg-ice/70', ok: 'bg-teal/10', warn: 'bg-amber/15', bad: 'bg-red/10' }
export function Notice({ tone = 'info', title, children }: { tone?: Tone; title?: string; children?: ReactNode }) {
  const I = ICON[tone]
  return (
    <div role={tone === 'bad' ? 'alert' : undefined} className={cx('my-2 flex gap-2.5 rounded-lg px-3.5 py-2.5 text-sm', NOTE[tone])}>
      <I className={cx('mt-0.5 size-4 shrink-0', TONE[tone])} aria-hidden />
      <div className="min-w-0">{title && <p className="font-semibold">{title}</p>}{children}</div>
    </div>
  )
}

// ------------------------------------------------------------------ dialogs and toasts
export function Dialog({ open, onClose, title, children, footer, wide }: { open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])
  return (
    <dialog ref={ref} aria-labelledby={id} onClose={onClose} onMouseDown={(e) => e.target === ref.current && onClose()}
      className={cx('m-auto w-[calc(100%-2rem)] rounded-2xl bg-white p-0 text-navy shadow-float backdrop:bg-navy/40', wide ? 'max-w-2xl' : 'max-w-lg')}>
      {open && (
        <div className="flex max-h-[85dvh] flex-col">
          <div className="flex items-start justify-between gap-4 px-5 pt-5 pb-2">
            <h2 id={id} className="text-lg font-bold">{title}</h2>
            <button type="button" onClick={onClose} aria-label="Close" className="-m-2 grid size-10 place-items-center rounded-lg text-slate hover:bg-frost"><X className="size-5" /></button>
          </div>
          <div className="overflow-y-auto px-5 pb-5">{children}</div>
          {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-line px-5 py-3.5">{footer}</div>}
        </div>
      )}
    </dialog>
  )
}

export function Toasts() {
  const { list, drop } = useToasts()
  return (
    <div aria-live="polite" className="pointer-events-none fixed inset-x-4 top-4 z-50 flex flex-col items-end gap-2 sm:left-auto sm:w-96">
      {list.map((t) => (
        <div key={t.id} role={t.tone === 'error' ? 'alert' : 'status'} className="pointer-events-auto flex w-full items-start gap-2.5 rounded-xl border border-line bg-white px-4 py-3 text-sm shadow-float">
          {t.tone === 'ok' ? <Check className="mt-0.5 size-4 shrink-0 text-teal-ink" aria-hidden /> : t.tone === 'error' ? <OctagonAlert className="mt-0.5 size-4 shrink-0 text-red-ink" aria-hidden /> : <Info className="mt-0.5 size-4 shrink-0 text-action" aria-hidden />}
          <p className="min-w-0 flex-1 font-medium">{t.text}</p>
          <button type="button" aria-label="Dismiss" onClick={() => drop(t.id)} className="-m-1 p-1 text-slate hover:text-navy"><X className="size-4" /></button>
        </div>
      ))}
    </div>
  )
}
