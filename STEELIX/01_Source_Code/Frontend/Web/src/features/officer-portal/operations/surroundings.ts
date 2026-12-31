import { ACTIVE_TILE_PROVIDER } from '../../location/map-config'
import type { CityMap, Point } from './cityMap'

export interface MapTile extends Point { url: string; width: number; depth: number }

/** Street-map tiles, in the metres of a city map, for the square of `radius` around a point. */
export function tilesAround(map: CityMap, middle: Point, radius: number, zoom: number): MapTile[] {
  const n = 2 ** zoom
  const column = (longitude: number) => Math.floor(((longitude + 180) / 360) * n)
  const row = (latitude: number) => Math.floor(((1 - Math.asinh(Math.tan((latitude * Math.PI) / 180)) / Math.PI) / 2) * n)
  const corner = (x: number, y: number) => map.locate((Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / n))) * 180) / Math.PI, (x / n) * 360 - 180)
  const northWest = map.coordinates({ x: middle.x - radius, z: middle.z - radius })
  const southEast = map.coordinates({ x: middle.x + radius, z: middle.z + radius })
  const tiles: MapTile[] = []
  for (let x = column(northWest.longitude); x <= column(southEast.longitude); x += 1) {
    for (let y = row(northWest.latitude); y <= row(southEast.latitude); y += 1) {
      const [a, b] = [corner(x, y), corner(x + 1, y + 1)]
      const url = ACTIVE_TILE_PROVIDER.url.replace('{z}', `${zoom}`).replace('{x}', `${x}`).replace('{y}', `${y}`).replace('{s}', 'a')
      tiles.push({ url, x: (a.x + b.x) / 2, z: (a.z + b.z) / 2, width: b.x - a.x, depth: b.z - a.z })
    }
  }
  return tiles
}

/** The ground for issues beside a city model: a wide street map, then a sharper one where the issues are. */
export function surroundings(map: CityMap, outside: Point[]): MapTile[] {
  if (!outside.length) return []
  const radius = Math.max(3000, ...outside.map((p) => Math.max(Math.abs(p.x), Math.abs(p.z)) + 1500))
  const detail = new Map(outside.flatMap((p) => tilesAround(map, p, 250, 16)).map((t) => [t.url, t]))
  // shortcut: at most 48 sharp tiles, raise it when issues are spread over more than a dozen places.
  return [...tilesAround(map, { x: 0, z: 0 }, radius, radius > 6000 ? 13 : 14), ...[...detail.values()].slice(0, 48)]
}
