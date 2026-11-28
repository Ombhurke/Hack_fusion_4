import React, { useEffect } from 'react'
import L from 'leaflet'
import markerIcon2x from 'leaflet/dist/images/marker-icon-2x.png'
import markerIcon from 'leaflet/dist/images/marker-icon.png'
import markerShadow from 'leaflet/dist/images/marker-shadow.png'
import { Circle, MapContainer, Marker, TileLayer, useMap, useMapEvents } from 'react-leaflet'
import type { Coordinates } from '../features/location/location-types'
import { ACTIVE_TILE_PROVIDER, DEFAULT_MAP_VIEWPORT } from '../features/location/map-config'
import { useLocale } from '../i18n/localeContextState'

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

const MapViewportSync: React.FC<{ center: Coordinates }> = ({ center }) => {
  const map = useMap()
  useEffect(() => {
    map.setView([center.lat, center.lng], Math.max(map.getZoom(), DEFAULT_MAP_VIEWPORT.gpsCaptureZoom))
  }, [map, center.lat, center.lng])
  return null
}

/**
 * Interactive Leaflet + OpenStreetMap pin picker.
 * Marker drag and map-click coordinate update behavior adapted from
 * FixMyStreet web/js/map-OpenLayers.js (begin_report / update_pin).
 */
export const LocationMapPicker: React.FC<LocationMapPickerProps> = ({
  pinCoords,
  gpsOrigin,
  accuracyMetres,
  onMovePin,
}) => {
  const { t } = useLocale()
  const recenterTarget = gpsOrigin ?? pinCoords

  return (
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
        <TileLayer
          url={ACTIVE_TILE_PROVIDER.url}
          attribution={ACTIVE_TILE_PROVIDER.attribution}
          maxZoom={ACTIVE_TILE_PROVIDER.maxZoom}
          minZoom={ACTIVE_TILE_PROVIDER.minZoom}
        />
        <MapViewportSync center={recenterTarget} />
        <MapClickRepositioner onSelect={onMovePin} />

        {gpsOrigin && accuracyMetres !== null && accuracyMetres > 0 ? (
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
      </MapContainer>
    </div>
  )
}
