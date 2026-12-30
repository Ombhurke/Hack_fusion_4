import L, { type Layer, type LeafletMouseEvent, type PathOptions } from 'leaflet'
import React, { useEffect, useMemo, useRef, useState } from 'react'
import { GeoJSON, MapContainer, Marker, Popup, TileLayer, ZoomControl, useMap } from 'react-leaflet'
import { ACTIVE_TILE_PROVIDER } from '../../location/map-config'
import { fetchCitizenMapLayers, forwardGeocodeAddress } from '../../../services/loksunoApi'
import type { MapBoundaryFeatureItem } from '../../../types/citizen'
import { PRIORITY_COLORS } from './format'
import type { CityCase } from './operationsApi'

/** Free public ArcGIS World Imagery tile service for Satellite view. */
const SATELLITE_TILE_URL =
  'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
const SATELLITE_ATTRIBUTION =
  'Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics'

/** Geographic fallback center for Nanded taluka. */
const NANDED_CITY_CENTER: [number, number] = [19.1383, 77.321]

/** Nanded District bounding box for rejecting wrong-city geocode hits. */
const DISTRICT_FILTER_BOUNDS = {
  minLat: 18.2,
  maxLat: 20.1,
  minLon: 76.8,
  maxLon: 78.6,
}

const MASK_PANE = 'nandedSpotlightMaskPane'

/** Module-level cache so repeated polls never re-geocode the same manual address. */
const GEOCODE_CACHE = new Map<string, { lat: number; lon: number } | null>()

function normalizeTalukaKey(name: string): string {
  return name.trim().toLowerCase().replace(/\s+taluka$/i, '')
}

function isWithinDistrict(lat: number, lon: number): boolean {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lon) &&
    lat >= DISTRICT_FILTER_BOUNDS.minLat &&
    lat <= DISTRICT_FILTER_BOUNDS.maxLat &&
    lon >= DISTRICT_FILTER_BOUNDS.minLon &&
    lon <= DISTRICT_FILTER_BOUNDS.maxLon
  )
}

function buildSearchQuery(c: CityCase): string | null {
  const area = (c.area_label ?? '').trim()
  const taluka = (c.taluka ?? 'Nanded').trim()
  if (!area) return null
  const cleaned = area.replace(/\([^)]*\)/g, '').replace(/\s+/g, ' ').trim()
  if (!cleaned) return null
  if (/nanded/i.test(cleaned)) return cleaned.slice(0, 140)
  return `${cleaned}, ${taluka}, Nanded, Maharashtra, India`.slice(0, 160)
}

function computePolygonCenter(boundary: MapBoundaryFeatureItem): [number, number] | null {
  try {
    const layer = L.geoJSON(boundary.geometry as unknown as GeoJSON.GeoJsonObject)
    const bounds = layer.getBounds()
    if (!bounds.isValid()) return null
    const center = bounds.getCenter()
    return [center.lat, center.lng]
  } catch {
    return null
  }
}

/** Extract outer GeoJSON ring(s) as Leaflet [lat, lng] holes for the spotlight mask. */
function extractHoleRings(geometry: Record<string, unknown>): L.LatLngExpression[][] {
  const geomType = geometry.type
  const coords = geometry.coordinates
  if (!Array.isArray(coords)) return []

  const toLatLngRing = (ring: unknown): L.LatLngExpression[] => {
    if (!Array.isArray(ring)) return []
    return ring
      .filter((pt): pt is [number, number] => Array.isArray(pt) && pt.length >= 2)
      .map(([lng, lat]) => [lat, lng])
  }

  if (geomType === 'Polygon') {
    const outer = toLatLngRing(coords[0])
    return outer.length >= 3 ? [outer] : []
  }
  if (geomType === 'MultiPolygon') {
    const holes: L.LatLngExpression[][] = []
    for (const poly of coords) {
      if (Array.isArray(poly) && poly.length > 0) {
        const outer = toLatLngRing(poly[0])
        if (outer.length >= 3) holes.push(outer)
      }
    }
    return holes
  }
  return []
}

