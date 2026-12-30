'use client'
/**
 * B09b authenticated live adapter connecting EmployeePolicyStudioPanel
 * inside existing AdminAiEmployeesPage to /api/v1/v4/studio/*.
 *
 * Zero fake revision IDs; disables publish when backend adapter is absent or unauthorized.
 */

import { useCallback, useEffect, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'
import {
  EmployeePolicyStudioPanel,
  type StudioDeptCode,
  type StudioPolicyPreset,
} from '../v4-studio'
import {
  fetchStudioRevisions,
  publishStudioPolicyDraft,
  rollbackStudioPolicyRevision,
  simulateStudioPolicyDraft,
  validateStudioPolicyDraft,
} from './v4ApiClient'

export interface V4StudioPolicyAdapterProps {
  departmentCode: string
  apiBaseUrl?: string
}

const SUPPORTED_DEPTS: readonly StudioDeptCode[] = ['D001', 'D002', 'D003', 'D005']

function asStudioDept(code: string): StudioDeptCode | null {
  return (SUPPORTED_DEPTS as readonly string[]).includes(code)
    ? (code as StudioDeptCode)
    : null
}

export function V4StudioPolicyAdapter({
  departmentCode,
  apiBaseUrl,
}: V4StudioPolicyAdapterProps) {
  const dept = asStudioDept(departmentCode)
  const [token, setToken] = useState<string | null>(null)
  const [apiAvailable, setApiAvailable] = useState<boolean>(false)
  const [activeRevisionId, setActiveRevisionId] = useState<string | null>(null)
  const [priorRevisionId, setPriorRevisionId] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<{
    kind: 'info' | 'success' | 'error' | 'unavailable'
    text: string
  } | null>(null)
  const [busy, setBusy] = useState(false)

  const loadRevisions = useCallback(
    async (authToken: string, targetDept: StudioDeptCode, signal?: AbortSignal) => {
      const res = await fetchStudioRevisions({
        departmentCode: targetDept,
        authToken,
        apiBaseUrl,
        signal,
      })
      if (signal?.aborted) return
      if (!res.ok) {
        setApiAvailable(false)
        setActiveRevisionId(null)
        setPriorRevisionId(null)
        setFeedback({
          kind: res.kind === 'unavailable' ? 'unavailable' : 'error',
          text:
            res.kind === 'unavailable'
              ? 'v4 policy studio backend is not yet registered. Publish and rollback remain disabled.'
              : res.message,
        })
        return
      }
      setApiAvailable(true)
      const active = res.data.find((r) => r.status === 'ACTIVE') ?? null
      const prior = res.data.find((r) => r.status !== 'ACTIVE') ?? null
      setActiveRevisionId(active?.revision_id ?? null)
      setPriorRevisionId(prior?.revision_id ?? null)
      setFeedback({
        kind: 'info',
        text: `${res.data.length} revision(s) loaded for ${targetDept}.`,
      })
    },
    [apiBaseUrl],
  )

  useEffect(() => {
    if (!dept) return
    const controller = new AbortController()
    void getCurrentAccessToken()
      .then((tok) => {
        if (controller.signal.aborted) return
        setToken(tok)
        if (!tok) {
          setApiAvailable(false)
          setFeedback({
            kind: 'error',
            text: 'Authenticated session token unavailable.',
          })
          return
        }
        void loadRevisions(tok, dept, controller.signal)
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setToken(null)
          setApiAvailable(false)
          setFeedback({
            kind: 'error',
            text: 'Unable to retrieve authenticated session token.',
          })
        }
      })
    return () => {
      controller.abort()
    }
  }, [dept, loadRevisions])

  if (!dept) {
    return (
      <section
        aria-label="v4 policy studio scope notice"
        className="rounded-lg border border-slate-200 bg-white p-4 text-xs text-slate-600"
      >
        v4 policy studio presets apply to the four configured AI departments (D001, D002, D003,
        D005). Standard workflow settings apply to {departmentCode}.
      </section>
    )
  }

  const runAction = async (
    action: () => Promise<{ ok: boolean; text: string; refresh?: boolean }>,
  ) => {
    if (!token) {
      setFeedback({ kind: 'error', text: 'Authenticated session token required.' })
      return
    }
    setBusy(true)
    const outcome = await action()
    setBusy(false)
    setFeedback({
      kind: outcome.ok ? 'success' : 'error',
      text: outcome.text,
    })
    if (outcome.refresh && token) {
      await loadRevisions(token, dept)
    }
  }

  const handleValidate = (draft: StudioPolicyPreset & { modelName: string }) => {
    void runAction(async () => {
      const res = await validateStudioPolicyDraft({ draft, authToken: token!, apiBaseUrl })
      if (!res.ok) return { ok: false, text: res.message }
      return {
        ok: res.data.valid,
        text: res.data.valid
          ? 'Draft validated cleanly by server policy rules.'
          : `Validation issues: ${res.data.errors.join('; ')}`,
      }
    })
  }

  const handleSimulate = (draft: StudioPolicyPreset & { modelName: string }) => {
    void runAction(async () => {
      const res = await simulateStudioPolicyDraft({ draft, authToken: token!, apiBaseUrl })
      if (!res.ok) return { ok: false, text: res.message }
      return {
        ok: true,
        text: 'Simulation completed with zero production mutations.',
      }
    })
  }

  const handlePublish = (draft: StudioPolicyPreset & { modelName: string }) => {
    void runAction(async () => {
      const res = await publishStudioPolicyDraft({ draft, authToken: token!, apiBaseUrl })
      if (!res.ok) return { ok: false, text: res.message }
      return {
        ok: true,
        text: `Published revision ${res.data.revision_id} for ${res.data.department_code}.`,
        refresh: true,
      }
    })
  }

  const handleRollback = (targetRevisionId: string) => {
    void runAction(async () => {
      const res = await rollbackStudioPolicyRevision({
        departmentCode: dept,
        targetRevisionId,
        authToken: token!,
        apiBaseUrl,
      })
      if (!res.ok) return { ok: false, text: res.message }
      return {
        ok: true,
        text: `Rolled back ${res.data.department_code} to revision ${res.data.revision_id}.`,
        refresh: true,
      }
    })
  }

  return (
    <div className="space-y-2">
      {feedback ? (
        <p
          role={feedback.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            feedback.kind === 'error'
              ? 'border-red-200 bg-red-50 text-red-900'
              : feedback.kind === 'unavailable'
                ? 'border-amber-300 bg-amber-50 text-amber-950'
                : 'border-slate-200 bg-slate-50 text-slate-700'
          }`}
        >
          {feedback.text}
        </p>
      ) : null}

      <EmployeePolicyStudioPanel
        canPublish={apiAvailable && Boolean(token) && !busy}
        activeRevisionId={activeRevisionId}
        priorRevisionId={priorRevisionId}
        onValidate={handleValidate}
        onSimulate={handleSimulate}
        onPublish={handlePublish}
        onRollback={handleRollback}
      />
    </div>
  )
}
