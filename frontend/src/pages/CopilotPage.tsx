import { useBriefing, useCapabilities } from '@/api/hooks'
import { Button, cx, Data, Loading, PageHeader } from '@/components/ui'
import { Cards } from '@/features/copilot/Cards'
import { Ask, Conversation, Suggestions } from '@/features/copilot/Conversation'
import { useCopilot } from '@/features/copilot/store'
import { stamp } from '@/utils/format'

function Briefing() {
  const q = useBriefing()
  return (
    <Data query={q} rows={8}>
      {(b) => (
        <article aria-label={b.title}>
          <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4"><h2 className="text-lg font-bold">{b.title}</h2><p className="text-xs text-slate">{stamp(b.generated_at)}. Built by fixed rules, no AI model was used.</p></div>
          <div className="space-y-6">
            {b.sections.map((s) => (
              <section key={s.title} className={cx('grid gap-3', s.cards.length > 0 && 'lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:gap-8')}>
                <div><h3 className="font-bold">{s.title}</h3>{s.title === 'Recommended actions' ? <p className="mt-1 text-sm text-slate">Suggestions from fixed rules. A coordinator decides.</p> : <p className="mt-1 max-w-[68ch] text-sm">{s.text}</p>}</div>
                {s.cards.length > 0 && <Cards cards={s.cards} narrow />}
              </section>
            ))}
          </div>
        </article>
      )}
    </Data>
  )
}

export default function CopilotPage() {
  const cap = useCapabilities()
  const { items, ask, busy, reset } = useCopilot()
  return (
    <>
      <PageHeader title="Copilot" text={cap.data?.mode === 'ai' ? `Answers come from WinterGrid data. The text is written by ${cap.data.model}. It can draft a calculation but never approves or changes anything.` : cap.data ? 'Answers come from WinterGrid data. No AI model is connected, so fixed rules choose the data and the wording.' : 'Answers come from WinterGrid data.'}>
        {items.length > 0 && <Button variant="secondary" onClick={reset}>Back to briefing</Button>}
      </PageHeader>
      <div className="max-w-5xl">
        {items.length > 0 ? <Conversation /> : <>{cap.data ? <div className="mb-7"><Suggestions list={cap.data.suggestions} pick={(s) => void ask(s)} disabled={busy} /></div> : !cap.error && <Loading rows={1} />}<Briefing /></>}
        <div className="sticky bottom-0 z-10 mt-6 bg-gradient-to-t from-frost from-70% to-transparent pt-6 pb-4"><Ask /></div>
      </div>
    </>
  )
}
