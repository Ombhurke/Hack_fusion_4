import type { Coordinates } from './location-types'

/**
 * Tile layer configuration model adapted from Sahana Eden's GIS layer abstraction
 * (modules/core/gis/layers.py and static/scripts/S3/s3.ui.gis.js) so basemap providers
 * can be swapped cleanly without modifying map UI components.
 */
export interface MapTileProviderConfig {
  id: string
  name: string
  url: string
  attribution: string
  maxZoom: number
  minZoom: number
}

export const OSM_STANDARD_TILE_PROVIDER: MapTileProviderConfig = {
  id: 'osm-standard',
  name: 'OpenStreetMap',
  url:
    (import.meta.env.VITE_MAP_TILE_URL as string | undefined)?.trim() ||
    'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  attribution:
    (import.meta.env.VITE_MAP_TILE_ATTRIBUTION as string | undefined)?.trim() ||
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  maxZoom: 19,
  minZoom: 4,
}

export const ACTIVE_TILE_PROVIDER: MapTileProviderConfig = OSM_STANDARD_TILE_PROVIDER

export const DEFAULT_MAP_VIEWPORT: {
  fallbackCenter: Coordinates
  fallbackZoom: number
  gpsCaptureZoom: number
  chooseCenter: Coordinates
  chooseZoom: number
} = {
  // Statewide Maharashtra framing fallback only; never persisted as grievance coordinates.
  fallbackCenter: { lat: 19.7515, lng: 75.7139 },
  fallbackZoom: 6,
  gpsCaptureZoom: 16,
  // Opening view of Nanded city for a citizen who taps the map. Never persisted either.
  chooseCenter: { lat: 19.1505, lng: 77.306 },
  chooseZoom: 14,
}

export const LOW_ACCURACY_THRESHOLD_METRES = 100
export const GEOLOCATION_TIMEOUT_MS = 10_000
