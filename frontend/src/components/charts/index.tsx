import type { ReactNode } from 'react'
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { num } from '@/utils/format'

const AX = { tick: { fontSize: 12, fill: '#586880' }, axisLine: false, tickLine: false } as const
const GRID = <CartesianGrid vertical={false} stroke="#e7edf4" />
const TIP = { contentStyle: { borderRadius: 10, border: '1px solid #dde6f0', fontSize: 13, boxShadow: '0 10px 30px -12px rgb(21 40 63 / .22)' }, itemStyle: { color: '#15283f' }, labelStyle: { fontWeight: 700 } }
const Box = ({ h, label, children }: { h: number; label: string; children: ReactNode }) => <div role="img" aria-label={label} style={{ height: h }}><ResponsiveContainer width="100%" height="100%">{children as never}</ResponsiveContainer></div>

export interface DemandPoint { label: string; past?: number; next?: number; band?: [number, number] }
/** Daily demand: what was recorded, then the forecast with its P10–P90 band. One value per day, never added up. */
export function DemandChart({ data, unit, height = 260 }: { data: DemandPoint[]; unit: string; height?: number }) {
  const first = data.find((d) => d.next != null && d.past == null)?.label
  return (
    <Box h={height} label={`Daily ${unit}: recorded demand and forecast`}>
      <ComposedChart data={data} margin={{ top: 12, right: 8, left: 0, bottom: 0 }}>
        {GRID}
        <XAxis dataKey="label" {...AX} minTickGap={28} /><YAxis {...AX} width={46} tickFormatter={num} />
        <Tooltip {...TIP} formatter={(v, n) => [Array.isArray(v) ? `${num(Number(v[0]))} to ${num(Number(v[1]))}` : num(Number(v)), String(n)]} />
        <Legend iconSize={12} wrapperStyle={{ fontSize: 13 }} formatter={(v) => <span className="text-navy">{v}</span>} />
        {first && <ReferenceLine x={first} stroke="#586880" strokeDasharray="3 3" />}
        {data.some((d) => d.band) && <Area name="Likely range" dataKey="band" fill="#3676CF" fillOpacity={0.18} stroke="none" legendType="rect" isAnimationActive={false} />}
        <Line name="Recorded (synthetic)" legendType="plainline" dataKey="past" stroke="#586880" strokeWidth={2} dot={false} isAnimationActive={false} />
        <Line name="Forecast" legendType="plainline" dataKey="next" stroke="#3676CF" strokeWidth={2.5} dot={{ r: 4, fill: '#3676CF', stroke: '#fff', strokeWidth: 2 }} isAnimationActive={false} />
      </ComposedChart>
    </Box>
  )
}

export function TemperatureChart({ data, height = 120 }: { data: { label: string; t: number | null }[]; height?: number }) {
  return (
    <Box h={height} label="Daily minimum temperature in degrees Celsius">
      <LineChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        {GRID}<XAxis dataKey="label" {...AX} minTickGap={28} /><YAxis {...AX} width={46} unit="°" domain={['dataMin - 1', 'dataMax + 1']} tickFormatter={(v: number) => v.toFixed(0)} />
        <Tooltip {...TIP} formatter={(v) => [`${Number(v).toFixed(1)} °C`, 'Minimum temperature']} />
        <Line dataKey="t" stroke="#586880" strokeWidth={2} dot={false} isAnimationActive={false} />
      </LineChart>
    </Box>
  )
}

export function Bars<T extends object>({ data, x, series, height = 220, format = num, layout = 'horizontal', label }: { data: T[]; x: keyof T & string; series: { key: keyof T & string; name: string; color: string }[]; height?: number; format?: (n: number) => string; layout?: 'horizontal' | 'vertical'; label: string }) {
  const v = layout === 'vertical'
  return (
    <Box h={height} label={label}>
      <BarChart data={data as object[]} layout={layout} margin={{ top: 8, right: v ? 24 : 8, left: 0, bottom: 0 }} barGap={2} barCategoryGap="28%">
        <CartesianGrid vertical={v} horizontal={!v} stroke="#e7edf4" />
        {v ? <><XAxis type="number" {...AX} tickFormatter={(n: number) => format(n)} /><YAxis type="category" dataKey={x as never} {...AX} width={120} interval={0} /></> : <><XAxis dataKey={x as never} {...AX} interval={0} /><YAxis {...AX} width={46} tickFormatter={(n: number) => format(n)} /></>}
        <Tooltip {...TIP} cursor={{ fill: '#f1f5f9' }} formatter={(n) => format(Number(n))} />
        {series.length > 1 && <Legend iconSize={12} wrapperStyle={{ fontSize: 13 }} formatter={(t) => <span className="text-navy">{t}</span>} />}
        {series.map((s) => <Bar key={s.key} dataKey={s.key as never} name={s.name} fill={s.color} radius={v ? [0, 4, 4, 0] : [4, 4, 0, 0]} maxBarSize={26} isAnimationActive={false} />)}
      </BarChart>
    </Box>
  )
}
