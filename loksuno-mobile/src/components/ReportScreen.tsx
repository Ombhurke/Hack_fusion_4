import React, { useEffect, useRef, useState } from 'react'
import { Camera, CheckCircle2, ChevronDown, ChevronUp, MapPin, Upload, WifiOff } from 'lucide-react'
import { createGrievance, uploadEvidence, type SahayakDraft } from '../lib/api'
import { getStrings } from '../lib/i18n'
import { inspectEvidenceFile, queueEnqueue } from '../lib/rustCore'
import type {
  CategoryMasterItem,
  CitizenProfile,
  CreateGrievancePayload,
  ExifInspection,
  GrievanceDetail,
  IncidentDurationCode,
  JurisdictionItem,
  LanguageCode,
  PolicyIntakeFieldItem,
} from '../types'
import { CivicRightsBlock } from './CivicRightsBlock'

const DURATION_OPTIONS: Array<{ value: IncidentDurationCode; label: string }> = [
  { value: 'today_new', label: 'Started today' },
  { value: 'days_1_7', label: '1–7 days' },
  { value: 'weeks_1_4', label: '1–4 weeks' },
  { value: 'months_1_6', label: '1–6 months' },
  { value: 'months_6_plus', label: 'More than 6 months' },
  { value: 'ongoing', label: 'Ongoing / recurring' },
  { value: 'unknown', label: 'Not sure' },
]

function getTodayIstDateString(): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date())
  } catch {
    return new Date().toISOString().slice(0, 10)
  }
}

interface ReportScreenProps {
  locale: LanguageCode
  profile?: CitizenProfile | null
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
  policyFields?: PolicyIntakeFieldItem[]
  prefillDraft?: {
    draft: SahayakDraft
    gps?: { lat: number; lng: number; acc: number } | null
    nonce: number
  } | null
  onRetryCatalog?: () => void
  onGoToProfile?: () => void
  onCreated: (detail: GrievanceDetail) => void
  onQueuedOffline: () => void
}

