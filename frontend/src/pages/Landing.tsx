import { ArrowRight } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useSession } from '@/auth/session'
import { Brand } from '@/components/Brand'
import { btn } from '@/components/ui'
import { config } from '@/config'
import { CityMap } from '@/features/landing/CityMap'
import { pct } from '@/utils/format'

interface Results { scenario: string; methods: Record<string, { coverage: number; worst_zone: number; critical: number }> }
const METHODS: [string, string][] = [['fcfs', 'First come, first served'], ['nearest_centre', 'Nearest centre only'], ['proportional', 'Proportional shares'], ['balanced', 'WinterGrid, Balanced']]

function Evidence() {
  const [r, setR] = useState<Results | null>(null)
  useEffect(() => { fetch('/geo/results.json').then((x) => x.json()).then(setR).catch(() => {}) }, [])
  if (!r) return null
  return (
    <section className="mx-auto grid max-w-6xl gap-10 px-5 py-20 sm:px-8 lg:grid-cols-[5fr_7fr] lg:items-center">
      <div>
        <h2 className="text-2xl font-bold sm:text-3xl">The same stock can leave a zone with nothing</h2>
        <p className="mt-4 max-w-[52ch] text-slate">In a simulated severe cold wave there is not enough for everyone. Most methods hand out about the same total. The difference is who is left behind.</p>
        <p className="mt-3 max-w-[52ch] text-slate">Simple proportional shares are also fair here, and slightly better for the worst zone. WinterGrid adds what a formula cannot: routes, vehicles, opening hours and safe stock reservations for that fair split.</p>
      </div>
      <figure>
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate"><th className="pb-3 font-semibold">Method</th><th className="pb-3 font-semibold">Need met in the worst-served zone</th><th className="pb-3 text-right font-semibold">City total</th></tr></thead>
          <tbody>
            {METHODS.map(([k, name]) => {
              const m = r.methods[k]
              return (
                <tr key={k} className="border-t border-line">
                  <th scope="row" className="py-3.5 pr-4 text-left font-semibold">{name}</th>
                  <td className="w-1/2 py-3.5"><span className="flex items-center gap-3"><span className="h-3 flex-1 rounded-sm bg-ice"><span className={`block h-full rounded-sm ${k === 'balanced' ? 'bg-action' : 'bg-slate/50'}`} style={{ width: pct(m.worst_zone, 1) }} /></span><span className="num w-11 text-right font-bold">{pct(m.worst_zone)}</span></span></td>
                  <td className="num py-3.5 pl-4 text-right">{pct(m.coverage)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        <figcaption className="mt-4 text-sm text-slate">{r.scenario}. A simulation result, not a delivered relief operation.</figcaption>
      </figure>
    </section>
  )
}

const STEPS: [string, string, string][] = [
  ['Predict', 'See demand up to 72 hours ahead', 'Forecasts for blankets, food, warm clothing and shelter beds in 30 zones, each with its range of uncertainty and the reasons behind it.'],
  ['Distribute', 'Plan who gets what, and from where', 'A solver weighs coverage against fairness, checks vehicles and opening hours, and shows what each choice gives up. A person approves every plan.'],
  ['Deliver', 'Follow each load to the door', 'Volunteers claim a load, pick it up and hand it over with a code. When needs change, WinterGrid proposes a revision and protects loads already on the road.'],
]

export default function Landing() {
  const user = useSession((s) => s.user)
  useEffect(() => { document.title = 'WinterGrid · Because warmth shouldn’t be a matter of luck' }, [])
  const enter = user ? { to: '/app', text: 'Open WinterGrid' } : { to: '/login', text: config.authMode === 'dev' ? 'Explore the demo' : 'Sign in' }
  return (
    <div className="bg-frost">
      <div className="relative overflow-hidden bg-gradient-to-b from-[#d9e8fa] via-ice to-frost">
        <header className="relative z-10 mx-auto flex max-w-7xl items-center justify-between px-5 py-5 sm:px-8">
          <Brand /><Link to={enter.to} className={btn('secondary')}>{user ? 'Open' : 'Sign in'}</Link>
        </header>
        <div className="mx-auto grid max-w-7xl px-5 sm:px-8 lg:min-h-[620px] lg:grid-cols-2">
          <div className="relative z-10 pt-10 pb-8 lg:pt-24">
            <p className="font-semibold text-action-deep">Because warmth shouldn’t be a matter of luck.</p>
            <h1 className="mt-4 text-[2.6rem] leading-[1.08] font-extrabold tracking-[-0.035em] sm:text-6xl">Prepare before the cold arrives.</h1>
            <p className="mt-6 max-w-[46ch] text-lg text-navy/80">Predict winter relief demand, distribute resources fairly, and coordinate every delivery through one intelligent platform.</p>
            <Link to={enter.to} className={btn('primary', 'mt-8 min-h-12 px-6 text-base')}>{enter.text}<ArrowRight className="size-4" aria-hidden /></Link>
          </div>
          <figure className="relative -mx-5 h-[380px] [mask-image:linear-gradient(to_bottom,transparent,#000_12%,#000_82%,transparent)] sm:-mx-8 lg:absolute lg:inset-y-0 lg:right-0 lg:mx-0 lg:h-auto lg:w-[56%] lg:[mask-image:linear-gradient(to_right,transparent,#000_30%),linear-gradient(to_bottom,#000_80%,transparent)] lg:[mask-composite:intersect]"><CityMap /></figure>
        </div>
      </div>
      <p className="mx-auto max-w-7xl px-5 text-right text-xs text-slate sm:px-8">Prayagraj. Rivers and roads © OpenStreetMap contributors. Zones are a demonstration grid, routes are from a simulated plan.</p>

      <section className="mx-auto max-w-6xl px-5 pt-24 pb-16 sm:px-8">
        <h2 className="max-w-[24ch] text-2xl font-bold sm:text-3xl">Relief often starts after the coldest night</h2>
        <div className="mt-5 grid gap-x-12 gap-y-4 text-slate md:grid-cols-2">
          <p className="max-w-[58ch]">Donations collect where giving is easy, not where the need is. Shelters ask when shelves are already empty, and two teams can promise the same blankets to different people.</p>
          <p className="max-w-[58ch]">A cold wave is visible days ahead in the weather. WinterGrid turns that warning into expected need per zone, so stock can move before the temperature drops.</p>
        </div>
      </section>

      <section className="border-y border-line bg-white">
        <ol className="mx-auto grid max-w-6xl gap-10 px-5 py-16 sm:px-8 md:grid-cols-3">
          {STEPS.map(([verb, title, text]) => (
            <li key={verb}><p className="text-sm font-bold text-action-deep">{verb}</p><h3 className="mt-1.5 text-lg font-bold">{title}</h3><p className="mt-2 text-slate">{text}</p></li>
          ))}
        </ol>
      </section>

      <Evidence />

      <section className="bg-navy text-white">
        <div className="mx-auto grid max-w-6xl gap-10 px-5 py-16 sm:px-8 md:grid-cols-2">
          <div>
            <h2 className="text-2xl font-bold">Built for decisions people stay responsible for</h2>
            <p className="mt-4 max-w-[54ch] text-white/80">Scores set planning priority. They never refuse anyone help. Every plan needs a coordinator’s approval, every stock movement is recorded, and simulations are always labelled.</p>
            <p className="mt-3 max-w-[54ch] text-white/80">This is a prototype. Weather and roads are real data. Demand, stock, shelters and volunteers are synthetic, and no real relief has been delivered with it yet.</p>
          </div>
          <div>
            <h2 className="text-2xl font-bold">Ready for AWS</h2>
            <p className="mt-4 max-w-[54ch] text-white/80">The backend is written for Lambda, API Gateway, DynamoDB, SQS, S3 and Cognito, with Amplify Hosting for this interface. It is defined as one template. {config.authMode === 'cognito' ? 'This website uses that deployment, with synthetic data.' : 'The same code runs on a laptop, which is how this demonstration works today.'}</p>
          </div>
        </div>
      </section>
      <footer className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5 py-8 text-sm text-slate sm:px-8"><Brand /><Link to={enter.to} className="font-semibold text-action-deep hover:underline">{enter.text}</Link></footer>
    </div>
  )
}
