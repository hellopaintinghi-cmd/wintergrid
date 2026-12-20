import { QueryClient, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type * as T from '@/types/api'
import { useToasts } from '@/store/ui'
import { api, ApiError, newKey } from './client'

const transient = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status >= 500)

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 20_000, gcTime: 5 * 60_000, refetchOnWindowFocus: false, retry: (n, e) => n < 2 && transient(e), retryDelay: (n) => 600 * 2 ** n },
    mutations: { retry: false }, // a repeated write is always a decision of the user, and then uses the same idempotency key
  },
})

const get = <R,>(path: string) => ({ signal }: { signal: AbortSignal }) => api<R>(path, { signal })
/** Derived from the static model: only changes with a new model version. */
const FIXED = { staleTime: Infinity }

export const useOverview = (horizon: T.Horizon) => useQuery({ queryKey: ['overview', horizon], queryFn: get<T.Overview>(`/overview?horizon=${horizon}`), refetchInterval: 30_000 })
export const useVulnerabilityMap = () => useQuery({ queryKey: ['vulnerability-map'], queryFn: get<T.GeoOut>('/vulnerability/map'), ...FIXED })
export const useZone = (id: string | null) => useQuery({ queryKey: ['zone', id], queryFn: get<T.ZoneDetail>(`/zones/${id}`), enabled: !!id, ...FIXED })
export const useCommunityPoints = () => useQuery({ queryKey: ['community-points'], queryFn: get<T.Page<T.CommunityPoint>>('/community-points'), ...FIXED })
export const useForecasts = (live: boolean) => useQuery({ queryKey: ['forecasts', live], queryFn: get<T.Forecasts>(`/forecasts?weather=${live ? 'live' : 'demo'}`), staleTime: 10 * 60_000 })
export const useForecastExplanation = (zone: string | null, resource: T.Resource, horizon: T.Horizon) =>
  useQuery({ queryKey: ['forecast-explain', zone, resource, horizon], queryFn: get<T.Forecasts>(`/forecasts/${zone}?explain=${resource}&horizon=${horizon}`), enabled: !!zone, ...FIXED })
export const useHistory = (resource: T.Resource, zone: string | null, days = 30) =>
  useQuery({ queryKey: ['history', resource, zone, days], queryFn: get<T.History>(`/forecasts/history?resource=${resource}&days=${days}${zone ? `&zone_id=${zone}` : ''}`), ...FIXED })

/** A simulation changes nothing on the server, so it is cached like a read. It can be repeated safely. */
export const useScenario = (sc: Partial<T.ScenarioIn> | null) =>
  useQuery({ queryKey: ['scenario', sc], queryFn: ({ signal }) => api<T.ScenarioResult>('/scenarios', { method: 'POST', body: { scenario: sc }, signal }), enabled: !!sc, staleTime: 5 * 60_000 })

export const usePlans = (kind: 'optimization' | 'reallocation' = 'optimization', enabled = true) =>
  useQuery({ queryKey: ['plans', kind], queryFn: get<T.Page<T.Plan>>(`/plans?kind=${kind}&limit=100`), refetchInterval: 20_000, enabled,
    select: (p) => ({ ...p, items: [...p.items].sort((a, b) => b.created_at.localeCompare(a.created_at)) }) })
export const usePlan = (id: string | undefined) => useQuery({ queryKey: ['plan', id], queryFn: get<T.PlanDetail>(`/plans/${id}`), enabled: !!id, refetchInterval: (q) => (['reserving', 'compensating'].includes(q.state.data?.status ?? '') ? 1500 : 20_000) })
export const useComparison = (id: string | undefined) => useQuery({ queryKey: ['comparison', id], queryFn: get<T.Comparison>(`/plans/${id}/comparison`), enabled: !!id, ...FIXED })
export const usePlanLayer = (id: string | undefined | null, layer: 'route_network' | 'optimized_coverage' | 'facilities') =>
  useQuery({
    queryKey: ['plan-layer', id, layer], enabled: !!id, ...FIXED,
    queryFn: async ({ signal }) => {
      const g = await api<T.GeoOut>(`/plans/${id}/routes?layer=${layer}`, { signal })
      if (g.geojson) return g.geojson
      const r = await fetch(g.url!, { signal }) // S3 link, no token is sent
      if (!r.ok) throw new ApiError(r.status, 'MAP_FILE', 'The map file could not be loaded.')
      return (await r.json()) as GeoJSON.FeatureCollection
    },
  })
