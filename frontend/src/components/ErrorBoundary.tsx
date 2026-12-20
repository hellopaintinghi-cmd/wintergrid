import { Component, type ReactNode } from 'react'
import { btn } from './ui'

export class ErrorBoundary extends Component<{ children: ReactNode; name?: string }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className="px-4 py-12 text-center">
        <p className="font-semibold">{this.props.name ?? 'This page'} stopped working</p>
        <p className="mt-1 text-sm text-slate">Nothing was changed on the server. Reload to continue.</p>
        <button type="button" className={btn('secondary', 'mt-4')} onClick={() => location.reload()}>Reload</button>
      </div>
    )
  }
}
