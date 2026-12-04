import { useEffect, useMemo, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { verifyAdminMe } from '../../services/adminApi'
import { signOutCitizenSession } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import { navigateSpa } from '../ai-support/tourEngine'
import {
  DepartmentAiValidationError,
  createAiTemplate,
  createAiTemplateVersion,
  fetchAdminAiCatalog,
  fetchAiTemplates,
  fetchDepartmentAiEmployees,
  fetchDepartmentAiRevisions,
  publishDepartmentAiEmployee,
  rollbackEmployeeRevision,
  saveDepartmentAiDraft,
  setEmployeeLifecycle,
  validateDepartmentAiDraft,
} from './api'
import { AdminKnowledgePanel } from './components/AdminKnowledgePanel'
import { ConnectorBindingsPanel } from './components/ConnectorBindingsPanel'
import { DepartmentMailboxAdminPanel } from './components/DepartmentMailboxAdminPanel'
import { DepartmentProvisioningAndSplitPanel } from './components/DepartmentProvisioningAndSplitPanel'
import { OperationsControlPanel } from './components/OperationsControlPanel'
import { PromptPreview } from './components/PromptPreview'
import { ToolSelectionCard } from './components/ToolSelectionCard'
import { RevisionHistoryPanel, ValidationBanner } from './components/ValidationBanner'
import { filterSectionsByQuery, type DepartmentAiSectionId } from './components/sections'
import type {
  AdminAiCatalogResponse,
  AgentStatus,
  AgentTemplateSummary,
  ApprovalMode,
  DepartmentAgentRecord,
  DepartmentAgentRevisionRecord,
  DepartmentEmployeeDraftInput,
  DepartmentReferenceOption,
  DraftValidationPreviewResponse,
  EscalationRole,
  ModelProviderId,
  ScopeMode,
  ValidationIssue,
} from './types'

function buildEmptyDraftForDepartment(
  dept: DepartmentReferenceOption,
  catalog: AdminAiCatalogResponse,
): DepartmentEmployeeDraftInput {
  const defaultProvider = catalog.providers[0]?.provider_id ?? 'google_gemini'
  const defaultModel = catalog.providers[0]?.supported_models[0] ?? 'gemini-2.5-flash'
  return {
    department_id: dept.id,
    template_id: null,
    template_version_id: null,
    employee_name: `${dept.department_name} AI Coordinator`,
    purpose: `Assist authorized ${dept.department_name} officers with scoped triage, policy lookup, and draft preparation.`,
    instructions: '',
    model_provider: defaultProvider,
    model_name: defaultModel,
    temperature: 0.2,
    scope_mode: 'department_all',
    jurisdiction_ids: [],
    enabled_capabilities: ['grievance_triage', 'policy_lookup'],
    tool_grants: [
      {
        tool_name: 'case.get',
        permission_mode: 'allow',
        scope_patterns: [],
        constraints: {},
      },
      {
        tool_name: 'copilot_retrieve_sop',
        permission_mode: 'allow',
        scope_patterns: [],
        constraints: {},
      },
    ],
    connector_bindings: [],
    operational_limits: {
      max_steps_per_run: 8,
      max_tool_calls_per_run: 12,
      max_daily_runs: 200,
      max_tokens_per_run: 8192,
      timeout_seconds: 45,
    },
    escalation_policy: {
      approval_mode: 'strict_human_approval',
      require_human_approval_for: ['status.propose', 'assignment.propose', 'copilot_draft_reply'],
      escalation_role: 'supervisor',
      sla_breach_escalate_minutes: 120,
      allow_auto_close_sensitive: false,
      allow_auto_reject: false,
      bypass_human_review_on_sensitive: false,
    },
    status: 'draft',
  }
}

function recordToDraft(record: DepartmentAgentRecord): DepartmentEmployeeDraftInput {
  return {
    department_id: record.department_id,
    template_id: record.template_id,
    template_version_id: record.template_version_id,
    employee_name: record.employee_name,
    purpose: record.purpose,
    instructions: record.instructions,
    model_provider: record.model_provider,
    model_name: record.model_name,
    temperature: record.temperature,
    scope_mode: record.scope_mode,
    jurisdiction_ids: [...record.jurisdiction_ids],
    enabled_capabilities: [...record.enabled_capabilities],
    tool_grants: record.tool_grants.map((g) => ({
      tool_name: g.tool_name,
      permission_mode: g.permission_mode,
      scope_patterns: [...g.scope_patterns],
      constraints: { ...g.constraints },
    })),
    connector_bindings: record.connector_bindings.map((c) => ({
      connector_key: c.connector_key,
      connector_type: c.connector_type,
      display_name: c.display_name,
      endpoint_ref: c.endpoint_ref,
      secret_ref: c.secret_ref,
      scopes: [...c.scopes],
      is_enabled: c.is_enabled,
    })),
    operational_limits: { ...record.operational_limits },
    escalation_policy: {
      ...record.escalation_policy,
      require_human_approval_for: [...record.escalation_policy.require_human_approval_for],
    },
    status: record.status,
  }
}

export function AdminAiEmployeesPage() {
  const [adminEmail, setAdminEmail] = useState<string | null>(null)
  const [accessError, setAccessError] = useState<string | null>(null)
  const [isCheckingAccess, setIsCheckingAccess] = useState(true)

  const [catalog, setCatalog] = useState<AdminAiCatalogResponse | null>(null)
  const [templates, setTemplates] = useState<AgentTemplateSummary[]>([])
  const [employees, setEmployees] = useState<DepartmentAgentRecord[]>([])
  const [selectedDeptId, setSelectedDeptId] = useState<string | null>(null)
  const [draft, setDraft] = useState<DepartmentEmployeeDraftInput | null>(null)
  const [revisions, setRevisions] = useState<DepartmentAgentRevisionRecord[]>([])

  const [sectionQuery, setSectionQuery] = useState('')
  const [activeSection, setActiveSection] = useState<DepartmentAiSectionId>('identity')
  const [preview, setPreview] = useState<DraftValidationPreviewResponse | null>(null)
  const [publishNote, setPublishNote] = useState('')

  const [isLoadingData, setIsLoadingData] = useState(false)
  const [isValidating, setIsValidating] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [isPublishing, setIsPublishing] = useState(false)
  const [isTogglingLifecycle, setIsTogglingLifecycle] = useState(false)
  const [rollingBackId, setRollingBackId] = useState<string | null>(null)
  const [showTemplateCreator, setShowTemplateCreator] = useState(false)
  const [templateKeyInput, setTemplateKeyInput] = useState('')
  const [templateNameInput, setTemplateNameInput] = useState('')
  const [templateDescInput, setTemplateDescInput] = useState('')

  const [statusBanner, setStatusBanner] = useState<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [validationIssues, setValidationIssues] = useState<ValidationIssue[]>([])

  useEffect(() => {
    let active = true
    const init = async () => {
      try {
        const me = await verifyAdminMe()
        if (!active) return
        setAdminEmail(me.email)
        setIsCheckingAccess(false)

        setIsLoadingData(true)
        setErrorMessage(null)
        try {
          const [cat, tmpl, emps] = await Promise.all([
            fetchAdminAiCatalog(),
            fetchAiTemplates(),
            fetchDepartmentAiEmployees(),
          ])
          if (!active) return
          setCatalog(cat)
          setTemplates(tmpl)
          setEmployees(emps)

          const targetDeptId = emps[0]?.department_id || cat.departments[0]?.id || null
          if (targetDeptId) {
            setSelectedDeptId(targetDeptId)
            const existing = emps.find((e) => e.department_id === targetDeptId)
            if (existing) {
              setDraft(recordToDraft(existing))
              const revList = await fetchDepartmentAiRevisions(targetDeptId)
              if (active) setRevisions(revList)
            } else {
              const deptRef = cat.departments.find((d) => d.id === targetDeptId)
              if (deptRef) {
                setDraft(buildEmptyDraftForDepartment(deptRef, cat))
              }
              setRevisions([])
            }
          }
        } catch (loadErr) {
          if (!active) return
          setErrorMessage(
            loadErr instanceof Error ? loadErr.message : 'Unable to load AI employee workspace.',
          )
        } finally {
          if (active) setIsLoadingData(false)
        }
      } catch (err) {
        if (!active) return
        if (err instanceof LokSunoApiError && (err.status === 401 || err.status === 403)) {
          setAccessError(err.message)
        } else {
          setAccessError('Unable to verify platform administrator privileges.')
        }
        setIsCheckingAccess(false)
      }
    }
    void init()
    return () => {
      active = false
    }
  }, [])

  const employeeMap = useMemo(
    () => new Map(employees.map((e) => [e.department_id, e])),
    [employees],
  )

  const selectedDept = useMemo(
    () => catalog?.departments.find((d) => d.id === selectedDeptId) ?? null,
    [catalog, selectedDeptId],
  )

  const selectedPersistedEmployee = useMemo(
    () => (selectedDeptId ? employeeMap.get(selectedDeptId) ?? null : null),
    [employeeMap, selectedDeptId],
  )

  const departmentJurisdictions = useMemo(() => {
    if (!catalog || !selectedDept) return []
    const allowed = new Set(selectedDept.jurisdiction_ids)
    return catalog.jurisdictions.filter((j) => allowed.has(j.id))
  }, [catalog, selectedDept])

  const filteredSections = useMemo(
    () => filterSectionsByQuery(sectionQuery),
    [sectionQuery],
  )

  const handleSelectDepartment = async (dept: DepartmentReferenceOption) => {
    setSelectedDeptId(dept.id)
    setPreview(null)
    setErrorMessage(null)
    setValidationIssues([])
    setStatusBanner(null)
    const existing = employeeMap.get(dept.id)
    if (existing) {
      setDraft(recordToDraft(existing))
      try {
        const revs = await fetchDepartmentAiRevisions(dept.id)
        setRevisions(revs)
      } catch {
        setRevisions([])
      }
    } else if (catalog) {
      setDraft(buildEmptyDraftForDepartment(dept, catalog))
      setRevisions([])
    }
  }

  const handleApplyTemplate = (templateId: string) => {
    if (!draft) return
    const tmpl = templates.find((t) => t.id === templateId)
    const ver = tmpl?.latest_version
    if (!tmpl || !ver) return
    setDraft({
      ...draft,
      template_id: tmpl.id,
      template_version_id: ver.id,
      purpose: ver.default_purpose,
      instructions: ver.default_instructions,
      model_provider: ver.default_provider,
      model_name: ver.default_model,
      enabled_capabilities: [...ver.default_capabilities],
      tool_grants: ver.default_tool_grants.map((g) => ({
        tool_name: g.tool_name,
        permission_mode: g.permission_mode,
        scope_patterns: [...g.scope_patterns],
        constraints: { ...g.constraints },
      })),
      operational_limits: { ...ver.default_operational_limits },
      escalation_policy: {
        ...ver.default_escalation_policy,
        require_human_approval_for: [...ver.default_escalation_policy.require_human_approval_for],
      },
    })
    setStatusBanner(`Applied template "${tmpl.display_name}" v${ver.version_number} to draft.`)
    setPreview(null)
  }

  const handleSaveCurrentAsTemplate = async () => {
    if (!draft) return
    setErrorMessage(null)
    setValidationIssues([])
    try {
      const created = await createAiTemplate({
        template_key: templateKeyInput.trim().toLowerCase(),
        display_name: templateNameInput.trim(),
        description: templateDescInput.trim(),
        category_scope: [],
        initial_version: {
          default_purpose: draft.purpose,
          default_instructions: draft.instructions,
          default_provider: draft.model_provider,
          default_model: draft.model_name,
          default_capabilities: draft.enabled_capabilities,
          default_tool_grants: draft.tool_grants,
          default_operational_limits: draft.operational_limits,
          default_escalation_policy: draft.escalation_policy,
        },
      })
      setTemplates((prev) => [...prev, created])
      setDraft({
        ...draft,
        template_id: created.id,
        template_version_id: created.latest_version?.id ?? null,
      })
      setShowTemplateCreator(false)
      setTemplateKeyInput('')
      setTemplateNameInput('')
      setTemplateDescInput('')
      setStatusBanner(`Created reusable template "${created.display_name}".`)
    } catch (err) {
      if (err instanceof DepartmentAiValidationError) {
        setErrorMessage(err.message)
        setValidationIssues(err.issues)
      } else {
        setErrorMessage(err instanceof Error ? err.message : 'Failed to create template.')
      }
    }
  }

  const handleSaveNewTemplateVersion = async () => {
    if (!draft || !draft.template_id) return
    setErrorMessage(null)
    setValidationIssues([])
    try {
      const nextVer = await createAiTemplateVersion(draft.template_id, {
        default_purpose: draft.purpose,
        default_instructions: draft.instructions,
        default_provider: draft.model_provider,
        default_model: draft.model_name,
        default_capabilities: draft.enabled_capabilities,
        default_tool_grants: draft.tool_grants,
        default_operational_limits: draft.operational_limits,
        default_escalation_policy: draft.escalation_policy,
      })
      setTemplates((prev) =>
        prev.map((t) => (t.id === draft.template_id ? { ...t, latest_version: nextVer } : t)),
      )
      setDraft({ ...draft, template_version_id: nextVer.id })
      setStatusBanner(`Published template version v${nextVer.version_number}.`)
    } catch (err) {
      if (err instanceof DepartmentAiValidationError) {
        setErrorMessage(err.message)
        setValidationIssues(err.issues)
      } else {
        setErrorMessage(
          err instanceof Error ? err.message : 'Failed to create new template version.',
        )
      }
    }
  }

  const handleValidatePreview = async () => {
    if (!draft) return
    setIsValidating(true)
    setErrorMessage(null)
    setValidationIssues([])
    try {
      const res = await validateDepartmentAiDraft(draft)
      setPreview(res)
      if (!res.valid) {
        setValidationIssues(res.errors)
        setErrorMessage('Draft configuration has validation errors.')
      } else {
        setStatusBanner('Draft validated cleanly. Ready to save or publish.')
      }
    } catch (err) {
      if (err instanceof DepartmentAiValidationError) {
        setErrorMessage(err.message)
        setValidationIssues(err.issues)
      } else {
        setErrorMessage(err instanceof Error ? err.message : 'Validation failed.')
      }
    } finally {
      setIsValidating(false)
    }
  }

  const handleSaveDraft = async () => {
    if (!draft) return
    setIsSaving(true)
    setErrorMessage(null)
    setValidationIssues([])
    setStatusBanner(null)
    try {
      const saved = await saveDepartmentAiDraft(draft.department_id, {
        ...draft,
        expected_draft_version: selectedPersistedEmployee?.draft_version ?? null,
      })
      setEmployees((prev) => {
        const filtered = prev.filter((e) => e.department_id !== saved.department_id)
        return [saved, ...filtered]
      })
      setDraft(recordToDraft(saved))
      setStatusBanner(
        `Saved draft v${saved.draft_version} for ${saved.department_name}. Published revision was not altered.`,
      )
      const valRes = await validateDepartmentAiDraft(recordToDraft(saved))
      setPreview(valRes)
    } catch (err) {
      if (err instanceof DepartmentAiValidationError) {
        setErrorMessage(err.message)
        setValidationIssues(err.issues)
      } else {
        setErrorMessage(err instanceof Error ? err.message : 'Failed to save draft.')
      }
    } finally {
      setIsSaving(false)
    }
  }

  const handlePublish = async () => {
    if (!draft) return
    setIsPublishing(true)
    setErrorMessage(null)
    setValidationIssues([])
    setStatusBanner(null)
    try {
      const saved = await saveDepartmentAiDraft(draft.department_id, {
        ...draft,
        expected_draft_version: selectedPersistedEmployee?.draft_version ?? null,
      })
      const pub = await publishDepartmentAiEmployee(
        draft.department_id,
        publishNote,
        saved.draft_version,
      )
      setEmployees((prev) => {
        const filtered = prev.filter((e) => e.department_id !== pub.employee.department_id)
        return [pub.employee, ...filtered]
      })
      setDraft(recordToDraft(pub.employee))
      setPublishNote('')
      const revList = await fetchDepartmentAiRevisions(pub.employee.department_id)
      setRevisions(revList)
      setStatusBanner(
        `Published immutable revision v${pub.published_revision.revision_number} for ${saved.department_name}.`,
      )
    } catch (err) {
      if (err instanceof DepartmentAiValidationError) {
        setErrorMessage(err.message)
        setValidationIssues(err.issues)
      } else {
        setErrorMessage(err instanceof Error ? err.message : 'Failed to publish revision.')
      }
    } finally {
      setIsPublishing(false)
    }
  }

  const reloadCatalogAndEmployees = async () => {
    try {
      const [cat, empList] = await Promise.all([
        fetchAdminAiCatalog(),
        fetchDepartmentAiEmployees(),
      ])
      setCatalog(cat)
      setEmployees(empList)
      if (!selectedDeptId && cat.departments.length > 0) {
        setSelectedDeptId(cat.departments[0].id)
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Unable to refresh department catalogue.')
    }
  }

  const handleToggleLifecycle = async () => {
    if (!selectedDept || !selectedPersistedEmployee) return
    const nextAction = selectedPersistedEmployee.status === 'paused' ? 'resume' : 'pause'
    setIsTogglingLifecycle(true)
    setErrorMessage(null)
    setStatusBanner(null)
    try {
      const updated = await setEmployeeLifecycle(selectedDept.id, {
        action: nextAction,
        reason:
          nextAction === 'pause'
            ? 'Paused by platform administrator'
            : 'Resumed by platform administrator',
        expected_draft_version: selectedPersistedEmployee.draft_version,
      })
      setEmployees((prev) => {
        const filtered = prev.filter((e) => e.department_id !== updated.department_id)
        return [updated, ...filtered]
      })
      setDraft(recordToDraft(updated))
      setStatusBanner(
        nextAction === 'pause'
          ? `Paused ${updated.employee_name}. New automatic dispatch is suspended while running jobs finish on pinned revisions.`
          : `Resumed ${updated.employee_name} to active status.`,
      )
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to change employee lifecycle.')
    } finally {
      setIsTogglingLifecycle(false)
    }
  }

  const handleRollbackRevision = async (revisionId: string) => {
    if (!selectedDept || !selectedPersistedEmployee) return
    setRollingBackId(revisionId)
    setErrorMessage(null)
    setStatusBanner(null)
    try {
      const updated = await rollbackEmployeeRevision(selectedDept.id, {
        target_revision_id: revisionId,
        note: 'Rolled back via Platform Admin Console',
        expected_draft_version: selectedPersistedEmployee.draft_version,
      })
      setEmployees((prev) => {
        const filtered = prev.filter((e) => e.department_id !== updated.department_id)
        return [updated, ...filtered]
      })
      setDraft(recordToDraft(updated))
      const revList = await fetchDepartmentAiRevisions(updated.department_id)
      setRevisions(revList)
      setStatusBanner(
        `Rolled back active revision pointer for ${updated.employee_name} to v${updated.active_published_revision?.revision_number ?? ''}. In-flight runs stay pinned to their original revision.`,
      )
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to roll back revision.')
    } finally {
      setRollingBackId(null)
    }
  }

  const handleSignOut = async () => {
    await signOutCitizenSession()
    navigateSpa('/admin/login')
  }

  if (isCheckingAccess) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] text-sm text-[var(--ls-muted)]">
        Verifying platform administrator session…
      </div>
    )
  }

  if (accessError) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4">
        <div className="max-w-md rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-center">
          <h1 className="text-lg font-bold text-[var(--ls-ink)]">Access Denied</h1>
          <p className="mt-2 text-sm text-[var(--ls-muted)]">{accessError}</p>
          <div className="mt-4 flex justify-center gap-3">
            <button
              type="button"
              onClick={() => navigateSpa('/admin/login')}
              className="rounded-lg bg-[#8b1e24] px-4 py-2 text-xs font-semibold text-white"
            >
              Admin Login
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/')}
              className="rounded-lg border border-[var(--ls-border)] px-4 py-2 text-xs font-semibold text-[var(--ls-ink)]"
            >
              Public Portal
            </button>
          </div>
        </div>
      </div>
    )
  }

  const selectedProviderMeta = catalog?.providers.find((p) => p.provider_id === draft?.model_provider)

  return (
    <WorkspaceShell
      workspaceLabel="ADMIN WORKSPACE"
      breadcrumb="LOKSUNO / ADMINISTRATOR / AI EMPLOYEES"
      title="Department AI Employees"
      subtitle="Configure per-department AI employee identity, jurisdiction scope, tool grants, and immutable published revisions."
      navItems={[
        {
          id: 'admin_users',
          label: 'User & Officer Management',
          href: '/admin',
          active: false,
        },
        {
          id: 'admin_ai_employees',
          label: 'AI Employees',
          href: '/admin/ai-employees',
          active: true,
        },
      ]}
      headerAction={
        <div className="flex items-center gap-3">
          {adminEmail ? (
            <span className="hidden text-xs text-[var(--ls-muted)] sm:inline">{adminEmail}</span>
          ) : null}
          <button
            type="button"
            onClick={() => void handleSignOut()}
            className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-slate-50"
          >
            Sign Out
          </button>
        </div>
      }
    >
      <div className="space-y-4">
        <ValidationBanner
          errorMessage={errorMessage}
          issues={validationIssues}
          warnings={preview?.warnings ?? []}
        />

        {statusBanner ? (
          <div
            role="status"
            className="rounded-lg border border-emerald-300 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-900"
          >
            {statusBanner}
          </div>
        ) : null}

        {isLoadingData && !catalog ? (
          <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
            Loading department catalog and AI configurations…
          </div>
        ) : null}

        {catalog ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left Sidebar: Real Departments + Section Search */}
            <aside className="space-y-4 lg:col-span-4 xl:col-span-3">
              <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3">
                <div className="flex items-center justify-between border-b border-[var(--ls-border)] pb-2">
                  <h2 className="text-xs font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                    Departments ({catalog.departments.length})
                  </h2>
                </div>
                <div className="mt-2 max-h-80 space-y-1.5 overflow-y-auto">
                  {catalog.departments.map((dept) => {
                    const emp = employeeMap.get(dept.id)
                    const isSelected = dept.id === selectedDeptId
                    return (
                      <button
                        key={dept.id}
                        type="button"
                        onClick={() => void handleSelectDepartment(dept)}
                        className={`w-full rounded-md border px-2.5 py-2 text-left text-xs transition-colors ${
                          isSelected
                            ? 'border-[#14213d] bg-[#14213d] text-white'
                            : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-slate-50'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold">{dept.department_name}</span>
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                              isSelected
                                ? 'bg-white/15 text-white'
                                : emp?.active_published_revision
                                  ? 'bg-emerald-50 text-emerald-800'
                                  : emp
                                    ? 'bg-amber-50 text-amber-800'
                                    : 'bg-slate-100 text-slate-600'
                            }`}
                          >
                            {emp?.active_published_revision
                              ? `v${emp.active_published_revision.revision_number} Published`
                              : emp
                                ? 'Draft'
                                : 'Unconfigured'}
                          </span>
                        </div>
                        <div
                          className={`mt-0.5 font-mono text-[10px] ${
                            isSelected ? 'text-slate-200' : 'text-[var(--ls-muted)]'
                          }`}
                        >
                          {dept.source_department_id} · {dept.jurisdiction_ids.length} jurisdiction(s)
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Section Filter & Navigation (adapted from Ylar BotSettingsDialog) */}
              <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3">
                <label
                  htmlFor="section-search"
                  className="block text-xs font-bold uppercase tracking-wider text-[var(--ls-ink)]"
                >
                  Configuration Sections
                </label>
                <input
                  id="section-search"
                  type="search"
                  value={sectionQuery}
                  onChange={(e) => setSectionQuery(e.target.value)}
                  placeholder="Filter settings sections…"
                  className="mt-2 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                />
                <nav className="mt-2 space-y-1" aria-label="Employee configuration sections">
                  {filteredSections.map((sec) => (
                    <button
                      key={sec.id}
                      type="button"
                      onClick={() => setActiveSection(sec.id)}
                      className={`w-full rounded px-2.5 py-1.5 text-left text-xs ${
                        activeSection === sec.id
                          ? 'bg-[#8b1e24] font-semibold text-white'
                          : 'text-[var(--ls-ink)] hover:bg-slate-100'
                      }`}
                    >
                      <div>{sec.label}</div>
                    </button>
                  ))}
                </nav>
              </div>
            </aside>

            {/* Right Main Editor */}
            <div className="space-y-4 lg:col-span-8 xl:col-span-9">
              {draft && selectedDept ? (
                <>
                  {/* Top Summary Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-base font-bold text-[var(--ls-ink)]">
                          {selectedDept.department_name}
                        </h2>
                        <span className="rounded border border-[var(--ls-border)] bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-[var(--ls-muted)]">
                          {selectedDept.source_department_id}
                        </span>
                        {selectedPersistedEmployee ? (
                          <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-800">
                            Draft v{selectedPersistedEmployee.draft_version}
                          </span>
                        ) : (
                          <span className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                            Unsaved Draft
                          </span>
                        )}
                        {selectedPersistedEmployee?.active_published_revision ? (
                          <span className="rounded border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                            Active Revision: v
                            {selectedPersistedEmployee.active_published_revision.revision_number}
                          </span>
                        ) : null}
                      </div>
                      <p className="mt-1 text-xs text-[var(--ls-muted)]">
                        Editing draft fields never alters an already published revision until you explicitly publish.
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {selectedPersistedEmployee?.active_published_revision ? (
                        <button
                          type="button"
                          onClick={() => void handleToggleLifecycle()}
                          disabled={isTogglingLifecycle}
                          className={`rounded-lg border px-3 py-1.5 text-xs font-semibold disabled:opacity-50 ${
                            selectedPersistedEmployee.status === 'paused'
                              ? 'border-emerald-700 bg-emerald-700 text-white hover:bg-emerald-800'
                              : 'border-[#8b1e24] bg-white text-[#8b1e24] hover:bg-rose-50'
                          }`}
                        >
                          {isTogglingLifecycle
                            ? 'Updating…'
                            : selectedPersistedEmployee.status === 'paused'
                              ? 'Resume Employee'
                              : 'Pause Employee'}
                        </button>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => void handleValidatePreview()}
                        disabled={isValidating}
                        className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-slate-50 disabled:opacity-50"
                      >
                        {isValidating ? 'Validating…' : 'Validate & Preview'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleSaveDraft()}
                        disabled={isSaving}
                        className="rounded-lg border border-[#14213d] bg-[#14213d] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1e2f56] disabled:opacity-50"
                      >
                        {isSaving ? 'Saving…' : 'Save Draft'}
                      </button>
                    </div>
                  </div>

                  {/* Identity & Template */}
                  {activeSection === 'identity' ? (
                    <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Identity & Reusable Template
                      </h3>
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        <div>
                          <label
                            htmlFor="employee-name"
                            className="block text-xs font-medium text-[var(--ls-ink)]"
                          >
                            Employee Name
                          </label>
                          <input
                            id="employee-name"
                            type="text"
                            value={draft.employee_name}
                            onChange={(e) =>
                              setDraft({ ...draft, employee_name: e.target.value })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          />
                        </div>
                        <div>
                          <label
                            htmlFor="employee-status"
                            className="block text-xs font-medium text-[var(--ls-ink)]"
                          >
                            Employee Status
                          </label>
                          <select
                            id="employee-status"
                            value={draft.status}
                            onChange={(e) =>
                              setDraft({ ...draft, status: e.target.value as AgentStatus })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          >
                            <option value="draft">Draft</option>
                            <option value="active">Active</option>
                            <option value="paused">Paused</option>
                          </select>
                        </div>
                      </div>

                      <div>
                        <label
                          htmlFor="employee-purpose"
                          className="block text-xs font-medium text-[var(--ls-ink)]"
                        >
                          Purpose Statement
                        </label>
                        <textarea
                          id="employee-purpose"
                          rows={2}
                          value={draft.purpose}
                          onChange={(e) => setDraft({ ...draft, purpose: e.target.value })}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                        />
                      </div>

                      <div className="border-t border-[var(--ls-border)] pt-3">
                        <div className="flex flex-wrap items-end justify-between gap-2">
                          <div className="min-w-[240px] flex-1">
                            <label
                              htmlFor="template-select"
                              className="block text-xs font-medium text-[var(--ls-ink)]"
                            >
                              Apply Reusable Template ({templates.length} available)
                            </label>
                            <select
                              id="template-select"
                              value={draft.template_id ?? ''}
                              onChange={(e) => handleApplyTemplate(e.target.value)}
                              className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs"
                            >
                              <option value="">— Select template to load defaults —</option>
                              {templates.map((t) => (
                                <option key={t.id} value={t.id}>
                                  {t.display_name} ({t.template_key} · v
                                  {t.latest_version?.version_number ?? 1})
                                </option>
                              ))}
                            </select>
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            {draft.template_id ? (
                              <button
                                type="button"
                                onClick={() => void handleSaveNewTemplateVersion()}
                                className="rounded border border-[#14213d] bg-white px-3 py-1.5 text-xs font-medium text-[#14213d] hover:bg-slate-50"
                              >
                                New Template Version
                              </button>
                            ) : null}
                            <button
                              type="button"
                              onClick={() => setShowTemplateCreator((v) => !v)}
                              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-slate-50"
                            >
                              {showTemplateCreator ? 'Cancel Template' : 'Save Draft as Template'}
                            </button>
                          </div>
                        </div>

                        {showTemplateCreator ? (
                          <div className="mt-3 grid grid-cols-1 gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3 sm:grid-cols-3">
                            <input
                              type="text"
                              placeholder="template_key (e.g. civic_field_ops)"
                              value={templateKeyInput}
                              onChange={(e) => setTemplateKeyInput(e.target.value)}
                              className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 font-mono text-xs"
                            />
                            <input
                              type="text"
                              placeholder="Template display name"
                              value={templateNameInput}
                              onChange={(e) => setTemplateNameInput(e.target.value)}
                              className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                            />
                            <div className="flex gap-2">
                              <input
                                type="text"
                                placeholder="Short description"
                                value={templateDescInput}
                                onChange={(e) => setTemplateDescInput(e.target.value)}
                                className="min-w-0 flex-1 rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                              />
                              <button
                                type="button"
                                onClick={() => void handleSaveCurrentAsTemplate()}
                                className="rounded bg-[#8b1e24] px-3 py-1.5 text-xs font-medium text-white"
                              >
                                Create
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </div>
                    </section>
                  ) : null}

                  {/* Instructions */}
                  {activeSection === 'instructions' ? (
                    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Department System Instructions
                      </h3>
                      <p className="text-xs text-[var(--ls-muted)]">
                        Specify department triage conventions, escalation criteria, and domain reminders. Do not paste API keys or secrets.
                      </p>
                      <textarea
                        aria-label="Department system instructions"
                        rows={10}
                        value={draft.instructions}
                        onChange={(e) => setDraft({ ...draft, instructions: e.target.value })}
                        placeholder="Enter role-specific operational guidance for this department…"
                        className="w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 font-mono text-xs leading-relaxed"
                      />
                    </section>
                  ) : null}

                  {/* Model & Operational Limits */}
                  {activeSection === 'model' ? (
                    <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Model Selection & Operational Limits
                      </h3>
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <div>
                          <label
                            htmlFor="model-provider"
                            className="block text-xs font-medium text-[var(--ls-ink)]"
                          >
                            Model Provider
                          </label>
                          <select
                            id="model-provider"
                            value={draft.model_provider}
                            onChange={(e) => {
                              const nextProvider = e.target.value as ModelProviderId
                              const nextMeta = catalog.providers.find(
                                (p) => p.provider_id === nextProvider,
                              )
                              setDraft({
                                ...draft,
                                model_provider: nextProvider,
                                model_name: nextMeta?.supported_models[0] ?? draft.model_name,
                              })
                            }}
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          >
                            {catalog.providers.map((p) => (
                              <option key={p.provider_id} value={p.provider_id}>
                                {p.display_name}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label
                            htmlFor="model-name"
                            className="block text-xs font-medium text-[var(--ls-ink)]"
                          >
                            Model Name
                          </label>
                          <input
                            id="model-name"
                            list="provider-model-options"
                            type="text"
                            value={draft.model_name}
                            onChange={(e) => setDraft({ ...draft, model_name: e.target.value })}
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 font-mono text-xs"
                          />
                          <datalist id="provider-model-options">
                            {(selectedProviderMeta?.supported_models ?? []).map((m) => (
                              <option key={m} value={m} />
                            ))}
                          </datalist>
                        </div>
                        <div>
                          <label
                            htmlFor="model-temp"
                            className="block text-xs font-medium text-[var(--ls-ink)]"
                          >
                            Temperature ({draft.temperature.toFixed(2)})
                          </label>
                          <input
                            id="model-temp"
                            type="number"
                            min={0}
                            max={1}
                            step={0.05}
                            value={draft.temperature}
                            onChange={(e) =>
                              setDraft({ ...draft, temperature: Number(e.target.value) || 0 })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 border-t border-[var(--ls-border)] pt-3 sm:grid-cols-5">
                        <div>
                          <label htmlFor="lim-steps" className="block text-xs text-[var(--ls-muted)]">
                            Max Steps / Run
                          </label>
                          <input
                            id="lim-steps"
                            type="number"
                            min={1}
                            max={25}
                            value={draft.operational_limits.max_steps_per_run}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                operational_limits: {
                                  ...draft.operational_limits,
                                  max_steps_per_run: Number(e.target.value) || 1,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                          />
                        </div>
                        <div>
                          <label htmlFor="lim-tools" className="block text-xs text-[var(--ls-muted)]">
                            Max Tool Calls
                          </label>
                          <input
                            id="lim-tools"
                            type="number"
                            min={1}
                            max={50}
                            value={draft.operational_limits.max_tool_calls_per_run}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                operational_limits: {
                                  ...draft.operational_limits,
                                  max_tool_calls_per_run: Number(e.target.value) || 1,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                          />
                        </div>
                        <div>
                          <label htmlFor="lim-daily" className="block text-xs text-[var(--ls-muted)]">
                            Max Daily Runs
                          </label>
                          <input
                            id="lim-daily"
                            type="number"
                            min={1}
                            max={5000}
                            value={draft.operational_limits.max_daily_runs}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                operational_limits: {
                                  ...draft.operational_limits,
                                  max_daily_runs: Number(e.target.value) || 1,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                          />
                        </div>
                        <div>
                          <label htmlFor="lim-tokens" className="block text-xs text-[var(--ls-muted)]">
                            Max Tokens
                          </label>
                          <input
                            id="lim-tokens"
                            type="number"
                            min={512}
                            max={64000}
                            step={512}
                            value={draft.operational_limits.max_tokens_per_run}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                operational_limits: {
                                  ...draft.operational_limits,
                                  max_tokens_per_run: Number(e.target.value) || 512,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                          />
                        </div>
                        <div>
                          <label htmlFor="lim-timeout" className="block text-xs text-[var(--ls-muted)]">
                            Timeout (sec)
                          </label>
                          <input
                            id="lim-timeout"
                            type="number"
                            min={5}
                            max={300}
                            value={draft.operational_limits.timeout_seconds}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                operational_limits: {
                                  ...draft.operational_limits,
                                  timeout_seconds: Number(e.target.value) || 5,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs"
                          />
                        </div>
                      </div>
                    </section>
                  ) : null}

                  {/* Jurisdiction Scope */}
                  {activeSection === 'scope' ? (
                    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Jurisdiction Scope
                      </h3>
                      <div className="flex flex-wrap gap-3 text-xs">
                        {(
                          [
                            ['department_all', 'All jurisdictions mapped to this department'],
                            ['selected_jurisdictions', 'Restrict to selected department jurisdictions'],
                          ] as Array<[ScopeMode, string]>
                        ).map(([mode, label]) => (
                          <label key={mode} className="flex items-center gap-2">
                            <input
                              type="radio"
                              name="scope-mode"
                              checked={draft.scope_mode === mode}
                              onChange={() =>
                                setDraft({
                                  ...draft,
                                  scope_mode: mode,
                                  jurisdiction_ids: mode === 'department_all' ? [] : draft.jurisdiction_ids,
                                })
                              }
                            />
                            <span>{label}</span>
                          </label>
                        ))}
                      </div>

                      {draft.scope_mode === 'selected_jurisdictions' ? (
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          {departmentJurisdictions.length > 0 ? (
                            departmentJurisdictions.map((jur) => {
                              const checked = draft.jurisdiction_ids.includes(jur.id)
                              return (
                                <label
                                  key={jur.id}
                                  className="flex items-center gap-2 rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={(e) => {
                                      const next = e.target.checked
                                        ? [...draft.jurisdiction_ids, jur.id]
                                        : draft.jurisdiction_ids.filter((id) => id !== jur.id)
                                      setDraft({ ...draft, jurisdiction_ids: next })
                                    }}
                                  />
                                  <span>
                                    {jur.name}{' '}
                                    <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                                      ({jur.jurisdiction_code})
                                    </span>
                                  </span>
                                </label>
                              )
                            })
                          ) : (
                            <p className="text-xs text-rose-700">
                              This department has no mapped jurisdictions in the database. Use &ldquo;All department jurisdictions&rdquo; or map jurisdictions first.
                            </p>
                          )}
                        </div>
                      ) : (
                        <p className="text-xs text-[var(--ls-muted)]">
                          Covers all {departmentJurisdictions.length} jurisdiction(s) mapped to{' '}
                          {selectedDept.department_name}.
                        </p>
                      )}
                    </section>
                  ) : null}

                  {/* Capabilities & Tool Grants */}
                  {activeSection === 'tools' ? (
                    <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <div>
                        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                          Enabled Capabilities
                        </h3>
                        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                          {catalog.capabilities.map((cap) => {
                            const checked = draft.enabled_capabilities.includes(cap.capability_id)
                            return (
                              <label
                                key={cap.capability_id}
                                className="flex items-start gap-2 rounded border border-[var(--ls-border)] bg-white p-2.5 text-xs"
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={(e) => {
                                    const next = e.target.checked
                                      ? [...draft.enabled_capabilities, cap.capability_id]
                                      : draft.enabled_capabilities.filter((id) => id !== cap.capability_id)
                                    setDraft({ ...draft, enabled_capabilities: next })
                                  }}
                                />
                                <div>
                                  <div className="font-medium text-[var(--ls-ink)]">{cap.label}</div>
                                  <div className="text-[11px] text-[var(--ls-muted)]">{cap.description}</div>
                                </div>
                              </label>
                            )
                          })}
                        </div>
                      </div>

                      <div className="border-t border-[var(--ls-border)] pt-3">
                        <h3 className="mb-2 text-sm font-semibold text-[var(--ls-ink)]">
                          Department Tool Grants
                        </h3>
                        <ToolSelectionCard
                          tools={catalog.tools}
                          grants={draft.tool_grants}
                          approvalTools={draft.escalation_policy.require_human_approval_for}
                          onChange={(nextGrants) => setDraft({ ...draft, tool_grants: nextGrants })}
                        />
                      </div>
                    </section>
                  ) : null}

                  {/* Connector Bindings */}
                  {activeSection === 'connectors' ? (
                    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Connector References & Health State
                      </h3>
                      <ConnectorBindingsPanel
                        bindings={draft.connector_bindings}
                        persistedBindings={selectedPersistedEmployee?.connector_bindings}
                        onChange={(nextBindings) =>
                          setDraft({ ...draft, connector_bindings: nextBindings })
                        }
                      />
                      <div className="border-t border-[var(--ls-border)] pt-3">
                        <DepartmentMailboxAdminPanel
                          departmentId={draft.department_id}
                          departmentAgentId={selectedPersistedEmployee?.id}
                        />
                      </div>
                    </section>
                  ) : null}

                  {/* Department Knowledge & RAG */}
                  {activeSection === 'knowledge' ? (
                    <AdminKnowledgePanel
                      departmentId={draft.department_id}
                      jurisdictions={departmentJurisdictions}
                    />
                  ) : null}

                  {/* Safety & Escalation */}
                  {activeSection === 'safety' ? (
                    <section className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Approval & Escalation Settings
                      </h3>

                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <div>
                          <label htmlFor="esc-mode" className="block text-xs font-medium">
                            Approval Mode
                          </label>
                          <select
                            id="esc-mode"
                            value={draft.escalation_policy.approval_mode}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                escalation_policy: {
                                  ...draft.escalation_policy,
                                  approval_mode: e.target.value as ApprovalMode,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          >
                            <option value="strict_human_approval">Strict Human Approval</option>
                            <option value="low_risk_auto_propose">Low-Risk Auto Propose</option>
                          </select>
                        </div>
                        <div>
                          <label htmlFor="esc-role" className="block text-xs font-medium">
                            Escalation Target Role
                          </label>
                          <select
                            id="esc-role"
                            value={draft.escalation_policy.escalation_role}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                escalation_policy: {
                                  ...draft.escalation_policy,
                                  escalation_role: e.target.value as EscalationRole,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          >
                            <option value="supervisor">Department Supervisor</option>
                            <option value="admin">Platform Admin</option>
                          </select>
                        </div>
                        <div>
                          <label htmlFor="esc-sla" className="block text-xs font-medium">
                            SLA Escalation Window (min)
                          </label>
                          <input
                            id="esc-sla"
                            type="number"
                            min={5}
                            max={1440}
                            value={draft.escalation_policy.sla_breach_escalate_minutes}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                escalation_policy: {
                                  ...draft.escalation_policy,
                                  sla_breach_escalate_minutes: Number(e.target.value) || 60,
                                },
                              })
                            }
                            className="mt-1 w-full rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          />
                        </div>
                      </div>

                      <div className="rounded border border-slate-300 bg-slate-50 p-3 text-xs text-slate-800">
                        <p className="font-semibold">Immutable Platform Policy Locks</p>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4">
                          <li>Auto-closing sensitive grievances: Prohibited (locked false)</li>
                          <li>Auto-rejecting citizen grievances: Prohibited (locked false)</li>
                          <li>Bypassing human review on sensitive cases: Prohibited (locked false)</li>
                        </ul>
                      </div>
                    </section>
                  ) : null}

                  {/* Preview & Publish */}
                  {activeSection === 'preview' ? (
                    <div className="space-y-4">
                      <PromptPreview preview={preview} isValidating={isValidating} />

                      <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                          Publish Immutable Revision
                        </h3>
                        <p className="mt-1 text-xs text-[var(--ls-muted)]">
                          Publishing saves the validated draft and creates a permanent immutable snapshot that future department AI runs will pin to.
                        </p>
                        <div className="mt-3 flex flex-wrap items-center gap-2">
                          <input
                            type="text"
                            aria-label="Publish change note"
                            value={publishNote}
                            onChange={(e) => setPublishNote(e.target.value)}
                            placeholder="Optional release note (e.g. Enabled Ward 4 GIS read-only grant)"
                            className="min-w-[260px] flex-1 rounded border border-[var(--ls-border)] bg-white px-3 py-2 text-xs"
                          />
                          <button
                            type="button"
                            onClick={() => void handlePublish()}
                            disabled={isPublishing}
                            className="rounded-lg bg-[#8b1e24] px-4 py-2 text-xs font-semibold text-white hover:bg-[#73181d] disabled:opacity-50"
                          >
                            {isPublishing ? 'Publishing…' : 'Publish Revision'}
                          </button>
                        </div>
                      </section>
                    </div>
                  ) : null}

                  {/* Revisions */}
                  {activeSection === 'revisions' ? (
                    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                        Published Revision History
                      </h3>
                      <RevisionHistoryPanel
                        revisions={revisions}
                        activeRevisionId={
                          selectedPersistedEmployee?.active_published_revision_id ?? null
                        }
                        onRollback={(revId) => void handleRollbackRevision(revId)}
                        rollingBackId={rollingBackId}
                      />
                    </section>
                  ) : null}

                  {/* Operations & Budgets */}
                  {activeSection === 'operations' ? (
                    <OperationsControlPanel
                      scope="platform_admin"
                      onChanged={reloadCatalogAndEmployees}
                    />
                  ) : null}

                  {/* Departments & Splits */}
                  {activeSection === 'departments' && catalog ? (
                    <DepartmentProvisioningAndSplitPanel
                      departments={catalog.departments}
                      jurisdictions={catalog.jurisdictions}
                      categories={catalog.category_policies}
                      templates={templates}
                      onCatalogChanged={reloadCatalogAndEmployees}
                    />
                  ) : null}
                </>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
    </WorkspaceShell>
  )
}
