import type { TranslationKey } from '../../i18n/i18n'
import type { CitizenMapLayersResponse } from '../../types/citizen'

/**
 * Modular GIS layer registry adapted from Sahana Eden's Layer / GISLayerEntityModel
 * catalog pattern (eden/modules/core/gis/layers.py, eden/modules/s3db/gis.py, and
 * eden/static/scripts/S3/s3.gis.js) and FixMyStreet's multi-marker overlay controls
 * (fixmystreet/web/js/map-OpenLayers.js).
 */
export type MapLayerCategory = 'base' | 'citizen_overlay' | 'administrative_overlay'

export type MapLayerId =
  | 'osm_standard'
  | 'current_grievance_pin'
  | 'my_submitted_grievances'
  | 'taluka_boundaries'
  | 'department_service_areas'

export interface MapLayerDefinition {
  id: MapLayerId
  category: MapLayerCategory
  nameKey: TranslationKey
  descriptionKey: TranslationKey
  dataSourceKey: TranslationKey
  privacyKey: TranslationKey
  defaultVisible: boolean
  visible: boolean
  available: boolean
  unavailableReasonKey?: TranslationKey
  featureCount?: number
  isBaseLayer?: boolean
}

export const INITIAL_MAP_LAYERS: readonly MapLayerDefinition[] = [
  {
    id: 'osm_standard',
    category: 'base',
    nameKey: 'newGrievance.mapLayers.items.osm_standard.name',
    descriptionKey: 'newGrievance.mapLayers.items.osm_standard.description',
    dataSourceKey: 'newGrievance.mapLayers.sources.osm',
    privacyKey: 'newGrievance.mapLayers.privacy.noPiiTiles',
    defaultVisible: true,
    visible: true,
    available: true,
    isBaseLayer: true,
  },
  {
    id: 'current_grievance_pin',
    category: 'citizen_overlay',
    nameKey: 'newGrievance.mapLayers.items.current_grievance_pin.name',
    descriptionKey: 'newGrievance.mapLayers.items.current_grievance_pin.description',
    dataSourceKey: 'newGrievance.mapLayers.sources.browserGps',
    privacyKey: 'newGrievance.mapLayers.privacy.localUntilSubmit',
    defaultVisible: true,
    visible: true,
    available: true,
  },
  {
    id: 'my_submitted_grievances',
    category: 'citizen_overlay',
    nameKey: 'newGrievance.mapLayers.items.my_submitted_grievances.name',
    descriptionKey: 'newGrievance.mapLayers.items.my_submitted_grievances.description',
    dataSourceKey: 'newGrievance.mapLayers.sources.citizenRecords',
    privacyKey: 'newGrievance.mapLayers.privacy.ownNonSensitiveOnly',
    defaultVisible: false,
    visible: false,
    available: true,
    featureCount: 0,
  },
  {
    id: 'taluka_boundaries',
    category: 'administrative_overlay',
    nameKey: 'newGrievance.mapLayers.items.taluka_boundaries.name',
    descriptionKey: 'newGrievance.mapLayers.items.taluka_boundaries.description',
    dataSourceKey: 'newGrievance.mapLayers.sources.jurisdictionsDb',
    privacyKey: 'newGrievance.mapLayers.privacy.publicBoundaryOnly',
    defaultVisible: false,
    visible: false,
    available: false,
    unavailableReasonKey: 'newGrievance.mapLayers.unavailable.noVerifiedBoundaryGeometry',
    featureCount: 0,
  },
  {
    id: 'department_service_areas',
    category: 'administrative_overlay',
    nameKey: 'newGrievance.mapLayers.items.department_service_areas.name',
    descriptionKey: 'newGrievance.mapLayers.items.department_service_areas.description',
    dataSourceKey: 'newGrievance.mapLayers.sources.departmentsDb',
    privacyKey: 'newGrievance.mapLayers.privacy.publicBoundaryOnly',
    defaultVisible: false,
    visible: false,
    available: false,
    unavailableReasonKey: 'newGrievance.mapLayers.unavailable.noVerifiedServiceAreaGeometry',
    featureCount: 0,
  },
]

export function createInitialMapLayers(): MapLayerDefinition[] {
  return INITIAL_MAP_LAYERS.map((layer) => ({ ...layer }))
}

/**
 * Toggle visibility for a single overlay layer.
 * Unavailable layers cannot be toggled visible so unverified boundaries are never shown.
 */
export function toggleMapLayerVisibility(
  layers: MapLayerDefinition[],
  layerId: MapLayerId,
): MapLayerDefinition[] {
  return layers.map((layer) => {
    if (layer.id !== layerId) return layer
    if (!layer.available || layer.isBaseLayer) {
      return layer
    }
    return {
      ...layer,
      visible: !layer.visible,
    }
  })
}

/**
 * Reconcile backend layer availability without resetting active pin state or forcing
 * unavailable boundaries visible.
 */
export function applyServerLayerAvailability(
  layers: MapLayerDefinition[],
  serverData: CitizenMapLayersResponse,
): MapLayerDefinition[] {
  const byId = new Map(serverData.layers.map((entry) => [entry.id, entry]))

  return layers.map((layer) => {
    if (layer.id === 'osm_standard' || layer.id === 'current_grievance_pin') {
      return layer
    }
    const meta = byId.get(layer.id)
    if (!meta) return layer

    const nextAvailable = meta.available
    const nextReasonKey: TranslationKey | undefined =
      meta.unavailable_reason === 'NO_VERIFIED_BOUNDARY_GEOMETRY'
        ? 'newGrievance.mapLayers.unavailable.noVerifiedBoundaryGeometry'
        : meta.unavailable_reason === 'NO_VERIFIED_SERVICE_AREA_GEOMETRY'
          ? 'newGrievance.mapLayers.unavailable.noVerifiedServiceAreaGeometry'
          : undefined

    return {
      ...layer,
      available: nextAvailable,
      visible: nextAvailable ? layer.visible : false,
      unavailableReasonKey: nextAvailable ? undefined : nextReasonKey ?? layer.unavailableReasonKey,
      featureCount: meta.feature_count,
    }
  })
}

export function resetMapLayersToDefault(layers: MapLayerDefinition[]): MapLayerDefinition[] {
  return layers.map((layer) => ({
    ...layer,
    visible: layer.available ? layer.defaultVisible : false,
  }))
}
