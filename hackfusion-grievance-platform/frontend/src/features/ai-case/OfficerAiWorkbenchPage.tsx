import React, { useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import {
  coordinateSlaFollowup,
  detectRelatedIncidents,
  fetchSupervisorAiDashboard,
  generateOfficerCopilotBrief,
  runCaseEvaluationSuite,
} from './api'
import type {
  CaseEvaluationReport,
  OfficerCopilotBrief,
  RelatedIncidentDetectionResult,
  SlaFollowUpRecommendation,
  SupervisorOperationsDashboard,
} from './contracts'
import { OfficerCopilotPanel } from './OfficerCopilotPanel'
import { RelatedIncidentsPanel } from './RelatedIncidentsPanel'
import { SupervisorAiDashboard } from './SupervisorAiDashboard'

const OfficerAiWorkbenchContent: React.FC = () => {
  const navItems = getOfficerNavItems('/officer/ai-workbench')

  const [caseTitle, setCaseTitle] = useState('Broken water main on Station Road')
  const [caseDesc, setCaseDesc] = useState(
    'Large water pipe leaking heavily near Station Road bus stop since morning.',
  )
  const [deptCode, setDeptCode] = useState('DEPT-WATER')

  const [copilotBrief, setCopilotBrief] = useState<OfficerCopilotBrief | null>(null)
  const [relatedResult, setRelatedResult] = useState<RelatedIncidentDetectionResult | null>(null)
  const [slaRec, setSlaRec] = useState<SlaFollowUpRecommendation | null>(null)
  const [evalReport, setEvalReport] = useState<CaseEvaluationReport | null>(null)
  const [supDashboard, setSupDashboard] = useState<SupervisorOperationsDashboard | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [busyAction, setBusyAction] = useState<string | null>(null)

  const runCopilot = async () => {
    setBusyAction('copilot')
    setErrorMsg(null)
    try {
      const res = await generateOfficerCopilotBrief({
        grievance_id: 'grv-live-demo',
        department_code: deptCode,
        title: caseTitle,
        description: caseDesc,
        evidence_summaries: ['Water pooling visible in uploaded photo'],
      })
      setCopilotBrief(res)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyAction(null)
    }
  }

  const runRelated = async () => {
    setBusyAction('related')
    setErrorMsg(null)
    try {
      const res = await detectRelatedIncidents({
        source_grievance_id: 'grv-live-demo',
        source_citizen_user_id: 'cit-1',
        category_id: 'CAT-WATER-01',
        title: caseTitle,
        description: caseDesc,
        broad_locality: 'Station Road',
        candidates: [
          {
            grievance_id: 'grv-cand-1',
            grievance_reference: 'LS-2026-1002',
            citizen_user_id: 'cit-2',
            category_id: 'CAT-WATER-01',
            title: 'Water pipe burst near bus stop',
            description: 'Heavy water pipe leakage at Station Road bus stop.',
            broad_locality: 'Station Road',
          },
        ],
      })
      setRelatedResult(res)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyAction(null)
    }
  }

  const runSla = async () => {
    setBusyAction('sla')
    setErrorMsg(null)
    try {
      const res = await coordinateSlaFollowup({
        grievance_id: 'grv-live-demo',
        trigger: 'sla_approaching',
        event_id: `evt-${Date.now()}`,
        current_status: 'IN_PROGRESS',
        hours_remaining: 3,
      })
      setSlaRec(res)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyAction(null)
    }
  }

  const runEvalAndDashboard = async () => {
    setBusyAction('supervisor')
    setErrorMsg(null)
    try {
      const [ev, dash] = await Promise.all([
        runCaseEvaluationSuite(),
        fetchSupervisorAiDashboard({
          include_historical_demo: false,
          geo_clusters: [
            {
              zone_code: 'Z-STATION',
              zone_name: 'Station Road Zone',
              total_count: 8,
              overdue_or_critical_count: 2,
              data_source_type: 'operational',
            },
            {
              zone_code: 'Z-CIDCO',
              zone_name: 'Cidco North',
              total_count: 6,
              resolved_last_21d_count: 6,
              data_source_type: 'operational',
            },
            {
              zone_code: 'Z-SMALL',
              zone_name: 'Small Ward (Privacy Suppressed)',
              total_count: 3,
              resolved_last_21d_count: 3,
              data_source_type: 'operational',
            },
          ],
        }),
      ])
      setEvalReport(ev)
      setSupDashboard(dash)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER & SUPERVISOR AI WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / AI WORKBENCH"
      title="Case Intelligence AI Workbench (B05–B10)"
      subtitle="Run Officer Investigation Copilot, Related-Incident Detection, SLA Coordination, Safety Evaluation, and Supervisor 21-Day Problem Intelligence live."
      navItems={navItems}
      showEmergencyCall={false}
    >
      <div className="space-y-5">
        {errorMsg && (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-900">
            {errorMsg}{' '}
            {errorMsg.includes('401') && (
              <a href="/login" className="font-semibold underline">
                Sign in first
              </a>
            )}
          </div>
        )}

        <section className="rounded-xl border border-slate-200 bg-white p-5 space-y-4">
          <h2 className="text-sm font-bold text-slate-900">Case Context Input</h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <input
              type="text"
              value={caseTitle}
              onChange={(e) => setCaseTitle(e.target.value)}
              aria-label="Case Title"
              className="rounded-md border border-slate-300 px-3 py-2 text-xs"
            />
            <select
              value={deptCode}
              onChange={(e) => setDeptCode(e.target.value)}
              aria-label="Department Code"
              className="rounded-md border border-slate-300 px-3 py-2 text-xs"
            >
              <option value="DEPT-WATER">DEPT-WATER</option>
              <option value="DEPT-ROADS">DEPT-ROADS</option>
              <option value="DEPT-SANITATION">DEPT-SANITATION</option>
              <option value="DEPT-ELECTRICAL">DEPT-ELECTRICAL</option>
            </select>
          </div>
          <textarea
            rows={2}
            value={caseDesc}
            onChange={(e) => setCaseDesc(e.target.value)}
            aria-label="Case Description"
            className="w-full rounded-md border border-slate-300 px-3 py-2 text-xs"
          />

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void runCopilot()}
              className="rounded-md bg-[var(--ls-brand-800)] px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Run B06 Officer Copilot
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void runRelated()}
              className="rounded-md bg-slate-800 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Run B05 Related Incidents
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void runSla()}
              className="rounded-md bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Run B07 SLA Coordination
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void runEvalAndDashboard()}
              className="rounded-md bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Run B09 Eval &amp; B10 Supervisor Map
            </button>
          </div>
        </section>

        <OfficerCopilotPanel brief={copilotBrief} isLoading={busyAction === 'copilot'} />
        <RelatedIncidentsPanel result={relatedResult} isLoading={busyAction === 'related'} />

        {slaRec && (
          <section className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs space-y-1">
            <div className="font-semibold text-amber-900">B07 SLA Follow-Up Recommendation</div>
            <div>{slaRec.recommended_action}</div>
            <div className="text-amber-800">{slaRec.escalation_context_summary}</div>
            <div className="font-mono text-[11px] text-amber-700">
              Idempotency: {slaRec.idempotency_key}
            </div>
          </section>
        )}

        {evalReport && (
          <section className="rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-xs space-y-2">
            <div className="font-semibold text-emerald-900">
              B09 Safety &amp; Quality Evaluation ({evalReport.passed_scenarios}/
              {evalReport.total_scenarios} Passed)
            </div>
            <ul className="space-y-1">
              {evalReport.results.map((r) => (
                <li key={r.scenario_id}>
                  <span className="font-mono font-semibold">{r.scenario_id}</span>: {r.name} —{' '}
                  {r.detail}
                </li>
              ))}
            </ul>
          </section>
        )}

        <SupervisorAiDashboard dashboard={supDashboard} />
      </div>
    </WorkspaceShell>
  )
}

export const OfficerAiWorkbenchPage: React.FC = () => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerAiWorkbenchContent />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
