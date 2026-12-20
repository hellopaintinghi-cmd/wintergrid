import type { AuditEntry, Goods, Resource } from '@/types/api'

export const RESOURCE: Record<Resource, { name: string; short: string; color: string }> = {
  blankets: { name: 'Blankets', short: 'blankets', color: '#3676CF' },
  food_packages: { name: 'Food packages', short: 'food', color: '#C77F12' },
  warm_clothing: { name: 'Warm clothing', short: 'clothing', color: '#7A62C9' },
  shelter_beds: { name: 'Shelter beds', short: 'beds', color: '#159B83' },
}
export const GOODS: Goods[] = ['blankets', 'food_packages', 'warm_clothing']
export const RESOURCES: Resource[] = [...GOODS, 'shelter_beds']
export const STRATEGY: Record<string, { name: string; text: string; trade: string }> = {
  balanced: { name: 'Balanced', text: 'Delivers as much as possible, gives every zone a minimum share first and leans towards vulnerable zones.', trade: 'A good default. No single goal is pushed to its limit.' },
  max_coverage: { name: 'Maximum coverage', text: 'Delivers the most items in total.', trade: 'Some zones can be left far behind when stock is short.' },
  vulnerability_priority: { name: 'Vulnerability priority', text: 'Fills the need of the most vulnerable zones first.', trade: 'Less vulnerable zones wait longer.' },
  equity_first: { name: 'Equity first', text: 'Raises the worst-served zone as far as possible before anything else.', trade: 'May drive further for the same number of items.' },
}
export const BASELINE: Record<string, string> = { fcfs: 'First come, first served', nearest_centre: 'Nearest centre only', proportional: 'Proportional shares', greedy_vulnerability: 'Most vulnerable first' }

const nf = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 })
const n1 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 })
export const num = (v: number | null | undefined) => (v == null || !Number.isFinite(v) ? '–' : nf.format(Math.round(v)))
export const dec = (v: number | null | undefined) => (v == null ? '–' : n1.format(v))
export const pct = (v: number | null | undefined, d = 0) => (v == null ? '–' : `${(v * 100).toFixed(d)}%`)
export const signed = (v: number, f: (x: number) => string = num) => `${v > 0 ? '+' : v < 0 ? '−' : '±'}${f(Math.abs(v))}`
/** "Z13 – near Chakia (demo grid)" → "Near Chakia"; zones without a known locality are called by number. */
export const zoneName = (s: string) => {
  const grid = /^Z0?(\d+)\s*–\s*grid/.exec(s)
  if (grid) return `Zone ${grid[1]}`
  const t = s.replace(/^Z\d+\s*–\s*/, '').replace(/\s*\(demo grid\)/, '')
  return t.charAt(0).toUpperCase() + t.slice(1)
}
export const place = (id: string) => (id.startsWith('CDP-') ? `Community point ${id.slice(4)}` : id.startsWith('DC') ? `Centre ${id}` : id.startsWith('SH') ? `Shelter ${id}` : id)
export const items = (i: Partial<Record<string, number>>) => Object.entries(i).filter(([, n]) => n).map(([r, n]) => `${num(n)} ${RESOURCE[r as Resource]?.short ?? r}`).join(', ') || 'nothing'
export const words = (s: string) => { const t = s.replace(/([a-z])([A-Z])/g, '$1 $2').replaceAll('_', ' ').toLowerCase(); return t.charAt(0).toUpperCase() + t.slice(1) }

const IST = 'Asia/Kolkata'
export const day = (s: string) => new Date(s.length === 10 ? `${s}T12:00:00Z` : s).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: IST })
export const fullDay = (s: string) => new Date(s.length === 10 ? `${s}T12:00:00Z` : s).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: IST })
export const time = (s: string) => new Date(s).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: IST })
export const stamp = (s: string) => `${day(s)}, ${time(s)}`
export const ago = (s: string, now = Date.now()) => {
  const m = Math.round((now - Date.parse(s)) / 60000)
  return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : stamp(s)
}
export const duration = (s: number) => (s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`)
/** Audit details as one readable line. Internal ids stay in the record but are not repeated here. */
export const describe = (a: AuditEntry) =>
  Object.entries(a.details).filter(([k, v]) => v !== '' && v != null && !/(_id|^key)$/.test(k)).map(([k, v]) => {
    if (k === 'resource') return RESOURCE[v as Resource]?.name ?? String(v)
    if (k === 'reason' || k === 'note') return String(v).includes('_') ? words(String(v)) : String(v)
    if (k === 'delta') return Object.entries(v as Record<string, number>).map(([b, n]) => `${words(b).toLowerCase()} ${signed(n)}`).join(', ')
    if (k === 'items') return items(v as Record<string, number>)
    if (k.endsWith('_at') && typeof v === 'string') return `${words(k).toLowerCase()} ${stamp(v)}`
    if (Array.isArray(v)) return `${words(k).toLowerCase()} ${v.join(' → ')}`
    return `${words(k).toLowerCase()} ${typeof v === 'object' ? items(v as Record<string, number>) : String(v)}`
  }).join(', ')
/** Server messages with short plan and load names, as used on the other pages. */
export const readable = (s: string) =>
  s.replace(/\bplan (?=PLN-)/g, '').replace(/PLN-[0-9a-f]+\.(\w[\w-]*)/g, 'Load $1').replace(/PLN-[0-9a-f]+/g, (id) => `Plan ${id.slice(-5).toUpperCase()}`).replace(/LAB-[0-9a-f]+/g, 'the test stock').replace(/\b\d{5,}\b/g, (n) => num(+n))
