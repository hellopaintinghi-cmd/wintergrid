import type { ExpressionSpecification, StyleSpecification } from 'maplibre-gl'

export const BOUNDS: [[number, number], [number, number]] = [[81.765, 25.37], [81.955, 25.51]]
export const ATTRIBUTION = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>'

/** Local map: needs no tile server, no key and no internet. */
export const localStyle: StyleSpecification = {
  version: 8,
  sources: {
    water: { type: 'geojson', data: '/geo/water.json', attribution: ATTRIBUTION },
    roads: { type: 'geojson', data: '/geo/roads.json' },
  },
  layers: [
    { id: 'land', type: 'background', paint: { 'background-color': '#f1f5f9' } },
    { id: 'water', type: 'fill', source: 'water', paint: { 'fill-color': '#c5dcf2' } },
    { id: 'roads', type: 'line', source: 'roads', layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#ffffff', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, ['match', ['get', 'rank'], ['trunk', 'primary'], 1.6, 0.7], 15, ['match', ['get', 'rank'], ['trunk', 'primary'], 7, 4]] } },
  ],
}

// Sequential ramps: one hue each, light to dark. Risk uses its own warm ramp and is always named in text as well.
export const RAMP = {
  blue: ['#e3effc', '#b4d2f4', '#7fb0e8', '#4486d6', '#1f5aa6'],
  warm: ['#fdf0e1', '#f8d3a8', '#f0a876', '#de6d5c', '#a92f43'],
  teal: ['#e0f3ef', '#b5e1d8', '#83cabc', '#4fb09e', '#1f8e79'],
}
export const step = (value: ExpressionSpecification, stops: number[], ramp: string[]): ExpressionSpecification =>
  ['case', ['==', value, null], '#d5dde6', ['step', value, ramp[0], ...stops.flatMap((s, i) => [s, ramp[i + 1]])]] as unknown as ExpressionSpecification

/** Round class limits for a value list, so the legend reads well. */
export function classes(values: number[]): number[] {
  const raw = Math.max(1, ...values) / 5
  const mag = 10 ** Math.floor(Math.log10(raw))
  const unit = Math.max(1, [1, 2, 5, 10].map((k) => k * mag).find((u) => u >= raw - 1e-9)!)
  return [1, 2, 3, 4].map((k) => unit * k)
}
export const classLabels = (c: number[], f: (n: number) => string = String) => [`< ${f(c[0])}`, ...c.slice(1).map((v, i) => `${f(c[i])}–${f(v)}`), `≥ ${f(c[3])}`]
