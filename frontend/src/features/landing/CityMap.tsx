import { motion, useReducedMotion } from 'framer-motion'
import { useEffect, useState } from 'react'

type FC = GeoJSON.FeatureCollection
interface City { water: string; roads: string[]; zones: { id: string; d: string; score: number }[]; routes: { d: string; end: [number, number]; start: [number, number] }[] }
const W = 800, H = 780, X0 = 81.775, X1 = 81.945, Y1 = 25.505
const K = W / ((X1 - X0) * Math.cos((25.44 * Math.PI) / 180))
const pt = ([lon, lat]: number[]): [number, number] => [(lon - X0) * Math.cos((25.44 * Math.PI) / 180) * K, (Y1 - lat) * K]
const path = (c: number[][]) => c.map((p, i) => `${i ? 'L' : 'M'}${pt(p).map((v) => v.toFixed(1)).join(' ')}`).join('')
const lines = (g: GeoJSON.Geometry): number[][][] => (g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' || g.type === 'Polygon' ? g.coordinates : g.type === 'MultiPolygon' ? g.coordinates.flat() : [])

async function load(): Promise<City> {
  const [water, roads, zones, routes] = await Promise.all(['water', 'roads', 'zones', 'routes'].map((n) => fetch(`/geo/${n}.json`).then((r) => r.json() as Promise<FC>)))
  return {
    water: water.features.flatMap((f) => lines(f.geometry)).map((l) => `${path(l)}Z`).join(''),
    roads: roads.features.filter((f) => f.properties?.rank !== 'tertiary').map((f) => lines(f.geometry).map(path).join('')),
    zones: zones.features.map((f) => ({ id: String(f.properties?.zone_id), d: `${path(lines(f.geometry)[0])}Z`, score: Number(f.properties?.score) })),
    routes: routes.features.map((f) => { const l = lines(f.geometry).flat(); return { d: path(l), start: pt(l[0]), end: pt(l[Math.floor(l.length / 2)]) } }),
  }
}

/** Prayagraj drawn from real rivers and roads. Routes come from a stored simulated plan; the caption on the page says so. */
export function CityMap() {
  const [city, setCity] = useState<City | null>(null)
  const still = useReducedMotion()
  useEffect(() => { let on = true; load().then((c) => on && setCity(c)).catch(() => {}); return () => { on = false } }, [])
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-full w-full" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Map of Prayagraj with the Ganga and Yamuna, 30 demonstration zones and planned delivery routes">
      <defs>
        <radialGradient id="warm"><stop offset="0" stopColor="#E9A23B" stopOpacity=".75" /><stop offset=".35" stopColor="#E9A23B" stopOpacity=".3" /><stop offset="1" stopColor="#E9A23B" stopOpacity="0" /></radialGradient>
      </defs>
      {city && (
        <>
          {city.zones.map((z) => <path key={z.id} d={z.d} fill="#8FB4E3" fillOpacity={0.06 + (z.score / 100) * 0.5} stroke="#fff" strokeWidth="1.5" />)}
          <path d={city.water} fill="#AECFF0" fillRule="evenodd" />
          {city.roads.map((d, i) => <path key={i} d={d} fill="none" stroke="#fff" strokeWidth={i ? 1.6 : 2.6} strokeLinejoin="round" />)}
          {city.routes.map((r, i) => (
            <g key={i}>
              <motion.circle cx={r.end[0]} cy={r.end[1]} r="75" fill="url(#warm)" initial={still ? false : { opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 1.5 + i * 0.25, duration: 1.2 }} />
              <motion.path d={r.d} fill="none" stroke="#15283F" strokeWidth="2.6" strokeLinejoin="round" strokeLinecap="round" initial={still ? false : { pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ delay: 0.3 + i * 0.25, duration: 2, ease: 'easeInOut' }} />
              <circle cx={r.start[0]} cy={r.start[1]} r="7" fill="#15283F" stroke="#fff" strokeWidth="2.5" />
              <motion.circle cx={r.end[0]} cy={r.end[1]} r="5.5" fill="#E9A23B" stroke="#fff" strokeWidth="2" initial={still ? false : { scale: 0 }} animate={{ scale: 1 }} transition={{ delay: 1.5 + i * 0.25 }} />
            </g>
          ))}
        </>
      )}
    </svg>
  )
}
