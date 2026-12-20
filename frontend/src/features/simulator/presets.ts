import type { Goods, ScenarioIn } from '@/types/api'
import { GOODS } from '@/utils/format'

export interface Inputs { t: number; days: number; wind: number; stock: number; beds: number; extra: number }
export const NORMAL: Inputs = { t: 0, days: 1, wind: 0, stock: 100, beds: 100, extra: 0 }
export const PRESETS: { name: string; text: string; v: Inputs }[] = [
  { name: 'Normal winter', text: 'No change', v: NORMAL },
  { name: 'Moderate cold wave', text: '−3 °C, 3 days', v: { ...NORMAL, t: -3, days: 3 } },
  { name: 'Severe cold wave', text: '−6 °C, 5 days, windy', v: { ...NORMAL, t: -6, days: 5, wind: 8 } },
  { name: 'Resource shortage', text: '30% less stock', v: { ...NORMAL, stock: 70 } },
  { name: 'Relief surge', text: '+5,000 of each item', v: { ...NORMAL, extra: 5000 } },
]
export const toScenario = (v: Inputs): Partial<ScenarioIn> => ({
  temperature_delta_c: v.t, duration_days: v.days, wind_delta_kmh: v.wind, inventory_factor: v.stock / 100, shelter_capacity_factor: v.beds / 100,
  ...(v.extra ? { additional_inventory: Object.fromEntries(GOODS.map((g) => [g, v.extra])) } : {}),
})
export const back = (s: Partial<ScenarioIn>): Inputs => ({ t: s.temperature_delta_c ?? 0, days: s.duration_days ?? 1, wind: s.wind_delta_kmh ?? 0, stock: Math.round((s.inventory_factor ?? 1) * 100), beds: Math.round((s.shelter_capacity_factor ?? 1) * 100), extra: Number((s.additional_inventory as Partial<Record<Goods, number>> | undefined)?.blankets ?? 0) })