/** Crisp Google-Maps-style SVG teardrop pin icon. */
function makePinIcon(color: string, options: { selected: boolean; approximate: boolean }) {
  const size = options.selected ? 34 : 28
  const stroke = options.selected ? '#12263a' : '#ffffff'
  const strokeWidth = options.selected ? 2.4 : 1.8
  const fill = options.approximate ? '#ffffff' : color
  const dot = options.approximate ? color : '#ffffff'
  const dash = options.approximate ? 'stroke-dasharray="3 2"' : ''
  const outerStroke = options.approximate ? color : stroke
  return L.divIcon({
    className: 'loksuno-map-pin',
    html: `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${Math.round(size * 1.25)}" viewBox="0 0 28 35" style="filter:drop-shadow(0 2px 3px rgba(15,23,42,0.35));display:block;">
      <path d="M14 1C6.8 1 1 6.7 1 13.8c0 9.4 11.4 19.3 12.2 20 .5.4 1.1.4 1.6 0C15.6 33.1 27 23.2 27 13.8 27 6.7 21.2 1 14 1z" fill="${fill}" stroke="${outerStroke}" stroke-width="${strokeWidth}" ${dash}/>
      <circle cx="14" cy="13.5" r="5" fill="${dot}"/>
    </svg>`,
    iconSize: [size, Math.round(size * 1.25)],
    iconAnchor: [size / 2, Math.round(size * 1.25) - 1],
    popupAnchor: [0, -Math.round(size * 1.05)],
  })
}

interface PinnedCase {
  record: CityCase
  lat: number
  lon: number
  approximate: boolean
}

const WORLD_OUTER_RING: L.LatLngExpression[] = [
  [85, -180],
  [85, 180],
  [-85, 180],
  [-85, -180],
]

/**
 * Solid blank mask over everything outside the 16-taluka Nanded District boundary,
 * so only Nanded and its 15 neighbouring talukas are visible on the map.
 */
const SpotlightMaskLayer: React.FC<{
  boundaries: MapBoundaryFeatureItem[]
  basemap: BasemapMode
}> = ({ boundaries, basemap }) => {
  const map = useMap()

  useEffect(() => {
    if (!boundaries.length) return
    if (!map.getPane(MASK_PANE)) {
      const pane = map.createPane(MASK_PANE)
      pane.style.zIndex = '250'
      pane.style.pointerEvents = 'none'
    }
    const holes = boundaries.flatMap((b) => extractHoleRings(b.geometry))
    if (!holes.length) return

    const mask = L.polygon([WORLD_OUTER_RING, ...holes], {
      pane: MASK_PANE,
      stroke: false,
      fillColor: basemap === 'satellite' ? '#0f172a' : '#f4f7fb',
      fillOpacity: 1,
      interactive: false,
    }).addTo(map)

    return () => {
      map.removeLayer(mask)
    }
  }, [map, boundaries, basemap])

  return null
}

interface ViewportControllerProps {
  boundaries: MapBoundaryFeatureItem[]
  nandedBoundary: MapBoundaryFeatureItem | null
  pinnedCases: PinnedCase[]
  focusedTalukaKey: string | null
  resetNandedSignal: number
  fitAllSignal: number
  focusPinsSignal: number
  selectedCasePos: [number, number] | null
  fullscreen: boolean
}

