import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, ApiError, newKey } from '@/api/client'
import { Button, Data, Notice, PageHeader, Panel, Provenance, Status, Table } from '@/components/ui'
import type { AuditEntry, Ledger, Page, Reservation } from '@/types/api'
import { describe, num, time, words } from '@/utils/format'

interface Claim { who: string; qty: number; ok: boolean; ms: number; text: string }
interface Run { centre: string; claims: Claim[]; stock: Ledger }

/** Creates an isolated test stock, then sends both claims at the same moment through the normal reservation endpoint. */
export async function race(): Promise<Run> {
  const lab = await api<{ centre_id: string }>('/demo/sandbox', { method: 'POST', body: { blankets: 100 } })
  const t0 = performance.now()
  const claim = async (who: string, qty: number): Promise<Claim> => {
    try {
      await api<Reservation>('/reservations', { method: 'POST', key: newKey(), body: { centre_id: lab.centre_id, items: { blankets: qty }, note: `Stock safety demo, ${who}` } })
      return { who, qty, ok: true, ms: performance.now() - t0, text: `${qty} blankets reserved.` }
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) return { who, qty, ok: false, ms: performance.now() - t0, text: `${e.message.replace(lab.centre_id, 'The test stock')}.` }
      throw e
    }
  }
  const pair: [string, number][] = Math.random() < 0.5 ? [['Team A', 70], ['Team B', 50]] : [['Team B', 50], ['Team A', 70]]
  const claims = await Promise.all(pair.map(([w, q]) => claim(w, q)))
  const stock = (await api<Page<Ledger>>(`/centres/${lab.centre_id}/inventory`)).items[0]
  return { centre: lab.centre_id, claims: claims.sort((a, b) => a.who.localeCompare(b.who)), stock }
}

export default function Concurrency() {
  const [run, setRun] = useState<Run | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const audit = useQuery({ queryKey: ['lab-audit', run?.centre], queryFn: () => api<Page<AuditEntry>>(`/audit?entity=centre&entity_id=${run!.centre}&limit=20`), enabled: !!run })
  const go = async () => { setBusy(true); setError(null); try { setRun(await race()) } catch (e) { setError(e instanceof Error ? e.message : 'Failed') } finally { setBusy(false) } }
  return (
    <>
      <PageHeader title="Stock safety demo" text="Two teams ask for the same blankets at the same moment. Only what exists can be promised.">
        <Button busy={busy} onClick={() => void go()}>{run ? 'Run again' : 'Send both requests'}</Button>
      </PageHeader>
      <Provenance kind="demonstration">Uses a separate test stock of 100 blankets. Operational stock is never touched.</Provenance>
      {error && <Notice tone="bad">{error}</Notice>}
      <div className="mt-5 grid gap-5 md:grid-cols-[1fr_auto_1fr] md:items-stretch">
        {([['Team A', 70], ['Team B', 50]] as const).map(([who, qty], i) => {
          const c = run?.claims.find((x) => x.who === who)
          return (
            <Panel key={who} className={i ? 'md:order-3' : ''} title={who} aside="asks for">
              <p className="num text-4xl font-extrabold">{qty} <span className="text-base font-semibold text-slate">blankets</span></p>
              <div className="mt-4 min-h-16 text-sm" aria-live="polite">{busy ? 'Waiting for the server' : c ? <><Status tone={c.ok ? 'ok' : 'bad'}>{c.ok ? 'Reserved' : 'Refused'}</Status><p className="mt-1 text-slate">{c.text} Answer after {num(c.ms)} ms.</p></> : <span className="text-slate">Not sent yet</span>}</div>
            </Panel>
          )
        })}
        <div className="flex flex-col items-center justify-center px-4 text-center md:order-2">
          <p className="text-sm text-slate">Test stock</p><p className="num text-5xl font-extrabold">{run ? num(run.stock.available) : 100}</p><p className="text-sm text-slate">{run ? `left, ${num(run.stock.reserved)} reserved` : 'blankets'}</p>
        </div>
      </div>
      {run && (
        <div className="mt-5 space-y-5">
          <Notice tone={run.stock.available >= 0 && run.claims.filter((c) => c.ok).length === 1 ? 'ok' : 'bad'} title={`${num(run.stock.available)} + ${num(run.stock.reserved)} = ${num(run.stock.available + (run.stock.reserved ?? 0))}`}>{run.claims.filter((c) => c.ok).length === 1 ? 'Nothing was promised twice. The refused team knows at once and can ask another centre.' : 'Unexpected result. Please check the audit records.'}</Notice>
          <Panel flush title="What the server recorded"><Data query={audit} rows={3}>{(d) => <Table label="Audit records" rows={[...d.items].reverse()} id={(a) => a.audit_id} columns={[{ head: 'Time', cell: (a) => time(a.at) }, { head: 'Event', cell: (a) => <span className="font-semibold">{words(a.action)}</span> }, { head: 'Details', cell: (a) => <span className="text-slate">{describe(a)}</span> }]} />}</Data></Panel>
          <p className="max-w-[75ch] text-sm text-slate">Each reservation is one database transaction with the condition “available is at least the amount asked for”. If two arrive together, the database accepts one and refuses the other. Which team wins can differ from run to run.</p>
        </div>
      )}
    </>
  )
}
