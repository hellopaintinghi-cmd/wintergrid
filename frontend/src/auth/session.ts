import { create } from 'zustand'
import { api, connectSession } from '@/api/client'
import { config } from '@/config'
import type { Role, User } from '@/types/api'

/**
 * The access token lives in sessionStorage: it survives a reload, not a closed tab, and is never put in a URL.
 * The role shown here only shapes the interface. The backend checks every request again.
 */
const KEY = 'wintergrid.session'
type Status = 'restoring' | 'signed_out' | 'signed_in'
interface Session { status: Status; user: User | null; token: string | null; notice: string | null; restore: () => Promise<void>; start: (token: string) => Promise<User>; signOut: (notice?: string) => void }

let onEnd: () => void = () => {}
/** Called whenever a session starts or ends, to wipe cached data of the previous user. */
export const onSessionChange = (f: () => void) => { onEnd = f }

export const useSession = create<Session>((set, get) => ({
  status: 'restoring', user: null, token: null, notice: null,
  restore: async () => {
    let token = sessionStorage.getItem(KEY)
    if (config.authMode === 'cognito') token = await (await import('./cognito')).freshToken()
    if (!token) return set({ status: 'signed_out' })
    try {
      await get().start(token)
    } catch {
      get().signOut()
    }
  },
  start: async (token) => {
    onEnd()
    set({ token })
    try {
      const user = await api<User>('/auth/me')
      if (config.authMode === 'dev') sessionStorage.setItem(KEY, token)
      set({ user, status: 'signed_in', notice: null })
      return user
    } catch (e) {
      set({ token: null, user: null, status: 'signed_out' })
      throw e
    }
  },
  signOut: (notice) => {
    sessionStorage.removeItem(KEY)
    if (config.authMode === 'cognito') void import('./cognito').then((c) => c.signOut())
    set({ status: 'signed_out', user: null, token: null, notice: notice ?? null })
    onEnd()
  },
}))

connectSession({
  // Cognito tokens live one hour, so each request asks for a valid one. The library refreshes it when needed.
  token: async () => {
    const t = useSession.getState().token
    return t && config.authMode === 'cognito' ? (await (await import('./cognito')).freshToken()) ?? t : t
  },
  expired: () => {
    const s = useSession.getState()
    if (s.status === 'signed_in') s.signOut('Your session has ended. Please sign in again.')
  },
})

export const devSignIn = async (user: string) => {
  const t = await api<{ access_token: string }>('/dev/token', { method: 'POST', body: { user }, anonymous: true })
  return useSession.getState().start(t.access_token)
}

export const ROLE_NAME: Record<Role, string> = { coordinator: 'NGO coordinator', centre_operator: 'Donation centre operator', shelter_manager: 'Shelter manager', volunteer: 'Volunteer' }