const MapViewportController: React.FC<ViewportControllerProps> = ({
  boundaries,
  nandedBoundary,
  pinnedCases,
  focusedTalukaKey,
  resetNandedSignal,
  fitAllSignal,
  focusPinsSignal,
  selectedCasePos,
  fullscreen,
}) => {
  const map = useMap()
  const didInitialFitRef = useRef(false)

  const nandedBounds = useMemo(() => {
    if (!nandedBoundary) return null
    try {
      const b = L.geoJSON(nandedBoundary.geometry as unknown as GeoJSON.GeoJsonObject).getBounds()
      return b.isValid() ? b : null
    } catch {
      return null
    }
  }, [nandedBoundary])

  const districtBounds = useMemo(() => {
    if (!boundaries.length) return null
    try {
      const group = L.featureGroup(
        boundaries.map((b) => L.geoJSON(b.geometry as unknown as GeoJSON.GeoJsonObject)),
      )
      const b = group.getBounds()
      return b.isValid() ? b : null
    } catch {
      return null
    }
  }, [boundaries])

  // Lock panning strictly to Nanded District (all 16 talukas) & open showing all 16 talukas.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      map.invalidateSize()
      if (districtBounds) {
        const padded = districtBounds.pad(0.05)
        map.setMaxBounds(padded)
        const minFitZoom = map.getBoundsZoom(padded, false)
        if (Number.isFinite(minFitZoom)) {
          map.setMinZoom(minFitZoom)
        }
        if (!didInitialFitRef.current) {
          map.fitBounds(districtBounds, { padding: [20, 20], animate: false })
          didInitialFitRef.current = true
        }
      }
    }, 100)
    return () => window.clearTimeout(timer)
  }, [map, districtBounds, fullscreen])

  useEffect(() => {
    if (resetNandedSignal === 0 || !nandedBounds) return
    map.fitBounds(nandedBounds, { padding: [56, 56], maxZoom: 12, animate: true })
  }, [resetNandedSignal, nandedBounds, map])

  useEffect(() => {
    if (fitAllSignal === 0 || !districtBounds) return
    map.fitBounds(districtBounds, { padding: [20, 20], animate: true })
  }, [fitAllSignal, districtBounds, map])

  useEffect(() => {
    if (!focusedTalukaKey || !didInitialFitRef.current) return
    const target = boundaries.find((b) => normalizeTalukaKey(b.name) === focusedTalukaKey)
    if (!target) return
    const bounds = L.geoJSON(target.geometry as unknown as GeoJSON.GeoJsonObject).getBounds()
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [44, 44], maxZoom: 12, animate: true })
    }
  }, [focusedTalukaKey, boundaries, map])

  useEffect(() => {
    if (focusPinsSignal === 0 || pinnedCases.length === 0) return
    const bounds = L.latLngBounds(pinnedCases.map((p) => [p.lat, p.lon] as [number, number]))
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [60, 60], maxZoom: 16 })
    }
  }, [focusPinsSignal, pinnedCases, map])

  useEffect(() => {
    if (!selectedCasePos) return
    map.setView(selectedCasePos, Math.max(map.getZoom(), 15), { animate: true })
  }, [selectedCasePos, map])

  return null
}

export interface NandedTalukaMapProps {
  cases: CityCase[]
  selectedId: string | null
  fullscreen: boolean
  onToggleFullscreen: () => void
  onSelectCase: (grievanceId: string) => void
}

type BasemapMode = 'road' | 'satellite'

