import { zodResolver } from '@hookform/resolvers/zod'
import { Boxes, HeartHandshake, Map, Warehouse } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { z } from 'zod'
import { devSignIn, ROLE_NAME, useSession } from '@/auth/session'
import type { Challenge, Result } from '@/auth/cognito'
import { Brand } from '@/components/Brand'
import { HOME, navFor } from '@/components/layout/nav'
import { Button, Field, Input, Loading, Notice, Select } from '@/components/ui'
import { config } from '@/config'
import type { Role } from '@/types/api'

const seq = (p: string, n: number, w: number) => Array.from({ length: n }, (_, i) => `${p}${String(i + 1).padStart(w, '0')}`)
const DEMO: { role: Role; text: string; icon: typeof Map; ids: string[]; user: (id: string) => string; what: string }[] = [
  { role: 'coordinator', text: 'Sees the whole city, runs simulations and approves plans.', icon: Map, ids: ['1', '2'], user: (i) => `dev-coordinator-${i}`, what: 'Coordinator' },
  { role: 'centre_operator', text: 'Registers donations and hands loads to volunteers.', icon: Boxes, ids: seq('DC', 12, 2), user: (i) => `dev-operator-${i}`, what: 'Centre' },
  { role: 'shelter_manager', text: 'Reports occupancy, requests items and confirms deliveries.', icon: Warehouse, ids: seq('SH', 20, 2), user: (i) => `dev-shelter-${i}`, what: 'Shelter' },
  { role: 'volunteer', text: 'Claims a load and delivers it. Made for a phone.', icon: HeartHandshake, ids: seq('V', 150, 3), user: (i) => `dev-volunteer-${i}`, what: 'Volunteer' },
]
const message = (e: unknown) => (e instanceof Error ? e.message : 'Sign-in failed.')

function DemoLogin() {
  const [pick, setPick] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const go = async (role: string, user: string) => {
    setBusy(role); setError(null)
    try { await devSignIn(user) } catch (e) { setError(message(e)) } finally { setBusy(null) }
  }
  return (
    <>
      <h1 className="text-2xl font-bold">Choose a demo account</h1>
      <p className="mt-1.5 text-slate">This server runs in local demo mode, so no password is needed. All people, stock and needs are synthetic.</p>
      {error && <Notice tone="bad">{error}</Notice>}
      <ul className="mt-6 divide-y divide-line rounded-2xl border border-line bg-white">
        {DEMO.map((d) => {
          const id = pick[d.role] ?? d.ids[0]
          return (
            <li key={d.role} className="flex flex-wrap items-center gap-x-4 gap-y-3 p-4 sm:px-5">
              <d.icon className="size-5 shrink-0 text-action max-sm:hidden" aria-hidden />
              <div className="min-w-0 flex-1 basis-56"><h2 className="font-bold">{ROLE_NAME[d.role]}</h2><p className="text-sm text-slate">{d.text}</p></div>
              <div className="flex gap-2 max-sm:w-full">
                <div className="w-24"><Select aria-label={`${d.what} account`} value={id} onChange={(e) => setPick({ ...pick, [d.role]: e.target.value })}>{d.ids.map((i) => <option key={i}>{i}</option>)}</Select></div>
                <Button className="max-sm:flex-1" busy={busy === d.role} disabled={!!busy} onClick={() => go(d.role, d.user(id))} aria-label={`Sign in as ${ROLE_NAME[d.role]}`}>Sign in</Button>
              </div>
            </li>
          )
        })}
      </ul>
    </>
  )
}

const schema = z.object({ email: z.email('Enter your email address.'), password: z.string().min(1, 'Enter your password.') })
function CognitoLogin() {
  const start = useSession((s) => s.start)
  const [challenge, setChallenge] = useState<Challenge | null>(null)
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const f = useForm({ resolver: zodResolver(schema), defaultValues: { email: '', password: '' } })
  const run = async (fn: () => Promise<void>) => { setBusy(true); setError(null); try { await fn() } catch (e) { setError(message(e)) } finally { setBusy(false) } }
  const submit = f.handleSubmit((v) => run(async () => {
    await take(await (await import('@/auth/cognito')).signIn(v.email, v.password))
  }))
  const password = challenge?.kind === 'new_password'
  const take = async (r: Result) => { if ('token' in r) await start(r.token); else { setChallenge(r.challenge); setValue('') } }
  return (
    <>
      <h1 className="text-2xl font-bold">{challenge ? (password ? 'Choose a new password' : 'Enter your code') : 'Sign in'}</h1>
      {error && <Notice tone="bad">{error}</Notice>}
      {challenge ? (
        <form className="mt-6 space-y-4" onSubmit={(e) => { e.preventDefault(); void run(async () => { await take(await (await import('@/auth/cognito')).answer(value)) }) }}>
          {challenge.secret && <p className="text-sm">Add this key to your authenticator app, then enter the code it shows: <code className="font-bold break-all">{challenge.secret}</code></p>}
          <Field label={password ? 'New password' : 'Code from your authenticator app'}><Input autoFocus required value={value} onChange={(e) => setValue(e.target.value)} type={password ? 'password' : 'text'} inputMode={password ? undefined : 'numeric'} autoComplete={password ? 'new-password' : 'one-time-code'} /></Field>
          <Button type="submit" busy={busy} className="w-full">Continue</Button>
        </form>
      ) : (
        <form className="mt-6 space-y-4" onSubmit={submit} noValidate>
          <Field label="Email" error={f.formState.errors.email?.message}><Input type="email" autoComplete="username" {...f.register('email')} /></Field>
          <Field label="Password" error={f.formState.errors.password?.message}><Input type="password" autoComplete="current-password" {...f.register('password')} /></Field>
          <Button type="submit" busy={busy} className="w-full">Sign in</Button>
        </form>
      )}
    </>
  )
}

export default function Login() {
  const { status, notice, user } = useSession()
  const from = (useLocation().state as { from?: string } | null)?.from
  useEffect(() => { document.title = 'Sign in · WinterGrid' }, [])
  // Return to the page that asked for the sign-in, but only if this role may open it.
  if (status === 'signed_in' && user) return <Navigate to={from && navFor(user.role).some((n) => from === n.to || from.startsWith(`${n.to}/`)) ? from : HOME[user.role]} replace />
  return (
    <div className="min-h-dvh bg-gradient-to-b from-ice to-frost">
      <header className="mx-auto max-w-6xl px-5 py-5 sm:px-8"><Link to="/"><Brand /></Link></header>
      <main className={`mx-auto px-5 pt-6 pb-16 sm:pt-12 ${config.authMode === 'dev' ? 'max-w-2xl' : 'max-w-sm'}`}>
        {notice && <Notice tone="warn">{notice}</Notice>}
        {status === 'restoring' ? <Loading /> : config.authMode === 'dev' ? <DemoLogin /> : <CognitoLogin />}
      </main>
    </div>
  )
}
