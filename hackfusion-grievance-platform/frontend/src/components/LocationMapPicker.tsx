import React, { type ComponentProps, useEffect, useState } from 'react'
import L from 'leaflet'
import markerIcon2x from 'leaflet/dist/images/marker-icon-2x.png'
import markerIcon from 'leaflet/dist/images/marker-icon.png'
import markerShadow from 'leaflet/dist/images/marker-shadow.png'
import {
  Circle,
  CircleMarker,
  GeoJSON,
  MapContainer,
  Marker,
  Popup,
  TileLayer,
  useMap,
  useMapEvents,
} from 'react-leaflet'
import type { Coordinates } from '../features/location/location-types'
import { ACTIVE_TILE_PROVIDER, DEFAULT_MAP_VIEWPORT } from '../features/location/map-config'
import {
  applyServerLayerAvailability,
  createInitialMapLayers,
  type MapLayerDefinition,
  type MapLayerId,
  resetMapLayersToDefault,
  toggleMapLayerVisibility,
} from '../features/location/map-layers'
import { useLocale } from '../i18n/localeContextState'
import { fetchCitizenMapLayers } from '../services/loksunoApi'
import type { CitizenMapLayersResponse } from '../types/citizen'
import { MapLayerControl } from './MapLayerControl'

const DEFAULT_PIN_ICON = L.icon({
  iconUrl: markerIcon,
  iconRetinaUrl: markerIcon2x,
  shadowUrl: markerShadow,
  iconSize: [25, 41],
  iconAnchor: [12, 41],
  shadowSize: [41, 41],
})

interface LocationMapPickerProps {
  pinCoords: Coordinates
  gpsOrigin: Coordinates | null
  accuracyMetres: number | null
  onMovePin: (coords: Coordinates) => void
}

const MapClickRepositioner: React.FC<{ onSelect: (coords: Coordinates) => void }> = ({
  onSelect,
}) => {
  useMapEvents({
    click(event) {
      onSelect({ lat: event.latlng.lat, lng: event.latlng.lng })
    },
  })
  return null
}

const MapViewportSync: React.FC<{
  center: Coordinates
  resetNonce: number
}> = ({ center, resetNonce }) => {
  const map = useMap()
  useEffect(() => {
    const targetZoom =
      resetNonce > 0
        ? DEFAULT_MAP_VIEWPORT.gpsCaptureZoom
        : Math.max(map.getZoom(), DEFAULT_MAP_VIEWPORT.gpsCaptureZoom)
    map.setView([center.lat, center.lng], targetZoom)
  }, [map, center.lat, center.lng, resetNonce])
  return null
}

/**
 * Interactive Leaflet + OpenStreetMap pin picker with configurable GIS overlays.
 * Marker drag/click behavior adapted from FixMyStreet web/js/map-OpenLayers.js;
 * multi-layer registry & visibility toggling adapted from Sahana Eden s3.gis.js.
 */
