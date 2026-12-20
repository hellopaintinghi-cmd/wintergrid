import { Marker, Popup, type ExpressionSpecification, type GeoJSONSource, type LayerSpecification, type MapLayerMouseEvent } from 'maplibre-gl'
import { useEffect, useRef } from 'react'
import { useMap } from './MapCanvas'

const EMPTY: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] }
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`)
export interface Tip { title: string; lines: string[] }
export const tipHtml = (t: Tip) => `<strong>${esc(t.title)}</strong>${t.lines.map((l) => `<div>${esc(l)}</div>`).join('')}`

/** Layer order, bottom to top. New layers are inserted below the first existing layer of a later group. */
const ORDER = ['zones-fill', 'zones-line', 'zones-selected', 'routes-case', 'routes', 'routes-hot-case', 'routes-hot']
function add(map: NonNullable<ReturnType<typeof useMap>>, layer: LayerSpecification) {
  if (map.getLayer(layer.id)) return
  const before = ORDER.slice(ORDER.indexOf(layer.id) + 1).find((id) => map.getLayer(id))
  map.addLayer(layer, before)
}

export interface ZoneFill { data: GeoJSON.FeatureCollection; color: ExpressionSpecification | string; tip: (id: string) => Tip | null }
export function Zones({ data, color, tip, selected, onSelect, opacity = 0.72, labels = true }: ZoneFill & { selected?: string | null; onSelect?: (id: string) => void; opacity?: number; labels?: boolean }) {
  const map = useMap()!
  const cb = useRef({ tip, onSelect })
  useEffect(() => { cb.current = { tip, onSelect } })

  useEffect(() => {
    map.addSource('zones', { type: 'geojson', data: EMPTY })
    add(map, { id: 'zones-fill', type: 'fill', source: 'zones', paint: { 'fill-color': '#d5dde6', 'fill-opacity': 0.72 } })
    add(map, { id: 'zones-line', type: 'line', source: 'zones', paint: { 'line-color': '#ffffff', 'line-width': 1.5 } })
    add(map, { id: 'zones-selected', type: 'line', source: 'zones', paint: { 'line-color': '#15283f', 'line-width': 3 }, filter: ['==', ['get', 'zone_id'], ''] })
    const pop = new Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: '260px' })
    const move = (e: MapLayerMouseEvent) => {
      const t = cb.current.tip(String(e.features?.[0]?.properties.zone_id))
      map.getCanvas().style.cursor = cb.current.onSelect ? 'pointer' : ''
      if (t) pop.setLngLat(e.lngLat).setHTML(tipHtml(t)).addTo(map)
    }
    const leave = () => { map.getCanvas().style.cursor = ''; pop.remove() }
    const click = (e: MapLayerMouseEvent) => cb.current.onSelect?.(String(e.features?.[0]?.properties.zone_id))
    map.on('mousemove', 'zones-fill', move); map.on('mouseleave', 'zones-fill', leave); map.on('click', 'zones-fill', click)
    return () => {
      pop.remove()
      if (!map.style) return
      map.off('mousemove', 'zones-fill', move); map.off('mouseleave', 'zones-fill', leave); map.off('click', 'zones-fill', click)
      for (const id of ['zones-selected', 'zones-line', 'zones-fill']) map.removeLayer(id)
      map.removeSource('zones')
    }
  }, [map])
  useEffect(() => { (map.getSource('zones') as GeoJSONSource | undefined)?.setData(data) }, [map, data])
  useEffect(() => { map.setPaintProperty('zones-fill', 'fill-color', color); map.setPaintProperty('zones-fill', 'fill-opacity', opacity) }, [map, color, opacity])
  useEffect(() => { map.setFilter('zones-selected', ['==', ['get', 'zone_id'], selected ?? '']) }, [map, selected])
  useEffect(() => {
    if (!labels) return
    const ms = data.features.map((f) => {
      const ring = (f.geometry as GeoJSON.Polygon).coordinates[0]
      const x = ring.map((p) => p[0]), y = ring.map((p) => p[1])
      const el = document.createElement('span')
      el.textContent = String(f.properties?.zone_id)
      el.className = 'pointer-events-none text-[11px] font-bold text-navy/75 [text-shadow:0_0_3px_#fff,0_0_3px_#fff]'
      return new Marker({ element: el, anchor: 'top-left', offset: [4, 2] }).setLngLat([Math.min(...x), Math.max(...y)]).addTo(map)
    })
    return () => ms.forEach((m) => m.remove())
  }, [map, data, labels])
  return null
}

/** Planned routes. `hot` draws one volunteer's route strongly and fades the rest. */
export function Routes({ data, hot, dashed, onSelect }: { data: GeoJSON.FeatureCollection; hot?: string | null; dashed?: boolean; onSelect?: (volunteer: string) => void }) {
  const map = useMap()!
  const cb = useRef(onSelect)
  useEffect(() => { cb.current = onSelect })
  useEffect(() => {
    map.addSource('routes', { type: 'geojson', data })
    const layout = { 'line-cap': 'round', 'line-join': 'round' } as const
    const dash = dashed ? { 'line-dasharray': [1.6, 1.4] } : {}
    add(map, { id: 'routes-case', type: 'line', source: 'routes', layout, paint: { 'line-color': '#ffffff', 'line-width': 5, 'line-opacity': 0.8 } })
    add(map, { id: 'routes', type: 'line', source: 'routes', layout, paint: { 'line-color': '#24559b', 'line-width': 2, ...dash } })
    add(map, { id: 'routes-hot-case', type: 'line', source: 'routes', layout, paint: { 'line-color': '#ffffff', 'line-width': 9 }, filter: ['==', ['get', 'volunteer_id'], ''] })
    add(map, { id: 'routes-hot', type: 'line', source: 'routes', layout, paint: { 'line-color': '#15283f', 'line-width': 5 }, filter: ['==', ['get', 'volunteer_id'], ''] })
    const click = (e: MapLayerMouseEvent) => { cb.current?.(String(e.features?.[0]?.properties.volunteer_id)) }
    map.on('click', 'routes', click)
    return () => {
      if (!map.style) return
      map.off('click', 'routes', click)
      for (const id of ['routes-hot', 'routes-hot-case', 'routes', 'routes-case']) map.removeLayer(id)
      map.removeSource('routes')
    }
  }, [map, data, dashed])
  useEffect(() => {
    for (const id of ['routes-hot', 'routes-hot-case']) map.setFilter(id, ['==', ['get', 'volunteer_id'], hot ?? ''])
    map.setPaintProperty('routes', 'line-opacity', hot ? 0.3 : 0.85)
  }, [map, hot, data, dashed])
  return null
}

export interface Pin { id: string; lng: number; lat: number; kind: 'centre' | 'shelter' | 'community'; label?: string; tip: Tip; hot?: boolean }
const SHAPE: Record<Pin['kind'], string> = {
  centre: 'size-6 rounded-md bg-navy text-white', shelter: 'size-6 rounded-full bg-white text-navy ring-2 ring-navy', community: 'size-2.5 rotate-45 bg-slate ring-1 ring-white',
}
const LETTER = { centre: 'D', shelter: 'S', community: '' }
export function Pins({ pins }: { pins: Pin[] }) {
  const map = useMap()!
  useEffect(() => {
    const ms = pins.map((p) => {
      const el = document.createElement('button')
      el.type = 'button'
      el.setAttribute('aria-label', `${p.tip.title}. ${p.tip.lines.join('. ')}`)
      const i = document.createElement('span')
      i.className = `grid place-items-center text-[11px] font-extrabold shadow-sm ${SHAPE[p.kind]} ${p.hot ? 'outline-3 outline-amber' : ''}`
      i.textContent = p.label ?? LETTER[p.kind]
      if (p.label) i.style.cssText = 'width:auto;padding:0 6px'
      el.append(i)
      const pop = new Popup({ closeButton: false, offset: 16, maxWidth: '260px' }).setHTML(tipHtml(p.tip))
      const m = new Marker({ element: el }).setLngLat([p.lng, p.lat]).setPopup(pop).addTo(map)
      const on = () => { if (!pop.isOpen()) m.togglePopup() }
      const off = () => { if (pop.isOpen()) m.togglePopup() }
      el.addEventListener('mouseenter', on); el.addEventListener('mouseleave', off); el.addEventListener('focus', on); el.addEventListener('blur', off)
      el.addEventListener('click', (e) => e.stopPropagation())
      return m
    })
    return () => ms.forEach((m) => m.remove())
  }, [map, pins])
  return null
}

export function FitTo({ data }: { data: GeoJSON.FeatureCollection }) {
  const map = useMap()!
  useEffect(() => {
    const pts = data.features.flatMap((f) => (f.geometry.type === 'LineString' ? f.geometry.coordinates : f.geometry.type === 'MultiLineString' ? f.geometry.coordinates.flat() : f.geometry.type === 'Point' ? [f.geometry.coordinates] : []))
    if (!pts.length) return
    const x = pts.map((p) => p[0]), y = pts.map((p) => p[1])
    map.fitBounds([[Math.min(...x), Math.min(...y)], [Math.max(...x), Math.max(...y)]], { padding: 48, maxZoom: 14.5, duration: matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 600 })
  }, [map, data])
  return null
}

export function Legend({ title, stops, ramp, unit, note }: { title: string; stops: string[]; ramp: string[]; unit?: string; note?: string }) {
  return (
    <div className="text-xs">
      <p className="mb-1 font-bold">{title}{unit && <span className="font-medium text-slate"> ({unit})</span>}</p>
      <ul className="flex">
        {stops.map((s, i) => <li key={s} className="min-w-11 flex-1 text-slate"><span className="mb-0.5 block h-2.5 border-r border-white" style={{ background: ramp[i] }} />{s}</li>)}
      </ul>
      <p className="mt-1 text-slate">{note} Demonstration zones, not official wards.</p>
    </div>
  )
}
export const PinLegend = () => (
  <ul className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate">
    <li className="flex items-center gap-1.5"><span className="grid size-4 place-items-center rounded bg-navy text-[9px] font-bold text-white">D</span>Donation centre</li>
    <li className="flex items-center gap-1.5"><span className="grid size-4 place-items-center rounded-full bg-white text-[9px] font-bold text-navy ring-1 ring-navy">S</span>Shelter</li>
  </ul>
)
