import React, { useEffect, useState } from 'react'
import { LogOut, RefreshCw, Shield, Trash2 } from 'lucide-react'
import {
  createGrievance,
  getApiBaseUrl,
  setApiBaseUrl,
  testBackendConnection,
  updateProfile,
} from '../lib/api'
import { getStrings } from '../lib/i18n'
import { getRuntimeInfo, queueList, queueMarkSynced, queueRemove } from '../lib/rustCore'
import type {
  CitizenProfile,
  CreateGrievancePayload,
  JurisdictionItem,
  LanguageCode,
  OfflineQueueItem,
} from '../types'

interface ProfileScreenProps {
  locale: LanguageCode
  profile: CitizenProfile | null
  jurisdictions?: JurisdictionItem[]
  onChangeLocale: (next: LanguageCode) => void
  onProfileUpdated: (next: CitizenProfile) => void
  onBackendUrlChanged?: () => void
  onSignOut: () => void
  onSyncedAny: () => void
}

export const ProfileScreen: React.FC<ProfileScreenProps> = ({
  locale,
  profile,
  jurisdictions = [],
  onChangeLocale,
  onProfileUpdated,
  onBackendUrlChanged,
  onSignOut,
  onSyncedAny,
}) => {
  const s = getStrings(locale)
  const [name, setName] = useState(profile?.display_name ?? '')
  const [phone, setPhone] = useState(profile?.contact_phone ?? '')
  const [homeJurId, setHomeJurId] = useState(profile?.home_jurisdiction_id ?? '')
  const [homeLocality, setHomeLocality] = useState(profile?.home_locality ?? '')
  const [postalCode, setPostalCode] = useState(profile?.home_postal_code ?? '')
  const [saving, setSaving] = useState(false)
  const [savedMsg, setSavedMsg] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [queue, setQueue] = useState<OfflineQueueItem[]>([])
  const [syncing, setSyncing] = useState(false)
  const [runtime, setRuntime] = useState('web-preview')
  const [serverUrl, setServerUrl] = useState(() => getApiBaseUrl())
  const [connStatus, setConnStatus] = useState<{ ok: boolean; detail: string } | null>(null)
  const [testingConn, setTestingConn] = useState(false)

  const refreshQueue = () => {
    void queueList().then(setQueue)
  }

  useEffect(() => {
    setName(profile?.display_name ?? '')
    setPhone(profile?.contact_phone ?? '')
    setHomeJurId(profile?.home_jurisdiction_id ?? '')
    setHomeLocality(profile?.home_locality ?? '')
    setPostalCode(profile?.home_postal_code ?? '')
  }, [
    profile?.display_name,
    profile?.contact_phone,
    profile?.home_jurisdiction_id,
    profile?.home_locality,
    profile?.home_postal_code,
  ])

  useEffect(() => {
    refreshQueue()
    void getRuntimeInfo().then((info) => setRuntime(info.runtime))
  }, [])

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (name.trim().length < 2) {
      setSaveError('Enter your full name (at least 2 characters).')
      return
    }
    setSaving(true)
    setSavedMsg(null)
    setSaveError(null)
    try {
      const updated = await updateProfile({
        display_name: name.trim(),
        preferred_language: locale,
        country_code: profile?.country_code || 'IN',
        home_state_name: profile?.home_state_name || 'Maharashtra',
        ...(phone.trim() ? { contact_phone: phone.trim() } : {}),
        ...(homeJurId ? { home_jurisdiction_id: homeJurId } : {}),
        ...(homeLocality.trim() ? { home_locality: homeLocality.trim() } : {}),
        ...(postalCode.trim() ? { home_postal_code: postalCode.trim() } : {}),
      })
      onProfileUpdated(updated)
      setSavedMsg('Profile updated.')
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Unable to update profile.')
    } finally {
      setSaving(false)
    }
  }

  const syncQueue = async () => {
    setSyncing(true)
    let syncedCount = 0
    try {
      for (const item of queue) {
        if (item.status === 'SYNCED') continue
        const payload = JSON.parse(item.payload_json) as CreateGrievancePayload
        const created = await createGrievance(payload, item.idempotency_key)
        await queueMarkSynced(item.id, created.tracking_ref)
        syncedCount++
      }
      refreshQueue()
      if (syncedCount > 0) onSyncedAny()
    } finally {
      setSyncing(false)
    }
  }

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-[var(--ls-ink)]">{s.profileTitle}</h2>

      <form
        onSubmit={(e) => void handleSave(e)}
        className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4"
      >
        <div>
          <label htmlFor="p-email" className="mb-1 block text-xs text-[var(--ls-muted)]">
            {s.email}
          </label>
          <input
            id="p-email"
            type="text"
            disabled
            value={profile?.email ?? ''}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 text-sm text-[var(--ls-muted)]"
          />
        </div>
        <div>
          <label htmlFor="p-name" className="mb-1 block text-xs text-[var(--ls-muted)]">
            Full name
          </label>
          <input
            id="p-name"
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
          />
        </div>
        <div>
          <label htmlFor="p-phone" className="mb-1 block text-xs text-[var(--ls-muted)]">
            Phone number
          </label>
          <input
            id="p-phone"
            type="tel"
            placeholder="+919876543210"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
          />
        </div>
        {jurisdictions.length > 0 ? (
          <div>
            <label htmlFor="p-taluka" className="mb-1 block text-xs text-[var(--ls-muted)]">
              Home taluka
            </label>
            <select
              id="p-taluka"
              value={homeJurId}
              onChange={(e) => setHomeJurId(e.target.value)}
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
        ) : null}
        <div>
          <label htmlFor="p-loc" className="mb-1 block text-xs text-[var(--ls-muted)]">
            Home locality / address
          </label>
          <input
            id="p-loc"
            type="text"
            placeholder="Street, ward, or locality"
            value={homeLocality}
            onChange={(e) => setHomeLocality(e.target.value)}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
          />
        </div>
        <div>
          <label htmlFor="p-pin" className="mb-1 block text-xs text-[var(--ls-muted)]">
            PIN code (6 digits)
          </label>
          <input
            id="p-pin"
            type="text"
            inputMode="numeric"
            maxLength={6}
            placeholder="431601"
            value={postalCode}
            onChange={(e) => setPostalCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-mono text-sm"
          />
        </div>
        <div>
          <label htmlFor="p-lang" className="mb-1 block text-xs text-[var(--ls-muted)]">
            {s.language}
          </label>
          <select
            id="p-lang"
            value={locale}
            onChange={(e) => onChangeLocale(e.target.value as LanguageCode)}
            className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
          >
            <option value="en">English</option>
            <option value="hi">हिंदी (Hindi)</option>
            <option value="mr">मराठी (Marathi)</option>
          </select>
        </div>
        {saveError ? <p className="text-xs text-[var(--ls-danger-fg)]">{saveError}</p> : null}
        {savedMsg ? <p className="text-xs text-[var(--ls-success-fg)]">{savedMsg}</p> : null}
        <button
          type="submit"
          disabled={saving}
          className="min-h-11 w-full rounded-lg bg-[var(--ls-brand)] text-sm font-medium text-white disabled:opacity-50"
        >
          {saving ? 'Saving...' : 'Save changes'}
        </button>
      </form>

      <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
        <div className="flex items-center justify-between gap-2">
          <h3 className="font-medium text-[var(--ls-ink)]">Offline sync queue</h3>
          <button
            type="button"
            disabled={syncing || queue.every((q) => q.status === 'SYNCED')}
            onClick={() => void syncQueue()}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium text-[var(--ls-brand)] disabled:opacity-40"
          >
            <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.5} />
            {s.syncNow}
          </button>
        </div>
        {queue.length === 0 ? (
          <p className="text-[var(--ls-muted)]">No offline grievances queued.</p>
        ) : (
          <ul className="space-y-2">
            {queue.map((item) => (
              <li
                key={item.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-[var(--ls-divider)] bg-white p-2.5"
              >
                <div className="min-w-0">
                  <div className="font-mono text-[11px] font-medium">
                    {item.tracking_ref ?? item.status}
                  </div>
                  <div className="truncate text-[11px] text-[var(--ls-muted)]">
                    {item.idempotency_key}
                  </div>
                </div>
                <button
                  type="button"
                  aria-label="Remove queued item"
                  onClick={async () => {
                    await queueRemove(item.id)
                    refreshQueue()
                  }}
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-[var(--ls-divider)] text-[var(--ls-danger-fg)]"
                >
                  <Trash2 className="h-4 w-4" strokeWidth={1.5} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="space-y-2.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
        <div className="flex items-center gap-2 font-medium text-[var(--ls-ink)]">
          <Shield className="h-4 w-4" strokeWidth={1.5} />
          Backend server (wireless)
        </div>
        <input
          type="url"
          aria-label="Backend server URL"
          placeholder="http://10.70.3.176:8000"
          value={serverUrl}
          onChange={(e) => setServerUrl(e.target.value)}
          className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-mono text-xs text-[var(--ls-ink)]"
        />
        <div className="grid grid-cols-2 gap-2">
          <button
            type="button"
            onClick={() => {
              try {
                const saved = setApiBaseUrl(serverUrl)
                setServerUrl(saved)
                setConnStatus({ ok: true, detail: `Saved: ${saved}` })
                onBackendUrlChanged?.()
              } catch (err) {
                setConnStatus({
                  ok: false,
                  detail: err instanceof Error ? err.message : 'Invalid backend URL.',
                })
              }
            }}
            className="min-h-9 rounded-lg bg-[var(--ls-brand)] px-3 font-medium text-white"
          >
            Save URL
          </button>
          <button
            type="button"
            disabled={testingConn}
            onClick={async () => {
              setTestingConn(true)
              try {
                const saved = setApiBaseUrl(serverUrl)
                setServerUrl(saved)
                const res = await testBackendConnection(saved)
                setConnStatus(res)
                if (res.ok) onBackendUrlChanged?.()
              } catch (err) {
                setConnStatus({
                  ok: false,
                  detail: err instanceof Error ? err.message : 'Invalid backend URL.',
                })
              }
              setTestingConn(false)
            }}
            className="min-h-9 rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-medium text-[var(--ls-brand)] disabled:opacity-50"
          >
            {testingConn ? 'Testing...' : 'Test connection'}
          </button>
        </div>
        {connStatus ? (
          <p
            className={`text-[11px] ${
              connStatus.ok ? 'text-[var(--ls-success-fg)]' : 'text-[var(--ls-danger-fg)]'
            }`}
          >
            {connStatus.detail}
          </p>
        ) : null}
        <div className="text-[11px] text-[var(--ls-muted)]">Runtime: {runtime}</div>
      </section>

      <button
        type="button"
        onClick={onSignOut}
        className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] text-sm font-medium text-[var(--ls-danger-fg)]"
      >
        <LogOut className="h-4 w-4" strokeWidth={1.5} />
        {s.signOut}
      </button>
    </div>
  )
}