export const useProposal = (id: string | undefined) => useQuery({ queryKey: ['proposal', id], queryFn: get<T.Proposal>(`/reallocation/proposals/${id}`), enabled: !!id, refetchInterval: (q) => (['reserving', 'compensating'].includes(q.state.data?.status ?? '') ? 1500 : 30_000) })
export const useJobs = () =>
  useQuery({ queryKey: ['jobs'], queryFn: get<T.Page<T.Job>>('/optimization/jobs?scope=all&limit=30'), refetchInterval: (q) => (q.state.data?.items.some((j) => j.status === 'queued' || j.status === 'running') ? 2000 : 30_000) })

export const useCentres = () => useQuery({ queryKey: ['centres'], queryFn: get<T.Page<T.Centre>>('/centres'), staleTime: 10 * 60_000 })
export const useInventory = (centre: string | null | undefined) => useQuery({ queryKey: ['inventory', centre], queryFn: get<T.Page<T.Ledger>>(`/centres/${centre}/inventory`), enabled: !!centre, refetchInterval: 20_000 })
export const useCentreHistory = (centre: string | null | undefined) => useQuery({ queryKey: ['centre-history', centre], queryFn: get<T.Page<T.AuditEntry>>(`/centres/${centre}/history?limit=15`), enabled: !!centre, refetchInterval: 20_000 })
export const useCentreAssignments = (centre: string | null | undefined) => useQuery({ queryKey: ['centre-assignments', centre], queryFn: get<T.Page<T.Assignment>>(`/centres/${centre}/assignments`), enabled: !!centre, refetchInterval: 15_000 })
export const useShelters = () => useQuery({ queryKey: ['shelters'], queryFn: get<T.Page<T.Shelter>>('/shelters'), staleTime: 30_000 })
export const useShelter = (id: string | null | undefined) => useQuery({ queryKey: ['shelter', id], queryFn: get<T.Shelter>(`/shelters/${id}`), enabled: !!id, refetchInterval: 20_000 })
export const useShelterDeliveries = (id: string | null | undefined) => useQuery({ queryKey: ['shelter-deliveries', id], queryFn: get<T.Page<T.Assignment>>(`/shelters/${id}/deliveries`), enabled: !!id, refetchInterval: 15_000 })
export const useVolunteers = () => useQuery({ queryKey: ['volunteers'], queryFn: get<T.Page<T.Volunteer>>('/volunteers') })
export const useMyAssignments = () => useQuery({ queryKey: ['my-assignments'], queryFn: get<T.Page<T.Assignment>>('/volunteers/me/assignments?limit=100'), refetchInterval: 15_000 })
export const useMyRoutes = (on: boolean) => useQuery({ queryKey: ['my-routes'], queryFn: get<T.GeoOut>('/volunteers/me/routes'), enabled: on })
export const useProfile = () => useQuery({ queryKey: ['profile'], queryFn: get<T.User & { volunteer?: { status: string; vehicle_type: string; vehicle_capacity_units: number; home_zone_id: string } }>('/users/me') })

