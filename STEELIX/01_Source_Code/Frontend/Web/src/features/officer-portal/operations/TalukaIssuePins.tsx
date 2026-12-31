import L from 'leaflet'
import React, { useCallback, useMemo, useSyncExternalStore } from 'react'
import { Marker, Popup, Tooltip, useMap } from 'react-leaflet'
import {
  confirmedIncident, INFRA_ICONS, INFRA_LABELS, infraFor, PIN_GAP, standApart, worstPriority, type InfraKind,
} from './cityModel'
import { PRIORITY_COLORS } from './format'
import type { CityCase } from './operationsApi'
import { IssueList } from './parts'

export interface TalukaPin {
  record: CityCase
  lat: number
  lon: number
  approximate: boolean
}

const INCIDENT_COLOR = '#7a2e8e'

interface PinLook { color: string; selected: boolean; approximate: boolean; group?: { count: number; infra: InfraKind; label: string } }
/** Google-Maps-style teardrop. A group shows its kind, a second pin behind it and a number. No text from a case goes in here. */
function makePinIcon({ color, selected, approximate, group }: PinLook) {
  const width = selected || group ? 34 : 28
  const height = Math.round(width * 1.25)
  const fill = approximate ? '#ffffff' : color
  const mark = approximate ? color : '#ffffff'
  const edge = approximate ? color : selected ? '#12263a' : '#ffffff'
  const teardrop = (inside: string, style: string) => `<svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true" width="${width}" height="${height}" viewBox="0 0 28 35" style="filter:drop-shadow(0 2px 3px rgba(15,23,42,0.35));display:block;${style}">
      <path d="M14 1C6.8 1 1 6.7 1 13.8c0 9.4 11.4 19.3 12.2 20 .5.4 1.1.4 1.6 0C15.6 33.1 27 23.2 27 13.8 27 6.7 21.2 1 14 1z" fill="${fill}" stroke="${edge}" stroke-width="${selected ? 2.4 : 1.8}" ${approximate ? 'stroke-dasharray="3 2"' : ''}/>${inside}
    </svg>`
  return L.divIcon({
    className: 'loksuno-map-pin',
    html: group
      ? `${teardrop('', 'position:absolute;left:-6px;top:-4px;opacity:0.7;')}${teardrop(`<path transform="translate(5.6 5.1) scale(0.7)" d="${INFRA_ICONS[group.infra]}" fill="none" stroke="${mark}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>`, 'position:relative;')}<span aria-hidden="true" style="position:absolute;right:-9px;top:-7px;min-width:20px;height:20px;box-sizing:border-box;padding:0 4px;border:2px solid #fff;border-radius:999px;background:#12263a;color:#fff;font-size:11px;font-weight:700;line-height:16px;text-align:center;">${group.count}</span><span class="sr-only">${group.label}</span>`
      : teardrop(`<circle cx="14" cy="13.5" r="5" fill="${mark}"/>`, ''),
    iconSize: [width, height],
    iconAnchor: [width / 2, height - 1],
    popupAnchor: [0, -Math.round(width * 1.05)],
  })
}

const CaseCard: React.FC<{ pin: TalukaPin; matchedName?: string }> = ({ pin: { record, approximate }, matchedName }) => (
  <div className="min-w-[210px] space-y-1 text-xs text-slate-900">
    <div className="flex items-center justify-between gap-2">
      <span className="font-mono font-semibold text-[#24586D]">
        {record.tracking_ref}
      </span>
      <span
        className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-white"
        style={{ backgroundColor: PRIORITY_COLORS[record.priority] ?? '#24586D' }}
      >
        {record.priority}
      </span>
    </div>
    <p className="font-medium leading-snug text-slate-900">{record.title}</p>
    <p className="text-[11px] text-slate-600">
      {record.area_label || matchedName || record.taluka || 'Nanded'}
      {matchedName && record.area_label && !record.area_label.toLowerCase().includes(matchedName.toLowerCase())
        ? ` · ${matchedName}`
        : ''}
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
)

interface Props {
  pins: TalukaPin[]
  selectedId: string | null
  talukaName: (grievanceId: string) => string | undefined
  onSelectCase: (grievanceId: string) => void
}
/** The issues on the taluka map. Similar issues that are close together share a pin, as in the 3D city. */
export const TalukaIssuePins: React.FC<Props> = ({ pins, selectedId, talukaName, onSelectCase }) => {
  const map = useMap()
  // useMapEvents subscribes again on every render, and misses a jump that the page makes in that moment.
  const onZoom = useCallback((changed: () => void) => {
    map.on('zoomend', changed)
    return () => { map.off('zoomend', changed) }
  }, [map])
  const zoom = useSyncExternalStore(onZoom, () => map.getZoom())
  const byId = useMemo(() => new Map(pins.map((p) => [p.record.grievance_id, p])), [pins])
  // Compared in screen pixels: from far away a whole village shares a pin, and zooming in separates it.
  const markers = useMemo(() => standApart(pins.map(({ record, lat, lon }) => {
    const at = map.project([lat, lon], zoom)
    return { p: { record, infra: infraFor(record.category_name), x: at.x, z: at.y }, gap: PIN_GAP }
  }), selectedId), [pins, selectedId, map, zoom])

  return markers.map((m) => {
    const first = byId.get(m.key)
    if (!first) return null
    const members = m.ids.flatMap((id) => byId.get(id) ?? [])
    const many = members.length > 1
    const selected = m.key === selectedId
    const infra = infraFor(first.record.category_name)
    const incident = confirmedIncident(members.map((p) => p.record))
    const worst = worstPriority(members)
    const color = incident ? INCIDENT_COLOR : PRIORITY_COLORS[many ? worst : first.record.priority] ?? '#24586D'
    const approximate = members.every((p) => p.approximate)
    const title = incident ? `One incident, ${members.length} grievances` : `${members.length} similar grievances`
    const label = `${title}, ${INFRA_LABELS[infra]}, highest priority ${worst.toLowerCase()}`
    return (
      <Marker
        key={m.key}
        position={map.unproject([m.x, m.z], zoom)}
        icon={makePinIcon({ color, selected, approximate, group: many ? { count: members.length, infra, label } : undefined })}
        zIndexOffset={selected ? 1000 : approximate ? 600 : 800}
        eventHandlers={{ click: () => { if (!many) onSelectCase(m.key) } }}
      >
        {selected ? (
          <Tooltip key="name" permanent direction="bottom" className="w-max max-w-56 !whitespace-normal text-center font-semibold">
            {first.record.title}
          </Tooltip>
        ) : null}
        <Popup minWidth={210}>
          {many ? (
            <>
              <strong className="mb-1 block text-xs text-slate-900">{title}</strong>
              <IssueList
                items={members.map(({ record }) => ({ record, infra: infraFor(record.category_name) }))}
                isPressed={(id) => id === selectedId}
                onPick={(id) => { map.closePopup(); onSelectCase(id) }}
              />
            </>
          ) : (
            <CaseCard pin={first} matchedName={talukaName(m.key)} />
          )}
        </Popup>
      </Marker>
    )
  })
}
