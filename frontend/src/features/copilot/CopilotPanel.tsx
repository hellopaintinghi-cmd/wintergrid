import { X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { Ask, Conversation } from './Conversation'
import { useCopilot } from './store'

/** Side panel next to the page. It is not modal, so the map or table behind it stays usable. */
export default function CopilotPanel() {
  const setOpen = useCopilot((s) => s.setOpen)
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const from = document.activeElement as HTMLElement | null
    close.current?.focus({ preventScroll: true })
    const k = (e: KeyboardEvent) => e.key === 'Escape' && !document.querySelector('dialog[open]') && setOpen(false)
    window.addEventListener('keydown', k)
    return () => { window.removeEventListener('keydown', k); from?.focus?.({ preventScroll: true }) }
  }, [setOpen])
  return (
    <aside aria-label="Copilot" className="fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-line bg-frost shadow-float sm:w-[27rem]">
      <div className="flex items-center justify-between gap-3 border-b border-line bg-white px-4 py-2.5">
        <p className="font-bold">Copilot</p>
        <div className="flex items-center gap-1">
          <Link to="/app/copilot" onClick={() => setOpen(false)} className="rounded-lg px-3 py-2 text-sm font-semibold text-action-deep hover:bg-ice">Open full page</Link>
          <button ref={close} type="button" aria-label="Close copilot" onClick={() => setOpen(false)} className="grid size-10 place-items-center rounded-lg text-slate hover:bg-frost"><X className="size-5" /></button>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4"><Conversation narrow /></div>
      <div className="border-t border-line bg-white p-3"><Ask /></div>
    </aside>
  )
}