const next = (p: T.Page<unknown>) => p.next_cursor ?? undefined
const more = (c: unknown) => (c ? `&cursor=${encodeURIComponent(String(c))}` : '')
export const useAvailable = () => useInfiniteQuery({ queryKey: ['available'], queryFn: ({ pageParam, signal }) => api<T.Page<T.Assignment>>(`/assignments/available?limit=50${more(pageParam)}`, { signal }), initialPageParam: undefined as string | undefined, getNextPageParam: next, refetchInterval: 20_000 })
export const useAssignments = (status: T.AssignmentStatus) => useInfiniteQuery({ queryKey: ['assignments', status], queryFn: ({ pageParam, signal }) => api<T.Page<T.Assignment>>(`/assignments?status=${status}&limit=50${more(pageParam)}`, { signal }), initialPageParam: undefined as string | undefined, getNextPageParam: next })
export const useNotifications = () => useInfiniteQuery({ queryKey: ['notifications'], queryFn: ({ pageParam, signal }) => api<T.Page<T.Notification>>(`/notifications?limit=50${more(pageParam)}`, { signal }), initialPageParam: undefined as string | undefined, getNextPageParam: next, refetchInterval: 12_000 })

/** The API serves one day (UTC) at a time; this walks from the last day back to the first. */
export const useAudit = (q: { entity: string; id: string; from: string; to: string }) =>
  useInfiniteQuery({
    queryKey: ['audit', q], initialPageParam: { day: q.to, cursor: undefined as string | undefined }, enabled: q.from <= q.to,
    queryFn: async ({ pageParam: p, signal }) => {
      const one = q.entity && q.id
      const r = await api<T.Page<T.AuditEntry>>(`/audit?limit=100${one ? `&entity=${q.entity}&entity_id=${encodeURIComponent(q.id)}` : `&day=${p.day}`}${more(p.cursor)}`, { signal })
      return { ...r, day: p.day, single: !!one }
    },
    getNextPageParam: (l) => {
      if (l.next_cursor) return { day: l.day, cursor: l.next_cursor }
      const d = new Date(Date.parse(l.day) - 86_400_000).toISOString().slice(0, 10)
      return l.single || d < q.from ? undefined : { day: d, cursor: undefined }
    },
  })

export const useCapabilities = () => useQuery({ queryKey: ['copilot-capabilities'], queryFn: get<T.Capabilities>('/copilot/capabilities'), ...FIXED })
export const useBriefing = () => useQuery({ queryKey: ['briefing'], queryFn: get<T.Briefing>('/copilot/briefing'), staleTime: 60_000 })

// ------------------------------------------------------------------ writes
/** What has to be read again after operations changed. */
const OPS = ['jobs', 'overview', 'plans', 'plan', 'proposal', 'inventory', 'centre-history', 'centre-assignments', 'shelter', 'shelters', 'shelter-deliveries', 'available', 'assignments', 'my-assignments', 'my-routes', 'notifications', 'volunteers', 'audit', 'profile', 'briefing']

export interface Write { path: string; method?: 'POST' | 'PATCH'; body?: unknown }
/**
 * One write action. The idempotency key stays the same until the action succeeds or its content changes, so pressing the
 * button again after a lost connection can never act twice. Success is shown only after the server confirmed it.
 */
export function useWrite<R = unknown>(opts: { done?: string | ((r: R) => string); quiet?: boolean; onDone?: (r: R) => void } = {}) {
  const qc = useQueryClient()
  const push = useToasts((s) => s.push)
  const [keys] = useState(() => new Map<string, string>())
  return useMutation<R, ApiError, Write>({
    mutationFn: (w) => {
      const id = JSON.stringify(w)
      const key = keys.get(id) ?? newKey()
      keys.set(id, key)
      return api<R>(w.path, { method: w.method ?? 'POST', body: w.body ?? {}, key })
    },
    onSuccess: (r, w) => {
      keys.delete(JSON.stringify(w))
      if (opts.done) push('ok', typeof opts.done === 'function' ? opts.done(r) : opts.done)
      opts.onDone?.(r)
    },
    onError: (e, w) => {
      if (e.status > 0 && e.status < 500) keys.delete(JSON.stringify(w)) // the server refused; nothing was stored
      if (!opts.quiet) push('error', e.message)
    },
    onSettled: () => Promise.all(OPS.map((k) => qc.invalidateQueries({ queryKey: [k] }))),
  })
}
