import { describe as group, expect, it } from 'vitest'
import { describe, items, num, pct, readable, signed, stamp, zoneName } from '@/utils/format'
import { verdict } from '@/features/planning/Compare'
import type { AuditEntry, PlanSummary } from '@/types/api'

group('format', () => {
  it('uses Indian digit grouping and never invents a missing value', () => {
    expect(num(1234567)).toBe('12,34,567')
    expect([num(null), num(NaN), pct(undefined)]).toEqual(['–', '–', '–'])
    expect([signed(5), signed(-5), signed(0)]).toEqual(['+5', '−5', '±0'])
  })
  it('names zones and items plainly', () => {
    expect(zoneName('Z13 – near Chakia (demo grid)')).toBe('Near Chakia')
    expect(zoneName('Z06 – grid R1C6 (demo grid)')).toBe('Zone 6')
    expect(items({ blankets: 4, food_packages: 0 })).toBe('4 blankets')
    expect(items({})).toBe('nothing')
  })
  it('shows times in India time', () => expect(stamp('2026-01-12T20:00:00Z')).toBe('13 Jan, 01:30'))
  it('shortens internal ids in messages and audit details', () => {
    expect(readable('28282 items cannot be supplied in plan PLN-bfefb294ec564e6b.')).toBe('28,282 items cannot be supplied in plan Plan 64E6B.'.replace('plan Plan', 'Plan'))
    expect(readable('PLN-e9812ce69909494b.S0001 left DC02.')).toBe('Load S0001 left DC02.')
    expect(describe({ details: { items: { blankets: 70 }, reason: 'INSUFFICIENT_STOCK', plan_id: 'x' } } as unknown as AuditEntry)).toBe('70 blankets, Insufficient stock')
  })
})

const s = (min: number, km: number) => ({ min_zone_coverage: min, road_km: km }) as PlanSummary
group('verdict on a plan', () => {
  it('admits when proportional shares do better', () => {
    const t = verdict(s(0.645, 4466), { fcfs: s(0, 4529), proportional: s(0.651, 4639) })
    expect(t).toContain('first come, first served')
    expect(t).toContain('Proportional shares do better for the worst zone (65.1% against 64.5%) and drive 173 km more.')
  })
  it('does not claim an advantage that is not there', () => expect(verdict(s(0.5, 10), { fcfs: s(0.5, 10) })).toBe('No simple method leaves a zone clearly worse off than this plan.'))
})