export const LocationMapPicker: React.FC<LocationMapPickerProps> = ({
  pinCoords,
  gpsOrigin,
  accuracyMetres,
  onMovePin,
}) => {
  const { t } = useLocale()
  const [layers, setLayers] = useState<MapLayerDefinition[]>(() => createInitialMapLayers())
  const [isLayerPanelOpen, setIsLayerPanelOpen] = useState(false)
  const [layerData, setLayerData] = useState<CitizenMapLayersResponse | null>(null)
  const [hasLoadedLayers, setHasLoadedLayers] = useState(false)
  const [layersLoading, setLayersLoading] = useState(false)
  const [layersError, setLayersError] = useState<string | null>(null)
  const [resetViewportNonce, setResetViewportNonce] = useState(0)

  const ensureLayersLoaded = async () => {
    if (hasLoadedLayers || layersLoading) return
    setLayersLoading(true)
    setLayersError(null)
    try {
      const response = await fetchCitizenMapLayers()
      setLayerData(response)
      setLayers((prev) => applyServerLayerAvailability(prev, response))
      setHasLoadedLayers(true)
    } catch {
      setLayersError(t('newGrievance.mapLayers.loadError'))
    } finally {
      setLayersLoading(false)
    }
  }

  const handleTogglePanel = () => {
    const nextOpen = !isLayerPanelOpen
    setIsLayerPanelOpen(nextOpen)
    if (nextOpen && !hasLoadedLayers) {
      void ensureLayersLoaded()
    }
  }

  const handleToggleLayer = (layerId: MapLayerId) => {
    setLayers((prev) => toggleMapLayerVisibility(prev, layerId))
    if (layerId === 'my_submitted_grievances' && !hasLoadedLayers) {
      void ensureLayersLoaded()
    }
  }

  const handleResetView = () => {
    setLayers((prev) => resetMapLayersToDefault(prev))
    setResetViewportNonce((prev) => prev + 1)
  }

  const getLayer = (id: MapLayerId) => layers.find((layer) => layer.id === id)
  const baseVisible = getLayer('osm_standard')?.visible ?? true
  const currentPinVisible = getLayer('current_grievance_pin')?.visible ?? true
  const myGrievancesVisible =
    Boolean(getLayer('my_submitted_grievances')?.available) &&
    Boolean(getLayer('my_submitted_grievances')?.visible)
  const talukaBoundariesVisible =
    Boolean(getLayer('taluka_boundaries')?.available) &&
    Boolean(getLayer('taluka_boundaries')?.visible)
  const deptAreasVisible =
    Boolean(getLayer('department_service_areas')?.available) &&
    Boolean(getLayer('department_service_areas')?.visible)

  const syncCenter = resetViewportNonce > 0 ? pinCoords : gpsOrigin ?? pinCoords

  return (
    <div className="space-y-2.5">
      <MapLayerControl
        layers={layers}
        isOpen={isLayerPanelOpen}
        isLoadingData={layersLoading}
        loadError={layersError}
        onTogglePanel={handleTogglePanel}
        onClosePanel={() => setIsLayerPanelOpen(false)}
        onToggleLayer={handleToggleLayer}
        onResetView={handleResetView}
      />

      <div
        role="region"
        aria-label={t('newGrievance.mapRegionAriaLabel')}
        className="relative z-0 overflow-hidden rounded-lg border border-slate-300 bg-slate-100"
      >
        <MapContainer
          center={[pinCoords.lat, pinCoords.lng]}
          zoom={DEFAULT_MAP_VIEWPORT.gpsCaptureZoom}
          scrollWheelZoom={true}
          className="h-64 w-full sm:h-72"
        >
          {baseVisible ? (
            <TileLayer
              url={ACTIVE_TILE_PROVIDER.url}
              attribution={ACTIVE_TILE_PROVIDER.attribution}
              maxZoom={ACTIVE_TILE_PROVIDER.maxZoom}
              minZoom={ACTIVE_TILE_PROVIDER.minZoom}
            />
          ) : null}

          <MapViewportSync center={syncCenter} resetNonce={resetViewportNonce} />
          <MapClickRepositioner onSelect={onMovePin} />

          {talukaBoundariesVisible &&
          layerData?.taluka_boundaries.map((boundary) => (
            <GeoJSON
              key={`taluka-${boundary.id}`}
              data={boundary.geometry as unknown as ComponentProps<typeof GeoJSON>['data']}
              pathOptions={{ color: '#0f2942', weight: 2, fillOpacity: 0.08 }}
            />
          ))}

          {deptAreasVisible &&
          layerData?.department_service_areas.map((area) => (
            <GeoJSON
              key={`dept-${area.id}`}
              data={area.geometry as unknown as ComponentProps<typeof GeoJSON>['data']}
              pathOptions={{ color: '#1d4ed8', weight: 1.5, dashArray: '4 4', fillOpacity: 0.06 }}
            />
          ))}

          {myGrievancesVisible &&
          layerData?.my_grievances.map((item) => (
            <CircleMarker
              key={`my-grievance-${item.id}`}
              center={[item.latitude, item.longitude]}
              radius={7}
              pathOptions={{
                color: '#0f2942',
                fillColor: '#475569',
                fillOpacity: 0.85,
                weight: 2,
              }}
            >
              <Popup>
                <div className="space-y-0.5 text-xs">
                  <div translate="no" className="notranslate font-mono font-semibold text-slate-900">
                    {item.tracking_ref}
                  </div>
                  <div translate="no" className="notranslate font-medium text-slate-800">
                    {item.title}
                  </div>
                  <div className="text-slate-600">
                    {item.category_name} · {item.status_label}
                  </div>
                </div>
              </Popup>
            </CircleMarker>
          ))}

          {currentPinVisible && gpsOrigin && accuracyMetres !== null && accuracyMetres > 0 ? (
            <Circle
              center={[gpsOrigin.lat, gpsOrigin.lng]}
              radius={accuracyMetres}
              pathOptions={{
                color: '#1d4ed8',
                fillColor: '#3b82f6',
                fillOpacity: 0.12,
                weight: 1.5,
              }}
            />
          ) : null}

          {currentPinVisible ? (
            <Marker
              position={[pinCoords.lat, pinCoords.lng]}
              draggable={true}
              icon={DEFAULT_PIN_ICON}
              eventHandlers={{
                dragend(event) {
                  const marker = event.target as L.Marker
                  const next = marker.getLatLng()
                  onMovePin({ lat: next.lat, lng: next.lng })
                },
              }}
            />
          ) : null}
        </MapContainer>
      </div>
    </div>
  )
}
