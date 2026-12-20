import 'maplibre-gl/dist/maplibre-gl.css'
import { AttributionControl, Map as GlMap, Marker, NavigationControl, setWorkerUrl } from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import { createContext, use, useEffect, useRef, useState, type ReactNode } from 'react'
import { config } from '@/config'
import { cx } from '@/components/ui'
import { BOUNDS, localStyle } from './style'

setWorkerUrl(new URL(workerUrl, location.href).href)
const Ctx = createContext<GlMap | null>(null)
export const useMap = () => use(Ctx)

interface Places { features: { properties: { kind: string; name: string }; geometry: { coordinates: [number, number] } }[] }
/** Names as HTML, so the local map needs no font server. Localities appear when there is room for them. */
async function names(m: GlMap) {
  const put = (text: string, at: [number, number], cls: string) => {
    const el = document.createElement('span')
    el.textContent = text
    el.className = `pointer-events-none whitespace-nowrap ${cls}`
    new Marker({ element: el }).setLngLat(at).addTo(m)
  }
  put('Ganga', [81.903, 25.487], 'text-sm italic text-[#4a78ab]')
  put('Yamuna', [81.812, 25.409], 'text-sm italic text-[#4a78ab]')
  try {
    const p = (await (await fetch('/geo/places.json')).json()) as Places
    if (!m.style) return
    p.features.forEach((f) => put(f.properties.name, f.geometry.coordinates, 'map-place text-[11px] font-medium text-slate [text-shadow:0_0_3px_#fff,0_0_3px_#fff]'))
  } catch { /* names are decoration */ }
  const zoom = () => m.getContainer().classList.toggle('show-places', m.getZoom() >= 12.2)
  zoom()
  m.on('zoom', zoom)
}

/**
 * A MapLibre map. Children draw on it through useMap() after the style is ready. The street map is optional: if its
 * server does not answer, the map returns to the local style and says so.
 */
export function MapCanvas({ children, className, street = false, onStreetFailed, label, interactive = true, padLeft = 0 }: { padLeft?: number; children?: ReactNode; className?: string; street?: boolean; onStreetFailed?: () => void; label: string; interactive?: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const [map, setMap] = useState<GlMap | null>(null)
  const [failed, setFailed] = useState(false)
  const fail = useRef(onStreetFailed)
  const pad = useRef(padLeft)
  useEffect(() => { fail.current = onStreetFailed })

  useEffect(() => {
    let m: GlMap
    try {
      m = new GlMap({ container: box.current!, style: street ? config.basemap : localStyle, bounds: BOUNDS, fitBoundsOptions: { padding: { top: 16, right: 16, bottom: 16, left: 16 + pad.current } }, attributionControl: false, interactive, cooperativeGestures: matchMedia('(pointer: coarse)').matches, maxPitch: 0, dragRotate: false, minZoom: 9 })
    } catch {
      queueMicrotask(() => setFailed(true)) // no WebGL
      return
    }
    m.addControl(new AttributionControl({ compact: true}), 'bottom-right')
    if (interactive) { m.addControl(new NavigationControl({ showCompass: false }), 'bottom-right'); m.touchZoomRotate.disableRotation() }
    let ready = false
    m.once('load', () => { ready = true; setMap(m) })
    if (!street) void names(m)
    if (street) {
      m.on('error', () => { if (!ready) fail.current?.() })
      setTimeout(() => { if (!ready) fail.current?.() }, 7000)
    }
    const ro = new ResizeObserver(() => m.resize())
    ro.observe(box.current!)
    return () => { ready = true; ro.disconnect(); setMap(null); m.remove() }
  }, [street, interactive])

  return (
    <div className={cx('relative isolate overflow-hidden bg-[#f1f5f9]', className)}>
      <div ref={box} role="region" aria-label={label} className="h-full w-full" />
      {failed && <p className="absolute inset-0 grid place-items-center p-6 text-center text-sm text-slate">This browser cannot draw the map (WebGL is off). All values are also listed in the tables.</p>}
      <Ctx value={map}>{map && children}</Ctx>
    </div>
  )
}
