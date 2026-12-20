import { BotMessageSquare } from 'lucide-react'
import { btn } from '@/components/ui'
import type { CopilotContext } from '@/types/api'
import { useCopilot } from './store'

/** Opens the side panel with a question about what is on the page. */
export function AskButton({ question, context, children, ghost }: { question: string; context?: CopilotContext; children: string; ghost?: boolean }) {
  const { ask, busy } = useCopilot()
  return <button type="button" disabled={busy} onClick={() => void ask(question, context, true)} className={btn(ghost ? 'ghost' : 'secondary', ghost ? '-ml-3 px-3' : '')}><BotMessageSquare className="size-4" aria-hidden />{children}</button>
}