export const ReportScreen: React.FC<ReportScreenProps> = ({
  locale,
  profile = null,
  categories,
  jurisdictions,
  policyFields = [],
  prefillDraft = null,
  onRetryCatalog,
  onGoToProfile,
  onCreated,
  onQueuedOffline,
}) => {
  const s = getStrings(locale)
  const [step, setStep] = useState<1 | 2 | 3>(1)
  const [categoryId, setCategoryId] = useState('')
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState(profile?.home_jurisdiction_id ?? '')
  const [locality, setLocality] = useState(profile?.home_locality ?? '')
  const [incidentDate, setIncidentDate] = useState('')
  const [incidentDuration, setIncidentDuration] = useState<IncidentDurationCode | ''>('')
  const [referenceNumber, setReferenceNumber] = useState('')
  const [desiredOutcome, setDesiredOutcome] = useState('')
  const [policyAnswers, setPolicyAnswers] = useState<Record<string, string>>({})
  const [showOptional, setShowOptional] = useState(false)
  const [gps, setGps] = useState<{ lat: number; lng: number; acc: number } | null>(null)
  const [gpsStatus, setGpsStatus] = useState<string | null>(null)
  const [files, setFiles] = useState<Array<{ file: File; exif: ExifInspection }>>([])
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [prefillBanner, setPrefillBanner] = useState<string | null>(null)
  const appliedPrefillNonceRef = useRef<number | null>(null)
  const fileRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!prefillDraft || appliedPrefillNonceRef.current === prefillDraft.nonce) return
    appliedPrefillNonceRef.current = prefillDraft.nonce
    const d = prefillDraft.draft

    if (d.title) setTitle(d.title)
    if (d.description) setDescription(d.description)

    // Match category by exact ID first, then category_name + subcategory fallback
    const catById = d.category_id ? categories.find((c) => c.category_id === d.category_id) : null
    const catByName =
      !catById && d.category_name
        ? categories.find(
            (c) =>
              c.category_name.toLowerCase() === d.category_name!.trim().toLowerCase() &&
              (!d.subcategory ||
                c.subcategory.toLowerCase() === d.subcategory.trim().toLowerCase()),
          ) ??
          categories.find(
            (c) => c.category_name.toLowerCase() === d.category_name!.trim().toLowerCase(),
          )
        : null
    if (catById || catByName) setCategoryId((catById ?? catByName)!.category_id)

    // Match jurisdiction by ID first, then taluka_name / taluka_hint fallback
    const jurById = d.jurisdiction_id
      ? jurisdictions.find((j) => j.id === d.jurisdiction_id)
      : null
    const talukaTerm = (d.taluka_name || d.taluka_hint || '').trim().toLowerCase()
    const jurByName =
      !jurById && talukaTerm
        ? jurisdictions.find((j) => j.name.toLowerCase() === talukaTerm) ??
          jurisdictions.find((j) => j.name.toLowerCase().includes(talukaTerm))
        : null
    if (jurById || jurByName) setJurisdictionId((jurById ?? jurByName)!.id)

    if (d.locality) setLocality(d.locality)
    if (d.incident_date) setIncidentDate(d.incident_date)
    if (
      d.incident_duration &&
      DURATION_OPTIONS.some((opt) => opt.value === d.incident_duration)
    ) {
      setIncidentDuration(d.incident_duration as IncidentDurationCode)
    }
    if (d.reference_number) setReferenceNumber(d.reference_number)
    if (d.desired_outcome) setDesiredOutcome(d.desired_outcome)
    if (d.incident_date || d.incident_duration || d.reference_number || d.desired_outcome) {
      setShowOptional(true)
    }
    if (prefillDraft.gps) {
      setGps(prefillDraft.gps)
      setGpsStatus(`Location pinned from Sahayak (${prefillDraft.gps.acc}m accuracy)`)
    }
    setConfirmed(false)
    setError(null)
    setStep(1)
    setPrefillBanner('Pre-filled from Sahayak. Review every field and continue to submit.')
  }, [prefillDraft, categories, jurisdictions])

  const selectedCat = categories.find((c) => c.category_id === categoryId) ?? null
  const selectedJur = jurisdictions.find((j) => j.id === jurisdictionId) ?? null
  const requiredPolicyFieldIds = selectedCat?.required_fields ?? []
  const todayIst = getTodayIstDateString()
  const profileBlocked = Boolean(profile && profile.submission_eligible === false)
  const missingProfileItems = profile?.missing_profile_requirements ?? []

  const getFieldMeta = (fieldId: string): PolicyIntakeFieldItem =>
    policyFields.find((f) => f.field_id === fieldId) ?? {
      field_id: fieldId,
      prompt: fieldId.replace(/_/g, ' '),
      field_type: 'text',
      constraint_spec: '',
      policy_version: 'V1',
    }

  const captureGps = () => {
    setError(null)
    if (!navigator.geolocation) {
      setGpsStatus('GPS is not supported on this device.')
      return
    }
    setGpsStatus('Acquiring GPS fix...')
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGps({
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
          acc: Math.round(pos.coords.accuracy || 10),
        })
        setGpsStatus(`Location pinned (${Math.round(pos.coords.accuracy || 10)}m accuracy)`)
      },
      () => setGpsStatus('Could not acquire GPS location. You can enter locality manually.'),
      { enableHighAccuracy: true, timeout: 10000 },
    )
  }

  const handleFiles = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const list = Array.from(e.target.files ?? [])
    e.target.value = ''
    if (!list.length) return
    const next: Array<{ file: File; exif: ExifInspection }> = []
    for (const file of list.slice(0, 5)) {
      const exif = await inspectEvidenceFile(file)
      next.push({ file, exif })
    }
    setFiles((prev) => [...prev, ...next].slice(0, 5))
  }

  const buildPayload = (): CreateGrievancePayload | null => {
    const cleanTitle = title.trim()
    const cleanDesc = description.trim()
    const cleanLocality = locality.trim()
    if (!selectedCat || !selectedJur || !cleanTitle || !cleanDesc || !cleanLocality) {
      setError('Complete category, title, description, taluka, and locality before submitting.')
      return null
    }
    if (cleanTitle.length < 5) {
      setError('Title must be at least 5 characters.')
      return null
    }
    if (cleanDesc.length < 15) {
      setError('Description must be at least 15 characters.')
      return null
    }
    if (cleanLocality.length < 2) {
      setError('Locality must be at least 2 characters.')
      return null
    }
    if (incidentDate && (incidentDate < '1950-01-01' || incidentDate > todayIst)) {
      setError(`Incident date must be between 1950-01-01 and ${todayIst}.`)
      return null
    }
    const serializedAnswers: Record<string, string | number | boolean> = {}
    for (const fid of requiredPolicyFieldIds) {
      const rawVal = (policyAnswers[fid] ?? '').trim()
      if (!rawVal) continue
      const meta = getFieldMeta(fid)
      if (meta.field_type === 'integer') {
        const parsed = Number(rawVal)
        if (Number.isInteger(parsed)) serializedAnswers[fid] = parsed
      } else if (meta.field_type === 'boolean') {
        serializedAnswers[fid] = rawVal.toLowerCase() === 'true'
      } else {
        serializedAnswers[fid] = rawVal
      }
    }
    return {
      title: cleanTitle,
      category_id: selectedCat.category_id,
      subcategory: selectedCat.subcategory,
      description: cleanDesc,
      jurisdiction_id: selectedJur.id,
      locality: cleanLocality,
      ...(gps
        ? {
            location: {
              location_source: 'BROWSER_GPS_CONFIRMED',
              latitude: gps.lat,
              longitude: gps.lng,
              accuracy_metres: gps.acc,
              captured_at: new Date().toISOString(),
              consent_granted: true,
              confirmed_by_citizen: true,
            },
          }
        : {}),
      ...(incidentDate ? { incident_date: incidentDate } : {}),
      ...(incidentDuration ? { incident_duration: incidentDuration } : {}),
      ...(referenceNumber.trim() ? { reference_number: referenceNumber.trim() } : {}),
      ...(desiredOutcome.trim() ? { desired_outcome: desiredOutcome.trim() } : {}),
      ...(Object.keys(serializedAnswers).length > 0 ? { policy_answers: serializedAnswers } : {}),
    }
  }

  const handleSubmit = async (forceOffline = false) => {
    setError(null)
    const payload = buildPayload()
    if (!payload) return
    const idemKey = `mob_${typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : Date.now()}`

    setSubmitting(true)
    try {
      if (forceOffline || !navigator.onLine) {
        await queueEnqueue(JSON.stringify(payload), idemKey)
        onQueuedOffline()
        setStep(1)
        setTitle('')
        setDescription('')
        setLocality('')
        setIncidentDate('')
        setIncidentDuration('')
        setReferenceNumber('')
        setDesiredOutcome('')
        setPolicyAnswers({})
        setFiles([])
        setConfirmed(false)
        return
      }

      const created = await createGrievance(payload, idemKey)
      for (const item of files) {
        try {
          await uploadEvidence(created.id, item.file)
        } catch {
          // evidence upload failure does not duplicate the grievance
        }
      }
      onCreated(created)
    } catch (err) {
      if (!navigator.onLine) {
        await queueEnqueue(JSON.stringify(payload), idemKey)
        onQueuedOffline()
        return
      }
      setError(err instanceof Error ? err.message : 'Unable to submit grievance right now.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold text-[var(--ls-ink)]">{s.reportTitle}</h2>
        <span className="font-mono text-xs text-[var(--ls-muted)]">Step {step} / 3</span>
      </div>

      <div className="grid grid-cols-3 gap-2">
        {[1, 2, 3].map((n) => (
          <div
            key={n}
            className={`h-1 rounded-full ${n <= step ? 'bg-[var(--ls-brand)]' : 'bg-[var(--ls-divider)]'}`}
          />
        ))}
      </div>

      {prefillBanner ? (
        <p
          role="status"
          className="rounded-lg border border-[var(--ls-success-border)] bg-[var(--ls-success-bg)] px-3 py-2 text-xs text-[var(--ls-success-fg)]"
        >
          {prefillBanner}
        </p>
      ) : null}

      {profileBlocked ? (
        <div
          role="alert"
          className="space-y-2 rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2.5 text-xs text-[var(--ls-danger-fg)]"
        >
          <p>
            Complete your citizen profile before submitting a grievance
            {missingProfileItems.length > 0 ? `: ${missingProfileItems.join(', ')}.` : '.'}
          </p>
          {onGoToProfile ? (
            <button
              type="button"
              onClick={onGoToProfile}
              className="rounded border border-[var(--ls-danger-border)] bg-white px-2.5 py-1 font-medium text-[var(--ls-ink)]"
            >
              Complete profile
            </button>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-xs text-[var(--ls-danger-fg)]"
        >
          {error}
        </p>
      ) : null}

      {categories.length === 0 || jurisdictions.length === 0 ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-xs text-[var(--ls-danger-fg)]"
        >
          <span>Categories or talukas did not load. Check backend connection in Profile.</span>
          {onRetryCatalog ? (
            <button
              type="button"
              onClick={onRetryCatalog}
              className="shrink-0 rounded border border-[var(--ls-danger-border)] bg-white px-2 py-1 font-medium text-[var(--ls-ink)]"
            >
              Retry
            </button>
          ) : null}
        </div>
      ) : null}

      {step === 1 ? (
        <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <div>
            <label htmlFor="r-cat" className="mb-1 block text-xs text-[var(--ls-muted)]">
              Category
            </label>
            <select
              id="r-cat"
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
            >
              <option value="">Select category</option>
              {categories.map((c) => (
                <option key={c.category_id} value={c.category_id}>
                  {c.category_name} — {c.subcategory}
                </option>
              ))}
            </select>
          </div>
          {selectedCat ? (
            <div className="space-y-1 rounded-lg border border-[var(--ls-divider)] bg-white p-3 text-xs text-[var(--ls-muted)]">
              <div className="flex justify-between gap-2">
                <span>Department</span>
                <span className="font-medium text-[var(--ls-ink)]">
                  {selectedCat.responsible_department_name}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>Target SLA</span>
                <span className="font-mono font-medium text-[var(--ls-ink)]">
                  {selectedCat.sla_days} working days
                </span>
              </div>
              {selectedCat.evidence_mode ? (
                <div className="flex justify-between gap-2">
                  <span>Evidence policy</span>
                  <span className="font-medium text-[var(--ls-ink)]">
                    {selectedCat.evidence_mode}
                  </span>
                </div>
              ) : null}
            </div>
          ) : null}
          <div>
            <label htmlFor="r-title" className="mb-1 flex justify-between text-xs text-[var(--ls-muted)]">
              <span>Title</span>
              <span className="font-mono text-[10px]">{title.trim().length}/200</span>
            </label>
            <input
              id="r-title"
              type="text"
              maxLength={200}
              placeholder="Short summary of the issue (min 5 chars)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
            />
          </div>
          <div>
            <label htmlFor="r-desc" className="mb-1 flex justify-between text-xs text-[var(--ls-muted)]">
              <span>Description</span>
              <span className="font-mono text-[10px]">{description.trim().length}/5000</span>
            </label>
            <textarea
              id="r-desc"
              rows={4}
              maxLength={5000}
              placeholder="What happened, since when, and any landmark (min 15 chars)"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="w-full rounded-lg border border-[var(--ls-divider)] bg-white p-3 text-sm"
            />
          </div>

          {requiredPolicyFieldIds.length > 0 ? (
            <div className="space-y-2.5 rounded-lg border border-[var(--ls-divider)] bg-white p-3">
              <div className="text-xs font-medium text-[var(--ls-ink)]">
                Additional category details
              </div>
              {requiredPolicyFieldIds.map((fid) => {
                const meta = getFieldMeta(fid)
                return (
                  <div key={fid}>
                    <label
                      htmlFor={`r-pf-${fid}`}
                      className="mb-1 block text-xs text-[var(--ls-muted)]"
                    >
                      {meta.prompt}
                    </label>
                    {meta.field_type === 'boolean' ? (
                      <select
                        id={`r-pf-${fid}`}
                        value={policyAnswers[fid] ?? ''}
                        onChange={(e) =>
                          setPolicyAnswers((prev) => ({ ...prev, [fid]: e.target.value }))
                        }
                        className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                      >
                        <option value="">Select</option>
                        <option value="true">Yes</option>
                        <option value="false">No</option>
                      </select>
                    ) : (
                      <input
                        id={`r-pf-${fid}`}
                        type={meta.field_type === 'integer' ? 'number' : 'text'}
                        placeholder={meta.constraint_spec || 'Enter value'}
                        value={policyAnswers[fid] ?? ''}
                        onChange={(e) =>
                          setPolicyAnswers((prev) => ({ ...prev, [fid]: e.target.value }))
                        }
                        className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                      />
                    )}
                  </div>
                )
              })}
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => setShowOptional((v) => !v)}
            className="flex w-full items-center justify-between rounded-lg border border-[var(--ls-divider)] bg-white px-3 py-2 text-xs font-medium text-[var(--ls-ink)]"
          >
            <span>Optional details (date, duration, ref #, outcome)</span>
            {showOptional ? (
              <ChevronUp className="h-4 w-4 text-[var(--ls-muted)]" strokeWidth={1.5} />
            ) : (
              <ChevronDown className="h-4 w-4 text-[var(--ls-muted)]" strokeWidth={1.5} />
            )}
          </button>

          {showOptional ? (
            <div className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-white p-3">
              <div>
                <label htmlFor="r-date" className="mb-1 block text-xs text-[var(--ls-muted)]">
                  Incident date
                </label>
                <input
                  id="r-date"
                  type="date"
                  min="1950-01-01"
                  max={todayIst}
                  value={incidentDate}
                  onChange={(e) => setIncidentDate(e.target.value)}
                  className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                />
              </div>
              <div>
                <label htmlFor="r-dur" className="mb-1 block text-xs text-[var(--ls-muted)]">
                  Duration
                </label>
                <select
                  id="r-dur"
                  value={incidentDuration}
                  onChange={(e) =>
                    setIncidentDuration(e.target.value as IncidentDurationCode | '')
                  }
                  className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                >
                  <option value="">Select duration</option>
                  {DURATION_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="r-ref" className="mb-1 block text-xs text-[var(--ls-muted)]">
                  Previous reference / receipt number
                </label>
                <input
                  id="r-ref"
                  type="text"
                  maxLength={100}
                  placeholder="Optional ticket, meter, or receipt number"
                  value={referenceNumber}
                  onChange={(e) => setReferenceNumber(e.target.value)}
                  className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                />
              </div>
              <div>
                <label htmlFor="r-out" className="mb-1 block text-xs text-[var(--ls-muted)]">
                  Desired outcome
                </label>
                <textarea
                  id="r-out"
                  rows={2}
                  maxLength={500}
                  placeholder="What resolution are you requesting?"
                  value={desiredOutcome}
                  onChange={(e) => setDesiredOutcome(e.target.value)}
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-white p-2.5 text-xs"
                />
              </div>
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => {
              if (!categoryId || title.trim().length < 5 || description.trim().length < 15) {
                setError(
                  'Select a category, enter a title (at least 5 characters), and a description (at least 15 characters).',
                )
                return
              }
              if (incidentDate && (incidentDate < '1950-01-01' || incidentDate > todayIst)) {
                setError(`Incident date must be between 1950-01-01 and ${todayIst}.`)
                return
              }
              setError(null)
              setStep(2)
            }}
            className="min-h-11 w-full rounded-lg bg-[var(--ls-brand)] text-sm font-medium text-white"
          >
            Continue to location & proof
          </button>
        </section>
      ) : null}

      {step === 2 ? (
        <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <div>
            <label htmlFor="r-taluka" className="mb-1 block text-xs text-[var(--ls-muted)]">
              Taluka / Jurisdiction
            </label>
            <select
              id="r-taluka"
              value={jurisdictionId}
              onChange={(e) => setJurisdictionId(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
            >
              <option value="">Select taluka</option>
              {jurisdictions.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="r-loc" className="mb-1 block text-xs text-[var(--ls-muted)]">
              Locality / Landmark
            </label>
            <input
              id="r-loc"
              type="text"
              maxLength={200}
              placeholder="Street, ward, or nearby landmark"
              value={locality}
              onChange={(e) => setLocality(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
            />
          </div>
          <button
            type="button"
            onClick={captureGps}
            className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-[var(--ls-divider)] bg-white text-xs font-medium text-[var(--ls-brand)]"
          >
            <MapPin className="h-4 w-4" strokeWidth={1.5} />
            Use current GPS location
          </button>
          {gpsStatus ? <p className="text-xs text-[var(--ls-muted)]">{gpsStatus}</p> : null}

          <div className="rounded-lg border border-[var(--ls-divider)] bg-white p-3">
            <input
              ref={fileRef}
              type="file"
              accept="image/*,application/pdf"
              capture="environment"
              multiple
              onChange={(e) => void handleFiles(e)}
              className="hidden"
            />
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-dashed border-[var(--ls-border-strong)] text-xs font-medium text-[var(--ls-ink)]"
            >
              <Camera className="h-4 w-4" strokeWidth={1.5} />
              Capture photo or attach proof ({files.length}/5)
            </button>
            {files.length > 0 ? (
              <ul className="mt-2 space-y-1 text-xs">
                {files.map((item, idx) => (
                  <li
                    key={`${item.file.name}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded bg-[var(--ls-surface-subtle)] px-2.5 py-1.5"
                  >
                    <span className="truncate">{item.file.name}</span>
                    <span className="shrink-0 font-mono text-[11px] text-[var(--ls-muted)]">
                      {item.exif.has_exif && item.exif.latitude !== null ? 'EXIF GPS' : 'Verified'}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>

          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => setStep(1)}
              className="min-h-11 rounded-lg border border-[var(--ls-divider)] bg-white text-xs font-medium"
            >
              Back
            </button>
            <button
              type="button"
              onClick={() => {
                if (!jurisdictionId || locality.trim().length < 2) {
                  setError('Select taluka and enter locality (at least 2 characters).')
                  return
                }
                setError(null)
                setStep(3)
              }}
              className="min-h-11 rounded-lg bg-[var(--ls-brand)] text-xs font-medium text-white"
            >
              Review
            </button>
          </div>
        </section>
      ) : null}

      {step === 3 ? (
        <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <div className="space-y-2 text-xs">
            <div className="font-medium text-[var(--ls-ink)]">{title}</div>
            <p className="text-[var(--ls-muted)]">{description}</p>
            <div className="grid grid-cols-2 gap-2 rounded-lg bg-white p-3">
              <div>
                <span className="block text-[11px] text-[var(--ls-muted)]">Category</span>
                <span className="font-medium">{selectedCat?.category_name}</span>
              </div>
              <div>
                <span className="block text-[11px] text-[var(--ls-muted)]">Department</span>
                <span className="font-medium">{selectedCat?.responsible_department_name}</span>
              </div>
              <div>
                <span className="block text-[11px] text-[var(--ls-muted)]">Location</span>
                <span className="font-medium">
                  {locality}, {selectedJur?.name}
                </span>
              </div>
              <div>
                <span className="block text-[11px] text-[var(--ls-muted)]">Evidence</span>
                <span className="font-medium">{files.length} file(s)</span>
              </div>
              {incidentDate ? (
                <div>
                  <span className="block text-[11px] text-[var(--ls-muted)]">Incident date</span>
                  <span className="font-mono font-medium">{incidentDate}</span>
                </div>
              ) : null}
              {incidentDuration ? (
                <div>
                  <span className="block text-[11px] text-[var(--ls-muted)]">Duration</span>
                  <span className="font-medium">
                    {DURATION_OPTIONS.find((d) => d.value === incidentDuration)?.label ??
                      incidentDuration}
                  </span>
                </div>
              ) : null}
              {referenceNumber.trim() ? (
                <div className="col-span-2">
                  <span className="block text-[11px] text-[var(--ls-muted)]">Reference #</span>
                  <span className="font-mono font-medium">{referenceNumber.trim()}</span>
                </div>
              ) : null}
              {desiredOutcome.trim() ? (
                <div className="col-span-2">
                  <span className="block text-[11px] text-[var(--ls-muted)]">Desired outcome</span>
                  <span className="font-medium">{desiredOutcome.trim()}</span>
                </div>
              ) : null}
            </div>
          </div>

          <label className="flex items-start gap-2 rounded-lg border border-[var(--ls-divider)] bg-white p-3 text-xs">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
              className="mt-0.5 h-4 w-4 accent-[var(--ls-brand)]"
            />
            <span>
              I confirm these details are accurate and understand this routes to{' '}
              <strong>{selectedCat?.responsible_department_name}</strong>.
            </span>
          </label>

          <CivicRightsBlock
            locale={locale}
            report={{
              title,
              description,
              category_id: selectedCat?.category_id ?? null,
              category_name: selectedCat?.category_name ?? null,
              subcategory: selectedCat?.subcategory ?? null,
              department_name: selectedCat?.responsible_department_name ?? null,
              taluka_name: selectedJur?.name ?? null,
              locality,
              sla_days: selectedCat?.sla_days ?? null,
            }}
          />

          <div className="space-y-2">
            <button
              type="button"
              disabled={submitting || !confirmed}
              onClick={() => void handleSubmit(false)}
              className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-lg bg-[var(--ls-brand)] text-sm font-medium text-white disabled:opacity-50"
            >
              {submitting ? (
                'Submitting...'
              ) : navigator.onLine ? (
                <>
                  <CheckCircle2 className="h-4 w-4" strokeWidth={1.5} />
                  {s.submit}
                </>
              ) : (
                <>
                  <WifiOff className="h-4 w-4" strokeWidth={1.5} />
                  {s.saveOffline}
                </>
              )}
            </button>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setStep(2)}
                className="min-h-11 rounded-lg border border-[var(--ls-divider)] bg-white text-xs font-medium"
              >
                Back
              </button>
              <button
                type="button"
                disabled={submitting || !confirmed}
                onClick={() => void handleSubmit(true)}
                className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-white text-xs font-medium text-[var(--ls-brand)] disabled:opacity-50"
              >
                <Upload className="h-3.5 w-3.5" strokeWidth={1.5} />
                Queue offline
              </button>
            </div>
          </div>
        </section>
      ) : null}
    </div>
  )
}
