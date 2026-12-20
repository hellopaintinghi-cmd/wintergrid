import { Compass, LogOut, Menu, X } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { useNotifications } from '@/api/hooks'
import { ROLE_NAME, useSession } from '@/auth/session'
import { Brand } from '@/components/Brand'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { cx, Loading } from '@/components/ui'
import { useCopilot } from '@/features/copilot/store'
import { Guide } from '@/features/guide/Guide'
import { useUi } from '@/store/ui'
import { HOME, navFor } from './nav'

/** Loaded on first use, because it brings the chart library. */
const CopilotPanel = lazy(() => import('@/features/copilot/CopilotPanel'))

export function Shell() {
  const user = useSession((s) => s.user)!
  const signOut = useSession((s) => s.signOut)
  const { guide, set } = useUi()
  const [open, setOpen] = useState(false)
  const copilot = useCopilot((s) => s.open)
  const loc = useLocation()
  const main = useRef<HTMLElement>(null)
  const items = navFor(user.role)
  const unread = useNotifications().data?.pages.flatMap((p) => p.items).filter((n) => !n.read).length ?? 0
  const full = user.role === 'coordinator'

  useEffect(() => { main.current?.focus({ preventScroll: true }); window.scrollTo(0, 0) }, [loc.pathname])
  useEffect(() => {
    if (!open) return
    const k = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [open])

  const badge = unread > 0 && <span className="num ml-auto rounded-full bg-action px-1.5 text-xs leading-5 font-bold text-white" aria-label={`${unread} unread`}>{unread > 49 ? '49+' : unread}</span>
  const nav = (
    <nav aria-label="Main" className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4" onClick={() => setOpen(false)}>
      {items.map((n) => (
        <div key={n.to}>
          {full && n.group && <p className="px-3 pt-3 pb-1 text-xs font-semibold text-slate">{n.group}</p>}
          <NavLink to={n.to} className={({ isActive }) => cx('flex min-h-11 items-center gap-3 rounded-lg px-3 text-sm font-semibold transition-colors lg:min-h-9', isActive ? 'bg-ice text-action-deep' : 'text-navy/80 hover:bg-frost hover:text-navy')}>
            <n.icon className="size-[1.15rem] shrink-0" aria-hidden />{n.label}{n.to.endsWith('notifications') && badge}
          </NavLink>
        </div>
      ))}
    </nav>
  )
  const foot = (
    <div className="border-t border-line p-3">
      {full && (
        <button type="button" onClick={() => { set({ guide: { on: !guide.on, step: guide.step } }); setOpen(false) }} className="flex min-h-10 w-full items-center gap-3 rounded-lg px-3 text-sm font-semibold text-navy/80 hover:bg-frost">
          <Compass className="size-[1.15rem]" aria-hidden />{guide.on ? 'Close guided demo' : 'Guided demo'}
        </button>
      )}
      <div className="flex items-center gap-2 px-3 pt-2">
        <div className="min-w-0 flex-1 text-sm">
          <p className="truncate font-semibold">{user.display_name}</p>
          <p className="truncate text-xs text-slate">{ROLE_NAME[user.role]}</p>
        </div>
        <button type="button" onClick={() => signOut()} aria-label="Sign out" title="Sign out" className="grid size-10 place-items-center rounded-lg text-slate hover:bg-frost hover:text-navy"><LogOut className="size-[1.15rem]" /></button>
      </div>
    </div>
  )

  return (
    <div className="min-h-dvh lg:pl-60">
      <a href="#main" className="sr-only z-50 rounded-lg bg-navy px-4 py-2 text-white focus:not-sr-only focus:fixed focus:top-3 focus:left-3">Skip to content</a>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-60 flex-col border-r border-line bg-white lg:flex">
        <Link to={HOME[user.role]} className="px-5 pt-5 pb-4"><Brand /></Link>
        {nav}{foot}
      </aside>
      <div className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-white/95 px-4 py-2 lg:hidden">
        <Link to={HOME[user.role]}><Brand /></Link>
        <button type="button" onClick={() => setOpen(true)} aria-label={unread ? `Open menu, ${unread} unread notifications` : 'Open menu'} aria-expanded={open} className="relative grid size-11 place-items-center rounded-lg hover:bg-frost">
          <Menu className="size-5" />{unread > 0 && <span className="absolute top-2 right-2 size-2.5 rounded-full bg-action ring-2 ring-white" />}
        </button>
      </div>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <div className="absolute inset-0 bg-navy/40" onClick={() => setOpen(false)} />
          <div className="absolute inset-y-0 right-0 flex w-72 max-w-[85vw] flex-col bg-white">
            <div className="flex justify-end p-2"><button type="button" autoFocus aria-label="Close menu" onClick={() => setOpen(false)} className="grid size-11 place-items-center rounded-lg hover:bg-frost"><X className="size-5" /></button></div>
            {nav}{foot}
          </div>
        </div>
      )}
      <main id="main" ref={main} tabIndex={-1} className={cx('mx-auto max-w-[1500px] px-4 py-5 outline-none sm:px-6 lg:px-8 lg:py-7', guide.on && full && 'pb-64')}>
        <ErrorBoundary key={loc.pathname}><Suspense fallback={<Loading rows={6} />}><Outlet /></Suspense></ErrorBoundary>
      </main>
      {copilot && loc.pathname !== '/app/copilot' && <Suspense fallback={null}><CopilotPanel /></Suspense>}
      {full && guide.on && <Guide />}
    </div>
  )
}
