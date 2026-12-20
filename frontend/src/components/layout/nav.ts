import { Bell, BotMessageSquare, Boxes, ClipboardList, FlaskConical, GitCompareArrows, Home, LineChart, Map, Package, ScrollText, ShieldCheck, Sparkles, Users, Warehouse } from 'lucide-react'
import type { Role } from '@/types/api'

export interface NavItem { to: string; label: string; icon: typeof Home; roles: Role[]; group?: string }
const C: Role[] = ['coordinator']
/** Order = order in the sidebar. The same list guards the routes, so a page can never be reachable but unlisted. */
export const NAV: NavItem[] = [
  { to: '/app/overview', label: 'Command centre', icon: Home, roles: C },
  { to: '/app/copilot', label: 'Copilot', icon: BotMessageSquare, roles: ['coordinator', 'centre_operator', 'shelter_manager', 'volunteer'] },
  { to: '/app/digital-twin', label: 'Digital twin', icon: Map, roles: C },
  { to: '/app/forecasts', label: 'Forecasts', icon: LineChart, roles: C, group: 'Prepare' },
  { to: '/app/simulator', label: 'Scenario simulator', icon: FlaskConical, roles: C },
  { to: '/app/optimization', label: 'Create a plan', icon: Sparkles, roles: C, group: 'Distribute' },
  { to: '/app/plans', label: 'Plans', icon: ClipboardList, roles: C },
  { to: '/app/reallocation', label: 'Plan changes', icon: GitCompareArrows, roles: C },
  { to: '/app/donations', label: 'Donation centres', icon: Boxes, roles: ['coordinator', 'centre_operator'], group: 'Operate' },
  { to: '/app/shelters', label: 'Shelters', icon: Warehouse, roles: ['coordinator', 'shelter_manager'] },
  { to: '/app/assignments', label: 'Deliveries', icon: Package, roles: ['coordinator', 'volunteer'] },
  { to: '/app/volunteers', label: 'Volunteers', icon: Users, roles: C },
  { to: '/app/notifications', label: 'Notifications', icon: Bell, roles: ['coordinator', 'centre_operator', 'shelter_manager', 'volunteer'], group: 'Review' },
  { to: '/app/audit', label: 'Audit trail', icon: ScrollText, roles: C },
  { to: '/app/concurrency', label: 'Stock safety demo', icon: ShieldCheck, roles: C },
]
/** Shorter, own-work wording for the three single-site roles. */
export const OWN_LABEL: Partial<Record<Role, Record<string, string>>> = {
  centre_operator: { '/app/donations': 'My centre' }, shelter_manager: { '/app/shelters': 'My shelter' }, volunteer: { '/app/assignments': 'My deliveries' },
}
export const HOME: Record<Role, string> = { coordinator: '/app/overview', centre_operator: '/app/donations', shelter_manager: '/app/shelters', volunteer: '/app/assignments' }
/** The own home page comes first for every role. */
export const navFor = (role: Role) => NAV.filter((n) => n.roles.includes(role)).sort((a, b) => Number(b.to === HOME[role]) - Number(a.to === HOME[role])).map((n) => ({ ...n, label: OWN_LABEL[role]?.[n.to] ?? n.label }))
