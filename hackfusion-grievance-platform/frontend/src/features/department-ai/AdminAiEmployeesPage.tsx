import { useEffect, useMemo, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { verifyAdminMe } from '../../services/adminApi'
import { signOutCitizenSession } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import { navigateSpa } from '../ai-support/tourEngine'
import {
  DepartmentAiValidationError,
  completeDepartmentMailboxOAuthCallback,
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
import {
  PENDING_GMAIL_OAUTH_STORAGE_KEY,
  applyTemplateToDraft,
  buildEmptyDraftForDepartment,
  getDefaultGmailOAuthRedirectUri,
  recordToDraft,
} from './adminAiDraftHelpers'
import { AdminEmployeeEditorSections } from './components/AdminEmployeeEditorSections'
import { ValidationBanner } from './components/ValidationBanner'
import { filterSectionsByQuery, type DepartmentAiSectionId } from './components/sections'
import type {
  AdminAiCatalogResponse,
  AgentTemplateSummary,
  DepartmentAgentRecord,
  DepartmentAgentRevisionRecord,
  DepartmentEmployeeDraftInput,
  DepartmentReferenceOption,
  DraftValidationPreviewResponse,
  OAuthCallbackResponse,
  ValidationIssue,
} from './types'

interface PendingGmailOAuthMeta {
  state?: string
  departmentId?: string | null
  redirectUri?: string | null
}

// Share one in-flight OAuth callback exchange across React StrictMode dev remounts.
const gmailOAuthCallbackCache = new Map<string, Promise<OAuthCallbackResponse>>()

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
  const [mailboxRefreshKey, setMailboxRefreshKey] = useState(0)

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

          let resolvedEmployees = emps
          let targetDeptId = emps[0]?.department_id || cat.departments[0]?.id || null

          if (typeof window !== 'undefined' && window.location.pathname.includes('/gmail/callback')) {
            const search = new URLSearchParams(window.location.search)
            const oauthCode = search.get('code')?.trim() || ''
            const oauthState = search.get('state')?.trim() || ''
            const oauthError = search.get('error')?.trim() || ''
            const oauthErrorDesc = search.get('error_description')?.trim() || ''

            let pendingMeta: PendingGmailOAuthMeta | null = null
            try {
              const rawPending = window.sessionStorage.getItem(PENDING_GMAIL_OAUTH_STORAGE_KEY)
              if (rawPending) {
                pendingMeta = JSON.parse(rawPending) as PendingGmailOAuthMeta
              }
            } catch {
              pendingMeta = null
            }

            if (pendingMeta?.departmentId) {
              targetDeptId = pendingMeta.departmentId
            }

            if (oauthError) {
              setActiveSection('connectors')
              setErrorMessage(
                oauthErrorDesc
                  ? `Google Gmail authorization failed: ${oauthErrorDesc}`
                  : `Google Gmail authorization cancelled or denied (${oauthError}).`,
              )
              try {
                window.sessionStorage.removeItem(PENDING_GMAIL_OAUTH_STORAGE_KEY)
              } catch {
                // Ignore storage errors
              }
              window.history.replaceState({}, '', '/admin/ai-employees')
            } else if (oauthCode && oauthState) {
              const redirectUri =
                (pendingMeta?.state === oauthState ? pendingMeta.redirectUri : null) ||
                getDefaultGmailOAuthRedirectUri() ||
                null
              const cacheKey = `${oauthState}:${oauthCode}`
              let pendingCall = gmailOAuthCallbackCache.get(cacheKey)
              if (!pendingCall) {
                pendingCall = completeDepartmentMailboxOAuthCallback({
                  state: oauthState,
                  code: oauthCode,
                  redirect_uri: redirectUri,
                })
                gmailOAuthCallbackCache.set(cacheKey, pendingCall)
              }
              try {
                const cbRes = await pendingCall
                if (!active) return
                targetDeptId = cbRes.mailbox.department_id
                setActiveSection('connectors')
                setMailboxRefreshKey((k) => k + 1)
                setStatusBanner(
                  cbRes.watch_activated
                    ? `Connected Gmail mailbox ${cbRes.mailbox.email_address ?? ''} with active push watch.`
                    : `Connected Gmail mailbox ${cbRes.mailbox.email_address ?? ''}.`,
                )
                resolvedEmployees = await fetchDepartmentAiEmployees()
                if (!active) return
                setEmployees(resolvedEmployees)
              } catch (cbErr) {
                if (!active) return
                setActiveSection('connectors')
                setErrorMessage(
                  cbErr instanceof Error
                    ? cbErr.message
                    : 'Automatic Gmail OAuth completion failed.',
                )
              } finally {
                try {
                  window.sessionStorage.removeItem(PENDING_GMAIL_OAUTH_STORAGE_KEY)
                } catch {
                  // Ignore storage errors
                }
                if (active) {
                  window.history.replaceState({}, '', '/admin/ai-employees')
                }
              }
            }
          }

          if (targetDeptId) {
            setSelectedDeptId(targetDeptId)
            const existing = resolvedEmployees.find((e) => e.department_id === targetDeptId)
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
    if (!tmpl?.latest_version) return
    setDraft(applyTemplateToDraft(draft, tmpl))
    setStatusBanner(`Applied template "${tmpl.display_name}" v${tmpl.latest_version.version_number} to draft.`)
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
    const res = await signOutCitizenSession()
    if (!res.ok) {
      setErrorMessage(res.error?.message || 'Sign-out failed. Please retry before leaving.')
      return
    }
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
      showLanguageAndA11y={false}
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
                      {activeSection !== 'preview' ? (
                        <button
                          type="button"
                          onClick={() => {
                            setActiveSection('preview')
                            void handleValidatePreview()
                          }}
                          className="rounded-lg border border-[#8b1e24] bg-[#8b1e24] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#73181d]"
                        >
                          Go to Publish →
                        </button>
                      ) : null}
                    </div>
                  </div>

                  <AdminEmployeeEditorSections
                    activeSection={activeSection}
                    draft={draft}
                    setDraft={setDraft}
                    catalog={catalog}
                    templates={templates}
                    selectedDept={selectedDept}
                    selectedPersistedEmployee={selectedPersistedEmployee}
                    selectedProviderMeta={selectedProviderMeta}
                    departmentJurisdictions={departmentJurisdictions}
                    preview={preview}
                    isValidating={isValidating}
                    isPublishing={isPublishing}
                    publishNote={publishNote}
                    setPublishNote={setPublishNote}
                    revisions={revisions}
                    rollingBackId={rollingBackId}
                    showTemplateCreator={showTemplateCreator}
                    setShowTemplateCreator={setShowTemplateCreator}
                    templateKeyInput={templateKeyInput}
                    setTemplateKeyInput={setTemplateKeyInput}
                    templateNameInput={templateNameInput}
                    setTemplateNameInput={setTemplateNameInput}
                    templateDescInput={templateDescInput}
                    setTemplateDescInput={setTemplateDescInput}
                    onApplyTemplate={handleApplyTemplate}
                    onSaveNewTemplateVersion={handleSaveNewTemplateVersion}
                    onSaveCurrentAsTemplate={handleSaveCurrentAsTemplate}
                    onPublish={handlePublish}
                    onRollbackRevision={handleRollbackRevision}
                    onCatalogChanged={reloadCatalogAndEmployees}
                    mailboxRefreshKey={mailboxRefreshKey}
                  />
                </>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
    </WorkspaceShell>
  )
}