export const NandedTalukaMap: React.FC<NandedTalukaMapProps> = ({
  cases,
  selectedId,
  fullscreen,
  onToggleFullscreen,
  onSelectCase,
}) => {
  const [boundaries, setBoundaries] = useState<MapBoundaryFeatureItem[]>([])
  const [loadingBounds, setLoadingBounds] = useState(true)
  const [basemap, setBasemap] = useState<BasemapMode>('road')
  const [focusedTalukaKey, setFocusedTalukaKey] = useState<string>('')
  const [resetNandedSignal, setResetNandedSignal] = useState(0)
  const [fitAllSignal, setFitAllSignal] = useState(0)
  const [focusPinsSignal, setFocusPinsSignal] = useState(0)
  const [geocoded, setGeocoded] = useState<Record<string, { lat: number; lon: number }>>({})
  const [geocodingBusy, setGeocodingBusy] = useState(false)

  // Load all 16 verified Nanded District taluka polygons from PostGIS via /api/v1/map/layers.
  useEffect(() => {
    let active = true
    void fetchCitizenMapLayers()
      .then((res) => {
        if (!active) return
        setBoundaries(res.taluka_boundaries ?? [])
      })
      .catch(() => {
        if (active) setBoundaries([])
      })
      .finally(() => {
        if (active) setLoadingBounds(false)
      })
    return () => {
      active = false
    }
  }, [])

  // Resolve manual-address cases (without GPS) via cached backend Nominatim geocoding.
  useEffect(() => {
    const uniqueQueries = Array.from(
      new Set(
        cases
          .filter((c) => !c.position && !geocoded[c.grievance_id])
          .map((c) => buildSearchQuery(c))
          .filter((q): q is string => Boolean(q) && !GEOCODE_CACHE.has(q as string)),
      ),
    ).slice(0, 8)

    if (uniqueQueries.length === 0) return

    let cancelled = false
    void (async () => {
      setGeocodingBusy(true)
      const updates: Record<string, { lat: number; lon: number }> = {}
      for (const query of uniqueQueries) {
        if (cancelled) break
        try {
          const res = await forwardGeocodeAddress({ query, language: 'en', limit: 1 })
          const top = res.results?.[0]
          const hit =
            top && isWithinDistrict(top.latitude, top.longitude)
              ? { lat: top.latitude, lon: top.longitude }
              : null
          GEOCODE_CACHE.set(query, hit)
          if (hit) {
            for (const c of cases) {
              if (!c.position && buildSearchQuery(c) === query) {
                updates[c.grievance_id] = hit
              }
            }
          }
        } catch {
          GEOCODE_CACHE.set(query, null)
        }
      }
      if (!cancelled && Object.keys(updates).length > 0) {
        setGeocoded((prev) => ({ ...prev, ...updates }))
      }
      if (!cancelled) setGeocodingBusy(false)
    })()

    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cases])

  const nandedBoundary = useMemo(
    () => boundaries.find((b) => normalizeTalukaKey(b.name) === 'nanded') ?? null,
    [boundaries],
  )

  const talukaCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const c of cases) {
      if (!c.taluka) continue
      const key = normalizeTalukaKey(c.taluka)
      counts.set(key, (counts.get(key) ?? 0) + 1)
    }
    return counts
  }, [cases])

  const talukaLabels = useMemo(() => {
    return boundaries
      .map((b) => {
        const center = computePolygonCenter(b)
        if (!center) return null
        const key = normalizeTalukaKey(b.name)
        return {
          key,
          name: b.name,
          count: talukaCounts.get(key) ?? 0,
          center,
        }
      })
      .filter((x): x is { key: string; name: string; count: number; center: [number, number] } =>
        Boolean(x),
      )
  }, [boundaries, talukaCounts])

  const pinnedCases = useMemo<PinnedCase[]>(() => {
    return cases
      .map((c) => {
        if (c.position && isWithinDistrict(c.position.latitude, c.position.longitude)) {
          return {
            record: c,
            lat: c.position.latitude,
            lon: c.position.longitude,
            approximate: false,
          }
        }
        const query = buildSearchQuery(c)
        const approx =
          geocoded[c.grievance_id] ?? (query ? GEOCODE_CACHE.get(query) ?? null : null)
        if (approx && isWithinDistrict(approx.lat, approx.lon)) {
          return {
            record: c,
            lat: approx.lat,
            lon: approx.lon,
            approximate: true,
          }
        }
        return null
      })
      .filter((x): x is PinnedCase => Boolean(x))
  }, [cases, geocoded])

  // Fan out identical GPS points slightly so overlapping issues remain individually clickable.
  const displayPins = useMemo(() => {
    const groups = new Map<string, PinnedCase[]>()
    for (const pin of pinnedCases) {
      const bucket = `${pin.lat.toFixed(5)},${pin.lon.toFixed(5)}`
      groups.set(bucket, [...(groups.get(bucket) ?? []), pin])
    }
    const out: Array<PinnedCase & { displayLat: number; displayLon: number }> = []
    for (const list of groups.values()) {
      if (list.length === 1) {
        out.push({ ...list[0], displayLat: list[0].lat, displayLon: list[0].lon })
      } else {
        const radius = 0.00018
        list.forEach((pin, idx) => {
          const angle = (2 * Math.PI * idx) / list.length
          out.push({
            ...pin,
            displayLat: pin.lat + Math.sin(angle) * radius,
            displayLon: pin.lon + Math.cos(angle) * radius,
          })
        })
      }
    }
    return out
  }, [pinnedCases])

  const exactCount = pinnedCases.filter((p) => !p.approximate).length
  const approxCount = pinnedCases.filter((p) => p.approximate).length
  const unpinnedCount = Math.max(0, cases.length - pinnedCases.length)

  const selectedCasePos = useMemo<[number, number] | null>(() => {
    if (!selectedId) return null
    const match = displayPins.find((p) => p.record.grievance_id === selectedId)
    return match ? [match.displayLat, match.displayLon] : null
  }, [selectedId, displayPins])

  const buildPolygonStyle = (name: string): PathOptions => {
    const key = normalizeTalukaKey(name)
    const isFocused = key === focusedTalukaKey
    if (isFocused) {
      return {
        color: basemap === 'satellite' ? '#ffffff' : '#0f4c5c',
        weight: 2.8,
        opacity: 1,
        fill: false,
      }
    }
    return {
      color: basemap === 'satellite' ? 'rgba(248,250,252,0.55)' : 'rgba(51,65,85,0.42)',
      weight: 1.2,
      opacity: 1,
      dashArray: '4 3',
      fill: false,
    }
  }

  return (
    <div
      className="relative h-full w-full overflow-hidden rounded-xl border border-[var(--ls-divider)]"
      style={{ background: basemap === 'satellite' ? '#0f172a' : '#dce6f0' }}
    >
      {/* Clean Compact Top Toolbar */}
      <div className="pointer-events-none absolute inset-x-3 top-3 z-[450] flex flex-wrap items-center justify-between gap-2">
        <div className="pointer-events-auto flex flex-wrap items-center gap-1 rounded-lg border border-slate-200 bg-white/95 p-1 shadow-sm backdrop-blur">
          <button
            type="button"
            aria-pressed={basemap === 'road'}
            onClick={() => setBasemap('road')}
            className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-colors ${
              basemap === 'road'
                ? 'bg-[var(--ls-brand)] text-white'
                : 'text-slate-800 hover:bg-slate-100'
            }`}
          >
            Street Map
          </button>
          <button
            type="button"
            aria-pressed={basemap === 'satellite'}
            onClick={() => setBasemap('satellite')}
            className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-colors ${
              basemap === 'satellite'
                ? 'bg-[var(--ls-brand)] text-white'
                : 'text-slate-800 hover:bg-slate-100'
            }`}
          >
            Satellite
          </button>
          <span aria-hidden="true" className="mx-0.5 h-4 w-px bg-slate-200" />
          <button
            type="button"
            onClick={() => {
              setFocusedTalukaKey('nanded')
              setResetNandedSignal((n) => n + 1)
            }}
            className={`rounded-md px-2.5 py-1 text-xs font-medium ${
              focusedTalukaKey === 'nanded'
                ? 'bg-slate-100 font-semibold text-[#0f4c5c]'
                : 'text-slate-800 hover:bg-slate-100'
            }`}
          >
            Nanded
          </button>
          <button
            type="button"
            onClick={() => {
              setFocusedTalukaKey('')
              setFitAllSignal((n) => n + 1)
            }}
            className={`rounded-md px-2.5 py-1 text-xs font-medium ${
              !focusedTalukaKey
                ? 'bg-slate-100 font-semibold text-[#0f4c5c]'
                : 'text-slate-800 hover:bg-slate-100'
            }`}
          >
            All 16 talukas
          </button>
          <button
            type="button"
            disabled={pinnedCases.length === 0}
            onClick={() => setFocusPinsSignal((n) => n + 1)}
            className="rounded-md px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-40"
          >
            Focus pins
          </button>
          <button
            type="button"
            onClick={onToggleFullscreen}
            className="rounded-md px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-100"
          >
            {fullscreen ? 'Exit' : 'Fullscreen'}
          </button>
        </div>

        {/* Live Status Badge */}
        <div className="pointer-events-auto flex items-center gap-2 rounded-lg border border-slate-200 bg-white/95 px-2.5 py-1.5 text-[11px] text-slate-900 shadow-sm backdrop-blur">
          <span className="font-semibold">
            {focusedTalukaKey
              ? `${
                  boundaries.find((b) => normalizeTalukaKey(b.name) === focusedTalukaKey)?.name ??
                  'Nanded'
                } Taluka`
              : 'Nanded District · 16 Talukas'}
          </span>
          <span aria-hidden="true" className="h-3.5 w-px bg-slate-200" />
          <span className="inline-flex items-center gap-1 font-semibold tabular-nums text-emerald-700">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" />
            {pinnedCases.length} pinned
          </span>
          {geocodingBusy ? <span className="text-slate-500">· locating…</span> : null}
        </div>
      </div>

      {/* Real Street / Satellite Map with Dimmed District Spotlight & Highlighted Taluka Names */}
      {loadingBounds ? (
        <div className="flex h-full items-center justify-center text-xs text-slate-600">
          Loading Nanded map…
        </div>
      ) : (
        <MapContainer
          center={NANDED_CITY_CENTER}
          zoom={9}
          minZoom={8}
          maxZoom={19}
          maxBoundsViscosity={1.0}
          zoomControl={false}
          className="h-full w-full"
          style={{ background: basemap === 'satellite' ? '#0f172a' : '#f4f7fb' }}
        >
          <ZoomControl position="bottomright" />
          <TileLayer
            key={basemap}
            url={basemap === 'satellite' ? SATELLITE_TILE_URL : ACTIVE_TILE_PROVIDER.url}
            attribution={
              basemap === 'satellite' ? SATELLITE_ATTRIBUTION : ACTIVE_TILE_PROVIDER.attribution
            }
            maxNativeZoom={basemap === 'satellite' ? 17 : 18}
            maxZoom={19}
            minZoom={9}
          />

          <MapViewportController
            boundaries={boundaries}
            nandedBoundary={nandedBoundary}
            pinnedCases={pinnedCases}
            focusedTalukaKey={focusedTalukaKey}
            resetNandedSignal={resetNandedSignal}
            fitAllSignal={fitAllSignal}
            focusPinsSignal={focusPinsSignal}
            selectedCasePos={selectedCasePos}
            fullscreen={fullscreen}
          />

          {/* Hard mask: only Nanded + its 15 neighbouring talukas are visible */}
          {boundaries.length > 0 ? (
            <SpotlightMaskLayer boundaries={boundaries} basemap={basemap} />
          ) : null}

          {/* All 16 Taluka Borders (subtle surrounding outlines; bold crisp outline on focused taluka) */}
          {boundaries.map((b) => {
            const key = normalizeTalukaKey(b.name)
            const count = talukaCounts.get(key) ?? 0
            return (
              <GeoJSON
                key={`${b.id}-${basemap}-${focusedTalukaKey}`}
                data={b.geometry as unknown as GeoJSON.GeoJsonObject}
                style={() => buildPolygonStyle(b.name)}
                onEachFeature={(_feature, layer: Layer) => {
                  layer.bindTooltip(
                    `<strong>${b.name}</strong>${count > 0 ? ` · ${count} issue${count === 1 ? '' : 's'}` : ''}`,
                    { sticky: true, direction: 'top' },
                  )
                  layer.on({
                    click: (e: LeafletMouseEvent) => {
                      L.DomEvent.stopPropagation(e)
                      setFocusedTalukaKey(key)
                    },
                  })
                }}
              />
            )
          })}

          {/* Highlighted Taluka Name Pills (active taluka stands out sharply; neighbours stay crisp & legible) */}
          {talukaLabels.map((lbl) => {
            const isFocused = lbl.key === focusedTalukaKey
            const bg = isFocused
              ? '#0f4c5c'
              : basemap === 'satellite'
                ? 'rgba(15,23,42,0.78)'
                : 'rgba(255,255,255,0.88)'
            const fg = isFocused
              ? '#ffffff'
              : basemap === 'satellite'
                ? '#e2e8f0'
                : '#1e293b'
            const border = isFocused
              ? '1.5px solid #ffffff'
              : basemap === 'satellite'
                ? '1px solid rgba(255,255,255,0.28)'
                : '1px solid rgba(15,23,42,0.18)'
            const countColor = isFocused ? '#a7f3d0' : '#0f4c5c'
            return (
              <Marker
                key={`label-${lbl.key}-${focusedTalukaKey}-${basemap}`}
                position={lbl.center}
                zIndexOffset={isFocused ? 400 : 100}
                eventHandlers={{
                  click: () => setFocusedTalukaKey(lbl.key),
                }}
                icon={L.divIcon({
                  className: 'nanded-taluka-label',
                  html: `<div style="display:inline-flex;align-items:center;gap:4px;white-space:nowrap;transform:translate(-50%,-50%);padding:${
                    isFocused ? '3px 9px' : '2px 7px'
                  };border-radius:999px;background:${bg};border:${border};box-shadow:0 1px 4px rgba(15,23,42,0.2);font-size:${
                    isFocused ? '12px' : '10.5px'
                  };font-weight:${isFocused ? '700' : '600'};color:${fg};line-height:1.2;cursor:pointer;">${lbl.name}${
                    lbl.count > 0
                      ? `<span style="font-size:10px;font-weight:700;color:${countColor};">(${lbl.count})</span>`
                      : ''
                  }</div>`,
                  iconSize: [0, 0],
                  iconAnchor: [0, 0],
                })}
              />
            )
          })}

          {/* Real-Time Google-Maps-Style Teardrop Issue Pins */}
          {displayPins.map(({ record, displayLat, displayLon, approximate }) => {
            const isSelected = record.grievance_id === selectedId
            const color = PRIORITY_COLORS[record.priority] ?? '#24586D'
            return (
              <Marker
                key={record.grievance_id}
                position={[displayLat, displayLon]}
                icon={makePinIcon(color, { selected: isSelected, approximate })}
                zIndexOffset={isSelected ? 1000 : approximate ? 600 : 800}
                eventHandlers={{
                  click: () => onSelectCase(record.grievance_id),
                }}
              >
                <Popup>
                  <div className="min-w-[210px] space-y-1 text-xs text-slate-900">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-[#24586D]">
                        {record.tracking_ref}
                      </span>
                      <span
                        className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-white"
                        style={{ backgroundColor: color }}
                      >
                        {record.priority}
                      </span>
                    </div>
                    <p className="font-medium leading-snug text-slate-900">{record.title}</p>
                    <p className="text-[11px] text-slate-600">
                      {record.area_label || record.taluka || 'Nanded'}
                    </p>
                    <p className="text-[10px] text-slate-500">
                      {record.status} · {approximate ? 'Address lookup (approx.)' : 'Confirmed GPS'}
                    </p>
                    <a
                      href={`/officer/grievances/${encodeURIComponent(record.tracking_ref)}`}
                      className="mt-1 inline-block font-semibold text-[#24586D] underline"
                    >
                      Open case
                    </a>
                  </div>
                </Popup>
              </Marker>
            )
          })}
        </MapContainer>
      )}

      {/* Compact Bottom Legend */}
      <div className="pointer-events-auto absolute bottom-3 left-3 z-[450] flex max-w-[92%] flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-slate-200 bg-white/95 px-3 py-1.5 text-[10px] text-slate-900 shadow-sm backdrop-blur">
        {(['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'] as const).map((p) => (
          <span key={p} className="inline-flex items-center gap-1 font-medium">
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: PRIORITY_COLORS[p] }}
            />
            {p[0] + p.slice(1).toLowerCase()}
          </span>
        ))}
        <span aria-hidden="true" className="h-3 w-px bg-slate-200" />
        <span className="tabular-nums text-slate-600">
          GPS: <strong>{exactCount}</strong> · Address: <strong>{approxCount}</strong>
          {unpinnedCount > 0 ? ` · Unlocated: ${unpinnedCount}` : ''}
        </span>
      </div>
    </div>
  )
}
